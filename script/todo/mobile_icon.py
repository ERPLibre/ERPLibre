#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""L'image de l'application mobile, posée depuis un fichier sans Android
Studio : les icônes de lancement Android et les logos de l'application.

Ce que l'assistant Image Asset d'Android Studio écrit, le module le produit
avec ImageMagick (`magick`, ou `convert` d'ImageMagick 6) :

- dans chaque `res/mipmap-<densité>/`, `ic_launcher` et `ic_launcher_round`
  à 48 dp, et `ic_launcher_foreground`, l'avant-plan de l'icône adaptative,
  sur une toile de 108 dp dont l'image n'occupe que la zone sûre de 66 dp :
  le lanceur rogne le reste selon son masque ;
- `ic_launcher-playstore.png` à 512 px, copié dans `src/assets/` en
  `company_logo.png` et `imgs/logo.png`, que lit l'application web ;
- les XML de `mipmap-anydpi-v26/` pointés sur `@mipmap/ic_launcher_foreground` :
  ils désignent l'avant-plan vectoriel `@drawable/…`, qui l'emporterait dès
  Android 8 sur les images produites.

Chaque icône garde le nom ET l'extension du fichier déjà présent (WebP ou
PNG) : deux fichiers de même nom dans un dossier de ressources font échouer
la compilation Android. Une SVG passe d'abord par une image matricielle de
1024 px, par Inkscape s'il est là, sinon par ImageMagick.

Les commandes écrivent dans un dossier de préparation, jamais dans
l'application : `install` ne recopie qu'après le succès de toutes, si bien
qu'un échec laisse l'application intacte. Aucune phrase affichée : todo.py
traduit.
"""

import os
import re
import shutil

MAIN_DIR = os.path.join("android", "app", "src", "main")
RES_DIR = os.path.join(MAIN_DIR, "res")
PLAYSTORE = os.path.join(MAIN_DIR, "ic_launcher-playstore.png")
#: Les copies du logo à 512 px que lit l'application web.
ASSET_COPIES = (
    os.path.join("src", "assets", "company_logo.png"),
    os.path.join("src", "assets", "imgs", "logo.png"),
)
ADAPTIVE_XML = (
    os.path.join(RES_DIR, "mipmap-anydpi-v26", "ic_launcher.xml"),
    os.path.join(RES_DIR, "mipmap-anydpi-v26", "ic_launcher_round.xml"),
)

#: (densité, pixels par dp), de mdpi à xxxhdpi.
DENSITIES = (
    ("mdpi", 1),
    ("hdpi", 1.5),
    ("xhdpi", 2),
    ("xxhdpi", 3),
    ("xxxhdpi", 4),
)
LEGACY_DP = 48
FOREGROUND_DP = 108
#: La part de l'avant-plan qu'aucun masque de lanceur ne rogne.
SAFE_ZONE_DP = 66
PLAYSTORE_PX = 512
#: La taille de l'image matricielle tirée d'une SVG, au-dessus de la plus
#: grande icône produite.
RASTER_PX = 1024

#: Le paquet d'ImageMagick, par famille de todo_install.
IMAGEMAGICK_PACKAGES = {
    "apt-get": ["imagemagick"],
    "dnf": ["ImageMagick"],
    "pacman": ["imagemagick"],
    "zypper": ["ImageMagick"],
}


def image_kind(path):
    """Le type de l'image d'après le contenu du fichier : "png", "jpeg",
    "webp" ou "svg", None pour tout autre contenu ou un fichier illisible. L'extension ne décide
    pas : ImageMagick lit le contenu."""
    try:
        with open(path, "rb") as fh:
            tete = fh.read(4096)
    except OSError:
        return None
    if tete.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if tete.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if tete[:4] == b"RIFF" and tete[8:12] == b"WEBP":
        return "webp"
    if b"<svg" in tete.lower():
        return "svg"
    return None


def imagemagick(which=shutil.which):
    """Le début de commande d'ImageMagick : ["magick"] (version 7), sinon
    ["convert"] (version 6), None sans l'un ni l'autre."""
    for binaire in ("magick", "convert"):
        if which(binaire):
            return [binaire]
    return None


def _existing(app_dir, dossier, nom):
    """Le chemin relatif de l'icône `nom` dans `dossier`, à l'extension du
    fichier présent, .png quand il n'y en a aucun."""
    for ext in (".webp", ".png"):
        relatif = os.path.join(dossier, nom + ext)
        if os.path.exists(os.path.join(app_dir, relatif)):
            return relatif
    return os.path.join(dossier, nom + ".png")


def plan(app_dir):
    """Les icônes à produire : (chemin relatif à l'application, côté de
    l'image en px, côté de la toile en px), dans l'ordre des densités, le
    logo à 512 px en dernier."""
    icones = []
    for densite, echelle in DENSITIES:
        dossier = os.path.join(RES_DIR, f"mipmap-{densite}")
        cote = round(LEGACY_DP * echelle)
        for nom in ("ic_launcher", "ic_launcher_round"):
            icones.append((_existing(app_dir, dossier, nom), cote, cote))
        icones.append(
            (
                _existing(app_dir, dossier, "ic_launcher_foreground"),
                round(SAFE_ZONE_DP * echelle),
                round(FOREGROUND_DP * echelle),
            )
        )
    icones.append((PLAYSTORE, PLAYSTORE_PX, PLAYSTORE_PX))
    return icones


def commands(source, kind, staging, icones, magick, inkscape=None):
    """Les commandes, en listes d'arguments, qui écrivent les `icones` de
    `plan` sous `staging` à partir de `source`, de type `kind`
    (image_kind). Une SVG se rasterise d'abord en `staging/source.png`.
    Chaque image est réduite pour tenir dans son côté, centrée sur une toile
    transparente ; une sortie WebP est sans perte."""
    etapes = []
    if kind == "svg":
        matricielle = os.path.join(staging, "source.png")
        if inkscape:
            etapes.append(
                [
                    inkscape,
                    source,
                    "--export-type=png",
                    f"--export-filename={matricielle}",
                    f"--export-width={RASTER_PX}",
                ]
            )
        else:
            etapes.append(
                magick
                + [
                    "-background",
                    "none",
                    "-density",
                    "300",
                    source,
                    "-resize",
                    f"{RASTER_PX}x{RASTER_PX}",
                    matricielle,
                ]
            )
        source = matricielle
    for relatif, cote, toile in icones:
        sortie = os.path.join(staging, relatif)
        perte = ["-define", "webp:lossless=true"] if sortie.endswith(".webp") else []
        etapes.append(
            magick
            + [
                source,
                "-background",
                "none",
                "-resize",
                f"{cote}x{cote}",
                "-gravity",
                "center",
                "-extent",
                f"{toile}x{toile}",
            ]
            + perte
            + [sortie]
        )
    return etapes


def prepare(staging, icones):
    """Créer sous `staging` les dossiers où les commandes écrivent."""
    for relatif, _cote, _toile in icones:
        os.makedirs(os.path.dirname(os.path.join(staging, relatif)), exist_ok=True)


def point_adaptive_to_mipmap(texte):
    """Le XML d'une icône adaptative, son avant-plan pointé sur l'image de
    `mipmap/` plutôt que sur le vecteur de `drawable/`."""
    return re.sub(
        r'(<foreground\s+android:drawable=")@drawable/ic_launcher_foreground"',
        r'\1@mipmap/ic_launcher_foreground"',
        texte,
    )


def install(staging, app_dir, icones):
    """Recopier dans l'application les icônes préparées, puis le logo dans
    ASSET_COPIES, puis repointer les XML adaptatifs. Rend les chemins
    relatifs écrits, dans cet ordre."""
    ecrits = []
    for relatif, _cote, _toile in icones:
        cible = os.path.join(app_dir, relatif)
        os.makedirs(os.path.dirname(cible), exist_ok=True)
        shutil.copyfile(os.path.join(staging, relatif), cible)
        ecrits.append(relatif)
    for relatif in ASSET_COPIES:
        cible = os.path.join(app_dir, relatif)
        os.makedirs(os.path.dirname(cible), exist_ok=True)
        shutil.copyfile(os.path.join(staging, PLAYSTORE), cible)
        ecrits.append(relatif)
    for relatif in ADAPTIVE_XML:
        chemin = os.path.join(app_dir, relatif)
        try:
            with open(chemin, encoding="utf-8") as fh:
                texte = fh.read()
        except OSError:
            continue
        nouveau = point_adaptive_to_mipmap(texte)
        if nouveau != texte:
            with open(chemin, "w", encoding="utf-8") as fh:
                fh.write(nouveau)
            ecrits.append(relatif)
    return ecrits
