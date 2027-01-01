#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""L'envoi de musique et de vidéos de l'ordinateur vers un dossier d'album
du téléphone, par adb.

Chaque fichier est reconnu à ses premiers octets (`sniff`), la même table
que MediaSniff de l'application ERPLibre Home : un nom ou une extension se
choisit, une page HTML renommée « chanson.mp3 » passerait un contrôle sur
les noms. Les extensions sont celles de MediaKinds, si bien que le balayage
de la bibliothèque indexe ce qu'un envoi dépose. Les noms suivent les règles
d'ImportNames : un nom reçu est nettoyé des caractères que FAT refuse, un
nom d'album tapé est refusé plutôt que changé, et deux noms se comparent
sans casse (`fold`), comme FAT et la couche FUSE du stockage partagé.

Le module ne contient aucune phrase affichée : mobile_menu pose les
questions, traduit et affiche. Les fonctions qui interrogent le téléphone
passent par mobile_adb.lancer et son exécuteur injectable `run` ; `push`
appelle `run` (défaut : subprocess.run) sans capturer la sortie, pour que
la progression d'adb s'affiche au terminal.
"""

import dataclasses
import errno
import os
import posixpath
import re
import shlex
import subprocess
import unicodedata
import urllib.parse

from script.todo import mobile_adb

#: Les extensions que MediaKinds.java de l'application lit comme audio et
#: comme vidéo ; un test les compare au fichier quand l'application est
#: clonée.
AUDIO_EXTENSIONS = frozenset(
    {"mp3", "m4a", "m4b", "aac", "flac", "ogg", "oga", "opus", "wav", "amr", "mka"}
)
VIDEO_EXTENSIONS = frozenset({"mp4", "m4v", "mkv", "webm", "3gp", "mov", "ts"})

#: Le plus grand fichier d'une carte FAT32 : 4 Gio moins un octet.
MAX_FILE_BYTES = 4_294_967_295
#: L'espace qu'un envoi laisse toujours libre sur le téléphone : 512 Mio.
RESERVE_BYTES = 536_870_912
#: Les octets lus au début d'un fichier pour en reconnaître le type.
HEAD_BYTES = 512
MAX_SUFFIX = 999
#: ext4, f2fs et FUSE bornent un nom à 255 octets : 240 laissent la place
#: du suffixe « (999) ».
MAX_NAME_BYTES = 240
MAX_FOLDER_BYTES = 240
#: Les fichiers d'un envoi, comme un import dans l'application.
MAX_FILES = 500
BASE_DEFAULT = "/sdcard/Music"
#: Le haut de PhoneBackend : sa liste est celle des volumes permis.
TOP = ""
SHARED_ROOT = "/sdcard"
#: Le stockage partagé sous son autre nom, ramené à SHARED_ROOT.
_EMULATED = "/storage/emulated/0"
SCAN_ACTION = "android.intent.action.MEDIA_SCANNER_SCAN_FILE"

#: La plus longue extension, en caractères, qu'une coupe garde entière.
_MAX_EXT_CHARS = 16
_INTERDITS_FAT = frozenset('"*/:<>?\\|')
_MARQUES_MP4 = frozenset(
    {
        "isom",
        "iso2",
        "iso4",
        "iso5",
        "iso6",
        "mp41",
        "mp42",
        "avc1",
        "dash",
        "MSNV",
        "f4v ",
    }
)
_PAQUET_TS = 188
_RE_BASE = re.compile(
    r"^/(sdcard|storage/emulated/0|storage/[0-9A-F]{4}-[0-9A-F]{4})(/[^/]+)*$"
)
_RE_CARTE = re.compile(r"^[0-9A-F]{4}-[0-9A-F]{4}$")
_RE_SEQUENCES = re.compile(r"[0-9]+|[^0-9]+")
_RE_MARQUES = re.compile(r"[̀-ͯ]")


@dataclasses.dataclass(frozen=True)
class Fichier:
    """Un fichier accepté : son chemin local, le nom sous lequel il part
    (nettoyé, l'extension du type lu ajoutée s'il n'en a pas), sa taille en
    octets et son genre, "audio" ou "video"."""

    chemin: str
    nom: str
    taille: int
    genre: str


def kind_of(nom):
    """ "audio", "video" ou None d'après l'extension, sans casse ; un nom
    caché (point en tête) n'est rien, comme dans MediaKinds."""
    if not nom or nom.startswith("."):
        return None
    point = nom.rfind(".")
    ext = nom[point + 1 :].lower() if point > 0 else ""
    if ext in AUDIO_EXTENSIONS:
        return "audio"
    if ext in VIDEO_EXTENSIONS:
        return "video"
    return None


def _id3(tete):
    """Un en-tête ID3v2 : version 2, 3 ou 4, révision autre que 0xFF, puis
    une taille de quatre octets « syncsafe », chacun sous 0x80. Un texte qui
    commence par les lettres ID3 échoue sur l'octet de version."""
    if len(tete) < 10 or not tete.startswith(b"ID3"):
        return False
    if tete[3] not in (2, 3, 4) or tete[4] == 0xFF:
        return False
    return all(b < 0x80 for b in tete[6:10])


def _ogg(tete):
    """Le codec du premier paquet Ogg, qui suit la table des segments."""
    if len(tete) < 27:
        return None
    paquet = 27 + tete[26]
    if len(tete) < paquet + 8:
        return None
    debut = tete[paquet:]
    if debut.startswith(b"OpusHead"):
        return ("audio", "opus")
    if debut.startswith(b"\x01vorbis"):
        return ("audio", "ogg")
    if debut.startswith(b"\x7fFLAC"):
        return ("audio", "oga")
    return None


def _ftyp(tete):
    """La marque principale de la boîte ftyp d'un fichier ISO."""
    if len(tete) < 12:
        return None
    marque = tete[8:12].decode("latin-1")
    connues = {
        "M4A ": ("audio", "m4a"),
        "M4B ": ("audio", "m4b"),
        "M4V ": ("video", "m4v"),
        "M4VH": ("video", "m4v"),
        "M4VP": ("video", "m4v"),
        "qt  ": ("video", "mov"),
    }
    if marque in connues:
        return connues[marque]
    if marque.startswith(("3gp", "3g2")):
        return ("either", "3gp")
    if marque in _MARQUES_MP4:
        return ("either", "mp4")
    return None


def _ebml(tete):
    """La valeur du premier élément DocType (42 82) après la signature
    EBML, sa taille lue sous sa forme d'un octet (0x80 | longueur)."""
    n = len(tete)
    for i in range(4, n - 1):
        if tete[i] != 0x42 or tete[i + 1] != 0x82:
            continue
        if i + 2 >= n:
            return None
        taille = tete[i + 2]
        if not taille & 0x80:
            return None
        longueur = taille & 0x7F
        if i + 3 + longueur > n:
            return None
        doctype = tete[i + 3 : i + 3 + longueur]
        if doctype == b"webm":
            return ("either", "webm")
        if doctype == b"matroska":
            return ("either", "mkv")
        return None
    return None


def _mpeg_audio(tete):
    """Un en-tête de trame audio après une synchro de 11 bits. ADTS (AAC) a
    la couche 00 ; une trame MPEG a une version autre que la réservée 01,
    une couche autre que 00, un débit autre que 1111 et une fréquence autre
    que la réservée 11. FF FE est refusé : c'est la marque d'ordre des
    octets d'un texte UTF-16LE, et comme en-tête MPEG elle ne nommerait que
    la rare couche I avec CRC. Une trame de couche III peut dépasser
    HEAD_BYTES : aucune seconde synchro n'est exigée."""
    if len(tete) < 2 or tete[0] != 0xFF:
        return None
    b1 = tete[1]
    if b1 & 0xF6 == 0xF0:
        return ("audio", "aac")
    if len(tete) < 3 or b1 == 0xFE:
        return None
    b2 = tete[2]
    if (
        b1 & 0xE0 == 0xE0
        and (b1 >> 3) & 3 != 1
        and (b1 >> 1) & 3 != 0
        and (b2 >> 4) & 0xF != 0xF
        and (b2 >> 2) & 3 != 3
    ):
        return ("audio", "mp3")
    return None


def sniff(head):
    """(famille, extension) du fichier dont `head` est le début, ou None
    quand ce n'est ni de l'audio ni de la vidéo. La famille vaut "audio",
    "video" ou "either" (un conteneur comme MP4 porte l'un ou l'autre). La
    première signature qui répond l'emporte, dans l'ordre de MediaSniff."""
    tete = bytes(head or b"")[:HEAD_BYTES]
    if not tete:
        return None
    if _id3(tete):
        return ("audio", "mp3")
    if tete.startswith(b"fLaC"):
        return ("audio", "flac")
    if tete.startswith(b"RIFF") and tete[8:12] == b"WAVE":
        return ("audio", "wav")
    if tete.startswith(b"#!AMR\n"):
        return ("audio", "amr")
    if tete.startswith(b"OggS"):
        return _ogg(tete)
    if tete[4:8] == b"ftyp":
        return _ftyp(tete)
    if tete.startswith(b"\x1a\x45\xdf\xa3"):
        return _ebml(tete)
    if (
        len(tete) > 2 * _PAQUET_TS
        and tete[0] == 0x47
        and tete[_PAQUET_TS] == 0x47
        and tete[2 * _PAQUET_TS] == 0x47
    ):
        return ("video", "ts")
    return _mpeg_audio(tete)


def _octets(texte):
    """La longueur UTF-8 de `texte` ; un demi-substitut isolé compte pour
    sa forme de 3 octets."""
    return len(texte.encode("utf-8", "surrogatepass"))


def _interdit(c):
    """Les caractères que FAT refuse, les contrôles C0, DEL et un
    demi-substitut isolé (os.listdir en donne un pour un octet qui n'est pas
    de l'UTF-8 ; ni UTF-8 ni le téléphone ne le portent)."""
    o = ord(c)
    return o <= 0x1F or o == 0x7F or c in _INTERDITS_FAT or 0xD800 <= o <= 0xDFFF


def _ajuste(base, ext, maximum):
    """`base` coupée par caractères entiers pour que base + ext tienne en
    `maximum` octets UTF-8."""
    budget = maximum - _octets(ext)
    pris = 0
    fin = 0
    for c in base:
        taille = _octets(c)
        if pris + taille > budget:
            break
        pris += taille
        fin += 1
    return base[:fin] + ext


def clean_name(nom):
    """Le nom sous lequel un fichier part, ou None quand il n'en reste
    rien : la partie après le dernier « / » ou « \\ », en NFC, chaque
    caractère interdit remplacé par « _ », points et espaces de tête (un nom
    caché ne serait jamais balayé) et de queue retirés, puis coupé à
    MAX_NAME_BYTES octets UTF-8 en gardant une extension d'au plus 16
    caractères."""
    if nom is None:
        return None
    coupe = max(nom.rfind("/"), nom.rfind("\\"))
    texte = unicodedata.normalize("NFC", nom[coupe + 1 :])
    texte = "".join("_" if _interdit(c) else c for c in texte).strip(" .")
    if not texte:
        return None
    if _octets(texte) > MAX_NAME_BYTES:
        point = texte.rfind(".")
        if point > 0 and len(texte) - point - 1 <= _MAX_EXT_CHARS:
            texte = _ajuste(texte[:point], texte[point:], MAX_NAME_BYTES)
        else:
            texte = _ajuste(texte, "", MAX_NAME_BYTES).strip(" .")
    return texte or None


def valid_folder(nom):
    """Le nom d'un nouvel album tapé par la personne, sans ses espaces de
    bord et en NFC, ou None quand il est vide, dépasse MAX_FOLDER_BYTES
    octets UTF-8, commence par un point (caché, donc jamais balayé ; « . »
    et « .. » compris) ou porte un caractère interdit. Un nom refusé se dit,
    il n'est jamais changé en silence."""
    if nom is None:
        return None
    texte = unicodedata.normalize("NFC", nom.strip(" "))
    if not texte or texte.startswith(".") or _octets(texte) > MAX_FOLDER_BYTES:
        return None
    if any(_interdit(c) for c in texte):
        return None
    return texte


def valid_base(chemin):
    """Vrai pour un dossier du stockage partagé : sous /sdcard,
    /storage/emulated/0 ou une carte /storage/XXXX-XXXX, sans segment
    « . », « .. » ou caché, sans caractère de contrôle ni « / » final."""
    if not chemin or not _RE_BASE.match(chemin):
        return False
    if any(ord(c) <= 0x1F or ord(c) == 0x7F for c in chemin):
        return False
    return not any(s.startswith(".") for s in chemin.split("/")[1:])


def fold(nom):
    """`nom` tel que le stockage le compare : NFC, puis minuscules."""
    return unicodedata.normalize("NFC", nom).lower()


def unique(nom, pris):
    """`nom` quand son pli n'est pas dans `pris` (des noms déjà pliés),
    sinon « base (n).ext » pour le premier n libre de 2 à MAX_SUFFIX, sinon
    None. L'extension part du dernier point ; un nom dont le seul point est
    en tête n'en a pas. `pris` n'est pas modifié : l'appelant y ajoute le
    pli de chaque nom envoyé."""
    if fold(nom) not in pris:
        return nom
    point = nom.rfind(".")
    base, ext = (nom[:point], nom[point:]) if point > 0 else (nom, "")
    for n in range(2, MAX_SUFFIX + 1):
        candidat = f"{base} ({n}){ext}"
        if fold(candidat) not in pris:
            return candidat
    return None


def _sequences(texte):
    """Les suites de chiffres ASCII et d'autres caractères d'un texte plié,
    une suite de chiffres par sa valeur et avant une suite de texte. Un
    chiffre non ASCII (« ² », « ٣ ») est du texte, comme dans
    NaturalOrder.java : str.isdigit() l'accepterait et int() le refuserait."""
    plie = _RE_MARQUES.sub("", unicodedata.normalize("NFD", texte)).lower()
    return tuple(
        (0, int(s), "") if s[0] in "0123456789" else (1, 0, s)
        for s in _RE_SEQUENCES.findall(plie)
    )


def natural_key(nom):
    """La clé de tri naturel de la bibliothèque (NaturalOrder.compareFiles) :
    « 2 » avant « 10 », casse et accents pliés ; les radicaux d'abord, puis
    les noms entiers, puis le texte exact."""
    point = nom.rfind(".")
    radical = nom[:point] if point > 0 else nom
    return (_sequences(radical), _sequences(nom), nom)


def check(chemin, ouvrir=open):
    """(Fichier, None) pour un fichier audio ou vidéo, sinon (None, raison) :
    "not_a_file", "unreadable", "not_media", "type_mismatch", "too_large"
    ou "unprintable_name".

    Seuls HEAD_BYTES octets sont lus. Un nom sans extension de média reçoit
    celle du type lu ; une extension que les octets contredisent (« .mkv »
    sur un WAV) refuse le fichier, que le balayage rangerait mal.

    Un chemin qui porte un caractère non imprimable (contrôle, DEL, C1,
    commande bidirectionnelle) est refusé "unprintable_name" : adb écrit
    lui-même le chemin local dans le terminal pendant l'envoi, sans filtre."""
    if not all(c.isprintable() for c in chemin):
        return None, "unprintable_name"
    if not os.path.isfile(chemin):
        return None, "not_a_file"
    try:
        with ouvrir(chemin, "rb") as f:
            tete = f.read(HEAD_BYTES)
    except OSError:
        return None, "unreadable"
    type_lu = sniff(tete)
    if type_lu is None:
        return None, "not_media"
    famille, ext = type_lu
    nom = clean_name(os.path.basename(chemin)) or "media"
    genre = kind_of(nom)
    if genre is None:
        nom = _ajuste(nom, "." + ext, MAX_NAME_BYTES)
        genre = kind_of(nom)
    elif famille not in ("either", genre):
        return None, "type_mismatch"
    try:
        taille = os.path.getsize(chemin)
    except OSError:
        return None, "unreadable"
    if taille > MAX_FILE_BYTES:
        return None, "too_large"
    return Fichier(chemin, nom, taille, genre), None


def collect(arguments, listdir=os.listdir, isdir=os.path.isdir, ouvrir=open):
    """(acceptés, refusés) des chemins tapés : un fichier se vérifie, un
    dossier donne ses fichiers du premier niveau en ordre naturel, sans ses
    noms cachés ni ses sous-dossiers. Un chemin vu deux fois compte une fois.
    Au-delà de MAX_FILES acceptés, les suivants sont refusés "too_many".
    Les refusés sont des (chemin, raison)."""
    candidats = []
    refus = []
    for argument in arguments:
        if not isdir(argument):
            candidats.append(argument)
            continue
        try:
            noms = listdir(argument)
        except OSError:
            refus.append((argument, "unreadable"))
            continue
        for nom in sorted(noms, key=natural_key):
            chemin = os.path.join(argument, nom)
            if not nom.startswith(".") and not isdir(chemin):
                candidats.append(chemin)
    acceptes = []
    vus = set()
    for chemin in candidats:
        cle = os.path.abspath(chemin)
        if cle in vus:
            continue
        vus.add(cle)
        fichier, raison = check(chemin, ouvrir=ouvrir)
        if fichier is None:
            refus.append((chemin, raison))
        elif len(acceptes) >= MAX_FILES:
            refus.append((chemin, "too_many"))
        else:
            acceptes.append(fichier)
    return acceptes, refus


def shell_line(*args):
    """Une commande `adb shell` en UNE chaîne, chaque argument cité : adb
    réunit ses arguments de shell en une seule ligne que le shell du
    téléphone redécoupe, si bien qu'un nom portant « ' », « $(…) » ou une
    espace, passé tel quel, deviendrait plusieurs arguments ou une
    commande."""
    return " ".join(shlex.quote(a) for a in args)


def parse_ls_names(texte):
    """(dossiers, fichiers) de la sortie de `ls -1ap`, tous deux en ordre
    naturel et sous leur nom exact, les dossiers sans leur « / ». Les noms
    qui commencent par un point (« ./ », « ../ », cachés, copies partielles
    de l'application) sont laissés de côté."""
    dossiers = []
    fichiers = []
    for ligne in texte.splitlines():
        if not ligne or ligne.startswith("."):
            continue
        if ligne.endswith("/"):
            dossiers.append(ligne[:-1])
        else:
            fichiers.append(ligne)
    return sorted(dossiers, key=natural_key), sorted(fichiers, key=natural_key)


def parse_ls(texte):
    """(dossiers, fichiers) de la sortie de `ls -1ap` : les dossiers de
    parse_ls_names, puis l'ensemble des noms de fichiers pliés."""
    dossiers, fichiers = parse_ls_names(texte)
    return dossiers, {fold(f) for f in fichiers}


def parse_df(texte):
    """Les octets libres que donne `df -k` : la colonne « Available » de la
    dernière ligne, en kio, fois 1024 ; None quand elle ne se lit pas."""
    lignes = [ligne for ligne in texte.splitlines() if ligne.strip()]
    if len(lignes) < 2:
        return None
    champs = lignes[-1].split()
    if len(champs) < 4 or not champs[3].isdigit():
        return None
    return int(champs[3]) * 1024


def _shell(serial, adb, run, *args):
    return mobile_adb.lancer(
        adb, ["-s", serial, "shell", shell_line(*args)], run=run, erreurs=False
    )


def list_names(serial, dossier, adb, run=None):
    """parse_ls_names du dossier distant, ou None quand ls échoue (dossier
    absent, appareil perdu)."""
    code, sortie = _shell(serial, adb, run, "ls", "-1ap", "--", dossier)
    if code != 0:
        return None
    return parse_ls_names(sortie)


def list_dir(serial, dossier, adb, run=None):
    """parse_ls du dossier distant, ou None quand ls échoue (dossier absent,
    appareil perdu)."""
    lecture = list_names(serial, dossier, adb, run)
    if lecture is None:
        return None
    dossiers, fichiers = lecture
    return dossiers, {fold(f) for f in fichiers}


def resolve_album(nom, albums):
    """(nom, existe déjà) d'un album nommé parmi les dossiers `albums` : le
    nom exact d'abord, puis un dossier égal sans casse (FAT et FUSE n'en
    feraient qu'un), sinon `nom` lui-même, à créer."""
    if nom in albums:
        return nom, True
    pli = fold(nom)
    for existant in albums:
        if fold(existant) == pli:
            return existant, True
    return nom, False


class PhoneBackend:
    """Le fond de lecture de todo_file_browser pour les dossiers d'un
    téléphone, par `ls` sur adb.

    Les volumes permis sont le stockage partagé (SHARED_ROOT, qui est
    aussi /storage/emulated/0) et chaque carte /storage/XXXX-XXXX que liste
    /storage. Au-dessus d'eux, le haut (TOP) liste ces volumes ; aucun
    chemin hors d'eux, ni caché, ni porteur d'un caractère de contrôle
    (valid_base) ne se lit : `listing` lève PermissionError sans lancer
    adb, `child` lève ValueError pour « . », « .. », un nom caché ou un nom
    qui porte « / ».

    Chaque dossier lu se garde jusqu'à `forget` ; un échec ne se garde
    pas. `unreadable` est le gabarit de la ligne d'erreur, avec {folder} :
    ce module n'affiche rien, l'appelant le traduit."""

    def __init__(self, serial, adb, run=None, unreadable="{folder}"):
        self.serial = serial
        self.adb = adb
        self.run = run
        self._message = unreadable
        self._cache = {}
        self._volumes = None

    def volumes(self):
        """SHARED_ROOT, puis les cartes de /storage en ordre naturel ;
        SHARED_ROOT seul quand /storage ne se lit pas. Une lecture réussie
        se garde jusqu'à `forget` ; un échec ne se garde pas, si bien que
        la lecture suivante redemande /storage au téléphone."""
        if self._volumes is not None:
            return list(self._volumes)
        lecture = list_names(self.serial, "/storage", self.adb, self.run)
        if lecture is None:
            return [SHARED_ROOT]
        cartes = [f"/storage/{d}" for d in lecture[0] if _RE_CARTE.match(d)]
        self._volumes = [SHARED_ROOT] + cartes
        return list(self._volumes)

    def normalize(self, chemin):
        """`chemin` sans « . », « .. », « / » doublé ni final, et
        /storage/emulated/0 ramené à SHARED_ROOT ; TOP et un chemin
        relatif restent tels quels."""
        if not chemin or not chemin.startswith("/"):
            return chemin
        n = "/" + posixpath.normpath(chemin).lstrip("/")
        if n == _EMULATED or n.startswith(_EMULATED + "/"):
            n = SHARED_ROOT + n[len(_EMULATED) :]
        return n

    def root_of(self, chemin):
        """Le volume permis qui contient `chemin` (normalisé), ou None."""
        n = self.normalize(chemin)
        if n == SHARED_ROOT or n.startswith(SHARED_ROOT + "/"):
            return SHARED_ROOT
        parties = n.split("/")
        if (
            len(parties) >= 3
            and parties[1] == "storage"
            and _RE_CARTE.match(parties[2])
        ):
            return "/storage/" + parties[2]
        return None

    def allowed(self, chemin):
        n = self.normalize(chemin)
        return n == TOP or (self.root_of(n) is not None and valid_base(n))

    def parent(self, chemin):
        """Le dossier au-dessus ; TOP au-dessus d'un volume (et d'un chemin
        refusé) ; None au-dessus de TOP."""
        n = self.normalize(chemin)
        if n == TOP:
            return None
        if not self.allowed(n) or self.root_of(n) == n:
            return TOP
        return posixpath.dirname(n)

    def child(self, chemin, nom):
        if chemin == TOP:
            n = self.normalize(nom or "")
            if not n or self.root_of(n) != n:
                raise ValueError(nom)
            return n
        if not nom or "/" in nom or nom.startswith("."):
            raise ValueError(nom)
        return self.normalize(chemin) + "/" + nom

    def listing(self, chemin):
        """(dossiers, fichiers) du dossier ; à TOP, (volumes, [])."""
        n = self.normalize(chemin)
        if n == TOP:
            return self.volumes(), []
        if not self.allowed(n):
            raise PermissionError(errno.EACCES, "outside the shared storage", n)
        if n not in self._cache:
            lecture = list_names(self.serial, n, self.adb, self.run)
            if lecture is None:
                raise OSError(errno.EIO, "ls", n)
            self._cache[n] = lecture
        dossiers, fichiers = self._cache[n]
        return list(dossiers), list(fichiers)

    def forget(self, chemin=None):
        """Oublie le dossier `chemin`, les volumes pour TOP, ou tout
        (volumes compris) sans argument."""
        if chemin is None:
            self._cache.clear()
            self._volumes = None
        elif self.normalize(chemin) == TOP:
            self._volumes = None
        else:
            self._cache.pop(self.normalize(chemin), None)

    def can_choose(self, chemin):
        """Vrai pour un dossier sous un volume : un envoi va dans un
        dossier d'album, jamais à la racine d'un volume."""
        n = self.normalize(chemin)
        return n != TOP and self.allowed(n) and self.root_of(n) != n

    def can_create(self, chemin):
        n = self.normalize(chemin)
        return n != TOP and self.allowed(n)

    def unreadable(self, chemin, exc):
        return self._message.format(folder=chemin or "/storage")


def free_bytes(serial, dossier, adb, run=None):
    """Les octets libres du volume de `dossier`, ou None."""
    code, sortie = _shell(serial, adb, run, "df", "-k", dossier)
    if code != 0:
        return None
    return parse_df(sortie)


def mkdir(serial, dossier, adb, run=None):
    """Crée `dossier` et ses parents ; vrai sur un succès."""
    return _shell(serial, adb, run, "mkdir", "-p", "--", dossier)[0] == 0


def rmdir(serial, dossier, adb, run=None):
    """Retire `dossier` s'il est vide ; vrai sur un succès."""
    return _shell(serial, adb, run, "rmdir", "--", dossier)[0] == 0


def push_argv(adb, serial, local, distant):
    """L'argv de `adb push` : les deux chemins passent en arguments, sans
    shell, si bien que le chemin distant ne se cite pas. Un chemin local
    relatif est joint au dossier courant, sans normalisation : il commence
    par « / », si bien qu'un nom comme « -a » ne se lit pas comme une
    option, et un « .. » après un lien symbolique désigne toujours le
    fichier que check() a lu."""
    if not os.path.isabs(local):
        local = os.path.join(os.getcwd(), local)
    return [adb, "-s", serial, "push", local, distant]


def push(serial, local, distant, adb, run=None):
    """Lance `adb push` sans capturer sa sortie et rend son code de sortie,
    127 quand adb ne se lance pas. Ctrl+C remonte à l'appelant, qui retire
    la copie partielle."""
    run = run or subprocess.run
    try:
        return run(push_argv(adb, serial, local, distant)).returncode
    except OSError:
        return 127


def remove(serial, distant, adb, run=None):
    """Retire le fichier distant ; vrai sur un succès."""
    return _shell(serial, adb, run, "rm", "-f", "--", distant)[0] == 0


def scan(serial, distant, adb, run=None):
    """Annonce le fichier au scanner de médias d'Android, pour la source
    « Tous les médias du téléphone » ; vrai sur un succès."""
    uri = "file://" + urllib.parse.quote(distant, safe="/")
    return (
        _shell(serial, adb, run, "am", "broadcast", "-a", SCAN_ACTION, "-d", uri)[0]
        == 0
    )
