#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Modèles Stream Deck d'Elgato (vendeur USB 0fd9), par identifiant de
produit.

Le nom sert quand le périphérique n'annonce pas le sien : un sysfs sans
fichier « product », un <hostdev> libvirt qui ne porte que VID:PID. Le nom
annoncé passe toujours devant.

Aucun import : qemu_usb.py, que le CLI USB charge par son chemin hors du
dépôt, le lit avec un repli, et erplibre_home_status.py directement.

Deux tables, deux sources. DECK_MODELS porte les PID du registre du pilote
mobile du deck (mobile/erplibre_home_mobile/…/streamdeck/DeckRegistry.java) :
ce sont les modèles que ce pilote sait conduire, et la table doit rester
identique au registre. LIBRARY_MODELS nomme les autres PID que déclare la
bibliothèque streamdeck (StreamDeck/ProductIDs.py), dont dépend le programme
du deck (script/stream_deck/deck/requirements.txt) : un nom de plus, sans
promesse que le pilote mobile les gère. test/test_streamdeck_models.py relit
les deux sources. Un PID qu'aucune ne confirme n'entre nulle part : un nom
faux trompe plus qu'un VID:PID. Un PID que la bibliothèque déclare sous deux
noms ne porte que celui de leur famille commune.
"""

DECK_MODELS = {
    "0060": "Stream Deck Original",
    "0063": "Stream Deck Mini",
    "006c": "Stream Deck XL",
    "006d": "Stream Deck Original v2",
    "0080": "Stream Deck MK.2",
    "0084": "Stream Deck +",
    "008f": "Stream Deck XL v2",
    "009a": "Stream Deck Neo",
}

LIBRARY_MODELS = {
    "0086": "Stream Deck Pedal",
    "0090": "Stream Deck Mini MK.2",
    "00a5": "Stream Deck MK.2 Scissor",
    "00aa": "Stream Deck Studio",
    "00b3": "Stream Deck Mini Discord",
    "00b8": "Stream Deck Mini MK.2 Module",
    # MK2_MODULE et MK2_V2 dans la bibliothèque : le nom de la famille.
    "00b9": "Stream Deck MK.2",
    "00ba": "Stream Deck XL v2 Module",
    "00c6": "Stream Deck + XL",
}


def model_name(pid) -> str:
    """Nom du modèle pour l'idProduct `pid` (« 0x0080 », « 80 », 0x80,
    casse indifférente), cherché dans DECK_MODELS puis LIBRARY_MODELS ; ""
    quand il est inconnu ou illisible."""
    if isinstance(pid, int):
        cle = "%04x" % pid if 0 <= pid <= 0xFFFF else ""
    else:
        texte = str(pid or "").strip().lower()
        if texte.startswith("0x"):
            texte = texte[2:]
        cle = texte.zfill(4) if 0 < len(texte) <= 4 else ""
    return DECK_MODELS.get(cle) or LIBRARY_MODELS.get(cle, "")
