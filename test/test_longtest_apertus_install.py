#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le test long de l'installation d'Apertus (long_test/apertus_install.py).

Lui installe un moteur, démarre son service et tire un modèle ; ceux-ci
tiennent ses parties pures en quelques millisecondes, sans réseau, sans
ollama, ssh ni sudo réels :

- --dry-run et « --detruire --dry-run », menés sans lancer un processus ;
- le défaire : rien sans « OUI », rien sans rapport, et seulement ce que le
  rapport dit que la course a posé ;
- le tunnel : un port local éphémère, ExitOnForwardFailure, un ssh mort
  qui fait échouer au lieu de sonder ;
- le verdict des deux sondes, jetons spéciaux et tolérance des distillés ;
- le délai d'une étape, rapporté comme son échec, et une interruption qui
  n'en laisse rien tourner ;
- l'inscription au menu des tests longs et à son défaire.

Les hôtes et les valeurs sont inventés.
"""

import contextlib
import io
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "long_test"))
sys.path.insert(0, str(RACINE))

import apertus_install as ai  # noqa: E402

from script.todo import todo_i18n  # noqa: E402
from script.todo.assistant import apertus as apt  # noqa: E402

HOTE = "apertus-essai.invalid"
REF_MINI = apt.MODELES["mini-0.5b"].reference["ollama"]


def _interdit(*_a, **_k):
    raise AssertionError("un processus a été lancé")


def _muet(fonction, *args, **kwargs):
    """(résultat, sortie) de `fonction`, sa sortie standard capturée."""
    tampon = io.StringIO()
    with contextlib.redirect_stdout(tampon):
        resultat = fonction(*args, **kwargs)
    return resultat, tampon.getvalue()


class AvecMaison(unittest.TestCase):
    """Un HOME vide et temporaire : les rapports n'y sont que ceux du test."""

    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.maison = Path(dossier.name)
        patch = mock.patch.dict(os.environ, {"HOME": dossier.name})
        patch.start()
        self.addCleanup(patch.stop)
        self.rapports = self.maison / ".erplibre" / "longtest"

    def rapport(self, nom="apertus-20260101-000000.json", **champs):
        """Écrit un rapport de course ; rend son chemin."""
        contenu = {
            "outil": ai.OUTIL,
            "dry_run": False,
            "pid": 0,
            "horodatage": "20260101-000000",
            "hote": "",
            "moteur": "ollama",
            "modele": "mini-0.5b",
            "reference": REF_MINI,
            "avant": {"demarrage": True},
            "etapes": {},
        }
        contenu.update(champs)
        self.rapports.mkdir(parents=True, exist_ok=True)
        chemin = self.rapports / nom
        chemin.write_text(json.dumps(contenu), encoding="utf-8")
        return chemin


class SansRienLancer(AvecMaison):
    """--dry-run et « --detruire --dry-run » ne lancent aucun processus."""

    def setUp(self):
        super().setUp()
        for cible in ("subprocess.run", "subprocess.Popen"):
            patch = mock.patch(cible, side_effect=_interdit)
            patch.start()
            self.addCleanup(patch.stop)

    def test_le_plan_seul(self):
        code, sortie = _muet(ai.principal, ["--dry-run"])
        self.assertEqual(0, code)
        self.assertIn("ollama pull", sortie)
        self.assertFalse(self.rapports.exists(), "un plan à blanc a écrit")

    def test_la_part_gpu_ne_passe_que_demandee(self):
        _code, sortie = _muet(ai.principal, ["--dry-run", "--moteur", "vllm"])
        self.assertNotIn("--gpu-memory-utilization", sortie)
        # Le nom du modèle dit le build que vLLM tire, et non le GGUF.
        modele = apt.MODELES["mini-0.5b"]
        self.assertIn(modele.nom_pour("vllm"), sortie)
        self.assertNotIn(modele.nom_pour(), sortie)
        _code, sortie = _muet(
            ai.principal, ["--dry-run", "--moteur", "vllm", "--gpu", "0.5"]
        )
        self.assertIn("--gpu-memory-utilization 0.5", sortie)

    def test_l_ecoute_suit_le_drapeau_et_reste_locale_par_defaut(self):
        _code, sortie = _muet(ai.principal, ["--dry-run", "--moteur", "vllm"])
        self.assertIn("--host 127.0.0.1", sortie)
        self.assertNotIn("0.0.0.0", sortie)
        _code, sortie = _muet(
            ai.principal, ["--dry-run", "--moteur", "vllm", "--ecoute", "reseau"]
        )
        self.assertIn("--host 0.0.0.0", sortie)

    def test_une_part_gpu_hors_bornes_est_une_erreur_d_usage(self):
        with mock.patch("sys.stderr", new_callable=io.StringIO):
            with self.assertRaises(SystemExit) as fin:
                ai.principal(["--dry-run", "--moteur", "vllm", "--gpu", "1.5"])
        self.assertEqual(2, fin.exception.code)

    def test_le_plan_seul_vers_un_hote(self):
        code, sortie = _muet(ai.principal, ["--dry-run", "--hote", HOTE])
        self.assertEqual(0, code)
        self.assertIn(HOTE, sortie)

    def test_le_defaire_a_blanc_sans_rapport(self):
        code, sortie = _muet(ai.principal, ["--detruire", "--dry-run"])
        self.assertEqual(0, code)
        self.assertIn("aucun rapport", sortie)

    def test_le_defaire_a_blanc_avec_rapport(self):
        chemin = self.rapport(etapes={"paquet": "deja_fait", "tirer": "fait"})
        avant = chemin.read_text(encoding="utf-8")
        with mock.patch("builtins.input", side_effect=_interdit):
            code, sortie = _muet(ai.principal, ["--detruire", "--dry-run"])
        self.assertEqual(0, code)
        self.assertIn(f"ollama rm {REF_MINI}", sortie)
        self.assertIn("rien ne sera défait", sortie)
        self.assertEqual(avant, chemin.read_text(encoding="utf-8"))


class LeDefaire(AvecMaison):
    """--detruire ne défait que ce que le rapport dit avoir été posé."""

    def setUp(self):
        super().setUp()
        self.lances = []
        # Chaque geste rend 0, chaque vérification dit « parti ».
        self.encore_la = set()

        def faux_lance(commande, montrer=True, delai=ai.DELAI_ETAPE):
            self.lances.append(commande)
            for motif in self.encore_la:
                if motif in commande:
                    return 0, ""
            return (0 if montrer else 1), ""

        for nom, valeur in (
            ("lance", faux_lance),
            ("rafraichir_sudo", lambda: None),
        ):
            patch = mock.patch.object(ai, nom, valeur)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(ai.time, "sleep")
        patch.start()
        self.addCleanup(patch.stop)

    def detruire(self, reponse="OUI", **kw):
        with mock.patch("builtins.input", return_value=reponse):
            return _muet(ai.detruire, **kw)

    def test_sans_rapport_rien_n_est_touche(self):
        (code, sortie) = self.detruire()
        self.assertEqual(0, code)
        self.assertIn("aucun rapport", sortie)
        self.assertEqual([], self.lances)

    def test_sans_oui_rien_n_est_fait(self):
        chemin = self.rapport(etapes={"tirer": "fait"})
        for reponse in ("", "oui", "o", "yes"):
            with self.subTest(reponse=reponse):
                code, sortie = self.detruire(reponse)
                self.assertEqual(1, code)
                self.assertIn("annulé", sortie)
        self.assertEqual([], self.lances)
        self.assertNotIn("defait", json.loads(chemin.read_text(encoding="utf-8")))

    def test_seul_le_modele_pose_part(self):
        """Moteur et service déjà là : seul le modèle tiré est retiré."""
        chemin = self.rapport(
            etapes={"paquet": "deja_fait", "service": "deja_fait", "tirer": "fait"},
            avant={"demarrage": False},
        )
        code, sortie = self.detruire()
        self.assertEqual(0, code)
        gestes = [c for c in self.lances if "ollama list" not in c]
        self.assertEqual([f"ollama rm {REF_MINI}"], gestes)
        self.assertIn("déjà là avant le test", sortie)
        self.assertIn("déjà actif avant le test", sortie)
        self.assertIn("defait", json.loads(chemin.read_text(encoding="utf-8")))

    def test_tout_ce_qui_a_ete_pose_part_dans_l_ordre(self):
        """Moteur posé par la course : son service et son activation au
        démarrage sont à elle, même quand l'installateur les a lancés ; le
        modèle part d'abord, puisque « ollama rm » parle au démon."""
        self.rapport(
            etapes={"paquet": "fait", "service": "deja_fait", "tirer": "fait"},
            avant={"demarrage": False},
        )
        code, sortie = self.detruire()
        self.assertEqual(0, code)
        gestes = [
            c
            for c in self.lances
            if not c.startswith(("sh -c", "pgrep", "systemctl is-enabled"))
        ]
        self.assertEqual(3, len(gestes), gestes)
        self.assertTrue(gestes[0].startswith("ollama rm"))
        self.assertIn("systemctl stop ollama", gestes[1])
        self.assertIn("systemctl disable ollama", gestes[2])
        self.assertIn("posé par ce test, laissé en place", sortie)

    def test_l_activation_d_avant_est_gardee(self):
        self.rapport(etapes={"service": "fait"}, avant={"demarrage": True})
        _code, sortie = self.detruire()
        self.assertFalse(any("disable" in c for c in self.lances))
        self.assertTrue(any("systemctl stop" in c for c in self.lances))
        self.assertIn("déjà active avant le test", sortie)

    def test_une_activation_non_lue_est_gardee(self):
        self.rapport(etapes={"service": "fait"}, avant={"demarrage": None})
        _code, sortie = self.detruire()
        self.assertFalse(any("disable" in c for c in self.lances))
        self.assertIn("n'a pas été lu", sortie)

    def test_un_modele_incertain_est_garde(self):
        """Un rapport qui n'a rien posé montre ce qu'il garde, et pourquoi."""
        self.rapport(etapes={"service": "deja_fait", "tirer": "incertain"})
        code, sortie = self.detruire()
        self.assertEqual(0, code)
        self.assertEqual([], self.lances)
        self.assertIn("rien à défaire", sortie)
        self.assertIn("n'a pas été lue", sortie)
        self.assertIn("déjà actif avant le test", sortie)
        self.assertNotIn("aucun rapport", sortie)

    def test_un_tirage_interrompu_est_defait(self):
        """La sonde avait établi l'absence : ce qui reste du tirage est à lui."""
        self.rapport(etapes={"service": "deja_fait", "tirer": "echec"})
        code, _sortie = self.detruire()
        self.assertEqual(0, code)
        self.assertIn(f"ollama rm {REF_MINI}", self.lances)

    def test_un_arret_lent_n_est_pas_un_reste(self):
        """La vérification se répète : un serveur qui s'arrête répond encore
        un instant."""
        chemin = self.rapport(etapes={"tirer": "fait"})
        reponses = iter([0, 0, 1])

        def faux_lance(commande, montrer=True, delai=0):
            self.lances.append(commande)
            return (0 if montrer else next(reponses)), ""

        with mock.patch.object(ai, "lance", faux_lance):
            code, _sortie = self.detruire()
        self.assertEqual(0, code)
        self.assertIn("defait", json.loads(chemin.read_text(encoding="utf-8")))

    def test_une_reprise_defait_ce_que_chaque_course_a_pose(self):
        """Course 1 : moteur posé, tirage en échec. Course 2, sa reprise :
        tout « déjà là », modèle tiré. Le défaire les lit toutes deux, ne
        demande OUI qu'une fois, et défait le service et l'activation que la
        première a posés."""
        premiere = self.rapport(
            "apertus-20260101-000001.json",
            etapes={"paquet": "fait", "service": "deja_fait", "tirer": "echec"},
            avant={"demarrage": False},
        )
        reprise = self.rapport(
            "apertus-20260101-000002.json",
            etapes={"paquet": "deja_fait", "service": "deja_fait", "tirer": "fait"},
            avant={"demarrage": True},
        )
        with mock.patch("builtins.input", return_value="OUI") as demande:
            code, sortie = _muet(ai.detruire)
        self.assertEqual(0, code)
        self.assertEqual(1, demande.call_count)
        gestes = [
            c
            for c in self.lances
            if not c.startswith(("sh -c", "pgrep", "systemctl is-enabled"))
        ]
        self.assertEqual(3, len(gestes), gestes)
        self.assertTrue(gestes[0].startswith("ollama rm"))
        self.assertIn("systemctl stop ollama", gestes[1])
        self.assertIn("systemctl disable ollama", gestes[2])
        # La raison gardée est celle du plus ancien rapport, et rien de ce
        # qui est défait n'est dit gardé.
        self.assertIn("posé par ce test, laissé en place", sortie)
        self.assertNotIn("déjà actif avant le test", sortie)
        self.assertNotIn("déjà active avant le test", sortie)
        for chemin in (premiere, reprise):
            self.assertIn("defait", json.loads(chemin.read_text(encoding="utf-8")))
        self.assertEqual([], ai.rapports_ouverts())

    def test_un_reste_ne_ferme_que_les_rapports_qu_il_touche(self):
        llama = apt.MODELES["mini-0.5b"].reference["llamacpp"]
        intact = self.rapport(
            "apertus-20260101-000001.json",
            moteur="llamacpp",
            reference=llama,
            etapes={"service": "fait"},
        )
        bloque = self.rapport("apertus-20260101-000002.json", etapes={"tirer": "fait"})
        self.encore_la.add("ollama list")
        code, sortie = self.detruire()
        self.assertEqual(1, code)
        self.assertIn(f"encore en place : modèle {REF_MINI}", sortie)
        self.assertIn("defait", json.loads(intact.read_text(encoding="utf-8")))
        self.assertNotIn("defait", json.loads(bloque.read_text(encoding="utf-8")))

    def test_un_reste_fait_echouer_et_garde_le_rapport(self):
        chemin = self.rapport(etapes={"tirer": "fait"})
        self.encore_la.add("ollama list")
        code, sortie = self.detruire()
        self.assertEqual(1, code)
        self.assertIn("encore en place", sortie)
        self.assertNotIn("defait", json.loads(chemin.read_text(encoding="utf-8")))

    def test_le_defaire_suit_l_hote_du_rapport(self):
        self.rapport(hote=HOTE, etapes={"tirer": "fait"})
        self.detruire()
        self.assertTrue(self.lances)
        for commande in self.lances:
            self.assertTrue(commande.startswith("ssh "), commande)
            self.assertIn(HOTE, commande)

    def test_le_filtre_d_hote(self):
        self.rapport(hote=HOTE, etapes={"tirer": "fait"})
        code, sortie = self.detruire(hote="autre.invalid")
        self.assertEqual(0, code)
        self.assertIn("aucun rapport", sortie)
        self.assertEqual([], self.lances)

    def test_l_arret_d_ollama_ne_vise_que_le_demon_du_compte(self):
        """Sans sudo, l'arrêt retombe sur « pkill » : borné au démon du
        compte courant, il ne touche ni les clients « ollama run » ni le
        démon d'un autre utilisateur, et la vérification du reste lit de
        même."""
        self.rapport(
            etapes={"paquet": "fait", "service": "deja_fait", "tirer": "fait"},
            avant={"demarrage": False},
        )
        self.detruire()
        arrets = [c for c in self.lances if "systemctl stop ollama" in c]
        self.assertEqual(1, len(arrets), self.lances)
        self.assertNotIn("pkill -x", arrets[0])
        self.assertIn('pkill -u "$(id -u)" -f -- ', arrets[0])
        self.assertFalse([c for c in self.lances if "pgrep -x" in c], self.lances)

    def test_un_serveur_deja_en_marche_n_est_pas_arrete_hors_ollama(self):
        """Seul l'installateur d'Ollama démarre son service : sous un autre
        moteur posé par la course, un serveur que l'étape de service a
        trouvé en marche n'est pas de ce test, et reste."""
        ref = apt.MODELES["mini-0.5b"].reference["llamacpp"]
        self.rapport(
            moteur="llamacpp",
            reference=ref,
            etapes={"paquet": "fait", "service": "deja_fait", "tirer": "deja_fait"},
        )
        _code, sortie = self.detruire()
        self.assertFalse([c for c in self.lances if "pkill" in c], self.lances)
        self.assertIn("déjà actif avant le test", sortie)

    def test_un_moteur_detache_ne_tue_que_le_sien(self):
        """Le motif de llama.cpp ne reconnaît ni Ollama ni la ligne du
        shell qui porte « pkill » lui-même."""
        ref = apt.MODELES["mini-0.5b"].reference["llamacpp"]
        self.rapport(
            moteur="llamacpp",
            reference=ref,
            etapes={"paquet": "deja_fait", "service": "fait", "tirer": "fait"},
        )
        _code, sortie = self.detruire()
        arrets = [c for c in self.lances if "pkill" in c]
        self.assertEqual(1, len(arrets))
        # Le serveur d'un autre compte, à la même ligne, n'est pas le nôtre.
        self.assertIn('pkill -u "$(id -u)" -f -- ', arrets[0])
        motif = apt.motif_service("llamacpp", ref)
        self.assertTrue(re.search(motif, f"llama serve -hf {ref} --port 8080"))
        self.assertIsNone(re.search(motif, "/usr/bin/ollama serve"))
        self.assertIsNone(re.search(motif, arrets[0]))
        self.assertIn("aucun retrait connu", sortie)

    def test_le_motif_de_mlx_nomme_le_modele(self):
        """MLX : le motif ne reconnaît que le serveur de CE modèle, sa
        référence de dépôt comme son chemin local développé."""
        for cle in ("mini-0.5b", "70b-q4"):
            ref = apt.MODELES[cle].reference["mlx"]
            with self.subTest(modele=cle):
                motif = apt.motif_service("mlx", ref)
                ligne = f"mlx_lm.server --model {ref} --port 8080"
                if apt.MODELES[cle].mlx_source:
                    ligne = ligne.replace(ref, f"/opt/modeles/{ref}")
                self.assertTrue(re.search(motif, ligne), (motif, ligne))
                for autre in (f"{ref}-8bit", "mlx-community/autre-modele"):
                    self.assertIsNone(
                        re.search(motif, f"mlx_lm.server --model {autre} --port 9")
                    )
                self.assertIsNone(re.search(motif, f"pkill -f -- {motif}"))

    def test_l_arret_vise_le_port_que_la_course_a_note(self):
        """vLLM servi sur un port libre autre que le sien : l'arrêt et sa
        vérification visent ce port-là, et un rapport sans port le défaut."""
        ref = apt.MODELES["mini-0.5b"].reference["vllm"]
        etapes = {"paquet": "deja_fait", "service": "fait", "tirer": "fait"}
        for port, attendu in ((8005, "8005"), (None, "8000")):
            with self.subTest(port=port):
                champs = {"port": port} if port else {}
                gestes, _gardes = ai.plan_defaire(
                    {
                        "moteur": "vllm",
                        "modele": "mini-0.5b",
                        "reference": ref,
                        "hote": "",
                        "etapes": etapes,
                        **champs,
                    }
                )
                (service,) = [g for g in gestes if g.sorte == "service"]
                self.assertIn(f"--port {attendu}(", service.commande)
                self.assertIn(f"127.0.0.1:{attendu}/", service.reste)


class LeChoixDuRapport(AvecMaison):
    def test_les_rapports_ecartes(self):
        """Restent les rapports ouverts de ce test, du plus récent au plus
        ancien, y compris celui qui n'a rien posé."""
        self.rapport("apertus-20260101-000001.json", etapes={"tirer": "fait"})
        self.rapport("apertus-20260101-000002.json", dry_run=True)
        self.rapport("apertus-20260101-000003.json", outil="autre")
        self.rapport(
            "apertus-20260101-000004.json",
            etapes={"tirer": "fait"},
            defait="2026-01-01 00:00:00",
        )
        self.rapport("apertus-20260101-000005.json", etapes={"tirer": "deja_fait"})
        (self.rapports / "apertus-20260101-000006.json").write_text("{")
        ouverts = [Path(c).name for c, _r in ai.rapports_ouverts()]
        self.assertEqual(
            ["apertus-20260101-000005.json", "apertus-20260101-000001.json"], ouverts
        )

    def test_une_course_vivante_est_ecartee(self):
        self.rapport(pid=4242, etapes={"tirer": "fait"})
        with mock.patch.object(ai, "course_vivante", return_value=True):
            ouverts, sortie = _muet(ai.rapports_ouverts)
        self.assertEqual([], ouverts)
        self.assertIn("EN COURS", sortie)

    def test_course_vivante_lit_la_ligne_de_commande(self):
        proc = self.maison / "proc"
        for pid, ligne in (
            (11, [b"python3", b"/x/long_test/apertus_install.py"]),
            (12, [b"python3", b"/x/test_longtest_apertus_install.py"]),
        ):
            (proc / str(pid)).mkdir(parents=True)
            (proc / str(pid) / "cmdline").write_bytes(b"\0".join(ligne) + b"\0")
        self.assertTrue(ai.course_vivante(11, proc=str(proc)))
        self.assertFalse(ai.course_vivante(12, proc=str(proc)))
        self.assertFalse(ai.course_vivante(13, proc=str(proc)))
        self.assertFalse(ai.course_vivante(0, proc=str(proc)))


class FauxSsh:
    """Un ssh qui ne lance rien : `poll` rend `codes` dans l'ordre."""

    def __init__(self, argv, codes=(None,), erreur=""):
        self.argv = argv
        self.codes = list(codes)
        self.stderr = io.StringIO(erreur)
        self.termine = False

    def poll(self):
        return self.codes.pop(0) if len(self.codes) > 1 else self.codes[0]

    def terminate(self):
        self.termine = True

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.termine = True


class LeTunnel(unittest.TestCase):
    def mener(self, codes, accepte, delai=5):
        vus = []

        def faux_popen(argv, **_k):
            vus.append(FauxSsh(argv, codes, "bind: Address already in use"))
            return vus[-1]

        with (
            mock.patch.object(ai.subprocess, "Popen", side_effect=faux_popen),
            mock.patch.object(ai, "port_libre", return_value=45678),
            mock.patch.object(ai, "accepte", side_effect=accepte),
            mock.patch.object(ai.time, "sleep"),
        ):
            resultat = ai.tunnel(HOTE, 11434, delai=delai)
        return resultat, vus

    def test_un_port_ephemere_et_exit_on_forward_failure(self):
        (proc, racine, erreur), vus = self.mener((None,), lambda port: port == 45678)
        self.assertEqual("", erreur)
        self.assertIs(vus[0], proc)
        self.assertEqual("http://127.0.0.1:45678", racine)
        argv = vus[0].argv
        self.assertIn("ExitOnForwardFailure=yes", argv)
        self.assertEqual("45678:127.0.0.1:11434", argv[argv.index("-L") + 1])

    def test_un_ssh_mort_fait_echouer(self):
        (proc, racine, erreur), vus = self.mener((255,), lambda port: True)
        self.assertIsNone(proc)
        self.assertEqual("", racine)
        self.assertIn("255", erreur)
        self.assertIn("Address already in use", erreur)

    def test_un_port_qui_n_ouvre_jamais(self):
        (proc, _racine, erreur), vus = self.mener((None,), lambda p: False, delai=0)
        self.assertIsNone(proc)
        self.assertIn("n'accepte rien", erreur)
        self.assertTrue(vus[0].termine)

    def test_ici_sans_tunnel(self):
        with mock.patch.object(ai.subprocess, "Popen", side_effect=_interdit):
            self.assertEqual((None, "http://127.0.0.1:11434", ""), ai.tunnel("", 11434))

    def test_le_port_libre_vient_du_noyau(self):
        port = ai.port_libre()
        self.assertGreater(port, 0)
        self.assertLess(port, 65536)


def _vivant(pid, attente=3.0):
    """Vrai si `pid` vit encore — zombie exclu — après `attente` secondes."""
    fin = time.monotonic() + attente
    while time.monotonic() < fin:
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
                etat = fh.read().rsplit(")", 1)[1].split()[0]
        except OSError:
            return False
        if etat == "Z":
            return False
        time.sleep(0.05)
    return True


def _reponses(tuyau, modele=(True, "4")):
    return {"tuyau": tuyau, "modele": modele}


class LeVerdict(unittest.TestCase):
    DISTILLE = apt.MODELES["mini-0.5b"]
    ENTIER = apt.MODELES["8b-q4"]

    def juger(self, reponses, modele):
        return _muet(ai.juger, reponses, modele)

    def test_tout_juste(self):
        code, _s = self.juger(_reponses((True, "Bonjour !")), self.ENTIER)
        self.assertEqual(0, code)

    def test_pas_de_reponse(self):
        code, sortie = self.juger(_reponses((False, "refused")), self.DISTILLE)
        self.assertEqual(1, code)
        self.assertIn("ne répond pas", sortie)

    def test_un_jeton_special_qui_fuit(self):
        code, sortie = self.juger(
            _reponses((True, "<|assistant_start|>Bonjour")), self.DISTILLE
        )
        self.assertEqual(1, code)
        self.assertIn("jetons spéciaux", sortie)

    def test_une_reponse_a_cote(self):
        code, sortie = self.juger(_reponses((True, "Salut.")), self.DISTILLE)
        self.assertEqual(1, code)
        self.assertIn("pas à ce qu'on lui demande", sortie)

    def test_un_distille_qui_compte_faux_passe(self):
        code, sortie = self.juger(
            _reponses((True, "Bonjour"), (True, "5")), self.DISTILLE
        )
        self.assertEqual(0, code)
        self.assertIn("distillé", sortie)

    def test_un_non_distille_qui_compte_faux_echoue(self):
        code, sortie = self.juger(
            _reponses((True, "Bonjour"), (False, "timeout")), self.ENTIER
        )
        self.assertEqual(1, code)
        self.assertIn("non distillé", sortie)


class LaCourse(AvecMaison):
    """principal() de bout en bout, étapes et sondes bouchonnées."""

    def mener(self, argv, tunnel=None, texte="Bonjour"):
        questions = []

        def faux_interroge(racine, reference, question):
            questions.append(racine)
            return True, texte if question == ai.SONDE_TUYAU[0] else "4"

        def faux_jouer(liste, depart=1, noter=None, sondes=None):
            noter("paquet", ai.DEJA_FAIT)
            noter("tirer", ai.FAIT)
            return 0

        with (
            mock.patch.object(ai, "jouer", side_effect=faux_jouer),
            mock.patch.object(ai, "demarrage_ollama", return_value=False),
            mock.patch.object(ai, "interroge", side_effect=faux_interroge),
            mock.patch.object(
                ai, "tunnel", side_effect=tunnel or (lambda h, p: (None, f"u{p}", ""))
            ),
        ):
            code, sortie = _muet(ai.principal, argv)
        return code, sortie, questions

    def test_le_rapport_dit_ce_qui_a_ete_pose(self):
        code, _sortie, questions = self.mener([])
        self.assertEqual(0, code)
        self.assertEqual(["u11434/v1"] * 2, questions)
        (chemin,) = self.rapports.glob("apertus-*.json")
        rapport = json.loads(chemin.read_text(encoding="utf-8"))
        self.assertEqual(ai.OUTIL, rapport["outil"])
        self.assertEqual({"demarrage": False}, rapport["avant"])
        self.assertEqual({"paquet": "deja_fait", "tirer": "fait"}, rapport["etapes"])
        self.assertEqual(REF_MINI, rapport["reference"])

    def test_un_jeton_qui_fuit_fait_echouer_la_course(self):
        code, _s, _q = self.mener([], texte="<|assistant_start|>Bonjour")
        self.assertEqual(1, code)

    def test_une_interruption_rend_130_et_garde_le_rapport(self):
        def interrompu(liste, depart=1, noter=None, sondes=None):
            noter("paquet", ai.ECHEC)
            raise KeyboardInterrupt

        with (
            mock.patch.object(ai, "jouer", side_effect=interrompu),
            mock.patch.object(ai, "demarrage_ollama", return_value=False),
            mock.patch.object(ai, "tunnel", side_effect=_interdit),
        ):
            code, sortie = _muet(ai.principal, [])
        self.assertEqual(130, code)
        self.assertIn("--detruire", sortie)
        (chemin,) = self.rapports.glob("apertus-*.json")
        rapport = json.loads(chemin.read_text(encoding="utf-8"))
        self.assertEqual({"paquet": "echec"}, rapport["etapes"])

    def test_la_course_note_le_port_que_la_sonde_retient(self):
        """Un port tenu par un autre serveur : la course sert sur le
        suivant, le note au rapport et y ouvre son tunnel."""

        def faux_lance(commande, montrer=True, delai=ai.DELAI_ETAPE):
            self.assertIn("seq 8000", commande)
            return 0, "8001\n"

        with mock.patch.object(ai, "lance", side_effect=faux_lance):
            code, _sortie, questions = self.mener(["--moteur", "vllm"])
        self.assertEqual(0, code)
        self.assertEqual(["u8001/v1"] * 2, questions)
        (chemin,) = self.rapports.glob("apertus-*.json")
        self.assertEqual(8001, json.loads(chemin.read_text(encoding="utf-8"))["port"])

    def test_sans_port_libre_la_course_ne_commence_pas(self):
        sortie_sonde = f"{apt.MARQUE_AUCUN_PORT}: 8000-8009\n"
        with mock.patch.object(ai, "lance", return_value=(1, sortie_sonde)):
            code, sortie, questions = self.mener(["--moteur", "vllm"])
        self.assertEqual(1, code)
        self.assertEqual([], questions)
        self.assertEqual([], list(self.rapports.glob("apertus-*.json")))

    def test_une_sonde_sans_curl_garde_le_port_par_defaut(self):
        sortie_sonde = f"{apt.MARQUE_OUTIL}: curl\n"
        with mock.patch.object(ai, "lance", return_value=(2, sortie_sonde)):
            port, dit = _muet(ai.choisir_port, ai.cible_de(""), "vllm", "8b-q4")
        self.assertEqual(8000, port)
        self.assertIn(f"{apt.MARQUE_OUTIL}: curl", dit)

    def test_un_tunnel_mort_ne_sonde_rien(self):
        code, sortie, questions = self.mener(
            ["--hote", HOTE], tunnel=lambda h, p: (None, "", "tunnel fermé")
        )
        self.assertEqual(1, code)
        self.assertEqual([], questions)
        self.assertIn("tunnel fermé", sortie)


class LesEtapes(unittest.TestCase):
    def etapes(self):
        return apt.etapes("ollama", "mini-0.5b", ai.cible_de(""))

    def test_un_delai_depasse_est_l_echec_de_l_etape(self):
        notes, delais = [], {}

        def faux_lance(commande, montrer=True, delai=ai.DELAI_ETAPE):
            if not montrer:
                return 1, ""
            delais[commande] = delai
            if "ollama pull" in commande:
                return ai.CODE_DELAI, "délai dépassé"
            return 0, ""

        with mock.patch.object(ai, "lance", side_effect=faux_lance):
            rang, sortie = _muet(
                ai.jouer,
                self.etapes(),
                noter=lambda c, s: notes.append((c, s)),
                sondes={"tirer": lambda: False},
            )
        cles = [e.cle for e in self.etapes()]
        self.assertEqual(cles.index("tirer") + 1, rang)
        self.assertIn(("tirer", ai.ECHEC), notes)
        self.assertIn(f"délai de {ai.DELAIS['tirer']} s dépassé", sortie)
        tirer = [c for c in delais if "ollama pull" in c][0]
        self.assertEqual(ai.DELAIS["tirer"], delais[tirer])

    def test_la_sonde_du_modele_decide(self):
        for present, statut, lance in (
            (True, ai.DEJA_FAIT, False),
            (None, ai.INCERTAIN, True),
            (False, ai.FAIT, True),
        ):
            with self.subTest(present=present):
                notes, lances = {}, []

                def faux_lance(commande, montrer=True, delai=0):
                    lances.append(commande)
                    return (0 if montrer else 1), ""

                with mock.patch.object(ai, "lance", side_effect=faux_lance):
                    _muet(
                        ai.jouer,
                        self.etapes(),
                        noter=notes.__setitem__,
                        sondes={"tirer": lambda p=present: p},
                    )
                self.assertEqual(statut, notes["tirer"])
                self.assertEqual(lance, any("ollama pull" in c for c in lances))

    def test_lance_tue_le_groupe_au_delai(self):
        """Un shell dont un descendant garde la sortie ouverte : sans le
        groupe tué, l'attente durerait autant que lui."""
        debut = time.monotonic()
        code, sortie = ai.lance("sleep 30 & sleep 30", montrer=False, delai=0.3)
        self.assertLess(time.monotonic() - debut, 10)
        self.assertEqual(ai.CODE_DELAI, code)
        self.assertIn("délai de 0.3 s dépassé", sortie)

    def test_une_etape_interrompue_est_notee(self):
        notes = []

        def faux_lance(commande, montrer=True, delai=0):
            if not montrer:
                return 1, ""
            if "ollama pull" in commande:
                raise KeyboardInterrupt
            return 0, ""

        with mock.patch.object(ai, "lance", side_effect=faux_lance):
            with self.assertRaises(KeyboardInterrupt):
                _muet(
                    ai.jouer,
                    self.etapes(),
                    noter=lambda c, s: notes.append((c, s)),
                    sondes={"tirer": lambda: False},
                )
        self.assertEqual(("tirer", ai.ECHEC), notes[-1])

    def test_lance_interrompu_ne_laisse_rien_tourner(self):
        """Un Ctrl-C pendant l'attente : l'étape tourne dans son propre
        groupe, que le Ctrl-C du terminal n'atteint pas. `lance` le relaie et
        tue le groupe — y compris une commande en arrière-plan, qui ignore
        SIGINT — avant de laisser remonter l'interruption."""
        with tempfile.TemporaryDirectory() as dossier:
            fichier = os.path.join(dossier, "pid")
            ancien = signal.signal(
                signal.SIGALRM, lambda *_a: (_ for _ in ()).throw(KeyboardInterrupt)
            )
            self.addCleanup(signal.signal, signal.SIGALRM, ancien)
            self.addCleanup(signal.setitimer, signal.ITIMER_REAL, 0)
            signal.setitimer(signal.ITIMER_REAL, 0.5)
            debut = time.monotonic()
            with (
                mock.patch.object(ai, "GRACE_INTERRUPTION", 0.2),
                self.assertRaises(KeyboardInterrupt),
            ):
                ai.lance(f"sleep 30 & echo $! > {fichier}; wait", montrer=False)
            self.assertLess(time.monotonic() - debut, 10)
            with open(fichier, encoding="utf-8") as fh:
                pid = int(fh.read())
        self.assertFalse(_vivant(pid), f"le processus {pid} survit à l'interruption")

    def test_lance_rend_le_code_et_la_sortie(self):
        code, sortie = ai.lance("echo dehors; echo erreur >&2; exit 3", montrer=False)
        self.assertEqual(3, code)
        self.assertIn("dehors", sortie)
        self.assertIn("erreur", sortie)


class LeMenu(unittest.TestCase):
    def setUp(self):
        from script.todo.todo import TODO

        self.todo = TODO.__new__(TODO)

    def test_le_menu_lance_le_plan_et_la_course(self):
        vus = []
        self.todo.fill_help_info = lambda choix: ""
        self.todo._longtest_run = lambda nom, args="", demander=None: vus.append(
            (nom, args)
        )
        with mock.patch(
            "script.todo.longtest_menu.click.prompt",
            side_effect=["24", "25", "0"],
        ):
            _muet(self.todo.prompt_execute_longtest)
        self.assertEqual(
            [("apertus_install.py", "--dry-run"), ("apertus_install.py", "")], vus
        )

    def test_les_libelles_et_les_questions_sont_traduits(self):
        from script.todo.longtest_menu import LongTestMenuMixin as L

        menu = (RACINE / "script/todo/longtest_menu.py").read_text(encoding="utf-8")
        cles = [
            "Apertus install on this machine: plan only (dry-run)",
            "Apertus install on this machine: run it",
        ]
        for cle in cles:
            self.assertIn(cle, menu)
        questions = [
            L._longtest_question(a, "apertus_install.py") for a in ("", "--detruire")
        ]
        self.assertEqual(2, len(set(questions)))
        self.assertNotIn(L._longtest_question(""), questions)
        for cle in cles + list(sum(questions, ())):
            with self.subTest(cle=cle):
                self.assertIn("fr", todo_i18n.TRANSLATIONS[cle])
                self.assertIn("en", todo_i18n.TRANSLATIONS[cle])
        avertissement = todo_i18n.TRANSLATIONS[questions[0][0]]
        self.assertIn("THIS machine", avertissement["en"])
        self.assertIn("CETTE machine", avertissement["fr"])
        self.assertIn("--hote", avertissement["en"])

    def test_le_defaire_du_menu_le_connait(self):
        from script.todo.longtest_menu import SCRIPTS_DEFAISABLES, SCRIPTS_DESCENTE

        self.assertIn("apertus_install.py", SCRIPTS_DEFAISABLES)
        # Aucune VM : il ne prend pas le verrou des descentes.
        self.assertNotIn("apertus_install.py", SCRIPTS_DESCENTE)

    def test_la_course_demande_le_plan_non(self):
        commandes = []
        self.todo.execute = mock.Mock()
        self.todo.execute.exec_command_live.side_effect = lambda cmd, **_k: (
            commandes.append(cmd)
        )
        with mock.patch(
            "script.todo.longtest_menu.click.confirm", return_value=False
        ) as confirm:
            _muet(self.todo._longtest_run, "apertus_install.py", "--dry-run")
            self.assertFalse(confirm.called)
            _muet(self.todo._longtest_run, "apertus_install.py", "")
            self.assertTrue(confirm.called)
        self.assertEqual(1, len(commandes))
        self.assertIn("--dry-run", commandes[0])


if __name__ == "__main__":
    unittest.main()
