#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Où en est l'installation d'Apertus, machine par machine.

Le fichier vit dans ~/.erplibre, HORS du dépôt, et la raison n'est pas le
confort. Une progression d'installation nomme sa machine — un alias SSH, un
nom d'hôte, une adresse. Un seul fichier du dépôt est réellement ignoré par
git ; tout le reste suit le dépôt en amont et devient public avec lui sur un
fork rendu public. Écrire ici met la question hors de portée plutôt que de la
confier à une ligne d'exclusion qu'un jour on déplace. Les préférences du CLI
suivent déjà ce chemin, pour la même raison.

Ce fichier sert à REPRENDRE, et à dire ce qui a été posé : le moteur, le
modèle et le port d'une cible se relisent ici, si bien qu'une
désinstallation vise ce qui a été installé et non ce que le menu propose.
Le serveur retenu, lui, passe par le registre des serveurs et par son seul
écrivain : rien ici n'est une source de vérité sur ce qui répond.

`cibles` et `echecs` sont séparés exprès. Recommencer une installation remet
`cibles[...]` à neuf ; si l'historique vivait là, le geste effacerait
justement ce que l'écran de reprise doit montrer. `echecs` ne fait que
croître, et se borne à ses dernières entrées.

Tout est au mieux : un fichier illisible, un disque plein ou un
répertoire personnel en lecture seule rendent un état vide, jamais une
exception. Perdre une reprise coûte un téléchargement ; empêcher le CLI de
démarrer coûte davantage.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from datetime import datetime
from pathlib import Path

# Version du schéma. Un fichier écrit par une version inconnue est ignoré
# plutôt que réinterprété de travers.
VERSION = 1

# Nombre d'échecs conservés. Au-delà, les plus anciens tombent : l'historique
# sert à comprendre la dernière séance, pas à tenir un journal.
ECHECS_MAX = 50

# Longueur maximale de la sortie d'erreur conservée, en caractères. Une
# compilation bavarde produit des mégaoctets, et seule la fin porte la cause.
QUEUE_MAX = 4000


def _path() -> Path:
    base = Path(os.path.expanduser("~/.erplibre"))
    base.mkdir(parents=True, exist_ok=True)
    return base / "apertus_install.json"


def _charge() -> dict:
    try:
        data = json.loads(_path().read_text())
    except (OSError, ValueError):
        return {"version": VERSION, "cibles": {}, "echecs": []}
    if not isinstance(data, dict) or data.get("version") != VERSION:
        return {"version": VERSION, "cibles": {}, "echecs": []}
    data.setdefault("cibles", {})
    data.setdefault("echecs", [])
    if not isinstance(data["cibles"], dict):
        data["cibles"] = {}
    if not isinstance(data["echecs"], list):
        data["echecs"] = []
    return data


# Sérialise, dans un processus, la lecture puis la réécriture du fichier :
# le fil de travail de l'écran plein et le fil principal peuvent écrire en
# même temps, et le second écraserait ce que le premier vient de noter.
_VERROU = threading.RLock()


def _sauve(data: dict) -> None:
    """Réécrit le fichier d'un bloc : un fichier voisin, puis un renommage.

    Une écriture en place tronque d'abord le fichier ; interrompue — disque
    plein, processus tué —, elle laisserait un JSON coupé que `_charge` lit
    comme un état vide, et toutes les cibles perdraient leur trace. Le
    renommage remplace l'ancien fichier entier ou ne le touche pas. Le
    fichier voisin porte un nom unique : deux écrivains, deux sessions du
    TODO par exemple, n'écrivent jamais dans le même.
    """
    chemin = _path()
    try:
        descripteur, nom = tempfile.mkstemp(
            dir=chemin.parent, prefix=chemin.name + ".", suffix=".tmp"
        )
    except OSError:
        return
    temporaire = Path(nom)
    try:
        with os.fdopen(descripteur, "w", encoding="utf-8") as fichier:
            fichier.write(json.dumps(data, ensure_ascii=False, indent=2))
            fichier.flush()
            os.fsync(fichier.fileno())
        os.replace(temporaire, chemin)
    except OSError:
        try:
            temporaire.unlink()
        except OSError:
            pass


def _horodatage() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


# Le type de chaque champ que relisent les lecteurs du journal. Un fichier
# retouché à la main ou écrit par une autre version peut porter un nombre là
# où un texte est attendu : `lire` écarte la valeur plutôt que de laisser
# un `int()` ou une tranche lever jusque dans le menu.
_TYPES = {
    "moteur": str,
    "modele": str,
    "reference": str,
    "ecoute": str,
    "cle": str,
    "debut": str,
    "fin": str,
    "maj": str,
    "etape_echouee": str,
    "erreur": str,
    "etape_faite": int,
    "etapes_total": int,
    "tentatives": int,
    "secondes": int,
    "service_lance": bool,
    "modele_tire": bool,
}


def _valeur_sure(nom: str, valeur):
    """`valeur` si elle a le type attendu pour `nom`, None sinon. Un booléen
    ne passe pas pour un entier, ni l'inverse."""
    attendu = _TYPES.get(nom)
    if attendu is None or valeur is None:
        return valeur
    if attendu is int:
        return valeur if type(valeur) is int else None
    return valeur if isinstance(valeur, attendu) else None


def lire(cible: str) -> dict:
    """L'état enregistré pour une cible, ou un dictionnaire vide.

    Un champ dont la valeur n'a pas le type attendu revient à None, que
    chaque lecteur traite comme un champ absent.
    """
    etat = _charge()["cibles"].get(cible)
    if not isinstance(etat, dict):
        return {}
    return {nom: _valeur_sure(nom, valeur) for nom, valeur in etat.items()}


def ecrire(cible: str, **champs) -> None:
    """Fusionne des champs dans l'état d'une cible, et date la mise à jour."""
    with _VERROU:
        data = _charge()
        etat = data["cibles"].get(cible)
        etat = dict(etat) if isinstance(etat, dict) else {}
        etat.update(champs)
        etat["cible"] = cible
        etat["maj"] = _horodatage()
        data["cibles"][cible] = etat
        _sauve(data)


def commencer(
    cible: str,
    moteur: str,
    modele: str,
    total: int,
    port: int | None = None,
    gpu: float | None = None,
    reference: str = "",
    ecoute: str = "",
    cle: str = "",
) -> None:
    """Ouvre une tentative NEUVE : le compteur d'étapes repart de zéro.

    C'est le chemin d'une première installation et celui d'un « tout
    recommencer ». Une reprise passe par `reprendre`, qui compte aussi la
    tentative mais garde les étapes déjà franchies.

    `port` est celui où le moteur écoutera sur la cible. Il est noté ici
    parce qu'un moteur peut avoir pris un port libre autre que le sien : la
    vérification, la conversation et la désinstallation le relisent.
    `gpu` est la part de mémoire GPU demandée à vLLM, None pour son défaut :
    la session la reprend avec le moteur et le modèle. `reference` est la
    chaîne que le moteur sert : le catalogue peut changer de build, et la
    désinstallation doit arrêter celui qui a été lancé. `ecoute` est
    l'adresse où le moteur écoute sur la cible, et `cle` le titre de
    l'entrée du coffre qui garde sa clé d'API, vide sans clé : la reprise
    rebâtit les mêmes étapes, la vérification et la conversation savent par
    où le joindre et quelle clé présenter.

    `service_lance` survit à une nouvelle tentative du MÊME moteur : le
    service qu'une tentative précédente a lancé tourne encore, et la
    suivante saute l'étape qui l'aurait noté. Sous un autre moteur, il
    repart à faux, et `noter_service` le lève quand l'étape de service
    tourne. `modele_tire` survit de même à une tentative du même moteur ET
    du même modèle : les poids qu'une tentative a tirés restent sur le
    disque, et la suivante saute le téléchargement.
    """
    ancien = lire(cible)
    meme_moteur = ancien.get("moteur") == moteur
    ecrire(
        cible,
        moteur=moteur,
        modele=modele,
        port=port,
        gpu=gpu,
        reference=reference,
        ecoute=ecoute,
        cle=cle,
        etapes_total=total,
        etape_faite=0,
        etape_echouee="",
        erreur="",
        code=None,
        debut=_horodatage(),
        fin="",
        secondes=0,
        tentatives=int(ancien.get("tentatives") or 0) + 1,
        service_lance=bool(ancien.get("service_lance")) and meme_moteur,
        modele_tire=bool(ancien.get("modele_tire"))
        and meme_moteur
        and ancien.get("modele") == modele,
    )


def reprendre(cible: str) -> None:
    """Rouvre une tentative SANS effacer les étapes déjà franchies.

    Le compteur de tentatives s'incrémente ici comme dans `commencer` : une
    installation reprise trois fois s'est bien tentée trois fois, et l'écran
    de reprise le dit. Le marqueur d'échec est levé, sans quoi la cible
    paraîtrait cassée pendant qu'elle tourne.
    """
    etat = lire(cible)
    ecrire(
        cible,
        etape_echouee="",
        erreur="",
        code=None,
        tentatives=int(etat.get("tentatives") or 0) + 1,
    )


def avancer(cible: str, rang: int, secondes: int = 0) -> None:
    """Note qu'une étape est franchie, et le temps cumulé depuis le début."""
    ecrire(cible, etape_faite=rang, secondes=secondes, etape_echouee="")


def noter_service(cible: str, lance: bool = True) -> None:
    """Note que l'étape de service a TOURNÉ sur la cible, au lieu d'être
    sautée parce que le service répondait déjà.

    La désinstallation s'en sert sous Ollama : elle n'arrête le démon que
    si cette installation l'a lancé, car un démon trouvé en marche sert
    peut-être d'autres modèles. Le champ survit aux reprises et ne retombe
    qu'à `commencer`, ou par `lance=False` : le lanceur note le service
    AVANT l'étape, qu'une interruption peut laisser à mi-chemin, et rend la
    valeur d'avant quand l'étape sort en erreur sans avoir rien démarré.
    """
    ecrire(cible, service_lance=lance)


def noter_tire(cible: str, tire: bool = True) -> None:
    """Note que l'étape qui tire les poids a TOURNÉ sur la cible.

    La désinstallation s'en sert sous Ollama : elle ne retire le modèle que
    si cette installation l'a tiré. Un modèle déjà présent, que l'étape a
    sauté, appartient à qui l'a posé avant. Même vie que `service_lance`.
    """
    ecrire(cible, modele_tire=tire)


def interrompre(cible: str, etape_cle: str) -> None:
    """Note une installation arrêtée par l'utilisateur avant sa fin.

    L'étape qui n'a pas abouti est notée comme celle d'un échec, sans
    sortie ni code, et sans entrée dans l'historique des échecs : c'est ce
    qui fait proposer la reprise, au lieu de laisser croire l'installation
    terminée ou jamais lancée.
    """
    ecrire(cible, etape_echouee=etape_cle, erreur="", code=None)


def terminer(cible: str, secondes: int = 0) -> None:
    """Note l'installation complète : plus rien à reprendre pour cette cible."""
    ecrire(
        cible,
        fin=_horodatage(),
        secondes=secondes,
        etape_echouee="",
        erreur="",
        code=None,
    )


def noter_echec(cible: str, etape_cle: str, label: str, code: int, queue: str) -> None:
    """Enregistre l'étape en échec sur la cible, et l'ajoute à l'historique.

    La sortie est tronquée par la FIN : c'est là que se trouve la cause, et
    un début de compilation ne dit rien de l'erreur qui l'a close.
    """
    extrait = (queue or "")[-QUEUE_MAX:]
    with _VERROU:
        ecrire(cible, etape_echouee=etape_cle, erreur=extrait, code=code)
        data = _charge()
        data["echecs"].append(
            {
                "cible": cible,
                "etape": etape_cle,
                "label": label,
                "code": code,
                "queue": extrait,
                "ts": _horodatage(),
            }
        )
        data["echecs"] = data["echecs"][-ECHECS_MAX:]
        _sauve(data)


def oublier(cible: str) -> None:
    """Efface la progression d'une cible. L'historique des échecs demeure."""
    with _VERROU:
        data = _charge()
        if data["cibles"].pop(cible, None) is not None:
            _sauve(data)


def dernier_echec(cible: str) -> dict:
    """Le dernier échec enregistré pour une cible, ou un dictionnaire vide."""
    for entree in reversed(_charge()["echecs"]):
        if entree.get("cible") == cible:
            return dict(entree)
    return {}


def a_reprendre(cible: str) -> bool:
    """Vrai si une installation s'est interrompue sur cette cible."""
    etat = lire(cible)
    return bool(etat.get("etape_echouee")) and not etat.get("fin")


def resume(cible: str) -> str:
    """L'état en un mot, pour le suffixe de l'entrée de menu.

    Rend une CLÉ de traduction et ses arguments, pas une phrase : la
    traduction appartient à l'appelant, et ce module n'importe pas le CLI.
    """
    etat = lire(cible)
    if not etat:
        return "never run"
    if etat.get("etape_echouee"):
        return "step %s/%s - failed"
    if etat.get("fin"):
        return "installed on %s"
    if etat.get("debut"):
        return "in progress"
    return "never run"
