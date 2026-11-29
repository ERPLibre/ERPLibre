#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le socle commun des outils de TODO › Execute › Security.

Aucun outil n'est lancé ni téléchargé : la release GitHub est servie par
un `ouvrir()` factice qui rend, depuis la mémoire, un JSON de release, un
fichier de sommes et une archive construits ici. Le dépôt, l'outil et
l'hôte sont inventés.

L'ordre des voies d'installation est vérifié par le dialogue lui-même :
un paquet installé ou refusé arrête, un paquet introuvable dans les
dépôts passe à la release.
"""

import datetime
import hashlib
import http.client
import io
import json
import os
import shutil
import stat
import sys
import tarfile
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from unittest.mock import patch

from script.todo import security_tools as st

OUTIL = "outil-fictif"
DEPOT = "editeur-fictif/outil-fictif"
NOM_TAR = "outil-fictif_1.2.3_linux_amd64.tar.gz"
NOM_SOMMES = "outil-fictif_1.2.3_checksums.txt"
BINAIRE = b"#!/bin/sh\necho outil-fictif 1.2.3\n"
AUTRE_HEX = "ab" * 32


def _mode(chemin):
    return stat.S_IMODE(os.stat(chemin).st_mode)


def _tar_gz(membres):
    """Une archive tar.gz en mémoire ; `membres` : [(nom, octets)]."""
    tampon = io.BytesIO()
    with tarfile.open(fileobj=tampon, mode="w:gz") as tar:
        for nom, contenu in membres:
            info = tarfile.TarInfo(nom)
            info.size = len(contenu)
            info.mode = 0o755
            tar.addfile(info, io.BytesIO(contenu))
    return tampon.getvalue()


def _zip(membres):
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as zf:
        for nom, contenu in membres:
            zf.writestr(nom, contenu)
    return tampon.getvalue()


def _sha(octets):
    return hashlib.sha256(octets).hexdigest()


class _Ouvrir:
    """Un `ouvrir(url)` qui sert des octets depuis un dict et note chaque
    URL demandée, dans l'ordre."""

    def __init__(self, contenus):
        self.contenus = contenus
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        valeur = self.contenus[url]
        if isinstance(valeur, BaseException):
            raise valeur
        return io.BytesIO(valeur)


def _release(asset_nom=NOM_TAR, sommes_nom=NOM_SOMMES, extra=()):
    base = f"https://github.invalid/{DEPOT}/releases/download/v1.2.3/"
    noms = [asset_nom, sommes_nom, *extra]
    return {
        "tag_name": "v1.2.3",
        "assets": [
            {"name": n, "browser_download_url": base + n} for n in noms
        ],
    }


def _serveur(archive, texte_sommes, release=None):
    release = release or _release()
    urls = {a["name"]: a["browser_download_url"] for a in release["assets"]}
    return (
        _Ouvrir(
            {
                st.URL_API_RELEASE.format(DEPOT): json.dumps(release).encode(),
                urls[NOM_SOMMES]: texte_sommes.encode(),
                urls[NOM_TAR]: archive,
            }
        ),
        urls,
    )


class _TempCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test_security_tools_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        ancien = os.umask(0o022)
        self.addCleanup(os.umask, ancien)


class TestSuffixeSur(unittest.TestCase):
    CAS = (
        "a/b",
        "../../etc/passwd",
        "/",
        "..",
        "....",
        "._._.",
        "",
        None,
        "hote-imaginaire.invalid:2222",
        "chemin avec espaces/et\\barres",
        "accentué/é",
        "x" * 300,
        "/" * 300,
    )

    def test_aucun_separateur_ne_survit_et_jamais_vide(self):
        for texte in self.CAS:
            propre = st.suffixe_sur(texte)
            self.assertTrue(propre, repr(texte))
            self.assertNotIn("/", propre, repr(texte))
            self.assertNotIn(os.sep, propre, repr(texte))
            self.assertNotIn(propre, (".", ".."), repr(texte))
            self.assertLessEqual(len(propre), 80, repr(texte))
            self.assertRegex(propre, r"\A[A-Za-z0-9_.-]+\Z", repr(texte))

    def test_un_hote_et_un_port_restent_lisibles(self):
        self.assertEqual(
            st.suffixe_sur("hote-imaginaire.invalid:2222"),
            "hote-imaginaire.invalid_2222",
        )

    def test_le_dossier_reste_sous_son_parent(self):
        parent = os.path.join(self.id(), "parent")
        for texte in self.CAS:
            chemin = os.path.join(parent, st.nom_dossier(texte))
            self.assertEqual(os.path.dirname(chemin), parent, repr(texte))


class TestNomDossier(unittest.TestCase):
    def test_format(self):
        moment = datetime.datetime(2026, 1, 2, 3, 4, 5)
        self.assertEqual(
            st.nom_dossier("depot", maintenant=moment),
            "20260102-030405_depot",
        )

    def test_ordre_alphabetique_egale_ordre_chronologique(self):
        moments = [
            datetime.datetime(2026, 12, 1, 0, 0, 0),
            datetime.datetime(2026, 2, 1, 23, 59, 59),
            datetime.datetime(2025, 12, 31, 23, 59, 59),
            datetime.datetime(2026, 2, 1, 9, 0, 0),
            datetime.datetime(2026, 2, 10, 0, 0, 0),
        ]
        noms = [st.nom_dossier("zzz", maintenant=m) for m in moments]
        noms_par_date = [
            st.nom_dossier("zzz", maintenant=m) for m in sorted(moments)
        ]
        self.assertEqual(sorted(noms), noms_par_date)

    def test_le_suffixe_ne_change_pas_l_ordre(self):
        tot = datetime.datetime(2026, 1, 1, 0, 0, 0)
        tard = datetime.datetime(2026, 1, 1, 0, 0, 1)
        noms = [
            st.nom_dossier("zzzz", maintenant=tot),
            st.nom_dossier("aaaa", maintenant=tard),
        ]
        self.assertEqual(sorted(noms), noms)


class TestCreerDossier(_TempCase):
    MOMENT = datetime.datetime(2026, 1, 2, 3, 4, 5)

    def test_dossier_et_parent_en_0700(self):
        chemin = st.creer_dossier(
            OUTIL, "depot", base=self.tmp, maintenant=self.MOMENT
        )
        attendu = os.path.join(
            self.tmp,
            "private",
            "security",
            OUTIL,
            "20260102-030405_depot",
        )
        self.assertEqual(chemin, attendu)
        self.assertTrue(os.path.isdir(chemin))
        self.assertEqual(_mode(chemin), 0o700)
        self.assertEqual(_mode(os.path.dirname(chemin)), 0o700)

    def test_refuse_un_dossier_existant(self):
        st.creer_dossier(OUTIL, "depot", base=self.tmp, maintenant=self.MOMENT)
        with self.assertRaises(OSError):
            st.creer_dossier(
                OUTIL, "depot", base=self.tmp, maintenant=self.MOMENT
            )

    def test_un_suffixe_hostile_reste_dans_le_dossier_de_l_outil(self):
        chemin = st.creer_dossier(
            OUTIL, "../../../x", base=self.tmp, maintenant=self.MOMENT
        )
        self.assertEqual(
            os.path.dirname(chemin), st.dossier_rapports(OUTIL, self.tmp)
        )


class TestEcrirePrive(_TempCase):
    def test_fichier_neuf_en_0600(self):
        os.umask(0)
        chemin = os.path.join(self.tmp, "rapport.json")
        st.ecrire_prive(chemin, '{"é": 1}')
        self.assertEqual(_mode(chemin), 0o600)
        with open(chemin, encoding="utf-8") as fichier:
            self.assertEqual(fichier.read(), '{"é": 1}')

    def test_remplace_le_contenu(self):
        chemin = os.path.join(self.tmp, "rapport.txt")
        st.ecrire_prive(chemin, "un contenu long")
        st.ecrire_prive(chemin, "court")
        with open(chemin, encoding="utf-8") as fichier:
            self.assertEqual(fichier.read(), "court")

    def test_un_fichier_existant_lisible_revient_a_0600(self):
        chemin = os.path.join(self.tmp, "rapport.txt")
        with open(chemin, "w", encoding="utf-8") as fichier:
            fichier.write("ancien")
        os.chmod(chemin, 0o644)
        st.ecrire_prive(chemin, "secret")
        self.assertEqual(_mode(chemin), 0o600)

    def test_proteger(self):
        chemin = os.path.join(self.tmp, "sortie.json")
        with open(chemin, "w", encoding="utf-8") as fichier:
            fichier.write("{}")
        os.chmod(chemin, 0o644)
        st.proteger(chemin)
        self.assertEqual(_mode(chemin), 0o600)
        st.proteger(os.path.join(self.tmp, "absent.json"))


class TestExecutionsConnues(_TempCase):
    def test_la_plus_recente_d_abord_et_seulement_celles_qui_portent(self):
        parent = st.dossier_rapports(OUTIL, base=self.tmp)
        noms = [
            "20260301-000000_b",
            "20260101-000000_a",
            "20261201-000000_c",
            "20260601-000000_sans_rapport",
        ]
        for nom in noms:
            os.makedirs(os.path.join(parent, nom))
            if "sans_rapport" not in nom:
                st.ecrire_prive(os.path.join(parent, nom, "rapport.json"), "")
        st.ecrire_prive(os.path.join(parent, "rapport.json"), "")
        os.makedirs(os.path.join(parent, "20260701-000000_d", "rapport.json"))
        self.assertEqual(
            st.executions_connues(OUTIL, "rapport.json", base=self.tmp),
            [
                os.path.join(parent, "20261201-000000_c"),
                os.path.join(parent, "20260301-000000_b"),
                os.path.join(parent, "20260101-000000_a"),
            ],
        )

    def test_aucun_dossier(self):
        self.assertEqual(
            st.executions_connues(OUTIL, "rapport.json", base=self.tmp), []
        )


class TestVersion(unittest.TestCase):
    def test_lectures(self):
        cas = {
            "outil-fictif version 8.18.2": (8, 18, 2),
            "v1.9": (1, 9),
            "OpenSSH_9.6p1, OpenSSL 3.0.13": (9, 6),
            "1.2.3.4": (1, 2, 3),
            "outil 10.0.0-rc1": (10, 0, 0),
        }
        for texte, attendu in cas.items():
            self.assertEqual(st.version(texte), attendu, texte)

    def test_rien_a_lire(self):
        for texte in ("", None, "aucune version", "v1", "1."):
            self.assertIsNone(st.version(texte), repr(texte))

    def test_comparaison(self):
        self.assertLess(st.version("8.9.0"), st.version("8.18.2"))


class TestSortie(unittest.TestCase):
    def test_commande_introuvable_ou_trop_longue(self):
        import subprocess

        for erreur in (
            FileNotFoundError("absent"),
            subprocess.TimeoutExpired(["outil-fictif"], 1),
        ):
            with patch.object(st.subprocess, "run", side_effect=erreur):
                self.assertEqual(st.sortie(["outil-fictif"]), (127, ""))

    def test_code_et_stdout(self):
        class Fini:
            returncode = 3
            stdout = None

        with patch.object(st.subprocess, "run", return_value=Fini()):
            self.assertEqual(st.sortie(["outil-fictif"]), (3, ""))


class TestBinaire(_TempCase):
    def _executable(self, dossier, nom=OUTIL, mode=0o755):
        os.makedirs(dossier, exist_ok=True)
        chemin = os.path.join(dossier, nom)
        with open(chemin, "wb") as fichier:
            fichier.write(BINAIRE)
        os.chmod(chemin, mode)
        return chemin

    def _binaire(self, replis=()):
        home = os.path.join(self.tmp, "home")
        base = os.path.join(self.tmp, "depot")
        with patch.dict(os.environ, {"HOME": home}):
            return st.binaire(
                OUTIL, which=lambda nom: None, base=base, replis=replis
            )

    def test_le_path_d_abord(self):
        self._executable(os.path.join(self.tmp, "home", ".local", "bin"))
        trouve = st.binaire(
            OUTIL, which=lambda nom: f"/chemin/du/path/{nom}", base=self.tmp
        )
        self.assertEqual(trouve, f"/chemin/du/path/{OUTIL}")

    def test_local_bin_via_home(self):
        attendu = self._executable(
            os.path.join(self.tmp, "home", ".local", "bin")
        )
        self._executable(os.path.join(self.tmp, "depot", st.NOM_VENV, "bin"))
        self.assertEqual(self._binaire(), attendu)

    def test_local_bin_via_expanduser(self):
        dossier = os.path.join(self.tmp, "ailleurs", ".local", "bin")
        attendu = self._executable(dossier)
        reel = os.path.expanduser

        def expanduser(chemin):
            if chemin.startswith("~"):
                return os.path.join(self.tmp, "ailleurs") + chemin[1:]
            return reel(chemin)

        with patch.object(st.os.path, "expanduser", side_effect=expanduser):
            trouve = st.binaire(
                OUTIL, which=lambda nom: None, base=self.tmp, replis=()
            )
        self.assertEqual(trouve, attendu)

    def test_venv_dedie(self):
        attendu = self._executable(
            os.path.join(self.tmp, "depot", st.NOM_VENV, "bin")
        )
        self.assertEqual(self._binaire(), attendu)

    def test_sbin_en_dernier(self):
        sbin = os.path.join(self.tmp, "sbin")
        attendu = self._executable(sbin)
        self.assertEqual(self._binaire(replis=(sbin,)), attendu)

    def test_un_fichier_non_executable_ne_compte_pas(self):
        self._executable(
            os.path.join(self.tmp, "home", ".local", "bin"), mode=0o644
        )
        os.makedirs(os.path.join(self.tmp, "depot", st.NOM_VENV, "bin", OUTIL))
        self.assertIsNone(self._binaire())

    def test_nulle_part(self):
        self.assertIsNone(self._binaire(replis=(self.tmp,)))


class TestPlanPaquets(unittest.TestCase):
    PAQUETS = {"apt-get": ["outil-fictif"], "pacman": ["outil-fictif-bin"]}

    def test_darwin_avec_brew(self):
        self.assertEqual(
            st.plan_paquets(
                self.PAQUETS,
                brew="outil-fictif",
                plateforme="darwin",
                which=lambda nom: "/opt/homebrew/bin/brew",
            ),
            [["brew", "install", "outil-fictif"]],
        )

    def test_darwin_sans_brew(self):
        self.assertEqual(
            st.plan_paquets(
                self.PAQUETS,
                brew="outil-fictif",
                plateforme="darwin",
                which=lambda nom: None,
            ),
            [],
        )

    def test_darwin_sans_formule(self):
        self.assertEqual(
            st.plan_paquets(
                self.PAQUETS,
                brew=None,
                plateforme="darwin",
                which=lambda nom: "/opt/homebrew/bin/brew",
            ),
            [],
        )

    def test_famille_connue(self):
        self.assertEqual(
            st.plan_paquets(
                self.PAQUETS, famille="apt-get", plateforme="linux"
            ),
            [
                ["sudo", "apt-get", "update"],
                ["sudo", "apt-get", "install", "-y", "outil-fictif"],
            ],
        )

    def test_famille_absente_du_dict(self):
        for famille in ("dnf", "zypper"):
            self.assertEqual(
                st.plan_paquets(
                    self.PAQUETS, famille=famille, plateforme="linux"
                ),
                [],
                famille,
            )

    def test_famille_a_liste_vide(self):
        self.assertEqual(
            st.plan_paquets({"dnf": []}, famille="dnf", plateforme="linux"),
            [],
        )

    def test_aucune_famille(self):
        with patch.object(st.todo_install, "family", return_value=None):
            self.assertEqual(
                st.plan_paquets(self.PAQUETS, plateforme="linux"), []
            )


class TestSystemeEtArch(unittest.TestCase):
    def test_correspondances(self):
        cas = {
            ("linux", "x86_64"): ("linux", "amd64"),
            ("linux", "amd64"): ("linux", "amd64"),
            ("linux", "aarch64"): ("linux", "arm64"),
            ("linux", "AARCH64"): ("linux", "arm64"),
            ("darwin", "arm64"): ("darwin", "arm64"),
            ("darwin", "x86_64"): ("darwin", "amd64"),
        }
        for (plateforme, machine), attendu in cas.items():
            self.assertEqual(
                st.systeme_et_arch(plateforme, machine), attendu, machine
            )

    def test_sans_release_attendue(self):
        for plateforme, machine in (
            ("win32", "x86_64"),
            ("freebsd14", "amd64"),
            ("linux", "armv7l"),
            ("linux", "i686"),
            ("linux", "riscv64"),
        ):
            self.assertIsNone(
                st.systeme_et_arch(plateforme, machine), plateforme + machine
            )


class TestChoisirAssets(unittest.TestCase):
    MOTIF = r"outil-fictif_[\d.]+_linux_amd64\.tar\.gz"
    MOTIF_SOMMES = r"outil-fictif_[\d.]+_checksums\.txt"

    def test_un_seul_de_chaque(self):
        release = _release(
            extra=(
                "outil-fictif_1.2.3_linux_arm64.tar.gz",
                "outil-fictif_1.2.3_linux_amd64.tar.gz.sig",
            )
        )
        asset, sommes = st.choisir_assets(
            release, self.MOTIF, self.MOTIF_SOMMES
        )
        self.assertEqual(asset["name"], NOM_TAR)
        self.assertEqual(sommes["name"], NOM_SOMMES)

    def test_deux_candidats(self):
        release = _release(extra=("outil-fictif_9.9.9_linux_amd64.tar.gz",))
        with self.assertRaises(LookupError):
            st.choisir_assets(release, self.MOTIF, self.MOTIF_SOMMES)

    def test_aucun_candidat(self):
        with self.assertRaises(LookupError):
            st.choisir_assets(
                _release(sommes_nom="SHA256SUMS"),
                self.MOTIF,
                self.MOTIF_SOMMES,
            )
        with self.assertRaises(LookupError):
            st.choisir_assets({}, self.MOTIF, self.MOTIF_SOMMES)

    def test_le_motif_doit_couvrir_tout_le_nom(self):
        with self.assertRaises(LookupError):
            st.choisir_assets(_release(), r"outil-fictif", self.MOTIF_SOMMES)


class TestSommeAttendue(unittest.TestCase):
    def test_deux_formats_de_sha256sum(self):
        hexa = _sha(b"x")
        for ligne in (f"{hexa}  {NOM_TAR}", f"{hexa} *{NOM_TAR}"):
            texte = f"{AUTRE_HEX}  autre.tar.gz\n{ligne}\n"
            self.assertEqual(st.somme_attendue(texte, NOM_TAR), hexa, ligne)

    def test_majuscules_ramenees_en_minuscules(self):
        hexa = _sha(b"x")
        texte = f"{hexa.upper()}  {NOM_TAR}\n"
        self.assertEqual(st.somme_attendue(texte, NOM_TAR), hexa)

    def test_hex_invalide_refuse(self):
        for mauvais in (
            "z" * 64,
            "a" * 63,
            "a" * 65,
            "a" * 40,
            "",
        ):
            texte = f"{mauvais}  {NOM_TAR}\n"
            self.assertIsNone(st.somme_attendue(texte, NOM_TAR), mauvais)

    def test_nom_exact_seulement(self):
        texte = (
            f"{AUTRE_HEX}  {NOM_TAR}.sig\n"
            f"{AUTRE_HEX}  ./{NOM_TAR}\n"
            f"{AUTRE_HEX}  {NOM_TAR} en trop\n"
        )
        self.assertIsNone(st.somme_attendue(texte, NOM_TAR))
        self.assertIsNone(st.somme_attendue("", NOM_TAR))


class TestExtraireBinaire(_TempCase):
    def _archive(self, octets, nom="asset"):
        chemin = os.path.join(self.tmp, nom)
        with open(chemin, "wb") as fichier:
            fichier.write(octets)
        return chemin

    def _lire(self, chemin):
        with open(chemin, "rb") as fichier:
            return fichier.read()

    def test_tar_gz_par_nom_de_base(self):
        archive = self._archive(
            _tar_gz(
                [
                    ("outil-fictif_1.2.3/README.md", b"lisez-moi"),
                    ("outil-fictif_1.2.3/outil-fictif", BINAIRE),
                ]
            )
        )
        destination = os.path.join(self.tmp, "sortie")
        st.extraire_binaire(archive, NOM_TAR, OUTIL, destination)
        self.assertEqual(self._lire(destination), BINAIRE)

    def test_tgz(self):
        archive = self._archive(_tar_gz([(OUTIL, BINAIRE)]))
        destination = os.path.join(self.tmp, "sortie")
        st.extraire_binaire(archive, "outil.tgz", OUTIL, destination)
        self.assertEqual(self._lire(destination), BINAIRE)

    def test_un_membre_en_point_point_ne_sort_jamais(self):
        travail = os.path.join(self.tmp, "a", "b")
        os.makedirs(travail)
        archive = os.path.join(travail, "asset")
        with open(archive, "wb") as fichier:
            fichier.write(
                _tar_gz(
                    [
                        (f"../{OUTIL}", BINAIRE),
                        (f"../../../{OUTIL}-evil", b"evil"),
                    ]
                )
            )
        destination = os.path.join(travail, "sortie")
        st.extraire_binaire(archive, NOM_TAR, OUTIL, destination)
        self.assertEqual(self._lire(destination), BINAIRE)
        self.assertEqual(sorted(os.listdir(travail)), ["asset", "sortie"])
        self.assertEqual(os.listdir(os.path.join(self.tmp, "a")), ["b"])
        self.assertEqual(sorted(os.listdir(self.tmp)), ["a"])

    def test_un_lien_symbolique_n_est_pas_le_binaire(self):
        tampon = io.BytesIO()
        with tarfile.open(fileobj=tampon, mode="w:gz") as tar:
            lien = tarfile.TarInfo(OUTIL)
            lien.type = tarfile.SYMTYPE
            lien.linkname = "/bin/sh"
            tar.addfile(lien)
        archive = self._archive(tampon.getvalue())
        with self.assertRaises(LookupError):
            st.extraire_binaire(
                archive, NOM_TAR, OUTIL, os.path.join(self.tmp, "sortie")
            )

    def test_zip(self):
        archive = self._archive(
            _zip([("dossier/", b""), (f"dossier/{OUTIL}", BINAIRE)])
        )
        destination = os.path.join(self.tmp, "sortie")
        st.extraire_binaire(archive, "outil.zip", OUTIL, destination)
        self.assertEqual(self._lire(destination), BINAIRE)

    def test_binaire_brut(self):
        archive = self._archive(BINAIRE)
        destination = os.path.join(self.tmp, "sortie")
        st.extraire_binaire(
            archive, "outil-fictif_linux_amd64", OUTIL, destination
        )
        self.assertEqual(self._lire(destination), BINAIRE)

    def test_absent(self):
        destination = os.path.join(self.tmp, "sortie")
        for octets, nom in (
            (_tar_gz([("autre", BINAIRE)]), NOM_TAR),
            (_zip([("autre", BINAIRE)]), "outil.zip"),
        ):
            archive = self._archive(octets)
            with self.assertRaises(LookupError, msg=nom):
                st.extraire_binaire(archive, nom, OUTIL, destination)
        self.assertFalse(os.path.exists(destination))

    def test_une_archive_d_un_autre_format_n_est_pas_le_binaire(self):
        """Un .tar.xz est soit ouvert, soit refusé ; jamais posé tel quel
        comme s'il était l'exécutable."""
        tampon = io.BytesIO()
        with tarfile.open(fileobj=tampon, mode="w:xz") as tar:
            info = tarfile.TarInfo(OUTIL)
            info.size = len(BINAIRE)
            tar.addfile(info, io.BytesIO(BINAIRE))
        archive = self._archive(tampon.getvalue())
        destination = os.path.join(self.tmp, "sortie")
        try:
            st.extraire_binaire(
                archive, "outil-fictif_linux_amd64.tar.xz", OUTIL, destination
            )
        except (LookupError, ValueError):
            self.assertFalse(os.path.exists(destination))
        else:
            self.assertEqual(self._lire(destination), BINAIRE)


class TestInstallerRelease(_TempCase):
    MOTIF = r"outil-fictif_[\d.]+_linux_amd64\.tar\.gz"
    MOTIF_SOMMES = r"outil-fictif_[\d.]+_checksums\.txt"

    def setUp(self):
        super().setUp()
        self.archive = _tar_gz([(f"outil-fictif_1.2.3/{OUTIL}", BINAIRE)])
        self.dossier = os.path.join(self.tmp, "bin")

    def _installer(self, ouvrir):
        return st.installer_release(
            DEPOT,
            self.MOTIF,
            self.MOTIF_SOMMES,
            OUTIL,
            ouvrir=ouvrir,
            dossier=self.dossier,
        )

    def _ancien(self):
        os.makedirs(self.dossier)
        chemin = os.path.join(self.dossier, OUTIL)
        with open(chemin, "wb") as fichier:
            fichier.write(b"ancien")
        os.chmod(chemin, 0o755)
        return chemin

    def _intact(self, chemin):
        with open(chemin, "rb") as fichier:
            self.assertEqual(fichier.read(), b"ancien")
        self.assertEqual(os.listdir(self.dossier), [OUTIL])

    def test_succes(self):
        sommes = f"{AUTRE_HEX}  autre\n{_sha(self.archive)}  {NOM_TAR}\n"
        ouvrir, urls = _serveur(self.archive, sommes)
        chemin = self._installer(ouvrir)
        self.assertEqual(chemin, os.path.join(self.dossier, OUTIL))
        with open(chemin, "rb") as fichier:
            self.assertEqual(fichier.read(), BINAIRE)
        self.assertEqual(_mode(chemin), 0o755)
        self.assertEqual(os.listdir(self.dossier), [OUTIL])
        self.assertEqual(
            ouvrir.urls,
            [
                st.URL_API_RELEASE.format(DEPOT),
                urls[NOM_SOMMES],
                urls[NOM_TAR],
            ],
        )

    def test_remplace_l_ancien_binaire(self):
        self._ancien()
        sommes = f"{_sha(self.archive)} *{NOM_TAR}\n"
        ouvrir, _ = _serveur(self.archive, sommes)
        chemin = self._installer(ouvrir)
        with open(chemin, "rb") as fichier:
            self.assertEqual(fichier.read(), BINAIRE)
        self.assertEqual(os.listdir(self.dossier), [OUTIL])

    def test_somme_differente_laisse_la_destination_intacte(self):
        ancien = self._ancien()
        ouvrir, _ = _serveur(self.archive, f"{AUTRE_HEX}  {NOM_TAR}\n")
        with self.assertRaises(ValueError):
            self._installer(ouvrir)
        self._intact(ancien)

    def test_somme_differente_ne_cree_pas_le_dossier(self):
        ouvrir, _ = _serveur(self.archive, f"{AUTRE_HEX}  {NOM_TAR}\n")
        with self.assertRaises(ValueError):
            self._installer(ouvrir)
        self.assertFalse(os.path.exists(self.dossier))

    def test_ligne_de_somme_absente(self):
        ancien = self._ancien()
        ouvrir, urls = _serveur(self.archive, f"{AUTRE_HEX}  autre\n")
        with self.assertRaises(ValueError):
            self._installer(ouvrir)
        self.assertNotIn(urls[NOM_TAR], ouvrir.urls)
        self._intact(ancien)

    def test_asset_trop_gros(self):
        ancien = self._ancien()
        ouvrir, _ = _serveur(self.archive, f"{_sha(self.archive)}  {NOM_TAR}")
        with patch.object(st, "TAILLE_MAX_ASSET", 10):
            with self.assertRaises(ValueError):
                self._installer(ouvrir)
        self._intact(ancien)

    def test_binaire_absent_de_l_archive(self):
        ancien = self._ancien()
        archive = _tar_gz([("outil-fictif_1.2.3/README.md", b"lisez-moi")])
        ouvrir, _ = _serveur(archive, f"{_sha(archive)}  {NOM_TAR}\n")
        with self.assertRaises(LookupError):
            self._installer(ouvrir)
        self._intact(ancien)

    def test_aucun_asset_pour_ce_systeme(self):
        release = _release(extra=("outil-fictif_9.9.9_linux_amd64.tar.gz",))
        ouvrir, _ = _serveur(self.archive, "", release=release)
        with self.assertRaises(LookupError):
            self._installer(ouvrir)
        self.assertFalse(os.path.exists(self.dossier))

    def test_archive_illisible_ou_coupee_leve_une_erreur_annoncee(self):
        """La docstring promet OSError, ValueError ou LookupError : ce sont
        les seules que le dialogue rattrape."""
        illisible = b"pas une archive gzip"
        ouvrir, _ = _serveur(illisible, f"{_sha(illisible)}  {NOM_TAR}\n")
        with self.assertRaises((OSError, ValueError, LookupError)):
            self._installer(ouvrir)

        class Coupee(io.BytesIO):
            def read(self, *args):
                raise http.client.IncompleteRead(b"", 10)

        ouvrir, urls = _serveur(
            self.archive, f"{_sha(self.archive)}  {NOM_TAR}\n"
        )

        def ouvrir_coupe(url):
            return Coupee() if url == urls[NOM_TAR] else ouvrir(url)

        with self.assertRaises((OSError, ValueError, LookupError)):
            self._installer(ouvrir_coupe)
        self.assertFalse(os.path.exists(self.dossier))


class _Hote(st.SecurityToolMixin):
    """L'hôte minimal du mixin : `_is_yes_default_yes` comme le CLI."""

    def __init__(self):
        self.execute = None

    @staticmethod
    def _is_yes_default_yes(reponse):
        return reponse.strip().lower() in ("", "y", "yes", "o", "oui")


class TestSecuChoisir(unittest.TestCase):
    ELEMENTS = ["premier", "deuxième", "troisième"]

    def _choisir(self, reponse, elements=None, defaut=0):
        invites = []

        def saisir(invite):
            invites.append(invite)
            return reponse

        tampon = io.StringIO()
        with patch("builtins.input", side_effect=saisir), redirect_stdout(
            tampon
        ):
            choix = _Hote()._secu_choisir(
                self.ELEMENTS if elements is None else elements,
                "Lequel ? [%s] ",
                defaut=defaut,
            )
        return choix, invites, tampon.getvalue()

    def test_entree_seule_prend_le_defaut(self):
        choix, invites, _ = self._choisir("", defaut=1)
        self.assertEqual(choix, 1)
        self.assertEqual(invites, ["💬 Lequel ? [2] "])

    def test_defaut_ramene_dans_la_liste(self):
        choix, invites, _ = self._choisir("", defaut=10)
        self.assertEqual(choix, 2)
        self.assertEqual(invites, ["💬 Lequel ? [3] "])

    def test_numero_valide(self):
        self.assertEqual(self._choisir("3")[0], 2)
        self.assertEqual(self._choisir("  1 ")[0], 0)

    def test_hors_bornes_ou_illisible(self):
        for reponse in ("0", "4", "-1", "abc", "1.5"):
            choix, _, sortie = self._choisir(reponse)
            self.assertIsNone(choix, reponse)
            self.assertIn(reponse, sortie)

    def test_un_chiffre_unicode_ne_plante_pas(self):
        self.assertIsNone(self._choisir("²")[0])

    def test_liste_vide_sans_question(self):
        choix, invites, _ = self._choisir("1", elements=[])
        self.assertIsNone(choix)
        self.assertEqual(invites, [])


class TestOrdreDesVoies(unittest.TestCase):
    INSTALLATION = st.Installation(
        OUTIL,
        OUTIL,
        paquets={"pacman": [OUTIL]},
        release=(DEPOT, lambda systeme, arch: ("motif", "sommes")),
        url="https://projet-fictif.invalid",
    )

    def _installer(self, code_paquet, binaire_apres):
        hote = _Hote()
        with patch.object(
            st, "plan_paquets", return_value=[["sudo", "pacman", OUTIL]]
        ), patch.object(
            st.todo_install, "ask_and_install", return_value=code_paquet
        ), patch.object(
            st, "binaire", return_value=binaire_apres
        ), patch.object(
            st, "systeme_et_arch", return_value=("linux", "amd64")
        ), patch.object(
            hote, "_secu_installer_release", return_value="/release/outil"
        ) as release, redirect_stdout(
            io.StringIO()
        ):
            chemin = hote._secu_installer(self.INSTALLATION)
        return chemin, release

    def test_paquet_pose_arrete(self):
        chemin, release = self._installer(0, "/usr/bin/outil")
        self.assertEqual(chemin, "/usr/bin/outil")
        release.assert_not_called()

    def test_paquet_refuse_arrete(self):
        chemin, release = self._installer(None, None)
        self.assertIsNone(chemin)
        release.assert_not_called()

    def test_paquet_introuvable_passe_a_la_release(self):
        chemin, release = self._installer(100, None)
        self.assertEqual(chemin, "/release/outil")
        release.assert_called_once()


class TestSecuInstallerRelease(unittest.TestCase):
    INSTALLATION = st.Installation(
        OUTIL,
        OUTIL,
        release=(DEPOT, lambda systeme, arch: ("motif", "sommes")),
        url="https://projet-fictif.invalid",
    )

    def _lancer(self, reponse, effet):
        tampon = io.StringIO()
        with patch("builtins.input", return_value=reponse), patch.object(
            st, "installer_release", side_effect=effet
        ) as installer, patch.object(
            st, "dans_le_path", return_value=True
        ), redirect_stdout(
            tampon
        ):
            chemin = _Hote()._secu_installer_release(
                self.INSTALLATION, ("linux", "amd64")
            )
        return chemin, installer, tampon.getvalue()

    def test_refus(self):
        chemin, installer, _ = self._lancer("n", lambda *a: "/x")
        self.assertIsNone(chemin)
        installer.assert_not_called()

    def test_succes(self):
        chemin, installer, _ = self._lancer("", lambda *a: "/bin/outil")
        self.assertEqual(chemin, "/bin/outil")
        installer.assert_called_once_with(DEPOT, "motif", "sommes", OUTIL)

    def test_echec_annonce(self):
        for erreur in (OSError("x"), ValueError("x"), LookupError("x")):
            chemin, _, sortie = self._lancer("", erreur)
            self.assertIsNone(chemin, erreur)
            self.assertIn("❌", sortie)

    def test_une_archive_illisible_ne_plante_pas_le_dialogue(self):
        """De bout en bout : le vrai `installer_release`, servi par un
        `_ouvrir` factice, dans un HOME temporaire."""
        installation = st.Installation(
            OUTIL,
            OUTIL,
            release=(
                DEPOT,
                lambda systeme, arch: (
                    TestInstallerRelease.MOTIF,
                    TestInstallerRelease.MOTIF_SOMMES,
                ),
            ),
        )
        illisible = b"pas une archive gzip"
        ouvrir, _ = _serveur(illisible, f"{_sha(illisible)}  {NOM_TAR}\n")
        home = tempfile.mkdtemp(prefix="test_security_tools_")
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        tampon = io.StringIO()
        with patch("builtins.input", return_value=""), patch.object(
            st, "_ouvrir", ouvrir
        ), patch.dict(os.environ, {"HOME": home}), redirect_stdout(tampon):
            chemin = _Hote()._secu_installer_release(
                installation, ("linux", "amd64")
            )
        self.assertIsNone(chemin)
        self.assertIn("❌", tampon.getvalue())


class TestDansLePath(unittest.TestCase):
    def test_tilde_et_barre_finale(self):
        with patch.dict(os.environ, {"HOME": "/maison-fictive"}):
            path = os.pathsep.join(
                ["/usr/bin", "", "/maison-fictive/.local/bin/"]
            )
            self.assertTrue(st.dans_le_path(st.DOSSIER_LOCAL_BIN, path=path))
            self.assertTrue(
                st.dans_le_path(
                    "/maison-fictive/.local/bin", path="~/.local/bin"
                )
            )

    def test_absent(self):
        self.assertFalse(st.dans_le_path("/opt/outil/bin", path="/usr/bin"))
        self.assertFalse(st.dans_le_path("/usr/bin", path=""))

    def test_path_de_l_environnement(self):
        with patch.dict(os.environ, {"PATH": "/opt/outil/bin"}):
            self.assertTrue(st.dans_le_path("/opt/outil/bin"))


class TestPlanPip(unittest.TestCase):
    def test_venv_dedie_puis_pip(self):
        base = os.path.join(os.sep, "depot-fictif")
        venv = os.path.join(base, st.NOM_VENV)
        self.assertEqual(
            st.plan_pip("outil-fictif", base=base),
            [
                [sys.executable, "-m", "venv", venv],
                [
                    os.path.join(venv, "bin", "pip"),
                    "install",
                    "--upgrade",
                    "outil-fictif",
                ],
            ],
        )


class TestVersionPaquet(unittest.TestCase):
    def _executer(self, code, texte):
        appels = []

        def executer(commande):
            appels.append(commande)
            return code, texte

        return executer, appels

    def test_pacman_lit_apres_le_nom(self):
        executer, appels = self._executer(0, "outil2 8.30.1-1\n")
        self.assertEqual(
            st.version_paquet(
                "outil2",
                famille="pacman",
                plateforme="linux",
                executer=executer,
            ),
            (8, 30, 1),
        )
        self.assertEqual(appels, [["pacman", "-Q", "outil2"]])

    def test_dpkg_avec_epoque(self):
        executer, appels = self._executer(0, "1:2.4.0-3")
        self.assertEqual(
            st.version_paquet(
                OUTIL,
                famille="apt-get",
                plateforme="linux",
                executer=executer,
            ),
            (2, 4, 0),
        )
        self.assertEqual(appels[0][0], "dpkg-query")

    def test_rpm_et_brew(self):
        executer, appels = self._executer(0, "3.1")
        st.version_paquet(
            OUTIL, famille="dnf", plateforme="linux", executer=executer
        )
        st.version_paquet(OUTIL, plateforme="darwin", executer=executer)
        self.assertEqual(appels[0][:2], ["rpm", "-q"])
        self.assertEqual(appels[1], ["brew", "list", "--versions", OUTIL])

    def test_paquet_absent_ou_famille_inconnue(self):
        executer, _ = self._executer(1, "")
        self.assertIsNone(
            st.version_paquet(
                OUTIL,
                famille="pacman",
                plateforme="linux",
                executer=executer,
            )
        )
        with patch.object(st.todo_install, "family", return_value=None):
            self.assertIsNone(
                st.version_paquet(OUTIL, plateforme="linux", executer=executer)
            )


if __name__ == "__main__":
    unittest.main()
