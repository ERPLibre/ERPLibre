#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Ce que le câblage du menu assistant doit tenir.

Six sites de `todo.py` participent à un sous-menu — l'import, les bases de la
classe, l'étiquette du fil d'Ariane, les deux listes jumelles du menu parent,
et les clés de traduction. Aucun n'échoue bruyamment quand il manque : une
entrée mal branchée appelle simplement autre chose, une étiquette absente
retire une miette du fil, et `t()` rend une clé inconnue telle quelle, donc une
faute de frappe s'affiche en clair à l'utilisateur sans que rien ne lève.

Ce fichier est le SEUL de la famille assistant à importer `TODO` : cet import
coûte près d'une seconde et imprime sur la sortie, et le faire payer aux neuf
autres fichiers rendrait la boucle d'écriture inutilisable. La contrepartie —
le paquet, lui, doit rester importable seul — est vérifiée dans
`test_assistant_frontiere.py`, sur TOUS ses modules et non sur une liste.

`_menu_header()` enregistre une télémétrie dans `~/.erplibre` : tout test qui
appelle une méthode de menu la neutralise, sinon il écrit pour de vrai.

DEUX autres écrivains ont le même piège, et ils sont plus discrets : un tour
de conversation ajoute une ligne au journal des mesures ET une paire de lignes
à la séance gardée, sous `~/.erplibre`. Un test qui fait tourner la boucle y
laisse des tours qui n'ont jamais eu lieu — durée nulle, comptes absents — au
milieu de vrais, et rien ne les distingue à la relecture. Les deux sont donc
détournés vers un dossier temporaire pour TOUT le fichier, par `setUpModule` :
un correctif posé dans chaque aide ne protège que les tests déjà écrits.

Le journal d'installation d'Apertus suit le même chemin : le menu le LIT dès
qu'il ouvre l'état d'Apertus, et le journal réel de qui lance la suite
déciderait sinon du moteur et du port que les tests voient.
"""

from __future__ import annotations

import ast
import collections
import os
import unittest
import unittest.mock
from pathlib import Path
from unittest.mock import patch

from script.todo import todo as todo_module
from script.todo import todo_telemetry as _telemetrie
from script.todo import todo_prefs as _todo_prefs
from script.todo.assistant import apertus_state as _apertus_state
from script.todo.assistant import mesure as _mesure
from script.todo.assistant import sessions as _sessions
from script.todo.todo_i18n import t

# Les écrivains que ces menus nourrissent, détournés pour tout le fichier.
# Chacun vise le dossier personnel de qui lance la suite — le journal des
# mesures, les séances gardées, l'état de l'installation d'Apertus et les
# compteurs de navigation que chaque menu affiché incrémente — et un test
# qui les oublierait y laisserait des tours ou des visites qui n'ont jamais
# eu lieu, au milieu de vrais. Les détourner ICI couvre aussi les tests
# qu'on écrira demain, là où un correctif par aide ne couvre que ceux
# d'aujourd'hui.
_ECRIVAINS = []


def setUpModule():
    import tempfile

    _ECRIVAINS.append(tempfile.TemporaryDirectory())
    racine = _ECRIVAINS[0].name
    _ECRIVAINS.append(_sessions.BASE)
    _sessions.BASE = (racine, "sessions")
    _ECRIVAINS.append(_mesure.ecrire)
    _mesure.ecrire = lambda mesure, **kw: _mesure.__dict__["_vrai_ecrire"](
        mesure, racine=racine
    )
    _mesure.__dict__["_vrai_ecrire"] = _ECRIVAINS[2]
    _ECRIVAINS.append(_apertus_state._path)
    _apertus_state._path = lambda: Path(racine) / "apertus_install.json"
    _ECRIVAINS.append(_telemetrie._path)
    _telemetrie._path = lambda: Path(racine) / "todo_telemetry.json"
    # Les préférences : l'installation d'Apertus retient où le moteur écoute.
    _ECRIVAINS.append(_todo_prefs._path)
    _todo_prefs._path = lambda: Path(racine) / "todo_prefs.json"


def tearDownModule():
    _todo_prefs._path = _ECRIVAINS[5]
    _telemetrie._path = _ECRIVAINS[4]
    _apertus_state._path = _ECRIVAINS[3]
    _mesure.ecrire = _ECRIVAINS[2]
    _sessions.BASE = _ECRIVAINS[1]
    _ECRIVAINS[0].cleanup()


RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

MENU = os.path.join(RACINE, "script", "todo", "assistant_menu.py")


def _litteral(noeud):
    """La chaîne d'un nœud constant, ou `None`."""
    if isinstance(noeud, ast.Constant) and isinstance(noeud.value, str):
        return noeud.value
    return None


def cles_de_traduction(chemin):
    """Les clés littérales que le fichier confie à `t()`, directement ou non.

    Lit l'arbre syntaxique plutôt que le texte : une expression régulière
    attraperait aussi les appels commentés et raterait les appels sur
    plusieurs lignes.

    Deux formes comptent. `t("clé")` est la forme directe. `_llm_count(n,
    "singulier", "pluriel")` en est une INDIRECTE : ses deux derniers
    arguments sont des clés que l'accord choisit à l'exécution, et une faute
    de frappe y afficherait « hosts swept » en clair sans que rien ne lève —
    exactement ce que la forme directe protège déjà.
    """
    with open(chemin) as fichier:
        arbre = ast.parse(fichier.read())
    cles = set()
    for noeud in ast.walk(arbre):
        if not isinstance(noeud, ast.Call):
            continue
        cible = noeud.func
        nom = getattr(cible, "id", None) or getattr(cible, "attr", None)
        if nom == "t" and noeud.args:
            valeur = _litteral(noeud.args[0])
            if valeur is not None:
                cles.add(valeur)
        elif nom == "_llm_count" and len(noeud.args) >= 3:
            for argument in noeud.args[1:3]:
                valeur = _litteral(argument)
                if valeur is not None:
                    cles.add(valeur)
    return cles


class LesEcrivainsSontDetournes(unittest.TestCase):
    """Chaque écrivain que setUpModule détourne vise bien le dossier
    temporaire du fichier, et non le dossier personnel de qui lance la
    suite."""

    def test_les_compteurs_de_navigation_vont_dans_le_dossier_du_fichier(self):
        """TODO._prompt_header appelle todo_telemetry.record() à chaque menu
        affiché : sans détournement, chaque passage de la suite ajouterait
        ses menus aux statistiques réelles de l'utilisateur."""
        racine = Path(_ECRIVAINS[0].name)
        self.assertEqual(racine, _telemetrie._path().parent)


class Cablage(unittest.TestCase):
    """Les six sites de `todo.py` que le sous-menu réclame."""

    def test_todo_expose_le_sous_menu_llm(self):
        from script.todo.todo import TODO

        self.assertTrue(hasattr(TODO, "prompt_assistant_llm"))

    def test_l_etiquette_de_fil_d_ariane_existe(self):
        """Le fil se dérive de la pile d'appels : une méthode absente de
        `_MENU_LABELS` ne contribue AUCUNE miette, en silence. Le sous-menu
        VPN a été livré ainsi et ne se situe donc nulle part."""
        from script.todo.todo import TODO

        self.assertEqual(TODO._MENU_LABELS.get("prompt_assistant_llm"), "LLM")
        self.assertEqual(TODO._MENU_LABELS.get("prompt_assistant_ia"), "IA")

    def test_un_dispatche_vers_l_ecran_des_agents_seulement(self):
        """Les deux listes du menu parent sont tenues à la main et rien ne
        les rapproche : `[1]` peut afficher une entrée et appeler l'autre."""
        from script.todo.todo import TODO

        todo = TODO()
        with (
            patch.object(TODO, "prompt_assistant_ia") as mock_ia,
            patch("script.todo.mail.menu.prompt_execute_mail") as mock_mail,
            patch("click.prompt", side_effect=["1", "0"]),
            patch("script.todo.todo_telemetry.record"),
        ):
            todo.prompt_assistant()
        mock_ia.assert_called_once_with()
        mock_mail.assert_not_called()

    def test_deux_dispatche_toujours_vers_le_courriel_seulement(self):
        from script.todo.todo import TODO

        todo = TODO()
        with (
            patch.object(TODO, "prompt_assistant_ia") as mock_llm,
            patch("script.todo.mail.menu.prompt_execute_mail") as mock_mail,
            patch("click.prompt", side_effect=["2", "0"]),
            patch("script.todo.todo_telemetry.record"),
        ):
            todo.prompt_assistant()
        mock_mail.assert_called_once()
        mock_llm.assert_not_called()

    def test_six_dispatche_vers_les_modeles_seulement(self):
        """La section « Déploiement » ne consomme aucun numéro : `[6]` et
        `[7]` suivent la fiche du serveur, et les cinq entrées d'avant
        gardent les leurs."""
        from script.todo.todo import TODO

        todo = TODO()
        with (
            patch.object(TODO, "_llm_models") as mock_models,
            patch.object(TODO, "_llm_copier_config") as mock_copie,
            patch("script.todo.assistant.fingerprint.collect", return_value={}),
            patch("script.todo.assistant.servers.load", return_value=[]),
            patch("click.prompt", side_effect=["6", "0"]),
            patch("script.todo.todo_telemetry.record"),
        ):
            todo.prompt_assistant_llm()
        mock_models.assert_called_once_with()
        mock_copie.assert_not_called()

    def test_sept_dispatche_vers_la_copie_de_la_configuration(self):
        from script.todo.todo import TODO

        todo = TODO()
        with (
            patch.object(TODO, "_llm_models") as mock_models,
            patch.object(TODO, "_llm_copier_config") as mock_copie,
            patch("script.todo.assistant.fingerprint.collect", return_value={}),
            patch("script.todo.assistant.servers.load", return_value=[]),
            patch("click.prompt", side_effect=["7", "0"]),
            patch("script.todo.todo_telemetry.record"),
        ):
            todo.prompt_assistant_llm()
        mock_copie.assert_called_once_with()
        mock_models.assert_not_called()

    def test_les_deux_ecrans_neufs_se_situent_dans_le_fil(self):
        from script.todo.todo import TODO

        for methode, miette in (
            ("_llm_models", "Models"),
            ("_llm_copier_config", "Copy configuration"),
            ("_llm_transfert_choix", "Transfer"),
        ):
            with self.subTest(methode):
                self.assertEqual(TODO._MENU_LABELS.get(methode), miette)

    def test_les_modeles_tombent_dans_les_serveurs_quand_il_n_y_en_a_pas(
        self,
    ):
        """Une entrée de menu n'a jamais de raison d'être une impasse : sans
        serveur, l'écran des modèles mène à celui des serveurs."""
        from script.todo.todo import TODO

        todo = TODO()
        with (
            patch.object(TODO, "_llm_servers") as mock_servers,
            patch("script.todo.assistant.fingerprint.collect", return_value={}),
            patch("script.todo.assistant.servers.load", return_value=[]),
            patch("script.todo.todo_telemetry.record"),
        ):
            todo._llm_models()
        mock_servers.assert_called_once_with()

    def test_la_liste_des_noms_ne_cite_pas_le_tilde(self):
        """Tout ce que la fonctionnalité écrit passe par `chemin_shell` : le
        citer ferait atterrir la liste des noms de clients dans un répertoire
        NOMMÉ « ~ », hors de l'arbre visé, pendant que l'écran annoncerait un
        succès. La liste part sur l'entrée standard."""
        import tempfile

        from script.todo import erplibre_target
        from script.todo.todo import TODO

        todo = TODO()
        cible = erplibre_target.Cible("cible-1", "atelier-nord", "~/erplibre")
        vus = []
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
            # Une liste INVENTÉE : le fichier réel porte des noms de clients,
            # et le poste qui lance la suite n'en a pas forcément un.
            fh.write("fonderie-exemple\n")
            liste = fh.name
        try:
            with (
                patch("script.lib_identifiant.NOMS_INTERDITS", liste),
                patch.object(
                    TODO,
                    "_cible_executer",
                    side_effect=lambda c, b, e="", **k: (
                        vus.append((b, e)) or (1, "", "")
                    ),
                ),
                patch("script.todo.todo_telemetry.record"),
                patch("builtins.print"),
            ):
                todo._llm_transfert_noms(cible)
        finally:
            os.unlink(liste)
        self.assertTrue(vus, "aucun bloc n'a été poussé")
        bloc, entree = vus[0]
        self.assertNotIn("'~", bloc)
        self.assertIn('"$HOME"/erplibre', bloc)
        self.assertNotIn("fonderie-exemple", bloc)
        self.assertEqual(entree, "fonderie-exemple\n")
        # Le fichier porte des noms de clients : il ne dépend pas du umask.
        self.assertIn("chmod 600", bloc)
        self.assertIn("chmod 700", bloc)

    def test_le_sous_menu_s_ouvre_sans_aucun_serveur_configure(self):
        """Une machine sans serveur est le cas de la PREMIÈRE utilisation.

        La sonde et le registre sont injectés : le menu ne doit ni ouvrir de
        socket, ni lire la configuration réelle du poste qui lance la suite.
        """
        from script.todo.todo import TODO

        todo = TODO()
        with (
            patch("script.todo.assistant.fingerprint.collect", return_value={}),
            patch("script.todo.assistant.servers.load", return_value=[]),
            patch("click.prompt", side_effect=["0"]),
            patch("script.todo.todo_telemetry.record"),
        ):
            todo.prompt_assistant_llm()


class LaCopieDeLaConfiguration(unittest.TestCase):
    """`Copier cette configuration IA vers une autre installation` n'écrit
    que chez un ERPLibre PRÊT, désigné et retapé, qui n'est pas celui d'ici.

    `_cible_executer` est une doublure : la sonde rend la sortie voulue, et
    tout autre bloc est noté — un seul suffit à prouver une écriture."""

    ALIAS = "atelier-nord"
    CHEMIN = "/srv/fonderie/erplibre"

    def sortie(self, *lignes):
        from script.todo import erplibre_target

        return "\n".join(list(lignes) + [erplibre_target.JETON]) + "\n"

    def prete(self):
        from script.todo import erplibre_target

        return self.sortie(
            f"{erplibre_target.MARQUE} .git",
            erplibre_target.VENV,
            erplibre_target.ECRIVAIN,
        )

    def lancer(
        self, sonde, reponses, alias=None, chemin=None, choix="noms", reussi=True
    ):
        """Rend (écritures, appel de _llm_transfert_poser, impressions).

        `reussi` est ce que la pose doublée rend."""
        from script.todo import erplibre_target
        from script.todo.todo import TODO

        todo = TODO()
        cible = erplibre_target.Cible(
            "cible-1",
            self.ALIAS if alias is None else alias,
            chemin or self.CHEMIN,
        )
        ecritures = []

        def executer(c, bloc, entree="", **k):
            if bloc == erplibre_target.sonde_shell(cible.path):
                return (0, sonde, "")
            ecritures.append(bloc)
            return (0, "", "")

        pile = iter(reponses)
        with (
            patch.object(TODO, "_deploy_cible", return_value=cible),
            patch.object(TODO, "_cible_executer", side_effect=executer),
            patch.object(
                TODO,
                "_llm_transfert_choix",
                return_value=[{"genre": "noms"}] if choix == "noms" else choix,
            ),
            patch.object(
                TODO, "_llm_transfert_poser", return_value=reussi
            ) as mock_poser,
            patch("click.prompt", side_effect=lambda *a, **k: next(pile)),
            patch("script.todo.todo_telemetry.record"),
            patch("builtins.print") as mock_print,
        ):
            todo._llm_copier_config()
        imprime = " ".join(str(c.args[0]) for c in mock_print.call_args_list if c.args)
        return ecritures, mock_poser, imprime

    def test_une_installation_prete_et_retapee_recoit_la_copie(self):
        """La ligne finale dit où la copie est allée, dans la forme qu'écrit
        scp, et non par la poignée interne de la cible."""
        ecritures, poser, imprime = self.lancer(self.prete(), [self.CHEMIN])
        poser.assert_called_once()
        self.assertEqual(ecritures, [])
        self.assertIn(f"✅ {self.ALIAS}:{self.CHEMIN}", imprime)
        self.assertNotIn("(ssh)", imprime)

    def test_une_copie_ratee_ne_finit_pas_sur_un_succes(self):
        ecritures, poser, imprime = self.lancer(
            self.prete(), [self.CHEMIN], reussi=False
        )
        poser.assert_called_once()
        self.assertNotIn("✅", imprime)
        self.assertIn(
            f"{t('Copy incomplete — see the ⛔ lines above:')}"
            f" {self.ALIAS}:{self.CHEMIN}",
            imprime,
        )
        self.assertNotIn("(ssh)", imprime)

    def test_une_cible_locale_se_dit_par_son_chemin(self):
        ecritures, poser, imprime = self.lancer(self.prete(), [self.CHEMIN], alias="")
        poser.assert_called_once()
        self.assertIn(f"✅ {self.CHEMIN}", imprime)
        self.assertNotIn("(local)", imprime)

    def test_chaque_verdict_autre_que_prete_refuse_sans_ecrire(self):
        from script.todo import erplibre_target

        marque = f"{erplibre_target.MARQUE} .git"
        for nom, sonde, raison in (
            ("absente", self.sortie(), "No ERPLibre there — nothing was written:"),
            (
                "incomplete",
                self.sortie(marque, erplibre_target.ECRIVAIN),
                "The ERPLibre there is not installed yet — finish its install first:",
            ),
            (
                "trop_ancienne",
                self.sortie(marque, erplibre_target.VENV),
                "The ERPLibre there is too old to receive this configuration"
                " (needs 1.8.0) — nothing was written:",
            ),
            ("muette", "", "The probe said nothing — nothing was written:"),
        ):
            with self.subTest(nom):
                ecritures, poser, imprime = self.lancer(sonde, [self.CHEMIN])
                poser.assert_not_called()
                self.assertEqual(ecritures, [])
                self.assertIn(f"⛔ {t(raison)} {self.CHEMIN}", imprime)

    def test_un_chemin_non_retape_n_ecrit_rien(self):
        _, poser, _ = self.lancer(self.prete(), ["/ailleurs"])
        poser.assert_not_called()

    def test_renoncer_au_choix_n_ecrit_rien(self):
        for choix in ([], None):
            with self.subTest(choix=choix):
                ecritures, poser, _ = self.lancer(self.prete(), [], choix=choix)
                poser.assert_not_called()
                self.assertEqual(ecritures, [])

    def test_cette_installation_meme_est_refusee_avant_la_sonde(self):
        """Copier une configuration sur elle-même n'a pas de sens, et la
        fusion y doublerait la liste des noms en place."""
        ici = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        ecritures, poser, imprime = self.lancer(
            self.prete(), [ici], alias="", chemin=ici
        )
        poser.assert_not_called()
        self.assertEqual(ecritures, [])
        self.assertIn("⛔", imprime)

    def identifiee(self, **change):
        """Une sonde PRÊTE qui porte une identité, inventée."""
        from script.todo import erplibre_target

        pieces = {
            "machine": "0123456789abcdef0123456789abcdef",
            "amorce": "00000000-0000-4000-8000-000000000001",
            "inode": "2049:4242",
        }
        pieces.update(change)
        return self.sortie(
            f"{erplibre_target.MARQUE} .git",
            erplibre_target.VENV,
            erplibre_target.ECRIVAIN,
            *(
                f"{erplibre_target.IDENTITE[cle]} {valeur}"
                for cle, valeur in pieces.items()
                if valeur
            ),
        )

    def lancer_identifie(self, sonde):
        """`lancer`, l'identité d'ici doublée par celle de `identifiee()`."""
        ici = {
            "machine": "0123456789abcdef0123456789abcdef",
            "amorce": "00000000-0000-4000-8000-000000000001",
            "inode": "2049:4242",
        }
        with patch(
            "script.todo.erplibre_target.identite_locale", return_value=ici
        ) as mock_ici:
            resultat = self.lancer(sonde, [self.CHEMIN])
        return resultat + (mock_ici,)

    def test_un_alias_qui_revient_ici_est_refuse_sans_ecrire(self):
        """Un alias de `~/.ssh/config` qui mène à cette machine et à ce
        checkout fusionnerait la configuration en elle-même."""
        ecritures, poser, imprime, _ = self.lancer_identifie(self.identifiee())
        poser.assert_not_called()
        self.assertEqual(ecritures, [])
        raison = t(
            "This is this same installation, reached through another name"
            " — nothing was written:"
        )
        self.assertIn(f"⛔ {raison} {self.ALIAS}", imprime)

    def test_une_identite_differente_ou_incomplete_n_arrete_rien(self):
        for nom, change in (
            ("autre_repertoire", {"inode": "2049:4243"}),
            ("vm_clonee", {"amorce": "00000000-0000-4000-8000-000000000002"}),
            ("sans_machine_id", {"machine": None}),
        ):
            with self.subTest(nom):
                ecritures, poser, imprime, mock_ici = self.lancer_identifie(
                    self.identifiee(**change)
                )
                poser.assert_called_once()
                self.assertIn("✅", imprime)
                if nom == "sans_machine_id":
                    # Rien à comparer : l'identité d'ici n'est pas lue.
                    mock_ici.assert_not_called()

    def test_une_cible_locale_n_offre_pas_les_commandes_claude(self):
        """`~/.claude` y est le compte de l'opérateur lui-même."""
        from script.todo import erplibre_target
        from script.todo.todo import TODO

        todo = TODO()
        with patch("script.todo.assistant.servers.load", return_value=[]):
            locale = todo._llm_transfert_articles(
                erplibre_target.Cible("cible-1", "", self.CHEMIN)
            )
            distante = todo._llm_transfert_articles(
                erplibre_target.Cible("cible-1", self.ALIAS, self.CHEMIN)
            )
        self.assertNotIn("claude", [a["genre"] for a in locale])
        self.assertIn("claude", [a["genre"] for a in distante])

    def test_un_serveur_en_boucle_locale_le_dit_pour_la_cible(self):
        """Une boucle locale d'ici désigne, là-bas, la machine de la cible."""
        from script.todo import erplibre_target
        from script.todo.assistant import servers
        from script.todo.todo import TODO

        todo = TODO()
        boucle = servers.Server(
            handle="llm-1",
            label="Poste",
            host="127.0.0.1",
            port=11434,
            software="ollama",
            model="",
            hosting="loopback",
            secret_ref="",
        )
        with patch("script.todo.assistant.servers.load", return_value=[boucle]):
            articles = todo._llm_transfert_articles(
                erplibre_target.Cible("cible-1", self.ALIAS, self.CHEMIN)
            )
        self.assertIn(t("points at the target's own loopback"), articles[0]["glose"])

    def granulaire(self, reponse):
        """Rend (articles retenus, impressions) pour la saisie `reponse`."""
        from script.todo.todo import TODO

        todo = TODO()
        articles = [
            {"genre": "serveur", "label": "Forge", "glose": "", "reserve": False},
            {"genre": "noms", "label": "Noms", "glose": "", "reserve": True},
        ]
        with (
            patch("click.prompt", return_value=reponse),
            patch("builtins.print") as mock_print,
        ):
            pris = todo._llm_transfert_granulaire(articles)
        imprime = " ".join(str(c.args[0]) for c in mock_print.call_args_list if c.args)
        return pris, imprime

    def test_le_choix_par_numero_rend_les_articles_nommes(self):
        for reponse in ("1 2", "2,1", "1, 2"):
            with self.subTest(reponse=reponse):
                pris, _ = self.granulaire(reponse)
                self.assertEqual(sorted(a["genre"] for a in pris), ["noms", "serveur"])

    def test_un_numero_hors_liste_annule_tout_le_choix(self):
        """Écarter le numéro inconnu et garder les autres ferait passer un
        doigt qui a glissé pour une décision, sans un mot."""
        for reponse in ("1 9", "1,x", "0"):
            with self.subTest(reponse=reponse):
                pris, imprime = self.granulaire(reponse)
                self.assertIsNone(pris)
                self.assertIn(t("Command not found !"), imprime)

    def test_une_saisie_vide_ne_retient_rien(self):
        pris, imprime = self.granulaire("  ")
        self.assertEqual(pris, [])
        self.assertNotIn(t("Command not found !"), imprime)

    def poser(self, articles, executer):
        """Rend (succès rendu par _llm_transfert_poser, impressions)."""
        from script.todo import erplibre_target
        from script.todo.todo import TODO

        todo = TODO()
        cible = erplibre_target.Cible("cible-1", self.ALIAS, self.CHEMIN)
        with (
            patch.object(TODO, "_cible_executer", side_effect=executer),
            patch("builtins.print") as mock_print,
        ):
            reussi = todo._llm_transfert_poser(cible, articles)
        imprime = " ".join(str(c.args[0]) for c in mock_print.call_args_list if c.args)
        return reussi, imprime

    def serveur(self):
        from script.todo.assistant import servers

        return servers.Server(
            handle="llm-1",
            label="Forge",
            host="forge.invalid",
            port=8000,
            software="vllm",
            model="m",
            hosting="lan",
            secret_ref="",
        )

    def test_une_fusion_ratee_rend_faux_et_dit_la_raison(self):
        """La dernière ligne de la trace porte l'exception ; son en-tête ne
        dit rien."""
        trace = (
            "Traceback (most recent call last):\n"
            '  File "<string>", line 33, in <module>\n'
            "ValueError: une raison inventée\n"
        )
        reussi, imprime = self.poser(
            [{"genre": "serveur", "valeur": self.serveur()}],
            lambda c, b, e="", **k: (1, "", trace),
        )
        self.assertFalse(reussi)
        self.assertIn("ValueError: une raison inventée", imprime)
        self.assertNotIn("Traceback", imprime)

    def test_une_raison_ne_montre_aucune_adresse(self):
        """L'écran promet des comptes et des noms de commande : la raison
        d'un ssh raté y arrive avec l'adresse qu'il n'a pas jointe masquée.
        Adresses des blocs documentaires."""
        for erreur, adresse in (
            (
                "ssh: connect to host 203.0.113.9 port 22: Connection refused\n",
                "203.0.113.9",
            ),
            ("ssh: connect to host 2001:db8::9 port 22: Timed out\n", "2001:db8::9"),
        ):
            with self.subTest(adresse):
                reussi, imprime = self.poser(
                    [{"genre": "serveur", "valeur": self.serveur()}],
                    lambda c, b, e="", **k: (255, "", erreur),
                )
                self.assertFalse(reussi)
                self.assertNotIn(adresse, imprime)
                self.assertIn(f"connect to host {t('<address>')} port 22", imprime)

    def test_un_prive_mal_forme_se_dit_en_phrase(self):
        from script.todo.assistant import transfert

        reussi, imprime = self.poser(
            [{"genre": "serveur", "valeur": self.serveur()}],
            lambda c, b, e="", **k: (1, "", f"{transfert.FORME}\n"),
        )
        self.assertFalse(reussi)
        self.assertNotIn(transfert.FORME, imprime)
        self.assertIn(
            t(
                "the target's private configuration is not in the expected"
                " form — nothing was written"
            ),
            imprime,
        )

    def test_un_seul_article_rate_suffit_a_rendre_faux(self):
        """Les serveurs écrits, la liste des noms ratée : la pose rend faux."""
        import tempfile

        from script.todo.assistant import transfert

        def executer(c, bloc, e="", **k):
            if "noms_interdits" in bloc:
                return (1, "", "mv: une erreur inventée\n")
            return (0, f"{transfert.AJOUTES} 1\n{transfert.FUSION_OK}\n", "")

        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
            fh.write("fonderie-exemple\n")
            liste = fh.name
        self.addCleanup(os.unlink, liste)
        with patch("script.lib_identifiant.NOMS_INTERDITS", liste):
            reussi, imprime = self.poser(
                [
                    {"genre": "serveur", "valeur": self.serveur()},
                    {"genre": "noms", "valeur": None},
                ],
                executer,
            )
        self.assertFalse(reussi)
        self.assertIn("mv: une erreur inventée", imprime)

    def test_une_pose_complete_rend_vrai(self):
        from script.todo.assistant import transfert

        reussi, _ = self.poser(
            [{"genre": "serveur", "valeur": self.serveur()}],
            lambda c, b, e="", **k: (
                0,
                f"{transfert.AJOUTES} 1\n{transfert.FUSION_OK}\n",
                "",
            ),
        )
        self.assertTrue(reussi)

    def test_la_pose_dit_ce_qui_a_ete_garde(self):
        """Les lignes marquées du bloc arrivent à l'écran : une commande
        gardée ou absente se dit, par son nom de gabarit."""
        from script.todo import erplibre_target
        from script.todo.assistant import transfert
        from script.todo.todo import TODO

        todo = TODO()
        cible = erplibre_target.Cible("cible-1", self.ALIAS, self.CHEMIN)
        sortie = (
            f"{transfert.GARDE} commit\n{transfert.POSE} plan\n"
            f"{transfert.ABSENT} revue\n"
        )
        with (
            patch.object(TODO, "_cible_executer", return_value=(0, sortie, "")),
            patch("builtins.print") as mock_print,
        ):
            todo._llm_transfert_claude(cible)
        imprime = " ".join(str(c.args[0]) for c in mock_print.call_args_list if c.args)
        self.assertIn("/commit", imprime)
        self.assertIn(t("already there, kept"), imprime)
        self.assertIn("/plan", imprime)
        self.assertIn(t("missing from the target checkout"), imprime)


class ClesDeTraduction(unittest.TestCase):
    """Ce qu'une clé manquante coûte : du texte anglais brut à l'écran."""

    def test_chaque_cle_du_menu_est_declaree(self):
        from script.todo.todo_i18n import TRANSLATIONS

        cles = cles_de_traduction(MENU)
        self.assertTrue(cles, "aucune clé t() trouvée dans le menu")
        manquantes = sorted(c for c in cles if c not in TRANSLATIONS)
        self.assertEqual(manquantes, [])

    def test_chaque_commande_annoncee_est_traduite(self):
        """« /? » imprime l'aide de chaque commande servie : une aide non
        traduite s'y afficherait en anglais au milieu du français."""
        from script.todo.assistant.chat import COMMANDS
        from script.todo.assistant_menu import COMMANDES_PHASE_1
        from script.todo.todo_i18n import TRANSLATIONS

        self.assertTrue(COMMANDES_PHASE_1)
        for nom in COMMANDES_PHASE_1:
            self.assertIn(nom, COMMANDS)
            self.assertIn(COMMANDS[nom], TRANSLATIONS)


class JournalDuTransport(unittest.TestCase):
    """La conversation ne doit pas être coupée par des lignes de journal.

    `todo.py` pose un gestionnaire sur le logger racine à l'import, et le
    transport HTTP journalise chaque requête en INFO : sans réglage, une ligne
    « HTTP Request: POST … » paraît à chaque réponse du modèle.
    """

    def test_le_transport_du_client_openai_est_silencieux(self):
        """Le nom du transport n'est pas stable : le venv porte `httpx` ET
        `httpx2`, et c'est la version du client `openai` qui décide lequel
        émet. Ce test part du transport RÉELLEMENT importé, pour tomber en
        rouge le jour où le client en change plutôt que de laisser la ligne
        revenir en silence."""
        import logging

        from script.todo.assistant_menu import AssistantMenuMixin

        AssistantMenuMixin._llm_quiet_http()

        import types

        import openai._base_client as base

        # Le client importe son transport sous le nom du paquet, qui est
        # justement ce qui change : on cherche donc tout module dont le nom
        # de tête commence par « httpx », plutôt qu'un attribut fixe.
        noms = {
            valeur.__name__.split(".")[0]
            for valeur in vars(base).values()
            if isinstance(valeur, types.ModuleType)
            and valeur.__name__.split(".")[0].startswith("httpx")
        }
        self.assertTrue(noms, "aucun transport httpx dans le client openai")
        for nom in sorted(noms):
            self.assertGreaterEqual(
                logging.getLogger(nom).getEffectiveLevel(),
                logging.WARNING,
                f"le logger « {nom} » parlerait pendant la conversation",
            )

    def test_les_deux_transports_connus_sont_nommes(self):
        import logging

        from script.todo.assistant_menu import AssistantMenuMixin

        AssistantMenuMixin._llm_quiet_http()
        for nom in ("httpx", "httpx2"):
            self.assertGreaterEqual(
                logging.getLogger(nom).getEffectiveLevel(), logging.WARNING
            )


class Balayage(unittest.TestCase):
    """Ce que le balayage doit atteindre, et ce qu'il ne doit pas taire.

    Un serveur vit souvent sur un réseau que la machine ne PORTE pas,
    joignable par la passerelle. Les deux mécanismes qui semblaient couvrir ce
    cas ne le couvrent pas : la saisie d'une adresse ne prend qu'un hôte, et
    la table de voisinage est link-local, donc elle ne connaît jamais un hôte
    routé. Sans réseau saisi à la main, un tel serveur est hors d'atteinte.
    """

    def _todo(self):
        from script.todo.todo import TODO

        todo = TODO()
        todo._llm_session = {
            "serveur": None,
            "sonde": [],
            "confirmes": set(),
        }
        return todo

    def test_un_reseau_non_porte_est_balayable(self):
        """Aucune interface ne porte ce préfixe, et il doit être planifiable
        quand même : c'est le cas d'un CLI qui tourne dans une VM, dont le
        « réseau local » est celui de l'hyperviseur."""
        from script.todo.assistant import discover as llm_disc

        todo = self._todo()
        vus = {}
        with (
            patch.object(llm_disc, "local_networks", return_value=[]),
            patch.object(llm_disc, "run_ip", return_value=""),
            patch.object(todo, "_qemu_host_addresses", staticmethod(lambda: set())),
            patch.object(
                todo,
                "_llm_probe_and_keep",
                lambda adresses, **kw: vus.update({"n": len(adresses), "kw": kw}),
            ),
            patch("click.prompt", side_effect=["198.51.100.0/24", "o"]),
        ):
            todo._llm_search_cidr()
        self.assertEqual(vus.get("n"), 254)
        self.assertEqual(vus["kw"]["cible"], "198.51.100.0/24")
        self.assertFalse(vus["kw"]["restreint"])

    def test_le_defaut_est_le_reseau_entier_pas_les_hotes_deja_vus(self):
        """Rétrécir par défaut se retourne : la table de voisinage ne porte
        souvent que la passerelle, le balayage tombe à une adresse, et le
        résumé annonce un réseau vide là où une seule adresse a été vue."""
        from script.todo.assistant import discover as llm_disc

        todo = self._todo()
        vus = {}
        voisinage = "198.51.100.1 dev lien0 lladdr aa:bb:cc:dd:ee:01 REACHABLE"
        with (
            patch.object(llm_disc, "run_ip", return_value=voisinage),
            patch.object(todo, "_qemu_host_addresses", staticmethod(lambda: set())),
            patch.object(
                todo,
                "_llm_probe_and_keep",
                lambda adresses, **kw: vus.update({"n": len(adresses), "kw": kw}),
            ),
            patch("click.prompt", side_effect=["o"]),
        ):
            todo._llm_sweep_cidr("198.51.100.0/24")
        self.assertEqual(vus.get("n"), 254)
        self.assertFalse(vus["kw"]["restreint"])

    def test_la_lettre_v_restreint_et_le_dit(self):
        from script.todo.assistant import discover as llm_disc

        todo = self._todo()
        vus = {}
        voisinage = "198.51.100.1 dev lien0 lladdr aa:bb:cc:dd:ee:01 REACHABLE"
        with (
            patch.object(llm_disc, "run_ip", return_value=voisinage),
            patch.object(todo, "_qemu_host_addresses", staticmethod(lambda: set())),
            patch.object(
                todo,
                "_llm_probe_and_keep",
                lambda adresses, **kw: vus.update({"n": len(adresses), "kw": kw}),
            ),
            patch("click.prompt", side_effect=["v"]),
        ):
            todo._llm_sweep_cidr("198.51.100.0/24")
        self.assertEqual(vus.get("n"), 1)
        self.assertTrue(vus["kw"]["restreint"])

    def test_un_balayage_restreint_sans_trouvaille_le_dit(self):
        """« Aucun serveur sur ce /24 » après une adresse regardée est un
        faux négatif présenté comme un fait."""
        import io
        from contextlib import redirect_stdout

        from script.todo.assistant import discover as llm_disc

        todo = self._todo()
        sortie = io.StringIO()
        with (
            patch.object(llm_disc, "sweep", return_value=[]),
            redirect_stdout(sortie),
        ):
            todo._llm_probe_and_keep(
                ["198.51.100.1"], cible="198.51.100.0/24", restreint=True
            )
        texte = sortie.getvalue()
        self.assertIn(t("Only part of that network was swept."), texte)

    def test_un_balayage_complet_sans_trouvaille_ne_le_dit_pas(self):
        import io
        from contextlib import redirect_stdout

        from script.todo.assistant import discover as llm_disc

        todo = self._todo()
        sortie = io.StringIO()
        with (
            patch.object(llm_disc, "sweep", return_value=[]),
            redirect_stdout(sortie),
        ):
            todo._llm_probe_and_keep(["198.51.100.1"], cible="198.51.100.0/24")
        self.assertNotIn(t("Only part of that network was swept."), sortie.getvalue())

    def _probe_simule(self, touches, collect):
        """La sortie et les trouvailles de `_llm_probe_and_keep` quand le
        balayage rend `touches` et que `collect` répond à la place du réseau.

        `identify` est remplacé par un double qui reconnaît tout port sauf
        9 : la ligne « non identifié » s'intercale ainsi entre deux lignes
        « → » et l'ordre se lit dans la sortie."""
        import io
        import types
        from contextlib import redirect_stdout

        from script.todo.assistant import discover as llm_disc
        from script.todo.assistant import fingerprint as llm_fp

        def identifier(corps, port, host):
            logiciel = "" if port == 9 else f"logiciel-{port}"
            return types.SimpleNamespace(software=logiciel, version="1", models=[])

        todo = self._todo()
        gardes = []
        sortie = io.StringIO()
        with (
            patch.object(llm_disc, "sweep", return_value=touches),
            patch.object(llm_fp, "collect", side_effect=collect),
            patch.object(llm_fp, "identify", side_effect=identifier),
            # `tunnels` reste hors de la capture : ces touches n'en montent aucun.
            patch.object(
                todo,
                "_llm_keep",
                side_effect=lambda trouves, tunnels=(), declares=(): gardes.append(
                    trouves
                ),
            ),
            redirect_stdout(sortie),
        ):
            todo._llm_probe_and_keep(["198.51.100.1"])
        return sortie.getvalue(), gardes

    def test_les_collectes_se_chevauchent_et_s_affichent_dans_l_ordre(self):
        """La barrière ne s'ouvre que si les trois collectes attendent EN
        MÊME TEMPS, ce qu'une boucle en série ne fait jamais. La première
        touche finit la dernière : la sortie suit pourtant l'ordre des
        touches."""
        import threading

        touches = [
            ("198.51.100.1", 1),
            ("198.51.100.1", 9),
            ("198.51.100.2", 3),
        ]
        barriere = threading.Barrier(len(touches), timeout=5)
        autres_finies = threading.Semaphore(0)

        def collect(adresse, port, budget):
            barriere.wait()
            if port == 1:
                for _ in range(len(touches) - 1):
                    self.assertTrue(autres_finies.acquire(timeout=5))
            else:
                autres_finies.release()
            return {"port": port}

        texte, gardes = self._probe_simule(touches, collect)
        lignes = [
            ligne for ligne in texte.splitlines() if ligne.startswith(("  →", "  ⚠"))
        ]
        self.assertEqual(len(lignes), 3)
        self.assertIn("198.51.100.1:1 · logiciel-1", lignes[0])
        self.assertIn("198.51.100.1:9", lignes[1])
        self.assertIn("198.51.100.2:3 · logiciel-3", lignes[2])
        self.assertEqual(
            [(a, p) for a, p, _e in gardes[0]],
            [("198.51.100.1", 1), ("198.51.100.2", 3)],
        )

    def test_ctrl_c_pendant_la_collecte_interrompt_sans_proposer(self):
        """Un Ctrl+C reçu pendant la collecte ramène au menu : rien n'est
        proposé à garder, et la fin s'annonce comme une interruption."""
        touches = [("198.51.100.1", 1), ("198.51.100.1", 3)]
        texte, gardes = self._probe_simule(
            touches, lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt)
        )
        self.assertIn(t("answer interrupted"), texte)
        self.assertEqual(gardes, [])

    def test_plus_large_qu_un_slash24_est_refuse(self):
        from script.todo.assistant import discover as llm_disc

        todo = self._todo()
        appels = []
        with (
            patch.object(todo, "_qemu_host_addresses", staticmethod(lambda: set())),
            patch.object(llm_disc, "run_ip", return_value=""),
            patch.object(todo, "_llm_probe_and_keep", lambda *a, **k: appels.append(a)),
            patch("click.prompt", side_effect=[]),
        ):
            todo._llm_sweep_cidr("10.0.0.0/8")
        self.assertEqual(appels, [])


class ReglagesDuBalayage(unittest.TestCase):
    """Les réglages viennent des préférences, et une valeur abîmée n'y passe
    pas.

    Le délai est le seul réglage du balayage qui fabrique des faux négatifs :
    sous mille connexions simultanées, un hôte joignable en une milliseconde
    se manque à cinq centièmes de délai. Une valeur illisible ou négative doit
    donc retomber sur le défaut du module, jamais s'appliquer.
    """

    def test_les_prefs_sont_passees_au_balayage(self):
        from script.todo import todo_prefs
        from script.todo.assistant_menu import AssistantMenuMixin

        with patch.object(
            todo_prefs,
            "get",
            lambda cle, defaut=None: {
                "assistant_sweep_workers": 64,
                "assistant_sweep_timeout": 0.75,
            }[cle],
        ):
            reglages = AssistantMenuMixin._llm_sweep_tuning()
        self.assertEqual(reglages, {"workers": 64, "timeout": 0.75})

    def test_une_valeur_illisible_retombe_sur_le_defaut_du_module(self):
        from script.todo import todo_prefs
        from script.todo.assistant_menu import AssistantMenuMixin

        for mauvais in ("beaucoup", None, -1, 0):
            with patch.object(todo_prefs, "get", lambda cle, defaut=None: mauvais):
                reglages = AssistantMenuMixin._llm_sweep_tuning()
            self.assertNotIn("workers", reglages, f"accepté : {mauvais!r}")
            self.assertNotIn("timeout", reglages, f"accepté : {mauvais!r}")

    def test_le_defaut_du_module_ne_suit_pas_le_nombre_de_coeurs(self):
        """Dimensionner par cœurs est l'erreur que ce module refuse : ces
        fils attendent le réseau. Le plafond réel est le nombre de sondes,
        que le balayage applique lui-même."""
        import os

        from script.todo.assistant import discover as llm_disc

        self.assertNotEqual(llm_disc.MAX_WORKERS, os.cpu_count())
        self.assertGreaterEqual(llm_disc.MAX_WORKERS, 1024)
        self.assertNotIn("cpu_count", _source_de_la_decouverte())

    def test_les_prefs_declarent_les_deux_reglages(self):
        from script.todo import todo_prefs

        for cle in ("assistant_sweep_workers", "assistant_sweep_timeout"):
            self.assertIn(cle, todo_prefs.DEFAULTS)


def _source_de_la_decouverte():
    chemin = os.path.join(RACINE, "script", "todo", "assistant", "discover.py")
    with open(chemin) as fichier:
        return fichier.read()


class SessionsClaudeCode(unittest.TestCase):
    """Le câblage de la phase 4, sous « Assistant › IA » et non sous le LLM.

    Une session est un processus adressé par identifiant ; un serveur est un
    hôte adressé par port. Les mêler dans une liste numérotée ferait partager
    des numéros à deux modèles mentaux, et toutes les entrées Claude vivent
    déjà sous ce menu-là.
    """

    def test_todo_expose_le_sous_menu_des_sessions(self):
        from script.todo.todo import TODO

        self.assertTrue(hasattr(TODO, "prompt_claude_sessions"))

    def test_l_etiquette_de_fil_d_ariane_existe(self):
        from script.todo.todo import TODO

        self.assertEqual(TODO._MENU_LABELS.get("prompt_claude_sessions"), "Claude Code")

    def _entrees(self):
        """Les entrées affichées par « Assistant › IA », dans l'ordre.

        Le rang d'une entrée n'est PAS écrit dans le test : une section de
        plus le décale, et trois passes de cette fonctionnalité l'ont décalé
        trois fois. Il est donc DÉRIVÉ de l'écran, et le test affirme ce qui
        compte — l'entrée qui montre telle chose appelle telle méthode.
        """
        from script.todo.todo import TODO

        capture = []

        def fausse_aide(self, choices):
            capture.extend(choices)
            return ""

        todo = TODO()
        # Les comptes affichés à côté des entrées interrogent la machine :
        # sans ces coutures, chaque test lance « claude agents --json » et
        # ouvre la base d'Open Code. Un test qui dépend de ce qui tourne chez
        # celui qui le lance ne mesure plus le câblage du menu.
        with (
            patch.object(TODO, "fill_help_info", fausse_aide),
            patch("script.todo.assistant.claude_sessions.fleet", return_value=[]),
            patch(
                "script.todo.assistant.harness.opencode.lire_base",
                return_value=[],
            ),
            patch("script.todo.assistant.agents.disque.mesurer", return_value=[]),
            patch(
                "script.todo.assistant.agents.pose.etat",
                return_value={"global": ("/g", []), "depot": ("/d", [])},
            ),
            patch(
                "script.todo.assistant.agents.pose.anciennes_formes",
                return_value={},
            ),
            patch(
                "script.todo.assistant.agents.pose.introuvables",
                return_value={},
            ),
            patch("script.todo.assistant.agents.mcp.declares", return_value=[]),
            patch("click.prompt", side_effect=["0"]),
            patch("script.todo.todo_telemetry.record"),
        ):
            todo.prompt_assistant_ia()
        return [c["prompt_description"] for c in capture if "section" not in c]

    def _rang(self, morceau):
        """Le numéro de l'entrée qui porte ce morceau de libellé."""
        for rang, libelle in enumerate(self._entrees(), start=1):
            if morceau in libelle:
                return rang
        raise AssertionError(f"aucune entrée ne porte « {morceau} »")

    def _dispatche(self, morceau, cible, *, temoin=None):
        """L'entrée qui porte `morceau` appelle-t-elle `cible` ?

        `temoin` nomme une méthode qui ne doit PAS partir, sans quoi un test
        vert ne dirait rien d'un dispatch qui appelle tout.
        """
        from script.todo.todo import TODO

        chiffre = str(self._rang(morceau))
        todo = TODO()
        with (
            patch.object(TODO, cible) as mock_cible,
            patch.object(TODO, temoin or "prompt_execute_rtk") as mock_temoin,
            patch("script.todo.assistant.claude_sessions.fleet", return_value=[]),
            patch(
                "script.todo.assistant.harness.opencode.lire_base",
                return_value=[],
            ),
            patch("script.todo.assistant.agents.disque.mesurer", return_value=[]),
            patch(
                "script.todo.assistant.agents.pose.etat",
                return_value={"global": ("/g", []), "depot": ("/d", [])},
            ),
            patch(
                "script.todo.assistant.agents.pose.anciennes_formes",
                return_value={},
            ),
            patch(
                "script.todo.assistant.agents.pose.introuvables",
                return_value={},
            ),
            patch("script.todo.assistant.agents.mcp.declares", return_value=[]),
            patch("click.prompt", side_effect=[chiffre, "0"]),
            patch("script.todo.todo_telemetry.record"),
        ):
            todo.prompt_assistant_ia()
        mock_cible.assert_called_once_with()
        mock_temoin.assert_not_called()

    def test_le_harnais_claude_ouvre_ses_sessions(self):
        self._dispatche("Claude Code", "prompt_claude_sessions")

    def test_la_telemetrie_ouvre_la_tui(self):
        self._dispatche(t("Agent telemetry (TUI)"), "_agents_telemetrie")

    def test_les_hooks_ouvrent_leur_ecran(self):
        self._dispatche(t("Telemetry hooks"), "_agents_hooks")

    def test_le_disque_ouvre_son_ecran(self):
        self._dispatche(t("Disk and cleanup"), "_agents_disque")

    def test_les_greffons_au_milieu_de_la_chaine(self):
        """Le milieu de la chaîne : c'est là qu'un décalage se cache."""
        self._dispatche(
            t("Claude Code plugins - marketplaces and ERPLibre list"),
            "prompt_execute_claude_plugins",
        )

    def test_la_derniere_de_l_outillage_reste_joignable(self):
        """Un décalage d'un cran la rendrait injoignable."""
        self._dispatche(
            t("Add an automation with Claude in todo.py"),
            "_claude_add_automation",
        )

    def test_la_derniere_entree_ouvre_l_installation(self):
        """La dernière entrée : un décalage d'un cran la rendrait injoignable."""
        self._dispatche(t("Install a harness…"), "_ia_installation")
        self.assertEqual(len(self._entrees()), self._rang(t("Install a harness…")))

    def test_l_installation_vient_apres_tout_le_reste(self):
        """En fin de menu, elle ne décale aucun numéro existant."""
        self.assertEqual(
            self._rang(t("Add an automation with Claude in todo.py")) + 1,
            self._rang(t("Install a harness…")),
        )

    def test_seuls_les_harnais_mesures_sont_en_tete(self):
        """Un harnais qu'aucun écran ne sait ouvrir, Hermes le premier, est
        sous « Autres harnais… », que son compte inclut."""
        from script.todo.assistant.harness import registre as reg

        entrees = self._entrees()
        # La section Agents seule : plus bas, une entrée de l'outillage
        # nomme aussi Claude Code.
        agents = entrees[: self._rang(t("Other harnesses…")) - 1]
        for harnais in reg.HARNAIS:
            with self.subTest(harnais=harnais.cle):
                en_tete = any(harnais.nom in e for e in agents)
                self.assertEqual(harnais.verifie, en_tete)
        autres = sum(1 for h in reg.HARNAIS if not h.verifie)
        self.assertIn(f"{t('Other harnesses…')}  ({autres})", entrees)

    def test_un_numero_au_dela_de_la_liste_ne_lance_rien(self):
        """Les deux listes se construisent ensemble ; rien ne doit dépasser."""
        from script.todo.todo import TODO

        todo = TODO()
        au_dela = str(len(self._entrees()) + 1)
        with (
            patch.object(TODO, "_agents_telemetrie") as mock,
            patch("script.todo.assistant.claude_sessions.fleet", return_value=[]),
            patch(
                "script.todo.assistant.harness.opencode.lire_base",
                return_value=[],
            ),
            patch("script.todo.assistant.agents.disque.mesurer", return_value=[]),
            patch(
                "script.todo.assistant.agents.pose.etat",
                return_value={"global": ("/g", []), "depot": ("/d", [])},
            ),
            patch(
                "script.todo.assistant.agents.pose.anciennes_formes",
                return_value={},
            ),
            patch(
                "script.todo.assistant.agents.pose.introuvables",
                return_value={},
            ),
            patch("script.todo.assistant.agents.mcp.declares", return_value=[]),
            patch("click.prompt", side_effect=[au_dela, "0"]),
            patch("script.todo.todo_telemetry.record"),
        ):
            todo.prompt_assistant_ia()
        mock.assert_not_called()

    def test_le_sous_menu_s_ouvre_sans_aucune_session(self):
        """Une machine sans Claude Code n'est pas une panne du menu."""
        from script.todo.todo import TODO

        todo = TODO()
        with (
            patch("script.todo.assistant.claude_sessions.fleet", return_value=[]),
            patch("click.prompt", side_effect=["0"]),
            patch("script.todo.todo_telemetry.record"),
        ):
            todo.prompt_claude_sessions()

    def test_un_claude_absent_est_un_message_pas_un_plantage(self):
        import io
        from contextlib import redirect_stdout

        from script.todo.todo import TODO

        todo = TODO()
        sortie = io.StringIO()
        with patch("shutil.which", return_value=None), redirect_stdout(sortie):
            todo._claude_questionner([])
            todo._claude_reprendre([])
        self.assertIn(t("claude is not on the PATH."), sortie.getvalue())

    def test_aucune_session_a_reprendre_le_dit(self):
        import io
        from contextlib import redirect_stdout

        from script.todo.todo import TODO

        todo = TODO()
        sortie = io.StringIO()
        with (
            patch("shutil.which", return_value="/usr/bin/claude"),
            patch("click.prompt", side_effect=["0"]),
            redirect_stdout(sortie),
        ):
            todo._claude_reprendre([])
        self.assertIn(t("No session on this machine."), sortie.getvalue())


class LesAgentsDetaches(unittest.TestCase):
    """Ce que « un agent d'arrière-plan » veut dire, et ce que ça exclut.

    La flotte réunit deux sources qui ne disent pas la même chose : le
    registre annonce ce qui TOURNE, un balayage des transcriptions annonce ce
    qui se REPREND. Une session dormante n'a donc ni genre ni processus, et
    la compter comme un agent détaché affichait « 1 agent » sur une machine
    qui n'en portait aucun — ce que seul le pilotage de l'écran a montré.
    """

    def _detaches(self, *sessions):
        from script.todo.assistant_menu import AssistantMenuMixin

        return AssistantMenuMixin._claude_detaches(list(sessions))

    def _session(self, cle, kind, live):
        from script.todo.assistant.claude_sessions import Session

        return Session(session_id=cle, kind=kind, live=live)

    def test_a_live_background_agent_counts(self):
        detaches = self._detaches(self._session("a", "background", True))
        self.assertEqual([s.session_id for s in detaches], ["a"])

    def test_a_terminal_never_counts(self):
        """Proposer « arrêter » sur la fenêtre où l'on travaille serait un
        piège, et c'est le genre qui l'écarte."""
        self.assertEqual(self._detaches(self._session("a", "interactive", True)), [])

    def test_a_dormant_session_is_not_an_agent(self):
        """Ni genre ni processus : c'est un fichier, pas un agent."""
        self.assertEqual(self._detaches(self._session("a", "", False)), [])

    def test_an_exited_background_agent_is_not_listed_either(self):
        """Il existe — `rm` sait encore nettoyer son arbre — mais il faut
        `claude agents --all` pour le voir, et la flotte ne le demande pas."""
        self.assertEqual(self._detaches(self._session("a", "background", False)), [])

    def test_the_order_of_the_fleet_is_kept(self):
        detaches = self._detaches(
            self._session("a", "interactive", True),
            self._session("b", "background", True),
            self._session("c", "detached", True),
        )
        self.assertEqual([s.session_id for s in detaches], ["b", "c"])


class LeCablageDesAgents(unittest.TestCase):
    """Les trois entrées d'arrière-plan mènent-elles où elles disent ?"""

    def _dispatche(self, chiffre, cible):
        from script.todo.todo import TODO

        todo = TODO()
        with (
            patch.object(TODO, cible) as mock_cible,
            patch.object(TODO, "_claude_questionner") as mock_temoin,
            patch("script.todo.assistant.claude_sessions.fleet", return_value=[]),
            patch("click.prompt", side_effect=[chiffre, "0"]),
            patch("script.todo.todo_telemetry.record"),
        ):
            todo.prompt_claude_sessions()
        mock_cible.assert_called_once_with()
        mock_temoin.assert_not_called()

    def test_quatre_attache(self):
        self._dispatche("4", "_claude_attacher")

    def test_cinq_lit_le_journal(self):
        self._dispatche("5", "_claude_journal")

    def test_six_gere(self):
        self._dispatche("6", "_claude_gerer")


class LActionSurUnAgentCiteSesMots(unittest.TestCase):
    """La ligne d'une action part dans un shell : l'identifiant y est cité.

    Il vient tel quel du listage de l'outil. Non cité, un caractère du shell
    qu'il porterait ferait lancer une autre commande que celle demandée.
    """

    def test_the_handle_reaches_the_shell_as_one_word(self):
        import shlex

        from script.todo.assistant import claude_sessions as cs
        from script.todo.todo import TODO

        session = cs.Session(
            session_id="aaaaaaaa-1111-4111-8111-111111111111",
            court="ab;cd ef",
            kind="background",
            live=True,
        )
        todo = TODO()
        lignes = []
        todo.execute = unittest.mock.Mock()
        todo.execute.exec_command_live.side_effect = lambda c, **k: lignes.append(c)
        todo._claude_lancer_action("stop", session)
        (ligne,) = lignes
        self.assertEqual(shlex.split(ligne), ["claude", "stop", "ab;cd ef"])


class LaPoseDUnHarnaisAbsent(unittest.TestCase):
    """Un harnais absent OFFRE sa pose au lieu de constater son absence.

    Le message précédent disait « l'installer le fait apparaître de
    lui-même » sans donner le moyen de le faire : un cul-de-sac poli.
    """

    def _ecran(self, harnais, reponse, *, table=None):
        """Ouvrir l'écran d'un harnais ABSENT et rendre (sortie, poses).

        `poses` recueille les binaires réellement passés à la routine
        d'installation : c'est elle qui lance un script amont dans un shell,
        donc le test doit prouver qu'elle n'est PAS appelée sans un oui.
        """
        import io
        from contextlib import redirect_stdout
        from unittest.mock import patch

        from script.todo.assistant.harness import registre as reg
        from script.todo.todo import TODO

        todo = TODO()
        etat = reg.Etat(harnais=harnais, chemin="")
        poses = []
        self.passees = []
        sortie = io.StringIO()
        cibles = patch.object(
            TODO,
            "_shell_install_upstream_tool",
            lambda _s, b, pose=None: poses.append(b) or self.passees.append(pose),
        )
        if table is not None:
            pose_connue = patch.object(
                reg, "installation", lambda h, **_: table.get(h.binaire)
            )
        else:
            pose_connue = patch.object(reg, "installation", lambda h, **_: None)
        with (
            cibles,
            pose_connue,
            redirect_stdout(sortie),
            patch("click.prompt", return_value=reponse),
        ):
            todo._harnais_ouvrir(etat)
        return sortie.getvalue(), poses

    HARNAIS = __import__(
        "script.todo.assistant.harness.registre", fromlist=["Harnais"]
    ).Harnais(cle="essai", nom="Essai", icone="🧪", binaire="essai-bin")
    TABLE = {"essai-bin": ("poser-essai --oui", "~/.essai/bin")}

    def test_la_commande_est_affichee_avant_la_question(self):
        """Elle passe un script amont à un shell : un oui donné sans l'avoir
        lue n'est pas un consentement."""
        sortie, _ = self._ecran(self.HARNAIS, "n", table=self.TABLE)
        self.assertIn("poser-essai --oui", sortie)
        self.assertIn(t("This repository knows how to install it:"), sortie)

    def test_un_refus_ne_pose_rien(self):
        _, poses = self._ecran(self.HARNAIS, "n", table=self.TABLE)
        self.assertEqual(poses, [])

    def test_une_reponse_vide_ne_pose_rien(self):
        """Le défaut est NON : une frappe sur entrée n'installe pas."""
        _, poses = self._ecran(self.HARNAIS, "", table=self.TABLE)
        self.assertEqual(poses, [])

    def test_un_oui_pose_ce_binaire_la(self):
        for frappe in ("o", "oui", "y", "YES"):
            with self.subTest(frappe=frappe):
                _, poses = self._ecran(self.HARNAIS, frappe, table=self.TABLE)
                self.assertEqual(poses, ["essai-bin"])

    def test_une_pose_lue_et_non_lancee_ne_se_dit_pas_eprouvee(self):
        from script.todo import dev_tools

        autres = {"essai-bin": self.TABLE["essai-bin"]}
        with patch.dict(dev_tools.AGENTS_AUTRES, autres):
            sortie, _ = self._ecran(self.HARNAIS, "n", table=self.TABLE)
        self.assertIn(
            t("Its official installer, not yet run by this repository:"), sortie
        )
        self.assertNotIn(t("This repository knows how to install it:"), sortie)

    def test_la_pose_lue_au_registre_est_celle_qui_part(self):
        """Un harnais hors de la table des VM se pose par SA commande, lue au
        registre et passée telle quelle à l'installateur."""
        self._ecran(self.HARNAIS, "o", table=self.TABLE)
        self.assertEqual([self.TABLE["essai-bin"]], self.passees)

    def test_une_pose_non_mesuree_le_dit_au_lieu_d_offrir(self):
        """Offrir un bouton lancerait une devinette dans un shell."""
        sortie, poses = self._ecran(self.HARNAIS, "o", table=None)
        self.assertIn(t("This repository has not measured its install."), sortie)
        self.assertEqual(poses, [])

    def test_les_clefs_du_message_sont_traduites(self):
        from script.todo import todo_i18n

        for cle in (
            "This repository knows how to install it:",
            "This repository has not measured its install.",
            "Install it now? (y/n)",
        ):
            self.assertIn(cle, todo_i18n.TRANSLATIONS, cle)
            self.assertTrue(todo_i18n.TRANSLATIONS[cle]["fr"], cle)


class LeHarnaisOpenCode(unittest.TestCase):
    """Le deuxième harnais mesuré, et ce que son écran doit dire.

    Il diffère de Claude Code sur un point que l'écran ne peut pas taire : son
    listage ne voit que le RÉPERTOIRE COURANT. Un écran qui présenterait les
    deux de la même façon annoncerait « aucune séance » à qui en a vingt dans
    le répertoire d'à côté.
    """

    def test_le_registre_le_declare_en_lecture_seule(self):
        """`run` écrit dans l'arbre de travail sans demander : une entrée
        « question libre » qui crée des fichiers serait un piège."""
        from script.todo.assistant.harness import registre as reg

        (harnais,) = [h for h in reg.HARNAIS if h.cle == "opencode"]
        self.assertTrue(harnais.verifie)
        self.assertEqual(harnais.actions, (reg.LISTER,))

    def test_l_etiquette_de_fil_d_ariane_existe(self):
        from script.todo.todo import TODO

        self.assertEqual(TODO._MENU_LABELS.get("prompt_opencode_seances"), "Open Code")

    def test_ouvrir_le_harnais_ouvre_son_ecran(self):
        """Sans branche, le menu annoncerait « aucun adaptateur » sur un
        harnais que le registre vient de déclarer vérifié.

        Le témoin est l'écran de l'AUTRE harnais : sans lui, un aiguillage
        qui appellerait tout passerait pour juste.
        """
        from script.todo.assistant.harness import registre as reg
        from script.todo.todo import TODO

        (harnais,) = [h for h in reg.HARNAIS if h.cle == "opencode"]
        etat = reg.Etat(harnais=harnais, chemin="/ou/que/ce/soit")
        self.assertEqual(etat.verdict, reg.OK)
        with (
            patch.object(TODO, "prompt_opencode_seances") as cible,
            patch.object(TODO, "prompt_claude_sessions") as temoin,
            patch("builtins.print"),
        ):
            TODO()._harnais_ouvrir(etat)
        cible.assert_called_once_with()
        temoin.assert_not_called()

    def _ecran(self, seances, reponses, source="base"):
        """L'écran, piloté sans jamais lancer le binaire ni ouvrir la base."""
        from script.todo.todo import TODO

        sorti = []

        def fausses(interne, *, partout=False):
            return (seances, source)

        with (
            patch.object(TODO, "_opencode_seances", fausses),
            patch.object(TODO, "fill_help_info", lambda self, c: ""),
            patch("click.prompt", side_effect=reponses),
            patch(
                "builtins.print",
                side_effect=lambda *a, **k: sorti.append(" ".join(str(x) for x in a)),
            ),
            patch("script.todo.todo_telemetry.record"),
        ):
            TODO().prompt_opencode_seances()
        return "\n".join(sorti)

    def test_l_ecran_dit_sa_portee_avant_de_lister(self):
        rendu = self._ecran([], ["0"])
        self.assertIn(t("Sessions opened from this directory"), rendu)
        self.assertIn(os.getcwd(), rendu)

    def test_les_trois_vides_ne_disent_pas_la_meme_chose(self):
        """« Aucune » tout court laisserait chercher une panne.

        Trois vides, trois gestes : la machine n'en porte aucune, ce
        répertoire n'en porte aucune, ou le CLI ne sait regarder que là. Seul
        le troisième invite à changer de répertoire.
        """
        self.assertIn(t("None in this directory."), self._ecran([], ["0"]))
        self.assertIn(
            t("None here. The listing sees this directory only."),
            self._ecran([], ["0"], source="cli"),
        )
        self.assertIn(
            t("No Open Code session on this machine."),
            self._ecran([], ["3", "0"]),
        )

    def test_l_ecran_nomme_la_source_qui_a_repondu(self):
        """Les deux ne portent pas la même chose : la base sait sortir du
        répertoire courant, le CLI non."""
        self.assertIn(t("its database"), self._ecran([], ["0"]))
        self.assertIn(t("its command line"), self._ecran([], ["0"], source="cli"))

    def test_le_cli_ne_peut_pas_elargir_et_le_dit(self):
        """Basculer alors que le CLI a répondu afficherait la même liste sous
        un autre titre, ce qui se lit comme un écran cassé."""
        rendu = self._ecran([], ["3", "0"], source="cli")
        self.assertIn(t("The database is not readable."), rendu)
        self.assertNotIn(t("Sessions everywhere on this machine"), rendu)

    def test_une_seance_montre_sa_date_et_jamais_son_titre(self):
        """La date DISTINGUE ; le répertoire, cadré sur le courant, non."""
        from script.todo.assistant.harness import opencode as oc

        seance = oc.Seance(
            identifiant="ses_aaaabbbbccccddddeeeeffff",
            repertoire=os.getcwd(),
            modifie=1_700_000_000_000,
        )
        rendu = self._ecran([seance], ["0"])
        self.assertIn(seance.identifiant, rendu)
        self.assertIn(seance.quand, rendu)
        self.assertNotIn(os.getcwd(), rendu.split("\n", 2)[2])

    def test_un_repertoire_different_reparait(self):
        """C'est le seul cas où la colonne apprend quelque chose."""
        from script.todo.assistant.harness import opencode as oc

        seance = oc.Seance(
            identifiant="ses_aaaabbbbccccddddeeeeffff",
            repertoire="/un/autre/endroit",
            modifie=1_700_000_000_000,
        )
        self.assertIn("/un/autre/endroit", self._ecran([seance], ["0"]))


class LaRetapeNeSOuvrePasSurRien(unittest.TestCase):
    """La garde la plus forte du paquet, et ce qui l'ouvrait sur le vide.

    `claude rm` supprime la séance ET son arbre de travail, et rien ne la
    récupère : l'identifiant se retape donc en entier. Mais un listage qui ne
    porte pas « sessionId » laisse ce champ à "", l'invite affiche « Retape : »
    suivi du vide, et une frappe d'Entrée rendait la comparaison vraie.
    """

    def _retape(self, session_id, frappe):
        from script.todo.assistant import claude_sessions as cs
        from script.todo.todo import TODO

        session = cs.Session(session_id=session_id, court="aaaaaaaa")
        with patch("click.prompt", return_value=frappe), patch("builtins.print"):
            return TODO._claude_retape_id(TODO(), session)

    def test_an_empty_identifier_is_refused_even_on_an_empty_answer(self):
        self.assertFalse(self._retape("", ""))

    def test_an_empty_identifier_is_refused_whatever_is_typed(self):
        self.assertFalse(self._retape("", "aaaaaaaa"))

    def test_the_whole_identifier_still_opens_it(self):
        """Refuser trop retirerait la fonctionnalité."""
        entier = "aaaaaaaa-1111-4111-8111-111111111111"
        self.assertTrue(self._retape(entier, entier))

    def test_the_short_identifier_is_not_enough(self):
        entier = "aaaaaaaa-1111-4111-8111-111111111111"
        self.assertFalse(self._retape(entier, "aaaaaaaa"))


class LaVueDUneSession(unittest.TestCase):
    """`displayable()` fixe ce qu'une session a le droit de montrer.

    L'écran ne lit donc pas la session, il lit cette vue — et une clé qui n'y
    est pas lève un `KeyError` qui remonte jusqu'au CLI. Rien ne le signale à
    l'écriture : les deux vocabulaires se ressemblent, `cwd` du côté de la
    session et `dir` du côté de la vue, et seul le chemin de menu qui touche
    la ligne fautive le découvre. Le test lit donc la SOURCE plutôt que
    d'espérer qu'un test passe par chaque écran.
    """

    def _cles_lues(self):
        """Les clés que la source indexe sur un nom commençant par « vue »."""
        with open(MENU, encoding="utf-8") as fh:
            arbre = ast.parse(fh.read())
        cles = set()
        for noeud in ast.walk(arbre):
            if not isinstance(noeud, ast.Subscript):
                continue
            cible = noeud.value
            if not isinstance(cible, ast.Name) or cible.id != "vue":
                continue
            litteral = _litteral(noeud.slice)
            if litteral is not None:
                cles.add(litteral)
        return cles

    def test_every_key_the_screen_reads_is_one_the_view_produces(self):
        from script.todo.assistant import claude_sessions as cs

        vue = cs.displayable(cs.Session(session_id="a" * 32, pid=1, cwd="/un/depot"))
        lues = self._cles_lues()
        self.assertTrue(lues, "aucune lecture de vue trouvée dans la source")
        self.assertEqual(lues - set(vue), set())


class LeDemasquageNeLevePasUnSecret(unittest.TestCase):
    """Le paquet tient DEUX paliers, et ils ne disent pas la même chose.

    « Masqué » veut dire « ce nom n'est pas déclaré », et se lève à la
    demande — c'est la soupape d'une liste blanche, qui masque par
    construction toute variable neuve et utile. « Secret » veut dire « la
    longueur même est un renseignement », et ne se lève pas. Les confondre
    laisse taper le nom d'une clé d'API pour la voir en clair, ce qui rend
    inutile tout le reste du module.

    Le témoin est inventé, et sa présence dans l'entrée est ce qui prouve
    qu'il ne ressort pas.
    """

    TEMOIN = "valeur-de-secret-qui-ne-doit-pas-sortir"

    def _demander(self, nom):
        """Taper `nom` à l'invite de démasquage. Rend (sorti, dévoilés)."""
        from script.todo.assistant.agents import environnement as env
        from script.todo.todo import TODO

        liste = [
            env.juger("ANTHROPIC_API_KEY", self.TEMOIN),
            env.juger("UNE_INCONNUE", self.TEMOIN),
        ]
        session = collections.namedtuple("S", "pid")(1234)
        demandes = []

        def faux_devoile(pid, quoi):
            demandes.append(quoi)
            return self.TEMOIN

        sorti = []
        with (
            patch("click.prompt", return_value=nom),
            patch(
                "builtins.print",
                side_effect=lambda *a, **k: sorti.append(" ".join(str(x) for x in a)),
            ),
            patch.object(env, "devoile", faux_devoile),
        ):
            TODO._claude_devoiler(TODO(), session, liste, env)
        return "\n".join(sorti), demandes

    def test_a_secret_is_refused_and_never_read(self):
        sorti, demandes = self._demander("ANTHROPIC_API_KEY")
        self.assertEqual(demandes, [])
        self.assertNotIn(self.TEMOIN, sorti)

    def test_the_refusal_says_why(self):
        """« Aucune variable de ce nom » serait faux : elle existe."""
        sorti, _ = self._demander("ANTHROPIC_API_KEY")
        self.assertIn(t("A secret is never unmasked here."), sorti)

    def test_an_ordinary_masked_variable_still_lifts(self):
        """Refuser trop retirerait la soupape, qui a sa raison d'être."""
        sorti, demandes = self._demander("UNE_INCONNUE")
        self.assertEqual(demandes, ["UNE_INCONNUE"])
        self.assertIn(self.TEMOIN, sorti)

    def test_nothing_but_secrets_opens_no_prompt(self):
        """Un secret n'est pas un candidat au démasquage.

        Proposer « démasquer une variable » sur une liste qui n'en compte que
        d'inaccessibles invite à taper un nom pour se faire refuser : la
        soupape ne s'ouvre que s'il y a quelque chose à lever.
        """
        from script.todo.assistant.agents import environnement as env
        from script.todo.todo import TODO

        liste = [env.juger("ANTHROPIC_API_KEY", self.TEMOIN)]
        session = collections.namedtuple("S", "pid")(1234)
        with patch("click.prompt") as invite, patch("builtins.print"):
            TODO._claude_devoiler(TODO(), session, liste, env)
        invite.assert_not_called()


class LEnvironnementNEstLuQueDUnProcessusVivant(unittest.TestCase):
    """Un pid se réemploie, et une session reprenable garde le sien.

    `/proc/<pid>/environ` lu sur une session éteinte montre l'environnement
    d'un AUTRE processus, sous le nom de celle-ci. L'écran demande donc la
    vivacité, que la flotte établit déjà en comparant le moment de démarrage
    du processus, et non la simple présence d'un pid.
    """

    def _contexte(self, *, live):
        from script.todo.assistant import claude_sessions as cs
        from script.todo.assistant.agents import environnement as env
        from script.todo.todo import TODO

        session = cs.Session(session_id="a" * 32, pid=4321, live=live)
        vus = []

        def fausses_variables(pid, **kw):
            vus.append(pid)
            return []

        todo = TODO()
        with (
            patch.object(TODO, "_claude_choisir", return_value=session),
            patch.object(TODO, "_claude_transcription", return_value=""),
            patch.object(TODO, "_claude_environ_bloc"),
            patch.object(env, "variables", fausses_variables),
            patch("builtins.print"),
        ):
            todo._claude_contexte([session])
        return vus

    def test_a_dormant_session_is_not_read(self):
        self.assertEqual(self._contexte(live=False), [])

    def test_a_live_session_is_read(self):
        self.assertEqual(self._contexte(live=True), [4321])


class LePleinEcranNePasseParUnTube(unittest.TestCase):
    """`claude attach` est un programme plein écran.

    Le lanceur ordinaire passe par un tube et lit la sortie : le programme n'y
    trouve pas le terminal qu'il réclame, et l'utilisateur perd l'écran sans
    obtenir la session. La TUI rendait la commande et le menu la lançait par
    cette porte-là, alors que l'entrée équivalente du menu refusait de le
    faire depuis toujours.
    """

    def _lancer(self, avec_terminal=True):
        from script.todo.todo import TODO

        todo = TODO()
        appels = []
        todo.execute.cmd_source_default = "un-terminal" if avec_terminal else ""
        with (
            patch.object(
                todo.execute,
                "exec_command_live",
                side_effect=lambda c, **kw: appels.append((c, kw)),
            ),
            patch("builtins.print") as imprime,
        ):
            todo._ouvrir_plein_ecran("claude attach abcd1234")
        return appels, [str(a) for c in imprime.call_args_list for a in c.args]

    def test_a_terminal_gets_its_own_window(self):
        appels, _ = self._lancer()
        ((commande, options),) = appels
        self.assertEqual(commande, "claude attach abcd1234")
        self.assertTrue(options.get("new_window"))

    def test_without_a_terminal_the_command_is_printed_not_run(self):
        """La lancer là où elle ne survivrait pas ferait perdre l'écran ET la
        session."""
        appels, sorti = self._lancer(avec_terminal=False)
        self.assertEqual(appels, [])
        self.assertTrue(any("claude attach abcd1234" in s for s in sorti))

    def test_the_telemetry_screen_uses_the_same_door(self):
        """La TUI rendait la commande et le menu la passait au tube."""
        from script.todo.todo import TODO

        with (
            patch(
                "script.todo.assistant.agents.tui.run_tui",
                return_value="claude attach abcd1234",
            ),
            patch("script.todo.textual_setup.ensure", return_value=True),
            patch.object(TODO, "_ouvrir_plein_ecran") as porte,
        ):
            TODO()._agents_telemetrie()
        porte.assert_called_once_with("claude attach abcd1234")

    def test_nothing_handed_back_opens_nothing(self):
        from script.todo.todo import TODO

        with (
            patch("script.todo.assistant.agents.tui.run_tui", return_value=None),
            patch("script.todo.textual_setup.ensure", return_value=True),
            patch.object(TODO, "_ouvrir_plein_ecran") as porte,
        ):
            TODO()._agents_telemetrie()
        porte.assert_not_called()


class LaSuppressionDUnServeurNEnRetireQuUn(unittest.TestCase):
    """Deux serveurs peuvent porter la même étiquette.

    Elle retombe sur l'hôte quand le nom est laissé vide, donc deux ports du
    même hôte s'appellent pareil. Le filtre se faisait sur cette étiquette :
    supprimer l'un retirait les deux, et la garde de la retape ne protégeait
    rien puisqu'elle portait sur le même nom.
    """

    def _serveurs(self):
        from script.todo.assistant import servers as llm

        def serveur(handle, label, host, port):
            return llm.Server(
                handle=handle,
                label=label,
                host=host,
                port=port,
                software="ollama",
                model="",
                hosting="local",
                secret_ref="",
            )

        # Deux entrées du MÊME hôte : l'étiquette retombe sur l'hôte quand le
        # nom est laissé vide, donc elles sont homonymes.
        return [
            serveur("a", "198.51.100.1", "198.51.100.1", 11434),
            serveur("b", "198.51.100.1", "198.51.100.1", 8080),
            serveur("c", "autre", "198.51.100.2", 11434),
        ]

    def _supprimer(self, rang, frappe):
        from script.todo.todo import TODO

        gardes = {}
        todo = TODO()
        with (
            patch("click.prompt", side_effect=[rang, frappe]),
            patch(
                "script.todo.assistant.servers.save",
                side_effect=lambda restants, **kw: gardes.setdefault(
                    "restants", list(restants)
                ),
            ),
            patch("script.todo.assistant.servers.assign_handles", side_effect=list),
            patch("builtins.print"),
        ):
            todo._llm_delete_server(self._serveurs())
        return gardes.get("restants")

    def test_only_the_chosen_rank_goes(self):
        restants = self._supprimer("1", "198.51.100.1")
        self.assertEqual(
            [(s.host, s.port) for s in restants],
            [("198.51.100.1", 8080), ("198.51.100.2", 11434)],
        )

    def test_the_homonym_survives(self):
        """C'est tout le défaut : les deux partaient ensemble."""
        restants = self._supprimer("2", "198.51.100.1")
        self.assertEqual(len(restants), 2)
        self.assertIn(11434, [s.port for s in restants])

    def test_a_wrong_retype_sends_nothing(self):
        self.assertIsNone(self._supprimer("1", "pas le nom"))

    def test_a_rank_out_of_bounds_sends_nothing(self):
        for mauvais in ("0", "4", "-1", "x", ""):
            self.assertIsNone(self._supprimer(mauvais, "198.51.100.1"), mauvais)

    def test_the_screen_shows_what_tells_them_apart(self):
        """Sans l'hôte et le port, deux homonymes sont indiscernables."""
        from script.todo.todo import TODO

        sorti = []
        with (
            patch("click.prompt", side_effect=["", ""]),
            patch(
                "builtins.print",
                side_effect=lambda *a, **k: sorti.append(" ".join(map(str, a))),
            ),
        ):
            TODO()._llm_delete_server(self._serveurs())
        rendu = "\n".join(sorti)
        self.assertIn("198.51.100.1:11434", rendu)
        self.assertIn("198.51.100.1:8080", rendu)


class LaCleOpenAINeVaQuAOpenAI(unittest.TestCase):
    """Un `kdbx` nu ne vaut la clé OpenAI que pour api.openai.com.

    Une fiche éditée ou copiée qui le porte pour un autre hôte recevait la
    clé du coffre, en conversation comme dans l'environnement d'Aider.
    """

    def _cle(self, host):
        from script.todo.assistant import servers as llm
        from script.todo.todo import TODO

        serveur = llm.Server(
            handle="server-1",
            label="fiche",
            host=host,
            port=443,
            software="openai",
            model="m",
            hosting="global",
            secret_ref="kdbx",
        )
        todo = TODO()
        with patch.object(todo_module.TODO, "_llm_openai_key", lambda s: "cle-coffre"):
            return todo._llm_server_key(serveur)

    def test_un_autre_hote_ne_recoit_rien(self):
        for host in ("198.51.100.9", "cinabre.invalid", "api.openai.com.invalid"):
            with self.subTest(host):
                self.assertEqual("", self._cle(host))

    def test_api_openai_com_recoit_la_cle_sans_casse_ni_point_final(self):
        for host in ("api.openai.com", "API.OpenAI.com."):
            with self.subTest(host):
                self.assertEqual("cle-coffre", self._cle(host))

    def test_le_repli_distant_recoit_la_cle(self):
        from script.todo.assistant_menu import REPLI_OPENAI
        from script.todo.todo import TODO

        with patch.object(todo_module.TODO, "_llm_openai_key", lambda s: "cle-coffre"):
            self.assertEqual("cle-coffre", TODO()._llm_server_key(REPLI_OPENAI))


class LaPoigneeDuServeurEnUsageSuitSaFiche(unittest.TestCase):
    """Les poignées se rattribuent par le rang ; le serveur en usage suit sa
    FICHE, pas son ancien rang.

    Après le retrait d'une fiche d'avant, la poignée du serveur en usage
    désignait une autre fiche : la marque « en usage » tombait sur la
    mauvaise ligne, et `/model` réécrivait la mauvaise entrée.
    """

    def _registre(self):
        return [
            {
                "label": f"fiche-{rang}",
                "host": "198.51.100.5",
                "port": 11434,
                "software": "ollama",
                "model": f"modele-{rang}",
                "hosting": "lan",
                "secret_ref": "",
            }
            for rang in (1, 2, 3)
        ]

    def _todo(self):
        from script.todo.assistant import servers as llm
        from script.todo.todo import TODO

        self.registre = self._registre()
        todo = TODO()
        todo._llm_session = None
        todo._llm_get_config = lambda keys: [dict(e) for e in self.registre]

        def ecrire(keys, valeur):
            self.registre = [dict(e) for e in valeur]

        todo._llm_set_config = ecrire
        connus = llm.load(get_config=todo._llm_get_config)
        todo._llm_state()["serveur"] = connus[2]
        return todo, connus

    def test_retirer_une_fiche_d_avant_recale_la_poignee(self):
        todo, connus = self._todo()
        with (
            patch("click.prompt", side_effect=["1", "fiche-1"]),
            patch("builtins.print"),
        ):
            todo._llm_delete_server(connus)
        courant = todo._llm_state()["serveur"]
        self.assertEqual("modele-3", courant.model)
        self.assertEqual("server-2", courant.handle)

    def test_model_reecrit_la_fiche_en_usage_et_pas_sa_voisine(self):
        from dataclasses import replace

        todo, connus = self._todo()
        with (
            patch("click.prompt", side_effect=["1", "fiche-1"]),
            patch("builtins.print"),
        ):
            todo._llm_delete_server(connus)
        courant = todo._llm_state()["serveur"]
        todo._llm_remember_model(replace(courant, model="modele-neuf"))
        self.assertEqual(
            ["modele-2", "modele-neuf"], [e["model"] for e in self.registre]
        )

    def test_la_marque_en_usage_tombe_sur_la_bonne_ligne(self):
        todo, connus = self._todo()
        with (
            patch("click.prompt", side_effect=["1", "fiche-1"]),
            patch("builtins.print"),
        ):
            todo._llm_delete_server(connus)
        # Le recalage est neutralisé : la marque seule doit tenir.
        todo._llm_state()["serveur"] = connus[2]
        vu = []

        def prompt(texte, *a, **kw):
            vu.append(texte)
            return "0"

        with (
            patch("click.prompt", prompt),
            patch.object(todo_module.TODO, "_llm_loaded", lambda self, c: {}),
            patch("script.todo.todo_telemetry.record"),
            patch("builtins.print"),
        ):
            todo._llm_servers()
        marquees = [ligne for ligne in vu[0].splitlines() if t("in use") in ligne]
        self.assertEqual(1, len(marquees), vu[0])
        self.assertIn("fiche-3", marquees[0])

    def _marquees(self, todo):
        vu = []

        def prompt(texte, *a, **kw):
            vu.append(texte)
            return "0"

        with (
            patch("click.prompt", prompt),
            patch.object(todo_module.TODO, "_llm_loaded", lambda self, c: {}),
            patch("script.todo.todo_telemetry.record"),
            patch("builtins.print"),
        ):
            todo._llm_servers()
        return [ligne for ligne in vu[0].splitlines() if t("in use") in ligne]

    def test_un_autre_modele_en_usage_garde_la_marque_de_sa_fiche(self):
        """Une séance reprise sur son propre modèle tient un serveur dont le
        modèle n'est pas celui de sa fiche : la fiche reste marquée."""
        from dataclasses import replace

        todo, connus = self._todo()
        todo._llm_state()["serveur"] = replace(connus[2], model="modele-ancien")
        marquees = self._marquees(todo)
        self.assertEqual(1, len(marquees), marquees)
        self.assertIn("fiche-3", marquees[0])

    def test_un_autre_modele_en_usage_suit_sa_fiche_au_retrait(self):
        from dataclasses import replace

        todo, connus = self._todo()
        todo._llm_state()["serveur"] = replace(connus[2], model="modele-ancien")
        with (
            patch("click.prompt", side_effect=["1", "fiche-1"]),
            patch("builtins.print"),
        ):
            todo._llm_delete_server(connus)
        courant = todo._llm_state()["serveur"]
        self.assertEqual(("server-2", "modele-ancien"), (courant.handle, courant.model))

    def test_retirer_sa_fiche_retire_un_autre_modele_en_usage(self):
        from dataclasses import replace

        todo, connus = self._todo()
        todo._llm_state()["serveur"] = replace(connus[2], model="modele-ancien")
        with (
            patch("click.prompt", side_effect=["3", "fiche-3"]),
            patch("builtins.print"),
        ):
            todo._llm_delete_server(connus)
        self.assertIsNone(todo._llm_state()["serveur"])


class LaPurgeDesServeursMuets(unittest.TestCase):
    """Assistant › IA › LLM › Serveurs › Purger les serveurs injoignables.

    La sonde et l'écriture du registre sont remplacées : rien ne part sur le
    réseau, et seul ce que reçoit `save` est lu.
    """

    def _serveurs(self):
        from dataclasses import replace

        from script.todo.assistant import servers as llm_servers

        def serveur(handle, host, port, software="ollama"):
            return llm_servers.Server(
                handle=handle,
                label=f"{software} {host}",
                host=host,
                port=port,
                software=software,
                model="",
                hosting="local",
                secret_ref="",
            )

        return [
            serveur("server-1", "198.51.100.1", 11434),
            serveur("server-2", "198.51.100.2", 8080, "vllm"),
            # Même hôte:port que le deuxième, un autre modèle : deux usages
            # d'une même adresse, et non un doublon.
            replace(serveur("server-3", "198.51.100.2", 8080, "vllm"), model="autre"),
            serveur("server-4", "198.51.100.3", 52415, "exo"),
        ]

    def _purger(
        self, vivants, reponses=("o",), courant=None, connus=None, catalogues=None
    ):
        """Rend (restants sauvés ou None, couples sondés, réglages, sortie).

        `catalogues` donne, par couple hôte:port, les modèles annoncés ; un
        couple absent ne laisse rien lire.
        """
        from types import SimpleNamespace

        from script.todo.assistant import discover as llm_disc
        from script.todo.assistant import fingerprint as llm_fp
        from script.todo.todo import TODO

        catalogues = catalogues or {}

        todo = TODO()
        todo._llm_state()["serveur"] = courant
        reponses = list(reponses)
        gardes, sondes = {}, {}

        def sweep(jobs, **kw):
            sondes["jobs"], sondes["reglages"] = list(jobs), kw
            return [job for job in jobs if job in vivants]

        self.invites = []

        def repondre(invite, *a, **kw):
            self.invites.append(invite)
            return reponses.pop(0)

        sorti = []
        with (
            patch.object(llm_disc, "sweep", side_effect=sweep),
            patch.object(
                llm_fp,
                "collect",
                side_effect=lambda host, port, **kw: (
                    {"couple": (host, port)} if (host, port) in catalogues else {}
                ),
            ),
            patch.object(
                llm_fp,
                "identify",
                side_effect=lambda corps, **kw: SimpleNamespace(
                    models=tuple(catalogues[corps["couple"]])
                ),
            ),
            patch("click.prompt", side_effect=repondre),
            patch(
                "script.todo.assistant.servers.save",
                side_effect=lambda restants, **kw: gardes.setdefault(
                    "restants", list(restants)
                ),
            ),
            # Le registre relu après la purge est celui que le test a sauvé,
            # jamais celui du checkout qui lance la suite.
            patch(
                "script.todo.assistant.servers.load",
                side_effect=lambda **kw: list(gardes.get("restants", [])),
            ),
            patch(
                "builtins.print",
                side_effect=lambda *a, **k: sorti.append(" ".join(map(str, a))),
            ),
        ):
            todo._llm_purge_servers(connus or self._serveurs())
        self.assertEqual([], reponses)
        self.todo = todo
        return gardes.get("restants"), sondes, "\n".join(sorti)

    def test_seuls_les_muets_partent_et_les_poignees_se_renumerotent(self):
        restants, _, sortie = self._purger({("198.51.100.2", 8080)})
        self.assertEqual(
            [("server-1", "198.51.100.2"), ("server-2", "198.51.100.2")],
            [(s.handle, s.host) for s in restants],
        )
        self.assertIn("198.51.100.1:11434", sortie)
        self.assertIn("198.51.100.3:52415", sortie)
        self.assertIn(t("Servers removed: %s") % 2, sortie)

    def test_un_couple_partage_n_est_sonde_qu_une_fois(self):
        _, sondes, _ = self._purger(set(), reponses=("n",))
        self.assertEqual(3, len(sondes["jobs"]))

    def test_le_delai_ne_descend_pas_sous_celui_de_la_purge(self):
        """Le délai du balayage, 0,3 s, ferait passer un serveur lent pour
        mort ; une préférence plus longue est gardée."""
        from script.todo import assistant_menu as menu
        from script.todo.todo import TODO

        _, sondes, _ = self._purger(set(), reponses=("n",))
        self.assertEqual(menu.PURGE_DELAI, sondes["reglages"]["timeout"])
        with patch.object(TODO, "_llm_sweep_tuning", return_value={"timeout": 9.0}):
            _, sondes, _ = self._purger(set(), reponses=("n",))
        self.assertEqual(9.0, sondes["reglages"]["timeout"])

    def test_refuser_ne_retire_rien(self):
        restants, _, sortie = self._purger(set(), reponses=("n",))
        self.assertIsNone(restants)
        self.assertIn(t("Cancelled."), sortie)

    def test_tous_repondent_rien_a_confirmer(self):
        tous = {
            ("198.51.100.1", 11434),
            ("198.51.100.2", 8080),
            ("198.51.100.3", 52415),
        }
        restants, _, sortie = self._purger(tous, reponses=())
        self.assertIsNone(restants)
        self.assertIn(t("Every server answers, as listed."), sortie)

    def test_un_doublon_qui_repond_part_et_le_premier_reste(self):
        from dataclasses import replace

        premier, autre, _, _ = self._serveurs()
        double = replace(premier, handle="server-3", label="seconde fiche")
        tous = {("198.51.100.1", 11434), ("198.51.100.2", 8080)}
        restants, sondes, sortie = self._purger(tous, connus=[premier, autre, double])
        self.assertEqual([premier.label, autre.label], [s.label for s in restants])
        self.assertIn(t("Duplicates of an entry kept:"), sortie)
        self.assertIn("seconde fiche", sortie)
        self.assertNotIn(t("Not answering:"), sortie)
        self.assertIn(t("Servers removed: %s") % 1, sortie)

    def test_muets_et_doublons_partent_sous_une_seule_confirmation(self):
        from dataclasses import replace

        connus = self._serveurs()
        connus.append(replace(connus[1], handle="server-5", label="bis"))
        restants, _, sortie = self._purger({("198.51.100.2", 8080)}, connus=connus)
        self.assertEqual(2, len(restants))
        self.assertIn(
            t("Remove the listed servers (%s)?") % 3, sortie + str(self.invites)
        )

    def test_un_modele_que_le_serveur_n_annonce_plus_part(self):
        """Un vLLM ne sert qu'un modèle : la fiche de l'ancien est périmée."""
        from dataclasses import replace

        premier, autre, _, _ = self._serveurs()
        ancien = replace(autre, handle="server-3", model="ancien:1b")
        neuf = replace(autre, model="neuf:2b")
        couple = ("198.51.100.2", 8080)
        restants, _, sortie = self._purger(
            {couple}, connus=[neuf, ancien], catalogues={couple: ["neuf:2b"]}
        )
        self.assertEqual(["neuf:2b"], [s.model for s in restants])
        self.assertIn(t("Model no longer announced:"), sortie)
        self.assertIn(f"({t('announces')} neuf:2b)", sortie)

    def test_latest_et_la_casse_ne_rendent_pas_une_fiche_perimee(self):
        from dataclasses import replace

        _, autre, _, _ = self._serveurs()
        couple = ("198.51.100.2", 8080)
        fiche = replace(autre, model="Llama3")
        restants, _, sortie = self._purger(
            {couple},
            reponses=(),
            connus=[fiche],
            catalogues={couple: ["llama3:latest"]},
        )
        self.assertIsNone(restants)
        self.assertIn(t("Every server answers, as listed."), sortie)

    def test_un_catalogue_illisible_ou_une_fiche_sans_modele_restent(self):
        from dataclasses import replace

        _, autre, _, _ = self._serveurs()
        lisible = ("198.51.100.2", 8080)
        illisible = ("198.51.100.9", 8080)
        connus = [
            replace(autre, model=""),
            replace(autre, host="198.51.100.9", model="quelconque"),
        ]
        restants, _, _ = self._purger(
            {lisible, illisible},
            reponses=(),
            connus=connus,
            catalogues={lisible: ["autre-chose"]},
        )
        self.assertIsNone(restants)

    def test_un_catalogue_large_garde_un_modele_qui_ne_tourne_pas(self):
        """exo annonce ce qu'il sait charger : sans instance, la fiche reste."""
        from dataclasses import replace

        _, autre, _, _ = self._serveurs()
        couple = ("198.51.100.2", 8080)
        fiche = replace(autre, software="exo", model="famille/modele-dormant")
        restants, _, _ = self._purger(
            {couple},
            reponses=(),
            connus=[fiche],
            catalogues={couple: ["famille/autre", "famille/modele-dormant"]},
        )
        self.assertIsNone(restants)

    def test_le_serveur_en_usage_perime_retombe(self):
        from dataclasses import replace

        _, autre, _, _ = self._serveurs()
        couple = ("198.51.100.2", 8080)
        ancien = replace(autre, model="ancien:1b")
        self._purger(
            {couple}, courant=ancien, connus=[ancien], catalogues={couple: ["neuf"]}
        )
        self.assertIsNone(self.todo._llm_state()["serveur"])

    def test_le_serveur_en_usage_muet_retombe(self):
        courant = self._serveurs()[0]
        self._purger({("198.51.100.2", 8080)}, courant=courant)
        self.assertIsNone(self.todo._llm_state()["serveur"])

    def test_un_serveur_de_session_hors_registre_reste_en_usage(self):
        """Il n'a pas été sondé : rien ne dit qu'il est muet."""
        from dataclasses import replace

        from script.todo.assistant import servers as llm_servers

        courant = replace(self._serveurs()[0], host="127.0.0.1", port=11434)
        restants, _, _ = self._purger({("198.51.100.2", 8080)}, courant=courant)
        en_usage = self.todo._llm_state()["serveur"]
        self.assertEqual(replace(courant, handle=en_usage.handle), en_usage)
        # Sa poignée désignait une fiche du registre qui n'est pas lui : elle
        # ne lui reste pas, sans quoi /model réécrirait cette autre fiche.
        self.assertEqual(llm_servers.UNASSIGNED_HANDLE, en_usage.handle)
        self.assertNotIn(en_usage.handle, [s.handle for s in restants or []])

    def test_l_entree_suit_supprimer_dans_la_liste_des_serveurs(self):
        from script.todo.assistant import servers as llm_servers
        from script.todo.todo import TODO

        connus = self._serveurs()
        invites = []
        reponses = [str(len(connus) + 3), "0"]

        def repondre(invite, *a, **kw):
            invites.append(invite)
            return reponses.pop(0)

        with (
            patch.object(llm_servers, "load", return_value=connus),
            patch.object(TODO, "_llm_loaded", return_value={}),
            patch.object(TODO, "_llm_purge_servers") as purger,
            patch("click.prompt", side_effect=repondre),
            patch("builtins.print"),
        ):
            TODO()._llm_servers()
        purger.assert_called_once_with(connus)
        self.assertIn(f"[{len(connus) + 3}]", str(invites[0]))
        self.assertIn(
            t("Purge unreachable, duplicate or stale servers"), str(invites[0])
        )


class LeRegistreNeSeRemplitPasDeDoublons(unittest.TestCase):
    """Ni la recherche, ni l'ajout à la main, ni `/model` n'écrivent une
    entrée que le registre porte déjà (hôte, port, logiciel, modèle).

    Le registre se lit et s'écrit par les deux accesseurs de l'instance,
    remplacés : rien ne touche un fichier de configuration.
    """

    ENTREE = {
        "label": "atelier",
        "host": "198.51.100.7",
        "port": 11434,
        "software": "ollama",
        "model": "petit-modele:7b",
        "hosting": "lan",
        "secret_ref": "",
    }

    def _todo(self, connus):
        from script.todo.todo import TODO

        todo = TODO()
        self.ecrits = {}
        todo._llm_get_config = lambda keys: [dict(c) for c in connus]
        todo._llm_set_config = lambda keys, val: self.ecrits.update({"v": val})
        return todo

    def _empreinte(self, modele="petit-modele:7b"):
        from script.todo.assistant import fingerprint as llm_fp

        return llm_fp.Fingerprint("ollama", "", (modele,), frozenset(), ())

    def _garder(self, todo, trouves):
        sorti = []
        with (
            patch("click.prompt", return_value="o"),
            patch(
                "builtins.print",
                side_effect=lambda *a, **k: sorti.append(" ".join(map(str, a))),
            ),
        ):
            todo._llm_keep(trouves)
        return "\n".join(sorti)

    def test_la_recherche_ne_regarde_pas_ce_qui_est_deja_connu(self):
        todo = self._todo([self.ENTREE])
        sortie = self._garder(todo, [("198.51.100.7", 11434, self._empreinte())])
        self.assertEqual({}, self.ecrits)
        self.assertIn(f"1 {t('already known')}", sortie)

    def test_un_serveur_touche_deux_fois_n_entre_qu_une_fois(self):
        todo = self._todo([self.ENTREE])
        neuf = ("198.51.100.8", 8080, self._empreinte("autre:1b"))
        self._garder(todo, [neuf, neuf])
        self.assertEqual(
            [("198.51.100.7", 11434), ("198.51.100.8", 8080)],
            [(e["host"], e["port"]) for e in self.ecrits["v"]],
        )

    def test_un_serveur_derriere_un_tunnel_se_classe_par_son_relais(self):
        """L'adresse locale d'un tunnel est la boucle locale ; ce qui y part
        ressort chez le relais. Le classer « loopback » retirait la retape
        d'un tiers et le refus de la porte de contexte."""
        from script.todo.assistant.discover import Forward

        tunnel = Forward(
            alias="azurite.invalid",
            bind="127.0.0.1",
            local_port=49731,
            host="127.0.0.1",
            port=8000,
            # Ni locale ni privée pour `ipaddress`, contrairement aux plages
            # de documentation : c'est l'adresse d'un tiers.
            relais="192.88.99.1",
        )
        todo = self._todo([])
        with (
            patch("click.prompt", return_value="o"),
            patch("builtins.print"),
        ):
            todo._llm_keep(
                [
                    ("127.0.0.1", 49731, self._empreinte()),
                    ("127.0.0.1", 11434, self._empreinte("x:1b")),
                ],
                declares=[tunnel],
            )
        self.assertEqual(
            {49731: "global", 11434: "loopback"},
            {e["port"]: e["hosting"] for e in self.ecrits["v"]},
        )

    @staticmethod
    def _tunnel_vers_un_tiers(local_port=11434):
        from script.todo.assistant.discover import Forward

        return Forward(
            alias="azurite.invalid",
            bind="127.0.0.1",
            local_port=local_port,
            host="127.0.0.1",
            port=11434,
            relais="192.88.99.1",
        )

    def _courant_sans_registre(self, tunnels):
        todo = self._todo([])
        todo._llm_state()["tunnels"] = tunnels
        sonde = [(11434, self._empreinte())]
        with (
            patch.object(todo_module.TODO, "_llm_probe_loopback", lambda _s: sonde),
            patch.object(
                todo_module.TODO,
                "_llm_tunnels",
                side_effect=AssertionError("aucun ssh -G pendant un affichage"),
            ),
        ):
            return todo._llm_current()

    def test_sans_registre_la_boucle_d_un_tunnel_lu_se_classe_par_lui(self):
        """Le serveur offert par la boucle locale, quand le registre est vide,
        est l'extrémité d'un tunnel déjà lu : il se classe par son relais."""
        courant = self._courant_sans_registre([self._tunnel_vers_un_tiers()])
        self.assertEqual("global", courant.hosting)

    def test_sans_registre_ni_tunnels_lus_la_boucle_reste_locale(self):
        self.assertEqual("loopback", self._courant_sans_registre(None).hosting)
        autre = self._courant_sans_registre([self._tunnel_vers_un_tiers(49731)])
        self.assertEqual("loopback", autre.hosting)

    def test_l_ajout_a_la_main_d_une_extremite_de_tunnel(self):
        from script.todo.assistant import fingerprint as llm_fp

        todo = self._todo([])
        reponses = ["127.0.0.1", "11434", "par le tunnel"]
        with (
            patch("click.prompt", side_effect=lambda *a, **kw: reponses.pop(0)),
            patch.object(llm_fp, "collect", return_value={}),
            patch.object(llm_fp, "identify", return_value=self._empreinte()),
            patch.object(
                todo_module.TODO,
                "_llm_tunnels",
                lambda _s: [self._tunnel_vers_un_tiers()],
            ),
            patch("builtins.print"),
        ):
            todo._llm_add_server()
        self.assertEqual(["global"], [e["hosting"] for e in self.ecrits["v"]])

    def test_un_autre_modele_a_la_meme_adresse_reste_distinct(self):
        todo = self._todo([self.ENTREE])
        self._garder(todo, [("198.51.100.7", 11434, self._empreinte("autre:1b"))])
        self.assertEqual(2, len(self.ecrits["v"]))

    def test_l_ajout_a_la_main_d_un_serveur_connu_n_ecrit_rien(self):
        from script.todo.assistant import fingerprint as llm_fp

        todo = self._todo([self.ENTREE])
        reponses = ["198.51.100.7", "11434", "un autre nom"]
        sorti = []
        with (
            patch("click.prompt", side_effect=lambda *a, **kw: reponses.pop(0)),
            patch.object(llm_fp, "collect", return_value={}),
            patch.object(llm_fp, "identify", return_value=self._empreinte()),
            patch(
                "builtins.print",
                side_effect=lambda *a, **k: sorti.append(" ".join(map(str, a))),
            ),
        ):
            todo._llm_add_server()
        self.assertEqual({}, self.ecrits)
        self.assertIn(t("Already known: %s") % "atelier", "\n".join(sorti))

    def test_model_ne_duplique_pas_une_entree_qui_porte_deja_le_modele(self):
        from script.todo.assistant import servers as llm_servers

        autre = dict(self.ENTREE, model="autre:1b")
        todo = self._todo([self.ENTREE, autre])
        choisi = llm_servers.load(get_config=todo._llm_get_config)[0]
        todo._llm_remember_model(replace_model(choisi, "autre:1b"))
        self.assertEqual({}, self.ecrits)

    def test_model_ne_change_que_l_entree_en_usage(self):
        from script.todo.assistant import servers as llm_servers

        autre = dict(self.ENTREE, model="autre:1b")
        todo = self._todo([self.ENTREE, autre])
        en_usage = llm_servers.load(get_config=todo._llm_get_config)[1]
        todo._llm_remember_model(replace_model(en_usage, "troisieme:3b"))
        self.assertEqual(
            ["petit-modele:7b", "troisieme:3b"],
            [e["model"] for e in self.ecrits["v"]],
        )


def replace_model(serveur, modele):
    from dataclasses import replace

    return replace(serveur, model=modele)


class LesRangsDuCatalogueGptNeSeVolentPas(unittest.TestCase):
    """Les entrées du catalogue se désignent par une LETTRE.

    La touche des détails en était une : « d » désignait à la fois la
    quatrième entrée et le détail des fichiers illisibles, et la branche étant
    testée avant le rang, le quatrième outil devenait injoignable dès qu'un
    seul fichier gpt était mal formé — l'écran n'affichant aucun chiffre pour
    le rattraper.
    """

    def test_the_details_key_is_outside_the_alphabet(self):
        from script.todo import assistant_menu as menu

        with open(menu.__file__, encoding="utf-8") as fichier:
            source = fichier.read()
        self.assertIn('reponse == "?"', source)
        self.assertNotIn('reponse == "d"', source)

    def test_no_rank_can_ever_be_the_details_key(self):
        """La garde qui vaut pour toujours : tant que la touche n'est pas une
        lettre, aucun rang ne peut la revendiquer."""
        from script.todo.assistant_menu import LETTRES, AssistantMenuMixin

        self.assertNotIn("?", LETTRES)
        self.assertIsNone(AssistantMenuMixin._llm_rang("?", len(LETTRES)))

    def test_every_letter_of_the_alphabet_still_reaches_its_rank(self):
        from script.todo.assistant_menu import LETTRES, AssistantMenuMixin

        for rang, lettre in enumerate(LETTRES):
            self.assertEqual(AssistantMenuMixin._llm_rang(lettre, len(LETTRES)), rang)

    def test_the_screen_announces_the_new_key(self):
        from script.todo import assistant_menu as menu

        with open(menu.__file__, encoding="utf-8") as fichier:
            source = fichier.read()
        self.assertIn("[?] {t('details')}", source)


class LOuvertureDuMenuNeLanceRien(unittest.TestCase):
    """Les comptes affichés à côté des entrées interrogent la machine.

    Sans couture, ouvrir l'écran des agents lançait « claude agents --json »
    trois fois par test et ouvrait la base d'Open Code. Le verdict dépendait
    alors de ce qui tournait chez celui qui lançait la suite.
    """

    def test_the_open_code_count_never_falls_back_to_the_cli(self):
        """Une base muette n'autorise pas le repli par la ligne de commande.

        Ce libellé se recalcule à chaque affichage du menu, donc après chaque
        geste, y compris ceux qui n'ont rien à voir avec ce harnais. Le repli
        coûte un lancement d'Open Code — près de deux secondes, trente si
        l'outil ne répond pas.
        """
        import subprocess

        from script.todo.todo import TODO

        def refuser(argv, *a, **kw):
            raise AssertionError(f"sous-processus lancé : {argv}")

        with (
            patch(
                "script.todo.assistant.harness.opencode.lire_base",
                return_value=None,
            ),
            patch.object(subprocess, "run", refuser),
        ):
            self.assertEqual(TODO()._opencode_compte(), "")

    def test_a_readable_base_still_gives_the_count(self):
        """La couture ne doit pas avoir éteint le libellé lui-même."""
        from script.todo.todo import TODO

        with patch(
            "script.todo.assistant.harness.opencode.lire_base",
            return_value=[],
        ):
            self.assertEqual(TODO()._opencode_compte(), t("nothing here"))

    def test_opening_the_agents_screen_launches_nothing(self):
        import subprocess

        from script.todo.todo import TODO

        lances = []

        def refuser(argv, *a, **kw):
            lances.append(argv)
            raise AssertionError(f"sous-processus lancé : {argv}")

        with (
            patch.object(TODO, "fill_help_info", lambda s, c: ""),
            patch("script.todo.assistant.claude_sessions.fleet", return_value=[]),
            patch(
                "script.todo.assistant.harness.opencode.lire_base",
                return_value=[],
            ),
            patch("script.todo.assistant.agents.disque.mesurer", return_value=[]),
            patch(
                "script.todo.assistant.agents.pose.etat",
                return_value={"global": ("/g", []), "depot": ("/d", [])},
            ),
            patch(
                "script.todo.assistant.agents.pose.anciennes_formes",
                return_value={},
            ),
            patch(
                "script.todo.assistant.agents.pose.introuvables",
                return_value={},
            ),
            patch("script.todo.assistant.agents.mcp.declares", return_value=[]),
            patch("click.prompt", side_effect=["0"]),
            patch("script.todo.todo_telemetry.record"),
            patch.object(subprocess, "run", refuser),
            patch("builtins.print"),
        ):
            TODO().prompt_assistant_ia()
        self.assertEqual(lances, [])


class LesTunnelsDansLeBalayage(unittest.TestCase):
    """Ce qu'un `LocalForward` déclaré change pour la recherche de serveur.

    Un service derrière un pare-feu qui ne laisse passer que le port de ssh
    n'ouvre aucun port vu du dehors. Sonder le nom d'hôte de son alias rend
    « aucun serveur » sur un hôte qui en sert trois, et c'est un faux négatif
    présenté comme un fait. L'extrémité locale de la redirection répond, elle,
    et son port ne se devine pas : aucune liste ne contient un numéro que
    l'utilisateur a choisi.

    Deux régressions silencieuses sont visées ici. Le PRODUIT CARTÉSIEN : un
    port de tunnel croisé avec les autres adresses frappe des portes que
    personne n'a déclarées. Et le TUNNEL MORT pris pour une absence : la
    déclaration prouve que quelqu'un a désigné ce service, seul le processus
    qui porte la redirection manque.
    """

    def _todo(self):
        from script.todo.todo import TODO

        todo = TODO()
        todo._llm_session = None
        return todo

    @staticmethod
    def _tunnels():
        from script.todo.assistant.discover import Forward

        return [
            Forward(
                alias="azurite.invalid",
                bind="127.0.0.1",
                local_port=49731,
                host="192.0.2.31",
                port=8000,
            ),
            Forward(
                alias="azurite.invalid",
                bind="127.0.0.1",
                local_port=49732,
                host="192.0.2.31",
                port=8001,
            ),
        ]

    def test_un_tunnel_est_un_couple_precis_jamais_un_produit(self):
        """Le port d'un tunnel appartient à UNE extrémité. Le croiser avec
        les hôtes distants frapperait des portes que personne n'a nommées, et
        multiplierait le balayage par le nombre de tunnels."""
        from script.todo.assistant import discover as llm_disc
        from script.todo.assistant import fingerprint as llm_fp

        todo = self._todo()
        vus = []
        with (
            patch.object(llm_disc, "sweep", lambda jobs, **kw: vus.extend(jobs) or []),
            patch("click.prompt", side_effect=["n"]),
            patch("script.todo.todo_telemetry.record"),
            patch("builtins.print"),
        ):
            todo._llm_probe_and_keep(["192.0.2.21"], tunnels=self._tunnels())
        self.assertEqual(len(llm_fp.PORTS) + 2, len(vus))
        self.assertIn(("127.0.0.1", 49731), vus)
        self.assertIn(("127.0.0.1", 49732), vus)
        for port in (49731, 49732):
            self.assertNotIn(("192.0.2.21", port), vus)

    def test_un_tunnel_qui_repond_ne_pose_aucune_question(self):
        """Le montage ne se propose que devant un port fermé : demander
        devant un tunnel vivant ferait une question par recherche."""
        todo = self._todo()
        with patch("click.prompt", side_effect=AssertionError("question")):
            repris = todo._llm_mount_tunnels(
                self._tunnels(),
                [("127.0.0.1", 49731), ("127.0.0.1", 49732)],
            )
        self.assertEqual([], repris)

    def test_un_tunnel_mort_se_dit_et_ne_monte_rien_sans_oui(self):
        """Rien n'est lancé sans un oui, et les tunnels d'un alias sont
        groupés : ssh en monte toutes les redirections d'un coup, donc une
        question par port en poserait trois pour un seul oui."""
        import io
        import subprocess
        from contextlib import redirect_stdout

        lances = []

        def refuser(argv, *a, **kw):
            lances.append(argv)
            raise AssertionError(f"sous-processus lancé : {argv}")

        todo = self._todo()
        sortie = io.StringIO()
        with (
            patch("click.prompt", side_effect=["n"]),
            patch.object(subprocess, "run", refuser),
            redirect_stdout(sortie),
        ):
            repris = todo._llm_mount_tunnels(self._tunnels(), [])
        self.assertEqual([], lances)
        self.assertEqual([], repris)
        self.assertIn("azurite.invalid", sortie.getvalue())
        self.assertEqual(1, sortie.getvalue().count("azurite.invalid"))

    def test_un_oui_monte_l_alias_avec_le_garde_fou_de_ssh(self):
        """Sans `ExitOnForwardFailure`, un ssh détaché rend 0 alors qu'aucune
        redirection n'a pu être liée : le menu annoncerait un tunnel monté
        devant un port fermé, ce qui est le cas courant du port déjà pris."""
        import subprocess

        from script.todo.assistant import discover as llm_disc

        lances = []

        def faux_ssh(argv, *a, **kw):
            lances.append(argv)
            return subprocess.CompletedProcess(argv, 0, "", "")

        todo = self._todo()
        with (
            patch("click.prompt", side_effect=["o"]),
            patch.object(subprocess, "run", faux_ssh),
            patch.object(llm_disc, "sweep", lambda jobs, **kw: list(jobs)),
            patch("builtins.print"),
        ):
            repris = todo._llm_mount_tunnels(self._tunnels(), [])
        self.assertEqual(1, len(lances), "un ssh par alias, pas par tunnel")
        self.assertIn("-o", lances[0])
        self.assertIn("ExitOnForwardFailure=yes", lances[0])
        self.assertIn("-f", lances[0])
        self.assertIn("-N", lances[0])
        self.assertEqual("azurite.invalid", lances[0][-1])
        # Les redirections sont celles de l'entrée, jamais recopiées en
        # argument : les réécrire les ferait diverger du fichier.
        self.assertNotIn("-L", lances[0])
        self.assertEqual([("127.0.0.1", 49731), ("127.0.0.1", 49732)], repris)

    def test_un_ssh_qui_echoue_le_dit_et_ne_reprend_rien(self):
        import io
        import subprocess
        from contextlib import redirect_stdout

        def ssh_rate(argv, *a, **kw):
            return subprocess.CompletedProcess(argv, 255, "", "Address in use")

        todo = self._todo()
        sortie = io.StringIO()
        with (
            patch("click.prompt", side_effect=["o"]),
            patch.object(subprocess, "run", ssh_rate),
            redirect_stdout(sortie),
        ):
            repris = todo._llm_mount_tunnels(self._tunnels(), [])
        self.assertEqual([], repris)
        self.assertIn("Address in use", sortie.getvalue())

    def test_les_ports_de_la_boucle_locale_portent_ceux_des_tunnels(self):
        """Sans eux, « Ici » ne frappe que des numéros connus d'avance, et un
        poste dont les modèles arrivent par tunnel n'y trouve rien."""
        from script.todo.assistant import fingerprint as llm_fp

        todo = self._todo()
        with patch.object(todo, "_llm_tunnels", lambda: self._tunnels()):
            ports = todo._llm_loopback_ports()
        self.assertEqual(len(ports), len(set(ports)))
        for port in llm_fp.PORTS:
            self.assertIn(port, ports)
        self.assertIn(49731, ports)
        self.assertIn(49732, ports)

    def test_un_tunnel_sur_un_port_deja_balaye_ne_prete_pas_son_nom(self):
        """Le cas qui ferait croire à l'utilisateur qu'il parle à distance.

        Un tunnel déclaré sur un port que le balayage frappait DÉJÀ n'ajoute
        aucune cible, et surtout n'en nomme aucune : ce qui répond là peut
        tout aussi bien être le service local qui occupe ce port — celui-là
        même qui empêche le tunnel de se lier. L'étiquette porterait alors
        le nom d'une machine distante devant un serveur d'ici.
        """
        from script.todo.assistant import discover as llm_disc
        from script.todo.assistant import fingerprint as llm_fp
        from script.todo.assistant.discover import Forward

        port_connu = llm_fp.PORTS[0]
        tunnels = [
            Forward(
                alias="azurite.invalid",
                bind="127.0.0.1",
                local_port=port_connu,
                host="192.0.2.31",
                port=port_connu,
            )
        ]
        gardes = {}
        empreinte = llm_fp.Fingerprint("ollama", "0.0.0", ("modele-local",))
        with (
            patch.object(
                llm_disc, "sweep", lambda jobs, **kw: [("127.0.0.1", port_connu)]
            ),
            patch.object(llm_fp, "collect", lambda *a, **kw: {"/": (200, b"x")}),
            patch.object(llm_fp, "identify", lambda *a, **kw: empreinte),
            patch.object(
                todo_module.TODO,
                "_llm_get_config",
                lambda self, keys: [],
            ),
            patch.object(
                todo_module.TODO,
                "_llm_set_config",
                lambda self, keys, val: gardes.update({"v": val}),
            ),
            patch("click.prompt", side_effect=["o"]),
            patch("builtins.print"),
        ):
            self._todo()._llm_probe_and_keep(["127.0.0.1"], tunnels=tunnels)
        etiquettes = [entree["label"] for entree in gardes["v"]]
        self.assertEqual(1, len(etiquettes))
        self.assertNotIn("azurite.invalid", etiquettes[0])
        self.assertIn("ollama", etiquettes[0])

    def test_l_etiquette_d_une_trouvaille_par_tunnel_porte_l_alias(self):
        """Derrière un tunnel, tout est sur la boucle locale et seul le port
        change : trois lignes identiques à un chiffre près ne se choisissent
        pas. L'alias situe, le modèle départage."""
        from script.todo.assistant.fingerprint import Fingerprint
        from script.todo.todo import TODO

        empreinte = Fingerprint("vllm", "0.0.0", ("modele-invente",))
        self.assertEqual(
            "azurite.invalid · vllm modele-invente",
            TODO._llm_found_label("azurite.invalid", "127.0.0.1", 49731, empreinte),
        )
        # Sans alias, l'adresse et le port restent la seule chose qui sépare
        # deux serveurs du même logiciel.
        self.assertEqual(
            "vllm (192.0.2.21:8000)",
            TODO._llm_found_label("", "192.0.2.21", 8000, empreinte),
        )
        # Un logiciel sans modèle annoncé ne laisse pas d'espace en fin.
        muet = Fingerprint("exo", "", ())
        self.assertEqual(
            "azurite.invalid · exo",
            TODO._llm_found_label("azurite.invalid", "127.0.0.1", 49731, muet),
        )


class LeModeleServiEtLeModeleAnnonce(unittest.TestCase):
    """Un serveur peut ANNONCER plus de modèles qu'il n'en SERT.

    Un moteur qui répartit l'inférence sur plusieurs machines énumère tout ce
    qu'il SAIT faire tourner — des centaines d'entrées — et n'en tient qu'une
    poignée chargée. Retenir le premier du catalogue ouvre une conversation
    dont chaque question rend un refus, et le refus n'arrive qu'APRÈS la
    première question : rien, avant, ne distingue ce serveur d'un serveur sain.

    Ce que ces tests défendent tient en deux phrases. Ce qui est CHARGÉ change
    pendant qu'on s'en sert, donc la question se repose à l'ouverture et non
    une fois pour toutes. Et un serveur qui ne dit rien ne dit PAS que rien
    n'est servable : prendre son silence pour un refus les rendrait tous
    inutilisables.

    Ces tests sont les premiers à faire tourner la boucle de conversation
    elle-même. Elle lit par `input`, jamais par `click.prompt`, et un
    `EOFError` en fin de scénario la referme comme le ferait Ctrl+D.
    """

    SERVI = "famille-inventee/modele-charge"
    AUTRE = "famille-inventee/modele-dormant"

    def _serveur(self, modele):
        from script.todo.assistant import servers as llm_servers

        return llm_servers.Server(
            handle="server-1",
            label="essai",
            host="127.0.0.1",
            port=9,
            software="exo",
            model=modele,
            hosting="loopback",
            secret_ref="",
        )

    def _todo(self, serveur, connus=None, ecrits=None):
        from script.todo.todo import TODO

        todo = TODO()
        todo._llm_session = {
            "serveur": serveur,
            "sonde": [],
            "confirmes": set(),
            "contextes": set(),
            "gpt": None,
            "gpts": None,
            "tunnels": [],
        }
        todo._llm_get_config = lambda keys: list(connus or [])
        todo._llm_set_config = lambda keys, val: (
            ecrits.update({"v": val}) if ecrits is not None else None
        )
        return todo

    def _jouer(self, todo, lignes, servis):
        """La boucle de conversation, sans réseau ni serveur.

        Rend (sortie, modèles confiés au backend) — le second est ce qui
        prouve qu'un changement de modèle a bien atteint ce qui parle, et
        non seulement l'affichage.
        """
        import io
        from contextlib import redirect_stdout

        from script.todo.assistant import backends as llm_backends
        from script.todo.assistant import fingerprint as llm_fp
        from script.todo.assistant import mesure as llm_mesure

        modeles = []

        class FauxBackend:
            keeps_history = False

            def __init__(self, cible, modele, **_kw):
                modeles.append(modele)
                self.model = modele

            def send(self, messages, *, on_chunk=None):
                return "une réponse", {"model": self.model}

        entrees = list(lignes)

        def lire(_invite=""):
            if not entrees:
                raise EOFError
            return entrees.pop(0)

        sortie = io.StringIO()
        with (
            patch.object(llm_backends, "HttpBackend", FauxBackend),
            patch.object(llm_fp, "collect_served", lambda *a, **kw: servis),
            patch.object(llm_fp, "collect_serving", lambda *a, **kw: servis or None),
            patch.object(llm_mesure, "ecrire", lambda *a, **kw: None),
            patch.object(todo_module.TODO, "_llm_ask_ui", lambda self: "cli"),
            patch("builtins.input", lire),
            patch("script.todo.todo_telemetry.record"),
            redirect_stdout(sortie),
        ):
            todo._llm_conversation()
        return sortie.getvalue(), modeles

    def test_un_modele_qui_n_est_plus_charge_est_remplace_et_dit(self):
        """Le remplacement est SILENCIEUX s'il ne se dit pas, et l'invite
        nommerait alors un modèle que personne n'a choisi."""
        todo = self._todo(self._serveur(self.AUTRE))
        sortie, modeles = self._jouer(todo, ["bonjour"], (self.SERVI,))
        self.assertEqual([self.SERVI], modeles)
        self.assertIn(self.AUTRE, sortie)
        self.assertIn(self.SERVI, sortie)

    def test_un_serveur_muet_sur_la_question_garde_son_modele(self):
        """`served` vide se lit « il ne le dit pas ». La plupart des serveurs
        n'exposent rien qui réponde, et leur imposer un changement les
        priverait du modèle qu'on avait retenu."""
        todo = self._todo(self._serveur(self.AUTRE))
        sortie, modeles = self._jouer(todo, ["bonjour"], ())
        self.assertEqual([self.AUTRE], modeles)
        self.assertNotIn(t("It serves: %s") % self.SERVI, sortie)

    def test_un_modele_deja_servi_ne_declenche_aucun_message(self):
        todo = self._todo(self._serveur(self.SERVI))
        sortie, modeles = self._jouer(todo, ["bonjour"], (self.SERVI,))
        self.assertEqual([self.SERVI], modeles)
        self.assertNotIn("ℹ", sortie)

    def test_slash_model_refait_le_backend_avec_le_modele_choisi(self):
        """Le backend FIGE son modèle à la construction, et l'invite le nomme
        à chaque tour : changer l'un sans l'autre laisserait l'utilisateur
        parler à un modèle que l'écran ne nomme pas."""
        from script.todo.assistant import fingerprint as llm_fp

        empreinte = llm_fp.Fingerprint(
            "exo", "", (self.AUTRE, self.SERVI), frozenset(), (self.SERVI,)
        )
        todo = self._todo(self._serveur(self.SERVI))
        with (
            patch.object(llm_fp, "identify", lambda *a, **kw: empreinte),
            patch.object(llm_fp, "collect", lambda *a, **kw: {}),
            patch("click.prompt", side_effect=["2"]),
        ):
            sortie, modeles = self._jouer(todo, ["/model", "bonjour"], (self.SERVI,))
        # Deux constructions : l'ouverture, puis le changement.
        self.assertEqual([self.SERVI, self.AUTRE], modeles)
        self.assertIn(self.AUTRE, sortie)

    def test_slash_model_filtre_par_le_texte_qui_suit(self):
        """Un moteur réparti annonce des centaines de modèles, et le dépôt
        n'a ni pagination ni défilement piloté : une liste de cette longueur
        ne se choisit pas."""
        from script.todo.assistant import fingerprint as llm_fp

        empreinte = llm_fp.Fingerprint(
            "exo",
            "",
            ("famille-inventee/alpha", "famille-inventee/beta"),
            frozenset(),
            (),
        )
        todo = self._todo(self._serveur("famille-inventee/alpha"))
        with (
            patch.object(llm_fp, "identify", lambda *a, **kw: empreinte),
            patch.object(llm_fp, "collect", lambda *a, **kw: {}),
            patch("click.prompt", side_effect=["1"]),
        ):
            sortie, modeles = self._jouer(todo, ["/model beta"], ())
        self.assertIn("famille-inventee/beta", sortie)
        self.assertNotIn("[2]", sortie)
        self.assertEqual(["famille-inventee/alpha", "famille-inventee/beta"], modeles)

    def test_un_filtre_sans_correspondance_ne_change_rien(self):
        from script.todo.assistant import fingerprint as llm_fp

        empreinte = llm_fp.Fingerprint(
            "exo", "", ("famille-inventee/alpha",), frozenset(), ()
        )
        todo = self._todo(self._serveur("famille-inventee/alpha"))
        with (
            patch.object(llm_fp, "identify", lambda *a, **kw: empreinte),
            patch.object(llm_fp, "collect", lambda *a, **kw: {}),
        ):
            sortie, modeles = self._jouer(todo, ["/model zeta"], ())
        self.assertIn(t("No model under that name on this server."), sortie)
        self.assertEqual(["famille-inventee/alpha"], modeles)

    def test_un_refus_nomme_ce_que_le_serveur_sert_vraiment(self):
        """Une panne de réseau et un modèle absent se ressemblent dans le
        texte d'une erreur, dont la forme appartient à chaque logiciel : on
        repose la question au serveur au lieu de lire son message."""
        todo = self._todo(self._serveur(self.AUTRE))
        sortie = self._refus(todo, (self.SERVI,))
        self.assertIn(t("This server does not serve %s.") % self.AUTRE, sortie)
        self.assertIn(t("It serves: %s") % self.SERVI, sortie)

    def test_un_refus_sans_contradiction_ne_raconte_rien(self):
        """Le modèle demandé EST servi : la panne est ailleurs, et prétendre
        le contraire enverrait chercher au mauvais endroit."""
        todo = self._todo(self._serveur(self.SERVI))
        sortie = self._refus(todo, (self.SERVI,))
        self.assertNotIn(t("It serves: %s") % self.SERVI, sortie)

    def _refus(self, todo, servis):
        """La boucle, avec un backend qui refuse toute question."""
        import io
        from contextlib import redirect_stdout

        from script.todo.assistant import backends as llm_backends
        from script.todo.assistant import fingerprint as llm_fp
        from script.todo.assistant import mesure as llm_mesure
        from script.todo.assistant.backends import BackendError

        class Refus:
            keeps_history = False

            def __init__(self, cible, modele, **_kw):
                self.model = modele

            def send(self, messages, *, on_chunk=None):
                raise BackendError("404 - no instance found")

        entrees = ["bonjour"]

        def lire(_invite=""):
            if not entrees:
                raise EOFError
            return entrees.pop(0)

        sortie = io.StringIO()
        with (
            patch.object(llm_backends, "HttpBackend", Refus),
            patch.object(llm_fp, "collect_served", lambda *a, **kw: servis),
            patch.object(llm_fp, "collect_serving", lambda *a, **kw: servis or None),
            patch.object(llm_mesure, "ecrire", lambda *a, **kw: None),
            patch.object(todo_module.TODO, "_llm_resolve_model", lambda self, s: s),
            patch.object(todo_module.TODO, "_llm_ask_ui", lambda self: "cli"),
            patch("builtins.input", lire),
            patch("script.todo.todo_telemetry.record"),
            redirect_stdout(sortie),
        ):
            todo._llm_conversation()
        return sortie.getvalue()

    def test_le_modele_retenu_a_la_decouverte_est_un_modele_servi(self):
        from script.todo.assistant import fingerprint as llm_fp
        from script.todo.todo import TODO

        avec = llm_fp.Fingerprint(
            "exo", "", (self.AUTRE, self.SERVI), frozenset(), (self.SERVI,)
        )
        self.assertEqual(self.SERVI, TODO._llm_default_model(avec))
        # Un serveur qui ne distingue rien retombe sur son catalogue.
        sans = llm_fp.Fingerprint("vllm", "", (self.AUTRE,), frozenset(), ())
        self.assertEqual(self.AUTRE, TODO._llm_default_model(sans))
        self.assertEqual("", TODO._llm_default_model(llm_fp.Fingerprint()))

    def test_un_modele_choisi_est_ecrit_sur_le_serveur_qui_lui_repond(self):
        """Un choix explicite mérite de survivre au menu ; il ne doit
        atteindre que l'entrée dont l'hôte ET le port correspondent."""
        voisin = {
            "label": "voisin",
            "host": "127.0.0.1",
            "port": 10,
            "software": "vllm",
            "model": "intact",
            "hosting": "loopback",
            "secret_ref": "",
        }
        cible = dict(voisin, port=9, label="cible", model="ancien")
        ecrits = {}
        todo = self._todo(
            self._serveur(self.SERVI), connus=[cible, voisin], ecrits=ecrits
        )
        todo._llm_remember_model(self._serveur(self.SERVI))
        garde = {entree["port"]: entree["model"] for entree in ecrits["v"]}
        self.assertEqual(self.SERVI, garde[9])
        self.assertEqual("intact", garde[10])

    def test_un_serveur_non_enregistre_n_en_cree_aucun(self):
        """Le repli distant et celui qu'offre la sonde de la boucle locale ne
        sont pas des serveurs enregistrés : un choix de modèle ne doit pas
        les faire naître sur le disque."""
        ecrits = {}
        todo = self._todo(self._serveur(self.SERVI), connus=[], ecrits=ecrits)
        todo._llm_remember_model(self._serveur(self.SERVI))
        self.assertEqual({}, ecrits)


class UneConversationUneSeance(unittest.TestCase):
    """Le fichier d'une conversation, et ce qui le distingue d'un autre.

    La régression visée porte un nom : L'IDENTIFIANT PARTAGÉ. Il est mis en
    cache pour toute l'exécution du CLI, parce que le journal des mesures s'en
    sert pour relier les tours d'une même séance. Le fichier d'une
    conversation, lui, veut dire autre chose : deux échanges sans rapport,
    ouverts l'un après l'autre, tombaient dans le MÊME fichier. La liste n'en
    montrait qu'un, sous la question du premier, et le reprendre rejouait les
    deux comme s'ils n'en faisaient qu'un.
    """

    SERVI = "famille-inventee/modele-charge"

    def setUp(self):
        """Un dossier de séances PAR TEST.

        Celui du module est partagé par tout le fichier, et les autres
        classes y font tourner la même boucle : compter les fichiers y
        compterait leurs séances autant que les siennes.
        """
        import tempfile

        from script.todo.assistant import sessions as llm_seances

        self._seul = tempfile.TemporaryDirectory()
        self.addCleanup(self._seul.cleanup)
        avant = llm_seances.BASE
        llm_seances.BASE = (self._seul.name, "sessions")
        self.addCleanup(setattr, llm_seances, "BASE", avant)

    def _serveur(self):
        from script.todo.assistant import servers as llm_servers

        return llm_servers.Server(
            handle="server-1",
            label="essai",
            host="127.0.0.1",
            port=9,
            software="logiciel-invente",
            model=self.SERVI,
            hosting="loopback",
            secret_ref="",
        )

    def _todo(self):
        from script.todo.todo import TODO

        todo = TODO()
        todo._llm_session = {
            "serveur": self._serveur(),
            "sonde": [],
            "confirmes": set(),
            "contextes": set(),
            "gpt": None,
            "gpts": None,
            "tunnels": [],
        }
        todo._llm_get_config = lambda keys: []
        todo._llm_set_config = lambda keys, val: None
        return todo

    def _parler(self, todo, question, reprise=None, dossier="", suite=()):
        """Un échange complet, sans socket ni serveur.

        `suite` sont les lignes tapées APRÈS la question, avant de quitter :
        c'est par là qu'une commande de conversation s'éprouve.
        """
        import io
        from contextlib import redirect_stdout

        from script.todo.assistant import backends as llm_backends
        from script.todo.assistant import fingerprint as llm_fp

        class FauxBackend:
            keeps_history = False

            def __init__(self, cible, modele, **_kw):
                self.model = modele

            def send(self, messages, *, on_chunk=None):
                return f"réponse à {messages[-1]['content']}", {
                    "usage": {"completion_tokens": 2}
                }

        entrees = [question, *suite, "/q"]

        def lire(_invite=""):
            return entrees.pop(0) if entrees else "/q"

        with (
            patch.object(llm_backends, "HttpBackend", FauxBackend),
            patch.object(llm_fp, "collect_served", lambda *a, **kw: ()),
            patch.object(llm_fp, "collect_serving", lambda *a, **kw: None),
            patch.object(todo_module.TODO, "_llm_ask_ui", lambda self: "cli"),
            patch("builtins.input", lire),
            patch("script.todo.todo_telemetry.record"),
            redirect_stdout(io.StringIO()),
        ):
            todo._llm_conversation(reprise=reprise, dossier=dossier)

    def _seances(self):
        from script.todo.assistant import sessions as llm_seances

        return llm_seances.lister(base=llm_seances.racine())

    def test_deux_conversations_neuves_ne_partagent_pas_leur_fichier(self):
        """Une seule exécution du CLI, deux conversations sans rapport."""
        todo = self._todo()
        self._parler(todo, "première question inventée")
        self._parler(todo, "seconde question inventée")
        vues = self._seances()
        self.assertEqual(2, len(vues), "les deux sont tombées au même endroit")
        self.assertEqual(
            {"première question inventée", "seconde question inventée"},
            {vue.titre for vue in vues},
        )
        self.assertEqual(2, len({vue.seance for vue in vues}))
        self.assertEqual([1, 1], sorted(vue.tours for vue in vues))

    def test_une_reprise_ecrit_dans_le_fichier_qu_elle_rouvre(self):
        """La suite appartient à la même conversation : l'ouvrir ailleurs la
        couperait en deux au milieu."""
        todo = self._todo()
        self._parler(todo, "la question du début")
        (avant,) = self._seances()
        self._parler(todo, "la question d'après", reprise=avant.chemin)
        vues = self._seances()
        self.assertEqual(1, len(vues))
        self.assertEqual(avant.seance, vues[0].seance)
        self.assertEqual(2, vues[0].tours)

    def test_une_reprise_continue_les_rangs_du_journal(self):
        """Deux tours de rang 1 dans la même séance ne se distinguent pas à
        la relecture du journal."""
        todo = self._todo()
        self._parler(todo, "la question du début")
        (avant,) = self._seances()
        self._parler(todo, "la question d'après", reprise=avant.chemin)
        self.assertEqual(
            2, todo._llm_state()["mesures"][-1].rang, "le rang est reparti à 1"
        )


class LesDossiersDeConversation(UneConversationUneSeance):
    """Ranger des séances, et les retrouver par leur dossier.

    La classe hérite du décor de sa voisine — dossier de séances par test,
    serveur d'essai, boucle sans socket — parce que ce qui est éprouvé ici
    est la MÊME boucle, vue par le rangement.
    """

    def _dossiers(self):
        from script.todo.assistant import sessions as llm_seances

        return llm_seances.dossiers(base=llm_seances.racine())

    def test_une_conversation_neuve_dans_un_dossier_s_y_range(self):
        todo = self._todo()
        self._parler(todo, "une question inventée", dossier="dossier-invente")
        (vue,) = self._seances()
        self.assertEqual("dossier-invente", vue.dossier)
        self.assertEqual(
            [("dossier-invente", 1)],
            [(un.nom, un.seances) for un in self._dossiers()],
        )

    def test_la_commande_range_puis_sort_la_conversation(self):
        """Une conversation rangée par mégarde doit pouvoir en ressortir
        sans qu'on aille éditer un fichier."""
        todo = self._todo()
        self._parler(
            todo,
            "une question inventée",
            suite=["/dossier dossier-invente"],
        )
        self.assertEqual("dossier-invente", self._seances()[0].dossier)
        self._parler(
            todo,
            "une autre question",
            reprise=self._seances()[0].chemin,
            suite=["/dossier"],
        )
        self.assertEqual("", self._seances()[0].dossier)

    def _offert(self, todo):
        """Ce que l'écran de reprise PROPOSE, tel qu'il est composé.

        Le menu est interrogé, et non la couche qui range : un écran qui
        cesserait de filtrer offrirait deux fois la même séance sans qu'une
        vérification faite plus bas s'en aperçoive.
        """
        import io
        from contextlib import redirect_stdout

        vu = []

        def prompt(texte, *a, **kw):
            vu.append(texte)
            return "0"

        with (
            patch("click.prompt", prompt),
            patch("script.todo.todo_telemetry.record"),
            redirect_stdout(io.StringIO()),
        ):
            todo._llm_reprendre()
        return vu[0] if vu else ""

    def test_une_seance_rangee_ne_parait_pas_dans_les_isolees(self):
        """Les offrir des deux côtés ferait douter qu'il s'agisse des
        mêmes."""
        todo = self._todo()
        self._parler(todo, "question rangée", dossier="dossier-invente")
        self._parler(todo, "question isolée")
        offert = self._offert(todo)
        self.assertIn("question isolée", offert)
        self.assertIn("dossier-invente", offert)
        self.assertNotIn("question rangée", offert)

    def test_un_dossier_parait_avec_son_compte_de_seances(self):
        todo = self._todo()
        self._parler(todo, "première question", dossier="dossier-invente")
        self._parler(todo, "seconde question", dossier="dossier-invente")
        offert = self._offert(todo)
        from script.todo.assistant_menu import AssistantMenuMixin

        combien = AssistantMenuMixin._llm_count(2, "session", "sessions")
        self.assertIn("dossier-invente", offert)
        self.assertIn(combien, offert)

    def test_un_dossier_sans_serveur_connu_n_empeche_pas_d_ouvrir(self):
        """Un serveur retiré depuis laisse le dossier sans défaut : refuser
        d'ouvrir pour une adresse qui n'existe plus coûterait la
        conversation."""
        todo = self._todo()
        self._parler(todo, "une question inventée", dossier="dossier-invente")
        (vu,) = self._dossiers()
        # Aucun serveur connu ne porte cette adresse : la recherche rend None.
        self.assertIsNone(todo._llm_serveur_du_dossier(vu))


class ViderLHistoriqueChangeDeSeance(UneConversationUneSeance):
    """`/new` et `/model` vident l'historique ET ouvrent une séance neuve.

    Vider en mémoire seulement laissait les tours suivants s'ajouter au
    fichier de ceux qu'on venait d'écarter : une reprise rejouait les deux
    comme une seule conversation, et l'en-tête nommait l'ancien modèle.
    """

    def test_new_separe_les_echanges_en_deux_seances(self):
        from script.todo.assistant import sessions as llm_seances

        todo = self._todo()
        self._parler(todo, "question avant", suite=["/new", "question après"])
        vues = self._seances()
        self.assertEqual(2, len(vues))
        for vue in vues:
            textes = [tour.text for tour in llm_seances.charger(vue.chemin)]
            self.assertEqual(2, len(textes), textes)
        self.assertEqual({"question avant", "question après"}, {v.titre for v in vues})

    def test_new_garde_le_dossier_de_la_seance(self):
        todo = self._todo()
        self._parler(
            todo,
            "question avant",
            dossier="dossier-invente",
            suite=["/new", "question après"],
        )
        self.assertEqual(
            ["dossier-invente", "dossier-invente"],
            [vue.dossier for vue in self._seances()],
        )

    def test_model_ouvre_une_seance_au_nom_du_nouveau_modele(self):
        from dataclasses import replace

        todo = self._todo()
        with (
            patch.object(
                todo_module.TODO,
                "_llm_pick_model",
                lambda self, serveur, filtre: replace(serveur, model="modele-autre"),
            ),
            patch.object(todo_module.TODO, "_llm_remember_model", lambda self, s: None),
        ):
            self._parler(todo, "question avant", suite=["/model", "question après"])
        vues = {vue.titre: vue for vue in self._seances()}
        self.assertEqual(2, len(vues))
        self.assertEqual(self.SERVI, vues["question avant"].modele)
        self.assertEqual("modele-autre", vues["question après"].modele)
        self.assertEqual(1, vues["question après"].tours)


class LeServeurDUneSeanceReprise(UneConversationUneSeance):
    """Une reprise suit le serveur de SA séance, et un dossier ouvert sans
    rien choisir ne touche pas au serveur du menu."""

    def _connus(self):
        from dataclasses import replace

        premier = self._serveur()
        second = replace(
            premier, handle="server-2", label="autre", port=10, model="modele-b"
        )
        return [premier, second]

    def _todo(self):
        todo = super()._todo()
        connus = self._connus()
        todo._llm_get_config = lambda keys: [
            {
                "label": s.label,
                "host": s.host,
                "port": s.port,
                "software": s.software,
                "model": s.model,
                "hosting": s.hosting,
                "secret_ref": "",
            }
            for s in connus
        ]
        return todo

    def test_revenir_par_zero_laisse_le_serveur_du_menu(self):
        import io
        from contextlib import redirect_stdout

        todo = self._todo()
        premier, second = self._connus()
        todo._llm_state()["serveur"] = premier
        self._parler(todo, "une question", dossier="dossier-invente")
        todo._llm_state()["serveur"] = second
        with (
            patch("click.prompt", lambda *a, **kw: "0"),
            patch("script.todo.todo_telemetry.record"),
            redirect_stdout(io.StringIO()),
        ):
            todo._llm_dossier("dossier-invente")
        self.assertEqual(10, todo._llm_state()["serveur"].port)

    def test_une_reprise_repart_contre_le_serveur_de_sa_seance(self):
        todo = self._todo()
        premier, second = self._connus()
        todo._llm_state()["serveur"] = premier
        self._parler(todo, "une question")
        (vue,) = self._seances()
        todo._llm_state()["serveur"] = second
        self._parler(todo, "la suite", reprise=vue.chemin)
        courant = todo._llm_state()["serveur"]
        self.assertEqual((premier.port, premier.model), (courant.port, courant.model))

    def _renoncer(self, todo, reprise, **renoncements):
        """Rouvre `reprise` en renonçant avant l'ouverture : chaque entrée de
        `renoncements` remplace une méthode du menu. La saisie rend « /q »,
        si bien qu'une conversation ouverte quand même se referme aussitôt."""
        import io
        from contextlib import redirect_stdout

        from script.todo.assistant import fingerprint as llm_fp

        with (
            patch.object(llm_fp, "collect_served", lambda *a, **kw: ()),
            patch.object(llm_fp, "collect_serving", lambda *a, **kw: None),
            patch.multiple(todo_module.TODO, **renoncements),
            patch("builtins.input", lambda _invite="": "/q"),
            patch("script.todo.todo_telemetry.record"),
            redirect_stdout(io.StringIO()),
        ):
            todo._llm_conversation(reprise=reprise)

    def test_renoncer_a_la_porte_du_contexte_garde_le_serveur_du_menu(self):
        """Le serveur de la séance reprise ne remplace celui du menu qu'à
        l'ouverture : un refus de la porte du contexte n'y touche pas."""
        from types import SimpleNamespace

        todo = self._todo()
        premier, second = self._connus()
        todo._llm_state()["serveur"] = premier
        self._parler(todo, "une question")
        (vue,) = self._seances()
        todo._llm_state()["serveur"] = second
        todo._llm_state()["gpt"] = SimpleNamespace(system="", params={}, stem="x")
        self._renoncer(
            todo,
            vue.chemin,
            _llm_context_gate=lambda self, outil, serveur: None,
            _llm_ask_ui=lambda self: "cli",
        )
        self.assertIs(second, todo._llm_state()["serveur"])

    def test_renoncer_au_choix_de_l_interface_garde_le_serveur_du_menu(self):
        todo = self._todo()
        premier, second = self._connus()
        todo._llm_state()["serveur"] = premier
        self._parler(todo, "une question")
        (vue,) = self._seances()
        todo._llm_state()["serveur"] = second
        self._renoncer(todo, vue.chemin, _llm_ask_ui=lambda self: None)
        self.assertIs(second, todo._llm_state()["serveur"])


class CtrlCRendLaMainAuMenu(unittest.TestCase):
    """Ctrl+C à une invite de l'assistant rend la main au menu.

    Une interruption qui n'est pas attrapée remonte jusqu'à `__main__`, qui
    termine le CLI entier : le nom d'un serveur ajouté à la main et le choix
    de l'interface y échappaient.
    """

    def _todo(self):
        from script.todo.todo import TODO

        todo = TODO()
        todo._llm_session = None
        self.ecrits = []
        todo._llm_get_config = lambda keys: []
        todo._llm_set_config = lambda keys, val: self.ecrits.append(val)
        return todo

    def test_ctrl_c_au_nom_du_serveur_n_enregistre_rien(self):
        import click

        from script.todo.assistant import fingerprint as llm_fp

        todo = self._todo()
        with (
            patch(
                "click.prompt",
                side_effect=["198.51.100.4", "11434", click.exceptions.Abort()],
            ),
            patch.object(llm_fp, "collect", lambda *a, **kw: {}),
            patch("builtins.print"),
        ):
            todo._llm_add_server()
        self.assertEqual([], self.ecrits)

    def test_ctrl_c_pendant_la_reconnaissance_n_enregistre_rien(self):
        from script.todo.assistant import fingerprint as llm_fp

        def couper(*_a, **_kw):
            raise KeyboardInterrupt

        todo = self._todo()
        with (
            patch("click.prompt", side_effect=["198.51.100.4", "11434"]),
            patch.object(llm_fp, "collect", couper),
            patch("builtins.print"),
        ):
            todo._llm_add_server()
        self.assertEqual([], self.ecrits)

    def test_ctrl_c_au_choix_de_l_interface_rend_none(self):
        from script.todo import todo_prefs

        todo = self._todo()
        for coupure in (KeyboardInterrupt, EOFError):
            with self.subTest(coupure.__name__):
                with (
                    patch.object(todo_prefs, "get", lambda *a, **kw: None),
                    patch("builtins.input", side_effect=coupure),
                    patch("builtins.print"),
                ):
                    self.assertIsNone(todo._llm_ask_ui())


class LesAgentsSpecialises(unittest.TestCase):
    """Ce qu'un agent peut, dit AVANT qu'on le lance.

    La régression visée : un agent déclare `Write`, `Edit` ou `Bash`, et
    l'appel écrit dans l'arbre de travail. Le menu impose la lecture seule
    partout ailleurs ; ici les outils de l'agent la remplacent, donc le
    droit d'écrire se dit — dans l'étiquette du menu, puis sur la fiche.
    """

    class Faux:
        def __init__(self, cle, outils):
            self.cle = cle
            self.nom = cle
            self.description = "Use this invented agent. Invoke when."
            self.modele = "modele-invente"
            self.outils = outils
            self.origine = "dépôt"
            self.chemin = f"/chemin-invente/{cle}.md"

    def test_les_outils_qui_ecrivent_sont_nommes_et_les_autres_non(self):
        from script.todo.assistant_menu import AssistantMenuMixin as M

        self.assertEqual(
            ("Write", "Edit", "Bash"),
            M._llm_outils_qui_ecrivent(
                ("Read", "Write", "Glob", "Edit", "Grep", "Bash")
            ),
        )
        self.assertEqual((), M._llm_outils_qui_ecrivent(("Read", "Glob", "Grep")))

    def test_un_outil_inconnu_n_est_pas_repute_inoffensif(self):
        """Il n'est pas compté comme écrivain, mais la ligne des outils le
        montre en entier : c'est elle qui rattrape ce que la liste fermée
        ne sait pas."""
        from script.todo.assistant_menu import AssistantMenuMixin as M

        self.assertEqual((), M._llm_outils_qui_ecrivent(("OutilInvente",)))
        ligne = M._llm_ligne_specialiste(
            self.Faux("agent-invente", ("Read", "OutilInvente"))
        )
        self.assertIn("OutilInvente", ligne)

    def test_l_etiquette_du_menu_compte_ceux_qui_ecrivent(self):
        """Ce qui écrit se dit avant qu'on entre, pas seulement dedans."""
        from script.todo.assistant.agents import specialistes as llm_specs
        from script.todo.todo import TODO

        faux = [
            self.Faux("lecteur-invente", ("Read", "Grep")),
            self.Faux("ecrivain-invente", ("Read", "Write")),
        ]
        with patch.object(llm_specs, "catalogue", lambda **kw: faux):
            etiquette = TODO()._llm_specialistes_label()
        self.assertIn(t("%s can write") % 1, etiquette)

    def test_sans_agent_qui_ecrit_l_etiquette_n_en_parle_pas(self):
        from script.todo.assistant.agents import specialistes as llm_specs
        from script.todo.todo import TODO

        faux = [self.Faux("lecteur-invente", ("Read", "Grep"))]
        with patch.object(llm_specs, "catalogue", lambda **kw: faux):
            etiquette = TODO()._llm_specialistes_label()
        self.assertNotIn(t("%s can write") % 1, etiquette)

    def test_la_fiche_avertit_avant_de_demander_la_question(self):
        import io
        from contextlib import redirect_stdout

        from script.todo.todo import TODO

        sortie = io.StringIO()
        un = self.Faux("agent-invente", ("Read", "Write", "Edit"))
        with (
            patch("click.prompt", side_effect=KeyboardInterrupt),
            patch("script.todo.todo_telemetry.record"),
            redirect_stdout(sortie),
        ):
            TODO()._llm_specialiste_agir(un)
        vu = sortie.getvalue()
        self.assertIn("Write", vu)
        self.assertIn("Edit", vu)
        self.assertIn(t("May write here: %s") % "Write, Edit", vu)


class LaSuiteNOuvrePasLeVraiClaude(unittest.TestCase):
    """Le menu des agents calcule cinq comptes, et chacun interroge la machine.

    Deux étaient cousus — la flotte et la base d'Open Code — et trois ne
    l'étaient pas : le volume du disque parcourt `~/.claude` en entier, l'état
    des hooks ouvre ses réglages, et le compte MCP ouvre `~/.claude.json`, le
    fichier qui porte les jetons des passerelles. Le verdict dépendait donc
    de la machine de qui lance la suite, et sa durée aussi.
    """

    def test_building_the_menu_opens_nothing_under_the_real_home(self):
        import builtins
        import os as os_module

        maison = os.path.expanduser("~/.claude")
        touches = []

        vrai_open = builtins.open
        vrai_walk = os_module.walk

        def guette_open(fichier, *a, **kw):
            if str(fichier).startswith(maison):
                touches.append(str(fichier))
                raise AssertionError(f"lecture du vrai ~/.claude : {fichier}")
            return vrai_open(fichier, *a, **kw)

        def guette_walk(chemin, *a, **kw):
            if str(chemin).startswith(maison):
                touches.append(str(chemin))
                raise AssertionError(f"parcours du vrai ~/.claude : {chemin}")
            return vrai_walk(chemin, *a, **kw)

        with (
            patch.object(builtins, "open", guette_open),
            patch.object(os_module, "walk", guette_walk),
        ):
            entrees = SessionsClaudeCode()._entrees()
        self.assertEqual(touches, [])
        self.assertTrue(entrees, "le menu s'est bien construit")


class UnListageMuetNEstPasUneSessionVivante(unittest.TestCase):
    """L'écran de ménage : la garde tombe fermée, et elle dit pourquoi.

    Un listage qui n'a pas répondu — `claude` hors du PATH du processus qui
    lance le menu, compte déconnecté, délai dépassé — protège autant qu'une
    session réellement vivante. Mais « vivante, non proposée » est une MESURE,
    et l'annoncer sans l'avoir prise envoie chercher des sessions à fermer qui
    n'existent pas.
    """

    def _ecran(self, vivantes):
        from script.todo.assistant.agents import disque
        from script.todo.todo import TODO

        histoires = [
            disque.Historique(
                session="aaaaaaaa-1111-4111-8111-111111111111",
                octets=4096,
                fichiers=3,
                plus_gros=2048,
                vivante=vivantes is None,
            )
        ]
        sorti = []
        with (
            patch.object(TODO, "_claude_vivantes", staticmethod(lambda: vivantes)),
            patch.object(disque, "mesurer", lambda *a, **k: []),
            patch.object(disque, "historiques", lambda **k: list(histoires)),
            patch.object(TODO, "fill_help_info", lambda self, c: ""),
            patch("click.prompt", side_effect=["0"]),
            patch(
                "builtins.print",
                side_effect=lambda *a, **k: sorti.append(" ".join(str(x) for x in a)),
            ),
            patch("script.todo.todo_telemetry.record"),
        ):
            TODO()._agents_disque()
        return "\n".join(sorti)

    def test_a_silent_listing_is_not_announced_as_alive(self):
        rendu = self._ecran(None)
        self.assertIn(t("not asked: the listing did not answer"), rendu)
        self.assertNotIn(t("alive, not offered"), rendu)
        self.assertIn(t("the listing did not answer, so nothing is offered."), rendu)
        self.assertNotIn(t("every session with a history is alive."), rendu)

    def test_a_listing_that_answered_still_names_a_live_session(self):
        """La couture ne doit pas avoir éteint le cas ordinaire."""
        rendu = self._ecran({"aaaaaaaa-1111-4111-8111-111111111111"})
        self.assertIn(t("removable"), rendu)
        self.assertNotIn(t("not asked: the listing did not answer"), rendu)


class UnReglageIllisibleNEstPasUnReglageSansHooks(unittest.TestCase):
    """Le libellé du menu des hooks, qui est ce qu'on lit d'abord.

    Confondre « on n'a pas su relire » avec « aucun posé » invite à en poser
    un par-dessus : deux blocs de hooks écrivent chaque événement deux fois,
    par deux processus.
    """

    def _libelle(self, global_, depot, anciennes=None, manquants=None):
        from script.todo.assistant.agents import pose
        from script.todo.todo import TODO

        etat = {
            pose.GLOBAL: ("/ou/que/ce/soit/settings.json", global_),
            pose.DEPOT: ("/un/depot/.claude/settings.json", depot),
        }
        with (
            patch.object(pose, "etat", lambda **kw: etat),
            patch.object(pose, "anciennes_formes", lambda **kw: anciennes or {}),
            patch.object(pose, "introuvables", lambda **kw: manquants or {}),
        ):
            return TODO()._agents_hooks_etat()

    def test_a_missing_file_carries_the_mark(self):
        """Le compte est vrai et rien ne s'enregistre : la marque le dit."""
        from script.todo.assistant.agents import pose
        from script.todo.assistant_menu import MARQUE

        libelle = self._libelle(
            ["PreToolUse"], [], manquants={pose.GLOBAL: ("/disparu/evenement.py",)}
        )
        self.assertEqual(libelle, f"{t('global')} {MARQUE['unknown']}")

    def test_an_older_form_carries_the_mark(self):
        from script.todo.assistant.agents import pose
        from script.todo.assistant_menu import MARQUE

        libelle = self._libelle(
            ["PreToolUse"], [], anciennes={pose.GLOBAL: ("PreToolUse",)}
        )
        self.assertIn(MARQUE["unknown"], libelle)

    def test_an_unreadable_settings_file_says_so(self):
        self.assertEqual(self._libelle(None, []), t("unreadable settings"))

    def test_nothing_installed_still_says_so(self):
        self.assertEqual(self._libelle([], []), t("none installed"))

    def test_one_installed_and_one_unreadable_carries_the_mark(self):
        """Le compte affiché est vrai et incomplet : la marque le dit."""
        from script.todo.assistant_menu import MARQUE

        libelle = self._libelle(["PreToolUse"], None)
        self.assertIn(t("global"), libelle)
        self.assertIn(MARQUE["unknown"], libelle)

    def test_both_installed_carries_no_mark(self):
        from script.todo.assistant_menu import MARQUE

        libelle = self._libelle(["PreToolUse"], ["PreToolUse"])
        self.assertEqual(libelle, t("both"))
        self.assertNotIn(MARQUE["unknown"], libelle)


class UneFormeAnterieureDesHooksSeSignale(unittest.TestCase):
    """L'écran des hooks nomme l'endroit dont la forme est à réécrire.

    Une forme antérieure sort en 2 quand son script manque, et le choix qui
    la répare est celui qui pose au même endroit.
    """

    def _ecran(self, anciennes, manquants=None, depot=()):
        from script.todo.assistant.agents import pose
        from script.todo.todo import TODO

        sorti = []
        etat = {
            pose.GLOBAL: ("/g/settings.json", ("PreToolUse",)),
            pose.DEPOT: ("/un/depot/.claude/settings.json", depot),
        }
        with (
            patch.object(pose, "etat", lambda **kw: etat),
            patch.object(pose, "anciennes_formes", lambda **kw: anciennes),
            patch.object(pose, "introuvables", lambda **kw: manquants or {}),
            patch.object(TODO, "fill_help_info", lambda self, c: ""),
            patch("click.prompt", side_effect=["0"]),
            patch(
                "builtins.print",
                side_effect=lambda *a, **k: sorti.append(" ".join(str(x) for x in a)),
            ),
            patch("script.todo.todo_telemetry.record"),
        ):
            TODO()._agents_hooks()
        return "\n".join(sorti)

    def test_an_old_global_form_names_the_choice_that_rewrites_it(self):
        from script.todo.assistant.agents import pose

        rendu = self._ecran({pose.GLOBAL: ("PreToolUse",)})
        consigne = t(
            "Older hook form: it blocks Claude Code if its script"
            " goes missing. Rewrite it with"
        )
        self.assertIn(f"{consigne} [1]", rendu)

    def test_a_safe_form_says_nothing(self):
        rendu = self._ecran({})
        self.assertNotIn(t("Older hook form"), rendu)
        self.assertNotIn(t("names a missing file, nothing is recorded:"), rendu)

    def test_a_missing_global_file_names_it_and_the_rewrite(self):
        """Sous la forme sûre, rien ne s'enregistre sans autre signe : l'écran
        nomme le fichier, le choix qui répare et le checkout qu'il écrira."""
        from script.todo.assistant.agents import pose
        from script.todo.todo import TODO

        absent = "/disparu/" + pose.RELATIF
        rendu = self._ecran({}, {pose.GLOBAL: (absent,)})
        self.assertIn(
            f"{t('names a missing file, nothing is recorded:')} {absent}", rendu
        )
        self.assertIn(f"{t('Rewrite the hooks with')} [1]", rendu)
        from script.todo.assistant_menu import MARQUE

        self.assertIn(f"{MARQUE['unknown']} /g/settings.json", rendu)
        self.assertIn(TODO._agents_racine(), rendu)

    def test_an_older_form_without_its_script_is_shown_blocking(self):
        from script.todo.assistant.agents import pose
        from script.todo.assistant_menu import MARQUE

        absent = "/disparu/" + pose.RELATIF
        rendu = self._ecran({pose.GLOBAL: ("PreToolUse",)}, {pose.GLOBAL: (absent,)})
        bloque = t(
            "older form with its script missing: Claude Code"
            " refuses every tool call and prompt now:"
        )
        self.assertIn(f"{MARQUE['no']} {bloque} {absent}", rendu)
        self.assertNotIn(t("Rewrite the hooks with"), rendu)

    def test_a_missing_repository_file_says_what_to_install(self):
        from script.todo.assistant.agents import pose

        rendu = self._ecran(
            {}, {pose.DEPOT: ("interprete-absent",)}, depot=("PreToolUse",)
        )
        self.assertIn("interprete-absent", rendu)
        self.assertNotIn(t("Rewrite the hooks with"), rendu)
        self.assertIn(t("Assistant › IA › Telemetry hooks.").split()[0], rendu)


class LeDefautAnnonceEstCeluiQueDonneEntree(unittest.TestCase):
    """L'étoile, l'invite et Entrée désignent la même interface.

    Les deux questions mettent l'étoile sur les tours en ligne : l'invite le
    dit, et Entrée seule y mène.
    """

    def _demander(self, methode):
        todo = todo_module.TODO.__new__(todo_module.TODO)
        invites = []

        def repondre(invite):
            invites.append(invite)
            return ""

        with (
            patch("script.todo.todo_prefs.get", return_value="ask"),
            patch("builtins.input", side_effect=repondre),
            patch("builtins.print"),
        ):
            choix = getattr(todo, methode)()
        return choix, invites[0]

    def test_enter_picks_the_starred_line_by_line_prompts(self):
        for methode in ("_llm_ask_ui", "_apertus_ask_ui"):
            with self.subTest(methode=methode):
                choix, invite = self._demander(methode)
                self.assertEqual(choix, "cli")
                self.assertEqual(invite, t("Choice (1-2, default 2): "))


class InstallerUnHarnaisDepuisIA(unittest.TestCase):
    """Assistant › IA › Installation › Installer un harnais : tous les harnais.

    Rien ne s'installe ici : `_harnais_poser`, qui montre la commande et
    exige un oui, est remplacé, et seul ce qui lui est passé est lu.
    """

    def _installer(self, cle, chemin):
        import io
        from contextlib import redirect_stdout

        from script.todo.assistant.harness import registre as reg
        from script.todo.todo import TODO

        sortie = io.StringIO()
        with (
            patch.object(TODO, "_harnais_poser") as poser,
            patch.object(
                reg,
                "etat_de",
                side_effect=lambda h, **_: reg.Etat(harnais=h, chemin=chemin),
            ),
            redirect_stdout(sortie),
        ):
            TODO()._ia_installer(cle)
        poser.assert_called_once()
        return poser.call_args.args[0], sortie.getvalue()

    def test_claude_absent_passe_par_la_pose(self):
        harnais, sortie = self._installer("claude", "")
        self.assertEqual(harnais.binaire, "claude")
        self.assertNotIn(t("Installing again fetches the latest version."), sortie)

    def test_opencode_absent_passe_par_la_pose(self):
        harnais, _ = self._installer("opencode", "")
        self.assertEqual(harnais.binaire, "opencode")

    def test_un_harnais_present_dit_ou_il_est_avant_la_pose(self):
        chemin = "/srv/outils/bin/claude"
        harnais, sortie = self._installer("claude", chemin)
        self.assertEqual(harnais.binaire, "claude")
        self.assertIn(chemin, sortie)
        self.assertIn(t("Installing again fetches the latest version."), sortie)

    def test_le_libelle_dit_ce_qui_est_deja_en_place(self):
        from script.todo.assistant.harness import registre as reg
        from script.todo.todo import TODO

        def etats():
            return [
                reg.Etat(harnais=h, chemin="/srv/bin/x" if h.cle == "claude" else "")
                for h in reg.HARNAIS
            ]

        capture = []
        with (
            patch.object(TODO, "_harnais_etats", lambda self: etats()),
            patch.object(
                TODO,
                "fill_help_info",
                lambda self, choices: capture.extend(choices) or "",
            ),
            patch("script.todo.assistant.claude_sessions.fleet", return_value=[]),
            patch(
                "script.todo.assistant.harness.opencode.lire_base",
                return_value=[],
            ),
            patch("script.todo.assistant.agents.disque.mesurer", return_value=[]),
            patch(
                "script.todo.assistant.agents.pose.etat",
                return_value={"global": ("/g", []), "depot": ("/d", [])},
            ),
            patch(
                "script.todo.assistant.agents.pose.anciennes_formes",
                return_value={},
            ),
            patch(
                "script.todo.assistant.agents.pose.introuvables",
                return_value={},
            ),
            patch("script.todo.assistant.agents.mcp.declares", return_value=[]),
            patch("click.prompt", side_effect=["0"]),
            patch("script.todo.todo_telemetry.record"),
        ):
            TODO().prompt_assistant_ia()
        libelles = [c["prompt_description"] for c in capture if "section" not in c]
        total = len(reg.HARNAIS)
        self.assertIn(
            f"{t('Install a harness…')}  (1/{total} {t('installed')})", libelles
        )

    def _sous_menu(self, reponses, chemins=None, mesures=("claude", "opencode")):
        """Le sous-menu ; rend (libellés, clés passées à `_ia_installer`)."""
        from script.todo.assistant.harness import registre as reg
        from script.todo.todo import TODO

        chemins = chemins or {}
        capture, poses = [], []
        reponses = list(reponses)
        with (
            patch.object(
                TODO,
                "_harnais_etats",
                lambda self: [
                    reg.Etat(harnais=h, chemin=chemins.get(h.cle, ""))
                    for h in reg.HARNAIS
                ],
            ),
            patch.object(
                reg,
                "installation",
                side_effect=lambda h, **_: (
                    ("vrai", "~/bin") if h.cle in mesures else None
                ),
            ),
            patch.object(
                TODO,
                "fill_help_info",
                lambda self, choices: capture.append(list(choices)) or "",
            ),
            patch.object(TODO, "_ia_installer", lambda self, cle: poses.append(cle)),
            patch("click.prompt", side_effect=lambda *a, **kw: reponses.pop(0)),
            patch("builtins.print"),
        ):
            TODO()._ia_installation()
        return [c["prompt_description"] for c in capture[0]], poses

    def test_le_sous_menu_a_une_ligne_par_harnais_du_registre(self):
        from script.todo.assistant.harness import registre as reg

        libelles, _ = self._sous_menu(["0"])
        self.assertEqual(len(reg.HARNAIS), len(libelles))

    def test_chaque_ligne_dit_ce_qui_est_en_place_ou_non_mesure(self):
        libelles, _ = self._sous_menu(
            ["0"], chemins={"claude": "/srv/bin/claude"}, mesures=("claude", "codex")
        )
        self.assertEqual(f"{t('Install Claude Code')}  ({t('installed')})", libelles[0])
        self.assertEqual(
            f"{t('Install Hermes')}  ({t('install not measured')})", libelles[2]
        )
        self.assertEqual(t("Install Codex"), libelles[3])

    def test_l_arbre_de_la_telemetrie_relance_chaque_entree(self):
        """Une entrée qu'il ne sait pas relancer n'y serait qu'un nom."""
        from script.todo import todo_telemetry
        from script.todo.assistant.harness import registre as reg

        def trouver(noeud, chemin):
            if not chemin:
                return noeud
            for enfant in noeud.get("children", []):
                if enfant.get("label") == chemin[0]:
                    return trouver(enfant, chemin[1:])
            return None

        arbre = todo_telemetry.build_code_tree()
        installation = trouver(arbre, ["Assistant", "IA", "Installation"])
        self.assertIsNotNone(installation)
        self.assertEqual(
            [f"_ia_installer_{h.cle}" for h in reg.HARNAIS],
            [enfant.get("method") for enfant in installation["children"]],
        )

    def test_chaque_rang_pose_son_harnais(self):
        from script.todo.assistant.harness import registre as reg

        rangs = [str(r) for r in range(1, len(reg.HARNAIS) + 1)]
        _, poses = self._sous_menu([*rangs, "0"])
        self.assertEqual([h.cle for h in reg.HARNAIS], poses)

    def test_un_rang_hors_liste_ne_pose_rien(self):
        from script.todo.assistant.harness import registre as reg

        _, poses = self._sous_menu([str(len(reg.HARNAIS) + 1), "x", "0"])
        self.assertEqual([], poses)


class LePortDApertus(unittest.TestCase):
    """Le port que l'installation retient et note, puis que la vérification,
    la conversation et la désinstallation relisent. Rien ne part vers une
    cible : le lanceur de commandes est remplacé, et le journal vit dans le
    dossier temporaire du module."""

    def setUp(self):
        from script.todo.todo import TODO

        _apertus_state._path().unlink(missing_ok=True)
        self.addCleanup(_apertus_state._path().unlink, missing_ok=True)
        self.todo = TODO()
        self.state = self.todo._apertus_state()
        self.state["moteur"], self.state["modele"] = "vllm", "8b-q4"

    def _sonde(self, code, lignes):
        import io
        from contextlib import redirect_stdout

        sortie = io.StringIO()
        with (
            patch.object(
                self.todo.execute,
                "exec_command_live",
                return_value=(code, lignes),
            ) as lanceur,
            redirect_stdout(sortie),
        ):
            port = self.todo._apertus_choisir_port("vllm", "8b-q4", self.state["cible"])
        self.lanceur = lanceur
        return port, sortie.getvalue()

    def test_le_port_note_est_relu_pour_le_meme_moteur(self):
        _apertus_state.commencer("local", "vllm", "8b-q4", 9, port=8003)
        self.assertEqual(8003, self.todo._apertus_port())

    def test_un_journal_d_un_autre_moteur_rend_le_port_par_defaut(self):
        _apertus_state.commencer("local", "llamacpp", "8b-q4", 9, port=8083)
        self.assertEqual(8000, self.todo._apertus_port())

    def test_un_journal_sans_port_rend_le_port_par_defaut(self):
        _apertus_state.commencer("local", "vllm", "8b-q4", 9)
        self.assertEqual(8000, self.todo._apertus_port())

    def test_la_sonde_retient_un_port_libre_et_le_dit(self):
        port, sortie = self._sonde(0, ["8002"])
        self.assertEqual(8002, port)
        self.assertIn(
            t("Port %s is taken on this target; %s will listen on %s.")
            % (8000, "vLLM", 8002),
            sortie,
        )
        self.assertIn("seq 8000", self.lanceur.call_args.args[0])

    def test_notre_serveur_repris_n_est_pas_dit_port_pris(self):
        """8000 est libre, notre serveur tourne sur 8003 : il est repris, et
        rien n'annonce un conflit sur 8000."""
        from script.todo.assistant import apertus as apt

        port, sortie = self._sonde(0, [f"{apt.MARQUE_REPRIS}: 8003", "8003"])
        self.assertEqual(8003, port)
        self.assertIn(
            t("%s already serves this model on port %s; it is reused.")
            % ("vLLM", 8003),
            sortie,
        )
        self.assertNotIn(
            t("Port %s is taken on this target; %s will listen on %s.")
            % (8000, "vLLM", 8003),
            sortie,
        )

    def test_un_outil_manquant_garde_le_port_par_defaut_et_le_dit(self):
        from script.todo.assistant import apertus as apt

        port, sortie = self._sonde(2, [f"{apt.MARQUE_OUTIL}: curl"])
        self.assertEqual(8000, port)
        self.assertIn(
            t("%s is missing on this target; the port is not probed, %s keeps %s.")
            % ("curl", "vLLM", 8000),
            sortie,
        )

    def test_sans_port_libre_l_installation_s_arrete(self):
        port, sortie = self._sonde(1, ["apertus: no free port: 8000-8009"])
        self.assertIsNone(port)
        self.assertIn(
            t("No free port from %s to %s on this target.") % (8000, 8009), sortie
        )

    def test_une_sonde_muette_rend_le_port_par_defaut(self):
        port, _sortie = self._sonde(255, [])
        self.assertEqual(8000, port)

    def test_un_moteur_sans_port_en_argument_ne_sonde_rien(self):
        with patch.object(self.todo.execute, "exec_command_live") as lanceur:
            port = self.todo._apertus_choisir_port(
                "ollama", "8b-q4", self.state["cible"]
            )
        self.assertEqual(11434, port)
        lanceur.assert_not_called()

    def test_la_desinstallation_vise_le_port_note(self):
        _apertus_state.commencer("local", "vllm", "8b-q4", 9, port=8004)
        lances = []
        with (
            patch.object(
                self.todo.execute,
                "exec_command_live",
                side_effect=lambda commande, **kw: lances.append(commande) or 0,
            ),
            patch("click.prompt", return_value=self.state["cible"]["label"]),
            patch("builtins.print"),
        ):
            self.todo._apertus_desinstaller()
        arrets = [c for c in lances if "pkill" in c]
        self.assertEqual(1, len(arrets))
        self.assertIn("--port 8004", arrets[0])

    def test_l_installation_note_le_port_retenu(self):
        from script.todo.assistant import apertus as apt

        lances = []

        def lancer(commande, **kw):
            lances.append(commande)
            if "seq 8000" in commande:
                return 0, ["8001"]
            # Les tests de complétion échouent : chaque étape se joue.
            if "command -v" in commande or "grep -qF" in commande:
                return 1, []
            return 0, []

        with (
            patch.object(self.todo.execute, "exec_command_live", side_effect=lancer),
            patch("click.prompt", return_value="o"),
            patch.object(type(self.todo), "_apertus_ask_ui", return_value="cli"),
            patch.object(
                type(self.todo), "_apertus_ecoute", return_value=("127.0.0.1", "")
            ),
            patch.object(type(self.todo), "_apertus_verifier"),
            patch("builtins.print"),
        ):
            self.todo._apertus_installer()
        self.assertEqual(8001, _apertus_state.lire("local").get("port"))
        self.assertEqual(
            apt.MODELES["8b-q4"].reference["vllm"],
            _apertus_state.lire("local").get("reference"),
        )
        service = [c for c in lances if "nohup vllm" in c]
        self.assertEqual(1, len(service))
        self.assertIn("--port 8001 ", service[0])


class LesReservesDuBuildVllm(unittest.TestCase):
    """Le build vLLM d'un modèle porte ses réserves en données — provenance
    communautaire, génération de GPU exigée — et le menu les affiche sous
    vLLM seulement : ligne du modèle du menu Apertus, liste des modèles et
    plan. Rien ne part vers une cible."""

    def setUp(self):
        from script.todo.todo import TODO

        _apertus_state._path().unlink(missing_ok=True)
        self.addCleanup(_apertus_state._path().unlink, missing_ok=True)
        self.todo = TODO()
        self.state = self.todo._apertus_state()

    def _liste_des_modeles(self, moteur):
        self.state["moteur"] = moteur
        with (
            patch("click.prompt", return_value="0") as question,
            patch("builtins.print"),
        ):
            self.todo._apertus_modele()
        return question.call_args.args[0]

    def _plan(self, moteur, modele):
        import io
        from contextlib import redirect_stdout

        self.state["moteur"], self.state["modele"] = moteur, modele

        def lancer(commande, **kw):
            if "seq " in commande:
                return 0, [str(self.todo._apertus_port())]
            return 1, []

        sortie = io.StringIO()
        with (
            patch.object(self.todo.execute, "exec_command_live", side_effect=lancer),
            patch("click.prompt", return_value="n"),
            patch.object(
                type(self.todo), "_apertus_ecoute", return_value=("127.0.0.1", "")
            ),
            redirect_stdout(sortie),
        ):
            self.todo._apertus_installer()
        return sortie.getvalue()

    def _ligne(self, liste, cle, moteur):
        """La ligne de la liste qui porte le modèle `cle`, choisie par son
        nom sous ce moteur, que le catalogue donne."""
        from script.todo.assistant import apertus as apt

        nom = self.todo._apertus_nom(apt.MODELES[cle], moteur)
        (ligne,) = [x for x in liste.splitlines() if f"{nom}  (" in x]
        return ligne

    def test_la_liste_des_modeles_signale_le_build_communautaire(self):
        q4 = [t("community build"), t("native on NVIDIA %s") % "Blackwell"]
        q8 = t("native from NVIDIA %s on") % "Ada/Hopper"
        liste = self._liste_des_modeles("vllm")
        ligne = self._ligne(liste, "8b-q4", "vllm")
        self.assertIn("(NVFP4)", ligne)
        for note in q4:
            self.assertIn(note, ligne)
        ligne = self._ligne(liste, "8b-q8", "vllm")
        self.assertIn("(FP8)", ligne)
        self.assertIn(q8, ligne)
        self.assertNotIn(q4[0], ligne)
        liste = self._liste_des_modeles("ollama")
        self.assertIn("(Q4_K_M)", self._ligne(liste, "8b-q4", "ollama"))
        for note in q4 + [q8]:
            self.assertNotIn(note, liste)
        liste = self._liste_des_modeles("mlx")
        self.assertIn("(MLX INT4)", self._ligne(liste, "8b-q4", "mlx"))
        ligne = self._ligne(liste, "mini-1.5b", "mlx")
        self.assertIn(f"({t('distilled')}, MLX INT4)", ligne)

    def test_le_menu_apertus_signale_le_build_sur_la_ligne_du_modele(self):
        courtes = [t("community build"), t("native on NVIDIA %s") % "Blackwell"]
        for moteur, attendu in (("vllm", True), ("llamacpp", False)):
            self.state["moteur"], self.state["modele"] = moteur, "8b-q4"
            with (
                self.subTest(moteur=moteur),
                patch.object(self.todo, "_apertus_label", return_value=""),
                patch("click.prompt", return_value="0") as question,
                patch("builtins.print"),
            ):
                self.todo._apertus_menu()
                (ligne,) = [
                    x
                    for x in question.call_args.args[0].splitlines()
                    if t("Model - full 8B, or distilled Mini") in x
                ]
                for note in courtes:
                    self.assertEqual(attendu, note in ligne)
                schema = "(NVFP4)" if attendu else "(Q4_K_M)"
                self.assertIn(schema, ligne)

    def test_le_plan_vllm_porte_les_reserves_du_build(self):
        communautaire = t(
            "Community build, published by neither the model's publisher nor a vendor."
        )
        gpu = (
            t(
                "Its native kernels need an NVIDIA %s GPU; on an older one, vLLM"
                " falls back by default to 16-bit activations if a weight-only"
                " kernel runs there (Marlin: Turing or later)."
            )
            % "Blackwell"
        )
        gpu_suivants = (
            t(
                "Its native kernels need an NVIDIA %s GPU or newer; on an older"
                " one, vLLM falls back by default to 16-bit activations if a"
                " weight-only kernel runs there (Marlin: Turing or later)."
            )
            % "Ada/Hopper"
        )
        sortie = self._plan("vllm", "8b-q4")
        self.assertIn(t("Cancelled."), sortie)
        self.assertIn("🧠 Apertus 8B Instruct (NVFP4) —", sortie)
        self.assertIn(communautaire, sortie)
        self.assertIn(gpu, sortie)
        sortie = self._plan("vllm", "8b-q8")
        self.assertIn("🧠 Apertus 8B Instruct (FP8) —", sortie)
        self.assertIn(gpu_suivants, sortie)
        self.assertNotIn(communautaire, sortie)
        self.assertNotIn(gpu, sortie)
        sortie = self._plan("llamacpp", "8b-q4")
        self.assertIn(t("Cancelled."), sortie)
        self.assertIn("🧠 Apertus 8B Instruct (Q4_K_M) —", sortie)
        for phrase in (communautaire, gpu, gpu_suivants):
            self.assertNotIn(phrase, sortie)


class LeJournalFaitFoi(unittest.TestCase):
    """Le journal d'installation dit ce qui a été POSÉ sur une cible ; la
    session ne dit que ce que le menu propose. Installer, reprendre et
    désinstaller suivent le journal. Rien ne part vers une cible."""

    def setUp(self):
        _apertus_state._path().unlink(missing_ok=True)
        self.addCleanup(_apertus_state._path().unlink, missing_ok=True)

    def _todo(self):
        from script.todo.todo import TODO

        return TODO()

    def test_la_session_adopte_le_journal_a_son_ouverture(self):
        _apertus_state.commencer("local", "vllm", "mini-1.5b", 9)
        state = self._todo()._apertus_state()
        self.assertEqual(("vllm", "mini-1.5b"), (state["moteur"], state["modele"]))

    def test_un_journal_aux_cles_inconnues_laisse_la_session(self):
        from script.todo.assistant import apertus as apt

        _apertus_state.commencer("local", "moteur-invente", "8b-q4", 9)
        state = self._todo()._apertus_state()
        self.assertEqual(
            (apt.MOTEUR_DEFAUT, apt.MODELE_DEFAUT), (state["moteur"], state["modele"])
        )

    def test_choisir_une_cible_adopte_son_journal(self):
        from script.todo.assistant import discover as llm_disc

        _apertus_state.commencer("atelier.invalid", "llamacpp", "70b-q4", 9)
        todo = self._todo()
        reponses = ["2", "atelier.invalid"]
        with (
            patch.object(llm_disc, "qemu_hosts", return_value=[]),
            patch.object(llm_disc, "ssh_hosts", return_value=[]),
            patch("click.prompt", side_effect=lambda *a, **kw: reponses.pop(0)),
            patch("builtins.print"),
        ):
            todo._apertus_cible()
        state = todo._apertus_state()
        self.assertEqual("atelier.invalid", state["cible"]["destination"])
        self.assertEqual(("llamacpp", "70b-q4"), (state["moteur"], state["modele"]))

    def test_la_desinstallation_suit_le_journal_et_non_la_session(self):
        from script.todo.assistant import apertus as apt

        ref = apt.MODELES["8b-q4"].reference["vllm"]
        _apertus_state.commencer("local", "vllm", "8b-q4", 9, port=8004, reference=ref)
        todo = self._todo()
        state = todo._apertus_state()
        state["moteur"], state["modele"] = "ollama", "mini-0.5b"
        lances = []
        with (
            patch.object(
                todo.execute,
                "exec_command_live",
                side_effect=lambda commande, **kw: lances.append(commande) or 0,
            ),
            patch("click.prompt", return_value=state["cible"]["label"]),
            patch("builtins.print"),
        ):
            todo._apertus_desinstaller()
        self.assertEqual(1, len(lances))
        self.assertFalse([c for c in lances if "ollama" in c], lances)
        motif = apt.motif_service("vllm", ref, 8004)
        self.assertIn(motif, lances[0])

    def _desinstaller(self, todo, code=0, reponses=()):
        """Désinstalle, chaque commande rendant `code`. La cible se retape
        d'abord, puis viennent `reponses`. Rend (commandes, sortie)."""
        import io
        from contextlib import redirect_stdout

        lances = []
        file = [todo._apertus_state()["cible"]["label"], *reponses]
        sortie = io.StringIO()
        with (
            patch.object(
                todo.execute,
                "exec_command_live",
                side_effect=lambda commande, **kw: lances.append(commande) or code,
            ),
            patch("click.prompt", side_effect=lambda *a, **kw: file.pop(0)),
            redirect_stdout(sortie),
        ):
            todo._apertus_desinstaller()
        self.assertEqual([], file)
        self.sortie = sortie.getvalue()
        return lances

    def test_une_desinstallation_en_echec_garde_le_journal(self):
        """Cible injoignable : ssh sort 255. Le journal est la seule trace
        du serveur qui tourne peut-être encore ; il reste, et ne s'efface
        que sur un oui explicite."""
        _apertus_state.commencer("local", "vllm", "8b-q4", 8, port=8001)
        avant = _apertus_state.lire("local")
        self._desinstaller(self._todo(), code=255, reponses=["n"])
        self.assertEqual(avant, _apertus_state.lire("local"))
        self.assertNotIn(t("Removed."), self.sortie)
        self.assertIn(
            t("The install record of this target is kept, so Uninstall can retry."),
            self.sortie,
        )
        self._desinstaller(self._todo(), code=255, reponses=["o"])
        self.assertEqual({}, _apertus_state.lire("local"))

    def test_sous_ollama_le_demon_ne_s_arrete_que_s_il_a_ete_lance(self):
        """Un démon trouvé en marche sert peut-être d'autres modèles : seul
        le modèle part. Lancé par l'installation, il s'arrête aussi."""
        for lance, arret in ((False, False), (True, True)):
            with self.subTest(service_lance=lance):
                _apertus_state.commencer("local", "ollama", "8b-q4", 9)
                _apertus_state.noter_tire("local")
                if lance:
                    _apertus_state.noter_service("local")
                lances = self._desinstaller(self._todo())
                self.assertIn("ollama rm", lances[0])
                self.assertEqual(
                    arret, any("systemctl" in c or "pkill" in c for c in lances)
                )
                self.assertEqual({}, _apertus_state.lire("local"))

    def test_le_rendu_texte_note_le_service_qu_il_lance(self):
        """Le service qui répondait déjà est sauté, et n'est pas noté ;
        celui que l'étape lance l'est. Une étape de service sortie en
        erreur rend la note d'avant : elle n'a rien démarré qu'une
        désinstallation doive arrêter. Sous Ollama, l'installation du moteur
        compte aussi : l'installateur amont démarre le démon, et l'étape de
        service se saute ensuite."""
        from script.todo.assistant import apertus as apt

        cible = {"kind": "local", "destination": ""}
        liste = apt.etapes("ollama", "8b-q4", cible)
        service = [e for e in liste if e.cle == "service"][0]
        paquet = [e for e in liste if e.cle == "paquet"][0]
        cas = ((0, 0, 1, False), (0, 1, 1, False), (0, 1, 0, True), (1, 0, 1, True))
        for present, deja, code_service, attendu in cas:
            with self.subTest(
                moteur_present=present == 0,
                service_actif=deja == 0,
                service_reussi=code_service == 0,
            ):
                # Sans l'oubli, le champ survivrait d'un cas au suivant.
                _apertus_state.oublier("local")
                _apertus_state.commencer("local", "ollama", "8b-q4", len(liste))

                def lancer(commande, **kw):
                    # Le service échoue ; les autres tests de complétion
                    # échouent, leurs étapes passent.
                    if commande == service.deja_fait:
                        return deja, []
                    if commande == paquet.deja_fait:
                        return present, []
                    if commande == service.commande:
                        return code_service, []
                    return (1 if commande in faits else 0), []

                faits = {e.deja_fait for e in liste if e.deja_fait}

                todo = self._todo()
                with (
                    patch.object(todo.execute, "exec_command_live", side_effect=lancer),
                    patch("builtins.print"),
                ):
                    todo._apertus_jouer(liste, "local", 1, "ollama")
                self.assertEqual(
                    attendu, _apertus_state.lire("local").get("service_lance")
                )

    def test_tout_recommencer_puis_renoncer_garde_le_journal(self):
        """Le journal d'une tentative interrompue ne s'efface pas avant la
        confirmation : renoncer au plan laisse la trace de ce qu'elle a
        lancé."""
        from script.todo.todo import TODO

        _apertus_state.commencer("local", "vllm", "8b-q4", 8, port=8003)
        _apertus_state.noter_service("local")
        _apertus_state.avancer("local", 5)
        _apertus_state.noter_echec("local", "tirer", "tirer", 1, "")
        avant = _apertus_state.lire("local")
        todo = self._todo()
        with (
            patch.object(todo.execute, "exec_command_live", return_value=(0, ["8003"])),
            patch.object(TODO, "_apertus_reprise", return_value=1),
            patch("click.prompt", return_value="n"),
            patch("builtins.print"),
        ):
            todo._apertus_installer()
        self.assertEqual(avant, _apertus_state.lire("local"))

    def test_une_installation_posee_bloque_un_autre_moteur(self):
        """Le journal ne tient qu'une installation par cible : en ouvrir une
        autre ferait perdre à Désinstaller le serveur qui tourne."""
        import io
        from contextlib import redirect_stdout

        from script.todo.assistant import apertus as apt

        _apertus_state.commencer("local", "vllm", "8b-q4", 8, port=8000)
        _apertus_state.terminer("local")
        avant = _apertus_state.lire("local")
        todo = self._todo()
        state = todo._apertus_state()
        state["moteur"], state["modele"] = "llamacpp", "8b-q4"
        sortie = io.StringIO()
        with (
            patch.object(todo.execute, "exec_command_live") as lanceur,
            patch("click.prompt") as question,
            redirect_stdout(sortie),
        ):
            todo._apertus_installer()
        lanceur.assert_not_called()
        question.assert_not_called()
        self.assertIn(
            t(
                "This target already has %s with %s; uninstall it before"
                " installing another engine or model."
            )
            % ("vLLM", todo._apertus_nom(apt.MODELES["8b-q4"], "vllm")),
            sortie.getvalue(),
        )
        self.assertEqual(avant, _apertus_state.lire("local"))

    def test_un_ecran_ferme_en_route_laisse_une_reprise(self):
        """L'écran plein fermé après deux étapes : la troisième est notée
        interrompue, rien n'est dit installé, et ni la vérification ni le
        message de succès ne suivent."""
        from script.todo import apertus_form, textual_setup
        from script.todo.assistant import apertus as apt

        def ferme_en_route(liste, depart, on_step=None, on_launch=None):
            on_step(1, liste[0].cle, 0, "", 0, False)
            on_step(2, liste[1].cle, 0, "", 0, True)
            return None

        todo = self._todo()
        verifier = []
        with (
            patch.object(
                todo.execute, "exec_command_live", return_value=(0, ["11434"])
            ),
            patch("click.prompt", return_value="o"),
            patch.object(type(todo), "_apertus_ask_ui", return_value="tui"),
            patch.object(
                type(todo), "_apertus_verifier", side_effect=lambda: verifier.append(1)
            ),
            patch.object(textual_setup, "ensure", return_value=True),
            patch.object(apertus_form, "run_apertus_progress", ferme_en_route),
            patch("builtins.print"),
        ):
            todo._apertus_installer()
        liste = apt.etapes("ollama", "8b-q4", {"kind": "local"})
        etat = _apertus_state.lire("local")
        self.assertEqual(liste[2].cle, etat["etape_echouee"])
        self.assertEqual(2, etat["etape_faite"])
        self.assertFalse(etat.get("fin"))
        self.assertTrue(_apertus_state.a_reprendre("local"))
        self.assertEqual([], verifier)

    def test_la_desinstallation_arrete_la_reference_notee(self):
        """Le catalogue a changé de build depuis le lancement : l'arrêt vise
        ce qui tourne, et non ce que le catalogue nomme aujourd'hui."""
        from script.todo.assistant import apertus as apt

        _apertus_state.commencer(
            "local", "vllm", "8b-q4", 9, port=8000, reference="modele-invente/lance"
        )
        lances = self._desinstaller(self._todo())
        self.assertIn(
            apt.motif_service("vllm", "modele-invente/lance", 8000), lances[0]
        )
        catalogue = apt.MODELES["8b-q4"].reference["vllm"]
        self.assertNotIn(catalogue, lances[0])
        self.assertEqual({}, _apertus_state.lire("local"))

    def test_un_journal_sans_reference_arrete_les_poids_pleins_du_8b(self):
        from script.todo.assistant import apertus as apt

        _apertus_state.commencer("local", "vllm", "8b-q8", 9)
        lances = self._desinstaller(self._todo())
        depot = apt.MODELES["8b-q8"].depot
        self.assertIn(apt.motif_service("vllm", depot, 8000), lances[0])

    def test_un_autre_build_pose_bloque_l_installation(self):
        """Reprendre tirerait le nouveau build à côté de l'ancien ;
        recommencer effacerait la seule trace de celui qui tourne."""
        import io
        from contextlib import redirect_stdout

        from script.todo.assistant import apertus as apt

        _apertus_state.commencer("local", "vllm", "8b-q4", 9, port=8000)
        _apertus_state.avancer("local", 6)
        _apertus_state.noter_echec("local", "tirer", "tirer", 1, "")
        avant = _apertus_state.lire("local")
        todo = self._todo()
        sortie = io.StringIO()
        with (
            patch.object(todo.execute, "exec_command_live") as lanceur,
            patch("click.prompt") as question,
            redirect_stdout(sortie),
        ):
            todo._apertus_installer()
        lanceur.assert_not_called()
        question.assert_not_called()
        modele = apt.MODELES["8b-q4"]
        self.assertIn(
            t(
                "This target serves %s, which the catalogue no longer names"
                " for this model; remove it before installing %s."
            )
            % (modele.depot, modele.reference["vllm"]),
            sortie.getvalue(),
        )
        self.assertEqual(avant, _apertus_state.lire("local"))

    def test_une_reprise_d_un_autre_moteur_repart_du_debut(self):
        """Le rang noté pour vLLM ne désigne pas la même étape sous Ollama :
        l'écran de reprise ne s'ouvre pas, et la tentative repart à neuf."""
        import io
        from contextlib import redirect_stdout

        from script.todo.todo import TODO

        _apertus_state.commencer("local", "vllm", "8b-q4", 9, port=8001)
        _apertus_state.avancer("local", 4)
        _apertus_state.noter_echec("local", "version", "version", 1, "trop ancien")
        todo = self._todo()
        state = todo._apertus_state()
        state["moteur"], state["modele"] = "ollama", "mini-0.5b"
        sortie = io.StringIO()
        with (
            patch.object(
                todo.execute, "exec_command_live", return_value=(0, [])
            ) as lanceur,
            patch.object(TODO, "_apertus_reprise") as reprise,
            patch("click.prompt", return_value="n"),
            redirect_stdout(sortie),
        ):
            todo._apertus_installer()
        reprise.assert_not_called()
        lanceur.assert_not_called()
        self.assertIn(
            t(
                "The interrupted install on this target used %s and %s;"
                " this one starts over."
            )
            % ("vllm", "8b-q4"),
            sortie.getvalue(),
        )
        self.assertIn("1. atteindre", sortie.getvalue())


class LaMemoireGpuDeVllm(unittest.TestCase):
    """La part de mémoire GPU de vLLM : demandée au choix du moteur, notée
    au journal, reprise avec lui. Rien n'est passé tant qu'elle est vide."""

    def setUp(self):
        from script.todo.todo import TODO

        _apertus_state._path().unlink(missing_ok=True)
        self.addCleanup(_apertus_state._path().unlink, missing_ok=True)
        self.todo = TODO()

    def _choisir_vllm(self, *reponses):
        from script.todo.assistant import apertus as apt

        rang = str(list(apt.MOTEURS).index("vllm") + 1)
        file = [rang, *reponses]
        sortie = []
        with (
            patch("click.prompt", side_effect=lambda *a, **kw: file.pop(0)),
            patch("builtins.print", side_effect=lambda *a, **kw: sortie.append(a)),
        ):
            self.todo._apertus_moteur()
        self.assertEqual([], file)
        return " ".join(str(x) for ligne in sortie for x in ligne)

    def test_la_session_part_sans_part_fixee(self):
        self.assertIsNone(self.todo._apertus_state()["gpu"])

    def test_choisir_vllm_demande_la_part(self):
        self._choisir_vllm("0.6")
        state = self.todo._apertus_state()
        self.assertEqual(("vllm", 0.6), (state["moteur"], state["gpu"]))
        self.assertEqual(", GPU 0.6", self.todo._apertus_gpu_suffixe())

    def test_une_part_hors_bornes_est_refusee(self):
        self._choisir_vllm("0.6")
        dit = self._choisir_vllm("1.5")
        self.assertIn(t("A fraction above 0 and at most 1, such as 0.5."), dit)
        self.assertEqual(0.6, self.todo._apertus_state()["gpu"])

    def test_un_tiret_revient_au_defaut_de_vllm(self):
        self._choisir_vllm("0.6")
        self._choisir_vllm("-")
        self.assertIsNone(self.todo._apertus_state()["gpu"])
        self.assertEqual("", self.todo._apertus_gpu_suffixe())

    def test_la_part_notee_est_reprise_avec_le_journal(self):
        from script.todo.todo import TODO

        _apertus_state.commencer("local", "vllm", "8b-q4", 9, port=8000, gpu=0.4)
        self.assertEqual(0.4, TODO()._apertus_state()["gpu"])
        _apertus_state.ecrire("local", gpu="illisible")
        self.assertIsNone(TODO()._apertus_state()["gpu"])

    def test_l_installation_passe_et_note_la_part(self):
        state = self.todo._apertus_state()
        state["moteur"], state["gpu"] = "vllm", 0.7
        lances = []

        def lancer(commande, **kw):
            lances.append(commande)
            if "seq 8000" in commande:
                return 0, ["8000"]
            if "command -v" in commande or "grep -qF" in commande:
                return 1, []
            return 0, []

        with (
            patch.object(self.todo.execute, "exec_command_live", side_effect=lancer),
            patch("click.prompt", return_value="o"),
            patch.object(type(self.todo), "_apertus_ask_ui", return_value="cli"),
            patch.object(
                type(self.todo), "_apertus_ecoute", return_value=("127.0.0.1", "")
            ),
            patch.object(type(self.todo), "_apertus_verifier"),
            patch("builtins.print"),
        ):
            self.todo._apertus_installer()
        self.assertEqual(0.7, _apertus_state.lire("local").get("gpu"))
        (service,) = [c for c in lances if "nohup vllm" in c]
        self.assertIn("--gpu-memory-utilization 0.7", service)


class LesGardesDuJournal(unittest.TestCase):
    """Ce que le journal garde d'une installation coupée, refusée ou
    reprise. Rien ne part vers une cible : les commandes sont simulées."""

    def setUp(self):
        _apertus_state._path().unlink(missing_ok=True)
        self.addCleanup(_apertus_state._path().unlink, missing_ok=True)

    def _todo(self):
        from script.todo.todo import TODO

        return TODO()

    def _tui(self, jouer):
        """`_apertus_jouer_tui` sur Ollama, l'écran plein remplacé par
        `jouer(liste, depart, on_step, on_launch)` ; rend (liste, rang)."""
        from script.todo import apertus_form, textual_setup
        from script.todo.assistant import apertus as apt

        liste = apt.etapes("ollama", "8b-q4", {"kind": "local", "destination": ""})
        _apertus_state.commencer("local", "ollama", "8b-q4", len(liste))
        todo = self._todo()
        with (
            patch.object(textual_setup, "ensure", return_value=True),
            patch.object(
                apertus_form,
                "run_apertus_progress",
                side_effect=lambda l, d, on_step=None, on_launch=None: jouer(
                    l, d, on_step, on_launch
                ),
            ),
            patch.object(todo.execute, "exec_command_live", return_value=(1, [])),
            patch("builtins.print"),
        ):
            rang = todo._apertus_jouer_tui(liste, "local", 1, "ollama")
        return liste, rang

    def test_l_ecran_ferme_apres_une_etape_ne_marque_pas_la_suivante(self):
        """« q » laisse l'étape en cours finir : celle d'après n'a jamais
        tourné, et ne se note ni tirée ni lancée."""

        def jouer(liste, depart, on_step, on_launch):
            for rang, etape in enumerate(liste[:6], 1):
                on_step(rang, etape.cle, 0, "", 0, True)
            return None

        liste, rang = self._tui(jouer)
        self.assertEqual("tirer", liste[rang - 1].cle)
        etat = _apertus_state.lire("local")
        self.assertFalse(etat.get("modele_tire"))
        self.assertFalse(etat.get("service_lance"))
        self.assertEqual("tirer", etat["etape_echouee"])

    def test_un_ctrl_c_pendant_l_ecran_garde_ce_que_l_etape_a_pu_poser(self):
        """Lancé, le téléchargement a pu tirer le modèle : la marque posée
        au lancement reste, et ce que le fil note après l'interruption ne
        l'efface pas."""
        tard = {}

        def jouer(liste, depart, on_step, on_launch):
            for rang, etape in enumerate(liste[:6], 1):
                on_step(rang, etape.cle, 0, "", 0, True)
            on_launch(7, "tirer")
            tard["note"] = on_step
            raise KeyboardInterrupt

        liste, rang = self._tui(jouer)
        self.assertEqual(7, rang)
        tard["note"](7, "tirer", -2, "", 0, False)
        etat = _apertus_state.lire("local")
        self.assertTrue(etat["modele_tire"])
        self.assertEqual("tirer", etat["etape_echouee"])

    def test_un_installateur_en_echec_qui_a_lance_le_demon_reste_note(self):
        """L'installateur d'Ollama démarre son unité en sortant, même en
        erreur : le démon qui répond après l'échec est le sien, et la
        désinstallation doit l'arrêter. Sans démon, la marque d'avant
        revient."""
        from script.todo.assistant import apertus as apt

        liste = apt.etapes("ollama", "8b-q4", {"kind": "local", "destination": ""})
        paquet = [e for e in liste if e.cle == "paquet"][0]
        service = [e for e in liste if e.cle == "service"][0]
        for repond, attendu in ((0, True), (1, False)):
            with self.subTest(demon_apres_echec=repond == 0):
                _apertus_state.oublier("local")
                _apertus_state.commencer("local", "ollama", "8b-q4", len(liste))

                def lancer(commande, **kw):
                    if commande == paquet.commande:
                        return 1, []
                    if commande == service.deja_fait:
                        return repond, []
                    return (1 if commande in faits else 0), []

                faits = {e.deja_fait for e in liste if e.deja_fait}
                todo = self._todo()
                with (
                    patch.object(todo.execute, "exec_command_live", side_effect=lancer),
                    patch("builtins.print"),
                ):
                    todo._apertus_jouer(liste, "local", 1, "ollama")
                self.assertEqual(
                    attendu, bool(_apertus_state.lire("local").get("service_lance"))
                )

    def test_desinstaller_dit_que_le_modele_non_tire_reste(self):
        import io
        from contextlib import redirect_stdout

        from script.todo.assistant import apertus as apt

        reference = apt.MODELES["8b-q4"].reference["ollama"]
        _apertus_state.commencer("local", "ollama", "8b-q4", 9, reference=reference)
        todo = self._todo()
        sortie = io.StringIO()
        with (
            patch("click.prompt", return_value="pas-la-cible"),
            patch.object(todo.execute, "exec_command_live") as lancer,
            redirect_stdout(sortie),
        ):
            todo._apertus_desinstaller()
        lancer.assert_not_called()
        phrase = t(
            "%s stays: this install record does not say it pulled it;"
            " ollama rm %s removes it."
        )
        self.assertIn(phrase % (reference, reference), sortie.getvalue())

    def test_l_etiquette_d_un_journal_illisible_compte_zero(self):
        _apertus_state.ecrire(
            "local", moteur="vllm", etape_faite="3", etape_echouee="tirer"
        )
        todo = self._todo()
        self.assertNotIn("None", todo._apertus_label())

    def test_un_ctrl_c_pendant_une_etape_note_l_interruption(self):
        """Un Ctrl+C pendant une étape ne ferme pas le CLI : l'étape coupée
        est notée interrompue, et la reprise se propose à partir d'elle."""
        from script.todo.assistant import apertus as apt

        liste = apt.etapes("vllm", "8b-q4", {"kind": "local", "destination": ""})
        _apertus_state.commencer("local", "vllm", "8b-q4", len(liste), port=8000)
        appels = []

        def lancer(commande, **kw):
            appels.append(commande)
            if commande == liste[2].commande:
                raise KeyboardInterrupt
            return 1 if commande in faits else 0, []

        faits = {e.deja_fait for e in liste if e.deja_fait}
        todo = self._todo()
        with (
            patch.object(todo.execute, "exec_command_live", side_effect=lancer),
            patch("builtins.print"),
        ):
            rang = todo._apertus_jouer(liste, "local", 1, "vllm")
        self.assertEqual(3, rang)
        etat = _apertus_state.lire("local")
        self.assertEqual(liste[2].cle, etat["etape_echouee"])
        self.assertTrue(_apertus_state.a_reprendre("local"))

    def test_le_modele_ollama_n_est_note_tire_que_si_l_etape_tourne(self):
        """Un modèle déjà là fait sauter le téléchargement : il n'est pas
        noté, et la désinstallation ne le retirera pas. Tiré par l'étape,
        il l'est ; une étape en échec rend la note d'avant."""
        from script.todo.assistant import apertus as apt

        cible = {"kind": "local", "destination": ""}
        liste = apt.etapes("ollama", "8b-q4", cible)
        tirer = [e for e in liste if e.cle == "tirer"][0]
        for present, code, attendu in ((0, 0, False), (1, 0, True), (1, 1, False)):
            with self.subTest(modele_present=present == 0, tirage_reussi=code == 0):
                _apertus_state.oublier("local")
                _apertus_state.commencer("local", "ollama", "8b-q4", len(liste))

                def lancer(commande, **kw):
                    if commande == tirer.deja_fait:
                        return present, []
                    if commande == tirer.commande:
                        return code, []
                    return (1 if commande in faits else 0), []

                faits = {e.deja_fait for e in liste if e.deja_fait}
                todo = self._todo()
                with (
                    patch.object(todo.execute, "exec_command_live", side_effect=lancer),
                    patch("builtins.print"),
                ):
                    todo._apertus_jouer(liste, "local", 1, "ollama")
                self.assertEqual(
                    attendu, bool(_apertus_state.lire("local").get("modele_tire"))
                )

    def test_reprendre_puis_renoncer_garde_l_echec(self):
        """La reprise ne touche au journal qu'après le oui : renoncer au
        plan garde l'étape en échec et son erreur, et la reprise se
        propose encore."""
        avant, reprise, invite = self._reprendre_puis(ui=None, reponse="n")
        reprise.assert_called_once()
        invite.assert_called_once()
        self.assertEqual(avant, _apertus_state.lire("local"))
        self.assertTrue(_apertus_state.a_reprendre("local"))

    def test_un_ctrl_c_au_choix_du_rendu_garde_l_echec(self):
        """Le choix du rendu est la dernière question, et passe avant toute
        écriture : un Ctrl+C à cette invite ne ferme pas le CLI et laisse
        la reprise se proposer."""
        avant, _, _ = self._reprendre_puis(ui=KeyboardInterrupt, reponse="o")
        self.assertEqual(avant, _apertus_state.lire("local"))
        self.assertTrue(_apertus_state.a_reprendre("local"))

    def _reprendre_puis(self, ui, reponse):
        """Une installation vLLM en échec à l'étape 6, reprise sur cette
        machine ; rend (journal d'avant, reprise simulée, invite du plan).
        `ui` est ce que lève la question du rendu, None pour ne pas
        l'atteindre."""
        from script.todo import todo_prefs
        from script.todo.assistant import apertus as apt
        from script.todo.todo import TODO

        _apertus_state.commencer(
            "local",
            "vllm",
            "8b-q4",
            8,
            port=8003,
            reference=apt.MODELES["8b-q4"].reference["vllm"],
        )
        _apertus_state.avancer("local", 5)
        _apertus_state.noter_echec("local", "tirer", "tirer", 1, "sortie")
        avant = _apertus_state.lire("local")
        todo = self._todo()
        state = todo._apertus_state()
        state["moteur"], state["modele"] = "vllm", "8b-q4"
        with (
            patch.object(TODO, "_apertus_reprise", return_value=6) as reprise,
            patch("click.prompt", return_value=reponse) as invite,
            patch.object(todo_prefs, "get", return_value="ask"),
            patch("builtins.input", side_effect=ui or AssertionError),
            patch.object(TODO, "_apertus_jouer") as jouer,
            patch("builtins.print"),
        ):
            todo._apertus_installer()
        jouer.assert_not_called()
        return avant, reprise, invite

    def test_une_installation_posee_garde_son_ecoute_sans_la_sonde(self):
        """LocalAI ne reçoit pas de port, une cible sans pgrep ne se sonde
        pas : la sonde ne voit pas toujours notre serveur. Le journal, qui
        dit qu'il a pu être lancé, suffit à garder son écoute."""
        from script.todo.assistant import apertus as apt

        _apertus_state.commencer(
            "local",
            "localai",
            "8b-q4",
            8,
            port=8080,
            reference=apt.MODELES["8b-q4"].reference["localai"],
            ecoute="0.0.0.0",
            cle="",
        )
        _apertus_state.terminer("local")
        ecoute, sortie = self._installer_sur_serveur_repris(
            moteur="localai", sonde=(8080, False)
        )
        ecoute.assert_not_called()
        self.assertIn("0.0.0.0:8080", sortie)

    def test_une_installation_coupee_avant_le_service_redemande_l_ecoute(self):
        _apertus_state.commencer("local", "localai", "8b-q4", 8, ecoute="0.0.0.0")
        ecoute, _ = self._installer_sur_serveur_repris(
            moteur="localai", sonde=(8080, False)
        )
        ecoute.assert_called_once()

    def _installer_sur_serveur_repris(self, moteur="vllm", sonde=(8003, True)):
        """Installe pendant que la sonde rend `sonde` — par défaut, notre
        serveur repris sur 8003 ; rend (questions d'écoute posées, sortie)."""
        import io
        from contextlib import redirect_stdout

        from script.todo.todo import TODO

        sortie = io.StringIO()
        todo = self._todo()
        state = todo._apertus_state()
        state["moteur"], state["modele"] = moteur, "8b-q4"
        with (
            patch.object(TODO, "_apertus_sonder_port", return_value=sonde),
            patch.object(TODO, "_apertus_ecoute", return_value=None) as ecoute,
            patch("click.prompt", return_value="n"),
            redirect_stdout(sortie),
        ):
            todo._apertus_installer()
        return ecoute, sortie.getvalue()

    def test_un_serveur_repris_garde_l_ecoute_que_note_le_journal(self):
        """Notre serveur tourne déjà : l'étape de service se sautera, et
        une autre écoute ne serait notée qu'au journal. La question n'est
        pas posée ; le plan montre l'écoute et la clé notées."""
        from script.todo.assistant import apertus as apt

        _apertus_state.commencer(
            "local",
            "vllm",
            "8b-q4",
            8,
            port=8003,
            reference=apt.MODELES["8b-q4"].reference["vllm"],
            ecoute="0.0.0.0",
            cle="",
        )
        _apertus_state.terminer("local")
        ecoute, sortie = self._installer_sur_serveur_repris()
        ecoute.assert_not_called()
        self.assertIn("0.0.0.0:8003", sortie)
        self.assertIn(
            t(
                "This install keeps where the engine listens and its key;"
                " uninstall it to change them."
            ),
            sortie,
        )

    def test_un_serveur_repris_sans_journal_est_refuse(self):
        """Un serveur de ce modèle tourne sans que le journal décrive son
        lancement : rien ne dit où il écoute ni quelle clé il lit. Rien ne
        s'installe par-dessus."""
        ecoute, sortie = self._installer_sur_serveur_repris()
        ecoute.assert_not_called()
        phrase = t(
            "%s already runs this model on port %s, launched outside"
            " this install record; stop it before installing here."
        )
        self.assertIn(phrase % ("vLLM", 8003), sortie)
        self.assertEqual({}, _apertus_state.lire("local"))

    def test_un_journal_inconnu_ne_se_desinstalle_pas(self):
        """Un journal d'une autre version nomme ce que celle-ci ne sait pas
        défaire : rien ne part, et le journal reste."""
        _apertus_state.commencer("local", "moteur-invente", "8b-q4", 9)
        avant = _apertus_state.lire("local")
        todo = self._todo()
        with (
            patch.object(todo.execute, "exec_command_live") as lancer,
            patch("click.prompt") as demander,
            patch("builtins.print"),
        ):
            todo._apertus_desinstaller()
        lancer.assert_not_called()
        demander.assert_not_called()
        self.assertEqual(avant, _apertus_state.lire("local"))

    def test_une_vm_se_retrouve_par_son_nom_et_non_par_son_bail(self):
        from script.todo.todo import TODO

        vm = {"kind": "ssh", "destination": "192.0.2.5", "journal": "qemu:vm-a"}
        self.assertEqual("qemu:vm-a", TODO._apertus_cle(vm))
        hote = {"kind": "ssh", "destination": "atelier.invalid"}
        self.assertEqual("atelier.invalid", TODO._apertus_cle(hote))


class LeDiagnosticApertus(unittest.TestCase):
    """Les marques fixes qu'impriment le service et l'attente du modèle sur
    la cible deviennent une phrase traduite dans le rendu texte."""

    def setUp(self):
        from script.todo.todo import TODO

        self.todo = TODO()

    def _etape(self, cle):
        from script.todo.assistant import apertus as apt

        return apt.Etape(cle=cle, label=cle, commande="true")

    def test_un_moteur_mort_au_demarrage_nomme_son_journal(self):
        from script.todo.assistant import apertus as apt

        texte = f"{apt.MARQUE_MORT}: 8000\nCUDA out of memory"
        dit = self.todo._apertus_diagnostic(self._etape("tirer"), "vllm", texte)
        self.assertEqual(
            t("%s stopped while starting; the end of %s says why.")
            % ("vLLM", "~/.apertus-vllm.log"),
            dit,
        )

    def test_un_port_tenu_par_un_autre_modele_le_dit(self):
        from script.todo.assistant import apertus as apt

        for cle in ("service", "tirer"):
            with self.subTest(etape=cle):
                marque = f"{apt.MARQUE_PORT_PRIS}: 8003, not modele-invente/attendu"
                texte = f"{marque}\n{{}}"
                dit = self.todo._apertus_diagnostic(self._etape(cle), "vllm", texte)
                self.assertEqual(
                    t("Port %s already serves another model, not %s.")
                    % ("8003", "modele-invente/attendu"),
                    dit,
                )

    def test_une_sortie_sans_marque_ne_dit_rien_de_plus(self):
        dit = self.todo._apertus_diagnostic(self._etape("tirer"), "vllm", "rien")
        self.assertEqual("", dit)


class DiscuterAvecApertus(unittest.TestCase):
    """Assistant › IA › Apertus › Discuter : Apertus, et nul autre serveur.

    Rien ne part sur le réseau : la sonde, l'empreinte, le registre, la
    conversation et l'installation sont remplacés, et seul ce qu'ils
    reçoivent est lu. Le serveur courant de départ est un AUTRE logiciel :
    la conversation ne lui parle jamais.
    """

    def setUp(self):
        from script.todo.assistant import apertus as apt
        from script.todo.assistant import servers as llm_servers
        from script.todo.todo import TODO

        self.apt = apt
        self.todo = TODO()
        self.ref_8b = apt.MODELES["8b-q4"].reference["ollama"]
        self.ref_mini = apt.MODELES["mini-1.5b"].reference["ollama"]
        self.autre = llm_servers.Server(
            handle="server-1",
            label="exo",
            host="127.0.0.1",
            port=52415,
            software="exo",
            model="un-autre-modele",
            hosting="loopback",
            secret_ref="",
        )
        self.todo._llm_state()["serveur"] = self.autre
        self.parle_a = []

    def _discuter(self, sondes, modeles=(), reponses=(), connus=()):
        """Lance l'entrée ; rend la sortie. `sondes` : corps rendus tour à tour."""
        import io
        from contextlib import redirect_stdout
        from types import SimpleNamespace

        from script.todo.assistant import fingerprint as llm_fp
        from script.todo.assistant import servers as llm_servers
        from script.todo.todo import TODO

        sondes = list(sondes)
        reponses = list(reponses)
        self.invites = []

        def repondre(invite, *a, **kw):
            self.invites.append(invite)
            return reponses.pop(0)

        def conversation(moi):
            self.parle_a.append(moi._llm_state()["serveur"])

        sortie = io.StringIO()
        with (
            patch.object(llm_fp, "collect", side_effect=lambda *a, **kw: sondes.pop(0)),
            patch.object(
                llm_fp,
                "identify",
                return_value=SimpleNamespace(software="ollama", models=tuple(modeles)),
            ),
            patch.object(llm_servers, "load", return_value=list(connus)),
            patch.object(TODO, "_llm_conversation", conversation),
            patch.object(TODO, "_apertus_installer") as installer,
            patch("click.prompt", side_effect=repondre),
            redirect_stdout(sortie),
        ):
            self.todo._apertus_discuter()
        self.installer = installer
        # Chaque réponse prévue a été lue : une question attendue qui ne se
        # pose plus fait échouer le test au lieu d'y passer inaperçue.
        self.assertEqual([], reponses)
        return sortie.getvalue()

    def test_le_modele_choisi_parle_et_devient_le_serveur_courant(self):
        """Le serveur courant de départ, exo, cède la place à Apertus."""
        self._discuter([{"/api/tags": (200, b"")}], [self.ref_8b, "qwen3:8b"])
        self.assertEqual(1, len(self.parle_a))
        serveur = self.parle_a[0]
        self.assertEqual(
            ("127.0.0.1", 11434, "ollama", self.ref_8b),
            (serveur.host, serveur.port, serveur.software, serveur.model),
        )
        self.assertIs(serveur, self.todo._llm_state()["serveur"])
        self.installer.assert_not_called()

    def test_la_casse_du_nom_servi_ne_compte_pas(self):
        servi = self.ref_8b.lower()
        self._discuter([{"/api/tags": (200, b"")}], [servi])
        self.assertEqual(servi, self.parle_a[0].model)

    def test_rien_ne_repond_propose_l_installation_sans_repli(self):
        sortie = self._discuter([{}], reponses=["n"])
        self.assertIn(t("Nothing answers on %s.") % "127.0.0.1:11434", sortie)
        self.assertEqual([], self.parle_a)
        self.installer.assert_not_called()
        self.assertIs(self.autre, self.todo._llm_state()["serveur"])

    def test_oui_installe_puis_parle_au_modele_pose(self):
        self._discuter([{}, {"/api/tags": (200, b"")}], [self.ref_8b], reponses=["o"])
        self.installer.assert_called_once()
        self.assertEqual(self.ref_8b, self.parle_a[0].model)

    def test_une_installation_ratee_ne_repropose_pas(self):
        """Le second passage dit ce qui manque et s'arrête : pas de boucle."""
        self._discuter([{}, {}], reponses=["o"])
        self.installer.assert_called_once()
        self.assertEqual([], self.parle_a)

    def test_un_serveur_sans_apertus_le_dit(self):
        sortie = self._discuter(
            [{"/api/tags": (200, b"")}], ["qwen3:8b"], reponses=["n"]
        )
        dit = t("%s answers on %s, without any Apertus model.") % (
            "ollama",
            "127.0.0.1:11434",
        )
        self.assertIn(dit, sortie)
        self.assertEqual([], self.parle_a)

    def _distante(self):
        """Une cible ssh dont l'adresse est un exemple documentaire."""
        self.todo._apertus_state()["cible"] = {
            "kind": "ssh",
            "destination": "atelier.invalid",
            "host": "192.0.2.10",
            "label": "atelier.invalid",
            "alias": True,
        }

    def test_une_cible_distante_muette_n_ouvre_aucun_tunnel(self):
        """Rien ne répond SUR la cible : aucun tunnel ne s'ouvre vers rien,
        et rien ne part d'ici vers son adresse."""
        from script.todo.todo import TODO

        self._distante()
        with (
            patch.object(TODO, "_apertus_sonde_distante", return_value=None) as sonde,
            patch.object(TODO, "_apertus_tunnel") as tunnel,
        ):
            sortie = self._discuter([], reponses=["n"])
        sonde.assert_called_once()
        tunnel.assert_not_called()
        self.assertIn(
            t("No Apertus can be reached on port %s of this target.") % 11434, sortie
        )

    def test_une_cible_distante_se_joint_par_son_tunnel(self):
        """Le moteur écoute sur la boucle locale de la cible : la
        conversation passe par l'extrémité locale du tunnel, et la fiche
        porte la classe de la CIBLE, non celle de la boucle locale d'ici."""
        from script.todo.assistant import capabilities as llm_caps
        from script.todo.assistant import discover as llm_disc
        from script.todo.todo import TODO

        self._distante()
        tunnel = llm_disc.Forward(
            "atelier.invalid", "127.0.0.1", 11435, "127.0.0.1", 11434
        )
        with (
            patch.object(TODO, "_apertus_sonde_distante", return_value=[self.ref_8b]),
            patch.object(TODO, "_apertus_tunnel", return_value=tunnel),
        ):
            self._discuter([{"/api/tags": (200, b"")}], [self.ref_8b])
        serveur = self.parle_a[0]
        self.assertEqual(("127.0.0.1", 11435), (serveur.host, serveur.port))
        self.assertEqual(llm_caps.classify_hosting("192.0.2.10"), serveur.hosting)
        self.assertNotEqual("loopback", serveur.hosting)

    def test_le_modele_choisi_absent_demande_lequel(self):
        """Mini choisi, 8B servi : la liste se pose, même d'une ligne."""
        self.todo._apertus_state()["modele"] = "mini-1.5b"
        sortie = self._discuter(
            [{"/api/tags": (200, b"")}], [self.ref_8b], reponses=["1"]
        )
        moteur = self.todo._apertus_state()["moteur"]
        nom = self.todo._apertus_nom(self.apt.MODELES["mini-1.5b"], moteur)
        self.assertIn(t("%s is not on this server. Which Apertus model?") % nom, sortie)
        self.assertEqual(self.ref_8b, self.parle_a[0].model)

    def test_renoncer_au_choix_n_ouvre_rien(self):
        self.todo._apertus_state()["modele"] = "mini-1.5b"
        self._discuter([{"/api/tags": (200, b"")}], [self.ref_8b], reponses=["0"])
        self.assertEqual([], self.parle_a)
        self.assertIs(self.autre, self.todo._llm_state()["serveur"])

    def test_une_fiche_connue_garde_sa_poignee(self):
        from dataclasses import replace

        fiche = replace(
            self.autre,
            handle="server-2",
            label="poste",
            port=11434,
            software="ollama",
            model="",
        )
        self._discuter([{"/api/tags": (200, b"")}], [self.ref_8b], connus=[fiche])
        serveur = self.parle_a[0]
        self.assertEqual(("server-2", "poste"), (serveur.handle, serveur.label))
        self.assertEqual(self.ref_8b, serveur.model)

    def test_un_serveur_sans_apertus_propose_aussi_l_installation(self):
        tags = {"/api/tags": (200, b"")}
        self._discuter([tags, tags], ["qwen3:8b"], reponses=["o"])
        self.installer.assert_called_once()
        self.assertEqual([], self.parle_a)

    def test_une_fiche_d_un_autre_logiciel_au_meme_port_n_est_pas_reprise(self):
        """Sa racine d'API et sa clé du coffre partiraient vers Apertus."""
        from dataclasses import replace

        fiche = replace(
            self.autre,
            handle="server-2",
            port=11434,
            software="open-webui",
            secret_ref="kdbx:une-entree",
        )
        self._discuter([{"/api/tags": (200, b"")}], [self.ref_8b], connus=[fiche])
        serveur = self.parle_a[0]
        self.assertEqual(
            ("", "ollama", ""), (serveur.handle, serveur.software, serveur.secret_ref)
        )

    def test_un_nom_partage_par_deux_modeles_s_affiche_brut(self):
        """Deux entrées du catalogue qui partagent une référence : aucun des
        deux noms ne dit ce qui est servi, le nom du dépôt si. Le catalogue
        réel n'en a plus ; un jumeau inventé tient le cas."""
        from dataclasses import replace

        state = self.todo._apertus_state()
        state["moteur"], state["modele"] = "vllm", "mini-1.5b"
        servi = self.apt.MODELES["8b-q4"].reference["vllm"]
        q8 = self.apt.MODELES["8b-q8"]
        jumeau = replace(q8, reference={**q8.reference, "vllm": servi})
        with patch.dict(self.apt.MODELES, {"8b-q8": jumeau}):
            self._discuter([{"/v1/models": (200, b"")}], [servi], reponses=["1"])
        liste = str(self.invites[0])
        self.assertIn(servi, liste)
        for cle in ("8b-q4", "8b-q8"):
            nom = self.todo._apertus_nom(self.apt.MODELES[cle], "vllm")
            self.assertNotIn(nom, liste)
        self.assertEqual(servi, self.parle_a[0].model)

    def test_sous_mlx_la_source_d_une_conversion_designe_le_converti(self):
        from script.todo.todo import TODO

        modele = self.apt.MODELES["70b-q4"]
        catalogue = [modele.mlx_source, "un-autre/modele"]
        self.assertEqual(
            [modele.reference["mlx"]], TODO._apertus_presents(catalogue, "mlx")
        )
        self.assertEqual(
            [modele.mlx_source], TODO._apertus_presents(catalogue, "ollama")
        )

    def test_l_entree_7_du_menu_apertus_y_mene(self):
        from script.todo.todo import TODO

        reponses = ["7", "0"]
        with (
            patch.object(TODO, "_apertus_discuter") as discuter,
            patch.object(TODO, "_apertus_label", return_value=""),
            patch("click.prompt", side_effect=lambda *a, **kw: reponses.pop(0)),
            patch("builtins.print"),
        ):
            self.todo._apertus_menu()
        discuter.assert_called_once_with()


class LaListeDesServeursDitCeQuiTourne(unittest.TestCase):
    """Serveurs connus : chaque ligne dit, quand son serveur le sait, que
    rien n'y tourne ou que son modèle n'y est pas chargé.

    `collect_serving` est remplacé, par couple hôte:port : rien ne part sur
    le réseau, et ce qu'il reçoit dit qui a été interrogé.
    """

    def _serveur(self, port, software, model, handle="server-1"):
        from script.todo.assistant import servers as llm_servers

        return llm_servers.Server(
            handle=handle,
            label=f"{software}-{port}",
            host="198.51.100.4",
            port=port,
            software=software,
            model=model,
            hosting="lan",
            secret_ref="",
        )

    def _lignes(self, connus, sert_par_port):
        from script.todo.assistant import fingerprint as llm_fp
        from script.todo.assistant import servers as llm_servers
        from script.todo.todo import TODO

        frappes, capture = [], []

        def serving(software, host, port, **kw):
            frappes.append((software, port))
            return sert_par_port.get(port)

        with (
            patch.object(llm_servers, "load", return_value=connus),
            patch.object(llm_fp, "collect_serving", side_effect=serving),
            patch.object(
                TODO,
                "fill_help_info",
                lambda self, choices: capture.append(list(choices)) or "",
            ),
            patch("click.prompt", return_value="0"),
            patch("builtins.print"),
        ):
            TODO()._llm_servers()
        lignes = [c["prompt_description"] for c in capture[0] if "section" not in c]
        return lignes[: len(connus)], frappes

    def test_un_exo_sans_instance_le_dit_sur_sa_ligne(self):
        connus = [
            self._serveur(52415, "exo", "famille/a"),
            self._serveur(18001, "vllm", "qwen", handle="server-2"),
        ]
        lignes, frappes = self._lignes(connus, {52415: ()})
        self.assertIn(t("no model loaded"), lignes[0])
        self.assertNotIn(t("no model loaded"), lignes[1])
        # Seul le logiciel qui distingue annoncer et servir est interrogé.
        self.assertEqual([("exo", 52415)], frappes)

    def test_un_autre_modele_charge_marque_la_fiche_qui_ne_l_est_pas(self):
        connus = [
            self._serveur(52415, "exo", "famille/a"),
            self._serveur(52415, "exo", "famille/b", handle="server-2"),
        ]
        lignes, frappes = self._lignes(connus, {52415: ("famille/b",)})
        self.assertIn(t("model not loaded"), lignes[0])
        self.assertNotIn(t("model not loaded"), lignes[1])
        self.assertEqual(1, len(frappes))

    def test_un_silence_ne_marque_rien(self):
        connus = [self._serveur(52415, "exo", "famille/a")]
        lignes, _ = self._lignes(connus, {})
        self.assertNotIn(t("no model loaded"), lignes[0])
        self.assertNotIn(t("model not loaded"), lignes[0])


class LaConversationEnvoieLaCleDuServeur(unittest.TestCase):
    """Un serveur protégé reçoit la clé de SON entrée du coffre, jamais la
    clé OpenAI ; le repli d'api.openai.com garde la sienne.

    Le backend est remplacé par un témoin qui note la clé reçue puis coupe
    la conversation : rien ne part sur le réseau.
    """

    class Coupe(Exception):
        pass

    def _cle_envoyee(self, serveur):
        from script.todo.assistant import backends as llm_backends
        from script.todo.todo import TODO

        recues = []

        def backend(cible, modele, api_key=None, **kw):
            recues.append(api_key)
            raise self.Coupe

        todo = TODO()
        todo._llm_state()["serveur"] = serveur
        with (
            patch.object(TODO, "_llm_current", lambda self: serveur),
            patch.object(TODO, "_llm_runs_nothing", lambda self, s: False),
            patch.object(TODO, "_llm_confirm_third_party", lambda self, s: True),
            patch.object(TODO, "_llm_openai_key", lambda self: "cle-openai"),
            patch.object(
                TODO,
                "_llm_server_token",
                lambda self, s: f"cle-de-{s.secret_ref[len('kdbx:') :]}",
            ),
            patch.object(llm_backends, "HttpBackend", side_effect=backend),
            patch("builtins.print"),
            patch("click.prompt", return_value="/q"),
        ):
            try:
                todo._llm_conversation()
            except self.Coupe:
                pass
        return recues

    def _serveur(self, secret_ref, **champs):
        from script.todo.assistant import servers as llm_servers

        base = dict(
            handle="server-1",
            label="essai",
            host="198.51.100.6",
            port=8000,
            software="vllm",
            model="qwen",
            hosting="lan",
            secret_ref=secret_ref,
        )
        base.update(champs)
        return llm_servers.Server(**base)

    def test_un_serveur_protege_recoit_la_cle_de_son_entree(self):
        self.assertEqual(
            ["cle-de-jeton-du-lan"],
            self._cle_envoyee(self._serveur("kdbx:jeton-du-lan")),
        )

    def test_un_serveur_ouvert_ne_recoit_aucune_cle(self):
        self.assertEqual([None], self._cle_envoyee(self._serveur("")))

    def test_le_repli_openai_garde_la_cle_openai(self):
        self.assertEqual(
            ["cle-openai"],
            self._cle_envoyee(
                self._serveur("kdbx", host="api.openai.com", hosting="global")
            ),
        )


class UnServeurQuiNeFaitRienTourner(unittest.TestCase):
    """Un serveur qui dit ne faire tourner aucun modèle ne reçoit rien.

    `collect_serving` est remplacé : `()` affirme que rien ne tourne, `None`
    ne dit rien. Aucune séance ne s'ouvre quand le serveur l'affirme.
    """

    def _serveur(self):
        from script.todo.assistant import servers as llm_servers

        return llm_servers.Server(
            handle="server-1",
            label="essai",
            host="127.0.0.1",
            port=9,
            software="exo",
            model="famille/modele-dormant",
            hosting="loopback",
            secret_ref="",
        )

    def _ouvrir(self, sert):
        import io
        from contextlib import redirect_stdout

        from script.todo.assistant import fingerprint as llm_fp
        from script.todo.assistant import sessions as llm_seances
        from script.todo.todo import TODO

        todo = TODO()
        todo._llm_state()["serveur"] = self._serveur()
        sortie = io.StringIO()
        with (
            patch.object(llm_fp, "collect_serving", lambda *a, **kw: sert),
            patch.object(TODO, "_llm_confirm_third_party", return_value=False) as tiers,
            patch.object(llm_seances, "ouvrir") as ouvrir,
            redirect_stdout(sortie),
        ):
            todo._llm_conversation()
        return sortie.getvalue(), tiers, ouvrir

    def test_rien_ne_tourne_la_conversation_ne_s_ouvre_pas(self):
        sortie, tiers, ouvrir = self._ouvrir(())
        self.assertIn(t("%s runs no model right now.") % "exo", sortie)
        tiers.assert_not_called()
        ouvrir.assert_not_called()

    def test_un_silence_n_empeche_rien(self):
        """`None` : le serveur ne le dit pas, et on va plus loin."""
        sortie, tiers, _ = self._ouvrir(None)
        self.assertNotIn(t("%s runs no model right now.") % "exo", sortie)
        tiers.assert_called_once()

    def test_un_modele_qui_tourne_n_empeche_rien(self):
        _, tiers, _ = self._ouvrir(("famille/modele-charge",))
        tiers.assert_called_once()

    def test_apres_un_refus_le_meme_constat_se_dit(self):
        import io
        from contextlib import redirect_stdout

        from script.todo.assistant import fingerprint as llm_fp
        from script.todo.todo import TODO

        sortie = io.StringIO()
        with (
            patch.object(llm_fp, "collect_serving", lambda *a, **kw: ()),
            redirect_stdout(sortie),
        ):
            TODO()._llm_say_served(self._serveur())
        self.assertIn(t("%s runs no model right now.") % "exo", sortie.getvalue())
        self.assertNotIn(
            t("This server does not serve %s.") % "famille/modele-dormant",
            sortie.getvalue(),
        )


class AiderSousAgents(unittest.TestCase):
    """Aider : son menu, le serveur vers lequel il part, et ce qui se lance.

    `_harnais_lancer` est remplacé : rien ne part, et ce qu'il reçoit dit la
    ligne de commande et l'environnement qu'Aider aurait eus.
    """

    def _serveur(self, **champs):
        from script.todo.assistant import servers as llm_servers

        base = dict(
            handle="server-1",
            label="essai",
            host="127.0.0.1",
            port=18001,
            software="vllm",
            model="qwen",
            hosting="loopback",
            secret_ref="",
        )
        base.update(champs)
        return llm_servers.Server(**base)

    def _lancer(self, methode, serveur, reponses=(), confirmes=(), **remplacements):
        """Rend (lancements, sortie) après `methode` sur `serveur`.

        `confirmes` simule les tiers déjà retapés pour la conversation."""
        import io
        from contextlib import redirect_stdout

        from script.todo.todo import TODO

        todo = TODO()
        todo._llm_state()["serveur"] = serveur
        todo._llm_state()["confirmes"].update(confirmes)
        lances = []
        reponses = list(reponses)
        sortie = io.StringIO()
        gardes = {
            "_llm_runs_nothing": False,
            "_llm_openai_key": "cle-openai",
            "_llm_server_token": "cle-du-serveur",
        }
        gardes.update(remplacements)
        with (
            patch.object(
                TODO,
                "_harnais_lancer",
                staticmethod(lambda argv, env=None: lances.append((argv, env))),
            ),
            patch.object(TODO, "_llm_current", lambda self: serveur),
            patch.object(
                TODO, "_llm_runs_nothing", lambda self, s: gardes["_llm_runs_nothing"]
            ),
            patch.object(
                TODO, "_llm_openai_key", lambda self: gardes["_llm_openai_key"]
            ),
            patch.object(
                TODO,
                "_llm_server_token",
                lambda self, s: gardes["_llm_server_token"],
            ),
            patch("click.prompt", side_effect=lambda *a, **k: reponses.pop(0)),
            redirect_stdout(sortie),
        ):
            getattr(todo, methode)()
        self.assertEqual([], reponses)
        return lances, sortie.getvalue()

    def test_lancer_part_vers_le_serveur_en_usage(self):
        lances, sortie = self._lancer("_aider_lancer", self._serveur())
        ((argv, env),) = lances
        self.assertEqual("aider", argv[0])
        self.assertIn("--no-auto-commits", argv)
        self.assertEqual(
            "http://127.0.0.1:18001/v1", argv[argv.index("--openai-api-base") + 1]
        )
        self.assertEqual("openai/qwen", argv[argv.index("--model") + 1])
        self.assertIn("--git-commit-verify", argv)
        self.assertEqual("sans-cle", env["OPENAI_API_KEY"])
        self.assertEqual("sans-cle", env["AIDER_OPENAI_API_KEY"])

    def test_sans_serveur_sa_propre_configuration_demande_un_oui(self):
        lances, sortie = self._lancer("_aider_lancer", None, reponses=["o"])
        ((argv, env),) = lances
        self.assertNotIn("--openai-api-base", argv)
        self.assertIsNone(env)
        self.assertIn(
            t("No LLM server chosen: Aider uses its own configuration."), sortie
        )
        lances, _ = self._lancer("_aider_lancer", None, reponses=[""])
        self.assertEqual([], lances)

    def test_chaque_serveur_recoit_sa_propre_cle_et_jamais_une_autre(self):
        # Le `kdbx` nu ne vaut la clé OpenAI que pour api.openai.com.
        for reference, hote, attendue in (
            ("kdbx:jeton-du-lan", None, "cle-du-serveur"),
            ("kdbx", None, "sans-cle"),
            ("kdbx", "api.openai.com", "cle-openai"),
            ("", None, "sans-cle"),
        ):
            with self.subTest(reference=reference, hote=hote):
                changes = {"secret_ref": reference}
                if hote:
                    changes["host"] = hote
                lances, _ = self._lancer("_aider_lancer", self._serveur(**changes))
                self.assertEqual(attendue, lances[0][1]["OPENAI_API_KEY"])

    def test_un_tiers_se_retape_a_chaque_lancement(self):
        """Une confirmation gardée par la conversation ne vaut pas pour
        Aider, qui envoie aussi une carte du dépôt."""
        tiers = self._serveur(host="api.exemple.invalid", hosting="global")
        lances, sortie = self._lancer(
            "_aider_lancer", tiers, reponses=["autre"], confirmes={tiers.host}
        )
        self.assertEqual([], lances)
        self.assertIn(
            t("Aider sends this third party a map of this repository."), sortie
        )
        lances, _ = self._lancer(
            "_aider_lancer", tiers, reponses=[tiers.host], confirmes={tiers.host}
        )
        self.assertEqual(1, len(lances))

    def test_le_libelle_et_le_lancement_designent_le_meme_serveur(self):
        from script.todo.todo import TODO

        todo = TODO()
        todo._llm_state()["serveur"] = self._serveur(model="")
        self.assertIn(t("no model chosen"), todo._aider_destination())
        self.assertNotIn(t("its own configuration"), todo._aider_destination())

    def test_rien_ne_part_quand_une_garde_refuse(self):
        lances, _ = self._lancer(
            "_aider_lancer", self._serveur(), _llm_runs_nothing=True
        )
        self.assertEqual([], lances)
        lances, sortie = self._lancer("_aider_lancer", self._serveur(model=""))
        self.assertEqual([], lances)
        self.assertIn(t("This server has no model chosen yet."), sortie)

    def test_une_question_part_en_mode_ask(self):
        lances, _ = self._lancer(
            "_aider_question", self._serveur(), reponses=["que fait todo.py ?"]
        )
        ((argv, _),) = lances
        self.assertEqual("ask", argv[argv.index("--chat-mode") + 1])
        self.assertNotIn("que fait todo.py ?", argv)
        self.assertIn("--message-file", argv)

    def test_la_question_est_dans_le_fichier_pendant_le_lancement(self):
        """Lu PENDANT qu'Aider tourne, et parti après."""
        from script.todo.todo import TODO

        vu = {}

        def lancer(argv, env=None):
            vu["chemin"] = argv[argv.index("--message-file") + 1]
            with open(vu["chemin"], encoding="utf-8") as fichier:
                vu["texte"] = fichier.read()

        todo = TODO()
        todo._llm_state()["serveur"] = self._serveur()
        with (
            patch.object(TODO, "_harnais_lancer", staticmethod(lancer)),
            patch.object(TODO, "_aider_branche", lambda self: ([], {})),
            patch("click.prompt", return_value="que fait todo.py ?"),
        ):
            todo._aider_question()
        self.assertEqual("que fait todo.py ?", vu["texte"])
        self.assertFalse(os.path.exists(vu["chemin"]))

    def test_une_question_vide_ne_lance_rien(self):
        lances, _ = self._lancer("_aider_question", self._serveur(), reponses=[""])
        self.assertEqual([], lances)

    def test_l_historique_absent_le_dit(self):
        import tempfile

        from script.todo.todo import TODO

        with (
            tempfile.TemporaryDirectory() as depot,
            patch.object(TODO, "_agents_racine", staticmethod(lambda: depot)),
        ):
            _, sortie = self._lancer("_aider_historique", None)
        self.assertIn(t("Aider has no history in this repository yet."), sortie)

    def test_l_entree_aider_des_agents_ouvre_son_menu(self):
        from script.todo.assistant.harness import registre as reg
        from script.todo.todo import TODO

        aider = next(h for h in reg.HARNAIS if h.cle == "aider")
        etat = reg.Etat(harnais=aider, chemin="/opt/outils/aider")
        with patch.object(TODO, "_aider_menu") as menu:
            TODO()._harnais_ouvrir(etat)
        menu.assert_called_once_with()


class LesAutresHarnaisSeLancent(unittest.TestCase):
    """« Autres harnais » : un installé se lance tel quel, un absent propose
    sa pose."""

    def _etat(self, cle, chemin):
        from script.todo.assistant.harness import registre as reg

        harnais = next(h for h in reg.HARNAIS if h.cle == cle)
        return reg.Etat(harnais=harnais, chemin=chemin)

    def test_un_installe_se_lance_par_son_chemin(self):
        from script.todo.todo import TODO

        with (
            patch.object(TODO, "_harnais_lancer") as lancer,
            patch.object(TODO, "_harnais_poser") as poser,
            patch("builtins.print"),
        ):
            TODO()._harnais_autre_ouvrir(self._etat("goose", "/opt/outils/goose"))
        lancer.assert_called_once_with(["/opt/outils/goose"])
        poser.assert_not_called()

    def test_un_absent_propose_sa_pose(self):
        from script.todo.todo import TODO

        with (
            patch.object(TODO, "_harnais_lancer") as lancer,
            patch.object(TODO, "_harnais_poser") as poser,
            patch("builtins.print"),
        ):
            TODO()._harnais_autre_ouvrir(self._etat("codex", ""))
        lancer.assert_not_called()
        poser.assert_called_once()

    def test_la_ligne_separe_installe_et_absent(self):
        from script.todo.todo import TODO

        installe = TODO._harnais_autre_libelle(self._etat("goose", "/opt/outils/goose"))
        absent = TODO._harnais_autre_libelle(self._etat("codex", ""))
        self.assertTrue(installe.startswith("✅"))
        self.assertIn(
            t("installed, launched as is: no screen of this menu drives it yet"),
            installe,
        )
        self.assertTrue(absent.startswith("⛔"))

    def test_le_lancement_rend_le_terminal_a_la_racine_du_depot(self):
        import signal
        from unittest.mock import MagicMock

        from script.todo.system_io_menu import _sans_signal
        from script.todo.todo import TODO

        avant = signal.getsignal(signal.SIGINT)
        pendant = []

        def lancer(*a, **kw):
            pendant.append(signal.getsignal(signal.SIGINT))
            return MagicMock(returncode=0)

        with patch("subprocess.run", side_effect=lancer) as run:
            code = TODO._harnais_lancer(["aider"], {"OPENAI_API_KEY": "x"})
        self.assertEqual(0, code)
        # Ctrl+C revient au harnais seul : subprocess.run ne le tue pas, et
        # le menu reprend son gestionnaire ensuite.
        self.assertEqual([_sans_signal], pendant)
        self.assertEqual(avant, signal.getsignal(signal.SIGINT))
        _, kw = run.call_args
        self.assertEqual(TODO._agents_racine(), kw["cwd"])
        self.assertEqual("x", kw["env"]["OPENAI_API_KEY"])
        self.assertIn("PATH", kw["env"])
        self.assertNotIn("stdout", kw)
        self.assertNotIn("capture_output", kw)

    def test_un_binaire_qui_ne_se_lance_pas_le_dit(self):
        from script.todo.todo import TODO

        with (
            patch("subprocess.run", side_effect=FileNotFoundError("absent")),
            patch("builtins.print") as dit,
        ):
            self.assertIsNone(TODO._harnais_lancer(["/opt/outils/rien"]))
        self.assertIn("/opt/outils/rien", str(dit.call_args))


class LaVerificationDApertusADistance(unittest.TestCase):
    """Vérifier et retenir le serveur sur une cible distante. Rien ne part :
    le lanceur, la collecte, le tunnel et le registre sont remplacés."""

    CIBLE = {
        "kind": "ssh",
        "destination": "atelier.invalid",
        "host": "192.0.2.10",
        "label": "atelier.invalid",
        "alias": True,
    }

    def setUp(self):
        from script.todo.assistant import apertus as apt
        from script.todo.todo import TODO

        _apertus_state._path().unlink(missing_ok=True)
        self.addCleanup(_apertus_state._path().unlink, missing_ok=True)
        self.apt = apt
        self.todo = TODO()
        state = self.todo._apertus_state()
        state["cible"] = dict(self.CIBLE)
        state["moteur"], state["modele"] = "ollama", "8b-q4"
        self.ref = apt.MODELES["8b-q4"].reference["ollama"]

    def _verifier(self, lignes, code=0, acces=None, corps=None):
        import io
        import json as _json
        from contextlib import redirect_stdout

        from script.todo.assistant import fingerprint as llm_fp
        from script.todo.todo import TODO

        if lignes is None:
            lignes = [_json.dumps({"data": [{"id": self.ref}]})]
        sortie = io.StringIO()
        with (
            patch.object(
                self.todo.execute, "exec_command_live", return_value=(code, lignes)
            ) as lanceur,
            patch.object(TODO, "_apertus_acces", return_value=acces),
            patch.object(llm_fp, "collect", return_value=corps or {}) as collecte,
            patch.object(
                llm_fp,
                "identify",
                return_value=llm_fp.Fingerprint(
                    self.todo._apertus_state()["moteur"], "", (), frozenset(), ()
                ),
            ),
            patch.object(TODO, "_llm_keep") as garder,
            redirect_stdout(sortie),
        ):
            self.todo._apertus_verifier()
        self.lanceur, self.collecte, self.garder = lanceur, collecte, garder
        return sortie.getvalue()

    def test_la_sonde_part_de_la_cible_et_non_d_ici(self):
        """Un moteur sur la boucle locale de la cible ne répond pas d'ici :
        la vérification le demande à la cible, par ssh."""
        sortie = self._verifier(None)
        commande = self.lanceur.call_args.args[0]
        self.assertTrue(commande.startswith("ssh "), commande)
        self.assertIn("127.0.0.1:11434/v1/models", commande)
        self.assertIn("atelier.invalid:11434", sortie)
        self.assertNotIn(t("Apertus is not installed on this target."), sortie)
        self.collecte.assert_not_called()

    def test_une_cible_muette_le_dit_sans_contredire_l_installation(self):
        sortie = self._verifier([], code=7)
        self.assertIn(t("Nothing answers on port %s of this target.") % 11434, sortie)
        self.assertNotIn(t("Apertus is not installed on this target."), sortie)

    def test_le_serveur_se_retient_au_bout_du_tunnel_classe_par_la_cible(self):
        from script.todo.assistant import discover as llm_disc

        tunnel = llm_disc.Forward(
            "atelier.invalid", "127.0.0.1", 11435, "127.0.0.1", 11434
        )
        corps = {"/api/tags": (200, b"{}")}
        self._verifier(None, acces=("127.0.0.1", 11435, tunnel), corps=corps)
        self.assertEqual("127.0.0.1", self.collecte.call_args.args[0])
        self.assertEqual(11435, self.collecte.call_args.args[1])
        (trouves,), options = self.garder.call_args
        self.assertEqual(("127.0.0.1", 11435), trouves[0][:2])
        self.assertEqual([tunnel], options["tunnels"])
        # L'hébergement n'est pas forcé ici : _llm_keep classe un serveur
        # joint par un tunnel d'après ce que le tunnel joint.
        self.assertEqual({("127.0.0.1", 11435): {}}, options["reglages"])

    def test_un_moteur_protege_presente_sa_cle_et_la_note(self):
        """Ouvert au réseau sous une clé : la collecte la présente, et la
        fiche retient sa référence au coffre."""
        from script.todo.todo import TODO

        self.todo._apertus_state()["moteur"] = "vllm"
        _apertus_state.commencer(
            "atelier.invalid",
            "vllm",
            "8b-q4",
            10,
            port=8000,
            ecoute="0.0.0.0",
            cle="Apertus atelier.invalid",
        )
        ref = self.apt.MODELES["8b-q4"].reference["vllm"]
        import json as _json

        lignes = [_json.dumps({"data": [{"id": ref}]})]
        corps = {"/version": (200, b'{"version": "0.11.0"}')}
        with patch.object(TODO, "_apertus_jeton", return_value="jeton-invente"):
            self._verifier(lignes, acces=("192.0.2.10", 8000, None), corps=corps)
        self.assertIn(self.apt.FICHIER_ENTETE, self.lanceur.call_args.args[0])
        self.assertIsNotNone(self.collecte.call_args.kwargs["http_get"])
        reglages = self.garder.call_args.kwargs["reglages"][("192.0.2.10", 8000)]
        self.assertEqual("kdbx:Apertus atelier.invalid", reglages["secret_ref"])

    def test_injoignable_d_ici_ne_se_dit_pas_absent(self):
        """La sonde sur la cible a trouvé le modèle : une collecte d'ici
        qui échoue dit que le moteur ne se joint pas d'ici, sans le dire
        absent."""
        sortie = self._verifier(None, acces=("192.0.2.10", 11434, None))
        self.assertNotIn(t("Apertus is not installed on this target."), sortie)
        self.assertIn(
            t("%s answers on the target, but not from here through %s.")
            % ("Ollama", "192.0.2.10:11434"),
            sortie,
        )
        self.garder.assert_not_called()

    def test_un_tunnel_de_session_ne_se_retient_pas(self):
        """La fiche survivrait au tunnel : elle désignerait un port d'ici
        libre, que n'importe quel processus pourrait prendre."""
        from script.todo.assistant import discover as llm_disc

        tunnel = llm_disc.Forward(
            "atelier.invalid", "127.0.0.1", 11435, "127.0.0.1", 11434
        )
        self.todo._apertus_state()["tunnels"] = {("atelier.invalid", 11434): tunnel}
        corps = {"/api/tags": (200, b"{}")}
        sortie = self._verifier(None, acces=("127.0.0.1", 11435, tunnel), corps=corps)
        self.garder.assert_not_called()
        self.assertIn(
            t(
                "This tunnel lasts only for this session, so the server is not"
                " kept; declare the tunnel in ~/.ssh/config to keep it."
            ),
            sortie,
        )


class LAccesAApertusADistance(unittest.TestCase):
    """`_apertus_acces` : par où joindre d'ici un moteur distant. Les sockets
    et le tunnel sont remplacés."""

    CIBLE = {
        "kind": "ssh",
        "destination": "atelier.invalid",
        "host": "192.0.2.10",
        "label": "atelier.invalid",
        "alias": True,
    }

    def _acces(self, ecoute, repond, config=None):
        from script.todo.assistant import discover as llm_disc
        from script.todo.todo import TODO

        tunnel = llm_disc.Forward(
            "atelier.invalid", "127.0.0.1", 8001, "127.0.0.1", 8000
        )
        config = config or {"hostname": "192.0.2.10", "proxyjump": "none"}
        with (
            patch.object(TODO, "_ssh_resolve", return_value=config),
            patch.object(TODO, "_apertus_repond_ici", return_value=repond) as sonder,
            patch.object(TODO, "_apertus_tunnel", return_value=tunnel) as creuser,
        ):
            rendu = TODO()._apertus_acces(dict(self.CIBLE), 8000, ecoute)
        self.creuser = creuser
        self.sonder = sonder
        return rendu, tunnel

    def test_un_alias_par_rebond_ne_se_joint_jamais_en_direct(self):
        """Derrière un rebond, le HostName est une adresse vue du rebond :
        d'ici, la même adresse peut être une autre machine, qui recevrait
        la clé. Le moteur se joint par le tunnel, sans sonder l'adresse."""
        for config in (
            {"hostname": "192.0.2.10", "proxyjump": "rebond.invalid"},
            {"hostname": "192.0.2.10", "proxycommand": "nc %h %p"},
        ):
            with self.subTest(config=config):
                rendu, tunnel = self._acces("0.0.0.0", True, config=config)
                self.assertEqual(("127.0.0.1", 8001, tunnel), rendu)
                self.sonder.assert_not_called()

    def test_une_adresse_tapee_derriere_un_motif_host_passe_par_le_tunnel(self):
        """Un motif `Host` peut poser un rebond sur une adresse : une cible
        tapée ou une VM se résout comme un alias."""
        from script.todo.todo import TODO

        adresse = {"kind": "ssh", "destination": "192.0.2.10", "host": "192.0.2.10"}
        for config, attendu in (
            ({"hostname": "192.0.2.10", "proxyjump": "rebond.invalid"}, True),
            ({"hostname": "192.0.2.10", "proxyjump": "none"}, False),
        ):
            with self.subTest(config=config):
                with patch.object(TODO, "_ssh_resolve", return_value=config):
                    self.assertEqual(attendu, TODO()._apertus_par_rebond(adresse))

    def test_le_tunnel_d_un_rebond_dit_que_le_moteur_est_ouvert(self):
        config = {"hostname": "192.0.2.10", "proxyjump": "rebond.invalid"}
        self._acces("0.0.0.0", True, config=config)
        self.assertTrue(self.creuser.call_args.kwargs["rebond"])
        self._acces("127.0.0.1", True, config=config)
        self.assertFalse(self.creuser.call_args.kwargs["rebond"])

    def test_un_alias_que_ssh_ne_resout_pas_compte_comme_un_rebond(self):
        from script.todo.todo import TODO

        with patch.object(TODO, "_ssh_resolve", return_value={}):
            self.assertTrue(TODO()._apertus_par_rebond(dict(self.CIBLE)))

    def test_ouvert_au_reseau_et_joignable_se_joint_en_direct(self):
        rendu, _ = self._acces("0.0.0.0", True)
        self.assertEqual(("192.0.2.10", 8000, None), rendu)
        self.creuser.assert_not_called()

    def test_ouvert_au_reseau_mais_injoignable_passe_par_un_tunnel(self):
        """Un pare-feu sur la cible ou un rebond ssh : le moteur écoute
        aussi sur la boucle locale de sa machine, que le tunnel atteint."""
        rendu, tunnel = self._acces("0.0.0.0", False)
        self.assertEqual(("127.0.0.1", 8001, tunnel), rendu)
        self.assertTrue(self.creuser.call_args.kwargs["injoignable"])

    def test_sur_la_boucle_locale_passe_par_un_tunnel(self):
        rendu, tunnel = self._acces("127.0.0.1", True)
        self.assertEqual(("127.0.0.1", 8001, tunnel), rendu)
        self.assertFalse(self.creuser.call_args.kwargs["injoignable"])


class LeTunnelDApertus(unittest.TestCase):
    """Le tunnel vers la boucle locale d'une cible distante. Le répertoire
    personnel est un dossier temporaire, ssh et les sockets sont remplacés :
    rien ne se lie, rien ne se connecte, aucun ~/.ssh/config réel n'est lu."""

    CONFIG = (
        "Host atelier.invalid\n"
        "    HostName 192.0.2.10\n"
        "    User invente\n"
        "\n"
        "# le voisin\n"
        "Host autre.invalid\n"
        "    HostName 192.0.2.11\n"
    )

    def setUp(self):
        import tempfile

        from script.todo.todo import TODO

        maison = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (maison / ".ssh").mkdir()
        self.config = maison / ".ssh" / "config"
        self.config.write_text(self.CONFIG, encoding="utf-8")
        self.enterContext(patch.dict(os.environ, {"HOME": str(maison)}))
        self.todo = TODO()
        self.todo._llm_state()["tunnels"] = []
        self.cible = {
            "kind": "ssh",
            "destination": "atelier.invalid",
            "host": "192.0.2.10",
            "label": "atelier.invalid",
            "alias": True,
        }

    def _tunnel(self, reponses, *, declares=(), repond=False, libre=lambda p: True):
        from script.todo.todo import TODO

        reponses = list(reponses)
        with (
            patch.object(TODO, "_llm_tunnels", return_value=list(declares)),
            patch.object(TODO, "_apertus_repond_ici", return_value=repond),
            patch.object(TODO, "_apertus_port_libre_ici", side_effect=libre),
            patch.object(TODO, "_llm_mount_tunnel", return_value=True) as monter,
            patch("click.prompt", side_effect=lambda *a, **k: reponses.pop(0)),
            patch("builtins.print"),
        ):
            rendu = self.todo._apertus_tunnel(self.cible, 11434)
        self.assertEqual([], reponses)
        self.monter = monter
        return rendu

    def test_un_tunnel_declare_qui_repond_est_repris_sans_question(self):
        from script.todo.assistant import discover as llm_disc

        declare = llm_disc.Forward(
            "atelier.invalid", "127.0.0.1", 11500, "127.0.0.1", 11434
        )
        self.assertIs(declare, self._tunnel([], declares=[declare], repond=True))
        self.monter.assert_not_called()

    def test_un_tunnel_declare_muet_se_monte_apres_un_oui(self):
        from script.todo.assistant import discover as llm_disc

        declare = llm_disc.Forward(
            "atelier.invalid", "127.0.0.1", 11500, "127.0.0.1", 11434
        )
        self.assertIs(declare, self._tunnel(["o"], declares=[declare]))
        self.monter.assert_called_once_with("atelier.invalid")
        self.assertEqual(self.CONFIG, self.config.read_text(encoding="utf-8"))

    def test_un_alias_recoit_son_localforward_apres_un_oui(self):
        rendu = self._tunnel(["o"])
        self.assertEqual(("127.0.0.1", 11434), (rendu.bind, rendu.local_port))
        attendu = self.CONFIG.replace(
            "    User invente\n",
            "    User invente\n    LocalForward 127.0.0.1:11434 127.0.0.1:11434\n",
        )
        self.assertEqual(attendu, self.config.read_text(encoding="utf-8"))
        self.monter.assert_called_once_with("atelier.invalid")
        self.assertIsNone(self.todo._llm_state()["tunnels"])

    def test_un_port_local_pris_passe_au_suivant(self):
        """Un moteur local sur le même port répondrait à la place de la
        cible : le tunnel prend le port suivant."""
        rendu = self._tunnel(["o"], libre=lambda p: p != 11434)
        self.assertEqual(11435, rendu.local_port)
        self.assertIn(
            "LocalForward 127.0.0.1:11435 127.0.0.1:11434",
            self.config.read_text(encoding="utf-8"),
        )

    def test_sans_alias_le_tunnel_ne_vit_que_la_session(self):
        self.cible = {
            "kind": "ssh",
            "destination": "192.0.2.10",
            "host": "192.0.2.10",
            "label": "192.0.2.10",
        }
        rendu = self._tunnel(["o"])
        self.monter.assert_called_once_with(
            "192.0.2.10", ["-L", "127.0.0.1:11434:127.0.0.1:11434"]
        )
        self.assertEqual(self.CONFIG, self.config.read_text(encoding="utf-8"))
        # La session le garde : le second appel le reprend sans question.
        self.assertIs(rendu, self._tunnel([], repond=True))
        self.monter.assert_not_called()

    def test_un_moteur_injoignable_annonce_le_tunnel_comme_tel(self):
        """Ouvert au réseau mais muet d'ici : l'annonce ne prétend pas qu'il
        n'écoute que sur sa boucle locale."""
        from script.todo.todo import TODO

        with (
            patch.object(TODO, "_llm_tunnels", return_value=[]),
            patch.object(TODO, "_apertus_port_libre_ici", return_value=True),
            patch.object(TODO, "_llm_mount_tunnel", return_value=True),
            patch("click.prompt", return_value="n"),
            patch("builtins.print") as dit,
        ):
            self.todo._apertus_tunnel(self.cible, 11434, injoignable=True)
        texte = " ".join(str(c) for c in dit.call_args_list)
        self.assertIn(
            t(
                "%s does not answer from this machine (a firewall?); an SSH"
                " tunnel reaches the engine from 127.0.0.1:%s here."
            )
            % ("192.0.2.10:11434", 11434),
            texte,
        )

    def test_deux_refus_ne_lancent_et_n_ecrivent_rien(self):
        self.assertIsNone(self._tunnel(["n", "n"]))
        self.monter.assert_not_called()
        self.assertEqual(self.CONFIG, self.config.read_text(encoding="utf-8"))


class LaLigneAjouteeAUnBlocHost(unittest.TestCase):
    """`_ssh_config_add_line` : une ligne dans le bloc qui nomme l'alias, et
    nulle part ailleurs. Fonction pure, aucun fichier."""

    def _ajoute(self, contenu, nom="atelier.invalid"):
        from script.todo.todo import TODO

        return TODO._ssh_config_add_line(contenu, nom, "LocalForward 1 h:2")

    def test_la_ligne_suit_le_dernier_reglage_avant_la_queue(self):
        contenu = (
            "Host atelier.invalid\n  HostName 192.0.2.10\n\n# note\nHost b\n  User x\n"
        )
        self.assertEqual(
            "Host atelier.invalid\n  HostName 192.0.2.10\n  LocalForward 1 h:2\n"
            "\n# note\nHost b\n  User x\n",
            self._ajoute(contenu),
        )

    def test_un_bloc_sans_fin_de_ligne(self):
        self.assertEqual(
            "Host atelier.invalid\n    User x\n    LocalForward 1 h:2\n",
            self._ajoute("Host atelier.invalid\n    User x"),
        )

    def test_un_commentaire_en_fin_de_ligne_host_n_est_pas_un_nom(self):
        self.assertEqual(
            "Host atelier.invalid  # poste invente\n    User x\n"
            "    LocalForward 1 h:2\n",
            self._ajoute("Host atelier.invalid  # poste invente\n    User x\n"),
        )

    def test_un_bloc_a_plusieurs_noms_ne_recoit_rien(self):
        # Ses réglages valent pour chacun de ses hôtes : le tunnel de l'un
        # s'ouvrirait aussi vers l'autre.
        self.assertIsNone(self._ajoute("Host a atelier.invalid\n    User x\n"))

    def test_le_bloc_qui_le_nomme_seul_passe_avant_le_bloc_partage(self):
        self.assertEqual(
            "Host a atelier.invalid\n    User x\nHost atelier.invalid\n"
            "    Port 2\n    LocalForward 1 h:2\n",
            self._ajoute(
                "Host a atelier.invalid\n    User x\nHost atelier.invalid\n    Port 2\n"
            ),
        )

    def test_un_match_ferme_le_bloc(self):
        self.assertEqual(
            "Host atelier.invalid\n    User x\n    LocalForward 1 h:2\n"
            "Match all\n    User y\n",
            self._ajoute("Host atelier.invalid\n    User x\nMatch all\n    User y\n"),
        )

    def test_un_alias_sans_bloc_propre_rend_none(self):
        self.assertIsNone(self._ajoute("Host *.invalid\n    User x\n"))
        self.assertIsNone(self._ajoute(""))

    def test_une_ligne_deja_la_ne_se_double_pas(self):
        contenu = "Host atelier.invalid\n    localforward  1   h:2\n"
        self.assertEqual(contenu, self._ajoute(contenu))


class LEcouteDApertus(unittest.TestCase):
    """La question de l'écoute, posée à l'installation : son défaut vient
    de la préférence, que la réponse remplace. Les préférences vivent dans
    le dossier temporaire du module."""

    def setUp(self):
        from script.todo.todo import TODO

        _todo_prefs._path().unlink(missing_ok=True)
        self.addCleanup(_todo_prefs._path().unlink, missing_ok=True)
        self.todo = TODO()
        self.cible = self.todo._apertus_state()["cible"]

    def _ecoute(self, moteur, reponses, coffre=None):
        from script.todo.todo import TODO

        reponses = list(reponses)
        self.defauts = []

        def repondre(question, default=None, **kw):
            self.defauts.append(default)
            reponse = reponses.pop(0)
            return default if reponse is None else reponse

        sortie = []
        with (
            patch("click.prompt", side_effect=repondre),
            patch.object(TODO, "_apertus_coffre", return_value=coffre),
            patch(
                "builtins.print",
                side_effect=lambda *a, **k: sortie.append(" ".join(map(str, a))),
            ),
        ):
            rendu = self.todo._apertus_ecoute(moteur, self.cible)
        self.assertEqual([], reponses)
        self.sortie = "\n".join(sortie)
        return rendu

    def test_le_defaut_vient_de_la_preference_et_la_reponse_la_remplace(self):
        self.assertEqual(("127.0.0.1", ""), self._ecoute("vllm", [None]))
        self.assertEqual("1", self.defauts[0])
        self.assertEqual(("0.0.0.0", ""), self._ecoute("vllm", ["2", "o", "n"]))
        self.assertEqual("network", _todo_prefs.get("apertus_listen"))
        self.assertEqual(("0.0.0.0", ""), self._ecoute("llamacpp", [None, "n"]))
        self.assertEqual("2", self.defauts[0])

    def test_ollama_ne_pose_pas_la_question(self):
        self.assertEqual(("127.0.0.1", ""), self._ecoute("ollama", []))

    def test_vllm_dit_que_sa_cle_ne_garde_que_v1_et_redemande(self):
        """La clé de vLLM ne garde que ses routes /v1 : ouvert au réseau, il
        sert les autres sans elle. Le menu le dit, et un non ramène le
        moteur sur la boucle locale avant toute question de clé."""
        self.assertEqual(("127.0.0.1", ""), self._ecoute("vllm", ["2", "n"]))
        phrase = t(
            "%s checks the API key only on its /v1 routes; its other"
            " routes answer without it. Local only, reached through an"
            " SSH tunnel, closes them all."
        )
        self.assertIn(phrase % "vLLM", self.sortie)

    def test_les_autres_moteurs_n_ont_pas_l_avertissement_de_vllm(self):
        self._ecoute("llamacpp", ["2", "n"])
        self.assertNotIn("/v1", self.sortie)

    def test_sans_coffre_la_cle_retombe_sur_la_boucle_locale(self):
        self.assertEqual(("127.0.0.1", ""), self._ecoute("vllm", ["2", "o", "o"]))
        self.assertIn(
            t("No vault to keep the key in; %s listens on 127.0.0.1 instead.") % "vLLM",
            self.sortie,
        )

    def test_avec_coffre_la_cle_porte_le_titre_de_la_cible(self):
        self.assertEqual(
            ("0.0.0.0", "Apertus local"),
            self._ecoute("localai", ["2", "o"], coffre=object()),
        )

    def test_mlx_au_reseau_ne_propose_pas_de_cle(self):
        self.assertEqual(("0.0.0.0", ""), self._ecoute("mlx", ["2"]))
        self.assertIn(t("%s takes no API key.") % "MLX (Apple Silicon)", self.sortie)


class LaCleDApertus(unittest.TestCase):
    """La clé d'API : rangée dans le coffre, puis posée sur la cible par
    l'entrée standard. Le coffre est un faux, et `subprocess.run` aussi."""

    class Coffre:
        def __init__(self, existante=""):
            from types import SimpleNamespace

            self.root_group = SimpleNamespace(subgroups=[])
            self.entrees = {}
            if existante:
                self.entrees["Apertus atelier.invalid"] = SimpleNamespace(
                    password=existante
                )
            self.sauvegardes = 0

        def find_entries_by_title(self, titre, first=True):
            return self.entrees.get(titre)

        def add_group(self, parent, nom):
            from types import SimpleNamespace

            groupe = SimpleNamespace(name=nom)
            parent.subgroups.append(groupe)
            return groupe

        def add_entry(self, groupe, titre, utilisateur, mot_de_passe):
            from types import SimpleNamespace

            entree = SimpleNamespace(password=mot_de_passe, groupe=groupe.name)
            self.entrees[titre] = entree
            return entree

        def save(self):
            self.sauvegardes += 1

    CIBLE = {"kind": "ssh", "destination": "atelier.invalid", "label": "x"}

    def _poser(self, coffre, code=0):
        import subprocess as sp

        from script.todo import assistant_menu
        from script.todo.todo import TODO

        todo = TODO()
        with (
            patch.object(TODO, "_apertus_coffre", return_value=coffre),
            patch.object(
                assistant_menu.subprocess,
                "run",
                return_value=sp.CompletedProcess([], code, "", ""),
            ) as lancer,
            patch("builtins.print"),
        ):
            rendu = todo._apertus_poser_cle(self.CIBLE, "Apertus atelier.invalid")
        self.lancer = lancer
        return rendu

    def test_la_cle_generee_va_au_coffre_puis_a_la_cible_par_l_entree(self):
        coffre = self.Coffre()
        self.assertTrue(self._poser(coffre))
        jeton = coffre.entrees["Apertus atelier.invalid"].password
        self.assertGreaterEqual(len(jeton), 32)
        self.assertEqual("Apertus", coffre.entrees["Apertus atelier.invalid"].groupe)
        self.assertEqual(1, coffre.sauvegardes)
        commande = self.lancer.call_args.args[0]
        self.assertEqual(jeton, self.lancer.call_args.kwargs["input"])
        self.assertNotIn(jeton, commande)
        self.assertTrue(commande.startswith("ssh "), commande)

    def test_une_cle_deja_rangee_est_reprise(self):
        coffre = self.Coffre(existante="jeton-invente-existant")
        self.assertTrue(self._poser(coffre))
        self.assertEqual(
            "jeton-invente-existant", self.lancer.call_args.kwargs["input"]
        )
        self.assertEqual(0, coffre.sauvegardes)

    def test_une_cible_qui_refuse_la_cle_arrete_tout(self):
        self.assertFalse(self._poser(self.Coffre(), code=1))

    def test_sans_coffre_rien_ne_part(self):
        self.assertFalse(self._poser(None))
        self.lancer.assert_not_called()

    def test_la_collecte_d_un_serveur_protege_presente_la_cle(self):
        """Sans l'en-tête, un moteur protégé répond 401 à son catalogue et
        Apertus paraît absent. La connexion est un faux : rien ne part."""
        import http.client

        from script.todo.todo import TODO

        vus = {}

        class Lien:
            def __init__(self, hote, port, timeout):
                vus["ou"] = (hote, port)

            def request(self, methode, chemin, headers=None):
                vus["requete"] = (methode, chemin, headers)

            def getresponse(self):
                from types import SimpleNamespace

                return SimpleNamespace(status=200, read=lambda n: b"{}")

            def close(self):
                vus["ferme"] = True

        self.assertIsNone(TODO._apertus_http_get(""))
        get = TODO._apertus_http_get("jeton-invente")
        with patch.object(http.client, "HTTPConnection", Lien):
            self.assertEqual((200, b"{}"), get("http://127.0.0.1:8000/v1/models", 2))
        self.assertEqual(("127.0.0.1", 8000), vus["ou"])
        self.assertEqual(
            ("GET", "/v1/models", {"Authorization": "Bearer jeton-invente"}),
            vus["requete"],
        )
        self.assertTrue(vus["ferme"])


class LInstallationProtegee(unittest.TestCase):
    """Une installation ouverte au réseau sous une clé : la clé est posée
    après le oui, et le journal note l'écoute et le titre."""

    def setUp(self):
        from script.todo.todo import TODO

        _apertus_state._path().unlink(missing_ok=True)
        self.addCleanup(_apertus_state._path().unlink, missing_ok=True)
        self.todo = TODO()
        state = self.todo._apertus_state()
        state["moteur"], state["modele"] = "vllm", "8b-q4"

    def _installer(self, reponse, poser=True):
        from script.todo.todo import TODO

        lances = []

        def lancer(commande, **kw):
            lances.append(commande)
            if "seq 8000" in commande:
                return 0, ["8000"]
            if "command -v" in commande or "grep -qF" in commande:
                return 1, []
            return 0, []

        with (
            patch.object(self.todo.execute, "exec_command_live", side_effect=lancer),
            patch("click.prompt", return_value=reponse),
            patch.object(TODO, "_apertus_ask_ui", return_value="cli"),
            patch.object(
                TODO, "_apertus_ecoute", return_value=("0.0.0.0", "Apertus local")
            ),
            patch.object(TODO, "_apertus_poser_cle", return_value=poser) as pose,
            patch.object(TODO, "_apertus_verifier"),
            patch("builtins.print"),
        ):
            self.todo._apertus_installer()
        self.pose = pose
        return lances

    def test_la_cle_est_posee_et_l_ecoute_notee(self):
        lances = self._installer("o")
        self.pose.assert_called_once()
        etat = _apertus_state.lire("local")
        self.assertEqual("0.0.0.0", etat.get("ecoute"))
        self.assertEqual("Apertus local", etat.get("cle"))
        (service,) = [c for c in lances if "nohup vllm" in c]
        self.assertIn("--host 0.0.0.0", service)
        self.assertIn("VLLM_API_KEY", service)

    def test_un_non_au_plan_ne_pose_aucune_cle(self):
        self._installer("n")
        self.pose.assert_not_called()
        self.assertEqual({}, _apertus_state.lire("local"))

    def test_une_cle_qui_ne_se_pose_pas_n_ouvre_aucun_journal(self):
        lances = self._installer("o", poser=False)
        self.assertEqual({}, _apertus_state.lire("local"))
        self.assertEqual([], [c for c in lances if "nohup vllm" in c])


class LeRegistreRetientCeQueLAppelantSait(unittest.TestCase):
    """`_llm_keep(reglages=...)` : l'hébergement et la clé que l'appelant
    connaît remplacent ceux que l'adresse aurait donnés."""

    def test_les_reglages_remplacent_les_champs_de_la_fiche(self):
        from script.todo.assistant import fingerprint as llm_fp
        from script.todo.todo import TODO

        todo = TODO()
        ecrits = {}
        todo._llm_get_config = lambda keys: []
        todo._llm_set_config = lambda keys, val: ecrits.update({"v": val})
        empreinte = llm_fp.Fingerprint("ollama", "", ("m:1b",), frozenset(), ())
        with patch("click.prompt", return_value="o"), patch("builtins.print"):
            todo._llm_keep(
                [("127.0.0.1", 11435, empreinte)],
                reglages={
                    ("127.0.0.1", 11435): {"hosting": "lan", "secret_ref": "kdbx:x"}
                },
            )
        (fiche,) = ecrits["v"]
        self.assertEqual(("lan", "kdbx:x"), (fiche["hosting"], fiche["secret_ref"]))


if __name__ == "__main__":
    unittest.main()
