#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""L'installateur Apertus : l'ordre des étapes, et ce que l'état garde.

Ces tests tiennent quatre choses qu'aucune exécution ne dirait tout haut.

**L'ordre.** La vérification de version précède le téléchargement. Un moteur
antérieur à l'activation xIELU accepte le fichier puis produit du charabia :
placer le contrôle après « tirer » coûte plusieurs gigaoctets pour apprendre
un numéro de version. Rien dans le code ne rend cet ordre obligatoire, et
une étape déplacée reste verte partout ailleurs.

**Le texte des commandes.** Les deux modules sont purs : ils rendent des
chaînes que l'appelant lance. Une chaîne mal citée ne se voit qu'à
l'exécution, sur la machine de quelqu'un d'autre, au milieu d'une
installation — `bash -n` la voit ici, sans hôte ni réseau.

**La séparation des deux dictionnaires d'état.** `cibles` se remet à neuf à
chaque tentative, `echecs` ne fait que croître. Les fondre rendrait l'écran
de reprise vide au moment précis où il sert.

**Ce qui ne doit paraître nulle part.** Aucune adresse, aucun courriel,
aucun chemin de compte dans les deux modules : ils suivent le dépôt en amont
et deviennent publics avec lui.

Aucun fichier réel n'est écrit : les tests d'état déplacent le répertoire
personnel vers un répertoire temporaire, et vérifient que la racine du dépôt
n'a rien gagné. Les hôtes cités sont INVENTÉS — le TLD « .invalid » est
réservé à cet usage et ne peut désigner aucune machine.
"""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..")))

from script.todo.assistant import apertus, apertus_state  # noqa: E402

RACINE = Path(__file__).resolve().parents[1]

# Un hôte qui n'existe pas, et ne peut pas exister.
HOTE = "atelier-nord.invalid"

CIBLE_LOCALE = {"kind": "local", "destination": ""}
CIBLE_SSH = {"kind": "ssh", "destination": HOTE}

# L'ordre attendu, écrit une seule fois. Les deux tests d'ordre le lisent :
# l'un vérifie la liste entière, l'autre la seule contrainte qui compte. Un
# moteur qui ne passe pas par sudo n'a pas l'étape « sudo ».
ORDRE = [
    "atteindre",
    "sudo",
    "place",
    "paquet",
    "version",
    "service",
    "tirer",
    "ecouter",
    "repondre",
]


def motif_d_arret(commande):
    """Le motif que « pkill -f -- » reçoit dans une étape d'arrêt."""
    script = shlex.split(commande)[-1]
    mots = shlex.split(script.replace(";", " ; "))
    return mots[mots.index("--") + 1]


def etape_de(liste, cle):
    """L'étape `cle` d'une liste, quel que soit son rang."""
    (etape,) = [e for e in liste if e.cle == cle]
    return etape


def toutes_les_commandes():
    """Chaque chaîne de shell que les deux générateurs savent produire.

    Rend un ensemble : les quatre moteurs partagent des étapes identiques,
    et `bash -n` sur un doublon ne prouve rien de plus.
    """
    vues = {apertus.pose_cle()}
    for moteur in apertus.MOTEURS:
        for cle in (False, True):
            vues.add(apertus.sonde_modeles(moteur, 8000, cle))
        for modele in apertus.MODELES:
            for cible in (CIBLE_LOCALE, CIBLE_SSH):
                liste = []
                for ecoute in (apertus.ECOUTE_LOCALE, apertus.ECOUTE_RESEAU):
                    for cle in (False, True):
                        liste += apertus.etapes(
                            moteur, modele, cible, ecoute=ecoute, cle=cle
                        )
                for lance in (False, True):
                    for cle in (False, True):
                        liste += apertus.desinstaller(
                            moteur, modele, cible, service_lance=lance, cle=cle
                        )
                for etape in liste:
                    vues.add(etape.commande)
                    if etape.deja_fait:
                        vues.add(etape.deja_fait)
    return vues


class LOrdreDesEtapes(unittest.TestCase):
    def test_un_moteur_sans_plateforme_rend_les_etapes_connues(self):
        """Mêmes clés, même ordre : la clé sert de reprise, donc un moteur
        qui en saute une rendrait une progression illisible. Seul le
        contrôle de sudo dépend du moteur."""
        for moteur, spec in apertus.MOTEURS.items():
            if spec.plateforme:
                continue
            with self.subTest(moteur=moteur):
                liste = apertus.etapes(moteur, apertus.MODELE_DEFAUT, CIBLE_LOCALE)
                attendu = [c for c in ORDRE if spec.sudo or c != "sudo"]
                self.assertEqual(attendu, [e.cle for e in liste])

    def test_seul_un_moteur_qui_passe_par_sudo_le_controle(self):
        """llama.cpp, vLLM et MLX s'installent et servent sous le compte :
        un sudo qui réclame un mot de passe, comme sur un Mac ordinaire, ne
        doit pas les arrêter à la deuxième étape. Ollama et LocalAI passent
        par sudo, et le contrôle les arrête avant toute installation."""
        avec = {
            moteur
            for moteur in apertus.MOTEURS
            if "sudo" in [e.cle for e in apertus.etapes(moteur, "8b-q4", CIBLE_LOCALE)]
        }
        self.assertEqual({"ollama", "localai"}, avec)
        for moteur in set(apertus.MOTEURS) - avec:
            with self.subTest(moteur=moteur):
                for e in apertus.etapes(moteur, "8b-q4", CIBLE_LOCALE):
                    self.assertNotIn("sudo", e.commande + e.deja_fait, e.cle)

    def test_un_moteur_lie_a_une_plateforme_la_verifie_en_deuxieme(self):
        """La garde passe AVANT la place disque et avant l'installation.

        Mesurer un disque ou compiler une roue pour un moteur qui n'existe
        pas sur ce noyau est du travail perdu, et le diagnostic arriverait
        après. Elle suit « atteindre » parce qu'il faut d'abord joindre la
        cible pour lui demander son noyau.
        """
        for moteur, spec in apertus.MOTEURS.items():
            if not spec.plateforme:
                continue
            with self.subTest(moteur=moteur):
                cles = [
                    e.cle
                    for e in apertus.etapes(moteur, apertus.MODELE_DEFAUT, CIBLE_LOCALE)
                ]
                self.assertEqual("plateforme", cles[1], cles)
                self.assertLess(cles.index("plateforme"), cles.index("place"), cles)
                self.assertLess(cles.index("plateforme"), cles.index("paquet"), cles)

    def test_le_modele_precede_le_service_quand_le_moteur_l_exige(self):
        """L'ordre n'est pas une préférence.

        Un moteur qui charge un chemin au démarrage exige que ce chemin
        EXISTE : à l'envers, le service échouerait sur un répertoire absent et
        la conversion suivrait un serveur déjà mort. La conversion devient
        alors critique, un service lancé sur rien n'apprenant rien.
        """
        for moteur, spec in apertus.MOTEURS.items():
            with self.subTest(moteur=moteur):
                liste = apertus.etapes(moteur, apertus.MODELE_DEFAUT, CIBLE_LOCALE)
                cles = [e.cle for e in liste]
                par_cle = {e.cle: e for e in liste}
                if spec.modele_avant_service:
                    self.assertLess(cles.index("tirer"), cles.index("service"), cles)
                    self.assertTrue(par_cle["tirer"].critique)
                else:
                    self.assertLess(cles.index("service"), cles.index("tirer"), cles)

    def test_la_version_se_verifie_avant_le_telechargement(self):
        """L'invariant qui porte tout le reste.

        Un moteur antérieur à l'activation xIELU charge mal le modèle, ou pas
        du tout. Le contrôle placé après « tirer » ferait payer cinq
        gigaoctets de téléchargement pour apprendre un numéro de version que
        « version » lit en une seconde. L'échec doit être tôt et gratuit.
        """
        for moteur in apertus.MOTEURS:
            for modele in apertus.MODELES:
                with self.subTest(moteur=moteur, modele=modele):
                    cles = [e.cle for e in apertus.etapes(moteur, modele, CIBLE_LOCALE)]
                    self.assertLess(
                        cles.index("version"),
                        cles.index("tirer"),
                        "la version doit se vérifier avant de télécharger",
                    )

    def test_le_choix_de_modele_ne_deplace_aucune_etape(self):
        """L'ordre dépend du MOTEUR et de lui seul.

        Un ordre qui varierait avec le modèle rendrait la reprise fausse : le
        rang enregistré désignerait une autre étape après un changement de
        modèle sur la même cible.
        """
        for moteur in apertus.MOTEURS:
            attendu = [
                e.cle
                for e in apertus.etapes(moteur, apertus.MODELE_DEFAUT, CIBLE_LOCALE)
            ]
            for modele in apertus.MODELES:
                with self.subTest(moteur=moteur, modele=modele):
                    liste = apertus.etapes(moteur, modele, CIBLE_LOCALE)
                    self.assertEqual(attendu, [e.cle for e in liste])

    def test_le_service_est_la_seule_etape_non_critique(self):
        """Un hôte sans systemd sert quand même le modèle : c'est « ecouter »
        qui tranche, et un arrêt sur « service » y serait un faux négatif."""
        for moteur in apertus.MOTEURS:
            with self.subTest(moteur=moteur):
                souples = [
                    e.cle
                    for e in apertus.etapes(moteur, apertus.MODELE_DEFAUT, CIBLE_LOCALE)
                    if not e.critique
                ]
                self.assertEqual(["service"], souples)

    def test_la_desinstallation_ne_fait_que_ce_qu_elle_peut_defaire(self):
        """Sous Ollama, le modèle ne part que si l'installation l'a tiré, et
        le démon ne s'arrête que si elle l'a lancé ; « ollama rm » parlant
        au démon, le retrait passe avant. Ailleurs, seul notre serveur
        s'arrête : aucune étape « true » ne prétend retirer des poids qui
        restent dans le cache du moteur. Aucune étape n'est critique."""
        cas = [("ollama", False, ["retrait"]), ("ollama", True, ["retrait", "arret"])]
        cas += [
            (m, lance, ["arret"])
            for m in apertus.MOTEURS
            if m != "ollama"
            for lance in (False, True)
        ]
        for moteur, lance, attendu in cas:
            with self.subTest(moteur=moteur, service_lance=lance):
                liste = apertus.desinstaller(
                    moteur,
                    apertus.MODELE_DEFAUT,
                    CIBLE_LOCALE,
                    service_lance=lance,
                    modele_tire=True,
                )
                self.assertEqual(attendu, [e.cle for e in liste])
                self.assertTrue(all(not e.critique for e in liste))
                for e in liste:
                    self.assertNotEqual("true", shlex.split(e.commande)[-1])

    def test_la_reference_notee_fait_foi(self):
        """Notée, elle passe avant le catalogue ; absente, le catalogue,
        sauf sous vLLM pour le 8B, qui servait alors ses poids pleins."""
        self.assertEqual(
            "modele-invente/lance",
            apertus.reference_posee("vllm", "8b-q4", "modele-invente/lance"),
        )
        for modele in ("8b-q4", "8b-q8"):
            with self.subTest(modele=modele):
                self.assertEqual(
                    apertus.MODELES[modele].depot,
                    apertus.reference_posee("vllm", modele, None),
                )
        self.assertEqual(
            apertus.MODELES["mini-1.5b"].reference["vllm"],
            apertus.reference_posee("vllm", "mini-1.5b", ""),
        )
        self.assertEqual(
            apertus.MODELES["8b-q4"].reference["ollama"],
            apertus.reference_posee("ollama", "8b-q4", None),
        )

    def test_la_desinstallation_arrete_le_build_lance_et_non_le_catalogue(self):
        """Un vLLM lancé sur les poids pleins du 8B : le motif de la
        référence notée le reconnaît, celui du catalogue non."""
        lance = (
            "/compte-invente/.venv.vllm/bin/python3"
            " /compte-invente/.venv.vllm/bin/vllm serve"
            " swiss-ai/Apertus-8B-Instruct-2509 --port 8000 --max-model-len 65536"
        )
        ancienne = apertus.reference_posee("vllm", "8b-q4", None)
        for reference, attendu in ((ancienne, True), (None, False)):
            with self.subTest(reference=reference):
                arret = apertus.desinstaller(
                    "vllm", "8b-q4", CIBLE_LOCALE, port=8000, reference=reference
                )[0].commande
                motif = motif_d_arret(arret)
                self.assertEqual(attendu, bool(re.search(motif, lance)), motif)

    def _faux_ollama(self, liste_modeles=None):
        """Un faux démon Ollama dans un bac à sable : `ollama` échoue quand
        le fichier `demon` manque, comme le vrai quand le démon est arrêté,
        et note ses arguments ; `ollama list` imprime `liste_modeles`, et
        « rm » le vide. `sudo systemctl disable --now ollama` et `pkill`
        suppriment le démon. Rend (racine, env)."""
        racine = Path(self.enterContext(tempfile.TemporaryDirectory()))
        demon = racine / "demon"
        journal = racine / "journal"
        modeles = racine / "modeles"
        demon.touch()
        modeles.write_text(liste_modeles or "", encoding="utf-8")
        bin_ = racine / "bin"
        bin_.mkdir()
        arreter = (
            f'[ "$*" = "systemctl disable --now ollama" ] && rm -f {demon}; exit 0'
        )
        faux = {
            "ollama": (
                f'[ -e {demon} ] || {{ echo "could not connect" >&2; exit 1; }}\n'
                f'echo "$*" >> {journal}\n'
                f'[ "$1" = list ] && cat {modeles}\n'
                f'[ "$1" = rm ] && {{ grep -qF "$2" {modeles} || exit 1; : > {modeles}; }}\n'
                "exit 0"
            ),
            "sudo": arreter,
            "pkill": f"rm -f {demon}",
        }
        for nom, corps in faux.items():
            script = bin_ / nom
            script.write_text(f"#!/bin/sh\n{corps}\n", encoding="utf-8")
            script.chmod(0o755)
        env = dict(os.environ, PATH=f"{bin_}:{os.environ.get('PATH', '')}")
        return racine, env

    def _joue(self, liste, env):
        return [
            subprocess.run(
                ["bash", "-c", e.commande], env=env, capture_output=True
            ).returncode
            for e in liste
        ]

    def test_un_modele_ollama_que_l_installation_n_a_pas_tire_reste(self):
        """Un modèle déjà là, dont l'étape de téléchargement s'est sautée,
        appartient à qui l'a posé avant : la désinstallation n'y touche pas,
        et sans démon lancé elle n'a plus rien à faire."""
        for lance, attendu in ((False, []), (True, ["arret"])):
            with self.subTest(service_lance=lance):
                liste = apertus.desinstaller(
                    "ollama", apertus.MODELE_DEFAUT, CIBLE_LOCALE, service_lance=lance
                )
                self.assertEqual(attendu, [e.cle for e in liste])

    def test_seul_le_telechargement_d_ollama_pose_ce_qu_on_retire(self):
        liste = apertus.etapes("ollama", apertus.MODELE_DEFAUT, CIBLE_LOCALE)
        etapes = {e.cle for e in liste}
        for moteur in apertus.MOTEURS:
            for etape in etapes:
                with self.subTest(moteur=moteur, etape=etape):
                    self.assertEqual(
                        (moteur, etape) == ("ollama", "tirer"),
                        apertus.tire_le_modele(moteur, etape),
                    )

    def test_le_plan_ollama_retire_le_modele_et_laisse_le_demon(self):
        """Le démon sert tous les modèles de la machine : sans note d'un
        lancement par l'installation, seul notre modèle part, déchargé puis
        retiré, et le démon continue de tourner."""
        reference = apertus.MODELES[apertus.MODELE_DEFAUT].reference["ollama"]
        racine, env = self._faux_ollama(f"{reference}  5.1 GB\n")
        liste = apertus.desinstaller(
            "ollama", apertus.MODELE_DEFAUT, CIBLE_LOCALE, modele_tire=True
        )
        self.assertEqual([0], self._joue(liste, env))
        appels = (racine / "journal").read_text(encoding="utf-8").split("\n")
        self.assertEqual([f"stop {reference}", f"rm {reference}"], appels[:2])
        self.assertTrue((racine / "demon").exists())

    def test_le_plan_ollama_arrete_le_demon_qu_il_a_lance(self):
        """Lancé par l'installation, le démon s'arrête et perd son démarrage
        automatique, APRÈS le retrait : « ollama rm » parle au démon."""
        reference = apertus.MODELES[apertus.MODELE_DEFAUT].reference["ollama"]
        racine, env = self._faux_ollama(f"{reference}  5.1 GB\n")
        liste = apertus.desinstaller(
            "ollama",
            apertus.MODELE_DEFAUT,
            CIBLE_LOCALE,
            service_lance=True,
            modele_tire=True,
        )
        self.assertEqual([0, 0], self._joue(liste, env))
        self.assertIn(f"rm {reference}", (racine / "journal").read_text())
        self.assertFalse((racine / "demon").exists())

    def test_un_modele_ollama_deja_absent_compte_pour_retire(self):
        """« ollama rm » échoue sur un modèle absent ; le démon qui répond
        sans le lister dit qu'il n'y a plus rien à retirer. Un démon muet ne
        prouve rien, et l'étape échoue."""
        racine, env = self._faux_ollama("modele-invente:latest  1 GB\n")
        liste = apertus.desinstaller(
            "ollama", apertus.MODELE_DEFAUT, CIBLE_LOCALE, modele_tire=True
        )
        self.assertEqual([0], self._joue(liste, env))
        (racine / "demon").unlink()
        self.assertNotEqual([0], self._joue(liste, env))


class LesEtapesQuiAttendent(unittest.TestCase):
    """Les étapes dont la commande ou le test de complétion dépend de ce
    qui est déjà sur la cible."""

    def _etape(self, moteur, cle, modele=apertus.MODELE_DEFAUT):
        return [
            e for e in apertus.etapes(moteur, modele, CIBLE_LOCALE) if e.cle == cle
        ][0]

    def test_la_place_se_saute_quand_le_modele_est_deja_la(self):
        """Une reprise ou une seconde installation exigerait sinon une
        seconde fois la taille de poids déjà sur le disque."""
        for moteur in apertus.MOTEURS:
            with self.subTest(moteur=moteur):
                self.assertEqual(
                    self._etape(moteur, "tirer").deja_fait,
                    self._etape(moteur, "place").deja_fait,
                )
                self.assertTrue(self._etape(moteur, "place").deja_fait)

    def test_mlx_attend_que_son_serveur_reponde(self):
        """Le modèle passe avant le service sous MLX : rien d'autre
        n'attend le chargement, et l'étape d'écoute qui suit échouerait sur
        un serveur qui charge encore."""
        commande = self._etape("mlx", "service").commande
        self.assertIn(f"seq 1 {apertus.ATTENTE_SONDES}", commande)
        self.assertIn(f"sleep {apertus.ATTENTE_DELAI}", commande)

    def test_mlx_voit_mourir_son_serveur(self):
        """Un serveur mort au chargement ne répondra jamais : l'attente sort
        3 sous la marque de la mort, la fin du journal à la suite, au lieu
        de patienter dix minutes."""
        with tempfile.TemporaryDirectory() as racine:
            racine = Path(racine)
            bin_, maison = racine / "bin", racine / "compte-invente"
            bin_.mkdir()
            maison.mkdir()
            for nom in ("sh", "tail", "seq"):
                (bin_ / nom).symlink_to(shutil.which(nom))
            for nom, corps in (
                ("mlx_lm.server", "echo 'architecture inventee refusee'; exit 1"),
                ("nohup", '"$@"'),
                ("curl", "exit 7"),
                ("sleep", "exit 0"),
            ):
                (bin_ / nom).write_text(f"#!/bin/sh\n{corps}\n", encoding="utf-8")
                (bin_ / nom).chmod(0o755)
            fini = subprocess.run(
                ["/bin/sh", "-c", self._etape("mlx", "service").commande],
                env={"HOME": str(maison), "PATH": str(bin_)},
                capture_output=True,
                text=True,
                timeout=30,
            )
        self.assertEqual(3, fini.returncode, fini.stdout + fini.stderr)
        self.assertIn(apertus.MARQUE_MORT, fini.stdout)
        self.assertIn("architecture inventee refusee", fini.stdout)

    def test_mlx_ne_tient_pas_un_telechargement_coupe_pour_fait(self):
        """Le répertoire du cache naît au premier octet : seul un instantané
        complet, sans blob inachevé, fait sauter le téléchargement et la
        place."""
        reference = apertus.MODELES[apertus.MODELE_DEFAUT].reference["mlx"]
        fait = self._etape("mlx", "tirer").deja_fait
        with tempfile.TemporaryDirectory() as racine:
            bin_, maison = Path(racine) / "bin", Path(racine) / "compte-invente"
            bin_.mkdir()
            for nom in ("sh", "ls"):
                (bin_ / nom).symlink_to(shutil.which(nom))
            depot = (
                maison
                / ".cache/huggingface/hub"
                / ("models--" + reference.replace("/", "--"))
            )
            (depot / "blobs").mkdir(parents=True)
            (depot / "snapshots/abc").mkdir(parents=True)
            (depot / "blobs/poids.incomplete").write_text("", encoding="utf-8")
            (depot / "snapshots/abc/config.json").write_text("{}", encoding="utf-8")

            def code():
                return subprocess.run(
                    ["/bin/sh", "-c", fait],
                    env={"HOME": str(maison), "PATH": str(bin_)},
                    capture_output=True,
                ).returncode

            self.assertNotEqual(0, code())
            (depot / "blobs/poids.incomplete").unlink()
            self.assertEqual(0, code())

    def test_localai_part_du_repertoire_personnel(self):
        """LocalAI range ses modèles sous le répertoire courant, qui serait
        sinon la racine du dépôt sur la cible locale."""
        script = shlex.split(self._etape("localai", "service").commande)[-1]
        self.assertTrue(script.startswith('cd "$HOME" || exit 1; '), script)


class LeTexteDesCommandes(unittest.TestCase):
    def test_chaque_commande_parse_sous_bash(self):
        """Une citation ratée ne se voit qu'à l'exécution, sur la machine de
        quelqu'un d'autre. `bash -n` lit sans exécuter : aucun hôte, aucun
        réseau, aucun paquet posé."""
        for commande in sorted(toutes_les_commandes()):
            with self.subTest(commande=commande[:60]):
                fini = subprocess.run(
                    ["bash", "-n"],
                    input=commande,
                    text=True,
                    capture_output=True,
                )
                self.assertEqual(0, fini.returncode, fini.stderr)

    def test_aucune_commande_n_affaiblit_la_confiance_d_hote(self):
        """Forcer `StrictHostKeyChecking=no` accepterait la clé de n'importe
        quelle machine qui répond à l'adresse : l'hôte déclaré dans la
        configuration ssh de l'utilisateur garde la sienne."""
        for commande in toutes_les_commandes():
            self.assertNotIn("StrictHostKeyChecking", commande)
            self.assertNotIn("UserKnownHostsFile", commande)

    def test_toute_url_generee_vise_la_boucle_locale(self):
        """Les sondes interrogent le moteur DEPUIS la cible : une adresse
        autre que la boucle locale sortirait de la machine visée."""
        for commande in toutes_les_commandes():
            for hote in re.findall(r"https?://([^/\s'\"]+)", commande):
                sans_port = hote.split(":")[0]
                if sans_port[0].isdigit():
                    self.assertEqual("127.0.0.1", sans_port, commande)

    def test_le_plan_nomme_chaque_etape_et_sa_commande(self):
        liste = apertus.etapes(
            apertus.MOTEUR_DEFAUT, apertus.MODELE_DEFAUT, CIBLE_LOCALE
        )
        plan = apertus.plan_lisible(liste)
        lignes = plan.split("\n")
        self.assertEqual(len(liste), len(lignes))
        for rang, etape in enumerate(liste, 1):
            self.assertIn(f"{rang}. {etape.cle}", lignes[rang - 1])
            self.assertIn(etape.commande, lignes[rang - 1])


class LEcouteEtLaCle(unittest.TestCase):
    """Où le moteur écoute, et la clé qui le protège : ce que le plan passe
    à chaque moteur."""

    def _service(self, moteur, **kw):
        return etape_de(apertus.etapes(moteur, "8b-q4", CIBLE_LOCALE, **kw), "service")

    def test_chaque_moteur_qui_prend_une_adresse_recoit_la_boucle_locale(self):
        """vLLM et LocalAI écoutent sur toutes les interfaces sans option :
        le défaut du plan est la boucle locale, pour tous."""
        attendu = {
            "vllm": "--host 127.0.0.1",
            "llamacpp": "--host 127.0.0.1",
            "mlx": "--host 127.0.0.1",
            "localai": "--address 127.0.0.1:8080",
        }
        for moteur, option in attendu.items():
            with self.subTest(moteur=moteur):
                self.assertIn(option, self._service(moteur).commande)

    def test_le_reseau_se_demande_moteur_par_moteur(self):
        attendu = {
            "vllm": "--host 0.0.0.0",
            "llamacpp": "--host 0.0.0.0",
            "mlx": "--host 0.0.0.0",
            "localai": "--address 0.0.0.0:8080",
        }
        for moteur, option in attendu.items():
            with self.subTest(moteur=moteur):
                commande = self._service(moteur, ecoute=apertus.ECOUTE_RESEAU).commande
                self.assertIn(option, commande)
                self.assertNotIn(option.replace("0.0.0.0", "127.0.0.1"), commande)

    def test_ollama_garde_l_ecoute_de_son_service(self):
        locale = self._service("ollama").commande
        reseau = self._service("ollama", ecoute=apertus.ECOUTE_RESEAU).commande
        self.assertEqual(locale, reseau)
        self.assertNotIn("0.0.0.0", reseau)

    def test_une_ecoute_illisible_revient_a_la_boucle_locale(self):
        self.assertEqual(apertus.ECOUTE_LOCALE, apertus.ecoute_lue(None))
        self.assertEqual(apertus.ECOUTE_LOCALE, apertus.ecoute_lue("10.0.0.0"))
        self.assertEqual(apertus.ECOUTE_RESEAU, apertus.ecoute_lue("0.0.0.0"))
        commande = self._service("vllm", ecoute="; rm -rf ~").commande
        self.assertIn("--host 127.0.0.1", commande)

    def test_la_cle_se_verifie_juste_avant_le_service(self):
        for moteur in ("vllm", "llamacpp", "localai"):
            with self.subTest(moteur=moteur):
                cles = [
                    e.cle
                    for e in apertus.etapes(moteur, "8b-q4", CIBLE_LOCALE, cle=True)
                ]
                self.assertEqual(cles.index("version") + 1, cles.index("cle"))
                self.assertLess(cles.index("cle"), cles.index("service"))

    def test_un_moteur_sans_cle_ignore_la_demande(self):
        for moteur in ("ollama", "mlx"):
            with self.subTest(moteur=moteur):
                self.assertEqual(
                    apertus.etapes(moteur, "8b-q4", CIBLE_LOCALE),
                    apertus.etapes(moteur, "8b-q4", CIBLE_LOCALE, cle=True),
                )

    def test_chaque_sonde_d_un_moteur_protege_presente_l_entete(self):
        for moteur in ("vllm", "llamacpp", "localai"):
            liste = apertus.etapes(moteur, "8b-q4", CIBLE_LOCALE, cle=True)
            for etape in liste:
                if etape.cle == "paquet":
                    # Les installateurs amont ne reçoivent jamais la clé.
                    self.assertNotIn(apertus.FICHIER_ENTETE, etape.commande)
                    continue
                for commande in (etape.commande, etape.deja_fait):
                    for appel in re.findall(r"curl [^|;&]*127\.0\.0\.1", commande):
                        with self.subTest(moteur=moteur, etape=etape.cle):
                            self.assertIn("-H @", appel)

    def test_la_desinstallation_retire_les_fichiers_de_la_cle(self):
        sans = apertus.desinstaller("vllm", "8b-q4", CIBLE_LOCALE)
        avec = apertus.desinstaller("vllm", "8b-q4", CIBLE_LOCALE, cle=True)
        self.assertEqual(["arret"], [e.cle for e in sans])
        self.assertEqual(["arret", "cle"], [e.cle for e in avec])
        self.assertIn(apertus.FICHIER_ENTETE, avec[-1].commande)

    def test_a_pose_compte_l_etape_de_la_cle(self):
        """Avec la clé, le service est une étape plus loin : le rang noté au
        journal se lit dans SA liste."""
        cles = [e.cle for e in apertus.etapes("vllm", "8b-q4", CIBLE_LOCALE, cle=True)]
        # Toutes les étapes avant la clé sont faites : la clé est atteinte,
        # pas encore le service. Sans clé, ce même rang est le service.
        rang = cles.index("cle")
        etat = {"moteur": "vllm", "modele": "8b-q4", "etape_faite": rang}
        self.assertFalse(apertus.a_pose({**etat, "cle": "Apertus invente"}))
        self.assertTrue(apertus.a_pose(etat))

    def test_la_sonde_distante_lit_le_catalogue(self):
        commande = apertus.sonde_modeles("ollama", 11434)
        self.assertIn("http://127.0.0.1:11434/v1/models", commande)
        self.assertIn("-H @", apertus.sonde_modeles("vllm", 8000, cle=True))
        sortie = json.dumps({"data": [{"id": "a"}, {"id": "b"}, {"id": "a"}]})
        self.assertEqual(["a", "b"], apertus.modeles_lus("bruit\n" + sortie))
        self.assertIsNone(apertus.modeles_lus(""))
        self.assertIsNone(apertus.modeles_lus("<html>"))
        self.assertIsNone(apertus.modeles_lus('{"data": 3}'))


class LEnrobage(unittest.TestCase):
    def test_une_cible_locale_recoit_la_commande_telle_quelle(self):
        self.assertEqual("echo 'a b'", apertus.enrobe(CIBLE_LOCALE, "echo 'a b'"))

    def test_une_cible_distante_cite_la_destination_et_la_commande(self):
        """`shlex.split` de la sortie rend les deux morceaux intacts : c'est
        la preuve que la citation tient, et non un simple test d'inclusion."""
        enrobe = apertus.enrobe(CIBLE_SSH, "echo 'a b'")
        morceaux = shlex.split(enrobe)
        self.assertEqual("ssh", morceaux[0])
        self.assertEqual(HOTE, morceaux[-2])
        self.assertEqual("echo 'a b'", morceaux[-1])

    def test_une_cible_distante_ne_peut_pas_attendre_un_mot_de_passe(self):
        """Sans `BatchMode=yes`, une invite de mot de passe sous un ssh non
        interactif attend sans rien afficher, et le menu paraît figé."""
        enrobe = apertus.enrobe(CIBLE_SSH, "true")
        self.assertIn("-o BatchMode=yes", enrobe)
        self.assertIn("-o ConnectTimeout=", enrobe)

    def test_l_enrobage_atteint_les_deux_commandes_de_l_etape(self):
        """Le test de complétion se lance sur la MÊME machine que l'étape :
        oublié, il interrogerait l'hôte d'où part l'installation."""
        for etape in apertus.etapes(
            apertus.MOTEUR_DEFAUT, apertus.MODELE_DEFAUT, CIBLE_SSH
        ):
            self.assertTrue(etape.commande.startswith("ssh -o BatchMode=yes"))
            if etape.deja_fait:
                self.assertTrue(etape.deja_fait.startswith("ssh -o BatchMode=yes"))


class LeContexteDeReprise(unittest.TestCase):
    def _liste(self):
        return apertus.etapes(
            apertus.MOTEUR_DEFAUT, apertus.MODELE_DEFAUT, CIBLE_LOCALE
        )

    def test_il_ne_touche_aucun_fichier(self):
        """L'écran texte et l'écran plein rendent TOUS DEUX ce dictionnaire.
        Une lecture ici en ferait deux sources, qui divergeraient le jour où
        l'une lirait un fichier que l'autre vient d'écrire."""
        with patch("builtins.open") as ouvre:
            apertus.contexte_reprise({"etape_faite": 3}, self._liste())
        ouvre.assert_not_called()

    def test_un_etat_arrete_a_quatre_sur_neuf_se_reprend_a_cinq(self):
        etat = {
            "cible": HOTE,
            "moteur": "ollama",
            "modele": "8b-q4",
            "etape_faite": 4,
            "etape_echouee": "version",
            "code": 1,
            "erreur": "version trop ancienne",
            "tentatives": 2,
            "secondes": 192,
        }
        vue = apertus.contexte_reprise(etat, self._liste())
        self.assertEqual(4, vue["faites"])
        self.assertEqual(9, vue["total"])
        self.assertEqual(5, vue["reprise_a"])
        self.assertEqual(2, vue["tentatives"])
        self.assertEqual(192, vue["secondes"])
        self.assertEqual(1, vue["code"])
        icones = [e["icone"] for e in vue["etapes"]]
        self.assertEqual(["✅"] * 4, icones[:4])
        self.assertEqual("⛔", icones[4])
        self.assertEqual(["⬜"] * 4, icones[5:])
        self.assertEqual("version", vue["etapes"][4]["cle"])

    def test_un_etat_vierge_reprend_a_la_premiere_etape(self):
        vue = apertus.contexte_reprise({}, self._liste())
        self.assertEqual(0, vue["faites"])
        self.assertEqual(1, vue["reprise_a"])
        self.assertEqual(["⬜"] * 9, [e["icone"] for e in vue["etapes"]])
        self.assertEqual("", vue["erreur"])

    def test_un_etat_complet_ne_depasse_pas_le_dernier_rang(self):
        """Neuf étapes faites sur neuf : « reprendre à la dixième » n'existe
        pas, et un rang hors liste ferait lever l'affichage."""
        vue = apertus.contexte_reprise({"etape_faite": 9}, self._liste())
        self.assertEqual(9, vue["reprise_a"])

    def test_les_rangs_commencent_a_un_et_se_suivent(self):
        vue = apertus.contexte_reprise({"etape_faite": 2}, self._liste())
        self.assertEqual(list(range(1, 10)), [e["rang"] for e in vue["etapes"]])


class LesVersions(unittest.TestCase):
    def test_ollama_refuse_ce_qui_precede_l_activation(self):
        """0.12.5 ne connaît pas xIELU, 0.12.6 oui, et aucune note de version
        ne le dit : seul le numéro tranche."""
        self.assertFalse(
            apertus.version_suffisante("ollama", "ollama version is 0.12.3")
        )
        self.assertTrue(
            apertus.version_suffisante("ollama", "ollama version is 0.12.6")
        )
        self.assertTrue(
            apertus.version_suffisante("ollama", "ollama version is 0.13.0")
        )

    def test_llamacpp_se_compare_par_numero_de_construction(self):
        """« b6671 » n'est pas un numéro sémantique : la comparaison porte
        sur l'entier, sinon « b670 » passerait pour plus récent."""
        self.assertFalse(apertus.version_suffisante("llamacpp", "b6670"))
        self.assertTrue(apertus.version_suffisante("llamacpp", "b6671"))
        self.assertTrue(apertus.version_suffisante("llamacpp", "version: 7000 (b7000)"))
        self.assertFalse(apertus.version_suffisante("llamacpp", "b5882"))

    def test_une_sortie_muette_ne_passe_pas_pour_suffisante(self):
        """Un binaire absent rend une chaîne vide, et l'absence de numéro ne
        prouve rien : la seule réponse sûre est le refus."""
        for moteur in apertus.MOTEURS:
            with self.subTest(moteur=moteur):
                self.assertFalse(apertus.version_suffisante(moteur, ""))
                self.assertFalse(
                    apertus.version_suffisante(moteur, "command not found")
                )

    def test_llamacpp_lit_la_sortie_de_llama_server(self):
        """« llama-server --version » imprime « version: N (empreinte) »
        puis « built with ». Le « b » d'une empreinte hexadécimale ou de
        « built » n'est pas un numéro de construction."""
        suite = "\nbuilt with cc (GCC) 15.2.1 for x86_64-pc-linux-gnu"
        for sortie, attendu in (
            ("version: 7000 (8a8c4ce0)" + suite, True),
            ("version: 7000 (1b2c3d4e)" + suite, True),
            ("version: 6000 (b7000ab1)" + suite, False),
            ("build 10909", True),
            ("b6670", False),
            ("built with cc for x86_64", False),
        ):
            with self.subTest(sortie=sortie[:24]):
                self.assertEqual(
                    attendu, apertus.version_suffisante("llamacpp", sortie)
                )

    def test_le_controle_de_version_de_llamacpp_lit_llama_server(self):
        """Le contrôle tel que le plan le lance, contre un faux
        `llama-server` qui imprime ce que le vrai imprime ; aucun `llama`
        sur le chemin, comme avec un paquet de distribution."""
        racine = Path(self.enterContext(tempfile.TemporaryDirectory()))
        bin_ = racine / "bin"
        bin_.mkdir()
        for nom in ("sh", "grep", "head", "sort"):
            (bin_ / nom).symlink_to(shutil.which(nom))
        faux = bin_ / "llama-server"
        suite = "built with cc (GCC) 15.2.1 for x86_64-pc-linux-gnu"
        for empreinte, numero, code in (
            ("8a8c4ce0", 7000, 0),
            ("1b2c3d4e", 7000, 0),
            ("1b2c3d4e", 6000, 1),
        ):
            with self.subTest(empreinte=empreinte, numero=numero):
                faux.write_text(
                    f"#!/bin/sh\necho 'version: {numero} ({empreinte})'\n"
                    f"echo '{suite}'\n",
                    encoding="utf-8",
                )
                faux.chmod(0o755)
                fini = subprocess.run(
                    ["/bin/sh", "-c", apertus.MOTEURS["llamacpp"].version_test],
                    env={"HOME": str(racine), "PATH": str(bin_)},
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(code, fini.returncode, fini.stdout + fini.stderr)
                self.assertEqual(f"b{numero}", fini.stdout.strip())

    def test_sans_llama_le_controle_n_imprime_aucune_version(self):
        """Aucun binaire llama.cpp sur le chemin : le contrôle n'imprime
        rien et échoue. Un « b » seul ferait dire au diagnostic une version
        trop ancienne là où le binaire manque."""
        racine = Path(self.enterContext(tempfile.TemporaryDirectory()))
        bin_ = racine / "bin"
        bin_.mkdir()
        for nom in ("sh", "grep", "head", "sort", "printf"):
            if shutil.which(nom):
                (bin_ / nom).symlink_to(shutil.which(nom))
        fini = subprocess.run(
            ["/bin/sh", "-c", apertus.MOTEURS["llamacpp"].version_test],
            env={"HOME": str(racine), "PATH": str(bin_)},
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertNotEqual(0, fini.returncode)
        self.assertEqual("", fini.stdout.strip())

    def test_chaque_moteur_atteint_son_propre_minimum(self):
        for cle, moteur in apertus.MOTEURS.items():
            with self.subTest(moteur=cle):
                self.assertTrue(apertus.version_suffisante(cle, moteur.version_min))


class LesCommandesDuCompte(unittest.TestCase):
    def test_chaque_recherche_de_processus_par_motif_se_borne_au_compte(self):
        """Un « pgrep -f » ou un « pkill -f » sans « -u » prend pour le
        nôtre le serveur d'un autre utilisateur : la sonde le reprendrait,
        le service le croirait en train de charger, l'arrêt le viserait."""
        vus = 0
        for commande in toutes_les_commandes():
            for trouve in re.finditer(r"\bp(?:grep|kill) ([^;|&]*?)-f\b", commande):
                vus += 1
                self.assertIn('-u "$(id -u)"', trouve.group(1), commande)
        self.assertGreater(vus, 0)


class LeCatalogue(unittest.TestCase):
    def test_la_reference_ollama_n_est_jamais_le_nu_apertus(self):
        """`ollama pull apertus` n'existe pas : Apertus n'est pas dans la
        bibliothèque officielle, et l'étiquette nue rendrait un 404 chez
        chaque utilisateur. Le pont HuggingFace est obligatoire."""
        for cle, modele in apertus.MODELES.items():
            with self.subTest(modele=cle):
                reference = modele.reference["ollama"]
                self.assertNotEqual("apertus", reference)
                self.assertTrue(reference.startswith("hf.co/"), reference)
        for commande in toutes_les_commandes():
            self.assertNotIn("ollama pull apertus", commande)
            self.assertNotIn("local-ai run apertus", commande)

    def test_chaque_moteur_a_sa_forme_de_reference(self):
        """Les quatre veulent quatre formes incompatibles pour les mêmes
        poids : une clé manquante lèverait au moment de l'installation."""
        for cle, modele in apertus.MODELES.items():
            with self.subTest(modele=cle):
                self.assertEqual(sorted(apertus.MOTEURS), sorted(modele.reference))

    def test_les_depots_vises_sont_ceux_de_l_editeur(self):
        self.assertEqual(
            {
                "swiss-ai/Apertus-8B-Instruct-2509",
                "swiss-ai/Apertus-70B-Instruct-2509",
                "swiss-ai/Apertus-v1.1-1.5B-Instruct",
                "swiss-ai/Apertus-v1.1-0.5B-Instruct",
            },
            {m.depot for m in apertus.MODELES.values()},
        )
        self.assertEqual(
            "swiss-ai/Apertus-8B-Instruct-2509",
            apertus.MODELES[apertus.MODELE_DEFAUT].depot,
        )

    def test_aucune_variante_ne_vise_la_famille_1_5(self):
        """Elle porte une autre architecture, exige un fork épinglé de la
        bibliothèque de transformeurs et un compte pour être téléchargée :
        sur une machine distante, l'échec serait un 401 inattendu."""
        source = Path(apertus.__file__).read_text(encoding="utf-8")
        self.assertNotIn("v1.5", source)
        for modele in apertus.MODELES.values():
            self.assertNotIn("v1.5", modele.depot)
            for reference in modele.reference.values():
                self.assertNotIn("v1.5", reference)

    def test_le_contexte_demande_reste_sous_le_plafond(self):
        """Le cache clé-valeur d'un 8B coûte 128 Kio par jeton : accepter les
        65 536 jetons du modèle réserverait 8 Gio par-dessus les poids."""
        for cle, modele in apertus.MODELES.items():
            with self.subTest(modele=cle):
                utile = apertus.contexte_utile(modele)
                self.assertLessEqual(utile, apertus.CONTEXTE_PLAFOND)
                self.assertLessEqual(utile, modele.contexte)
        self.assertEqual(4096, apertus.contexte_utile(apertus.MODELES["mini-1.5b"]))

    def test_la_place_exigee_depasse_la_taille_du_modele(self):
        for cle, modele in apertus.MODELES.items():
            with self.subTest(modele=cle):
                self.assertGreater(apertus.place_requise(modele), modele.taille)

    def test_vllm_sert_une_vraie_quantification_du_8b(self):
        """Sous vLLM, Q4 et Q8 désignent deux builds quantifiés distincts, et
        aucun n'est le dépôt en poids pleins."""
        q4 = apertus.MODELES["8b-q4"].reference["vllm"]
        q8 = apertus.MODELES["8b-q8"].reference["vllm"]
        self.assertNotEqual(q4, q8)
        for reference in (q4, q8):
            self.assertNotEqual(apertus.MODELES["8b-q4"].depot, reference)
            self.assertIn("Apertus-8B-Instruct-2509-", reference)
        refs = [m.reference["vllm"] for m in apertus.MODELES.values()]
        self.assertEqual(len(refs), len(set(refs)))

    def test_les_reserves_du_build_vllm_suivent_sa_reference(self):
        """Un build vLLM publié ni par l'éditeur ni par Red Hat est marqué
        communautaire ; un build NVFP4 exige les GPU Blackwell, seuls à
        calculer ses activations en FP4, un build FP8 les GPU Ada ou
        Hopper."""
        for cle, modele in apertus.MODELES.items():
            reference = modele.reference["vllm"]
            with self.subTest(modele=cle):
                self.assertEqual(
                    not reference.startswith(("swiss-ai/", "RedHatAI/")),
                    modele.vllm_communautaire,
                )
                attendu = ""
                if "NVFP4" in reference:
                    attendu = "Blackwell"
                elif "FP8" in reference:
                    attendu = "Ada/Hopper"
                self.assertEqual(attendu, modele.vllm_gpu)
                for generation in filter(None, modele.vllm_gpu.split("/")):
                    self.assertIn(generation, apertus.GPU_NVIDIA)
        self.assertTrue(apertus.MODELES["8b-q4"].vllm_communautaire)

    def test_la_phrase_du_gpu_suit_l_ordre_des_generations(self):
        """« sur » la plus récente génération connue, « à partir » d'une
        génération que d'autres suivent : l'ordre de `GPU_NVIDIA` en
        décide, sans cas propre à une clé."""
        modeles = apertus.MODELES
        self.assertFalse(modeles["8b-q4"].vllm_gpu_suivants)
        self.assertTrue(modeles["8b-q8"].vllm_gpu_suivants)
        self.assertFalse(modeles["70b-q4"].vllm_gpu_suivants)
        plus_recente = replace(modeles["8b-q8"], vllm_gpu="Ampere")
        self.assertTrue(plus_recente.vllm_gpu_suivants)
        with patch.object(apertus, "GPU_NVIDIA", apertus.GPU_NVIDIA + ("Rubin",)):
            self.assertTrue(modeles["8b-q4"].vllm_gpu_suivants)

    def test_le_nom_affiche_porte_le_schema_du_build_du_moteur(self):
        """Sous vLLM et MLX le nom dit le build que ce moteur tire, et non
        le GGUF des trois autres."""
        attendus = {
            "8b-q4": ("Q4_K_M", "NVFP4", "MLX INT4"),
            "8b-q8": ("Q8_0", "FP8", "MLX INT8"),
            "mini-1.5b": ("d, Q4_K_M", "d, BF16", "d, MLX INT4"),
            "mini-0.5b": ("d, Q4_K_M", "d, BF16", "d, MLX INT4"),
            "70b-q4": ("Q4_K_M", "INT4 W4A16", "MLX INT4"),
        }
        self.assertEqual(set(attendus), set(apertus.MODELES))
        self.assertEqual(
            {"ollama", "llamacpp", "localai", "vllm", "mlx"}, set(apertus.MOTEURS)
        )
        for cle, (gguf, vllm, mlx) in attendus.items():
            modele = apertus.MODELES[cle]
            with self.subTest(modele=cle):
                self.assertEqual(f"{modele.nom} ({gguf})", modele.nom_pour("", "d"))
                for moteur in ("ollama", "llamacpp", "localai"):
                    self.assertTrue(
                        modele.reference[moteur].endswith(f"{modele.schema}.gguf")
                        or modele.reference[moteur].endswith(f":{modele.schema}")
                    )
                    self.assertEqual(
                        modele.nom_pour("", "d"), modele.nom_pour(moteur, "d")
                    )
                self.assertEqual(f"{modele.nom} ({vllm})", modele.nom_pour("vllm", "d"))
                self.assertEqual(f"{modele.nom} ({mlx})", modele.nom_pour("mlx", "d"))
        self.assertEqual(
            "Apertus Mini 0.5B Instruct (distillé, Q4_K_M)",
            apertus.MODELES["mini-0.5b"].nom_pour(),
        )
        nu = replace(apertus.MODELES["8b-q4"], schema="", schemas={})
        self.assertEqual(nu.nom, nu.nom_pour("vllm"))

    def test_la_place_exigee_sous_vllm_suit_ce_que_vllm_tire(self):
        """vLLM tire des safetensors, pas le GGUF : 5 Go annoncés pour un
        build qui en pèse 6, ou 1,2 pour des poids qui en pèsent 3, et
        l'échec arrive en plein téléchargement."""
        for cle, modele in apertus.MODELES.items():
            with self.subTest(modele=cle):
                self.assertGreater(modele.taille_vllm, 0)
                self.assertEqual(
                    modele.taille_vllm + apertus.MARGE_DISQUE,
                    apertus.place_requise(modele, "vllm"),
                )
                self.assertEqual(
                    modele.taille + apertus.MARGE_DISQUE,
                    apertus.place_requise(modele, "ollama"),
                )
                # La commande compare des Kio, arrondis au-dessus.
                place = etape_de(apertus.etapes("vllm", cle, CIBLE_LOCALE), "place")
                kio = -(-apertus.place_requise(modele, "vllm") // 1024)
                self.assertIn(f"-ge {kio}'", place.commande)

    def test_les_quatre_moteurs_sont_sous_licence_libre(self):
        for cle, moteur in apertus.MOTEURS.items():
            with self.subTest(moteur=cle):
                self.assertIn(moteur.licence, ("MIT", "Apache-2.0"))
                self.assertTrue(moteur.chemin.startswith("/"))
                self.assertGreater(moteur.port, 0)


class RienDIdentifiant(unittest.TestCase):
    """Les deux modules suivent le dépôt en amont, et deviennent publics."""

    ADRESSE = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
    COURRIEL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
    COMPTE = re.compile(r"/home/[^/\s\"']+/")

    def _sources(self):
        for module in (apertus, apertus_state):
            yield module.__name__, Path(module.__file__).read_text(encoding="utf-8")

    def test_la_seule_adresse_est_la_boucle_locale(self):
        """La boucle locale, et le joker qui désigne toutes les interfaces
        de la cible : ni l'un ni l'autre ne nomme une machine."""
        for nom, source in self._sources():
            with self.subTest(module=nom):
                trouvees = set(self.ADRESSE.findall(source))
                self.assertLessEqual(trouvees, {"127.0.0.1", "0.0.0.0"}, trouvees)

    def test_aucun_courriel_ni_chemin_de_compte(self):
        for nom, source in self._sources():
            with self.subTest(module=nom):
                self.assertEqual([], self.COURRIEL.findall(source))
                self.assertEqual([], self.COMPTE.findall(source))

    def test_aucune_commande_generee_ne_nomme_un_compte(self):
        """Les commandes passent par `$HOME`, que la cible étend elle-même :
        un chemin de compte écrit ici viendrait de la machine d'ici."""
        for commande in toutes_les_commandes():
            self.assertEqual([], self.COMPTE.findall(commande), commande)


class UnEtatHorsDuDepot(unittest.TestCase):
    """L'état vit dans le répertoire personnel, jamais dans l'arbre du dépôt.

    Le répertoire personnel est déplacé vers un répertoire temporaire pour la
    durée de chaque test, et la racine du dépôt est relevée avant et après :
    une progression nomme sa machine, et un fichier né sous le dépôt partirait
    avec le prochain commit.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._racine_avant = sorted(os.listdir(RACINE))
        self._patches = [
            patch.dict(os.environ, {"HOME": self._tmp.name}),
            patch.object(Path, "home", staticmethod(lambda: Path(self._tmp.name))),
        ]
        for morceau in self._patches:
            morceau.start()
        self.addCleanup(self._fin)

    def _fin(self):
        for morceau in reversed(self._patches):
            morceau.stop()
        self.assertEqual(self._racine_avant, sorted(os.listdir(RACINE)))
        self._tmp.cleanup()

    def _fichier(self):
        return Path(self._tmp.name) / ".erplibre" / "apertus_install.json"

    def test_le_fichier_nait_sous_le_repertoire_personnel(self):
        apertus_state.ecrire(HOTE, etape_faite=1)
        self.assertTrue(self._fichier().exists(), "rien n'a été écrit")
        self.assertFalse((RACINE / ".erplibre").exists())
        self.assertFalse((RACINE / "apertus_install.json").exists())

    def test_le_cycle_complet_se_relit(self):
        liste = apertus.etapes(
            apertus.MOTEUR_DEFAUT, apertus.MODELE_DEFAUT, CIBLE_LOCALE
        )
        apertus_state.commencer(HOTE, "ollama", "8b-q4", len(liste))
        etat = apertus_state.lire(HOTE)
        self.assertEqual(1, etat["tentatives"])
        self.assertEqual(0, etat["etape_faite"])
        self.assertEqual(9, etat["etapes_total"])

        apertus_state.avancer(HOTE, 4, secondes=12)
        self.assertEqual(4, apertus_state.lire(HOTE)["etape_faite"])
        self.assertFalse(apertus_state.a_reprendre(HOTE))

        apertus_state.terminer(HOTE, secondes=30)
        etat = apertus_state.lire(HOTE)
        self.assertTrue(etat["fin"])
        self.assertEqual(30, etat["secondes"])
        self.assertFalse(apertus_state.a_reprendre(HOTE))

    def test_des_ecrivains_concurrents_ne_s_ecrasent_pas(self):
        """Le fil de l'écran plein et le fil principal écrivent parfois en
        même temps : chaque cible écrite reste, et aucun fichier voisin ne
        traîne."""
        import threading

        fils = [
            threading.Thread(
                target=apertus_state.commencer,
                args=(f"cible-{rang}.invalid", "vllm", "8b-q4", 8),
            )
            for rang in range(12)
        ]
        for fil in fils:
            fil.start()
        for fil in fils:
            fil.join()
        for rang in range(12):
            self.assertEqual(
                "vllm", apertus_state.lire(f"cible-{rang}.invalid")["moteur"]
            )
        voisins = list(apertus_state._path().parent.glob("*.tmp"))
        self.assertEqual([], voisins)

    def test_une_ecriture_ratee_garde_le_journal_d_avant(self):
        """Le fichier se remplace d'un bloc : une écriture qui échoue —
        disque plein — laisse l'ancien journal entier, au lieu d'un JSON
        tronqué qui se relirait vide pour toutes les cibles."""
        apertus_state.ecrire(HOTE, etape_faite=3)
        avant = self._fichier().read_text(encoding="utf-8")
        with patch("os.replace", side_effect=OSError("disque plein")):
            apertus_state.ecrire(HOTE, etape_faite=4)
        self.assertEqual(avant, self._fichier().read_text(encoding="utf-8"))
        self.assertEqual(3, apertus_state.lire(HOTE)["etape_faite"])
        self.assertEqual([self._fichier().name], os.listdir(self._fichier().parent))

    def test_un_champ_au_mauvais_type_se_lit_comme_absent(self):
        """Un journal retouché à la main ou écrit par une autre version :
        un nombre là où un texte est attendu revient à None, que chaque
        lecteur traite comme un champ absent, au lieu de lever dans le
        menu."""
        apertus_state.ecrire(
            HOTE, fin=5, etape_faite="3", tentatives=True, moteur="vllm"
        )
        etat = apertus_state.lire(HOTE)
        self.assertIsNone(etat["fin"])
        self.assertIsNone(etat["etape_faite"])
        self.assertIsNone(etat["tentatives"])
        self.assertEqual("vllm", etat["moteur"])
        self.assertEqual("never run", apertus_state.resume("inconnu"))
        self.assertFalse(apertus_state.a_reprendre(HOTE))

    def test_le_modele_tire_ne_survit_qu_au_meme_moteur_et_au_meme_modele(self):
        """Les poids tirés restent sur le disque : une nouvelle tentative du
        même moteur et du même modèle les retrouve et saute le
        téléchargement, la note doit donc rester. Sous un autre modèle,
        elle repart à faux."""
        for moteur, modele, attendu in (
            ("ollama", "8b-q4", True),
            ("ollama", "8b-q8", False),
            ("llamacpp", "8b-q4", False),
        ):
            with self.subTest(moteur=moteur, modele=modele):
                apertus_state.oublier(HOTE)
                apertus_state.commencer(HOTE, "ollama", "8b-q4", 9)
                apertus_state.noter_tire(HOTE)
                apertus_state.commencer(HOTE, moteur, modele, 9)
                self.assertEqual(attendu, apertus_state.lire(HOTE)["modele_tire"])

    def test_une_tentative_qui_recommence_s_ajoute_a_la_precedente(self):
        """Une reprise qui échoue encore doit se distinguer d'une première
        séance, et le compteur ne s'incrémente qu'à l'ouverture."""
        apertus_state.commencer(HOTE, "ollama", "8b-q4", 9)
        apertus_state.commencer(HOTE, "ollama", "8b-q4", 9)
        self.assertEqual(2, apertus_state.lire(HOTE)["tentatives"])

    def test_un_echec_se_relit_dans_l_etat_et_dans_l_historique(self):
        apertus_state.commencer(HOTE, "ollama", "8b-q4", 9)
        apertus_state.avancer(HOTE, 4)
        apertus_state.noter_echec(HOTE, "version", "Check", 1, "trop ancien")
        etat = apertus_state.lire(HOTE)
        self.assertEqual("version", etat["etape_echouee"])
        self.assertEqual(1, etat["code"])
        self.assertTrue(apertus_state.a_reprendre(HOTE))
        dernier = apertus_state.dernier_echec(HOTE)
        self.assertEqual("version", dernier["etape"])
        self.assertEqual("trop ancien", dernier["queue"])

    def test_l_etat_enregistre_alimente_l_ecran_de_reprise(self):
        """Le bout en bout : ce que le disque garde doit rendre exactement
        l'écran que décrit `contexte_reprise`."""
        liste = apertus.etapes(
            apertus.MOTEUR_DEFAUT, apertus.MODELE_DEFAUT, CIBLE_LOCALE
        )
        apertus_state.commencer(HOTE, "ollama", "8b-q4", len(liste))
        apertus_state.avancer(HOTE, 4, secondes=192)
        apertus_state.noter_echec(HOTE, "version", "Check", 1, "trop ancien")
        vue = apertus.contexte_reprise(apertus_state.lire(HOTE), liste)
        self.assertEqual(4, vue["faites"])
        self.assertEqual(5, vue["reprise_a"])
        self.assertEqual("⛔", vue["etapes"][4]["icone"])

    def test_oublier_efface_la_progression_et_garde_l_historique(self):
        """C'est la raison d'être des deux dictionnaires. Si l'historique
        vivait dans `cibles`, « tout recommencer » effacerait justement ce
        que l'écran de reprise doit montrer."""
        apertus_state.commencer(HOTE, "ollama", "8b-q4", 9)
        apertus_state.noter_echec(HOTE, "version", "Check", 1, "trop ancien")
        apertus_state.oublier(HOTE)
        self.assertEqual({}, apertus_state.lire(HOTE))
        self.assertFalse(apertus_state.a_reprendre(HOTE))
        dernier = apertus_state.dernier_echec(HOTE)
        self.assertEqual("version", dernier["etape"])
        self.assertEqual("trop ancien", dernier["queue"])

    def test_oublier_une_cible_inconnue_ne_leve_pas(self):
        apertus_state.oublier("jamais-vu.invalid")
        self.assertEqual({}, apertus_state.lire("jamais-vu.invalid"))

    def test_deux_cibles_ne_se_melangent_pas(self):
        autre = "poste-sud.invalid"
        apertus_state.commencer(HOTE, "ollama", "8b-q4", 9)
        apertus_state.commencer(autre, "vllm", "mini-0.5b", 9)
        self.assertEqual("ollama", apertus_state.lire(HOTE)["moteur"])
        self.assertEqual("vllm", apertus_state.lire(autre)["moteur"])
        apertus_state.oublier(HOTE)
        self.assertEqual("vllm", apertus_state.lire(autre)["moteur"])

    def test_une_sortie_bavarde_est_tronquee_par_la_fin(self):
        """La cause est à la FIN : un début de compilation ne dit rien de
        l'erreur qui l'a close."""
        queue = "DEBUT" + "x" * apertus_state.QUEUE_MAX + "FIN"
        apertus_state.noter_echec(HOTE, "paquet", "Install", 2, queue)
        garde = apertus_state.lire(HOTE)["erreur"]
        self.assertEqual(apertus_state.QUEUE_MAX, len(garde))
        self.assertTrue(garde.endswith("FIN"))
        self.assertNotIn("DEBUT", garde)
        self.assertEqual(garde, apertus_state.dernier_echec(HOTE)["queue"])

    def test_l_historique_se_borne_aux_dernieres_entrees(self):
        """L'historique sert à comprendre la dernière séance, pas à tenir un
        journal : sans borne, le fichier croît sans fin."""
        for rang in range(apertus_state.ECHECS_MAX + 5):
            apertus_state.noter_echec(HOTE, "paquet", "Install", 1, str(rang))
        data = json.loads(self._fichier().read_text())
        self.assertEqual(apertus_state.ECHECS_MAX, len(data["echecs"]))
        self.assertEqual(str(apertus_state.ECHECS_MAX + 4), data["echecs"][-1]["queue"])

    def test_un_etat_inexistant_est_un_dictionnaire_vide(self):
        self.assertEqual({}, apertus_state.lire(HOTE))
        self.assertEqual({}, apertus_state.dernier_echec(HOTE))
        self.assertFalse(apertus_state.a_reprendre(HOTE))
        self.assertEqual("never run", apertus_state.resume(HOTE))

    def test_un_fichier_abime_rend_un_etat_vide_sans_lever(self):
        """Perdre une reprise coûte un téléchargement ; empêcher le CLI de
        démarrer coûte davantage."""
        abimes = [
            "{ceci n'est pas du json",
            "[]",
            '"une chaîne"',
            json.dumps({"version": 99, "cibles": {HOTE: {"fin": "x"}}}),
            json.dumps({"version": 1, "cibles": [], "echecs": {}}),
        ]
        for contenu in abimes:
            with self.subTest(contenu=contenu[:24]):
                chemin = self._fichier()
                chemin.parent.mkdir(parents=True, exist_ok=True)
                chemin.write_text(contenu)
                self.assertEqual({}, apertus_state.lire(HOTE))
                self.assertEqual({}, apertus_state.dernier_echec(HOTE))
                self.assertFalse(apertus_state.a_reprendre(HOTE))

    def test_un_fichier_illisible_rend_un_etat_vide_sans_lever(self):
        """Un répertoire à la place du fichier tient lieu de disque plein ou
        de répertoire personnel en lecture seule : la lecture lève, et le
        module rend vide."""
        chemin = self._fichier()
        chemin.mkdir(parents=True, exist_ok=True)
        self.assertEqual({}, apertus_state.lire(HOTE))
        apertus_state.ecrire(HOTE, etape_faite=1)
        self.assertEqual({}, apertus_state.lire(HOTE))
        chemin.rmdir()

    def test_le_service_lance_survit_a_une_tentative_du_meme_moteur(self):
        """Le démon qu'une tentative a lancé tourne encore à la suivante, qui
        saute l'étape de service : la note reste, et Désinstaller l'arrête.
        Un autre moteur repart sans elle."""
        apertus_state.commencer(HOTE, "ollama", "8b-q4", 9)
        self.assertFalse(apertus_state.lire(HOTE)["service_lance"])
        apertus_state.noter_service(HOTE)
        apertus_state.reprendre(HOTE)
        self.assertTrue(apertus_state.lire(HOTE)["service_lance"])
        apertus_state.commencer(HOTE, "ollama", "mini-0.5b", 9)
        self.assertTrue(apertus_state.lire(HOTE)["service_lance"])
        apertus_state.commencer(HOTE, "vllm", "mini-0.5b", 8)
        self.assertFalse(apertus_state.lire(HOTE)["service_lance"])

    def test_une_interruption_propose_la_reprise(self):
        """Ni terminée, ni effacée : l'étape qui n'a pas abouti est notée,
        sans entrée dans l'historique des échecs."""
        apertus_state.commencer(HOTE, "ollama", "8b-q4", 9)
        apertus_state.avancer(HOTE, 3)
        apertus_state.interrompre(HOTE, "paquet")
        etat = apertus_state.lire(HOTE)
        self.assertEqual("paquet", etat["etape_echouee"])
        self.assertFalse(etat["fin"])
        self.assertTrue(apertus_state.a_reprendre(HOTE))
        self.assertEqual({}, apertus_state.dernier_echec(HOTE))

    def test_le_resume_dit_l_etat_en_un_mot(self):
        """Une CLÉ de traduction, jamais une phrase : la traduction
        appartient à l'appelant, et le module n'importe pas le CLI."""
        apertus_state.commencer(HOTE, "ollama", "8b-q4", 9)
        self.assertEqual("in progress", apertus_state.resume(HOTE))
        apertus_state.noter_echec(HOTE, "version", "Check", 1, "x")
        self.assertEqual("step %s/%s - failed", apertus_state.resume(HOTE))
        apertus_state.terminer(HOTE)
        self.assertEqual("installed on %s", apertus_state.resume(HOTE))


class LeMoteurApple(unittest.TestCase):
    """MLX : la pile d'Apple, et ce qu'elle change au reste."""

    def test_la_place_se_mesure_avec_le_df_de_macos(self):
        """Le df de BSD et de macOS n'a ni « -B » ni « --output » : le
        contrôle de place doit passer par la forme POSIX, qui y existe.
        Un faux df refuse les deux options GNU, comme celui de macOS."""
        racine = Path(self.enterContext(tempfile.TemporaryDirectory()))
        bin_ = racine / "bin"
        bin_.mkdir()
        for nom in ("sh", "awk", "cat"):
            (bin_ / nom).symlink_to(shutil.which(nom))
        libre = racine / "libre"
        df = bin_ / "df"
        df.write_text(
            "#!/bin/sh\n"
            'for a in "$@"; do case "$a" in -B*|--output*)'
            ' echo "df: illegal option" >&2; exit 1;; esac; done\n'
            '[ "$1" = "-Pk" ] || exit 1\n'
            "echo 'Filesystem 1024-blocks Used Available Capacity Mounted on'\n"
            f'echo "/dev/disk3s1 994662584 1 $(cat {libre}) 1% /"\n',
            encoding="utf-8",
        )
        df.chmod(0o755)
        modele = apertus.MODELES["8b-q4"]
        kio = -(-apertus.place_requise(modele, "mlx") // 1024)
        place = self._etape("mlx", "8b-q4", "place")
        for disponible, code in ((kio, 0), (kio - 1, 1)):
            with self.subTest(disponible=disponible):
                libre.write_text(str(disponible), encoding="utf-8")
                fini = subprocess.run(
                    ["/bin/sh", "-c", place.commande],
                    env={"HOME": str(racine), "PATH": str(bin_)},
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(code, fini.returncode, fini.stderr)

    def test_le_chemin_du_compte_s_etend_vraiment(self):
        """La faute à ne pas refaire.

        Un chemin cité par `shlex.quote` arrive dans le script entre
        apostrophes simples, et « $HOME » n'y est plus une variable mais
        quatre caractères. Le modèle serait alors converti dans un répertoire
        littéralement nommé « $HOME », et servi depuis un chemin qui n'existe
        pas. Le dollar doit rester hors de la citation.
        """
        chemin = apertus.sous_le_compte(".apertus-mlx/essai")
        vu = subprocess.run(
            ["sh", "-c", f"printf %s {chemin}"],
            env={"HOME": "/tmp/compte-invente", "PATH": os.environ["PATH"]},
            capture_output=True,
            text=True,
        )
        self.assertEqual("/tmp/compte-invente/.apertus-mlx/essai", vu.stdout)

    def test_la_conversion_ecrit_sous_le_compte_et_non_dans_le_depot(self):
        """Des dizaines de gigaoctets ne vivent jamais dans le dépôt."""
        etape = self._etape("mlx", "70b-q4", "tirer")
        self.assertIn('"$HOME"/.apertus-mlx/', etape.commande)
        self.assertNotIn("'$HOME", etape.commande)

    def test_le_moteur_est_borne_a_apple(self):
        self.assertEqual("Darwin", apertus.MOTEURS["mlx"].plateforme)
        self.assertEqual(
            [],
            [c for c, m in apertus.MOTEURS.items() if c != "mlx" and m.plateforme],
        )

    def test_chaque_modele_a_sa_reference_mlx(self):
        for cle, modele in apertus.MODELES.items():
            with self.subTest(modele=cle):
                self.assertIn("mlx", modele.reference)
                self.assertTrue(modele.reference["mlx"])

    def test_seul_le_70b_se_convertit(self):
        """Les autres ont un build publié ; lui n'en a aucun."""
        a_convertir = [c for c, m in apertus.MODELES.items() if m.mlx_source]
        self.assertEqual(["70b-q4"], a_convertir)
        for cle in a_convertir:
            modele = apertus.MODELES[cle]
            # La source est le dépôt en poids pleins, la cible un chemin local.
            self.assertIn("swiss-ai/", modele.mlx_source)
            self.assertTrue(modele.reference["mlx"].startswith(apertus.MLX_LOCAL))
            self.assertGreater(modele.mlx_source_taille, modele.taille)

    def test_les_builds_publies_sont_des_depots_et_non_des_chemins(self):
        for cle, modele in apertus.MODELES.items():
            if modele.mlx_source:
                continue
            with self.subTest(modele=cle):
                reference = modele.reference["mlx"]
                self.assertIn("/", reference)
                self.assertFalse(reference.startswith("."))
                self.assertNotIn("$", reference)

    def test_la_place_requise_compte_la_conversion(self):
        """Annoncer la seule taille finale tromperait de plus de 100 Go.

        La conversion tire les poids pleins AVANT d'écrire la version
        quantifiée, et les deux coexistent sur le disque. L'échec arriverait
        après une heure de téléchargement.
        """
        modele = apertus.MODELES["70b-q4"]
        sans = apertus.place_requise(modele, "ollama")
        avec = apertus.place_requise(modele, "mlx")
        self.assertGreater(avec, sans + modele.mlx_source_taille - 1)
        # Un modèle qui a son build publié ne paie rien de plus sur MLX.
        publie = apertus.MODELES["8b-q4"]
        self.assertEqual(
            apertus.place_requise(publie, "mlx"),
            apertus.place_requise(publie, "ollama"),
        )

    def test_la_version_minimale_est_celle_qui_connait_xielu(self):
        """En dessous, l'activation d'Apertus n'existe pas dans la pile."""
        self.assertEqual("0.27.1", apertus.MOTEURS["mlx"].version_min)
        self.assertTrue(apertus.version_suffisante("mlx", "0.27.1"))
        self.assertTrue(apertus.version_suffisante("mlx", "1.0.0"))
        self.assertFalse(apertus.version_suffisante("mlx", "0.27.0"))
        self.assertFalse(apertus.version_suffisante("mlx", ""))

    def _etape(self, moteur, modele, cle):
        for e in apertus.etapes(moteur, modele, CIBLE_LOCALE):
            if e.cle == cle:
                return e
        self.fail(f"étape {cle} absente de {moteur}/{modele}")


class LeMoteurVllm(unittest.TestCase):
    """vLLM : le binaire de son environnement, la référence exacte, l'arrêt
    borné.

    Les commandes tournent pour de vrai, mais dans un bac à sable : un
    répertoire personnel inventé et un PATH qui ne contient que des liens
    vers quelques outils du système et de faux `vllm`, `python3`, `curl`,
    `pgrep`, `nohup` et `sleep`. Aucun vrai curl, pgrep ni ssh ne part ;
    chaque faux note ses arguments dans un fichier que le test relit.
    """

    OUTILS = ("sh", "grep", "head", "sort", "seq", "cat", "tail", "id")

    def setUp(self):
        self.racine = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.maison = self.racine / "compte-invente"
        self.maison.mkdir()
        self.bin = self.racine / "bin"
        self.bin.mkdir()
        self.traces = self.racine / "traces"
        self.catalogue = self.racine / "catalogue"
        self.vivant = self.racine / "vivant"
        for nom in self.OUTILS:
            (self.bin / nom).symlink_to(shutil.which(nom))
        # Le faux curl sert `catalogue-<port>` s'il existe, `catalogue`
        # sinon, et refuse la connexion (code 7) quand aucun n'existe.
        self._faux(
            self.bin,
            "curl",
            f'echo "curl $*" >> {self.traces}\n'
            'for a in "$@"; do case "$a" in *127.0.0.1:*) u=$a;; esac; done\n'
            "p=${u#*127.0.0.1:}; p=${p%%/*}\n"
            f"[ -f {self.racine}/catalogue-$p ] && exec cat {self.racine}/catalogue-$p\n"
            f"[ -f {self.catalogue} ] || exit 7\ncat {self.catalogue}",
        )
        # Le faux pgrep trouve un processus quand `vivant` existe, ou quand
        # son motif nomme le port écrit dans `vivant-port`.
        self.vivant_port = self.racine / "vivant-port"
        self._faux(
            self.bin,
            "pgrep",
            f'echo "pgrep $*" >> {self.traces}\n'
            f"[ -f {self.vivant} ] && exit 0\n"
            f"[ -f {self.vivant_port} ] || exit 1\n"
            f'case "$*" in *"--port $(cat {self.vivant_port})("*) exit 0;; esac\n'
            "exit 1",
        )
        self._faux(self.bin, "nohup", '"$@"')
        self._faux(self.bin, "sleep", "exit 0")
        self.ref = apertus.MODELES["8b-q4"].reference["vllm"]

    def _faux(self, dossier, nom, corps):
        dossier.mkdir(parents=True, exist_ok=True)
        script = dossier / nom
        script.write_text(f"#!/bin/sh\n{corps}\n", encoding="utf-8")
        script.chmod(0o755)

    def _vllm(self, dossier, version="0.11.0"):
        """Un faux vLLM dans `dossier`, avec le python3 de son environnement."""
        self._faux(
            dossier,
            "vllm",
            f'echo "vllm $*" >> {self.traces}\n'
            f'[ "$1" = "--version" ] && echo {version}\nexit 0',
        )
        self._faux(dossier, "python3", f"echo {version}")

    def _lance(self, commande):
        fini = subprocess.run(
            ["/bin/sh", "-c", commande],
            env={"HOME": str(self.maison), "PATH": str(self.bin)},
            capture_output=True,
            text=True,
            timeout=30,
        )
        return fini.returncode, fini.stdout + fini.stderr

    def _traces(self, attendre=""):
        """Les lignes notées par les faux. `attendre` : une trace qu'un
        processus détaché doit encore écrire, attendue au plus deux secondes."""
        import time

        fin = time.monotonic() + 2
        while True:
            texte = (
                self.traces.read_text(encoding="utf-8") if self.traces.exists() else ""
            )
            if not attendre or attendre in texte or time.monotonic() > fin:
                return texte
            time.sleep(0.05)

    def _etape(self, cle, modele="8b-q4"):
        for e in apertus.etapes("vllm", modele, CIBLE_LOCALE):
            if e.cle == cle:
                return e
        self.fail(f"étape {cle} absente")

    def _servir(self, *ids, port=None):
        fichier = self.racine / f"catalogue-{port}" if port else self.catalogue
        fichier.write_text(
            json.dumps({"object": "list", "data": [{"id": i} for i in ids]}),
            encoding="utf-8",
        )

    def test_la_sonde_prend_le_premier_port_libre(self):
        """Deux ports tenus par d'autres modèles : le troisième est pris."""
        self._servir("modele-invente/autre", port=8000)
        self._servir("modele-invente/encore", port=8001)
        code, sortie = self._lance(apertus.sonde_port("vllm", "8b-q4"))
        self.assertEqual(0, code, sortie)
        self.assertEqual(8002, apertus.port_lu("vllm", sortie))

    def test_la_sonde_reprend_notre_serveur_sans_le_doubler(self):
        """Notre serveur de ce modèle tourne sur 8003 et charge encore : la
        sonde le reprend là, même si 8000 est libre."""
        self.vivant_port.write_text("8003", encoding="utf-8")
        code, sortie = self._lance(apertus.sonde_port("vllm", "8b-q4"))
        self.assertEqual(0, code, sortie)
        self.assertEqual(8003, apertus.port_lu("vllm", sortie))
        self.assertIn(f"{apertus.MARQUE_REPRIS}: 8003", sortie)

    def test_un_serveur_qu_aucun_processus_du_compte_ne_porte_n_est_pas_repris(self):
        """Le même modèle servi sur 8001 sans qu'un processus du compte le
        porte — un autre utilisateur, un serveur lancé autrement — n'est
        pas le nôtre : sa clé et son écoute ne le sont pas, et la
        désinstallation ne l'atteindrait pas. Le port compte pour tenu."""
        self._servir("modele-invente/autre", port=8000)
        self._servir(self.ref, port=8001)
        code, sortie = self._lance(apertus.sonde_port("vllm", "8b-q4"))
        self.assertEqual(8002, apertus.port_lu("vllm", sortie))
        self.assertNotIn(apertus.MARQUE_REPRIS, sortie)

    def test_un_port_libre_ne_porte_pas_la_marque_de_reprise(self):
        self._servir("modele-invente/autre", port=8000)
        code, sortie = self._lance(apertus.sonde_port("vllm", "8b-q4"))
        self.assertEqual(8001, apertus.port_lu("vllm", sortie))
        self.assertNotIn(apertus.MARQUE_REPRIS, sortie)

    def test_la_sonde_ne_cherche_que_les_processus_du_compte(self):
        """Sur un hôte partagé, le vLLM d'un autre utilisateur, à la même
        ligne de commande, n'est pas le nôtre : la sonde, le service et
        l'attente ne cherchent que les processus de ce compte."""
        self._vllm(self.maison / ".venv.vllm" / "bin")
        self._lance(apertus.sonde_port("vllm", "8b-q4"))
        self._lance(self._etape("service").commande)
        self._lance(self._etape("tirer").commande)
        appels = [x for x in self._traces().splitlines() if x.startswith("pgrep")]
        self.assertTrue(appels)
        for appel in appels:
            self.assertTrue(appel.startswith(f"pgrep -u {os.getuid()} -f "), appel)

    def test_sans_curl_la_sonde_le_dit_au_lieu_de_tout_croire_tenu(self):
        """curl absent sortirait 127 sur chaque port : la sonde s'arrête
        avant, en nommant l'outil."""
        for outil in ("curl", "pgrep"):
            with self.subTest(outil=outil):
                (self.bin / outil).rename(self.racine / outil)
                try:
                    code, sortie = self._lance(apertus.sonde_port("vllm", "8b-q4"))
                finally:
                    (self.racine / outil).rename(self.bin / outil)
                self.assertEqual(2, code, sortie)
                self.assertIn(f"{apertus.MARQUE_OUTIL}: {outil}", sortie)
                self.assertNotIn(apertus.MARQUE_AUCUN_PORT, sortie)
                self.assertIsNone(apertus.port_lu("vllm", sortie))

    def test_sans_port_libre_la_sonde_le_dit(self):
        self._servir("modele-invente/autre")
        code, sortie = self._lance(apertus.sonde_port("vllm", "8b-q4"))
        self.assertEqual(1, code)
        self.assertIn(apertus.MARQUE_AUCUN_PORT, sortie)
        self.assertIsNone(apertus.port_lu("vllm", sortie))
        self.assertEqual(apertus.PORTS_ESSAYES, self._traces().count("curl "))

    def test_un_port_lu_hors_de_la_plage_est_refuse(self):
        self.assertEqual(8005, apertus.port_lu("vllm", "bruit\n8005\n"))
        self.assertIsNone(apertus.port_lu("vllm", "22\n"))
        self.assertIsNone(apertus.port_lu("vllm", f"{8000 + apertus.PORTS_ESSAYES}"))
        self.assertIsNone(apertus.port_lu("vllm", ""))

    def test_le_port_retenu_traverse_toutes_les_etapes(self):
        """Service, attente, écoute, réponse et arrêt visent le port noté."""
        for moteur in ("vllm", "llamacpp", "mlx"):
            with self.subTest(moteur=moteur):
                liste = apertus.etapes(moteur, "8b-q4", CIBLE_LOCALE, port=8084)
                for e in liste:
                    if e.cle in ("service", "tirer", "ecouter", "repondre"):
                        texte = e.commande + e.deja_fait
                        if moteur == "mlx" and e.cle == "tirer":
                            continue
                        self.assertNotIn(
                            f":{apertus.MOTEURS[moteur].port}/", texte, e.cle
                        )
                arret = apertus.desinstaller(moteur, "8b-q4", CIBLE_LOCALE, port=8084)
                self.assertIn("--port 8084", etape_de(arret, "arret").commande)
        service = self._etape_port("service", 8084)
        self.assertIn("--port 8084 ", service.commande)
        self.assertIn("127.0.0.1:8084/", service.deja_fait)

    def test_un_moteur_sans_port_en_argument_garde_le_sien(self):
        for moteur in ("ollama", "localai"):
            with self.subTest(moteur=moteur):
                self.assertEqual(
                    apertus.etapes(moteur, "8b-q4", CIBLE_LOCALE),
                    apertus.etapes(moteur, "8b-q4", CIBLE_LOCALE, port=8084),
                )

    def test_la_memoire_gpu_n_est_passee_que_si_elle_est_choisie(self):
        """Par défaut rien : vLLM garde sa propre part. Choisie, elle passe
        telle quelle, et aucun autre moteur ne la reçoit."""
        self._vllm(self.maison / ".venv.vllm" / "bin")
        service = etape_de(
            apertus.etapes("vllm", "8b-q4", CIBLE_LOCALE, gpu=0.5), "service"
        )
        code, sortie = self._lance(service.commande)
        self.assertEqual(0, code, sortie)
        traces = self._traces(attendre="vllm serve")
        self.assertIn("--gpu-memory-utilization 0.5", traces)
        for moteur in ("ollama", "llamacpp", "localai", "mlx"):
            with self.subTest(moteur=moteur):
                self.assertEqual(
                    apertus.etapes(moteur, "8b-q4", CIBLE_LOCALE),
                    apertus.etapes(moteur, "8b-q4", CIBLE_LOCALE, gpu=0.5),
                )

    def test_la_fraction_gpu_se_borne_a_zero_un(self):
        self.assertIsNone(apertus.fraction_gpu(""))
        self.assertIsNone(apertus.fraction_gpu("  "))
        self.assertIsNone(apertus.fraction_gpu(None))
        self.assertEqual(0.5, apertus.fraction_gpu("0,5"))
        self.assertEqual(1.0, apertus.fraction_gpu("1"))
        self.assertEqual(0.25, apertus.fraction_gpu(0.25))
        for refus in ("0", "-0.2", "1.01", "beaucoup", "nan", True):
            with self.subTest(saisie=refus):
                with self.assertRaises(ValueError):
                    apertus.fraction_gpu(refus)

    def _etape_port(self, cle, port):
        for e in apertus.etapes("vllm", "8b-q4", CIBLE_LOCALE, port=port):
            if e.cle == cle:
                return e
        self.fail(f"étape {cle} absente")

    def test_la_presence_voit_l_environnement_du_depot(self):
        """`_installe_vllm` pose le moteur dans ~/.venv.vllm, qu'aucun shell
        non interactif n'a sur son PATH."""
        moteur = apertus.MOTEURS["vllm"]
        self.assertNotEqual(0, self._lance(moteur.presence)[0])
        self._vllm(self.maison / ".venv.vllm" / "bin")
        self.assertEqual(0, self._lance(moteur.presence)[0])
        code, sortie = self._lance(moteur.version_test)
        self.assertEqual(0, code, sortie)
        self.assertIn("0.11.0", sortie)

    def test_une_version_trop_ancienne_est_refusee_et_citee(self):
        self._vllm(self.maison / ".venv.vllm" / "bin", version="0.10.1")
        code, sortie = self._lance(apertus.MOTEURS["vllm"].version_test)
        self.assertNotEqual(0, code)
        self.assertIn("0.10.1", sortie)

    def test_le_service_lance_le_binaire_que_la_presence_a_vu(self):
        """Installé par compte, hors de l'environnement : c'est lui qui sert."""
        self._vllm(self.maison / ".local" / "bin")
        code, sortie = self._lance(self._etape("service").commande)
        self.assertEqual(0, code, sortie)
        traces = self._traces(attendre="vllm serve")
        self.assertIn(
            f"vllm serve {self.ref} --port 8000 --host 127.0.0.1 --max-model-len",
            traces,
        )
        self.assertNotIn("--gpu-memory-utilization", traces)

    def _poser_cle(self, cle):
        fini = subprocess.run(
            ["/bin/sh", "-c", apertus.pose_cle()],
            input=cle,
            env={"HOME": str(self.maison), "PATH": str(self.bin)},
            capture_output=True,
            text=True,
            timeout=30,
        )
        return fini.returncode

    def test_la_cle_se_pose_par_l_entree_standard_en_0600(self):
        self.assertEqual(0, self._poser_cle("cle-inventee-1234"))
        brut = self.maison / apertus.FICHIER_CLE
        entete = self.maison / apertus.FICHIER_ENTETE
        self.assertEqual("cle-inventee-1234", brut.read_text(encoding="utf-8"))
        self.assertEqual(
            "Authorization: Bearer cle-inventee-1234\n",
            entete.read_text(encoding="utf-8"),
        )
        for fichier in (brut, entete):
            self.assertEqual(0o600, fichier.stat().st_mode & 0o777)
        self.assertNotIn("cle-inventee", apertus.pose_cle())

    def test_une_cle_vide_n_ecrit_rien(self):
        self.assertNotEqual(0, self._poser_cle(""))
        self.assertFalse((self.maison / apertus.FICHIER_CLE).exists())

    def test_le_service_protege_lit_sa_cle_dans_l_environnement(self):
        """La clé passe par `VLLM_API_KEY`, jamais par la ligne de commande,
        et chaque sonde présente l'en-tête du compte."""
        self._faux(
            self.maison / ".venv.vllm" / "bin",
            "vllm",
            f'echo "vllm $* env=$VLLM_API_KEY" >> {self.traces}\nexit 0',
        )
        self.assertEqual(0, self._poser_cle("cle-inventee-5678"))
        liste = apertus.etapes(
            "vllm", "8b-q4", CIBLE_LOCALE, ecoute=apertus.ECOUTE_RESEAU, cle=True
        )
        code, sortie = self._lance(etape_de(liste, "cle").commande)
        self.assertEqual(0, code, sortie)
        service = etape_de(liste, "service")
        self.assertNotIn("cle-inventee", service.commande)
        code, sortie = self._lance(service.commande)
        self.assertEqual(0, code, sortie)
        traces = self._traces(attendre="vllm serve")
        self.assertIn("--host 0.0.0.0", traces)
        self.assertIn("env=cle-inventee-5678", traces)
        (ligne,) = [x for x in traces.splitlines() if x.startswith("vllm serve")]
        self.assertNotIn("cle-inventee", ligne.split(" env=")[0])
        entete = f"-H @{self.maison}/{apertus.FICHIER_ENTETE}"
        for curl in [x for x in traces.splitlines() if x.startswith("curl")]:
            self.assertIn(entete, curl)

    def test_sans_fichier_de_cle_le_service_ne_part_pas(self):
        """Un fichier de clé absent laisserait partir un moteur ouvert à qui
        le joint : le service s'arrête sous sa marque."""
        self._vllm(self.maison / ".venv.vllm" / "bin")
        liste = apertus.etapes("vllm", "8b-q4", CIBLE_LOCALE, cle=True)
        self.assertNotEqual(0, self._lance(etape_de(liste, "cle").commande)[0])
        code, sortie = self._lance(etape_de(liste, "service").commande)
        self.assertEqual(1, code, sortie)
        self.assertIn(apertus.MARQUE_CLE, sortie)
        self.assertNotIn("vllm serve", self._traces())

    def test_un_port_servi_par_un_autre_modele_ne_saute_pas_le_service(self):
        self._vllm(self.maison / ".venv.vllm" / "bin")
        self._servir("modele-invente/autre")
        etape = self._etape("service")
        self.assertNotEqual(0, self._lance(etape.deja_fait)[0])
        code, sortie = self._lance(etape.commande)
        self.assertNotEqual(0, code)
        self.assertIn(f"{apertus.MARQUE_PORT_PRIS}: 8000, not {self.ref}", sortie)
        self.assertIn("modele-invente/autre", sortie)
        self.assertNotIn("vllm serve", self._traces())

    def test_un_service_qui_charge_encore_n_est_pas_relance(self):
        """Notre vLLM charge ses poids, son port est encore fermé : le
        relancer en ferait deux."""
        self._vllm(self.maison / ".venv.vllm" / "bin")
        self.vivant.touch()
        code, sortie = self._lance(self._etape("service").commande)
        self.assertEqual(0, code, sortie)
        self.assertIn(apertus.MARQUE_CHARGE, sortie)
        self.assertNotIn("vllm serve", self._traces())

    def test_tirer_exige_la_reference_exacte(self):
        refs = sorted({m.reference["vllm"] for m in apertus.MODELES.values()})
        for cle, modele in apertus.MODELES.items():
            ref = modele.reference["vllm"]
            fait = self._etape("tirer", cle).deja_fait
            with self.subTest(modele=cle):
                autres = [r for r in refs if r != ref] + [f"{ref}-suffixe"]
                self.vivant.touch()
                self._servir(*autres)
                self.assertNotEqual(0, self._lance(fait)[0])
                self._servir("modele-invente/autre", ref)
                self.assertEqual(0, self._lance(fait)[0])
                self.vivant.unlink()

    def test_le_serveur_d_un_autre_compte_ne_fait_rien_sauter(self):
        """La référence exacte servie sur le port, sans processus du compte
        qui la porte : un autre compte la sert. Ni le service ni l'attente ne
        passent pour faits."""
        self._servir(self.ref)
        for etape in ("service", "tirer"):
            with self.subTest(etape=etape):
                fait = self._etape(etape).deja_fait
                self.assertNotEqual(0, self._lance(fait)[0])
        self.vivant.touch()
        for etape in ("service", "tirer"):
            with self.subTest(etape=etape, vivant=True):
                self.assertEqual(0, self._lance(self._etape(etape).deja_fait)[0])

    def test_l_attente_s_arrete_tot_sur_un_autre_modele(self):
        self._servir("modele-invente/autre")
        code, sortie = self._lance(self._etape("tirer").commande)
        self.assertEqual(2, code, sortie)
        self.assertIn(f"{apertus.MARQUE_PORT_PRIS}: 8000, not {self.ref}", sortie)
        self.assertEqual(1, self._traces().count("curl "))

    def test_l_attente_s_arrete_quand_vllm_est_mort(self):
        (self.maison / ".apertus-vllm.log").write_text(
            "ligne inventee\nCUDA out of memory\n", encoding="utf-8"
        )
        code, sortie = self._lance(self._etape("tirer").commande)
        self.assertEqual(3, code, sortie)
        self.assertIn(apertus.MARQUE_MORT, sortie)
        self.assertIn("CUDA out of memory", sortie)

    def test_l_attente_patiente_tant_que_vllm_charge(self):
        """Vivant et muet : l'attente épuise ses sondes, sans conclure à la
        mort ni à un autre modèle."""
        self.vivant.touch()
        code, sortie = self._lance(self._etape("tirer").commande)
        self.assertEqual(1, code, sortie)
        self.assertEqual(apertus.ATTENTE_SONDES, self._traces().count("curl "))

    def test_l_arret_ne_vise_que_ce_serveur(self):
        motif = apertus.motif_service("vllm", self.ref, 8000)
        ligne = (
            "/x/.venv.vllm/bin/python3 /x/.venv.vllm/bin/vllm serve"
            f" {self.ref} --port 8000 --max-model-len 8192"
        )
        self.assertTrue(re.search(motif, ligne))
        for autre in (
            ligne.replace("--port 8000", "--port 8001"),
            ligne.replace(self.ref, "modele-invente/autre"),
            ligne.replace(self.ref, f"{self.ref}-suffixe"),
            "tail -f /x/.apertus-vllm.log",
            f"pkill -f -- {motif}",
            self._etape("service").commande,
        ):
            with self.subTest(ligne=autre[:60]):
                self.assertIsNone(re.search(motif, autre))

    def test_aucun_arret_ne_porte_un_motif_nu(self):
        """« pkill -f llama » arrête aussi Ollama, et tout autre serveur du
        moteur sur tous ses ports."""
        for cle, moteur in apertus.MOTEURS.items():
            if cle == "ollama":
                continue
            with self.subTest(moteur=cle):
                arret = apertus.desinstaller(cle, "8b-q4", CIBLE_LOCALE)[0].commande
                motif = motif_d_arret(arret)
                self.assertNotEqual(moteur.binaire, motif)
                self.assertIsNone(re.search(motif, "/usr/bin/ollama serve"))
                self.assertIsNone(re.search(motif, arret))


class LeMoteurLocalAI(unittest.TestCase):
    """LocalAI garde son port : un autre serveur qui y répond n'est pas pris
    pour lui. Faux `curl`, `nohup`, `local-ai` et `sleep` dans un bac à
    sable ; `/readyz` ne répond que si le fichier `pret` existe, le
    catalogue que si `catalogue` existe."""

    def setUp(self):
        self.racine = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bin = self.racine / "bin"
        self.bin.mkdir()
        self.traces = self.racine / "traces"
        self.catalogue = self.racine / "catalogue"
        self.pret = self.racine / "pret"
        for nom in ("sh", "grep", "head", "seq", "cat"):
            (self.bin / nom).symlink_to(shutil.which(nom))
        faux = {
            "curl": (
                f'echo "curl $*" >> {self.traces}\n'
                'case "$*" in *readyz*)'
                f" [ -f {self.pret} ] && exit 0; exit 22;; esac\n"
                f"[ -f {self.catalogue} ] || exit 7\ncat {self.catalogue}"
            ),
            "local-ai": f'echo "local-ai $*" >> {self.traces}',
            "nohup": '"$@"',
            "sleep": "exit 0",
        }
        for nom, corps in faux.items():
            script = self.bin / nom
            script.write_text(f"#!/bin/sh\n{corps}\n", encoding="utf-8")
            script.chmod(0o755)
        self.liste = apertus.etapes("localai", "8b-q4", CIBLE_LOCALE)
        self.ref = apertus.MODELES["8b-q4"].reference["localai"]

    def _lance(self, commande):
        fini = subprocess.run(
            ["/bin/sh", "-c", commande],
            env={"HOME": str(self.racine), "PATH": str(self.bin)},
            capture_output=True,
            text=True,
            timeout=30,
        )
        return fini.returncode, fini.stdout + fini.stderr

    def _traces(self, attendre=""):
        """Les lignes notées par les faux. `attendre` : une trace qu'un
        processus détaché doit encore écrire, attendue au plus deux secondes."""
        import time

        fin = time.monotonic() + 2
        while True:
            texte = (
                self.traces.read_text(encoding="utf-8") if self.traces.exists() else ""
            )
            if not attendre or attendre in texte or time.monotonic() > fin:
                return texte
            time.sleep(0.05)

    def _servir_apertus(self):
        self.catalogue.write_text(
            json.dumps({"data": [{"id": "Apertus-8B-Instruct-2509-Q4_K_M"}]}),
            encoding="utf-8",
        )

    def test_un_autre_serveur_sur_le_port_n_est_pas_pris_pour_lui(self):
        """llama.cpp sert déjà Apertus sur 8080 : le service refuse de
        lancer LocalAI, l'attente s'arrête aussitôt, et rien n'atteste."""
        self._servir_apertus()
        service = etape_de(self.liste, "service")
        tirer = etape_de(self.liste, "tirer")
        self.assertNotEqual(0, self._lance(service.deja_fait)[0])
        code, sortie = self._lance(service.commande)
        self.assertEqual(1, code, sortie)
        self.assertIn(f"{apertus.MARQUE_PORT_PRIS}: 8080, not {self.ref}", sortie)
        self.assertNotIn("local-ai run", self._traces())
        self.assertNotEqual(0, self._lance(tirer.deja_fait)[0])
        code, sortie = self._lance(tirer.commande)
        self.assertEqual(2, code, sortie)
        self.assertIn(apertus.MARQUE_PORT_PRIS, sortie)

    def test_un_port_libre_lance_localai(self):
        code, sortie = self._lance(etape_de(self.liste, "service").commande)
        self.assertEqual(0, code, sortie)
        attendu = f"local-ai run {self.ref}"
        self.assertIn(attendu, self._traces(attendre=attendu))

    def test_localai_ecoute_sur_la_boucle_locale_par_defaut(self):
        """Le défaut de LocalAI, « :8080 », écoute sur toutes les
        interfaces : l'adresse est toujours passée."""
        self._lance(etape_de(self.liste, "service").commande)
        attendu = f"local-ai run {self.ref} --address 127.0.0.1:8080"
        self.assertIn(attendu, self._traces(attendre=attendu))

    def test_localai_pret_qui_annonce_apertus_atteste(self):
        self._servir_apertus()
        self.pret.touch()
        tirer = etape_de(self.liste, "tirer")
        self.assertEqual(0, self._lance(tirer.deja_fait)[0])
        self.assertEqual(0, self._lance(tirer.commande)[0])


class CeQuUneInstallationAPose(unittest.TestCase):
    """`a_pose` : le journal d'une installation qui a pu laisser un serveur
    ou des poids sur la cible ne doit pas être remplacé en silence."""

    def _etat(self, moteur="vllm", **champs):
        return {"moteur": moteur, "modele": "8b-q4", **champs}

    def test_une_installation_terminee_a_pose(self):
        self.assertTrue(apertus.a_pose(self._etat(fin="2026-01-01T00:00:00")))

    def test_l_installateur_d_ollama_lance_le_service(self):
        """L'installateur amont d'Ollama démarre le démon ; celui des autres
        moteurs ne pose qu'un binaire, que l'étape de service lance."""
        self.assertTrue(apertus.lance_le_service("ollama", "paquet"))
        for moteur in apertus.MOTEURS:
            with self.subTest(moteur=moteur):
                self.assertTrue(apertus.lance_le_service(moteur, "service"))
                self.assertFalse(apertus.lance_le_service(moteur, "tirer"))
                if moteur != "ollama":
                    self.assertFalse(apertus.lance_le_service(moteur, "paquet"))

    def test_un_service_lance_a_pose(self):
        self.assertTrue(apertus.a_pose(self._etat(service_lance=True)))

    def test_l_etape_atteinte_decide(self):
        """Arrêtée avant le service ou le téléchargement, une tentative n'a
        rien laissé ; l'ayant atteint, elle a pu."""
        for moteur in apertus.MOTEURS:
            cles = [e.cle for e in apertus.etapes(moteur, "8b-q4", CIBLE_LOCALE)]
            premiere = min(cles.index("service"), cles.index("tirer"))
            with self.subTest(moteur=moteur):
                for rang, cle in enumerate(cles):
                    attendu = rang >= premiere
                    self.assertEqual(
                        attendu,
                        apertus.a_pose(self._etat(moteur, etape_echouee=cle)),
                        cle,
                    )
                    self.assertEqual(
                        attendu, apertus.a_pose(self._etat(moteur, etape_faite=rang))
                    )

    def test_un_journal_vide_ou_inconnu_n_a_rien_pose(self):
        self.assertFalse(apertus.a_pose({}))
        self.assertFalse(apertus.a_pose({"moteur": "invente", "fin": "x"}))


if __name__ == "__main__":
    unittest.main()
