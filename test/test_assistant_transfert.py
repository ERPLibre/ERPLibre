#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Ce que la configuration IA d'ici devient chez une autre installation.

La cible est une installation EXISTANTE : rien de ce qu'elle porte n'est
perdu. Les serveurs se fusionnent par identité, les entrées de la cible
gardées telles quelles et en tête ; la liste des noms interdits devient
l'union des deux ; une commande Claude Code présente est gardée. La charge
des serveurs voyage sur l'entrée standard, jamais dans un argument, et un
tilde de tête n'est jamais cité.

Les blocs et le programme de fusion s'exécutent pour de vrai, dans un
répertoire temporaire et sous un `HOME` détourné : rien du compte de qui
lance la suite n'est lu ni écrit. Les valeurs sont INVENTÉES, comme
`.claude/rules/04-code-conventions.md` l'exige.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

RACINE = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.append(RACINE)

from script.todo.assistant import servers, transfert  # noqa: E402
from script.todo.erplibre_target import commande_sh  # noqa: E402
from script.todo.qemu_install import QemuInstallMixin  # noqa: E402

# La table réelle des commandes posées : elle s'ouvre sur `/commit`, dont la
# pose ajoute la substitution d'identité au bloc.
COMMANDES = QemuInstallMixin._QEMU_AIDEV_CLAUDE_CMDS

CHEMIN = "/srv/fonderie/erplibre"
CLES = ["assistant", "servers"]
PRIVE = os.path.join("private", "todo", "todo_override_private.json")
OVERRIDE = os.path.join("private", "todo", "todo_override.json")


def parse(bloc):
    """Le bloc passe-t-il `bash -n` ? Rend (code, erreur)."""
    res = subprocess.run(["bash", "-n"], input=bloc, text=True, capture_output=True)
    return res.returncode, res.stderr.strip()


def entree(host, port=11434, software="ollama", model="", **plus):
    champs = {"host": host, "port": port, "software": software, "model": model}
    champs.update(plus)
    return champs


class LaFusionDesServeurs(unittest.TestCase):
    """Le programme tourne comme chez la cible : depuis la racine d'une
    installation, ici un répertoire temporaire, le dépôt sur PYTHONPATH."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.racine = self._tmp.name
        os.makedirs(os.path.join(self.racine, "private", "todo"))

    def ecrire(self, relatif, contenu):
        with open(os.path.join(self.racine, relatif), "w", encoding="utf-8") as fh:
            fh.write(contenu if isinstance(contenu, str) else json.dumps(contenu))

    def lire_prive(self):
        with open(os.path.join(self.racine, PRIVE), encoding="utf-8") as fh:
            return json.load(fh)

    def fusionner(self, arrivants):
        return subprocess.run(
            [sys.executable, "-c", transfert.programme_fusion(CLES)],
            input=json.dumps(arrivants),
            capture_output=True,
            text=True,
            cwd=self.racine,
            env=dict(os.environ, PYTHONPATH=RACINE),
            timeout=60,
        )

    def test_les_entrees_de_la_cible_restent_telles_quelles_et_en_tete(self):
        """Un champ que cette version ne connaît pas, et une entrée qu'elle
        refuserait de lire, restent aussi : seule l'identité se calcule."""
        existante = entree("atelier.invalid", label="Atelier", inconnu=7)
        illisible = {"label": "sans hôte"}
        self.ecrire(
            PRIVE,
            {
                "kdbx": {"path": "coffre"},
                "assistant": {"servers": [existante, illisible]},
            },
        )
        fini = self.fusionner([entree("forge.invalid", 8000, "vllm", "m")])
        self.assertEqual(fini.returncode, 0, fini.stderr)
        prive = self.lire_prive()
        self.assertEqual(
            prive["assistant"]["servers"],
            [existante, illisible, entree("forge.invalid", 8000, "vllm", "m")],
        )
        self.assertEqual(prive["kdbx"], {"path": "coffre"})

    def test_un_doublon_d_identite_n_est_pas_ajoute(self):
        """L'hôte se compare sans casse ; l'étiquette n'entre pas dans
        l'identité."""
        self.ecrire(PRIVE, {"assistant": {"servers": [entree("Atelier.invalid")]}})
        fini = self.fusionner(
            [entree("atelier.invalid", label="autre nom"), entree("forge.invalid")]
        )
        self.assertEqual(fini.returncode, 0, fini.stderr)
        comptes = transfert.lire_comptes(fini.stdout)
        self.assertEqual(comptes[transfert.AJOUTES], 1)
        self.assertEqual(comptes[transfert.DEJA], 1)
        self.assertTrue(transfert.jeton_vu(fini.stdout, transfert.FUSION_OK))
        hotes = [e["host"] for e in self.lire_prive()["assistant"]["servers"]]
        self.assertEqual(hotes, ["Atelier.invalid", "forge.invalid"])

    def test_un_serveur_declare_dans_l_override_n_est_ni_ajoute_ni_recopie(self):
        """Le recopier dans le privé le ferait paraître deux fois dans la
        vue fusionnée."""
        self.ecrire(OVERRIDE, {"assistant": {"servers": [entree("atelier.invalid")]}})
        fini = self.fusionner([entree("atelier.invalid")])
        self.assertEqual(fini.returncode, 0, fini.stderr)
        self.assertEqual(transfert.lire_comptes(fini.stdout)[transfert.AJOUTES], 0)
        self.assertFalse(os.path.exists(os.path.join(self.racine, PRIVE)))

    def test_un_prive_abime_fait_echouer_sans_rien_ecrire(self):
        self.ecrire(PRIVE, "{ pas du json")
        fini = self.fusionner([entree("forge.invalid")])
        self.assertNotEqual(fini.returncode, 0)
        self.assertFalse(transfert.jeton_vu(fini.stdout, transfert.FUSION_OK))
        with open(os.path.join(self.racine, PRIVE), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "{ pas du json")

    def test_un_prive_abime_se_dit_par_sa_derniere_ligne(self):
        """L'en-tête d'une trace ne dit rien : la raison est l'exception, sur
        la dernière ligne de l'erreur."""
        self.ecrire(PRIVE, "{ pas du json")
        fini = self.fusionner([entree("forge.invalid")])
        raison = transfert.derniere_ligne(fini.stderr)
        self.assertIn("JSONDecodeError", raison)
        self.assertNotIn("Traceback", raison)

    def test_une_section_qui_n_est_pas_une_liste_fait_echouer(self):
        self.ecrire(PRIVE, {"assistant": {"servers": {"host": "atelier.invalid"}}})
        fini = self.fusionner([entree("forge.invalid")])
        self.assertNotEqual(fini.returncode, 0)
        self.assertEqual(transfert.derniere_ligne(fini.stderr), transfert.FORME)
        self.assertEqual(
            self.lire_prive(), {"assistant": {"servers": {"host": "atelier.invalid"}}}
        )

    def test_le_fichier_ecrit_est_en_0600(self):
        fini = self.fusionner([entree("forge.invalid")])
        self.assertEqual(fini.returncode, 0, fini.stderr)
        mode = os.stat(os.path.join(self.racine, PRIVE)).st_mode & 0o777
        self.assertEqual(mode, 0o600)

    def test_le_bloc_passe_par_l_entree_standard_et_l_ecrivain_de_la_cible(self):
        """La charge porte des adresses : une ligne de commande se lit dans un
        journal comme dans la table des processus."""
        programme = transfert.programme_fusion(CLES)
        self.assertIn("sys.stdin", programme)
        self.assertIn("set_config_value", programme)
        bloc = transfert.bloc_fusion_serveurs(CHEMIN, CLES)
        self.assertIn(".venv.erplibre/bin/python", bloc)
        self.assertNotIn("atelier.invalid", bloc)
        self.assertEqual(parse(bloc), (0, ""))

    def test_le_bloc_execute_par_le_shell_fusionne(self):
        """Le programme voyage encodé sur une seule ligne : le bloc entier,
        lancé comme chez la cible — `sh` dans sa racine, son Python
        d'environnement —, fusionne comme le programme lancé seul."""
        python = os.path.join(self.racine, ".venv.erplibre", "bin", "python")
        os.makedirs(os.path.dirname(python))
        os.symlink(sys.executable, python)
        fini = subprocess.run(
            ["sh", "-c", transfert.bloc_fusion_serveurs(self.racine, CLES)],
            input=json.dumps([entree("forge.invalid")]),
            capture_output=True,
            text=True,
            env=dict(os.environ, PYTHONPATH=RACINE),
            timeout=60,
        )
        self.assertEqual(fini.returncode, 0, fini.stderr)
        self.assertTrue(transfert.jeton_vu(fini.stdout, transfert.FUSION_OK))
        self.assertEqual(
            [s["host"] for s in self.lire_prive()["assistant"]["servers"]],
            ["forge.invalid"],
        )


class LaListeDesNoms(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.racine = self._tmp.name
        self.liste = os.path.join(self.racine, "private", "noms_interdits.txt")

    def unir(self, recus):
        return subprocess.run(
            ["bash", "-c", transfert.bloc_noms_union(self.racine)],
            input=recus,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_l_union_garde_l_ordre_de_la_cible_sans_doublon(self):
        os.makedirs(os.path.dirname(self.liste))
        with open(self.liste, "w", encoding="utf-8") as fh:
            # Une dernière ligne sans fin de ligne ne se colle pas à la
            # première ligne reçue.
            fh.write("fonderie-a\nfonderie-b")
        fini = self.unir("fonderie-b\n\nfonderie-c\n")
        self.assertEqual(fini.returncode, 0, fini.stderr)
        with open(self.liste, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "fonderie-a\nfonderie-b\nfonderie-c\n")
        self.assertEqual(transfert.lire_comptes(fini.stdout)[transfert.NOMS_AJOUTES], 1)
        self.assertTrue(transfert.jeton_vu(fini.stdout, transfert.NOMS_OK))

    def test_les_modes_du_fichier_et_du_dossier(self):
        fini = self.unir("fonderie-a\n")
        self.assertEqual(fini.returncode, 0, fini.stderr)
        self.assertEqual(os.stat(self.liste).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(os.path.dirname(self.liste)).st_mode & 0o777, 0o700)
        self.assertEqual(transfert.lire_comptes(fini.stdout)[transfert.NOMS_AJOUTES], 1)


class LesCommandesClaude(unittest.TestCase):
    GABARITS = (("commit", "a.md"), ("plan", "b.md"), ("revue", "manque.md"))

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.racine = os.path.join(self._tmp.name, "el")
        self.home = os.path.join(self._tmp.name, "home")
        self.commandes = os.path.join(self.home, ".claude", "commands")
        os.makedirs(os.path.join(self.racine, "conf"))
        os.makedirs(self.commandes)
        for fichier in ("a.md", "b.md"):
            with open(
                os.path.join(self.racine, "conf", fichier), "w", encoding="utf-8"
            ) as fh:
                fh.write(f"gabarit {fichier}\n")

    def poser(self):
        # HOME détourné : le bloc écrit sous « $HOME/.claude/commands », qui
        # serait sinon le compte de qui lance la suite.
        return subprocess.run(
            [
                "bash",
                "-c",
                transfert.bloc_commandes_claude(self.racine, self.GABARITS),
            ],
            capture_output=True,
            text=True,
            env=dict(os.environ, HOME=self.home),
            timeout=30,
        )

    def test_une_commande_presente_est_gardee_et_les_absentes_posees(self):
        with open(
            os.path.join(self.commandes, "commit.md"), "w", encoding="utf-8"
        ) as fh:
            fh.write("réglée par son propriétaire\n")
        fini = self.poser()
        self.assertEqual(fini.returncode, 0, fini.stderr)
        with open(os.path.join(self.commandes, "commit.md"), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "réglée par son propriétaire\n")
        with open(os.path.join(self.commandes, "plan.md"), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "gabarit b.md\n")
        self.assertEqual(transfert.lire_noms(fini.stdout, transfert.GARDE), ["commit"])
        self.assertEqual(transfert.lire_noms(fini.stdout, transfert.POSE), ["plan"])
        # Un gabarit absent du checkout de la cible n'arrête pas les autres.
        self.assertEqual(transfert.lire_noms(fini.stdout, transfert.ABSENT), ["revue"])

    @unittest.skipIf(
        os.geteuid() == 0, "root écrit dans un répertoire en lecture seule"
    )
    def test_un_cp_reellement_rate_fait_echouer_le_bloc(self):
        """Un échec au milieu ne se rapporte jamais comme un succès."""
        os.chmod(self.commandes, 0o500)
        self.addCleanup(os.chmod, self.commandes, 0o700)
        fini = self.poser()
        self.assertNotEqual(fini.returncode, 0)
        self.assertEqual(transfert.lire_noms(fini.stdout, transfert.POSE), [])

    def test_la_source_est_le_checkout_de_la_cible(self):
        """Rien de `~/.claude` d'ici ne part : les gabarits d'ici portent le
        nom et le courriel de l'opérateur d'ici, déjà substitués."""
        bloc = transfert.bloc_commandes_claude(
            CHEMIN, (("commit", "template_claude_commands_commit.md"),)
        )
        self.assertIn(f"r={CHEMIN};", bloc)
        self.assertIn('"$r"/conf/template_claude_commands_commit.md', bloc)
        self.assertIn('"$c/commit.md"', bloc)
        self.assertEqual(parse(bloc), (0, ""))

    def test_un_nom_de_commande_douteux_est_ecarte(self):
        """Le nom entre non cité dans un chemin et dans une ligne relue par
        le menu : ce qui n'est pas cité doit être sûr par construction."""
        bloc = transfert.bloc_commandes_claude(CHEMIN, (("; rm -rf ~", "gabarit.md"),))
        self.assertNotIn("rm -rf", bloc)


class LIdentiteDuCommitPose(unittest.TestCase):
    """Un `/commit` posé chez la cible commite sous l'identité de la cible.

    Le gabarit porte une identité d'exemple ; copié tel quel, il faisait
    commiter Claude sous cette identité. L'identité vient de la configuration
    git du compte de la cible, jamais d'ici.
    """

    # La ligne du gabarit, bâtie sur les marques que le module remplace.
    GABARIT = 'git -c user.name="{}" -c user.email="{}" commit\n'.format(
        *(marque for marque, _cle in transfert.MARQUES_IDENTITE)
    )

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.racine = os.path.join(self._tmp.name, "el")
        self.home = os.path.join(self._tmp.name, "home")
        self.commit = os.path.join(self.home, ".claude", "commands", "commit.md")
        os.makedirs(os.path.join(self.racine, "conf"))
        os.makedirs(os.path.dirname(self.commit))
        with open(
            os.path.join(self.racine, "conf", "c.md"), "w", encoding="utf-8"
        ) as fh:
            fh.write(self.GABARIT)

    def _identite(self, nom, courriel):
        lignes = ["[user]"]
        if nom:
            # Les guillemets d'une valeur git se citent, sinon git les retire.
            cite = nom.replace('"', '\\"')
            lignes.append(f"\tname = {cite}")
        if courriel:
            lignes.append(f"\temail = {courriel}")
        with open(os.path.join(self.home, ".gitconfig"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(lignes) + "\n")

    def poser(self):
        # HOME détourné, et les deux variables qui feraient lire à git une
        # autre configuration globale que celle d'essai retirées.
        env = {
            cle: val
            for cle, val in os.environ.items()
            if cle not in ("GIT_CONFIG_GLOBAL", "XDG_CONFIG_HOME")
        }
        env["HOME"] = self.home
        return subprocess.run(
            [
                "bash",
                "-c",
                transfert.bloc_commandes_claude(self.racine, (("commit", "c.md"),)),
            ],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )

    def _lu(self):
        with open(self.commit, encoding="utf-8") as fh:
            return fh.read()

    def test_l_identite_de_la_cible_remplace_l_exemple(self):
        self._identite("Prenom Invente", "invente@example.invalid")
        fini = self.poser()
        self.assertEqual(fini.returncode, 0, fini.stderr)
        self.assertEqual(
            'git -c user.name="Prenom Invente"'
            ' -c user.email="invente@example.invalid" commit\n',
            self._lu(),
        )
        self.assertEqual(
            ["commit"], transfert.lire_noms(fini.stdout, transfert.IDENTITE)
        )
        self.assertEqual([], transfert.lire_noms(fini.stdout, transfert.SANS_IDENTITE))

    def test_une_identite_incomplete_laisse_l_exemple_et_le_dit(self):
        """Un nom réel avec un courriel d'exemple serait pire que l'exemple."""
        self._identite("Prenom Invente", "")
        fini = self.poser()
        self.assertEqual(fini.returncode, 0, fini.stderr)
        self.assertEqual(self.GABARIT, self._lu())
        self.assertEqual(
            ["commit"], transfert.lire_noms(fini.stdout, transfert.SANS_IDENTITE)
        )

    def test_un_guillemet_dans_le_nom_ne_casse_pas_la_ligne_de_shell(self):
        self._identite('Nom "Surnom" $HOME', "invente@example.invalid")
        fini = self.poser()
        self.assertEqual(fini.returncode, 0, fini.stderr)
        ligne = self._lu().strip()
        self.assertIn('user.name="Nom \\"Surnom\\" \\$HOME"', ligne)
        # La ligne relue par un shell où `git` ne fait qu'imprimer ses
        # arguments : le nom doit en sortir intact, en un seul argument.
        sortie = subprocess.run(
            ["bash", "-c", "git() { printf '%s\\n' \"$@\"; }; " + ligne],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertIn('user.name=Nom "Surnom" $HOME', sortie.stdout.splitlines())

    def test_une_commande_gardee_n_est_pas_retouchee(self):
        self._identite("Prenom Invente", "invente@example.invalid")
        with open(self.commit, "w", encoding="utf-8") as fh:
            fh.write(self.GABARIT)
        fini = self.poser()
        self.assertEqual(self.GABARIT, self._lu())
        self.assertEqual([], transfert.lire_noms(fini.stdout, transfert.IDENTITE))


class LIdentiteParLeShellDeConnexion(unittest.TestCase):
    """La pose de `/commit` telle qu'elle part chez un alias : la table réelle,
    le bloc enveloppé par `commande_sh`, relu par un `sh` qui tient le rôle de
    l'interpréteur de connexion.

    La configuration git globale est un fichier temporaire désigné par
    `GIT_CONFIG_GLOBAL`, sous un `HOME` détourné : celle du compte qui lance
    la suite n'est ni lue ni écrite.
    """

    GABARIT = LIdentiteDuCommitPose.GABARIT

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.racine = os.path.join(self._tmp.name, "el")
        self.home = os.path.join(self._tmp.name, "home")
        self.gitconfig = os.path.join(self._tmp.name, "gitconfig")
        self.commit = os.path.join(self.home, ".claude", "commands", "commit.md")
        os.makedirs(os.path.join(self.racine, "conf"))
        os.makedirs(self.home)
        gabarit = dict(COMMANDES)[transfert.COMMANDE_IDENTITE]
        with open(
            os.path.join(self.racine, "conf", gabarit), "w", encoding="utf-8"
        ) as fh:
            fh.write(self.GABARIT)

    def poser(self, configuration):
        with open(self.gitconfig, "w", encoding="utf-8") as fh:
            fh.write(configuration)
        env = {cle: val for cle, val in os.environ.items() if cle != "XDG_CONFIG_HOME"}
        env.update(
            HOME=self.home, GIT_CONFIG_GLOBAL=self.gitconfig, GIT_CONFIG_NOSYSTEM="1"
        )
        bloc = transfert.bloc_commandes_claude(self.racine, COMMANDES)
        return subprocess.run(
            ["sh", "-c", commande_sh(bloc)],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )

    def _lu(self):
        with open(self.commit, encoding="utf-8") as fh:
            return fh.read()

    def test_l_identite_de_la_cible_est_ecrite(self):
        fini = self.poser(
            "[user]\n\tname = Prenom Invente\n\temail = invente@example.invalid\n"
        )
        self.assertEqual(fini.returncode, 0, fini.stderr)
        self.assertEqual(
            'git -c user.name="Prenom Invente"'
            ' -c user.email="invente@example.invalid" commit\n',
            self._lu(),
        )
        self.assertEqual(
            ["commit"], transfert.lire_noms(fini.stdout, transfert.IDENTITE)
        )
        self.assertEqual([], transfert.lire_noms(fini.stdout, transfert.SANS_IDENTITE))

    def test_sans_identite_l_exemple_reste_et_se_dit(self):
        fini = self.poser("")
        self.assertEqual(fini.returncode, 0, fini.stderr)
        self.assertEqual(self.GABARIT, self._lu())
        self.assertEqual(
            ["commit"], transfert.lire_noms(fini.stdout, transfert.SANS_IDENTITE)
        )
        self.assertEqual([], transfert.lire_noms(fini.stdout, transfert.IDENTITE))


class LeTilde(unittest.TestCase):
    def test_aucun_bloc_ne_cite_le_tilde_de_tete(self):
        """Citer le tilde le prive de son sens : l'écriture atterrirait dans
        un répertoire NOMMÉ « ~ », hors de l'arbre visé."""
        blocs = (
            transfert.bloc_fusion_serveurs("~/erplibre", CLES),
            transfert.bloc_noms_union("~/erplibre"),
            transfert.bloc_commandes_claude("~/erplibre", COMMANDES),
        )
        for bloc in blocs:
            with self.subTest(bloc[:40]):
                self.assertNotIn("'~", bloc)
                self.assertIn('"$HOME"', bloc)
                self.assertEqual(parse(bloc), (0, ""))


class LeShellDeConnexion(unittest.TestCase):
    def test_aucun_bloc_ne_porte_ce_que_fish_ou_tcsh_relirait(self):
        """Chaque bloc part chez un alias dans « sh -c '…' », relu d'abord
        par l'interpréteur de connexion du compte : fish lit une barre
        oblique inverse jusque dans les apostrophes, tcsh refuse un saut de
        ligne entre elles."""
        blocs = (
            transfert.bloc_fusion_serveurs("~/erplibre", CLES),
            transfert.bloc_noms_union("~/erplibre"),
            transfert.bloc_commandes_claude("~/erplibre", COMMANDES),
        )
        for bloc in blocs:
            with self.subTest(bloc[:40]):
                self.assertNotIn("\n", bloc)
                self.assertNotIn("\\", bloc)

    def test_la_table_reelle_porte_la_substitution_d_identite(self):
        """Sans `/commit` dans la table, le bloc ne porte pas le programme
        d'identité, et le test précédent ne l'éprouve pas."""
        self.assertEqual(COMMANDES[0][0], transfert.COMMANDE_IDENTITE)
        bloc = transfert.bloc_commandes_claude("~/erplibre", COMMANDES)
        self.assertIn(transfert.SANS_IDENTITE, bloc)
        self.assertIn("b64decode", transfert.bloc_identite('"$c/commit.md"'))


class LaCharge(unittest.TestCase):
    def test_la_charge_des_serveurs_ne_porte_pas_de_poignee(self):
        """La poignée se rattribue au chargement : un rang figé survivrait à
        la suppression d'un voisin."""
        serveur = servers.Server(
            handle="server-3",
            label="Atelier",
            host="cinabre.invalid",
            port=11434,
            software="ollama",
            model="",
            hosting="lan",
            secret_ref="",
        )
        charge = transfert.payload_serveurs([serveur])
        self.assertNotIn("handle", charge[0])
        self.assertEqual(charge[0]["host"], "cinabre.invalid")

    def test_la_derniere_ligne_ignore_les_lignes_vides(self):
        self.assertEqual(transfert.derniere_ligne("en-tête\n  raison  \n\n"), "raison")
        self.assertEqual(transfert.derniere_ligne(""), "")
        self.assertEqual(transfert.derniere_ligne(None), "")

    def test_les_adresses_d_une_raison_sont_masquees(self):
        """Les adresses des blocs documentaires (RFC 5737, RFC 3849) : la
        raison d'un ssh raté nomme l'hôte qu'il n'a pas joint."""
        for brut, attendu in (
            (
                "ssh: connect to host 203.0.113.9 port 22: Connection refused",
                "ssh: connect to host <a> port 22: Connection refused",
            ),
            (
                "ssh: connect to host 2001:db8::9 port 22: No route to host",
                "ssh: connect to host <a> port 22: No route to host",
            ),
            ("joint [2001:db8:0:1::2]:22.", "joint [<a>]:22."),
            ("vers 2001:DB8:0:0:0:0:0:9, puis 198.51.100.4.", "vers <a>, puis <a>."),
            ("passerelle ::ffff:203.0.113.7", "passerelle <a>"),
        ):
            with self.subTest(brut):
                self.assertEqual(transfert.masquer_adresses(brut, "<a>"), attendu)

    def test_ce_qui_n_est_pas_une_adresse_reste(self):
        for texte in (
            "port 22: Connection refused",
            "à 12:34:56, version 1.8.0",
            "Foo::bar dans 2001:db8:zz",
            "mv: une erreur inventée",
            "",
        ):
            with self.subTest(texte):
                self.assertEqual(transfert.masquer_adresses(texte, "<a>"), texte)

    def test_un_compte_illisible_n_est_pas_un_zero(self):
        comptes = transfert.lire_comptes(f"{transfert.AJOUTES} x\n{transfert.DEJA} 2\n")
        self.assertNotIn(transfert.AJOUTES, comptes)
        self.assertEqual(comptes[transfert.DEJA], 2)


if __name__ == "__main__":
    unittest.main()
