#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""L'installateur du cache QEMU pose-t-il ce qu'il faut, et rien de plus ?

Ce script écrit des règles de pare-feu sur le pont de l'hôte. Une règle trop
large y prive la machine de son propre réseau, et une règle laissée derrière
un service arrêté envoie les VM vers un cache éteint. Les propriétés qui
empêchent ces deux pannes se lisent dans le texte du script et de l'unité, ce
qui se vérifie en secondes et sans toucher au pare-feu de la machine qui
exécute les tests.

Le jeu de règles lui-même est vérifié en Go, où il vit : voir
script/qemu_cache/rules_test.go. Ce test contrôle qu'il n'en existe pas de
seconde copie ici.
"""

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
SCRIPT = RACINE / "script" / "install" / "install_qemu_cache.sh"
SOURCES = RACINE / "script" / "qemu_cache"

# Le TMPDIR que voit « go test », à un chemin FIXE par compte. Go garde en
# cache le résultat d'un paquet tant que les variables que ses tests lisent
# ne changent pas, et t.TempDir() lit TMPDIR : le TMPDIR propre à chaque
# passage que pose le lanceur unitaire rendrait ce cache inutile, et la
# dizaine de secondes de « go test » serait payée à chaque passage.
# t.TempDir() supprime ce qu'il crée, et le répertoire de travail de « go »
# part avec lui : rien ne s'accumule ici.
TMP_GO = (
    Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    / "erplibre"
    / "go_test.tmp"
)


def env_go_test():
    """L'environnement de « go test » : TMPDIR à TMP_GO si ce répertoire
    peut être créé et écrit, l'environnement inchangé sinon. Sans TMP_GO,
    les tests tournent quand même, sans profiter du cache."""
    try:
        TMP_GO.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    if not os.access(TMP_GO, os.W_OK | os.X_OK):
        return None
    return dict(os.environ, TMPDIR=str(TMP_GO))


class TestScriptDInstallation(unittest.TestCase):
    def setUp(self):
        self.assertTrue(SCRIPT.is_file(), f"script absent : {SCRIPT}")
        self.texte = SCRIPT.read_text(encoding="utf-8")

    def test_syntaxe_bash(self):
        r = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_executable(self):
        self.assertTrue(
            SCRIPT.stat().st_mode & 0o111,
            "le script n'est pas exécutable : le menu l'appelle par bash, mais "
            "un opérateur le lance directement",
        )

    def test_refuse_de_tourner_sans_root(self):
        self.assertIn("check_root", self.texte)
        self.assertRegex(
            self.texte,
            r"EUID.*-ne 0",
            "rien ne vérifie que le script tourne en root",
        )

    def test_les_regles_ne_sont_pas_recopiees(self):
        """Les règles viennent du binaire, seule source que les tests Go
        vérifient. Une copie littérale ici dériverait en silence."""
        for motif in ("redirect to :", "REDIRECT --to-ports", "ip daddr !="):
            self.assertNotIn(
                motif,
                self.texte,
                f"le script porte une copie des règles ({motif!r}) : "
                "elles doivent sortir de --print-nft / --print-iptables",
            )
        self.assertIn("--print-nft", self.texte)
        self.assertIn("--print-iptables", self.texte)

    def test_go_verifie_avant_de_compiler(self):
        self.assertIn("GO_MIN_MAJOR", self.texte)
        self.assertIn("GO_MIN_MINOR", self.texte)
        self.assertIn(
            "go_assez_recent",
            self.texte,
            "la version de Go n'est pas contrôlée : un golang trop ancien "
            "échoue à la compilation avec un message qui ne le dit pas",
        )

    def test_compile_avant_de_toucher_au_systeme(self):
        """L'ordre compte : une compilation échouée ne doit laisser ni unité,
        ni règle, ni service à moitié posé. « set -e » y suffit, à condition
        que la compilation précède."""
        self.assertIn("set -e", self.texte)
        ordre = [
            self.texte.index("  compiler\n"),
            self.texte.index("  ecrire_unite\n"),
        ]
        self.assertLess(ordre[0], ordre[1], "l'unité est écrite avant la compilation")

    def test_sources_verifiees(self):
        self.assertIn(
            "go.mod",
            self.texte,
            "le script ne vérifie pas que les sources sont là",
        )


class TestUniteSystemd(unittest.TestCase):
    """L'unité telle qu'elle est ÉCRITE, et non telle qu'elle est écrite.

    Le heredoc est un gabarit : les règles y arrivent par substitution de
    commande, et le compte de service par une variable. Lire le gabarit
    reviendrait à vérifier autre chose que ce que systemd lira. La fonction
    est donc appelée pour de vrai, vers un fichier temporaire, avec les
    commandes du système neutralisées.
    """

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.unite_texte = cls._generer(nft=True)
        cls.unite_iptables = cls._generer(nft=False)

    @classmethod
    def _path_sans_nft(cls):
        """Le PATH courant, chaque répertoire qui porte un nft remplacé par
        un miroir : des liens vers tout ce qu'il contient, sauf nft.

        Retirer le répertoire entier ne convient pas : sur une distribution
        où /usr/sbin est fusionné dans /usr/bin, nft vit à côté de sed et
        de bash, qui partiraient avec lui."""
        chemins = []
        for i, d in enumerate(os.environ.get("PATH", "").split(os.pathsep)):
            if not d or not os.path.exists(os.path.join(d, "nft")):
                if d:
                    chemins.append(d)
                continue
            # Construit au premier appel, repris aux suivants.
            miroir = Path(cls.tmp) / f"path-sans-nft-{i}"
            if not miroir.exists():
                miroir.mkdir()
                for nom in os.listdir(d):
                    if nom != "nft":
                        (miroir / nom).symlink_to(os.path.join(d, nom))
            chemins.append(str(miroir))
        return chemins

    @classmethod
    def _generer(cls, nft):
        """L'unité qu'écrit ecrire_unite, nft présent ou non.

        L'installateur choisit nft quand « command -v nft » le trouve, et il
        tourne en root, dont le PATH porte /usr/sbin. Le test, lui, tourne
        sous un compte dont le PATH peut ne pas l'avoir : le choix se fixe
        donc ici, par un faux nft en tête du PATH, ou par un PATH où nft
        n'existe pas."""
        nom = "nft" if nft else "iptables"
        unit = Path(cls.tmp) / f"erplibre-go-qemu-cache-{nom}.service"
        chemins = cls._path_sans_nft()
        if nft:
            faux = Path(cls.tmp) / "bin-nft"
            faux.mkdir()
            (faux / "nft").write_text("#!/bin/sh\nexit 0\n")
            (faux / "nft").chmod(0o755)
            chemins.insert(0, str(faux))
        # Le script se termine par « main "$@" » : la ligne est retirée pour
        # pouvoir appeler UNE fonction sans rien installer. systemctl est
        # neutralisé, la machine de test n'ayant pas à recharger systemd.
        prelude = (
            # EL_SRC_DIR évite que la déduction du chemin des sources échoue :
            # « source <(...) » fait pointer BASH_SOURCE sur /dev/fd.
            f'export EL_SRC_DIR="{SOURCES}"\n'
            f'source <(sed "/^main \\"\\$@\\"/d" {SCRIPT})\n'
            "systemctl() { :; }\n"
            f'UNIT="{unit}"\n'
            "ecrire_unite\n"
        )
        # EL_PURGE_AGE et EL_MAX_SIZE définis, même vides, empêchent le
        # script de relire le fichier env d'un cache installé sur l'hôte.
        env = dict(
            os.environ,
            PATH=os.pathsep.join(chemins),
            EL_PURGE_AGE="",
            EL_MAX_SIZE="",
        )
        r = subprocess.run(
            [shutil.which("bash"), "-c", prelude],
            capture_output=True,
            text=True,
            env=env,
        )
        if r.returncode != 0 or not unit.is_file():
            raise AssertionError(
                f"l'unité n'a pas pu être générée : {r.stdout}{r.stderr}"
            )
        return unit.read_text(encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.unite = self.unite_texte

    def test_les_regles_partent_a_larret(self):
        """Sans cela, arrêter le cache laisse les VM détournées vers un port
        que plus personne n'écoute : elles perdent tout téléchargement."""
        self.assertIn("ExecStopPost=", self.unite)
        self.assertRegex(
            self.unite,
            r"ExecStopPost=\+",
            "le retrait des règles ne demande pas le privilège root",
        )
        self.assertIn("delete table ip erplibre_qemu_cache", self.unite)

    def test_sans_nft_les_regles_partent_par_iptables(self):
        """Sans nft, l'arrêt retire les règles iptables qu'il a posées, en
        rejouant leur liste avec -D au lieu de -A."""
        unite = self.unite_iptables
        self.assertRegex(unite, r"ExecStartPre=\+.*--print-iptables")
        self.assertIn("sed 's/ -A / -D /'", unite)
        self.assertNotIn("nft ", unite)

    def test_les_regles_sont_posees_en_root_seulement(self):
        """« + » fait tourner CETTE commande en root, alors que le service
        sert les fichiers sous un compte sans privilège."""
        self.assertRegex(self.unite, r"ExecStartPre=\+")
        self.assertRegex(self.unite, re.compile(r"^User=\S+$", re.M))
        self.assertNotRegex(
            self.unite,
            re.compile(r"^User=root$", re.M),
            "le service sert des fichiers en root alors qu'il n'en a pas besoin",
        )

    def test_durcissement(self):
        for directive in (
            "NoNewPrivileges=true",
            "ProtectSystem=strict",
            "ProtectHome=true",
        ):
            self.assertIn(directive, self.unite, f"{directive} manque")

    def test_les_repertoires_ecrivables_sont_declares(self):
        """ProtectSystem=strict rend tout le système en lecture seule : sans
        ReadWritePaths, le cache ne peut rien écrire et le service tourne en
        échouant sur chaque objet."""
        m = re.search(r"ReadWritePaths=(.+)", self.unite)
        self.assertIsNotNone(m, "ReadWritePaths manque")
        chemins = m.group(1)
        for attendu in (
            "/var/cache/erplibre_go_qemu_cache",
            "/var/lib/erplibre_go_qemu_cache",
            "/var/log/erplibre_go_qemu_cache.jsonl",
        ):
            self.assertIn(attendu, chemins, f"{attendu} n'est pas écrivable")

    def test_redemarre_apres_le_reseau(self):
        self.assertIn("After=network.target", self.unite)

    def test_aucun_chemin_de_compte_dans_lunite(self):
        """L'unité est un fichier système : y figer le checkout de celui qui a
        installé la casse dès que le dépôt bouge, et fait entrer un nom de
        compte dans /etc."""
        self.assertNotIn(
            "/home/",
            self.unite,
            "l'unité porte un chemin de compte",
        )
        self.assertNotIn("/root/", self.unite, "l'unité porte le compte root")


class TestNettoyageAutomatique(unittest.TestCase):
    """Le minuteur de nettoyage, tel qu'il est ÉCRIT, et les réglages qu'une
    réinstallation doit garder."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        unit = Path(cls.tmp) / "purge.service"
        timer = Path(cls.tmp) / "purge.timer"
        prelude = (
            f'export EL_SRC_DIR="{SOURCES}"\n'
            f'source <(sed "/^main \\"\\$@\\"/d" {SCRIPT})\n'
            "systemctl() { :; }\n"
            f'PURGE_UNIT="{unit}"\n'
            f'PURGE_TIMER="{timer}"\n'
            "ecrire_purge\n"
        )
        r = subprocess.run(["bash", "-c", prelude], capture_output=True, text=True)
        if r.returncode != 0 or not unit.is_file() or not timer.is_file():
            raise AssertionError(f"minuteur non généré : {r.stdout}{r.stderr}")
        cls.unite = unit.read_text(encoding="utf-8")
        cls.minuteur = timer.read_text(encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_rien_ne_part_tant_que_les_reglages_sont_vides(self):
        """Par défaut, manuel : chaque geste est gardé par son réglage."""
        self.assertIn('[ -n "$$EL_PURGE_AGE" ]', self.unite)
        self.assertIn('[ -n "$$EL_MAX_SIZE" ]', self.unite)

    def test_les_deux_nettoyages_sont_appeles(self):
        self.assertIn('--purge-older-than "$$EL_PURGE_AGE"', self.unite)
        self.assertIn('--purge-to-size "$$EL_MAX_SIZE"', self.unite)

    def test_les_variables_viennent_de_l_environnement_a_l_execution(self):
        """« $$ » dans l'unité : systemd rend un « $ » au shell. Un « $ » seul
        serait remplacé par systemd AVANT, à partir de rien."""
        self.assertIn("EnvironmentFile=", self.unite)
        self.assertNotRegex(self.unite, r"(?<!\$)\$EL_")

    def test_sous_le_compte_du_service_et_durci(self):
        self.assertRegex(self.unite, re.compile(r"^User=elqcache$", re.M))
        for directive in (
            "Type=oneshot",
            "NoNewPrivileges=true",
            "ProtectSystem=strict",
        ):
            self.assertIn(directive, self.unite)
        self.assertIn("/var/cache/erplibre_go_qemu_cache", self.unite)

    def test_le_minuteur_est_quotidien_et_rattrape_un_arret(self):
        self.assertIn("OnCalendar=daily", self.minuteur)
        self.assertIn("Persistent=true", self.minuteur)

    def test_une_reinstallation_garde_les_reglages(self):
        """Le fichier env est réécrit en entier : sans relecture, les réglages
        choisis depuis le menu disparaîtraient en silence."""
        conf = Path(self.tmp) / "conf"
        conf.mkdir(exist_ok=True)
        (conf / "env").write_text(
            "EL_PURGE_AGE=90j\nEL_MAX_SIZE=50G\n", encoding="utf-8"
        )

        def lire(env_extra):
            prelude = (
                f'export EL_SRC_DIR="{SOURCES}" EL_CONF_DIR="{conf}"\n'
                + env_extra
                + f'source <(sed "/^main \\"\\$@\\"/d" {SCRIPT})\n'
                'echo "$EL_PURGE_AGE|$EL_MAX_SIZE"\n'
            )
            return subprocess.run(
                ["bash", "-c", prelude], capture_output=True, text=True
            ).stdout.strip()

        self.assertEqual(lire(""), "90j|50G")
        self.assertEqual(lire("export EL_PURGE_AGE=\n"), "|50G")


class TestSourcesGo(unittest.TestCase):
    def test_module_present(self):
        self.assertTrue(
            (SOURCES / "go.mod").is_file(), "le module Go du cache est absent"
        )

    def test_binaire_non_versionne(self):
        """Un « go build » dans les sources y laisse un binaire de plusieurs
        mégaoctets : il ne doit pas pouvoir entrer dans un commit."""
        ignore = SOURCES / ".gitignore"
        self.assertTrue(ignore.is_file(), ".gitignore absent des sources Go")
        self.assertIn("erplibre_go_qemu_cache", ignore.read_text(encoding="utf-8"))

    @unittest.skipIf(
        shutil.which("go") is None,
        "Go absent : la suite unitaire doit rester lançable sans lui",
    )
    def test_go_test(self):
        r = subprocess.run(
            ["go", "test", "./..."],
            cwd=str(SOURCES),
            capture_output=True,
            text=True,
            env=env_go_test(),
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
