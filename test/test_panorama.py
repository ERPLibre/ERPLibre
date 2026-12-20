#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le panorama, et surtout sa date.

Un catalogue de modèles périme en semaines. Ce que ces tests gardent n'est donc
pas l'exactitude d'une taille — aucun test ne peut la vérifier hors ligne —
mais le fait que le relevé DISE son âge et qu'il le dise juste aux bornes.

AUCUN test d'ici n'échoue par le seul passage du temps. Les seuils se
vérifient avec des dates INJECTÉES, et la seule assertion sur le calendrier
réel est que le relevé ne soit pas daté du futur. Un banc qui rougit sans
qu'une ligne de code ait bougé use la confiance qu'on lui porte, et finit
désarmé.
"""

import re
import unittest
from datetime import date, timedelta
from pathlib import Path

from script.todo.assistant import panorama


class LaDateDuReleve(unittest.TestCase):
    def test_le_releve_n_est_pas_date_du_futur(self):
        """La seule assertion sur le calendrier réel, et elle est sûre.

        Un relevé daté de demain rendrait un âge négatif et afficherait
        « frais » pour toujours.
        """
        self.assertLessEqual(panorama.DATE_RELEVE, date.today())

    def test_l_age_se_compte_depuis_la_date_du_releve(self):
        for jours in (0, 1, 17, 365):
            with self.subTest(jours=jours):
                self.assertEqual(
                    jours,
                    panorama.age_jours(panorama.DATE_RELEVE + timedelta(days=jours)),
                )

    def test_les_seuils_basculent_au_bon_jour(self):
        """Aux BORNES, pas autour : un seuil qui glisse d'un jour ne se voit
        jamais à l'usage et fausse pourtant le verdict pendant 24 heures."""
        cas = [
            (0, panorama.FRAIS),
            (panorama.AGE_TIEDE, panorama.FRAIS),
            (panorama.AGE_TIEDE + 1, panorama.TIEDE),
            (panorama.AGE_FROID, panorama.TIEDE),
            (panorama.AGE_FROID + 1, panorama.FROID),
            (10_000, panorama.FROID),
        ]
        for jours, attendu in cas:
            with self.subTest(jours=jours):
                self.assertEqual(
                    attendu,
                    panorama.fraicheur(panorama.DATE_RELEVE + timedelta(days=jours)),
                )

    def test_les_seuils_sont_ordonnes(self):
        self.assertLess(panorama.AGE_TIEDE, panorama.AGE_FROID)

    def test_les_trois_verdicts_sont_des_cles_declarees(self):
        """Le module DÉSIGNE une traduction, il ne traduit pas."""
        from script.todo.todo_i18n import TRANSLATIONS

        for verdict in (panorama.FRAIS, panorama.TIEDE, panorama.FROID):
            with self.subTest(verdict=verdict):
                self.assertIn(verdict, TRANSLATIONS)

    def test_le_module_n_appelle_pas_l_horloge_de_lui_meme(self):
        """Le jour courant est un ARGUMENT partout où il compte.

        Une horloge appelée au fond du module rendrait les seuils intestables
        et ferait dépendre le menu de la date de qui le lance. Le module
        entier est lu, pas une fonction : un appel par défaut
        (« aujourdhui or date.today() ») échappe à qui ne lit que
        `fraicheur`.
        """
        import inspect

        self.assertNotIn("today()", inspect.getsource(panorama))

    def test_le_jour_courant_est_exige(self):
        """Sans argument, l'appel échoue au lieu de lire l'horloge."""
        for fonction in (panorama.age_jours, panorama.fraicheur):
            with self.subTest(fonction=fonction.__name__):
                with self.assertRaises(TypeError):
                    fonction()


class LesDeuxTables(unittest.TestCase):
    def test_les_moteurs_existent_et_sont_cles_par_leur_cle(self):
        self.assertTrue(panorama.MOTEURS)
        for cle, moteur in panorama.MOTEURS.items():
            with self.subTest(moteur=cle):
                self.assertEqual(cle, moteur.cle)

    def test_les_modeles_existent_et_sont_cles_par_leur_cle(self):
        self.assertTrue(panorama.MODELES)
        for cle, modele in panorama.MODELES.items():
            with self.subTest(modele=cle):
                self.assertEqual(cle, modele.cle)

    def test_aucune_colonne_neutre_n_est_vide(self):
        """Une case vide dans une fiche ne renseigne pas, elle inquiète."""
        for cle, moteur in panorama.MOTEURS.items():
            for colonne in panorama.COLONNES_MOTEUR:
                with self.subTest(moteur=cle, colonne=colonne):
                    self.assertTrue(str(getattr(moteur, colonne)).strip())
        for cle, modele in panorama.MODELES.items():
            for colonne in panorama.COLONNES_MODELE:
                with self.subTest(modele=cle, colonne=colonne):
                    self.assertTrue(str(getattr(modele, colonne)).strip())

    def test_chaque_prose_porte_les_deux_langues(self):
        """Une moitié de langue manquante s'affiche en clé brute au lecteur."""
        paires = [
            (panorama.MOTEURS, ("force", "faiblesse")),
            (panorama.MODELES, ("forces", "faiblesses")),
        ]
        for table, champs in paires:
            for cle, ligne in table.items():
                for champ in champs:
                    valeur = getattr(ligne, champ)
                    with self.subTest(ligne=cle, champ=champ):
                        self.assertEqual({"fr", "en"}, set(valeur))
                        self.assertTrue(valeur["fr"].strip())
                        self.assertTrue(valeur["en"].strip())

    def test_une_note_absente_est_vide_dans_les_deux_langues(self):
        """Rien à signaler se dit dans les deux langues ou dans aucune."""
        for cle, modele in panorama.MODELES.items():
            with self.subTest(modele=cle):
                self.assertEqual({"fr", "en"}, set(modele.note))
                vides = [not modele.note[l].strip() for l in ("fr", "en")]
                self.assertEqual(vides[0], vides[1], modele.note)

    def test_un_moteur_decrit_n_est_pas_aussi_dit_non_releve(self):
        for nom in panorama.NON_RELEVES:
            with self.subTest(moteur=nom):
                self.assertNotIn(nom.lower(), panorama.MOTEURS)

    def test_le_tableau_rend_une_ligne_par_entree(self):
        lignes = panorama.tableau(panorama.MOTEURS.values(), panorama.COLONNES_MOTEUR)
        self.assertEqual(len(panorama.MOTEURS), len(lignes))
        for ligne in lignes:
            self.assertEqual(len(panorama.COLONNES_MOTEUR), len(ligne))
            for cellule in ligne:
                self.assertIsInstance(cellule, str)


class CeQueLesFichesPromettent(unittest.TestCase):
    """Les colonnes tiennent dans un terminal, et disent ce qu'elles savent."""

    LARGEURS = {
        "parametres": 60,
        "architecture": 70,
        "contexte": 60,
        "licence": 60,
        "poids": 70,
        "kv_par_jeton": 70,
        "moteurs": 60,
        "codage": 72,
    }

    def test_les_colonnes_tiennent_dans_une_fiche(self):
        """Une valeur trop longue déborde de la largeur d'un terminal et
        casse l'alignement de toute la fiche."""
        for cle, modele in panorama.MODELES.items():
            for champ, largeur in self.LARGEURS.items():
                valeur = getattr(modele, champ)
                textes = valeur.values() if isinstance(valeur, dict) else [valeur]
                for texte in textes:
                    with self.subTest(modele=cle, champ=champ):
                        self.assertLessEqual(len(texte), largeur, texte)

    def test_une_phrase_de_prose_reste_une_phrase(self):
        for table, champs in [
            (panorama.MOTEURS, ("force", "faiblesse")),
            (panorama.MODELES, ("forces", "faiblesses", "note")),
        ]:
            for cle, ligne in table.items():
                for champ in champs:
                    for langue, texte in getattr(ligne, champ).items():
                        with self.subTest(ligne=cle, champ=champ, l=langue):
                            self.assertLessEqual(len(texte), 220, texte)

    # Ce qui a le droit de paraître dans une colonne sans langue : des unités,
    # des formats, des sigles, des noms propres. Une LISTE BLANCHE et non une
    # liste noire : une liste de mots français interdits est forcément
    # incomplète, et le mot qu'elle oublie s'affiche au lecteur anglophone.
    LEXIQUE = {
        w.lower()
        for w in """
        Go Gio Kio Mio bf16 FP8 FP16 INT2 INT3 INT4 INT6 NVFP NVFP4 MXFP MXFP4
        GGUF safetensors MLA GQA MoE YaRN config gated dense bits multimodal
        calc inf act via backends health readyz api version int avx custom
        other Open Model License Licence Apache MIT Modified community
        Linux macOS Windows CPU CUDA Vulkan Metal SYCL ROCm Apple Silicon ARM
        Small Instruct Mini Super Nano Linear Flash Next Code Coder Max
        Lightning Bolt Medium Large Pro Preview NemoChonk
        Apertus Qwen Kimi DeepSeek MiniMax GLM Mistral Nemotron NVIDIA Alibaba
        Moonshot Swiss Initiative EPFL ETH CSCS OpenAI Zhipu Devstral
        OpenMDW Ecosystem open-weight non-commercial
        vLLM llama cpp Ollama LocalAI MLX SGLang mlx-lm gpt-oss zai-org
        qwen-community minimax-community kimi-linear flash-next
        mistral-small mistral-medium mistral-large nemochonk-nano
        nemochonk-flash
        llamafile OpenVINO
        Mamba DeltaNet KDA MoonViT IQ UD XXS XS
        Terminal Bench SWE HumanEval MBPP LiveCodeBench DeepSWE ATLAS
        USAGE POLICY
        """.split()
    }

    # Ce que le côté anglais des champs mixtes — moteurs, codage — admet en
    # plus du LEXIQUE : des noms de bancs et de logiciels, et les
    # qualificatifs anglais qui traduisent « auto-déclaré », « master
    # seulement » ou « classe datacentre ». Un mot français y fait échouer
    # le test au lieu de s'afficher au lecteur anglophone.
    ANGLAIS = {
        w.lower()
        for w in """
        AA Coding Agent Index Engram KTransformers OpenHands SWE-Pro
        SWE-bench Terminal-Bench Unsloth Verified nightly main master ple
        self-reported independent none published usable cards publish images
        official builds only text fork datacentre class rank
        """.split()
    }

    def test_une_colonne_dite_neutre_ne_porte_aucune_langue(self):
        """Le postulat de la conception, et il se viole tout seul.

        Les colonnes de chiffres ne sont pas traduites parce qu'un nombre de
        gigaoctets se lit pareil partout. Mais « 80 couches », « 18 G actifs »
        ou « non calculé » y glissent du français, qui s'affiche tel quel au
        lecteur anglophone.

        Le contrôle est une liste BLANCHE : tout mot d'au moins trois lettres
        doit être une unité, un format, un sigle ou un nom propre. Un mot
        nouveau fait échouer le test, ce qui force à trancher — l'ajouter au
        lexique s'il est vraiment sans langue, ou l'écrire autrement. Un mot
        à trait d'union se lit entier : admettre « non-commercial » n'admet
        pas « non », qui est justement le mot français à refuser. Une
        arithmétique dit d'ailleurs mieux que des mots : « 2·80·8·128·2 »
        remplace « 80 couches × 8 têtes KV » et se lit partout.
        """
        mots = re.compile(r"[A-Za-zÀ-ÿ]{3,}(?:-[A-Za-zÀ-ÿ]{2,})*")
        for table, colonnes in [
            (panorama.MOTEURS, panorama.COLONNES_MOTEUR),
            (panorama.MODELES, panorama.COLONNES_MODELE),
        ]:
            for cle, ligne in table.items():
                for colonne in colonnes:
                    valeur = str(getattr(ligne, colonne))
                    for mot in mots.findall(valeur):
                        with self.subTest(ligne=cle, colonne=colonne, mot=mot):
                            self.assertIn(
                                mot.lower(),
                                self.LEXIQUE,
                                f"mot hors lexique dans une colonne neutre :"
                                f" {mot!r} dans {valeur!r}",
                            )

    MIXTES = ("moteurs", "codage")

    def test_les_champs_mixtes_portent_les_deux_langues(self):
        """Le menu affiche `moteurs` et `codage` dans la langue du lecteur :
        une langue manquante lèverait KeyError au milieu de la fiche."""
        for cle, modele in panorama.MODELES.items():
            for champ in self.MIXTES:
                valeur = getattr(modele, champ)
                with self.subTest(modele=cle, champ=champ):
                    self.assertEqual({"fr", "en"}, set(valeur))
                    self.assertTrue(valeur["fr"].strip())
                    self.assertTrue(valeur["en"].strip())

    def test_les_deux_langues_disent_les_memes_nombres(self):
        """La duplication invite une moitié à dériver de l'autre : les deux
        langues portent les mêmes nombres, dans le même ordre, seule la
        virgule décimale changeant de forme."""
        nombres = re.compile(r"\d+")
        for cle, modele in panorama.MODELES.items():
            for champ in self.MIXTES:
                valeur = getattr(modele, champ)
                with self.subTest(modele=cle, champ=champ):
                    self.assertEqual(
                        nombres.findall(valeur["fr"]),
                        nombres.findall(valeur["en"]),
                        valeur,
                    )

    def test_l_architecture_porte_les_deux_langues(self):
        """L'architecture est de la prose : « 80 couches » se traduit. Les
        deux langues disent les mêmes nombres, dans le même ordre."""
        nombres = re.compile(r"\d+")
        francais = re.compile(
            r"couche|\bdont\b|\bsur\b|hybride|natif|creuse|fenêtre|seul"
            r"|tours|encodeur|décodeur|cachées|fusionné|routés|reste"
        )
        for cle, modele in panorama.MODELES.items():
            valeur = modele.architecture
            with self.subTest(modele=cle):
                self.assertEqual({"fr", "en"}, set(valeur))
                self.assertEqual(
                    nombres.findall(valeur["fr"]),
                    nombres.findall(valeur["en"]),
                    valeur,
                )
                self.assertIsNone(francais.search(valeur["en"]), valeur["en"])

    def test_le_cote_anglais_des_champs_mixtes_est_anglais(self):
        """Le côté anglais ne porte que le LEXIQUE sans langue et les mots
        anglais admis : « auto-déclaré » ou « master seulement » n'y
        passent plus."""
        mots = re.compile(r"[A-Za-zÀ-ÿ]{3,}(?:-[A-Za-zÀ-ÿ]{2,})*")
        admis = self.LEXIQUE | self.ANGLAIS
        for cle, modele in panorama.MODELES.items():
            for champ in self.MIXTES:
                texte = getattr(modele, champ)["en"]
                for mot in mots.findall(texte):
                    with self.subTest(modele=cle, champ=champ, mot=mot):
                        self.assertIn(mot.lower(), admis, texte)

    def test_un_chiffre_absent_se_dit_plutot_que_de_se_deviner(self):
        """Le catalogue admet ce qu'il ignore.

        « non calculé » et « non relevé » sont des réponses ; une case
        inventée n'en est pas une, et c'est elle qui se propage.
        """
        aveux = ("non calculé", "non relevé", "aucun publié")
        avoue = [
            m.cle
            for m in panorama.MODELES.values()
            if any(a in m.kv_par_jeton or a in m.codage["fr"] for a in aveux)
        ]
        self.assertTrue(
            avoue,
            "aucun modèle n'admet de trou : suspect sur"
            f" {len(panorama.MODELES)} entrées",
        )


class LaFicheDansLaLangueDuLecteur(unittest.TestCase):
    """Les fiches du menu, telles qu'un lecteur anglophone les voit."""

    FRANCAIS = (
        "auto-déclaré",
        "indépendant",
        "aucun publié",
        "seulement",
        "classe datacentre",
        "officielles",
        "(texte)",
        "fork Mistral de",
    )

    def _fiches(self, langue):
        import contextlib
        import io
        from unittest import mock

        from script.todo import todo_i18n
        from script.todo.assistant_menu import AssistantMenuMixin

        class Menu(AssistantMenuMixin):
            pass

        sortie = io.StringIO()
        with (
            mock.patch.object(todo_i18n, "_current_lang", langue),
            contextlib.redirect_stdout(sortie),
        ):
            Menu()._panorama_modeles()
        return sortie.getvalue()

    def test_l_anglais_ne_voit_aucun_qualificatif_francais(self):
        fiches = self._fiches("en")
        for mot in self.FRANCAIS:
            with self.subTest(mot=mot):
                self.assertNotIn(mot, fiches)
        self.assertIn("(self-reported)", fiches)

    def test_le_francais_garde_les_siens(self):
        fiches = self._fiches("fr")
        self.assertIn("(auto-déclaré)", fiches)
        self.assertNotIn("(self-reported)", fiches)

    def test_chaque_note_s_affiche_dans_la_langue_du_lecteur(self):
        """Certaines mises en garde n'existent que dans la note : une fiche
        qui la tait les perd."""
        for langue in ("fr", "en"):
            fiches = self._fiches(langue)
            for cle, modele in panorama.MODELES.items():
                if modele.note[langue]:
                    with self.subTest(langue=langue, modele=cle):
                        self.assertIn(modele.note[langue], fiches)

    def test_l_anglais_lit_ses_unites(self):
        fiches = self._fiches("en")
        self.assertIn("16.1 GB", fiches)
        self.assertNotIn("16,1 Go", fiches)
        self.assertIn("layers", fiches)
        self.assertNotIn("couches", fiches)


class LaTypographieSuitLaLangue(unittest.TestCase):
    """Les colonnes de chiffres, écrites en français, rendues en anglais."""

    def test_l_anglais_recoit_ses_unites_et_son_point(self):
        cas = [
            ("bf16 16,1 Go · FP8 9,1 Go", "bf16 16.1 GB · FP8 9.1 GB"),
            ("128,0 Kio (2·32·8·128·2)", "128.0 KiB (2·32·8·128·2)"),
            ("0,87 Kio (890 o, FP4)", "0.87 KiB (890 B, FP4)"),
            ("bf16 9,3 Go (8,7 Gio)", "bf16 9.3 GB (8.7 GiB)"),
            (
                "127,7 G dense (Devstral Small 2 : 24 G)",
                "127.7 G dense (Devstral Small 2: 24 G)",
            ),
            ("262 144 → 1,01 M YaRN", "262 144 → 1.01 M YaRN"),
        ]
        for francais, anglais in cas:
            with self.subTest(valeur=francais):
                self.assertEqual(anglais, panorama.typographie(francais, "en"))

    def test_une_unite_ne_se_remplace_que_comme_mot_entier(self):
        """« Go » dans un nom, « o » dans un sigle : rien ne bouge."""
        for valeur in ("Gopher 4,0", "MXFP4_MOE", "IQ2_XXS", "GGUF", "Q4_0"):
            with self.subTest(valeur=valeur):
                attendu = valeur.replace(",", ".")
                self.assertEqual(attendu, panorama.typographie(valeur, "en"))

    def test_le_francais_rend_la_valeur_telle_quelle(self):
        valeur = "bf16 16,1 Go · Devstral Small 2 : 24 G"
        self.assertEqual(valeur, panorama.typographie(valeur, "fr"))

    def test_aucun_tableau_anglais_ne_garde_la_typographie_francaise(self):
        francais = re.compile(r"\d,\d|(?<![\w.-])(Go|Gio|Mio|Kio|o)(?![\w.-])| : ")
        for table, colonnes in [
            (panorama.MOTEURS, panorama.COLONNES_MOTEUR),
            (panorama.MODELES, panorama.COLONNES_MODELE),
        ]:
            for ligne in panorama.tableau(table.values(), colonnes, "en"):
                for cellule in ligne:
                    with self.subTest(cellule=cellule):
                        self.assertIsNone(francais.search(cellule), cellule)


class LesChiffresSuiventLeBudget(unittest.TestCase):
    """Les marges citées en prose se recalculent depuis les colonnes.

    Le budget est celui que le guide pose en §5.1 pour une machine unifiée
    de 128 Go, une fois comptés les activations, le contexte de
    l'accélérateur et la fragmentation ; un « million » de jetons est la
    fenêtre que déclare la configuration, 1 048 576 sauf mention contraire.
    Une marge calculée contre un autre budget, ou un million compté à
    10**6, se lit pareil et dit faux.
    """

    BUDGET_GIO = 115
    BANDE_GO_S = 273
    GUIDE = Path(__file__).resolve().parents[1] / "doc" / "LLM_OUVERTS.base.md"

    @staticmethod
    def _gio(modele, build):
        """Le poids d'un build de la colonne `poids`, converti en Gio."""
        trouve = re.search(rf"{re.escape(build)} ([0-9]+,[0-9]) Go", modele.poids)
        return float(trouve.group(1).replace(",", ".")) * 1e9 / 2**30

    @staticmethod
    def _kio(modele):
        """Le cache bf16 par jeton, premier nombre de `kv_par_jeton`."""
        return float(modele.kv_par_jeton.split()[0].replace(",", "."))

    def _dit(self, modele, champ, fr, en):
        """La prose porte la valeur dans les deux langues."""
        texte = getattr(panorama.MODELES[modele], champ)
        self.assertIn(fr, texte["fr"])
        self.assertIn(en, texte["en"])

    def test_le_budget_est_celui_du_guide(self):
        if not self.GUIDE.exists():
            self.skipTest("le guide n'est pas encore écrit")
        texte = self.GUIDE.read_text(encoding="utf-8")
        self.assertIn(f"budgets **{self.BUDGET_GIO} GiB**", texte)
        self.assertIn(f"budgète **{self.BUDGET_GIO} Gio**", texte)

    def test_apertus_70b_en_fp8_garde_sa_marge(self):
        m = panorama.MODELES["apertus-v1.5-70b"]
        cache = self._kio(m) / 2 * 262_144 / 2**20
        marge = self.BUDGET_GIO - self._gio(m, "W4A16") - cache
        self._dit(m.cle, "forces", f"{marge:.0f} Gio de marge", f"{marge:.0f} GiB to")
        lent = self.BANDE_GO_S / float(
            m.poids.split("FP8 ")[1].split()[0].replace(",", ".")
        )
        vite = self.BANDE_GO_S / 43.0
        self._dit(
            m.cle,
            "faiblesses",
            f"{lent:.1f} et {vite:.1f}".replace(".", ","),
            f"{lent:.1f} and {vite:.1f}",
        )

    def test_minimax_ne_loge_que_ce_qui_reste(self):
        m = panorama.MODELES["minimax-m2.7"]
        reste = self.BUDGET_GIO - self._gio(m, "UD-IQ4_XS")
        jetons = reste * 2**20 / self._kio(m)
        self._dit(m.cle, "faiblesses", f"{reste:.0f} Gio", f"{reste:.0f} GiB")
        self._dit(
            m.cle,
            "faiblesses",
            f"{jetons / 1000:.0f} K jetons",
            f"{jetons / 1000:.0f} K tokens",
        )

    def test_glm_flash_en_3_bits_ne_loge_qu_une_part(self):
        m = panorama.MODELES["glm-5.3-flash"]
        reste = self.BUDGET_GIO - self._gio(m, "IQ3_XXS")
        jetons = reste * 2**20 / self._kio(m)
        self._dit(
            m.cle,
            "note",
            f"{reste:.1f} Gio".replace(".", ","),
            f"{reste:.1f} GiB",
        )
        self._dit(
            m.cle,
            "note",
            f"{5 * round(jetons / 5000)} K",
            f"{5 * round(jetons / 5000)} K",
        )

    def test_un_million_vaut_la_fenetre_declaree(self):
        """Cache bf16 à 1 048 576 jetons, plus les poids du build cité."""
        cas = [
            ("nemotron-3.5-super-vl-120b-a12b", "NVFP4", "forces"),
            ("nemotron-3.5-lightning-30b-a3b", "NVFP4", "forces"),
            ("qwen3.8-flash-next", "IQ4_XS", "note"),
        ]
        for cle, build, champ in cas:
            m = panorama.MODELES[cle]
            total = self._gio(m, build) + self._kio(m)
            with self.subTest(modele=cle):
                self._dit(
                    cle,
                    champ,
                    f"{total:.1f} Gio".replace(".", ","),
                    f"{total:.1f} GiB",
                )


class LaDocumentationNeDerivePas(unittest.TestCase):
    """Les tableaux du guide sont RÉGÉNÉRÉS, jamais recopiés.

    Un tableau de chiffres recopié à la main s'écarte de la table qui fait
    autorité, et c'est dans une documentation que l'écart se voit le moins :
    personne ne relit une colonne de gigaoctets pour vérifier qu'elle dit
    encore vrai. Ce test régénère et compare.
    """

    GUIDE = Path(__file__).resolve().parents[1] / "doc" / "LLM_OUVERTS.base.md"

    def _entre_marqueurs(self, texte, nom):
        ouvre, ferme = f"<!-- {nom} -->", f"<!-- /{nom} -->"
        self.assertIn(ouvre, texte, f"marqueur {nom} absent du guide")
        self.assertIn(ferme, texte, f"marqueur /{nom} absent du guide")
        debut = texte.index(ouvre) + len(ouvre)
        return texte[debut : texte.index(ferme)].strip()

    def test_les_quatre_tableaux_sont_ceux_du_module(self):
        if not self.GUIDE.exists():
            self.skipTest("le guide n'est pas encore écrit")
        texte = self.GUIDE.read_text(encoding="utf-8")
        attendus = {
            "PANORAMA:moteurs:fr": panorama.markdown(
                panorama.MOTEURS.values(), panorama.COLONNES_MOTEUR, "fr"
            ),
            "PANORAMA:moteurs:en": panorama.markdown(
                panorama.MOTEURS.values(), panorama.COLONNES_MOTEUR, "en"
            ),
            "PANORAMA:modeles:fr": panorama.markdown(
                panorama.MODELES.values(), panorama.COLONNES_MODELE, "fr"
            ),
            "PANORAMA:modeles:en": panorama.markdown(
                panorama.MODELES.values(), panorama.COLONNES_MODELE, "en"
            ),
        }
        for nom, attendu in attendus.items():
            with self.subTest(tableau=nom):
                self.assertEqual(
                    attendu,
                    self._entre_marqueurs(texte, nom),
                    f"{nom} a dérivé : régénérer depuis panorama.markdown()",
                )

    def test_le_guide_porte_la_date_du_releve(self):
        """Un lecteur doit pouvoir juger l'âge sans lancer le CLI."""
        if not self.GUIDE.exists():
            self.skipTest("le guide n'est pas encore écrit")
        texte = self.GUIDE.read_text(encoding="utf-8")
        self.assertIn(panorama.DATE_RELEVE.isoformat(), texte)


if __name__ == "__main__":
    unittest.main()
