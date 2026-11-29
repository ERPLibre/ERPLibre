#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le tableau de bord de TODO › Execute › Security.

Aucun outil n'est lancé : les modules d'outils sont remplacés par des
modules fictifs posés dans `sys.modules`, dont les lignes sont inventées.
L'écran Textual est construit et piloté par `run_test` quand Textual est
installé dans l'interpréteur, et sauté sinon.
"""

import asyncio
import datetime
import importlib.util
import io
import sys
import types
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

from script.todo import security_dashboard as tdb
from script.todo import security_tools as st

MAINTENANT = datetime.datetime(2026, 3, 1, 12, 0)
PREFIXE = "tdb_fictif_"


def ligne(outil, etat, dossier="", titre="titre inventé", details=()):
    return st.resume(outil, etat, titre, dossier, details, cle=outil.lower())


def module_fictif(nom, fonction=None, sans_fonction=False):
    """Un module `script.todo.<nom>` posé dans sys.modules, dont
    `resume_tableau_de_bord` est `fonction`."""
    module = types.ModuleType(f"{tdb.PAQUET}.{nom}")
    if not sans_fonction:
        module.resume_tableau_de_bord = fonction
    return module


class _AvecModulesFictifs(unittest.TestCase):
    def poser(self, modules):
        """Pose `modules` ({nom: module}) dans sys.modules le temps du test."""
        entrees = {f"{tdb.PAQUET}.{n}": m for n, m in modules.items()}
        rustine = patch.dict(sys.modules, entrees)
        rustine.start()
        self.addCleanup(rustine.stop)
        return tuple(modules)


class TestLaCollecte(_AvecModulesFictifs):
    def test_un_module_absent_est_saute_sans_un_mot(self):
        sortie = io.StringIO()
        with redirect_stdout(sortie):
            lignes = tdb.collecter(
                modules=(f"{PREFIXE}inexistant",), maintenant=MAINTENANT
            )
        self.assertEqual(lignes, [])
        self.assertEqual(sortie.getvalue(), "")

    def test_un_module_sans_la_fonction_est_saute(self):
        noms = self.poser(
            {f"{PREFIXE}a": module_fictif("a", sans_fonction=True)}
        )
        self.assertEqual(tdb.collecter(modules=noms), [])

    def test_un_module_qui_leve_devient_une_ligne_inconnue(self):
        def leve(base=None):
            raise RuntimeError("panne inventée")

        noms = self.poser(
            {
                f"{PREFIXE}casse": module_fictif("casse", leve),
                f"{PREFIXE}sain": module_fictif(
                    "sain", lambda base=None: ligne("Sain", st.ETAT_OK)
                ),
            }
        )
        lignes = tdb.collecter(modules=noms, maintenant=MAINTENANT)
        self.assertEqual(len(lignes), 2)
        inconnue = lignes[0]
        self.assertEqual(inconnue["etat"], st.ETAT_INCONNU)
        self.assertEqual(inconnue["outil"], f"{PREFIXE}casse")
        self.assertIn("panne inventée", inconnue["titre"])
        self.assertEqual(lignes[1]["outil"], "Sain")

    def test_une_erreur_a_l_import_aussi(self):
        def importer(nom):
            if nom.endswith("dep"):
                erreur = ModuleNotFoundError("dépendance absente")
                erreur.name = "paquet_tiers_invente"
                raise erreur
            raise SyntaxError("syntaxe inventée")

        lignes = tdb.collecter(
            modules=(f"{PREFIXE}dep", f"{PREFIXE}syntaxe"),
            importer=importer,
        )
        self.assertEqual(
            [x["etat"] for x in lignes], [st.ETAT_INCONNU, st.ETAT_INCONNU]
        )
        self.assertEqual(
            {x["outil"] for x in lignes},
            {f"{PREFIXE}dep", f"{PREFIXE}syntaxe"},
        )

    def test_une_liste_donne_plusieurs_lignes(self):
        noms = self.poser(
            {
                f"{PREFIXE}multi": module_fictif(
                    "multi",
                    lambda base=None: [
                        ligne("Outil B", st.ETAT_OK),
                        ligne("Outil A", st.ETAT_OK),
                    ],
                )
            }
        )
        lignes = tdb.collecter(modules=noms)
        self.assertEqual([x["outil"] for x in lignes], ["Outil A", "Outil B"])

    def test_un_retour_inattendu_devient_inconnu(self):
        noms = self.poser(
            {f"{PREFIXE}x": module_fictif("x", lambda base=None: 42)}
        )
        (seule,) = tdb.collecter(modules=noms)
        self.assertEqual(seule["etat"], st.ETAT_INCONNU)

    def test_un_dict_mal_forme_devient_inconnu(self):
        noms = self.poser(
            {
                f"{PREFIXE}m": module_fictif(
                    "m", lambda base=None: {"outil": "Outil", "details": 5}
                )
            }
        )
        (seule,) = tdb.collecter(modules=noms)
        self.assertEqual(seule["etat"], st.ETAT_INCONNU)
        self.assertEqual(seule["outil"], f"{PREFIXE}m")

    def test_un_sys_exit_n_arrete_pas_le_tableau(self):
        def importer(nom):
            raise SystemExit(2)

        (seule,) = tdb.collecter(
            modules=(f"{PREFIXE}sortie",), importer=importer
        )
        self.assertEqual(seule["etat"], st.ETAT_INCONNU)

    def test_la_base_est_transmise(self):
        recues = []

        def lire(base=None):
            recues.append(base)
            return st.resume_jamais("Outil")

        noms = self.poser({f"{PREFIXE}b": module_fictif("b", lire)})
        tdb.collecter(base="/base-fictive", modules=noms)
        self.assertEqual(recues, ["/base-fictive"])

    def test_tri_par_gravite_puis_par_nom(self):
        noms = self.poser(
            {
                f"{PREFIXE}t": module_fictif(
                    "t",
                    lambda base=None: [
                        ligne("zeta", st.ETAT_OK),
                        ligne("Beta", st.ETAT_JAMAIS),
                        ligne("alpha", st.ETAT_CRITIQUE),
                        ligne("gamma", st.ETAT_ATTENTION),
                        ligne("Delta", st.ETAT_INCONNU),
                        ligne("Alpha2", st.ETAT_ATTENTION),
                    ],
                )
            }
        )
        lignes = tdb.collecter(modules=noms)
        self.assertEqual(
            [x["outil"] for x in lignes],
            ["alpha", "Alpha2", "gamma", "Delta", "Beta", "zeta"],
        )

    def test_le_registre_suit_l_ordre_demande(self):
        self.assertEqual(
            tdb.MODULES[:4],
            (
                "security_lynis",
                "security_ssh_audit",
                "security_osv",
                "security_gitleaks",
            ),
        )
        self.assertEqual(len(tdb.MODULES), 10)


class TestLaPeremption(unittest.TestCase):
    def test_au_dela_de_trente_jours_ok_devient_attention(self):
        vieille = ligne("Outil", st.ETAT_OK, "/x/20260115-120000_cible")
        recente = ligne("Outil", st.ETAT_OK, "/x/20260215-120000_cible")
        tdb.marquer_perime(vieille, maintenant=MAINTENANT)
        tdb.marquer_perime(recente, maintenant=MAINTENANT)
        self.assertTrue(vieille["perime"])
        self.assertEqual(vieille["age"], 45)
        self.assertEqual(vieille["etat"], st.ETAT_ATTENTION)
        self.assertIn("30", vieille["details"][0])
        self.assertFalse(recente["perime"])
        self.assertEqual(recente["etat"], st.ETAT_OK)

    def test_un_etat_plus_grave_reste(self):
        vieille = ligne("Outil", st.ETAT_CRITIQUE, "/x/20250101-000000_c")
        tdb.marquer_perime(vieille, maintenant=MAINTENANT)
        self.assertTrue(vieille["perime"])
        self.assertEqual(vieille["etat"], st.ETAT_CRITIQUE)

    def test_une_date_iso_fournie_par_le_module(self):
        self.assertEqual(
            tdb.age_en_jours("2026-01-15T12:00:00", maintenant=MAINTENANT),
            45,
        )
        self.assertEqual(
            tdb.age_en_jours("2026-01-15", maintenant=MAINTENANT), 45
        )

    def test_sans_date_ni_age_ni_peremption(self):
        jamais = st.resume_jamais("Outil")
        tdb.marquer_perime(jamais, maintenant=MAINTENANT)
        self.assertIsNone(jamais["age"])
        self.assertFalse(jamais["perime"])
        self.assertEqual(jamais["etat"], st.ETAT_JAMAIS)
        self.assertIsNone(tdb.age_en_jours("pas une date"))


class TestLeTexte(unittest.TestCase):
    def lignes(self):
        lignes = [
            ligne(
                "Outil critique",
                st.ETAT_CRITIQUE,
                "/rapports-fictifs/20260228-100000_cible",
                titre="3 constats [REGLE-0001]",
                details=["détail inventé A", "détail inventé B"],
            ),
            st.resume_jamais("Outil neuf", cle="outil-neuf"),
        ]
        return [tdb.marquer_perime(x, maintenant=MAINTENANT) for x in lignes]

    def test_tableau_bilan_et_details(self):
        texte = tdb.texte_tableau(self.lignes(), base="/base-fictive")
        self.assertIn("Outil critique", texte)
        self.assertIn("🔴", texte)
        self.assertIn("⚫", texte)
        self.assertIn("2026-02-28 10:00 · 1", texte)
        self.assertIn("3 constats [REGLE-0001]", texte)
        self.assertIn("détail inventé B", texte)
        self.assertIn("/rapports-fictifs/20260228-100000_cible", texte)
        # Une ligne sans détail n'a pas de bloc dans le texte ; son panneau
        # cite le dossier des rapports de l'outil, faute d'exécution.
        self.assertEqual(texte.count("⚫ Outil neuf"), 0)
        self.assertIn(
            st.dossier_rapports("outil-neuf", base="/base-fictive"),
            tdb.detail(self.lignes()[1], base="/base-fictive"),
        )

    def test_les_pastilles_comptent_deux_colonnes(self):
        self.assertEqual(tdb.largeur("🔴 ok"), 5)
        self.assertEqual(tdb.largeur("ℹ️"), 1)
        rangees = tdb.texte_tableau(self.lignes()).splitlines()[6:8]
        # Les deux rangées, pastilles différentes, alignent leur titre.
        self.assertEqual(
            tdb.largeur(rangees[0].split("3 constats")[0]),
            tdb.largeur(rangees[1].split(st.resume_jamais("x")["titre"])[0]),
        )

    def test_rien_a_montrer(self):
        self.assertTrue(tdb.texte_tableau([]))

    def test_un_titre_long_est_coupe_dans_le_tableau(self):
        longue = ligne("Outil", st.ETAT_OK, titre="x" * 200)
        tableau = tdb.texte_tableau([tdb.marquer_perime(longue)])
        premiere_rangee = tableau.splitlines()[6]
        self.assertLess(len(premiere_rangee), 200)
        self.assertIn("…", premiere_rangee)


class _Menu(tdb.SecurityDashboardMenuMixin):
    pass


class TestLeMenu(unittest.TestCase):
    def test_sans_ecran_le_tableau_texte_s_affiche(self):
        menu = _Menu()
        lignes = [tdb.marquer_perime(st.resume_jamais("Outil fictif"))]
        sortie = io.StringIO()
        with patch.object(
            tdb, "ouvrir_ecran", return_value=False
        ) as ouvrir, patch.object(
            tdb, "collecter", return_value=lignes
        ), redirect_stdout(
            sortie
        ):
            menu.execute_security_dashboard()
        ouvrir.assert_called_once()
        self.assertIn("Outil fictif", sortie.getvalue())

    def test_l_ecran_ouvert_rien_n_est_imprime(self):
        sortie = io.StringIO()
        with patch.object(
            tdb, "ouvrir_ecran", return_value=True
        ), redirect_stdout(sortie):
            _Menu().execute_security_dashboard()
        self.assertEqual(sortie.getvalue(), "")

    def test_les_methodes_portent_le_prefixe(self):
        propres = set(vars(tdb.SecurityDashboardMenuMixin)) - set(vars(object))
        for nom in propres:
            if nom.startswith("__"):
                continue
            self.assertTrue(
                nom.startswith("_tdb_") or nom == "execute_security_dashboard",
                nom,
            )


class _Flux:
    def __init__(self, tty):
        self.tty = tty

    def isatty(self):
        return self.tty


class TestOuvrirEcran(unittest.TestCase):
    def test_hors_terminal_rien_ne_s_ouvre(self):
        assurer = Mock(return_value=True)
        with redirect_stdout(io.StringIO()):
            ouvert = tdb.ouvrir_ecran(
                list, assurer=assurer, flux=(_Flux(False), _Flux(True))
            )
        self.assertFalse(ouvert)
        assurer.assert_not_called()

    def test_installation_refusee(self):
        ouvert = tdb.ouvrir_ecran(
            list,
            assurer=lambda: False,
            flux=(_Flux(True), _Flux(True)),
        )
        self.assertFalse(ouvert)

    def test_textual_absent_de_l_interpreteur(self):
        with patch.object(
            tdb, "build_app", side_effect=ImportError("textual")
        ), redirect_stdout(io.StringIO()):
            ouvert = tdb.ouvrir_ecran(
                list, assurer=lambda: True, flux=(_Flux(True), _Flux(True))
            )
        self.assertFalse(ouvert)


@unittest.skipUnless(
    importlib.util.find_spec("textual"), "Textual absent de l'interpréteur"
)
class TestLEcran(unittest.TestCase):
    def lignes(self):
        return [
            tdb.marquer_perime(x, maintenant=MAINTENANT)
            for x in (
                ligne(
                    "Outil A",
                    st.ETAT_CRITIQUE,
                    "/rapports-fictifs/20260228-100000_a",
                    titre="[REGLE-0001] constat inventé",
                    details=["détail inventé de A"],
                ),
                ligne(
                    "Outil B",
                    st.ETAT_OK,
                    "/rapports-fictifs/20260101-100000_b",
                    details=["détail inventé de B"],
                ),
            )
        ]

    def test_table_detail_rafraichir_et_quitter(self):
        appels = []

        def charger():
            appels.append(1)
            return self.lignes()

        app = tdb.ouvrir_ecran(
            charger,
            run_app=False,
            assurer=lambda: True,
            flux=(_Flux(True), _Flux(True)),
        )

        async def scenario():
            from textual.widgets import DataTable, Static

            async with app.run_test(size=(140, 40)) as pilote:
                await pilote.pause()
                table = app.query_one("#outils", DataTable)
                self.assertEqual(table.row_count, 2)
                corps = str(app.query_one("#corps", Static).render())
                self.assertIn("détail inventé de A", corps)
                self.assertIn("[REGLE-0001]", corps)
                await pilote.press("down")
                await pilote.pause()
                corps = str(app.query_one("#corps", Static).render())
                self.assertIn("détail inventé de B", corps)
                # Périmée : la ligne ok passe en attention.
                self.assertIn("⏳", corps)
                await pilote.press("enter")
                await pilote.pause()
                corps = str(app.query_one("#corps", Static).render())
                self.assertIn("détail inventé de B", corps)
                # Entrée passe le focus au détail, qui se fait défiler.
                self.assertEqual(app.focused.id, "detail")
                await pilote.press("r")
                await pilote.pause()
                table = app.query_one("#outils", DataTable)
                self.assertEqual(table.row_count, 2)
                self.assertEqual(len(appels), 2)
                # Le rafraîchissement garde la rangée choisie.
                self.assertEqual(table.cursor_row, 1)
                corps = str(app.query_one("#corps", Static).render())
                self.assertIn("détail inventé de B", corps)
                await pilote.press("q")
                await pilote.pause()
            self.assertFalse(app.is_running)

        asyncio.run(scenario())

    def test_echap_quitte(self):
        app = tdb.build_app(self.lignes)

        async def scenario():
            async with app.run_test(size=(140, 40)) as pilote:
                await pilote.pause()
                await pilote.press("escape")
                await pilote.pause()
            self.assertFalse(app.is_running)

        asyncio.run(scenario())

    def test_sans_ligne_le_detail_le_dit(self):
        app = tdb.build_app(list)

        async def scenario():
            from textual.widgets import Static

            async with app.run_test(size=(140, 40)) as pilote:
                await pilote.pause()
                corps = str(app.query_one("#corps", Static).render())
                self.assertIn(
                    tdb.t("No security tool provides a summary."), corps
                )
                await pilote.press("r")
                await pilote.pause()

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
