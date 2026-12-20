#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""L'écran vivant d'une conversation : ce qu'il calcule, puis ce qu'il montre.

Deux étages, comme l'écran des agents. Les faiseuses de chaînes se vérifient
sans terminal : c'est là que se défendent les unités, les colonnes et les cas
où il n'y a rien à montrer. La dernière classe MONTE l'application et tape des
touches, parce qu'une colonne que le tableau ne demande pas, un panneau qu'on
n'affiche jamais et une saisie qui ne rend pas la main ne se voient sur aucun
dictionnaire.

Trois régressions sont visées par leur nom.

**Le zéro mis à la place d'une absence.** Un serveur qui ne rend aucun compte
de jetons n'a pas répondu « zéro ». Une colonne qui afficherait `0` ferait
lire un modèle à l'arrêt, et une moyenne le compterait.

**Le débit affiché avant d'être connu.** Le compte de jetons arrive du serveur
À LA FIN. Pendant la génération, seuls les fragments, les caractères et le
temps s'observent d'ici ; une règle de trois sur les fragments approcherait le
débit sans être lui, et l'écran présenterait une extrapolation comme une
lecture.

**Le flux mené sur la boucle d'événements.** Une génération dure des minutes.
Sur la boucle, l'écran gèle entier — touches comprises — et rien ne dit qu'il
est vivant. Un test monte l'application, pose une question dont la réponse
arrive fragment par fragment, et exige que l'écran ait continué de répondre.

Aucun test ici n'ouvre de socket ni n'écrit dans le journal réel : le backend
est un double, et l'écriture est neutralisée.
"""

import asyncio
import importlib.util
import os
import sys
import unittest

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..")))

from script.todo.assistant import mesure as ms  # noqa: E402
from script.todo.assistant import perf_tui as pf  # noqa: E402
from script.todo.assistant.servers import Server  # noqa: E402

INSTANT = "2026-03-04T05:06:07-05:00"

SERVEUR = Server(
    handle="server-1",
    label="essai",
    host="192.0.2.21",
    port=8000,
    software="logiciel-invente",
    model="famille-inventee/modele-a",
    hosting="lan",
    secret_ref="",
)


def une_mesure(rang=1, **ecarts):
    """Une mesure d'essai, ses défauts nommés une seule fois."""
    arguments = {
        "seance": "seance-inventee",
        "rang": rang,
        "serveur": SERVEUR,
        "question": "une question inventée",
        "duree": 12.0,
        "premier": 0.5,
        "faits": {
            "usage": {"prompt_tokens": 120, "completion_tokens": 300},
            "finish_reason": "stop",
        },
        "maintenant": lambda: INSTANT,
    }
    arguments.update(ecarts)
    return ms.mesurer(**arguments)


class LesUnites(unittest.TestCase):
    def test_une_duree_courte_se_dit_en_millisecondes(self):
        """Un délai de premier jeton se compte en dizaines de millisecondes
        sur un modèle chargé ; l'arrondi à la seconde y afficherait « 0 s »,
        qui est le mensonge d'un zéro mis à la place d'une valeur."""
        self.assertEqual("338 ms", pf.secondes(0.338))
        self.assertEqual("12 ms", pf.secondes(0.0124))
        self.assertEqual("1.5 s", pf.secondes(1.546))
        self.assertEqual("1 m 12", pf.secondes(72.4))

    def test_une_absence_est_un_tiret_et_jamais_un_zero(self):
        for absent in (None, "", "douze", [], object()):
            with self.subTest(absent=absent):
                self.assertEqual(pf.INCONNU, pf.secondes(absent))
        self.assertEqual(pf.INCONNU, pf.compte(None))
        self.assertEqual(pf.INCONNU, pf.debit(None))
        self.assertNotIn("0", pf.INCONNU)

    def test_un_booleen_n_est_pas_un_compte_de_jetons(self):
        """`True` est un entier en Python, et un champ de serveur peut
        porter n'importe quoi."""
        self.assertEqual(pf.INCONNU, pf.compte(True))
        self.assertEqual("0", pf.compte(0))


class LeTableauDesTours(unittest.TestCase):
    def test_chaque_tour_rend_une_ligne_complete(self):
        (ligne,) = pf.lignes([une_mesure()])
        self.assertEqual("1", ligne["rang"])
        self.assertEqual("12.0 s", ligne["duree"])
        self.assertEqual("120", ligne["invite"])
        self.assertEqual("300", ligne["reponse"])
        self.assertEqual("25.0", ligne["debit"])
        self.assertEqual("500 ms", ligne["premier"])
        self.assertEqual("stop", ligne["fin"])

    def test_chaque_colonne_annoncee_est_remplie(self):
        """Une colonne que le tableau demande et que la ligne ne porte pas
        lève à la pose, ce qui ferme l'application entière."""
        (ligne,) = pf.lignes([une_mesure()])
        for cle, _titre in pf.COLONNES:
            with self.subTest(cle=cle):
                self.assertIn(cle, ligne)

    def test_la_cle_est_distincte_des_colonnes_affichees(self):
        """Une clé en double lève dans le tableau, et une exception dans un
        gestionnaire de message ferme l'application entière."""
        lignes = pf.lignes([une_mesure(rang=n) for n in (1, 2, 3)])
        cles = [ligne["cle"] for ligne in lignes]
        self.assertEqual(len(cles), len(set(cles)))
        self.assertNotIn("cle", dict(pf.COLONNES))

    def test_un_tour_sans_compte_montre_des_tirets(self):
        (ligne,) = pf.lignes([une_mesure(faits={})])
        self.assertEqual(pf.INCONNU, ligne["reponse"])
        self.assertEqual(pf.INCONNU, ligne["debit"])

    def test_une_coupure_et_une_panne_priment_sur_la_raison_du_serveur(self):
        """Un tour coupé à la main porte souvent « stop » dans ses faits, et
        le lecteur veut savoir que c'est LUI qui a coupé."""
        from script.todo.todo_i18n import t

        coupe = une_mesure(interrompu=True)
        self.assertEqual(t("cut"), pf.lignes([coupe])[0]["fin"])
        rate = une_mesure(erreur="BackendError")
        self.assertEqual(t("error"), pf.lignes([rate])[0]["fin"])
        # La raison du serveur reste visible quand rien ne la couvre.
        self.assertEqual("stop", pf.lignes([une_mesure()])[0]["fin"])

    def test_aucun_tour_ne_rend_aucune_ligne(self):
        self.assertEqual([], pf.lignes([]))
        self.assertEqual([], pf.lignes(None))


class LesColonnesQuiTiennent(unittest.TestCase):
    def test_un_terminal_etroit_garde_au_moins_le_tour_et_la_duree(self):
        """Un tableau qui ne dirait ni de quel tour ni de quelle durée il
        parle ne dirait rien du tout."""
        for largeur in (0, 1, 12, 20):
            with self.subTest(largeur=largeur):
                self.assertEqual(2, len(pf.colonnes_visibles(largeur)))

    def test_un_terminal_large_les_montre_toutes(self):
        self.assertEqual(len(pf.COLONNES), len(pf.colonnes_visibles(200)))

    def test_les_colonnes_gardent_leur_ordre_d_importance(self):
        voulues = pf.colonnes_visibles(48)
        self.assertEqual(pf.COLONNES[: len(voulues)], voulues)


class LeResume(unittest.TestCase):
    def test_il_dit_combien_de_tours_n_ont_pas_de_compte(self):
        """Un total qui porte sur une partie des tours, sans dire laquelle,
        se lit comme un total sur l'ensemble."""
        texte = pf.resume([une_mesure(rang=1), une_mesure(rang=2, faits={})])
        self.assertIn("300", texte)
        self.assertIn("1", texte)

    def test_sans_aucun_compte_il_n_annonce_aucun_jeton(self):
        from script.todo.todo_i18n import t

        texte = pf.resume([une_mesure(faits={})])
        self.assertNotIn(t("%s tokens") % 0, texte)

    def test_le_nom_s_accorde_sur_le_nombre(self):
        """« 1 tours » se lit comme un défaut de l'outil, et c'est alors la
        seule chose qu'on retienne de la ligne."""
        from script.todo.todo_i18n import t

        self.assertEqual(f"1 {t('turn')}", pf.accord(1, "turn", "turns"))
        self.assertEqual(f"2 {t('turns')}", pf.accord(2, "turn", "turns"))
        self.assertEqual(f"0 {t('turns')}", pf.accord(0, "turn", "turns"))
        un = pf.resume([une_mesure(faits={"usage": {"completion_tokens": 1}})])
        self.assertIn(f"1 {t('turn')}", un)
        self.assertIn(f"1 {t('token')}", un)

    def test_une_seance_vide_le_dit(self):
        self.assertTrue(pf.resume([]))
        self.assertTrue(pf.resume(None))


class LePiedEtLeFlux(unittest.TestCase):
    def test_le_pied_porte_ce_que_le_tour_a_coute(self):
        texte = pf.pied(une_mesure())
        for attendu in ("12.0 s", "300", "25.0", "500 ms"):
            with self.subTest(attendu=attendu):
                self.assertIn(attendu, texte)

    def test_un_envoi_d_un_bloc_n_annonce_pas_un_premier_jeton(self):
        """Un zéro y ferait croire à une réponse instantanée."""
        texte = pf.pied(une_mesure(premier=None))
        self.assertNotIn(pf.INCONNU, texte)
        self.assertNotIn("0 ms", texte)

    def test_le_panneau_vivant_ne_parle_jamais_de_jetons(self):
        """Le compte vient du serveur, à la fin. Une règle de trois sur les
        fragments l'approcherait sans être lui, et l'écran présenterait une
        extrapolation comme une lecture."""
        texte = pf.en_cours(142, 830, 5.3, 0.31)
        self.assertIn("142", texte)
        self.assertIn("830", texte)
        self.assertIn("5.3 s", texte)
        for interdit in ("tok/s", "j/s", "tokens", "jetons"):
            with self.subTest(interdit=interdit):
                self.assertNotIn(interdit, texte)

    def test_le_panneau_vivant_tient_avant_le_premier_fragment(self):
        """Entre l'envoi et le premier jeton, il n'y a rien à compter et le
        temps avance quand même : c'est là qu'un écran figé se distingue mal
        d'un écran mort."""
        texte = pf.en_cours(0, 0, 0.4, None)
        self.assertIn("400 ms", texte)


class LaTranscription(unittest.TestCase):
    """Ce qui s'est DIT, et pas seulement ce que ça a coûté."""

    class Tour:
        def __init__(self, role, text, interrupted=False):
            self.role = role
            self.text = text
            self.interrupted = interrupted

    def test_les_questions_et_les_reponses_paraissent_toutes_deux(self):
        """Un écran qui ne montrerait que des chiffres obligerait à quitter
        pour relire la réponse qu'on vient de demander, et l'historique meurt
        avec le menu."""
        turns = [
            self.Tour("user", "première question inventée"),
            self.Tour("assistant", "première réponse inventée"),
            self.Tour("user", "seconde question inventée"),
            self.Tour("assistant", "seconde réponse inventée"),
        ]
        texte = pf.echange(turns)
        for attendu in (
            "première question inventée",
            "première réponse inventée",
            "seconde question inventée",
            "seconde réponse inventée",
        ):
            with self.subTest(attendu=attendu):
                self.assertIn(attendu, texte)
        self.assertEqual(2, texte.count(pf.MARQUE_QUESTION))

    def test_le_tour_en_cours_se_pose_en_dernier(self):
        """La réponse grandit à chaque fragment : la relire depuis le début
        obligerait à remonter à chaque mot."""
        turns = [
            self.Tour("user", "ancienne question"),
            self.Tour("assistant", "ancienne réponse"),
        ]
        texte = pf.echange(turns, "question en cours", "début de rép")
        self.assertTrue(texte.endswith("début de rép"))
        self.assertLess(
            texte.index("ancienne question"), texte.index("question en cours")
        )

    def test_une_reponse_coupee_se_marque(self):
        """Ce qui est arrivé a été payé ; le lire comme une réponse entière
        ferait croire le modèle plus bref qu'il n'est."""
        from script.todo.todo_i18n import t

        turns = [self.Tour("assistant", "moitié de rép", interrupted=True)]
        self.assertIn(t("cut"), pf.echange(turns))
        entier = [self.Tour("assistant", "réponse entière")]
        self.assertNotIn(t("cut"), pf.echange(entier))

    def test_une_conversation_vide_ne_fait_pas_lever(self):
        self.assertEqual("", pf.echange([]))
        self.assertEqual("", pf.echange(None))


class LesReglages(unittest.TestCase):
    """Ce qu'on garde d'une séance à l'autre, et ce qu'on en fait."""

    def test_une_couleur_illisible_ne_ferme_pas_l_ecran(self):
        """La valeur vient d'un fichier que l'utilisateur peut éditer à la
        main. Une chaîne qui n'est ni un rôle ni une couleur rendrait un
        balisage que Rich refuse, et le rendu qui lève ferme l'application."""
        for bon in ("$accent", "#7aa2f7", "#abc", ""):
            with self.subTest(bon=bon):
                self.assertEqual(bon, pf.resoudre_couleur(bon))
        for mauvais in ("bleu", "#gg0000", "#12345", 42, None, ["#fff"]):
            with self.subTest(mauvais=mauvais):
                self.assertEqual("", pf.resoudre_couleur(mauvais))

    def test_un_theme_disparu_retombe_sur_un_theme_qui_existe(self):
        """Une préférence est un souhait ; la liste que porte la version
        installée fait foi."""
        themes = ("textual-dark", "nord")
        self.assertEqual("nord", pf.resoudre_theme("nord", themes))
        self.assertEqual("textual-dark", pf.resoudre_theme("parti", themes))
        self.assertEqual("nord", pf.resoudre_theme("x", ("nord",)))

    def test_les_colonnes_ne_sont_jamais_vides_ni_desordonnees(self):
        """Un tableau sans colonne ne montre rien, et un ordre venu des
        préférences ferait de la place à « fin » avant « durée »."""
        self.assertEqual(pf.COLONNES[:2], pf.resoudre_colonnes([]))
        self.assertEqual(pf.COLONNES[:2], pf.resoudre_colonnes("bêtise"))
        voulues = pf.resoudre_colonnes(["fin", "duree", "rang"])
        self.assertEqual(["rang", "duree", "fin"], [cle for cle, _t in voulues])

    def test_les_valeurs_bouclent_quand_on_les_fait_tourner(self):
        """Une dernière valeur qui bloque oblige à revenir en arrière pour
        retrouver la première, et rien ne dit qu'on est au bout."""
        themes = ("a", "b", "c")
        self.assertEqual("a", pf.tourner("choix", "c", 1, themes))
        self.assertEqual("c", pf.tourner("choix", "a", -1, themes))
        self.assertEqual(pf.ROLES[0], pf.tourner("couleur", pf.ROLES[-1], 1))
        self.assertFalse(pf.tourner("oui", True))
        self.assertTrue(pf.tourner("colonne", False))

    def test_une_valeur_inconnue_repart_du_debut_sans_lever(self):
        self.assertEqual("a", pf.tourner("choix", "absent", 1, ("a", "b")))

    def test_chaque_reglage_a_sa_ligne_et_chaque_colonne_la_sienne(self):
        lignes = pf.reglages({}, ("textual-dark",))
        cles = [ligne["cle"] for ligne in lignes]
        for cle, _libelle, _genre in pf.REGLAGE_LIGNES:
            with self.subTest(cle=cle):
                self.assertIn(cle, cles)
        for cle, _titre in pf.COLONNES:
            with self.subTest(colonne=cle):
                self.assertIn(f"{pf.CLE_COLONNE}{cle}", cles)
        self.assertTrue(all(ligne["libelle"].strip() for ligne in lignes))

    def test_un_fichier_de_preferences_abime_rend_des_lignes_quand_meme(self):
        for abime in (None, [], "texte", {"assistant_tui_theme": 7}):
            with self.subTest(abime=abime):
                self.assertTrue(pf.reglages(abime, ("textual-dark",)))


class LesDeuxListesDeReglages(unittest.TestCase):
    """Les défauts sont écrits DEUX fois, et doivent concorder.

    L'écran porte les siens pour rester lisible sans le CLI ; le module des
    préférences porte les mêmes parce que c'est lui que l'écran de
    configuration du CLI énumère — une clé absente de là-bas n'y paraît pas,
    et un défaut qui diverge fait répondre deux valeurs à la même question
    selon qui la pose.
    """

    def test_chaque_reglage_de_l_ecran_est_connu_des_preferences(self):
        from script.todo import todo_prefs

        self.assertEqual(
            [], [cle for cle in pf.REGLAGES if cle not in todo_prefs.DEFAULTS]
        )

    def test_les_defauts_des_deux_cotes_sont_les_memes(self):
        from script.todo import todo_prefs

        ecarts = {
            cle: (pf.REGLAGES[cle], todo_prefs.DEFAULTS.get(cle))
            for cle in pf.REGLAGES
            if todo_prefs.DEFAULTS.get(cle) != pf.REGLAGES[cle]
        }
        self.assertEqual({}, ecarts)


class LeBalisageDuTexte(unittest.TestCase):
    """Ce que Rich lirait comme une balise, et qui vient d'un modèle."""

    def test_les_crochets_d_une_reponse_survivent_au_rendu(self):
        """Une réponse porte volontiers des crochets — une note, un extrait
        de code, un tableau. Rich les lirait comme des balises : le texte
        disparaîtrait en partie, ou le rendu lèverait et fermerait l'écran.
        """
        from textual.content import Content

        class Tour:
            def __init__(self, texte):
                self.role = "assistant"
                self.text = texte
                self.interrupted = False
                self.reasoning = ""

        pieges = (
            "voir [1] et [/b]",
            "tableau [bold]gras[/bold]",
            "liste [a] [b] [c]",
            "[#ff0000]rouge[/]",
            "crochet seul [",
            "a [/] b",
        )
        for brut in pieges:
            with self.subTest(brut=brut):
                rendu = Content.from_markup(pf.echange([Tour(brut)])).plain
                self.assertEqual(brut, rendu)

    def test_une_couleur_posee_teinte_sans_manger_le_texte(self):
        from textual.content import Content

        balise = pf.teinter("du [texte]", "$accent")
        self.assertEqual("du [texte]", Content.from_markup(balise).plain)
        self.assertIn("$accent", balise)
        # Le rôle du thème DOIT survivre au rendu : c'est lui qui teinte.
        self.assertTrue(Content.from_markup(balise).spans)


class LesClesDeTraduction(unittest.TestCase):
    """La garde AST du menu ne balaie QUE `assistant_menu.py`.

    Une chaîne affichée depuis ce module-ci lui échappe, et s'afficherait en
    anglais dans une séance française sans que rien ne tombe en rouge.
    """

    def test_chaque_cle_de_l_ecran_est_declaree(self):
        import ast

        from script.todo.todo_i18n import TRANSLATIONS

        with open(pf.__file__, encoding="utf-8") as fichier:
            source = ast.parse(fichier.read())
        cles = set()
        for noeud in ast.walk(source):
            if (
                isinstance(noeud, ast.Call)
                and isinstance(noeud.func, ast.Name)
                and noeud.func.id == "t"
                and noeud.args
                and isinstance(noeud.args[0], ast.Constant)
                and isinstance(noeud.args[0].value, str)
            ):
                cles.add(noeud.args[0].value)
        # Les titres de colonnes passent par une variable : la marche de
        # l'arbre ne les voit pas, et ce sont eux qu'on oublie.
        cles.update(titre for _cle, titre in pf.COLONNES)
        self.assertTrue(cles, "aucune clé relevée : le module a changé")
        self.assertEqual([], sorted(cle for cle in cles if cle not in TRANSLATIONS))


class FauxBackend:
    """Un backend qui rend son texte fragment par fragment, sans socket."""

    keeps_history = False

    def __init__(self, morceaux=("bon", "jour"), usage=None):
        self.morceaux = morceaux
        self.usage = usage or {"prompt_tokens": 7, "completion_tokens": 2}
        self.reasoning = ""

    def send(self, messages, *, on_chunk=None):
        for morceau in self.morceaux:
            if on_chunk is not None:
                on_chunk(morceau)
        return "".join(self.morceaux), {
            "model": SERVEUR.model,
            "usage": dict(self.usage),
            "finish_reason": "stop",
            "reasoning": self.reasoning,
        }


class FauxPrefs:
    """Des préférences en mémoire, pour qu'aucun test n'écrive chez l'utilisateur.

    Le vrai module écrit dans ~/.erplibre : un test qui l'emploierait
    changerait le thème de la personne qui lance la suite, et lirait le sien
    plutôt qu'un défaut connu.
    """

    def __init__(self, **valeurs):
        self.valeurs = dict(valeurs)

    def get(self, cle, defaut=None):
        return self.valeurs.get(cle, defaut)

    def set(self, cle, valeur):
        self.valeurs[cle] = valeur


async def calme(pilote, tours=3):
    """Rendre la main jusqu'à ce que le travailleur ait posé son résultat.

    La génération se fait HORS de la boucle d'événements. Une simple pause
    rend la main avant que le fil ait rien posé, et le test lirait un écran
    encore vide.
    """
    for _ in range(tours):
        await pilote.pause()
        await pilote.app.workers.wait_for_complete()
        await pilote.pause()


@unittest.skipUnless(importlib.util.find_spec("textual") is not None, "textual absent")
class LEcranTourneVraiment(unittest.IsolatedAsyncioTestCase):
    """Le montage, la saisie, le flux et le retour — avec un vrai pilote."""

    def _app(self, mesures=None, backend=None, prefs=None):
        from script.todo.assistant import chat as llm_chat

        conversation = llm_chat.Conversation(backend or FauxBackend())
        return pf.run_tui(
            conversation,
            SERVEUR,
            mesures=mesures if mesures is not None else [],
            seance="seance-inventee",
            journal=lambda _m: None,
            prefs=prefs if prefs is not None else FauxPrefs(),
            montre=lambda: "09:42",
            run_app=False,
        )

    async def test_le_montage_ne_touche_pas_le_reseau(self):
        """L'écran s'ouvre sur ce qui est déjà mesuré ; la première requête
        part d'une question tapée, jamais du montage."""

        class Interdit(FauxBackend):
            def send(self, messages, *, on_chunk=None):
                raise AssertionError("le montage a parlé au serveur")

        app = self._app(backend=Interdit())
        async with app.run_test(size=(160, 40)) as pilote:
            await calme(pilote)
            self.assertTrue(app.query_one("#tours").display)

    async def test_les_tours_deja_joues_sont_au_tableau_des_l_ouverture(self):
        mesures = [une_mesure(rang=1), une_mesure(rang=2)]
        app = self._app(mesures=mesures)
        async with app.run_test(size=(160, 40)) as pilote:
            await calme(pilote)
            self.assertEqual(2, app.query_one("#tours").row_count)

    async def test_une_question_posee_ajoute_son_tour_et_le_mesure(self):
        mesures = []
        app = self._app(mesures=mesures)
        async with app.run_test(size=(160, 40)) as pilote:
            await calme(pilote)
            app.query_one("#saisie").value = "une question inventée"
            await pilote.press("enter")
            await calme(pilote)
            self.assertEqual(1, app.query_one("#tours").row_count)
        self.assertEqual(1, len(mesures))
        self.assertEqual(2, mesures[0].reponse)
        self.assertIsNotNone(mesures[0].premier)

    async def test_le_rang_continue_celui_de_l_invite_texte(self):
        """L'écran reprend la conversation en cours : une séance a une seule
        suite de rangs, et repartir de un rendrait deux tours « 1 »."""
        mesures = [une_mesure(rang=1)]
        from script.todo.assistant import chat as llm_chat

        app = pf.run_tui(
            llm_chat.Conversation(FauxBackend()),
            SERVEUR,
            mesures=mesures,
            seance="seance-inventee",
            depart=len(mesures),
            journal=lambda _m: None,
            prefs=FauxPrefs(),
            run_app=False,
        )
        async with app.run_test(size=(160, 40)) as pilote:
            await calme(pilote)
            app.query_one("#saisie").value = "une autre question"
            await pilote.press("enter")
            await calme(pilote)
        self.assertEqual([1, 2], [m.rang for m in mesures])

    async def test_une_question_vide_ne_part_pas(self):
        mesures = []
        app = self._app(mesures=mesures)
        async with app.run_test(size=(160, 40)) as pilote:
            await calme(pilote)
            app.query_one("#saisie").value = "   "
            await pilote.press("enter")
            await calme(pilote)
        self.assertEqual([], mesures)

    async def test_l_ecran_reste_vivant_pendant_la_generation(self):
        """Le mode de défaillance : une génération menée sur la boucle gèle
        l'écran entier pour toute sa durée, touches comprises."""
        commence = asyncio.Event()
        libere = asyncio.Event()
        boucle = asyncio.get_running_loop()

        class Lent(FauxBackend):
            def send(self, messages, *, on_chunk=None):
                boucle.call_soon_threadsafe(commence.set)
                # Le fil attend ; si la boucle était bloquée, le test
                # n'arriverait jamais jusqu'au relâchement.
                while not libere.is_set():
                    import time

                    time.sleep(0.01)
                return "fini", {"usage": {"completion_tokens": 1}}

        app = self._app(backend=Lent())
        async with app.run_test(size=(160, 40)) as pilote:
            await pilote.pause()
            app.query_one("#saisie").value = "une question lente"
            await pilote.press("enter")
            await asyncio.wait_for(commence.wait(), timeout=5)
            # L'écran répond ENCORE, alors que la génération n'est pas finie.
            await pilote.pause()
            self.assertTrue(app.query_one("#echange").display)
            boucle.call_soon_threadsafe(libere.set)
            await calme(pilote)
            self.assertIn("fini", str(app.query_one("#echange").render()))

    async def test_une_question_tapee_pendant_la_generation_reste_au_champ(self):
        """Effacée avant le test d'occupation, elle disparaîtrait sans un mot."""
        import threading

        libere = threading.Event()
        commence = threading.Event()

        class Lent(FauxBackend):
            def send(self, messages, *, on_chunk=None):
                commence.set()
                libere.wait(5)
                return "fini", {"usage": {"completion_tokens": 1}}

        app = self._app(backend=Lent())
        async with app.run_test(size=(160, 40)) as pilote:
            await pilote.pause()
            app.query_one("#saisie").value = "une question lente"
            await pilote.press("enter")
            await asyncio.to_thread(commence.wait, 5)
            app.query_one("#saisie").value = "la suite"
            await pilote.press("enter")
            await pilote.pause()
            self.assertEqual("la suite", app.query_one("#saisie").value)
            libere.set()
            await calme(pilote)

    async def _fermer_pendant_le_tour(self, backend, libere, commence):
        """Ferme l'écran au milieu d'un tour, puis laisse le tour finir.

        Rend (conversation, mesures, archives, erreurs de fil). Le fil de la
        génération survit à l'écran : la fin du tour se lit au journal, que
        le fil appelle en dernier.
        """
        import threading

        from script.todo.assistant import chat as llm_chat

        conversation = llm_chat.Conversation(backend)
        mesures, archives, erreurs = [], [], []
        journalise = threading.Event()

        def journal(_m):
            journalise.set()

        crochet = threading.excepthook
        threading.excepthook = lambda args: erreurs.append(args.exc_value)
        self.addCleanup(setattr, threading, "excepthook", crochet)
        app = pf.run_tui(
            conversation,
            SERVEUR,
            mesures=mesures,
            seance="seance-inventee",
            journal=journal,
            archiver=archives.append,
            prefs=FauxPrefs(),
            montre=lambda: "09:42",
            run_app=False,
        )
        async with app.run_test(size=(160, 40)) as pilote:
            await pilote.pause()
            app.query_one("#saisie").value = "une question coupée"
            await pilote.press("enter")
            await asyncio.to_thread(commence.wait, 5)
            await pilote.press("escape")
            await pilote.pause()
        libere.set()
        await asyncio.to_thread(journalise.wait, 5)
        return conversation, mesures, archives, erreurs

    async def test_fermer_pendant_un_flux_garde_le_tour_recu(self):
        """Le fragment suivant la fermeture coupe le flux comme une
        interruption : le texte reçu, payé, reste dans la séance et le tour
        est mesuré."""
        import threading

        from script.todo.assistant.backends import Interrupted

        libere, commence = threading.Event(), threading.Event()
        coupes = []

        class Flux(FauxBackend):
            def send(self, messages, *, on_chunk=None):
                recus = []
                try:
                    for morceau in ("bon", "jour", "née"):
                        recus.append(morceau)
                        on_chunk(morceau)
                        commence.set()
                        libere.wait(5)
                except KeyboardInterrupt:
                    coupes.append("".join(recus))
                    raise Interrupted("".join(recus), {}) from None
                return "".join(recus), {}

        conversation, mesures, archives, erreurs = await self._fermer_pendant_le_tour(
            Flux(), libere, commence
        )
        self.assertEqual(["bonjour"], coupes, "le flux s'arrête à la fermeture")
        self.assertEqual([], erreurs)
        self.assertEqual(1, len(mesures))
        self.assertTrue(mesures[0].interrompu)
        self.assertEqual(["user", "assistant"], [t.role for t in archives])
        self.assertEqual("bonjour", archives[1].text)
        self.assertEqual(2, len(conversation.turns))

    async def test_fermer_pendant_un_envoi_d_un_bloc_garde_la_reponse(self):
        """Un backend qui ne diffuse pas rend tout en un fragment, à la fin :
        la réponse entière reste, avec ses faits, et n'est pas marquée
        interrompue — elle a été reçue en entier."""
        import threading

        libere, commence = threading.Event(), threading.Event()
        faits = {
            "model": "modele-servi",
            "finish_reason": "stop",
            "total_cost_usd": 0.5,
        }

        class Bloc(FauxBackend):
            streams = False

            def send(self, messages, *, on_chunk=None):
                commence.set()
                libere.wait(5)
                on_chunk("une réponse entière")
                return "une réponse entière", dict(faits)

        conversation, mesures, archives, erreurs = await self._fermer_pendant_le_tour(
            Bloc(), libere, commence
        )
        self.assertEqual([], erreurs)
        self.assertEqual(1, len(mesures))
        self.assertFalse(mesures[0].interrompu)
        self.assertEqual("modele-servi", mesures[0].modele)
        self.assertEqual("stop", mesures[0].fin)
        self.assertEqual(0.5, conversation.last_meta.get("total_cost_usd"))
        self.assertFalse(conversation.turns[-1].interrupted)
        self.assertEqual("une réponse entière", archives[-1].text)
        self.assertEqual("une réponse entière", conversation.turns[-1].text)

    async def test_fermer_pendant_un_tour_claude_garde_cout_et_session(self):
        """La session `claude -p` réelle, lanceur injecté : fermée pendant le
        tour, elle garde la session adoptée et le coût du tour payé."""
        import json
        import threading

        from script.todo.assistant.backends import ClaudeCliBackend

        libere, commence = threading.Event(), threading.Event()
        enveloppe = {
            "result": "réponse entière",
            "session_id": "session-inventee",
            "num_turns": 1,
            "total_cost_usd": 0.12,
        }

        def lanceur(_argv, _invite):
            commence.set()
            libere.wait(5)
            return 0, json.dumps(enveloppe), ""

        backend = ClaudeCliBackend(session_id="origine-inventee", run=lanceur)
        conversation, mesures, _archives, erreurs = await self._fermer_pendant_le_tour(
            backend, libere, commence
        )
        self.assertEqual([], erreurs)
        self.assertFalse(mesures[0].interrompu)
        self.assertEqual(0.12, conversation.last_meta.get("total_cost_usd"))
        self.assertEqual("session-inventee", conversation.last_meta.get("session_id"))
        self.assertEqual("réponse entière", conversation.turns[-1].text)

    async def test_aucun_raccourci_n_est_avale_par_la_saisie(self):
        """Le mode de défaillance : la saisie garde le focus pendant toute la
        vie de l'écran — c'est de là qu'on pose ses questions — donc une
        LETTRE NUE s'écrit dans le champ au lieu d'atteindre son action, et
        le raccourci passe pour mort sans que rien ne le signale."""
        app = self._app()
        async with app.run_test(size=(160, 40)) as pilote:
            await calme(pilote)
            self.assertTrue(app.BINDINGS, "aucun raccourci déclaré")
            for touche, _action, _nom in app.BINDINGS:
                with self.subTest(touche=touche):
                    self.assertNotEqual(
                        1, len(touche), f"« {touche} » s'écrira dans la saisie"
                    )
            for touche, _action, _nom in app.BINDINGS:
                if touche.startswith("ctrl+") and touche != "ctrl+c":
                    await pilote.press(touche)
                    await pilote.pause()
            self.assertEqual("", app.query_one("#saisie").value)

    async def test_le_tableau_des_durees_se_replie(self):
        """Les durées et le texte se disputent la hauteur d'un terminal, et
        ce qu'on veut voir change selon qu'on lit ou qu'on compare."""
        app = self._app(mesures=[une_mesure()])
        async with app.run_test(size=(160, 40)) as pilote:
            await calme(pilote)
            self.assertTrue(app.query_one("#tours").display)
            await pilote.press("ctrl+t")
            await pilote.pause()
            self.assertFalse(app.query_one("#tours").display)
            await pilote.press("ctrl+t")
            await pilote.pause()
            self.assertTrue(app.query_one("#tours").display)

    async def test_la_conversation_reste_a_l_ecran_apres_le_tour(self):
        """Le tour clos, la question et la réponse restent lisibles : les
        chiffres disent ce qu'il a coûté, jamais ce qui s'est dit."""
        app = self._app(backend=FauxBackend(morceaux=("bon", "soir")))
        async with app.run_test(size=(160, 40)) as pilote:
            await calme(pilote)
            app.query_one("#saisie").value = "une question inventée"
            await pilote.press("enter")
            await calme(pilote)
            vu = str(app.query_one("#echange").render())
        self.assertIn("une question inventée", vu)
        self.assertIn("bonsoir", vu)

    async def test_le_panneau_s_ouvre_avec_le_focus_et_une_ligne_visee(self):
        """Le focus DOIT bouger, et une ligne DOIT être surlignée : sans le
        premier, les flèches vont au champ de question ; sans la seconde,
        « entrée » n'a rien à viser et le panneau passe pour cassé."""
        app = self._app()
        async with app.run_test(size=(160, 45)) as pilote:
            await calme(pilote)
            self.assertFalse(app.query_one("#reglages").display)
            await pilote.press("f2")
            await pilote.pause()
            panneau = app.query_one("#reglages")
            self.assertTrue(panneau.display)
            self.assertTrue(panneau.has_focus)
            self.assertEqual(0, panneau.highlighted)

    async def test_un_reglage_change_s_applique_et_se_garde(self):
        """L'application sans l'écriture se perd au prochain démarrage, et
        rien ne dit pourquoi."""
        prefs = FauxPrefs()
        app = self._app(prefs=prefs)
        async with app.run_test(size=(160, 45)) as pilote:
            await calme(pilote)
            depart = app.theme
            await pilote.press("f2")
            await pilote.pause()
            await pilote.press("enter")
            await pilote.pause()
            self.assertNotEqual(depart, app.theme)
        self.assertEqual(app.theme, prefs.get("assistant_tui_theme"))

    async def test_echap_ferme_le_panneau_avant_de_fermer_l_ecran(self):
        """Une touche qui ferme l'écran entier alors qu'un panneau est
        ouvert fait perdre la conversation pour un réglage qu'on voulait
        seulement quitter."""
        app = self._app()
        async with app.run_test(size=(160, 45)) as pilote:
            await calme(pilote)
            await pilote.press("f2")
            await pilote.pause()
            await pilote.press("escape")
            await pilote.pause()
            self.assertFalse(app.query_one("#reglages").display)
            self.assertTrue(app.is_running)
            self.assertTrue(app.query_one("#saisie").has_focus)

    async def test_la_lettre_h_appartient_a_la_question_hors_du_panneau(self):
        """Elle n'ouvre la saisie de couleur que lorsque le panneau a le
        focus ; partout ailleurs elle s'écrit dans la question."""
        app = self._app()
        async with app.run_test(size=(160, 45)) as pilote:
            await calme(pilote)
            await pilote.press("h")
            await pilote.pause()
            self.assertEqual("h", app.query_one("#saisie").value)
            self.assertFalse(app.query_one("#hexa").display)

    async def test_une_couleur_tapee_a_la_main_est_gardee(self):
        prefs = FauxPrefs()
        app = self._app(prefs=prefs)
        async with app.run_test(size=(160, 45)) as pilote:
            await calme(pilote)
            await pilote.press("f2")
            await pilote.pause()
            await pilote.press("down")
            await pilote.pause()
            await pilote.press("h")
            await pilote.pause()
            self.assertTrue(app.query_one("#hexa").display)
            app.query_one("#hexa").value = "#7aa2f7"
            await pilote.press("enter")
            await pilote.pause()
        self.assertEqual("#7aa2f7", prefs.get("assistant_tui_question"))

    async def test_le_raisonnement_ne_parait_que_s_il_est_demande(self):
        """Un modèle qui raisonne fait payer ces jetons sans qu'on les voie ;
        les montrer est un choix, pas un défaut."""
        pensee = "une réflexion inventée"
        backend = FauxBackend(morceaux=("répo", "nse"))
        backend.reasoning = pensee
        app = self._app(
            backend=backend,
            prefs=FauxPrefs(assistant_tui_raisonnement=False),
        )
        async with app.run_test(size=(160, 45)) as pilote:
            await calme(pilote)
            app.query_one("#saisie").value = "une question inventée"
            await pilote.press("enter")
            await calme(pilote)
            self.assertNotIn(pensee, str(app.query_one("#echange").render()))
            await pilote.press("f2")
            await pilote.pause()
            for _ in range(3):
                await pilote.press("down")
            await pilote.press("enter")
            await pilote.pause()
            self.assertIn(pensee, str(app.query_one("#echange").render()))

    async def test_une_colonne_retiree_quitte_le_tableau(self):
        prefs = FauxPrefs()
        app = self._app(mesures=[une_mesure()], prefs=prefs)
        async with app.run_test(size=(160, 45)) as pilote:
            await calme(pilote)
            avant = len(app.query_one("#tours").columns)
            await pilote.press("f2")
            await pilote.pause()
            for _ in range(len(pf.REGLAGE_LIGNES)):
                await pilote.press("down")
            await pilote.press("enter")
            await pilote.pause()
            self.assertEqual(avant - 1, len(app.query_one("#tours").columns))

    async def test_un_terminal_etroit_ne_pose_que_ce_qui_tient(self):
        app = self._app(mesures=[une_mesure()])
        async with app.run_test(size=(30, 24)) as pilote:
            await calme(pilote)
            self.assertEqual(2, len(app.query_one("#tours").columns))


if __name__ == "__main__":
    unittest.main()
