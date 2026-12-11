#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le moteur Set-OPS tient-il sur une grappe jetable, du gabarit au rasage ?

Ce n'est pas un test unitaire : il crée de vraies machines et prend des
HEURES. Il vit donc hors de `test/`, que le lanceur unitaire balaie.

LE TERRAIN SE DÉSIGNE, il ne se devine pas. `deep_proxmox.py` sert au
DÉVELOPPEMENT et monte des Proxmox imbriqués ; le cas réel est une grappe qu'on
possède. Le banc prend donc un terrain en argument, pour que la même épreuve
serve à la répétition puis au cas réel — et il ne touche pas au labo : il pose
SON pont et SON utilisateur d'API, et n'en modifie aucun.

UN SEUL ÉTAGE SUFFIT. Un Proxmox imbriqué est un Proxmox, et chaque étage de
plus rend tout 15 à 30 fois plus lent. Le banc éprouve le moteur, pas
l'imbrication.

TROIS CHOSES QUE LE MOTEUR EXIGE ET QU'UN ÉTAGE NEUF N'A PAS. Son playbook de
clonage parle à l'API et ASSERTE que l'hôte, l'utilisateur, l'identifiant et le
secret du jeton sont non vides : sans jeton il refuse avant d'agir. La carte de
la VM clonée est taguée SUR CE BANC — son écosystème n'a pas d'underlay, donc le
moteur dérive une VLAN de l'index de la flotte et la pose sur la carte ; en SDN
il l'omet au contraire, le VNet la portant déjà, et l'étiqueter deux fois
couperait le fil. Une carte taguée sur un pont qui n'est pas conscient des VLAN
démarre en restant injoignable. Enfin le clonage part d'un gabarit, qu'il faut
donc construire. D'où l'ordre : pont, jeton, gabarit, puis la boucle.

DEUX PASSES, ET ELLES NE PROUVENT PAS LA MÊME CHOSE. La première porte le jeton
par l'ENVIRONNEMENT, ce que le playbook accepte en repli : elle valide la
GRAPPE. La seconde le chiffre dans la VOÛTE de l'écosystème de banc et rejoue la
boucle PAR LES PORTES de todo : elle valide le CHEMIN DE TODO, dont la liste
blanche de l'exécuteur ne transmet exprès aucun `PROXMOX_*`.

Les commandes sont BÂTIES par des fonctions pures : c'est ce qui rend le texte
envoyé éprouvable sans machine, avant même qu'une machine existe.

  ./long_test/setops_banc.py --dry-run          # le plan, rien de créé
  ./long_test/setops_banc.py --detruire         # défaire ce qui a été posé
  ./long_test/setops_banc.py --terrain <alias>  # une grappe qu'on possède
  ./long_test/setops_banc.py --passe env        # jeton par l'environnement
  ./long_test/setops_banc.py --batir-gabarit     # bâtir le gabarit s'il manque

CE QUI EST POSÉ ICI : les DÉCISIONS, et elles sont toutes gardées — préalables,
terrain, pont libre, forme du jeton, ordre de la défaite, empreinte. Les VERBES
qui créent exigent une grappe pour être éprouvés, donc un vrai lancement ; tant
qu'ils ne le sont pas, un lancement réel REFUSE en le disant, plutôt que
d'exécuter du code que rien n'a vérifié.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import threading
from typing import NamedTuple

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# CE QUE RENDENT LES SORTIES, et le vocabulaire est CLOS — celui des autres
# épreuves de ce dossier. 0 : elle est allée jusqu'au bout. OUTILLAGE : de quoi
# la mener manque, et RIEN n'a été tenté. NON_CONCLUANTE : quelque chose l'a
# arrêtée AVANT qu'elle mesure. Confondre 0 et NON_CONCLUANTE ferait lire
# « concluant » sur une épreuve qui n'a rien éprouvé. RECETTE : la boucle est
# allée au bout — bâtir, déployer, raser — mais la recette d'acceptation du
# moteur n'a pas tenu. Ni un succès, ni une épreuve qui n'a rien mesuré.
SORTIE_OK = 0
SORTIE_OUTILLAGE = 20
SORTIE_NON_CONCLUANTE = 30
SORTIE_RECETTE = 40
SORTIES = (SORTIE_OK, SORTIE_OUTILLAGE, SORTIE_NON_CONCLUANTE, SORTIE_RECETTE)

# LA MARQUE QUE LE MOTEUR IMPRIME en entrant dans sa recette d'acceptation, à la
# fin de la construction. Ses étapes s'arrêtent à la première en échec : un
# échec qui SUIT cette marque dit donc que tout ce qui la précède a tenu.
MARQUE_RECETTE = "=== ETAPE valider"

# Les deux passes, dans l'ORDRE où elles ont un sens : valider la grappe avant
# de valider le chemin qui s'appuie sur elle. Inversées, un échec de la voûte
# ne se distinguerait pas d'une grappe qui ne clone pas.
PASSE_ENV = "env"
PASSE_VOUTE = "voute"
PASSES = (PASSE_ENV, PASSE_VOUTE)

# Ce que le banc pose, nommé UNE fois. Les noms sont inventés et n'existent
# nulle part ailleurs dans le dépôt : un banc qui reprendrait un nom du parc
# détruirait, au rasage, ce qui ne lui appartient pas.
ECOSYSTEME = "OPS-Fictif-Trachyte"

# L'UNDERLAY DU BANC, et il en faut un. Les secrets d'API du moteur ne vivent
# plus dans la voûte d'un locataire mais dans celle de l'underlay, chez
# l'hébergeur, et l'accès à la grappe REFUSE sans le lien qui le désigne : « pas
# de cluster a piloter ». Un banc à un seul dépôt ne peut donc pas matérialiser
# une VM. La convention du moteur nomme les deux moitiés de la même paire
# « SITE-<nom> » et « OPS-<nom> ».
UNDERLAY_BANC = "SITE-Fictif-Trachyte"
UTILISATEUR_API = "banc-fictif-trachyte@pve"
JETON_API = "banc"
GABARIT = "banc-fictif-trachyte-gabarit"

# Le pont du banc ne peut pas être celui du labo : le rendre conscient des VLAN
# changerait le réseau des usages déjà posés dessus. Son numéro de départ est
# haut pour la même raison — on cherche un nom libre, on ne prend pas `vmbr0`.
PONT_DEPART = 9

# L'INDEX DU BANC, et il se VÉRIFIE au lieu de se choisir. Tout l'adressage d'un
# écosystème dérive de ce seul entier : le 2e octet du supernet le porte TEL QUEL
# et la VLAN d'une zone vaut 1000 + index × 10 + zone. Deux dépôts frères qui le
# partageraient dériveraient les mêmes adresses, et le rasage du banc détruirait
# les VM de l'autre en croyant détruire les siennes. `index_libre` refuse ce cas.
# Sites et locataires tirent du MÊME espace, d'où deux valeurs et non une.
INDEX_ECOSYSTEME = 211
INDEX_UNDERLAY = 212

# Le port de l'API d'un Proxmox. Chaîne et non entier : le moteur le compare tel
# quel à ce que porte son fichier d'hébergeur.
PORT_API = "8006"

# LE BANC N'ÉCRIT PAS SA LISTE D'HÔTES, il demande au moteur laquelle amorcer.
# Le plan déclare quelle application vit sur quel hôte, et l'amorçage du socle
# s'en dérive : l'autorité de certification d'abord, puis ce qui s'enrôle auprès
# d'elle. Une seconde liste écrite ici dériverait de la première le jour où le
# modèle déplace une application.
CIBLE_AMORCAGE = "scripts/socle_amorcage.py"

# La forme d'un nom d'hôte, qui sert à distinguer un nom d'une PHRASE : le script
# qui dérive l'amorçage écrit ses erreurs sur la même sortie, et un adaptateur
# fermé par défaut ne doit pas prendre un message pour un hôte.
FORME_HOTE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")

# Les deux liens que le moteur lit, et il les lit PAR LEUR CHEMIN. Son playbook
# de clonage résout `<moteur>/underlay.yml` puis lit `<moteur>/instance/`, sans
# jamais regarder `SETOPS_UNDERLAY` ni `SETOPS_INSTANCE` : ces variables
# suffisent au chemin Python, pas à celui qui matérialise. Les deux noms sont
# ignorés du suivi de version du moteur, donc les poser ne salit pas son
# checkout.
LIEN_UNDERLAY = "underlay.yml"
LIEN_INSTANCE = "instance"
LIENS = (LIEN_UNDERLAY, LIEN_INSTANCE)

# L'ÉTAT D'UN LIEN, vocabulaire CLOS. A_POSER : rien ne porte ce nom. NOTRE :
# c'est déjà le lien du banc, le reposer ne change rien. OCCUPE : autre chose
# est là — un lien vers ailleurs, ou un vrai dossier. INCONNU : on n'a pas su
# regarder. Seuls A_POSER et NOTRE autorisent la suite.
A_POSER = "a_poser"
NOTRE = "notre"
OCCUPE = "occupe"
INCONNU = "inconnu"
ETATS_LIEN = (A_POSER, NOTRE, OCCUPE, INCONNU)

# Les genres de ce que le banc pose, et l'ORDRE INVERSE dans lequel ils se
# défont. Vocabulaire CLOS.
VM = "vm"
PONT = "pont"
API = "api"
ECO = "ecosysteme"
UNDERLAY = "underlay"
# Le lien MONTÉ dans le moteur, et la clé qui ouvre une voûte. Tous deux
# vivent HORS des deux dépôts — l'un dans le moteur, l'autre sous
# `~/.config` — donc effacer les dépôts ne les emporte pas.
LIEN = "lien"
CLE = "cle"
# L'interface ROUTÉE d'une VLAN, posée SUR le pont. Son propre genre parce
# qu'elle a sa propre strophe : retirer celle du pont ne l'emporte pas, et une
# interface orpheline reste à réclamer une passerelle sur un pont disparu.
SVI = "svi"
# LE GABARIT N'EST PAS UN GENRE, et c'est une garantie et non un oubli : il
# survit au banc. Bâti par l'exploitant, ou par le banc sur demande, il sert
# à tous les lancements suivants ; l'empreinte ne le nomme jamais, donc
# `--detruire` ne le défait jamais. Le détruire coûterait la réinstallation
# entière, et un genre qui existe finit par trouver un appelant.
GENRES = (VM, SVI, PONT, API, LIEN, ECO, UNDERLAY, CLE)


# LE NOM QUE `raser` EXIGE, et c'est un verrou et non une commodité : le moteur
# refuse si l'écosystème nommé ne correspond pas à celui qui est MONTÉ. Recopier
# un nom long oblige à regarder ce qu'on détruit.
INSTANCE = "INSTANCE"

# LA MARQUE D'UN NOM QU'ON NE CONNAÎT QU'APRÈS AVOIR DEMANDÉ. Le moteur dérive
# lui-même le nom court de l'écosystème monté et refuse tout autre ; le banc le
# LUI demande, et `etapes_resolues` remplace cette marque par ce qu'il a dit.
# Une valeur écrite ici recomposerait sa règle.
NOM_MONTE = "<nom monté>"


class Etape(NamedTuple):
    """Une étape de la boucle : la cible du moteur, ses variables, sa durée.

    `confirmer` dit si le geste ÉCRIT. La ligne montrée porte toujours
    `CONFIRMER=`, si bien qu'un geste qui simule se distingue d'un geste qui
    écrit à la seule lecture, sans rien savoir du moteur.

    `mesuree` distingue une durée RELEVÉE d'une durée annoncée. Un plan qui les
    confond promet à l'opérateur un temps que personne n'a chronométré.

    `recette` dit que la cible EST la recette d'acceptation du moteur : son
    échec se juge à part, et la boucle va quand même jusqu'au rasage.
    """

    cible: str
    variables: tuple
    duree: str
    confirmer: bool
    mesuree: bool
    recette: bool = False


# LA BOUCLE EST CELLE DU MOTEUR, pas une recomposition de ses morceaux.
# `reconstruire` enchaîne lui-même les flux, la création de la flotte, l'attente,
# l'amorçage du socle puis le déploiement par couches. L'ORDRE Y COMPTE : sans les
# flux D'ABORD, le dossier des règles dérivées est vide et le socle pose un
# pare-feu en refus par défaut SANS AUCUNE RÈGLE. La flotte monte, ssh répond
# depuis l'administration, et tout le reste est mur — une panne qui ne se voit ni
# à la création, ni dans un code de retour. Recomposer les étapes ici laisserait
# tomber celle-là le jour où le moteur en ajoute une.
#
# L'amorçage dérive SES hôtes du plan : l'autorité de certification d'abord,
# puis ce qui s'enrôle auprès d'elle.
#
# LA RECETTE EST REJOUÉE APRÈS UNE PREMIÈRE SAUVEGARDE. `reconstruire` se clôt
# sur la recette d'acceptation du moteur, qui exige d'un hôte sauvegardé un
# instantané à restaurer — et une flotte qui vient de naître n'en a aucun, son
# minuteur ne passant que la nuit. Le banc AJOUTE donc deux cibles du moteur
# après la sienne, sans rien retirer : la sauvegarde immédiate, puis la recette.
# C'est le verdict de cette dernière qui compte.
ETAPES_BOUCLE = (
    Etape("instancier", (), "~5 s", False, True),
    Etape("instancier-appliquer", (("FORCE", "1"),), "~5 s", False, True),
    Etape("reconstruire", (), "~45 min", True, False),
    Etape("sauvegarder-maintenant", (), "~2 min", True, False),
    Etape("valider", (), "~2 min", False, False, True),
    Etape("raser", ((INSTANCE, NOM_MONTE),), "~2 min", True, False),
)


class Prealable(NamedTuple):
    """Une condition à tenir AVANT que quoi que ce soit soit créé.

    `tenu` vaut None quand la mesure elle-même n'a pas abouti. Confondre avec
    False ferait dire « absent » de ce qu'on n'a pas su regarder.
    """

    quoi: str
    tenu: bool | None
    dit: str = ""


class Empreinte(NamedTuple):
    """Ce que le banc a posé, pour pouvoir le défaire.

    `vms` est une suite de (vmid, nom) : le NOM est gardé parce que c'est lui
    qui autorise l'effacement — un VMID se réattribue.

    DEUX DÉPÔTS, pas un. Le locataire porte le plan et ses hôtes ; l'underlay
    porte la grappe et la voûte au jeton. Les deux se posent, donc les deux se
    défont, et pas dans le même ordre : voir `a_defaire`.

    `liens` ET `cles` SONT ENREGISTRÉS, jamais redérivés. Le moteur nomme la clé
    d'une voûte d'après le dépôt qui la porte : le dépôt effacé, il ne la nomme
    plus, et une clé qu'on ne sait plus nommer reste sous `~/.config` pour
    toujours. Chaque chemin est donc gardé — et relu par `lit_empreinte`, qui
    refuse ce qui n'est pas au banc.
    """

    terrain: str
    ecosysteme: str
    underlay: str
    pont: str
    utilisateur: str
    vms: tuple
    liens: tuple = ()
    cles: tuple = ()
    zones: tuple = ()


class Geste(NamedTuple):
    """Un geste de défaite : où le jouer, son genre, ce qu'il vise, le nom.

    `terrain` VOYAGE AVEC LE GESTE. Lu puis jeté, il fallait le redéduire au
    moment de jouer — et le terrain déduit est celui du DERNIER étage posé,
    potentiellement une autre grappe que celle où l'empreinte a été écrite. Les
    VMID d'une grappe seraient détruits sur une autre. C'est ce que fait le
    labo, qui promène `parent_alias` avec chacun de ses gestes.
    """

    terrain: str
    genre: str
    vise: str
    nom: str


class Mesures(NamedTuple):
    """Ce que le banc a RELEVÉ du terrain avant de rien poser.

    Chaque champ vaut None quand la mesure n'a pas abouti, ce qui se distingue
    d'une mesure qui a répondu « non ». Les préalables lisent cette différence :
    l'écran doit dire « pas su regarder » là où c'est le cas, faute de quoi on
    cherche une machine en panne quand c'est la sonde qui n'est pas passée.

    `interfaces` est le texte de /etc/network/interfaces tel qu'il a été lu,
    None s'il ne l'a pas été. Il est GARDÉ, et non seulement consulté pour
    nommer le pont : c'est lui que le terrain relit à son redémarrage, donc
    lui seul dit ce que le pont sera après.
    """

    terrain: str
    elevation: str | None
    liens: tuple
    index_libre: bool | None
    pont: str
    noeud: str = ""
    stockage: str = ""
    uplink: str = ""
    resolveur: str = ""
    adresse_api: str = ""
    interfaces: str | None = ""
    memoire_mo: int | None = None


class VuGabarit(NamedTuple):
    """Ce que la grappe dit du gabarit : son VMID et sa conformité.

    LES DEUX ENSEMBLE parce qu'ils sortent des deux mêmes commandes, et parce
    que le placement du locataire a besoin du VMID que la conformité valide.
    Écrire un VMID sans savoir si ce qu'il porte est clonable donnerait au
    moteur une source où il ne trouverait rien — et son refus parlerait alors
    du nœud qui « ne détient pas le gabarit », jamais du numéro écrit.

    `vmid` vaut 0 quand aucune VM ne porte le nom, ou quand la grappe n'a pas
    répondu : `etat` distingue les deux.
    """

    vmid: int
    etat: str | None


def mesure_le_gabarit(terrain, elevation):
    """Le `VuGabarit` que la grappe déclare. `etat` à None si on n'a pas lu.

    HORS DES PRÉALABLES, ET APRÈS LA POSE. Le gabarit est un artefact du
    SITE : la préparation que le moteur lui applique exige un serveur
    d'artefacts et un résolveur que le plan du site déclare, et le site
    n'existe qu'une fois posé. L'exiger avant la pose refuse au premier tour
    ce que ce tour est seul à rendre possible.

    La grappe est RELUE ici, et aucune valeur d'avant-pose n'est reprise : le
    gabarit peut naître entre les deux, et une valeur gardée dirait alors le
    contraire de ce qui est là.
    """
    vide = VuGabarit(0, None)
    ressources = joue_sur(terrain, cmds_vmids(), elevation)
    if not ressources.reussi:
        return vide
    trouve = lit_gabarit(ressources.sortie)
    if trouve is None:
        return vide
    if trouve == 0:
        return vide._replace(etat=GABARIT_ABSENT)
    config = joue_sur(terrain, cmds_config_vm(trouve), elevation)
    if not config.reussi:
        return vide._replace(vmid=trouve)
    return VuGabarit(trouve, lit_conformite_gabarit(config.sortie))


def ecrit_le_placement(moteur, mesures, vmid_modele):
    """Écrit OÙ le site place son locataire, et quel gabarit il clone. Rend le
    souci, ou « ».

    DEUX FICHIERS, DEUX PROPRIÉTAIRES. Le nœud, le stockage et le gabarit sont
    des objets du SITE : il les déclare dans son plan, et le moteur refuse un
    locataire qui les redit. Le locataire ne garde que ce que le site ne fournit
    pas — le pont de repli d'un clonage manuel — et le VMID du gabarit, qu'il
    reprend quand le site se tait.

    APRÈS LA PORTE DU GABARIT, et c'est tout le sujet : ce fichier nomme le
    VMID du gabarit, et le clonage du moteur cherche ce nœud-là. Un VMID pris
    ailleurs — le premier LIBRE de la plage, par exemple — désigne un numéro
    qui est libre PRÉCISÉMENT parce que le gabarit occupe celui d'avant, et le
    moteur refuse alors sur « aucun nœud ne détient le gabarit », sans jamais
    dire que le numéro venait de là.

    Le dossier n'existe pas encore quand la pose se termine : le générateur
    d'inventaire le créera, mais le clonage lit ce fichier, donc il est écrit
    ici.
    """
    chemins = chemins_du_banc(moteur)
    if chemins is None:
        return "le moteur n'a pas de dossier frère"
    _freres, site, eco = chemins
    groupe = os.path.join(eco, "inventories", INVENTAIRE_BANC, "group_vars")
    plan_site = os.path.join(site, "plan")
    for dossier, nom in (
        (groupe, INVENTAIRE_BANC),
        (plan_site, UNDERLAY_BANC),
    ):
        try:
            os.makedirs(dossier, exist_ok=True)
        except OSError as souci:
            return f"{nom} : {souci.strerror}"
    souci = _ecrit(
        os.path.join(plan_site, INTRANTS_SITE),
        texte_intrants_site(mesures.noeud, mesures.stockage, vmid_modele),
    )
    if souci:
        return souci
    return _ecrit(
        os.path.join(groupe, "proxmox.yml"),
        texte_placement(
            mesures.noeud, mesures.stockage, mesures.pont, vmid_modele
        ),
    )


def exigence_du_gabarit(etat):
    """Ce que le banc exige du gabarit, sous la forme d'un préalable.

    La même forme que les préalables parce que l'écran s'en sert de la même
    façon — une marque, une phrase, et de quoi corriger. Ce qui diffère est
    le MOMENT : celui-ci se joue la pose faite, donc son refus n'est pas
    « rien n'a été tenté ».
    """
    return Prealable(
        quoi=f"le gabarit « {GABARIT} » est conforme",
        tenu=(etat == GABARIT_CONFORME) if etat is not None else None,
        dit=dit_gabarit(etat) if etat is not None else "",
    )


def juge_le_gabarit(exigence):
    """Le code de sortie que cette exigence commande, la pose FAITE.

    NON_CONCLUANTE et non OUTILLAGE : le site est debout, donc « rien n'a été
    tenté » serait faux — c'est la boucle qui n'a pas joué. Une exigence non
    MESURÉE rend le même code : dans les deux cas la boucle ne part pas, et
    l'écran, lui, distingue « non » de « pas su regarder ».
    """
    return SORTIE_OK if exigence.tenu else SORTIE_NON_CONCLUANTE


def prealables(mesures):
    """Les conditions à tenir avant que quoi que ce soit soit créé.

    PURE : elle ne mesure rien, elle JUGE des mesures. C'est ce qui rend
    l'ordre des refus éprouvable sans machine, et ce qui fait qu'un refus
    s'explique toujours de la même façon quel que soit le terrain.

    L'ordre suit le coût de ce qu'on éviterait : le terrain d'abord, sans quoi
    aucune autre mesure ne veut rien dire ; puis ce qui appartient à autrui —
    les liens du moteur — puis ce que le banc aurait à choisir.
    """
    vu = mesures
    return (
        Prealable(
            quoi="un terrain est désigné",
            tenu=bool((vu.terrain or "").strip()),
            dit=""
            if (vu.terrain or "").strip()
            else "aucun étage, aucun alias",
        ),
        Prealable(
            quoi="le terrain se joue, élévation connue",
            tenu=vu.elevation in (TEL_QUEL, ELEVE)
            if vu.elevation is not None
            else None,
            dit=(
                "sudo réclamerait un mot de passe, qu'une session sans"
                " terminal ne peut pas taper"
                if vu.elevation == IMPOSSIBLE
                else ""
            ),
        ),
        Prealable(
            quoi=f"les {len(LIENS)} liens du moteur sont libres ou à nous",
            tenu=(
                all(etat in (A_POSER, NOTRE) for etat in vu.liens)
                if vu.liens and None not in vu.liens
                else None
            ),
            dit=", ".join(
                f"{nom} : {etat}"
                for nom, etat in zip(LIENS, vu.liens or ())
                if etat not in (A_POSER, NOTRE)
            ),
        ),
        Prealable(
            quoi=f"l'index {INDEX_ECOSYSTEME} est libre chez les frères",
            tenu=vu.index_libre,
            dit="" if vu.index_libre else "un dépôt frère le porte déjà",
        ),
        Prealable(
            quoi="un nom de pont est libre sur le terrain",
            tenu=bool((vu.pont or "").strip()),
            dit=""
            if (vu.pont or "").strip()
            else "aucun nom libre, ou la configuration réseau n'a pas été lue",
        ),
        prealable_de_strophe(vu.interfaces, vu.pont),
        Prealable(
            quoi="la grappe nomme un nœud en ligne",
            tenu=bool((vu.noeud or "").strip()),
            dit=""
            if (vu.noeud or "").strip()
            else "aucun nœud en ligne, ou la grappe n'a pas répondu",
        ),
        Prealable(
            quoi=f"un stockage accepte des {CONTENU_IMAGES}",
            tenu=bool((vu.stockage or "").strip()),
            dit=""
            if (vu.stockage or "").strip()
            else "aucun stockage ne DÉCLARE accepter des images de disque",
        ),
        Prealable(
            quoi="le terrain dit par où il sort, et sous quelle adresse",
            tenu=bool((vu.uplink or "").strip())
            and bool((vu.adresse_api or "").strip()),
            dit=""
            if (vu.uplink or "").strip()
            else "aucune route par défaut : le masquage viserait dans le vide",
        ),
        Prealable(
            quoi="le terrain nomme un résolveur joignable d'ailleurs",
            tenu=bool((vu.resolveur or "").strip()),
            dit=""
            if (vu.resolveur or "").strip()
            else "seule une adresse de boucle, qui ne résout rien pour la flotte",
        ),
    )


def juge(prealables):
    """Le code de sortie que ces préalables commandent.

    Un préalable non tenu OU non mesurable rend `OUTILLAGE` : la distinction
    entre « absent » et « pas su regarder » sert à l'écran, pas au verdict —
    dans les deux cas rien n'a été tenté, et c'est ce que 20 veut dire.
    """
    return (
        SORTIE_OK
        if all(p.tenu for p in prealables or ())
        else SORTIE_OUTILLAGE
    )


def manquants(prealables):
    """Les préalables à dire AVANT de créer quoi que ce soit."""
    return tuple(p for p in prealables or () if not p.tenu)


def terrain_par_defaut(rapport):
    """L'alias de l'étage le MOINS profond du dernier rapport, ou « ».

    Le moins profond, et non le plus : un étage suffit, et chacun de plus rend
    tout 15 à 30 fois plus lent. L'alias est le seul point d'entrée stable que
    le labo laisse — l'adresse IP ne figure dans aucun rapport.
    """
    if not isinstance(rapport, dict):
        return ""
    # LES TYPES SONT EXIGÉS. Un niveau absent devenait 0 et gagnait comme « le
    # moins profond » ; des niveaux en texte se comparaient dans l'ordre
    # alphabétique, donc « 9 » après « 10 », à rebours de la raison d'être de
    # cette fonction ; des niveaux mixtes levaient un TypeError. Et « ok » en
    # texte est vrai, si bien qu'un étage RATÉ devenait éligible.
    etages = [
        e
        for e in rapport.get("etages") or ()
        if isinstance(e, dict)
        and e.get("ok") is True
        and isinstance(e.get("niveau"), int)
        and not isinstance(e.get("niveau"), bool)
        and (e.get("alias") or "").strip()
    ]
    if not etages:
        return ""
    return min(etages, key=lambda e: e["niveau"])["alias"].strip()


def pont_libre(interfaces, depart=PONT_DEPART):
    """Le premier `vmbrN` que `/etc/network/interfaces` ne déclare pas, ou « ».

    LU sur le terrain, jamais supposé : reprendre un pont déclaré le
    reconfigurerait, et c'est le réseau d'autre chose.

    TROIS CAS RENDENT « », et ils disent tous la même chose : le terrain n'a
    pas été lu. un texte vide, un texte qui ne déclare aucune interface — un
    `ssh … cat` qui échoue imprime sa plainte, et une plainte n'est pas un
    terrain vierge — et un fichier qui DÉLÈGUE par `source`, car les ponts
    peuvent alors vivre ailleurs, ce que PVE fait par défaut pour sa SDN.
    Aucun numéro libre jusqu'à 99 rend « » aussi.
    """
    texte = interfaces or ""
    lignes = texte.splitlines()
    if any(
        l.split()[:1] in (["source"], ["source-directory"]) for l in lignes
    ):
        return ""
    if not any(l.split()[:1] in (["auto"], ["iface"]) for l in lignes):
        return ""
    for numero in range(max(0, int(depart)), 100):
        nom = f"vmbr{numero}"
        if not any(
            ligne.split()[1:2] == [nom]
            for ligne in texte.splitlines()
            if ligne.split()[:1] in (["auto"], ["iface"])
        ):
            return nom
    return ""


def pont_du_banc(interfaces, deja, depart=PONT_DEPART):
    """Le pont à employer : le SIEN s'il est déjà déclaré, sinon le premier
    libre. Ou « ».

    RÉUTILISER LE SIEN, et non en prendre un de plus. Le premier nom libre change
    dès que le banc a posé un pont : une exécution qui ne relirait pas son
    empreinte en poserait un second à chaque fois, et n'en défairait qu'un — le
    précédent resterait, avec son masquage, sur un réseau que plus rien ne
    nomme. C'est la même distinction que pour ses liens et son index : « déjà à
    nous » n'est pas « occupé ».

    `deja` est le nom que porte l'empreinte, ou « ». Il n'est repris que s'il est
    DÉCLARÉ sur le terrain : nommé dans l'empreinte mais absent de l'hôte, il a
    été retiré à la main, et le reprendre supposerait une strophe qui n'existe
    plus.
    """
    texte = interfaces or ""
    voulu = (deja or "").strip()
    if voulu and any(
        ligne.split()[1:2] == [voulu]
        for ligne in texte.splitlines()
        if ligne.split()[:1] in (["auto"], ["iface"])
    ):
        return voulu
    return pont_libre(texte, depart)


# Les mots qui ouvrent une strophe dans /etc/network/interfaces : ce qui suit
# l'un d'eux n'appartient plus à la strophe précédente, indenté ou non.
OUVRE_STROPHE = ("auto", "iface", "mapping", "source", "source-directory")


def strophe_declaree(interfaces, nom):
    """Les attributs de la strophe « iface <nom> », ou None si elle n'y est pas.

    Rend {attribut: valeur}, la première valeur de chaque attribut. Les deux
    graphies qu'ifupdown accepte, « bridge_vlan_aware » et
    « bridge-vlan-aware », se lisent sous la seconde : la comparaison porte
    sur ce que l'attribut fait, pas sur son orthographe.
    """
    nom = (nom or "").strip()
    if not nom:
        return None
    attributs = None
    for ligne in (interfaces or "").splitlines():
        mots = ligne.split()
        if not mots or mots[0].startswith("#"):
            continue
        if mots[0] in OUVRE_STROPHE or mots[0].startswith("allow-"):
            if attributs is not None:
                break
            if mots[0] == "iface" and mots[1:2] == [nom]:
                attributs = {}
            continue
        if attributs is not None:
            cle = mots[0].replace("_", "-")
            attributs.setdefault(cle, " ".join(mots[1:]))
    return attributs


def strophe_attendue(nom, cidr):
    """Ce que la strophe du pont doit porter pour qu'il revienne utilisable.

    Les trois attributs dont l'absence ne se voit qu'au redémarrage : sans
    l'adresse la flotte perd sa passerelle ; sans l'adresse matérielle un pont
    sans port prend celle de sa dernière carte, ou 00:00:… quand il n'en a
    plus, et ses sous-interfaces refusent de monter ; sans le filtrage de VLAN
    une carte taguée démarre et reste injoignable.
    """
    return {
        "address": cidr,
        "hwaddress": proxmox_deploy().mac_du_pont(nom),
        "bridge-vlan-aware": "yes",
    }


def ecarts_de_strophe(interfaces, nom, cidr):
    """Ce qui sépare la strophe déclarée de `nom` de celle que le banc pose.

    None si le texte n'a pas été lu. () si la strophe est absente — rien n'est
    encore déclaré, la pose l'écrira — ou si elle porte ce qu'il faut. Sinon,
    un écart lisible par attribut.
    """
    if interfaces is None:
        return None
    vu = strophe_declaree(interfaces, nom)
    if vu is None:
        # UN « auto <nom> » SANS SA STROPHE compte pour la pose comme une
        # déclaration : elle n'écrit alors rien, et le pont ne monte jamais
        # au démarrage.
        seul = any(
            ligne.split()[:1] == ["auto"] and nom in ligne.split()[1:]
            for ligne in (interfaces or "").splitlines()
        )
        return (
            ("« auto » sans strophe « iface », que la pose ne réécrit pas",)
            if seul
            else ()
        )
    return tuple(
        f"{cle} : {vu.get(cle) or 'absent'} au lieu de {voulu}"
        for cle, voulu in strophe_attendue(nom, cidr).items()
        if (vu.get(cle) or "").lower() != voulu.lower()
    )


def prealable_de_strophe(interfaces, pont, cidr=""):
    """Le préalable qui juge la strophe du pont, déclarée sur le terrain.

    C'EST LA SEULE MESURE QUI PRÉDIT LE REDÉMARRAGE. La pose rejoue `ifup` ou
    son repli à chaque lancement, et le pont remonte pour CETTE exécution ;
    mais elle n'écrit jamais par-dessus une strophe existante, donc une
    strophe fausse survit à tous les lancements et refait tomber le pont au
    redémarrage suivant du terrain.
    """
    ecarts = ecarts_de_strophe(interfaces, pont, cidr or CIDR_PONT_BANC)
    return Prealable(
        quoi="la strophe du pont, s'il est déclaré, est celle que le banc pose",
        tenu=None if ecarts is None else not ecarts,
        dit=(
            "; ".join(ecarts)
            + " — la pose n'écrit jamais par-dessus une strophe : --detruire,"
            " puis relancer"
            if ecarts
            else ""
        ),
    )


class Constat(NamedTuple):
    """Ce que le terrain dit du pont du banc, après coup.

    LES DEUX FAITS SE SÉPARENT parce que la pose les dissocie : son repli monte
    le pont par « ip link add », qui ne demande aucun filtrage de VLAN. Un pont
    DEBOUT MAIS NON FILTRANT est alors le pire des trois états, car la carte
    taguée d'une VM y démarre et reste injoignable — la panne ne se voit ni à la
    création, ni dans un code de retour.

    `vlan` vaut None quand le pont a été lu sans que le champ y soit : « pas vu »
    n'est pas « ne filtre pas ».

    `adresses` et `mac` sont ce que le pont PORTE, lu au même passage : un
    `ifup` peut rendre 0 en laissant le pont sans son adresse, et le repli de
    la pose avale l'échec de son « ip addr add ». Debout et filtrant, un tel
    pont laisse la flotte sans passerelle.
    """

    debout: bool
    vlan: bool | None
    adresses: tuple = ()
    mac: str = ""

    @property
    def utilisable(self) -> bool:
        """Le banc peut-il clonner dessus ? Les deux faits, ou rien."""
        return self.debout and self.vlan is True

    def tient(self, cidr, mac):
        """Utilisable, ET porteur de l'adresse et de la MAC que la pose lui
        donne. La casse de la MAC ne compte pas : le noyau l'écrit en
        minuscules, une strophe peut l'écrire autrement."""
        return (
            self.utilisable
            and cidr in self.adresses
            and self.mac.lower() == (mac or "").lower()
        )


# Borne d'une CIBLE du moteur. `reconstruire` crée les VM, attend qu'elles
# répondent, amorce l'autorité de certification puis déploie par couches : elle
# dure des dizaines de minutes sur un hyperviseur imbriqué. La borne existe pour
# qu'une grappe qui ne répond plus rende la main, pas pour hâter le geste.
# Une flotte complète — identité, observabilité, supervision, TLS partout —
# dépasse deux heures sur un terrain imbriqué de quatre cœurs.
DELAI_ETAPE = 4 * 3600

# Borne d'une commande jouée sur le terrain. Un `qm destroy` ou un `apt` prend
# des minutes sur un Proxmox imbriqué ; la borne existe pour qu'une grappe qui
# ne répond plus rende la main.
DELAI_TERRAIN = 900

# La marque qui remplace un secret dans un texte qu'on montre. Sa longueur ne
# dit rien de celle du secret : un gabarit de longueur est déjà un indice.
EXPURGE = "«secret retiré»"


# COMMENT JOUER SUR CE TERRAIN, vocabulaire CLOS. TEL_QUEL : la session est déjà
# root, rien à envelopper. ELEVE : il faut passer par `sudo`, qui répond sans mot
# de passe. IMPOSSIBLE : il le faudrait et `sudo` demanderait un mot de passe —
# ce qu'une session sans terminal ne peut pas taper. None, hors vocabulaire, dit
# qu'on n'a pas su lire.
TEL_QUEL = "tel_quel"
ELEVE = "eleve"
IMPOSSIBLE = "impossible"
ELEVATIONS = (TEL_QUEL, ELEVE, IMPOSSIBLE)

# Ce que la sonde d'élévation imprime. Deux faits sur deux lignes plutôt que
# deux commandes : l'exécuteur ne rend que la sortie de la DERNIÈRE, et la
# première serait perdue.
SONDE_ELEVATION = (
    "printf 'uid=%s\\n' \"$(id -u)\"; "
    "sudo -n true 2>/dev/null && echo 'sudo=oui' || echo 'sudo=non'"
)


def cmds_elevation():
    """La commande qui dit comment jouer sur ce terrain.

    DEUX QUESTIONS, et la seconde n'a de sens que si la première dit non :
    sommes-nous root, et sinon `sudo` répond-il SANS mot de passe ? Une session
    ssh sans terminal ne peut pas en taper un — un sudo interactif n'échoue pas,
    il ATTEND, et l'épreuve pend jusqu'à sa borne.
    """
    return [SONDE_ELEVATION]


def lit_elevation(sortie):
    """Comment jouer sur ce terrain, ou None si la sonde ne s'est pas lue.

    Les outils d'un hyperviseur vivent dans `/usr/sbin`, que le PATH d'une
    session ssh non interactive ne porte pas, et son démon de grappe ne parle
    qu'à root : une commande jouée sans élévation ne dit pas « refusé », elle
    dit « commande introuvable » ou se plaint de son canal de communication.

    Fermé par défaut : les DEUX lignes sont exigées. Une sonde qui n'aurait
    imprimé que l'une, parce que la seconde a été coupée, ferait conclure sur la
    moitié de la réponse.
    """
    texte = sortie or ""
    uid, sudo = None, None
    for ligne in texte.splitlines():
        nu = ligne.strip()
        if nu.startswith("uid="):
            reste = nu[4:].strip()
            uid = int(reste) if reste.isdigit() else None
        elif nu.startswith("sudo="):
            reponse = nu[5:].strip()
            sudo = reponse if reponse in ("oui", "non") else None
    if uid is None or sudo is None:
        return None
    if uid == 0:
        return TEL_QUEL
    return ELEVE if sudo == "oui" else IMPOSSIBLE


def elevation_du_terrain(terrain):
    """Sonde `terrain` et rend son élévation, ou None.

    La sonde elle-même se joue TEL_QUEL : c'est justement ce qu'elle mesure, et
    l'envelopper d'un `sudo` dont on ne sait pas encore s'il répond ferait pendre
    la mesure qui devait l'éviter.
    """
    fait = joue_sur(terrain, cmds_elevation(), TEL_QUEL, delai=60)
    return lit_elevation(fait.sortie) if fait.reussi else None


class Fait(NamedTuple):
    """Ce qu'une suite de commandes a rendu sur le terrain.

    `code` vaut None quand ssh lui-même n'a pas pu tourner — hôte inconnu,
    binaire absent, délai dépassé. C'est un verdict, pas une absence : un
    appelant qui le confondrait avec zéro annoncerait une réussite.

    `jouees` compte les commandes qui ont VRAIMENT tourné. Une suite qui
    s'arrête à la troisième sur cinq a laissé la grappe à moitié faite, et
    c'est ce nombre qui dit où reprendre — pas le code de retour.
    """

    code: int | None
    sortie: str
    jouees: int

    @property
    def reussi(self) -> bool:
        """Tout a rendu zéro, ET quelque chose a tourné.

        `jouees > 0` N'EST PAS UNE PRÉCAUTION DE STYLE. Un constructeur de
        commandes qui ne peut pas bâtir refuse par une liste VIDE, et une suite
        vide rendrait « code 0, rien à signaler » : le pont n'aurait jamais été
        posé et l'écran dirait qu'il l'est. C'est le même défaut qu'un verdict
        jeté, arrivé par l'autre bout.
        """
        return self.code == 0 and self.jouees > 0


def ssh_argv(terrain, commande, elevation=TEL_QUEL):
    """L'argv qui joue `commande` sur `terrain`, ou None.

    Bâti par le module du labo qui sait déjà joindre une machine : un second
    jeu d'options dériverait du premier, et c'est l'option manquante qui pend
    une épreuve lancée pour des heures sans surveillance.

    `terrain` est un ALIAS ssh, pas une adresse : il porte son utilisateur, son
    port et son rebond dans la configuration de ssh, et l'alias reste le même
    quand l'adresse change.

    UNE SEULE OPTION S'AJOUTE, et ce n'est pas un second jeu. Le banc LIT la
    sortie de ses commandes ; les appelants du labo n'en lisent que le code de
    retour. Or ssh écrit de lui-même « Permanently added ... to the list of
    known hosts » sur la sortie d'erreur à chaque connexion, puisque le fichier
    des hôtes connus est jeté — une ligne qui n'est pas la réponse de la
    commande, qui porte une adresse, et qui fait passer une réponse d'une ligne
    pour une réponse bavarde. `LogLevel=ERROR` la retire en laissant passer les
    vraies erreurs, celles qui disent pourquoi un pas a échoué.
    """
    import sys

    if not (terrain or "").strip() or not (commande or "").strip():
        return None
    chemin = os.path.join(RACINE, "long_test")
    if chemin not in sys.path:
        sys.path.insert(0, chemin)
    try:
        import install_nixos
    except ImportError:
        return None
    base = install_nixos.ssh_base(terrain.strip())
    # L'ENVELOPPE VIENT DU DÉPÔT. « sudo sh -c '<tout>' » et non « sudo <tout> » :
    # une commande du banc est souvent une SUITE, avec un `||`, un tube ou une
    # redirection, et préfixer n'élèverait que son premier mot.
    from script.remote.appliance_ssh import wrap_privilege

    joue = wrap_privilege(commande, "sudo" if elevation == ELEVE else "")
    return tuple(base[:1] + ["-o", "LogLevel=ERROR"] + base[1:] + [joue])


def joue_sur(terrain, cmds, elevation, delai=DELAI_TERRAIN):
    """Joue `cmds` sur `terrain`, dans l'ordre, et rend un `Fait`. Ne lève jamais.

    `elevation` EST EXIGÉE, sans valeur par défaut : on ne joue pas sur une
    machine sans avoir décidé comment. Un défaut la ferait omettre, et une
    commande d'hyperviseur jouée sans élévation se plaint de son canal de
    communication au lieu de dire « refusé » — un diagnostic qui envoie
    chercher un démon en panne là où il n'y a qu'un compte sans droits. Toute
    valeur hors de TEL_QUEL et ELEVE fait refuser SANS RIEN JOUER.

    S'ARRÊTE À LA PREMIÈRE QUI ÉCHOUE. Les commandes du banc se suivent — un
    pont avant la carte qui s'y branche, un utilisateur avant son jeton — et
    poursuivre après un échec joue la suite sur un terrain qui n'est plus celui
    qu'elle suppose. Le `Fait` rendu porte la sortie de CELLE qui a échoué,
    parce que c'est elle qui dit pourquoi.

    LA SORTIE N'EST PAS EXPURGÉE ICI. Elle ne peut pas l'être : le secret qu'un
    pas rend n'est connu qu'après l'avoir lue. L'appelant l'extrait, puis passe
    par `expurge` pour tout ce qu'il montre ou journalise.

    UNE COMMANDE PEUT ÊTRE UN COUPLE (commande, entrée) : l'entrée voyage sur
    l'entrée standard de ssh, jamais sur la ligne de commande — que sudo
    journalise, et qu'on lit dans la table des processus.
    """
    if elevation not in (TEL_QUEL, ELEVE):
        return Fait(None, "", 0)
    sortie, jouees = "", 0
    for commande in cmds or ():
        commande, entree = (
            commande if isinstance(commande, tuple) else (commande, None)
        )
        argv = ssh_argv(terrain, commande, elevation)
        if argv is None:
            return Fait(None, sortie, jouees)
        vu = runner_du_banc().jouer(argv, delai=delai, entree=entree)
        jouees += 1
        if vu.code != 0:
            return Fait(vu.code, vu.sortie, jouees)
        sortie = vu.sortie
    return Fait(0, sortie, jouees)


def runner_du_banc():
    """L'exécuteur du dépôt, chargé à l'appel.

    Chargé ici et non en tête de fichier : le banc se lit et s'éprouve sans
    que le paquet du menu soit importable, et une épreuve du plan n'a pas
    besoin de lui.
    """
    import sys

    if RACINE not in sys.path:
        sys.path.insert(0, RACINE)
    from script.setops import runner

    return runner


def expurge(texte, secret):
    """`texte`, chaque occurrence de `secret` remplacée par une marque.

    TOUT CE QUE LE BANC MONTRE OU JOURNALISE PASSE PAR ICI. Le secret d'un
    jeton d'API ne s'affiche qu'à sa création : il traverse la mémoire du banc
    entre la grappe qui le rend et la voûte qui le chiffre, et un écran ou un
    journal qui l'attrape au passage le rend permanent.

    Un secret vide n'expurge RIEN, et c'est correct : il n'y a rien à retirer,
    et remplacer la chaîne vide marquerait chaque caractère du texte.
    """
    if not (secret or "").strip():
        return texte or ""
    return (texte or "").replace(secret.strip(), EXPURGE)


def expurge_tous(texte, secrets):
    """`texte`, chaque secret de `secrets` remplacé par une marque.

    LE PLUS LONG D'ABORD. Deux secrets dont l'un est le préfixe de l'autre
    laisseraient la queue du long en clair si le court passait en premier.
    """
    vu = texte or ""
    for secret in sorted(secrets or (), key=len, reverse=True):
        vu = expurge(vu, secret)
    return vu


def cmds_constater_pont(nom):
    """La commande qui dit si le pont est debout et s'il filtre les VLAN.

    `ip -d link show` ET NON UNE LECTURE DE /sys : c'est la commande que le
    dépôt lit déjà pour les ponts, et sa ligne de détail porte
    « vlan_filtering 0|1 ». Un second chemin vers le même fait dériverait du
    premier.

    LES ADRESSES SUR LA MÊME LIGNE DE SHELL : `joue_sur` ne garde que la
    sortie de la dernière commande, et l'adresse se lit avec le reste.
    """
    dev = shlex.quote(str(nom))
    return [f"ip -d link show dev {dev}; ip -o -4 addr show dev {dev}"]


def lit_constat_pont(sortie, nom):
    """Le `Constat` que porte cette sortie, ou None si elle ne se lit pas.

    TROIS RÉPONSES POUR TROIS CAS. `Constat(False, None)` dit « le pont n'est pas
    là », ce que le noyau AFFIRME par « Device "x" does not exist ». None dit
    « on n'a pas su lire », et sur ce doute l'appelant ne conclut rien. Les
    confondre ferait poser un pont par-dessus un autre, ou déclarer absent un
    pont qui filtre.
    """
    texte = sortie or ""
    nom = (nom or "").strip()
    if not nom:
        return None
    if f'Device "{nom}" does not exist' in texte:
        return Constat(debout=False, vlan=None)
    debout = any(
        re.match(rf"^\d+:\s+{re.escape(nom)}:", ligne)
        for ligne in texte.splitlines()
    )
    if not debout:
        return None
    # Le champ se lit par son NOM suivi de sa valeur : « vlan_default_pvid 1 »
    # porte le même chiffre et ne dit rien du filtrage.
    prise = re.search(r"\bvlan_filtering\s+(\d+)\b", texte)
    vlan = None if prise is None else prise.group(1) == "1"
    adresses = tuple(
        re.findall(
            rf"^\d+:\s+{re.escape(nom)}\s+inet\s+(\S+)", texte, re.MULTILINE
        )
    )
    ether = re.search(r"\blink/ether\s+([0-9A-Fa-f:]{17})\b", texte)
    return Constat(
        debout=True,
        vlan=vlan,
        adresses=adresses,
        mac=ether.group(1).lower() if ether else "",
    )


def cmds_vms_vivantes_du_pont(pont):
    """La commande qui nomme les VM EN MARCHE dont une carte tient à `pont`.

    EN MARCHE SEULEMENT, et la distinction porte tout le geste : le tap d'une VM
    qui tourne est détruit avec son pont et rien ne le recrée tant qu'elle vit.
    Celui d'une VM ARRÊTÉE se crée à son démarrage ; un gabarit, qui ne tourne
    jamais, nomme donc le pont sans rien risquer.

    LUE DANS LES FICHIERS DE CONFIGURATION, et non par `qm config` VM par VM : le
    nombre d'appels ne dépend alors pas du nombre de VM de la grappe.

    LA VALEUR EST BORNÉE À DROITE par « , » ou la fin de ligne. Sans cette borne,
    « vmbr9 » apparierait « vmbr90 », et le refus nommerait les VM d'un pont
    qu'on ne touche pas.
    """
    if not (pont or "").strip():
        return []
    return [
        f"p={shlex.quote(pont.strip())}; "
        "v=$(qm list 2>/dev/null"
        ' | awk \'NR>1 && $3=="running"{printf " %s ", $1}\'); '
        "for f in /etc/pve/qemu-server/*.conf; do "
        '[ -e "$f" ] || continue; '
        'grep -qE "bridge=$p(,|\\$)" "$f" || continue; '
        'n=$(basename "$f" .conf); '
        'case "$v" in *" $n "*) '
        "printf '%s %s\\n' \"$n\" "
        '"$(sed -n \'s/^name: //p\' "$f" | head -1)";; esac; '
        "done"
    ]


def lit_vms_du_pont(sortie):
    """Les (vmid, nom) que `sortie` nomme, ou None si elle ne se lit pas.

    UNE SORTIE VIDE REND (), et c'est le cas normal : aucune VM n'y tient. Une
    ligne qui n'a pas la forme attendue rend None et fait refuser TOUTE la
    lecture — un pont dont on lit mal les locataires doit se traiter comme un
    pont qui en porte, jamais comme un pont libre.
    """
    vues = []
    for ligne in (sortie or "").splitlines():
        if not ligne.strip():
            continue
        morceaux = ligne.split(None, 1)
        if len(morceaux) != 2 or not morceaux[0].isdigit():
            return None
        vues.append((morceaux[0], morceaux[1].strip()))
    return tuple(vues)


def vms_vivantes_du_pont(terrain, pont, elevation):
    """Les VM en marche que `pont` porte encore, ou None. Ne lève jamais.

    None DIT « ON N'A PAS SU », et l'appelant refuse sur ce doute plutôt que de
    retirer un pont dont il ignore les locataires.
    """
    cmds = cmds_vms_vivantes_du_pont(pont)
    if not cmds:
        return ()
    vu = joue_sur(terrain, cmds, elevation)
    return lit_vms_du_pont(vu.sortie) if vu.reussi else None


def refus_du_pont(pont, vivantes, siennes=()):
    """Ce que `pont` oppose à son démontage, ou « ». Ne lève jamais.

    UN PONT NE SE RETIRE PAS SOUS UNE VM QUI TOURNE. Son tap est détruit avec lui
    et rien ne le recrée tant qu'elle vit : la VM reste « en marche » et
    définitivement injoignable. Le lancement suivant attend alors sa flotte dix
    minutes et refuse en la NOMMANT, sans un mot du pont qu'on lui a retiré — le
    diagnostic le plus coûteux que ce script puisse produire.

    `vivantes` À None FAIT REFUSER : un pont dont on ignore les locataires se
    traite comme un pont qui en porte, jamais comme un pont libre.

    `siennes` NE COMPTE PAS : ces VM-là sont nommées par l'empreinte et partent
    AVANT le pont. Ce qui reste est ce que l'empreinte ne nomme pas — la flotte
    que le moteur matérialise depuis le plan du locataire.

    Le refus rendu porte le REMÈDE autant que la cause : nommer ce qui bloque
    sans dire par quel geste s'en défaire laisse l'opérateur devant un mur.
    """
    if not (pont or "").strip():
        return ""
    nom = pont.strip()
    if vivantes is None:
        return f"le terrain n'a pas dit ce qui tient à « {nom} »"
    etrangeres = [(v, n) for v, n in vivantes if v not in (siennes or ())]
    if not etrangeres:
        return ""
    lignes = [f"« {nom} » porte encore {len(etrangeres)} VM en marche :"]
    lignes += [f"     {vmid:<12} {vu}" for vmid, vu in etrangeres]
    lignes.append(
        "   les raser d'abord — le moteur les matérialise depuis le plan, et"
    )
    lignes.append(
        "   l'empreinte ne les nomme donc pas. Retirer le pont sous elles les"
    )
    lignes.append("   laisserait en marche et injoignables.")
    return "\n".join(lignes)


# LE RÉSEAU DU BANC, et il n'est pas celui du labo. Le labo pose son pont interne
# en 10.10.10.1/24 ; sur un plancher où il l'a déjà fait, un banc qui reprendrait
# ce réseau y dupliquerait l'adresse de la passerelle, et les deux ponts se
# disputeraient le trafic. Le NOM du pont se cherche libre — `pont_libre` — donc
# son réseau doit l'être aussi, et le plus simple est qu'il soit à lui seul.
#
# Hors du 10/8 exprès : l'adressage d'un locataire y dérive tout son supernet de
# son index, et une fabrication posée dans la même classe A pourrait y tomber.
CIDR_PONT_BANC = "192.168.212.1/24"


def cmds_pont(nom, cidr, uplink=""):
    """Les commandes qui posent le pont du banc, conscient des VLAN.

    Bâties par le module qui sait déjà poser un pont, avec son drapeau : une
    seconde strophe écrite ici dériverait de la première.
    """
    return list(
        proxmox_deploy().bridge_setup_cmds(
            nom=nom, cidr=cidr, uplink=uplink, vlan_aware=True
        )
    )


def proxmox_deploy():
    """Le module qui pose les ponts, importé à la demande.

    À LA DEMANDE parce que le banc se charge aussi comme script, hors du
    paquet : la racine du dépôt n'est alors dans le chemin qu'une fois
    ajoutée ici.
    """
    import sys

    if RACINE not in sys.path:
        sys.path.insert(0, RACINE)
    from script.proxmox import proxmox_deploy as pve

    return pve


# Où le banc commence à chercher un VMID libre pour BÂTIR son gabarit. 9000 est
# la convention du moteur pour un modèle ; le banc part de là et monte, parce
# qu'une grappe qu'on possède en a peut-être déjà un. Ce numéro ne sert qu'à la
# construction : le placement nomme ensuite celui que le NOM retrouve.
VMID_GABARIT_DEPART = 9000
VMID_GABARIT_FIN = 9100


def cmds_vmids():
    """La commande qui liste les VMID de TOUTE la grappe.

    De la grappe et non du nœud : un VMID est unique à l'échelle du cluster, et
    `qm list` ne voit que la machine où il tourne. Choisir un numéro libre
    localement le prendrait à une VM d'un autre nœud.
    """
    return ["pvesh get /cluster/resources --type vm --output-format json"]


def lit_vmids(sortie):
    """Les VMID que la grappe déclare, ou None.

    Fermé par défaut : ce qui n'est pas une liste d'objets portant un VMID
    entier fait refuser TOUTE la lecture. Une lecture partielle ferait croire
    un numéro libre alors qu'il est pris, et `qm create` échouerait au milieu
    de la fabrication — après le téléchargement de l'installateur.

    Une grappe sans aucune VM rend `()` : « rien à nommer » est une réponse.
    """
    texte = sortie or ""
    debut = texte.find("[")
    if debut < 0:
        return None
    try:
        lu, _fin = json.JSONDecoder().raw_decode(texte[debut:])
    except ValueError:
        return None
    if not isinstance(lu, list):
        return None
    vus = []
    for entree in lu:
        if not isinstance(entree, dict):
            return None
        vmid = entree.get("vmid")
        if isinstance(vmid, bool) or not isinstance(vmid, int):
            return None
        vus.append(vmid)
    return tuple(vus)


def gabarit_libre(vmids, depart=VMID_GABARIT_DEPART):
    """Le premier VMID libre à partir de `depart`, ou 0.

    LU sur la grappe, jamais supposé. `vmids` à None — la grappe n'a pas
    répondu — rend 0 : prendre un numéro sans savoir lesquels sont pris
    reviendrait à parier sur la VM de quelqu'un d'autre. 0 dit « pas de
    numéro », et c'est le seul entier qu'un VMID ne peut pas valoir.
    """
    if vmids is None:
        return 0
    pris = set(vmids)
    for numero in range(max(0, int(depart)), VMID_GABARIT_FIN):
        if numero not in pris:
            return numero
    return 0


# Le fichier du plan du SITE qui déclare son gabarit et où il place ses
# locataires. Le moteur le lit à côté de l'underlay monté, sous `plan/`.
INTRANTS_SITE = "10-intrants.yml"

# CE QUE LE SITE DÉCIDE, et que le plan d'un locataire ne porte plus : le moteur
# refuse un locataire qui redit l'un de ces deux, et ne lit que ceux du site.
CLES_DU_SITE = ("proxmox_clone_noeud", "proxmox_clone_stockage")


def _placement_lisible(noeud, stockage, pont, vmid_modele, gabarit):
    """Le VMID entier si toutes les pièces sont là, ou None."""
    if not all((vu or "").strip() for vu in (noeud, stockage, pont, gabarit)):
        return None
    try:
        vmid = int(vmid_modele)
    except (TypeError, ValueError):
        return None
    return vmid if vmid >= 1 else None


def texte_intrants_site(noeud, stockage, vmid_modele, gabarit=GABARIT):
    """Le `plan/10-intrants.yml` du site du banc : son gabarit et le nœud où il
    place ses locataires. Ou « ».

    LE SITE PLACE, LE LOCATAIRE REÇOIT. Le clonage prend le VMID, le nœud et le
    stockage du gabarit que le site déclare, par-dessus ce que dirait le
    locataire ; un site muet laisse le moteur retomber sur le premier nœud
    qu'il connaît, qui n'est pas forcément celui du banc. Le matériel est celui
    que le banc exige du gabarit, déclaré pour que le site dise ce qu'il clone.
    """
    vmid = _placement_lisible(noeud, stockage, "-", vmid_modele, gabarit)
    if vmid is None:
        return ""
    materiel = "".join(f"  {cle}: {val}\n" for cle, val in MATERIEL_GABARIT)
    return f"""---
# Le gabarit et le placement que le SITE du banc décide pour ses locataires.
gabarit:
  vmid: {vmid}
  nom: {gabarit.strip()}
  noeud: {noeud.strip()}
  stockage: {stockage.strip()}
{materiel}placement_locataires:
  noeud: {noeud.strip()}
"""


def texte_placement(noeud, stockage, pont, vmid_modele, gabarit=GABARIT):
    """Le `group_vars/proxmox.yml` du locataire : ce que le site ne dit pas.
    Ou « ».

    NI NŒUD NI STOCKAGE : ce sont des objets du site, déclarés dans son plan
    (`texte_intrants_site`), et le moteur refuse un locataire qui les redit.
    Ils restent EXIGÉS en argument, parce qu'un placement dont le site ne
    saurait rien n'a rien à écrire ici non plus. Le VMID et le nom du gabarit
    sont le repli que le moteur reprend quand le site se tait. Le reste de
    l'adressage dérive du seul index, ce qui rend le locataire portable d'une
    fabric à l'autre.

    LE PONT EN EST, ICI, ET C'EST UN REPLI. Le générateur d'inventaire pose un
    pont par hôte quand la fabric a une SDN, dérivé du réseau virtuel de sa
    zone. Sans SDN, il ne pose rien et le clonage retombe sur cette valeur —
    qui vaut `vmbr0` par défaut. Une carte étiquetée sur un pont qui n'est pas
    conscient des VLAN démarre et reste injoignable, et la panne ne se voit ni
    à la création, ni dans un code de retour : le banc nomme donc SON pont.
    """
    vmid = _placement_lisible(noeud, stockage, pont, vmid_modele, gabarit)
    if vmid is None:
        return ""
    return f"""---
# Ce que le locataire du BANC garde de son placement ; le nœud et le stockage
# sont au plan du site. L'adressage n'est PAS ici : il dérive de l'index.
proxmox_clone_vmid_modele: {vmid}
proxmox_clone_source_nom: {gabarit.strip()}
proxmox_clone_pont: {pont.strip()}
"""


# CE QU'ON DEMANDE AU MOTEUR sur ses dossiers frères. Lancé chez lui, avec son
# python : sa règle de découverte a déjà changé une fois, et la deviner du nom
# d'un dossier la ferait diverger en silence.
SONDE_INSTANCES = (
    "import json, sys; sys.path.insert(0, 'scripts');"
    " import instances; print(json.dumps(instances.decouvrir()))"
)

# Le groupe que le générateur d'inventaire du moteur remplit des hôtes ACTIFS.
# C'est lui que la matérialisation et le rasage lisent.
GROUPE_ACTIFS = "hotes_actifs"

# Les trois valeurs qu'une zone exige pour être routée. L'étiquette dit QUEL
# domaine, la passerelle QUI y répond, le préfixe JUSQU'OÙ il s'étend.
CHAMPS_ZONE = ("proxmox_vlan", "proxmox_passerelle", "proxmox_cidr")


class Zone(NamedTuple):
    """Un domaine de diffusion à router : son étiquette et sa passerelle.

    `cidr` porte la passerelle AVEC son préfixe, ce que la strophe d'une
    interface attend. Le séparer ferait recomposer la chaîne à chaque appelant,
    et l'un d'eux finirait par oublier le préfixe — sans quoi la dérivation le
    suppose à /32 et l'interface monte sans masque.
    """

    vlan: int
    cidr: str


def lit_inventaire(chemin):
    """L'inventaire généré, ou None. Ne lève jamais.

    Lu ici plutôt que par l'appelant : `zones_a_router` reste alors une fonction
    PURE, éprouvable sans fichier.
    """
    import sys

    if RACINE not in sys.path:
        sys.path.insert(0, RACINE)
    try:
        import yaml
    except ImportError:
        return None
    try:
        with open(chemin, encoding="utf-8") as ouvert:
            lu = yaml.safe_load(ouvert.read())
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return None
    return lu if isinstance(lu, dict) else None


def zones_a_router(inventaire):
    """Les zones que les hôtes ACTIFS exigent, sans doublon. Ou None.

    DÉRIVÉ DE L'INVENTAIRE GÉNÉRÉ, jamais recalculé. C'est le moteur qui tire la
    VLAN et la passerelle de chaque zone du seul index du plan ; une seconde
    dérivation écrite ici divergerait de la sienne le jour où sa règle change, et
    le banc routerait alors des domaines où personne n'habite.

    Fermé par défaut : un hôte actif à qui manque l'une des trois valeurs fait
    refuser TOUTE la lecture. Router une zone sur deux laisse la moitié de la
    flotte injoignable, et rien dans l'inventaire ne dira laquelle — le
    déploiement échouera sur un hôte qui « ne répond pas ».

    Zéro hôte actif rend `()` : il n'y a rien à router, ce qui est une réponse.
    """
    # CHAQUE NIVEAU EST VÉRIFIÉ AVANT D'ÊTRE PARCOURU. Un `all` qui n'est pas un
    # dictionnaire faisait LEVER au lieu de refuser, et une exception remonte
    # très loin de l'inventaire qui l'a causée. Un inventaire se lit aussi après
    # avoir été édité à la main.
    if not isinstance(inventaire, dict):
        return None
    tout = inventaire.get("all")
    if tout is None:
        return ()
    if not isinstance(tout, dict):
        return None
    enfants = tout.get("children")
    if enfants is None:
        return ()
    if not isinstance(enfants, dict):
        return None
    groupe = enfants.get(GROUPE_ACTIFS)
    if groupe is None:
        return ()
    if not isinstance(groupe, dict):
        return None
    hotes = groupe.get("hosts")
    if hotes is None:
        return ()
    if not isinstance(hotes, dict):
        return None
    vues = []
    for nom in sorted(hotes):
        variables = hotes[nom]
        if not isinstance(variables, dict):
            return None
        vlan, passerelle, prefixe = (
            variables.get(champ) for champ in CHAMPS_ZONE
        )
        if isinstance(vlan, bool) or not isinstance(vlan, int):
            return None
        if not isinstance(passerelle, str) or not passerelle.strip():
            return None
        try:
            prefixe = int(prefixe)
        except (TypeError, ValueError):
            return None
        zone = Zone(vlan, f"{passerelle.strip()}/{prefixe}")
        if zone not in vues:
            vues.append(zone)
    return tuple(vues)


def cmds_svi(zone, pont, uplink=""):
    """Les commandes qui posent l'interface routée de `zone` sur `pont`.

    Bâties par le module qui sait déjà poser une interface à distance, avec
    toutes ses leçons — le verrou d'ifupdown2, le refus de tout recharger, le
    nom échappé dans le motif d'idempotence. Une seconde strophe écrite ici les
    perdrait une à une.
    """
    import sys

    if zone is None or not (pont or "").strip():
        return []
    if RACINE not in sys.path:
        sys.path.insert(0, RACINE)
    from script.proxmox import proxmox_deploy as pve

    return list(
        pve.svi_setup_cmds(
            pont=pont, vlan=zone.vlan, cidr=zone.cidr, uplink=uplink
        )
    )


def cmds_jeton(utilisateur=UTILISATEUR_API, jeton=JETON_API):
    """Les commandes qui créent l'utilisateur d'API et son jeton.

    L'utilisateur est créé AVANT le rôle, et le jeton en dernier : son secret
    ne s'affiche qu'à la création, et une commande qui échouerait après lui
    perdrait le seul moment où il est lisible.

    `--output-format json` : le secret se lit alors sans découper une phrase,
    qui change d'une version à l'autre.
    """
    u, j = shlex.quote(utilisateur), shlex.quote(jeton)
    return [
        f"pveum user list --output-format json | grep -q {u}"
        f" || pveum user add {u}",
        f"pveum acl modify / --users {u} --roles Administrator",
        f"pveum user token remove {u} {j} 2>/dev/null; true",
        f"pveum user token add {u} {j} --privsep 0 --output-format json",
    ]


def lit_jeton(sortie):
    """Le secret que rend `pveum user token add`, ou « ».

    NE SE JOURNALISE PAS, NE S'AFFICHE PAS : l'appelant le passe à
    l'environnement ou le chiffre, et rien d'autre. Rend « » plutôt qu'une
    chaîne douteuse quand la forme change — un secret tronqué donnerait un 401
    que rien n'explique.
    """
    texte = sortie or ""
    debut = texte.find("{")
    if debut < 0:
        return ""
    try:
        lu, _fin = json.JSONDecoder().raw_decode(texte[debut:])
    except ValueError:
        return ""
    valeur = lu.get("value") if isinstance(lu, dict) else None
    return valeur.strip() if isinstance(valeur, str) else ""


def environnement_api(
    hote, secret, utilisateur=UTILISATEUR_API, jeton=JETON_API
):
    """Les variables que le playbook du moteur lit en repli.

    `api_user` et `api_token_id` SE SÉPARENT parce que c'est proxmoxer qui
    recompose « utilisateur!nom » : lui passer la forme complète produit un 401
    muet, que le même jeton contredit en HTTP direct. Le playbook du moteur, lui,
    désamorce le piège en ne gardant que ce qui suit le « ! » — la forme courte
    n'est donc pas une exigence de ce chemin-là, mais elle reste la seule qui
    vaille partout.
    """
    if not (hote or "").strip() or not (secret or "").strip():
        return {}
    return {
        "PROXMOX_API_HOST": hote.strip(),
        "PROXMOX_API_USER": utilisateur,
        "PROXMOX_API_TOKEN_ID": jeton,
        "PROXMOX_API_TOKEN_SECRET": secret.strip(),
    }


def chemins_du_banc(moteur):
    """Où vivent les deux dépôts du banc : (frères, underlay, locataire). Ou None.

    DES DOSSIERS FRÈRES DU MOTEUR, jamais un dossier temporaire et jamais dedans.
    La fédération se découvre par les dossiers frères : ailleurs, le locataire du
    banc est invisible au moteur, qui répond alors « aucun tenant fédéré
    découvert » — un refus dont la cause ne se lit nulle part.

    Le chemin rendu est ABSOLU, parce que le banc y écrit ; ce sont les LIENS qui
    sont relatifs, et pour une autre raison.
    """
    # LE VIDE SE TESTE APRÈS LE DÉPOUILLEMENT. « / » dépouillé de ses
    # séparateurs est la chaîne vide, et une chaîne vide donnée à la résolution
    # rend le DOSSIER COURANT — sans rien dire. Le banc prendrait alors le
    # répertoire de travail pour le moteur, y poserait ses liens et créerait ses
    # dépôts à côté.
    nu = (moteur or "").strip().rstrip(os.sep)
    if not nu:
        return None
    racine = os.path.abspath(nu)
    freres = os.path.dirname(racine)
    if not freres or freres == racine:
        return None
    return (
        freres,
        os.path.join(freres, UNDERLAY_BANC),
        os.path.join(freres, ECOSYSTEME),
    )


def cibles_des_liens():
    """Les deux liens à poser : ((nom, cible), …), les cibles RELATIVES.

    RELATIVES ET NON ABSOLUES. Le moteur résout `underlay.yml` pour en dériver
    le dépôt de l'hébergeur ; un lien absolu pend dès que le checkout est
    déplacé ou monté ailleurs, et il porte un chemin de compte, que rien dans un
    dépôt ne doit porter.

    `underlay.yml` désigne un FICHIER, `instance` un DOSSIER : le moteur lit le
    premier puis prend son dossier parent pour trouver la grappe de l'hébergeur,
    et parcourt le second pour trouver le plan. Les échanger ferait chercher un
    plan dans un fichier.
    """
    return (
        (LIEN_UNDERLAY, f"..{os.sep}{UNDERLAY_BANC}{os.sep}underlay.yml"),
        (LIEN_INSTANCE, f"..{os.sep}{ECOSYSTEME}"),
    )


class Montage(NamedTuple):
    """Ce que le montage local a posé, et ce qui l'a arrêté.

    Les chemins sont ceux de ce qui EXISTE désormais. Un montage interrompu les
    porte quand même, parce que c'est par eux qu'il se défait : rendre une
    absence sur un échec laisserait sur le disque ce que plus rien ne nomme.

    `souci` est vide quand tout a été posé. Non vide, il DIT quoi, et le montage
    partiel reste à défaire.
    """

    underlay: str
    ecosysteme: str
    liens: tuple
    cles: tuple
    souci: str

    @property
    def complet(self) -> bool:
        """Tout est posé : les deux dépôts, les deux liens, et pas de souci."""
        return (
            not self.souci
            and bool(self.underlay)
            and bool(self.ecosysteme)
            and len(self.liens) == len(LIENS)
        )


def lien_etat(chemin, vise):
    """L'état du lien `chemin` au regard de la cible `vise`. Vocabulaire clos.

    FERMÉ PAR DÉFAUT : ce qui ne se lit pas rend INCONNU, jamais A_POSER. Le
    banc pose ses liens DANS le moteur, et un moteur où une instance est déjà
    montée porte le travail d'un exploitant : remplacer son lien détournerait
    ses gestes vers l'écosystème du banc, dont le rasage détruit tout ce que
    l'inventaire nomme.

    `lexists` et non `exists` : un lien BRISÉ occupe le nom sans que sa cible
    existe, et `exists` le déclarerait absent — on écraserait alors le lien d'un
    exploitant dont le dépôt n'est simplement pas monté à cet instant.
    """
    if not vise:
        return INCONNU
    try:
        if not os.path.lexists(chemin):
            return A_POSER
        if not os.path.islink(chemin):
            return OCCUPE
        return NOTRE if os.readlink(chemin) == vise else OCCUPE
    except OSError:
        return INCONNU


def index_libre(instances, voulu, siens=(ECOSYSTEME, UNDERLAY_BANC)):
    """L'index `voulu` est-il libre parmi `instances` ? None si on ne sait pas.

    `instances` est ce que le moteur découvre chez ses dossiers frères. Une
    découverte qui n'aboutit pas REFUSE au lieu de conclure : un index déjà pris
    dérive les mêmes adresses et les mêmes VLAN pour deux écosystèmes, et rien
    dans la suite ne le signalerait.

    LES DÉPÔTS DU BANC NE SE RÉSERVENT PAS À EUX-MÊMES. Ils portent l'index par
    construction dès le premier montage : les compter ferait refuser toute
    exécution suivante, et le banc ne tournerait qu'une fois. C'est la même
    distinction que pour ses liens — « déjà à nous » n'est pas « occupé ».

    Une entrée sans index déclaré ne réserve rien — la découverte du moteur
    l'ignore elle aussi, donc elle ne peut pas entrer en conflit.
    """
    if instances is None:
        return None
    try:
        pris = {
            int(une["index"])
            for une in instances
            if une.get("index") is not None
            and (une.get("nom") or "") not in siens
        }
        return int(voulu) not in pris
    except (AttributeError, TypeError, ValueError):
        return None


# Le fichier que le BANC possède dans les group_vars du locataire. Son numéro
# passe après celui du modèle : ansible fusionne ces fichiers dans l'ordre
# alphabétique, et le dernier lu l'emporte. Le banc ajoute donc son placement
# sans réécrire ce que le modèle déclare.
INTRANTS_BANC = "15-placement-banc.yml"

# L'ADRESSE DE RECOURS DU COMPTE D'AMORÇAGE. Ce compte est le seul recours quand
# plus rien d'autre ne répond ; sans adresse joignable, « mot de passe oublié » ne
# mène nulle part. Le modèle n'en déclare aucune, et le rôle refuse à juste titre.
#
# INVENTÉE, ET SOUS UN DOMAINE QUI NE PEUT PAS EXISTER. La grappe du banc est
# jetable et personne ne lira jamais ce qui part là ; y mettre une adresse réelle
# la ferait suivre le dépôt, et une relance enverrait du courrier à quelqu'un qui
# n'a rien demandé. `.invalid` est réservé à cet usage et ne se résout nulle part.
COURRIEL_RECOURS = "recours@banc-fictif.invalid"

# LE COMPTE QUE LA RECETTE DU COURRIEL ÉCRIT. Elle envoie un message à ce compte
# et le cherche dans sa boîte ; le moteur ne crée pourtant aucune personne de ce
# nom. Le seul compte de personne qu'il pose est celui d'amorçage, dont le nom se
# règle : le banc lui donne celui-là. Une épreuve le confronte à la recette.
COMPTE_RECETTE = "testmail"

# L'interrupteur par lequel le moteur renonce à restaurer l'état d'une
# incarnation précédente, nommé une fois : une épreuve vérifie que ses défauts
# le déclarent toujours.
RESTAURATION_ACTIVE = "client_backup_restauration_active"

# LA FLOTTE NAÎT RESTAURATION ACTIVE. Le moteur amorce le dépôt de l'état
# avant l'autorité de certification : un dépôt neuf répond alors « rien à
# restaurer » au lieu d'être injoignable. Chaque passe éprouve ainsi ce
# chemin-là, celui d'un site reconstruit dont le serveur de sauvegarde est
# neuf, et la reprise revient à cette valeur, pas à faux.
RESTAURATION_A_LA_NAISSANCE = True

# L'interrupteur de la vérification que le dépôt rapporte à la supervision.
VERIFICATION_DEPOT = "serveur_backup_verification_locale"

# LES DEUX MOITIÉS DE LA REMISE INTERNE DU COURRIEL. Le magasin écoute en TLS
# implicite sur son port LMTP par défaut ; l'émetteur ne s'y met que si
# l'instance le demande. L'une sans l'autre, l'émetteur attend un accueil que le
# magasin ne donne qu'après la poignée de main, et chaque message est différé
# en silence au bout de son délai.
TLS_LMTP_EMETTEUR = "serveur_postfix_lmtp_tls_verify"
TLS_LMTP_MAGASIN = "serveur_dovecot_lmtp_tls"

# LES RÉSEAUX QUE LE SERVEUR DE BASES ACCEPTE. Le rôle les fixe par défaut à un
# réseau de dix bits, qui ne contient pas le supernet d'un locataire d'index
# non nul : ses clients y sont refusés à la connexion, sur un message qui parle
# d'authentification. Le banc les accorde au supernet que le moteur dérive
# pour chaque hôte.
RESEAUX_BASES = "serveur_postgresql_reseaux_autorises"

# LE TLS DE BOUT EN BOUT, PAR PAIRES QUI BASCULENT ENSEMBLE. Chaque paire nomme
# les deux bouts d'un même lien ; un seul basculé, l'un parle en clair à
# l'autre qui attend une poignée de main. Les métriques ont UN schéma pour
# toutes leurs cibles : un exportateur seul en TLS fait tomber toutes les
# cibles. Les journaux s'accumulent chez l'agent sans erreur visible. La base
# sert d'abord son certificat, puis n'accepte plus que TLS : forcée sans le
# servir, elle refuse tout client distant. Les consommateurs de la base
# suivent d'eux-mêmes : le moteur prouve qu'ils restent dérivés.
PAIRES_TLS = (
    ("serveur_postgresql_tls_actif", "serveur_postgresql_tls_force"),
    ("client_metrique_tls_actif", "serveur_prometheus_metriques_tls"),
    ("serveur_loki_tls_actif", "client_journal_loki_tls"),
)


def cmds_resolveur():
    """La commande qui nomme le résolveur par lequel le terrain sort.

    Le fichier que le démon de résolution tient d'abord, `/etc/resolv.conf`
    ensuite : sur un hôte à résolveur local, le second ne porte qu'une adresse
    de boucle, qui ne résout rien pour une VM d'un autre réseau.
    """
    return [
        "cat /run/systemd/resolve/resolv.conf 2>/dev/null"
        " || cat /etc/resolv.conf"
    ]


def lit_resolveur(sortie):
    """La première adresse de résolveur UTILISABLE d'ailleurs, ou « ».

    LES ADRESSES DE BOUCLE SONT ÉCARTÉES. Un hôte à résolveur local annonce
    127.0.0.53 ; déclarée à la flotte, elle la renvoie vers elle-même, et le
    premier `apt` échoue sur « impossible de résoudre » — un message qui parle
    du miroir, jamais du résolveur qu'on lui a donné.
    """
    for ligne in (sortie or "").splitlines():
        morceaux = ligne.split()
        if len(morceaux) >= 2 and morceaux[0] == "nameserver":
            adresse = morceaux[1].strip()
            if adresse and not adresse.startswith(("127.", "::1")):
                return adresse
    return ""


def texte_intrants_du_banc(resolveur, restauration=False):
    """Le `group_vars` que le banc ajoute au locataire, ou « ».

    `courriel_amorcage` EST UNE EXIGENCE DU SOCLE, pas un confort : le rôle du
    compte de recours refuse sans elle, et son refus a raison — un compte de
    dernier recours sans adresse joignable ne se récupère plus.

    `dns_amorcage` EST UN PLACEMENT, pas une intention : c'est l'adresse d'un
    résolveur joignable depuis la fabric, et le modèle du moteur n'en déclare
    aucune. Sans elle, le socle saute la tâche qui écrit `/etc/resolv.conf` —
    que la capture du gabarit a VIDÉ — et le premier `apt` échoue sur le cache,
    en ne disant rien du nom qu'il n'a pas résolu.

    `restauration` ne passe à vrai que le temps de la reprise après sinistre
    (voir `joue_la_reprise`), sur une flotte rasée dont le dépôt est resté.

    `RESTAURATION_ACTIVE` suit `restauration`, que l'appelant donne :
    `RESTAURATION_A_LA_NAISSANCE` à la pose et après la reprise, vrai pendant
    la reprise. Le moteur, en reconstruisant, interroge le dépôt d'un hôte
    avant de créer son état, et REFUSE un dépôt injoignable — à raison :
    conclure « rien à restaurer » ferait naître neuf ce qui attend ailleurs.

    `VERIFICATION_DEPOT` À VRAI : le dépôt de sauvegarde vérifie ses instantanés
    et le RAPPORTE à la supervision, que le banc pose — voir
    `pose_la_supervision`. Son rôle refuse de se déployer sans elle.

    `amorcage_acces_uid` PREND LE NOM DE `COMPTE_RECETTE` : la recette du
    courriel remet un message à ce compte et le cherche dans sa boîte, et c'est
    le seul compte de personne que le moteur sache poser.

    `TLS_LMTP_EMETTEUR` À VRAI, comme le pose un locataire dans ses
    `group_vars` : il accorde l'émetteur au magasin, qui exige TLS sur son port
    LMTP. Le modèle livré ne le pose pas, et sans lui aucun message n'atteint
    une boîte.

    `RESEAUX_BASES` SUIT LE SUPERNET DU LOCATAIRE : le défaut du rôle ne le
    contient pas, et l'identité fédérée que le banc pose ne joindrait pas sa
    base.

    `PAIRES_TLS` À VRAI, les deux bouts de chaque lien ensemble : la flotte du
    banc parle TLS comme celle d'un locataire réel.
    """
    if not (resolveur or "").strip():
        return ""
    return f"""---
# Le placement que le BANC ajoute. Il passe après les intrants du modèle, et
# n'en réécrit aucun.
dns_amorcage: "{resolveur.strip()}"
amorcage_acces_courriel: "{COURRIEL_RECOURS}"
amorcage_acces_uid: "{COMPTE_RECETTE}"
{RESTAURATION_ACTIVE}: {"true" if restauration else "false"}
{VERIFICATION_DEPOT}: true
{TLS_LMTP_EMETTEUR}: true
{RESEAUX_BASES}: ["{{{{ setops_supernet }}}}"]
""" + "".join(f"{a}: true\n{b}: true\n" for a, b in PAIRES_TLS)


def texte_underlay(noeud, pont, index=INDEX_UNDERLAY):
    """Le `underlay.yml` du dépôt d'underlay du banc, ou « ».

    LE BLOC N'EST JAMAIS VIDE, et ce n'est pas un choix de style : le lecteur du
    moteur rend `data.get("underlay") or None`, si bien qu'un `underlay: {}` se
    lit exactement comme un fichier ABSENT — l'accès à la grappe refuse alors
    « pas de cluster à piloter » sans dire que le fichier est là.

    `index` EST DÉCLARÉ, sinon le site reste invisible : la découverte des
    dossiers frères passe tout `SITE-*/underlay.yml` qui n'en porte pas, et le
    site n'entre dans aucun compte.

    Le lien de transit porte `passerelle_sortie`, faute de quoi la flotte est
    routée jusqu'à la bordure puis muette — la panne la plus coûteuse à
    diagnostiquer de ce fichier.
    """
    if not (noeud or "").strip() or not (pont or "").strip():
        return ""
    i = int(index)
    n, p = noeud.strip(), pont.strip()
    return f"""---
# Underlay du BANC — grappe jetable, adresses inventées. Aucun équipement réel
# n'est décrit ici : le banc éprouve le moteur, pas une fabric.
underlay:
  index: {i}
  routeur: banc-switch-01
  dialecte: cisco
  stp:
    mode: rstp
    topologie: etoile
  reseaux:
    - nom: management
      description: Gestion de l'hyperviseur jetable
      vlan: 10
      sous_reseau: 10.{i}.0.0/24
      passerelle: 10.{i}.0.1
      mtu: 1500
    - nom: transit-frontiere
      description: Lien routeur <-> pare-feu de bordure
      vlan: 40
      sous_reseau: 10.{i}.4.0/29
      passerelle: 10.{i}.4.6
      passerelle_sortie: 10.{i}.4.1
      mtu: 1500
  hotes:
    - nom: banc-switch-01
      reseau: management
      ip: 10.{i}.0.1
    - {{ nom: banc-switch-01, role: switch, reseau: transit-frontiere, ip: 10.{i}.4.6 }}
    - {{ nom: banc-parefeu-1, role: frontiere, reseau: transit-frontiere, ip: 10.{i}.4.1 }}
    - {{ nom: {n}, role: hyperviseur, reseau: management, ip: 10.{i}.0.41, via: {p} }}
"""


def texte_hebergeur(hote, noeud, stockage, pont, utilisateur=UTILISATEUR_API):
    """Le `proxmox-hebergeur.yml` du dépôt d'underlay, ou « ».

    QUATRE CLÉS SEULEMENT APPARTIENNENT À L'HÉBERGEUR — l'hôte d'API, son
    utilisateur, son port, la validation TLS ; le placement d'un clone appartient
    au locataire, qui choisit où se poser. Les nœuds, stockages et ponts décrivent
    la grappe, donc l'hébergeur les porte aussi.

    LE SECRET N'EST PAS ICI. Ce fichier voyage avec un dépôt ; le jeton vit dans
    la voûte chiffrée à côté, et c'est toute la raison d'être des deux fichiers.

    `proxmox_validate_certs: false` : une grappe jetable porte un certificat
    auto-signé qu'aucune autorité connue du moteur ne contresigne.
    """
    if not all((vu or "").strip() for vu in (hote, noeud, stockage, pont)):
        return ""
    return f"""---
# La grappe du BANC, relevée sur elle et non écrite de mémoire. Sans secret.
proxmox_api_host: {hote.strip()}
proxmox_api_port: '{PORT_API}'
proxmox_api_user: {utilisateur}
proxmox_validate_certs: false
proxmox_noeuds:    [{noeud.strip()}]
proxmox_stockages: [{stockage.strip()}]
proxmox_ponts:     [{pont.strip()}]
"""


def texte_voute(secret, utilisateur=UTILISATEUR_API, jeton=JETON_API):
    """Le CLAIR de `underlay.vault.yml`, à chiffrer. Rend « » sans secret.

    NE SE POSE JAMAIS EN CLAIR SUR LE DISQUE. L'appelant le passe à
    `ansible-vault encrypt` par l'ENTRÉE STANDARD : écrit d'abord puis chiffré,
    le secret resterait dans les blocs libérés et dans toute sauvegarde prise
    entre les deux gestes.

    L'IDENTIFIANT EST LE NOM SEUL, sans « utilisateur! » devant : le client d'API
    recompose la forme complète à partir des deux valeurs, et la lui donner déjà
    composée produit un 401 que le même jeton contredit en HTTP direct.

    CETTE VOÛTE GAGNE sur celle du locataire, chez les deux lecteurs qui les
    superposent. Le jeton n'a donc à vivre qu'ici.
    """
    if not (secret or "").strip():
        return ""
    return f"""---
proxmox_api_user: {utilisateur}
proxmox_api_token_id: {jeton}
proxmox_api_token_secret: {secret.strip()}
"""


# La FORME d'un secret, vocabulaire CLOS. Elle dit ce qu'un rôle FAIT de la
# valeur : une phrase de passe se compare, une clé se présente à un serveur ssh.
# Sceller l'une là où l'autre est attendue passe l'assertion qui ne mesure que la
# longueur, et échoue plus loin sur un message qui parle du format de la clé sans
# rien dire de son origine.
FORME_OPAQUE = "opaque"
FORME_CLE_SSH = "cle_ssh"

# Les variables de voûte que les rôles du socle EXIGENT non vides, chacune sous
# sa forme. Chaque nom est celui qu'assertionne le rôle qui le lit.
#
# LA TABLE PENCHE VERS LE TROP : une variable qu'aucun rôle joué ne lit ne coûte
# rien, tandis qu'une variable absente arrête le déploiement sur une assertion
# qui nomme le secret et pas le plan qui aurait dû le porter.
SECRETS_LOCATAIRE = (
    ("vault_step_ca_password", FORME_OPAQUE),
    ("vault_step_ca_provisioner_password", FORME_OPAQUE),
    ("vault_sysadmin_amorcage", FORME_OPAQUE),
    ("vault_openldap_admin", FORME_OPAQUE),
    ("vault_icinga_api_depot", FORME_OPAQUE),
    ("vault_restic_password", FORME_OPAQUE),
    ("vault_ldap_bind_keycloak", FORME_OPAQUE),
    ("vault_ldap_bind_dovecot", FORME_OPAQUE),
    ("vault_ldap_bind_postfix", FORME_OPAQUE),
    ("vault_ldap_bind_icingaweb2", FORME_OPAQUE),
    ("vault_backup_ssh_privkey", FORME_CLE_SSH),
    # L'identité fédérée que le banc POSE — voir `pose_l_identite`.
    ("vault_keycloak_admin", FORME_OPAQUE),
    ("vault_bd_keycloak", FORME_OPAQUE),
    # La forge qui s'y authentifie — voir `pose_l_identite`.
    ("vault_forgejo_admin", FORME_OPAQUE),
    ("vault_forgejo_secret_key", FORME_OPAQUE),
    ("vault_forgejo_internal_token", FORME_OPAQUE),
    ("vault_forgejo_oidc", FORME_OPAQUE),
    # L'observabilité — voir `pose_l_observabilite`. L'exportateur de la base
    # est relevé dès qu'elle existe : sans son secret il n'est pas posé, et sa
    # cible reste éteinte.
    ("vault_grafana_admin", FORME_OPAQUE),
    ("vault_grafana_oidc", FORME_OPAQUE),
    ("vault_pg_exportateur", FORME_OPAQUE),
    # La supervision — voir `pose_la_supervision`. Le secret du cookie de la
    # passerelle doit se décoder en 32 octets d'un base64 sûr en URL : c'est
    # exactement ce que forge `forge_opaque`.
    ("vault_bd_icingadb", FORME_OPAQUE),
    ("vault_bd_icingaweb2", FORME_OPAQUE),
    ("vault_icingaweb2_oidc", FORME_OPAQUE),
    ("vault_oauth2_cookie", FORME_OPAQUE),
)


def forge_opaque(octets=32):
    """Une phrase de passe imprévisible, d'un alphabet sûr en YAML.

    `token_urlsafe` ne rend que des lettres, des chiffres, « - » et « _ » : rien
    qui ouvre une ancre, un commentaire ou une suite d'échappement chez le
    lecteur YAML qui la relira.
    """
    import secrets

    return secrets.token_urlsafe(octets)


def forge_cle_ssh():
    """Une clé privée ed25519 au format OpenSSH, forgée en MÉMOIRE. Ou « ».

    NE TOUCHE PAS LE DISQUE, là où `ssh-keygen` exige un fichier : la clé va de
    la mémoire à l'entrée standard de l'outil qui la chiffre, et rien ne
    subsiste dans les blocs libérés ni dans une sauvegarde prise entre-temps.

    Rend « » quand l'interpréteur qui joue le banc n'a pas `cryptography` —
    l'appelant refuse alors en NOMMANT la variable, ce qu'une chaîne au hasard
    aurait caché jusqu'au premier rôle qui présente la clé.
    """
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ed25519
    except ImportError:
        return ""
    return (
        ed25519.Ed25519PrivateKey.generate()
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.OpenSSH,
            serialization.NoEncryption(),
        )
        .decode("ascii")
    )


FORGES = {FORME_OPAQUE: forge_opaque, FORME_CLE_SSH: forge_cle_ssh}

# La clé privée de sauvegarde, que `client_backup` présente à la cible, et le
# fichier où le banc pose sa moitié PUBLIQUE, que `serveur_backup` autorise. Le
# rôle de la cible refuse sans elle ; le modèle n'en déclare aucune.
CLE_SAUVEGARDE = "vault_backup_ssh_privkey"
CLE_SAUVEGARDE_BANC = "16-sauvegarde-banc.yml"


def cle_publique(privee):
    """La moitié publique d'une clé privée OpenSSH, au format d'une ligne
    `authorized_keys`. Ou « » si elle ne se lit pas.

    DÉRIVÉE, JAMAIS FORGÉE À PART : deux clés forgées séparément ne forment pas
    une paire, et la cible refuserait la connexion sur un message qui ne dit rien
    de la clé qu'on lui a donnée.
    """
    try:
        from cryptography.hazmat.primitives import serialization
    except ImportError:
        return ""
    try:
        cle = serialization.load_ssh_private_key(
            (privee or "").encode("ascii"), password=None
        )
    except (ValueError, TypeError, UnicodeEncodeError):
        return ""
    return (
        cle.public_key()
        .public_bytes(
            serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
        )
        .decode("ascii")
    )


def texte_cle_sauvegarde(publique):
    """Le `group_vars` où le banc pose la clé publique de sauvegarde, ou « »."""
    if not (publique or "").strip():
        return ""
    return (
        "---\n"
        "# La moitié publique de la clé de sauvegarde que le BANC a forgée. Sa\n"
        "# moitié privée est scellée dans la voûte du locataire.\n"
        f"serveur_backup_pubkey: {json.dumps(publique.strip())}\n"
    )


def forge_les_secrets(table=SECRETS_LOCATAIRE):
    """Un secret NEUF par entrée de `table`. Rend (secrets, souci).

    TOUT OU RIEN : la première forme inconnue, ou la première forge qui ne rend
    rien, vide le résultat et nomme la variable. Une voûte à demi remplie
    passerait le premier rôle et ferait échouer le troisième.
    """
    faits = {}
    for nom, forme in table:
        forge = FORGES.get(forme)
        if forge is None:
            return {}, f"« {nom} » : forme « {forme} » inconnue du banc"
        valeur = forge()
        if not (valeur or "").strip():
            return {}, f"« {nom} » ne s'est pas forgée sous cet interpréteur"
        faits[nom] = valeur
    return faits, ""


def bloc_yaml(nom, valeur):
    """`nom: valeur` en YAML, TERMINÉ. Littéral dès qu'il y a plusieurs lignes.

    UN SCALAIRE LITTÉRAL (« | ») POUR CE QUI EN A PLUSIEURS : une clé privée
    mise entre guillemets perd ses retours à la ligne, et le client ssh la
    refuse sur « invalid format », qui ne dit rien du YAML qui l'a aplatie.

    LE FRAGMENT SE TERMINE LUI-MÊME. Un scalaire littéral ne rend son retour
    final que si sa dernière ligne en porte un : sans lui, la clé revient
    amputée de son terminateur, que le format OpenSSH exige — et le fragment
    serait alors juste ou faux selon ce que son appelant écrit après.
    """
    texte = (valeur or "").rstrip("\n")
    if "\n" not in texte:
        return f"{nom}: {json.dumps(texte)}\n"
    return f"{nom}: |\n" + "".join(
        f"  {ligne}\n" for ligne in texte.split("\n")
    )


def texte_voute_locataire(secrets):
    """Le CLAIR de la voûte du locataire, à chiffrer. Rend « » sans secret.

    NE SE POSE JAMAIS EN CLAIR SUR LE DISQUE : comme `texte_voute`, il part par
    l'entrée standard de l'outil qui chiffre.

    UN SECRET VIDE FAIT REFUSER TOUT LE TEXTE, plutôt que d'écrire une voûte où
    une variable déclarée est la chaîne vide — elle passerait le chargement et
    échouerait sur l'assertion du rôle, qui la dirait « absente de la voûte ».
    """
    if not secrets:
        return ""
    blocs = [
        "---\n",
        "# Secrets du locataire du BANC, forgés à la pose et jamais relus en\n",
        "# clair. La grappe est jetable : rien ici ne vaut au-delà d'elle.\n",
    ]
    for nom, valeur in secrets.items():
        if not (valeur or "").strip():
            return ""
        blocs.append(bloc_yaml(nom, valeur))
    return "".join(blocs)


def lit_amorcage(sortie):
    """Les hôtes d'amorçage du socle, dans l'ORDRE du moteur. Ou None.

    L'ORDRE EST CELUI DU MOTEUR, pas celui du banc : l'autorité de certification
    vient avant ce qui s'enrôle auprès d'elle, et cette précédence est déclarée
    dans le plan. Le banc la LIT.

    Fermé par défaut : une ligne qui n'a pas la forme d'un nom d'hôte, ou un nom
    qui revient deux fois, fait refuser TOUTE la lecture. Le script écrit ses
    erreurs sur cette même sortie, et une liste dont une entrée est une phrase
    ferait activer un hôte qui n'existe pas dans le plan — donc un plan dont
    aucun hôte n'est ce qu'on croit.

    Une sortie sans aucune ligne rend `()` : « rien à nommer » est une réponse,
    et c'est à l'appelant de refuser d'amorcer sans hôte.
    """
    if sortie is None:
        return None
    vus = []
    for ligne in sortie.splitlines():
        nom = ligne.strip()
        if not nom:
            continue
        if not FORME_HOTE.match(nom) or nom in vus:
            return None
        vus.append(nom)
    return tuple(vus)


def active_les_hotes(texte, hotes):
    """`texte` avec l'`etat:` de CHACUN de `hotes` porté à « actif ». Ou None.

    TOUT OU RIEN. Un plan où seul le premier des hôtes d'amorçage serait actif se
    déploie jusqu'à l'autorité de certification puis refuse : le second n'est pas
    dans l'inventaire actif, donc le groupe dont il dépend n'y est pas non plus.
    Un plan à moitié activé coûte plus cher qu'un refus, parce que la moitié
    faite a déjà créé des machines.

    Sans hôte à activer, REFUSE : un plan dont aucun hôte n'est actif produit un
    inventaire vide, où la matérialisation et le rasage sortent à zéro sans avoir
    rien fait.
    """
    if not hotes:
        return None
    courant = texte
    for hote in hotes:
        courant = active_un_hote(courant, hote)
        if courant is None:
            return None
    return courant


def active_un_hote(texte, hote):
    """`texte`, le seul `etat:` de `hote` porté à « actif ». None si refus.
    Voir `porte_l_etat`."""
    return porte_l_etat(texte, hote, "actif")


def porte_l_etat(texte, hote, etat):
    """`texte`, le seul `etat:` de `hote` porté à `etat`. None si refus.

    CHIRURGICAL : un attribut d'une ligne change, tout le reste est rendu tel
    quel, commentaires compris. Réécrire le plan en entier le ferait diverger du
    modèle livré à chaque évolution de celui-ci.

    `etat: actif` COMMANDE TOUTE LA BOUCLE. Le générateur d'inventaire range
    dans `hotes_actifs` ce qui porte EXACTEMENT « actif » et tout le reste dans
    `hotes_planifies` ; les modèles livrés déclarent « planifie ». Un plan
    recopié sans cette bascule produit un inventaire dont `hotes_actifs` est
    vide — et la matérialisation comme le rasage sortent alors à ZÉRO sans avoir
    rien fait, ce qui se lit comme une réussite.

    REFUSE plutôt que de deviner : hôte absent, déclaré deux fois, ou ligne sans
    `etat:` à porter.
    """
    if not (texte or "") or not (hote or "").strip():
        return None
    nom = re.escape(hote.strip())
    lignes = (texte or "").splitlines(keepends=True)
    vus = [i for i, l in enumerate(lignes) if re.match(rf"\s*{nom}\s*:", l)]
    if len(vus) != 1:
        return None
    ligne = lignes[vus[0]]
    if len(re.findall(r"\betat\s*:\s*\w+", ligne)) != 1:
        return None
    if not re.fullmatch(r"\w+", etat or ""):
        return None
    lignes[vus[0]] = re.sub(
        r"\betat(\s*:\s*)\w+", lambda m: f"etat{m.group(1)}{etat}", ligne
    )
    return "".join(lignes)


# L'INVENTAIRE que le banc renseigne. Le moteur en connaît trois — lab,
# principal, production — et prend le PREMIER qui existe, dans cet ordre.
# `production` est celui que son générateur crée, donc le seul qui existera de
# toute façon : en renseigner un autre en ferait deux, et le premier gagnerait
# sur celui que le générateur tient à jour.
INVENTAIRE_BANC = "production"

# Le modèle d'écosystème dont le banc part, relatif au moteur. Celui que le
# moteur livre et que ses propres preuves valident : un modèle écrit par le banc
# dériverait de celui-là sans que rien ne le dise.
MODELE_SOCLE = os.path.join("exemples", "modeles", "socle")


def pose_index(texte, index):
    """`texte`, son `index:` de premier niveau porté à `index`. Ou None.

    CHIRURGICAL, comme l'activation d'un hôte : une ligne change, le reste du
    fichier est rendu tel quel. Tout l'adressage d'un écosystème dérive de ce
    seul entier, et le modèle livré en déclare un que deux bancs partageraient.

    REFUSE plutôt que de deviner : pas d'`index:` de premier niveau, ou plus
    d'un. Un index absent fait retomber la dérivation sur son défaut de bac à
    sable, qui est le même pour tout le monde.
    """
    if not (texte or ""):
        return None
    try:
        voulu = int(index)
    except (TypeError, ValueError):
        return None
    lignes = texte.splitlines(keepends=True)
    vus = [i for i, l in enumerate(lignes) if re.match(r"index\s*:", l)]
    if len(vus) != 1:
        return None
    lignes[vus[0]] = re.sub(
        r"^index(\s*:\s*).*?(\r?\n?)$",
        rf"index\g<1>{voulu}\g<2>",
        lignes[vus[0]],
    )
    return "".join(lignes)


def _ecrit(chemin, texte):
    """Écrit `texte` dans `chemin`. Rend le souci, ou « ».

    Pas de secret ici : ce que le montage pose voyage avec un dépôt. Le jeton
    passe par un autre chemin, qui le chiffre sans jamais le poser en clair.
    """
    if not texte:
        return f"rien à écrire dans {os.path.basename(chemin)}"
    try:
        with open(chemin, "w", encoding="utf-8") as ouvert:
            ouvert.write(texte)
    except OSError as souci:
        return f"{os.path.basename(chemin)} : {souci.strerror or souci}"
    return ""


def _recrit(chemin, transforme):
    """Relit `chemin`, le passe à `transforme`, le réécrit. Rend le souci.

    `transforme` REFUSE en rendant None, et le fichier n'est alors pas touché :
    une réécriture partielle laisserait un plan que le moteur lit à moitié.
    """
    try:
        with open(chemin, encoding="utf-8") as ouvert:
            avant = ouvert.read()
    except OSError as souci:
        return f"{os.path.basename(chemin)} : {souci.strerror or souci}"
    apres = transforme(avant)
    if apres is None:
        return f"{os.path.basename(chemin)} : la réécriture a refusé"
    return _ecrit(chemin, apres)


# Les applications que le banc COUVRE, et c'est une portée DÉCLARÉE, non une
# découverte. Le moteur nomme lui-même les siennes dans son script d'amorçage ; le
# banc nomme les siennes de la même façon, et dans les deux cas c'est le PLAN qui
# donne l'HÔTE — élargir la couverture est un mot, jamais un nom de machine.
#
# LA CIBLE DES SAUVEGARDES Y EST, parce que le banc la POSE — voir
# `pose_la_sauvegarde`.
#
# LE MAGASIN DE COURRIEL Y EST, parce que le banc POSE l'annuaire auquel il se
# lie — voir `pose_l_annuaire`. Sans cet ajout il se déploierait vers une machine
# qu'aucun plan ne nomme, et la passe serait verte sans que rien n'authentifie.
#
# L'IDENTITÉ FÉDÉRÉE, SA BASE ET LA FORGE QUI S'Y AUTHENTIFIE Y SONT, parce
# que le banc les POSE — voir `pose_l_identite`.
APPLICATIONS_COUVERTES = (
    "step_ca",
    "powerdns",
    "nginx",
    "openldap",
    "dovecot",
    "postfix",
    "backup",
    "keycloak",
    "postgresql",
    "forgejo",
    "prometheus",
    "loki",
    "grafana",
    "icinga",
    "icingaweb2",
    "oauth2_proxy",
)


def lit_applications(chemin):
    """Le registre des applications du plan, ou None. Ne lève jamais."""
    try:
        import yaml
    except ImportError:
        return None
    try:
        with open(chemin, encoding="utf-8") as ouvert:
            lu = yaml.safe_load(ouvert.read())
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return None
    if not isinstance(lu, dict):
        return None
    registre = lu.get("applications")
    return registre if isinstance(registre, dict) else None


def hotes_couverts(chemin, applications=APPLICATIONS_COUVERTES):
    """Les hôtes que le plan donne à `applications`. () si aucune. Ou None.

    None DIT « LE REGISTRE NE S'EST PAS LU », et l'appelant refuse là-dessus : un
    plan dont le registre ne se lit pas ne dit plus quel hôte porte quoi, et
    activer au jugé poserait des machines dont rien ne nomme la fonction.

    UNE APPLICATION ABSENTE DU PLAN N'EST PAS UNE PANNE : la portée du banc est la
    sienne, le plan est celui du moteur, et un modèle qui ne déclare pas l'une
    d'elles se couvre simplement moins.

    L'ORDRE EST CELUI DES APPLICATIONS, et les doublons tombent : deux
    applications partagent parfois un hôte, et l'activer deux fois n'ajoute rien.
    """
    registre = lit_applications(chemin)
    if registre is None:
        return None
    vus = []
    for nom in applications or ():
        entree = registre.get(nom)
        if not isinstance(entree, dict):
            continue
        hote = (entree.get("hote") or "").strip()
        if hote and hote not in vus:
            vus.append(hote)
    return tuple(vus)


# L'ANNUAIRE QUE LE BANC AJOUTE AU PLAN, et c'est une EXTENSION assumée.
#
# LE MODÈLE LIVRÉ DÉCLARE UN MAGASIN DE COURRIEL ET AUCUN ANNUAIRE. Le rôle du
# magasin se lie à un annuaire dont le plan doit nommer l'hôte ; muet, le plan
# laisse le rôle bâtir une URI vers une machine qui n'existe nulle part, et le
# déploiement passe au VERT sans que rien n'authentifie jamais.
#
# CE N'EST DONC PLUS LE MODÈLE LIVRÉ QUE LE BANC ÉPROUVE, mais le modèle ÉTENDU :
# un lancement vert dit que le moteur tient sur CETTE topologie, pas que le
# modèle du dépôt est complet.
# LE NOM EST CELUI DES MODÈLES ASSEMBLÉS, pas une invention : tous ceux qui
# déclarent un annuaire le nomment ainsi, et le rôle qui s'y lie porte le même
# nom en défaut. Un nom propre au banc ferait diverger son plan de ceux qu'il
# sert à éprouver.
FONCTION_ANNUAIRE = "id-ldap"
APPLICATION_ANNUAIRE = "openldap"
GROUPE_ANNUAIRE = "serveur_openldap"


def hote_de_fonction(fonction):
    """L'hôte d'une fonction, selon la convention du modèle. Ou « ».

    RANG 1, comme toutes les fonctions du plan livré. Le banc suit la convention
    plutôt que d'inventer un nom, faute de quoi son hôte se lirait comme un
    intrus dans un inventaire dont tous les autres la respectent.
    """
    nu = (fonction or "").strip()
    return f"{nu}-01" if nu else ""


def _charge(texte):
    """Le YAML de `texte`, ou None. LU par un analyseur, ÉCRIT à la main."""
    try:
        import yaml
    except ImportError:
        return None
    try:
        lu = yaml.safe_load(texte or "")
    except yaml.YAMLError:
        return None
    return lu if isinstance(lu, dict) else None


def lit_fonctions(texte):
    """Les fonctions de la nomenclature : {nom: (catégorie, rang)}. Ou None.

    LUE PAR UN ANALYSEUR, ÉCRITE À LA MAIN. La lecture doit comprendre le
    fichier ; l'écriture doit en préserver les commentaires, car réécrire la
    nomenclature entière la ferait diverger du modèle à chaque évolution.

    UNE ENTRÉE MALFORMÉE FAIT REFUSER TOUTE LA LECTURE : l'adressage d'un
    écosystème dérive de ces deux entiers, et en deviner un poserait des
    machines dans une zone que personne n'a choisie.
    """
    lu = _charge(texte)
    brut = (lu or {}).get("fonctions")
    if not isinstance(brut, dict) or not brut:
        return None
    vues = {}
    for nom, champs in brut.items():
        if not isinstance(champs, dict):
            return None
        try:
            vues[str(nom)] = (int(champs["categorie"]), int(champs["service"]))
        except (KeyError, TypeError, ValueError):
            return None
    return vues


def categorie_de(fonctions, fonction):
    """La zone où vit `fonction`, ou 0. Ne lève jamais."""
    place = (fonctions or {}).get((fonction or "").strip())
    return place[0] if place else 0


def fonction_de(texte, hote):
    """La fonction que `serveurs:` donne à `hote`, ou « ». Ne lève jamais."""
    lu = _charge(texte)
    entree = ((lu or {}).get("serveurs") or {}).get((hote or "").strip())
    if not isinstance(entree, dict):
        return ""
    return str(entree.get("fonction") or "").strip()


def place_libre(fonctions, categorie):
    """Le premier rang libre de `categorie`. 0 si on ne sait pas.

    LE PREMIER LIBRE, et non le suivant du plus grand : l'adressage dérive du
    rang, et sauter un trou décalerait des adresses sans raison.
    """
    if not fonctions or not categorie:
        return 0
    pris = {rang for zone, rang in fonctions.values() if zone == categorie}
    rang = 1
    while rang in pris:
        rang += 1
    return rang


def pose_sous_cle(texte, cle, nom, valeur):
    """`texte`, « nom: valeur » ajouté à la fin du bloc `cle:`. Ou None.

    CHIRURGICAL, comme les autres transformations du plan : le bloc reçoit une
    ligne, tout le reste du fichier est rendu tel quel, commentaires compris.

    REFUSE UN NOM DÉJÀ LÀ. Deux entrées de même nom produisent un plan dont le
    lecteur n'en garde qu'une, sans dire laquelle — et le modèle qui déclarerait
    déjà ce service n'a pas besoin que le banc l'ajoute.

    AJOUTÉ À LA FIN DU BLOC : le modèle ordonne ses entrées, et s'insérer au
    milieu l'éloignerait du livré plus qu'il ne faut.
    """
    if not (texte or "") or not (cle or "").strip() or not (nom or "").strip():
        return None
    if not (valeur or "").strip():
        return None
    lignes = texte.splitlines(keepends=True)
    debuts = [
        i
        for i, ligne in enumerate(lignes)
        if re.match(rf"{re.escape(cle.strip())}\s*:", ligne)
    ]
    if len(debuts) != 1:
        return None
    # UN BLOC VIDE S'ÉCRIT « cle: {} » : y ajouter une ligne indentée
    # produirait un plan illisible. Il devient un bloc ouvert, puis reçoit
    # la ligne comme les autres.
    vide = re.match(
        rf"({re.escape(cle.strip())}\s*:)\s*\{{\s*\}}\s*(#.*)?$",
        lignes[debuts[0]].rstrip("\n"),
    )
    if vide:
        lignes[debuts[0]] = vide.group(1) + "\n"
    if re.search(rf"^\s+{re.escape(nom.strip())}\s*:", texte, re.M):
        return None
    fin = debuts[0] + 1
    while fin < len(lignes) and (
        not lignes[fin].strip() or lignes[fin][:1].isspace()
    ):
        fin += 1
    # LA LIGNE D'AVANT DOIT SE TERMINER : un fichier dont la dernière ligne n'a
    # pas de retour verrait la nôtre s'y coller, et le plan ne se lirait plus.
    if fin > 0 and not lignes[fin - 1].endswith("\n"):
        lignes[fin - 1] += "\n"
    lignes.insert(fin, f"  {nom.strip()}: {valeur.strip()}\n")
    return "".join(lignes)


def modele_plus_recent(moteur, eco):
    """Le fichier du modèle plus récent que sa copie, ou « ». Ne lève jamais.

    LA COPIE EST RÉUTILISÉE, ET C'EST VOULU : relancer sans défaire ne doit pas
    écraser ce qui est déjà posé. Mais une copie qui PRÉCÈDE une évolution du
    modèle fait éprouver un plan que le dépôt ne porte plus — et le lancement
    rend VERT sur autre chose que ce qu'on croit mesurer.

    COMPARÉ PAR LA DATE, et non par le contenu : le banc transforme lui-même ce
    qu'il copie — l'index, les états, parfois une application entière — si bien
    qu'une comparaison de contenu confondrait ses propres changements avec une
    dérive du modèle.

    UN FICHIER NEUF DANS LE MODÈLE COMPTE AUSSI : absent de la copie, il est par
    construction plus récent qu'elle, et son absence est exactement la dérive
    qu'on cherche.
    """
    source = os.path.join(moteur, MODELE_SOCLE)
    if not os.path.isdir(source) or not os.path.isdir(eco):
        return ""
    for base, _dossiers, fichiers in os.walk(source):
        for fichier in fichiers:
            amont = os.path.join(base, fichier)
            aval = os.path.join(eco, os.path.relpath(amont, source))
            # L'ABSENCE PASSE PAR LA MÊME PORTE QUE L'ILLISIBLE : `getmtime`
            # sur un fichier que la copie n'a pas lève, et c'est le même verdict
            # — le modèle porte quelque chose qu'elle n'a pas. Un `exists`
            # séparé coûterait un appel de plus et ouvrirait une fenêtre entre
            # les deux, pour un cas que celui-ci traite déjà.
            try:
                if os.path.getmtime(amont) > os.path.getmtime(aval):
                    return os.path.relpath(amont, source)
            except OSError:
                return os.path.relpath(amont, source)
    return ""


def pose_l_annuaire(eco, hote_autorite):
    """Ajoute l'annuaire aux trois fichiers du plan. Le souci, ou « ».

    `pose_un_service` fait le travail ; voir là pour ce qui le règle.
    """
    return pose_un_service(
        eco,
        hote_autorite,
        FONCTION_ANNUAIRE,
        APPLICATION_ANNUAIRE,
        GROUPE_ANNUAIRE,
        hote_de_fonction(FONCTION_ANNUAIRE),
    )


# LA CIBLE DES SAUVEGARDES QUE LE BANC AJOUTE AU PLAN. Le modèle attache
# `client_backup` à des hôtes qui portent un état et ne déclare aucune cible :
# la recette du moteur, qui restaure un instantané de chacun, ne peut alors que
# refuser. Les noms sont ceux du modèle assemblé qui en déclare une. L'HÔTE N'EST
# PAS DÉRIVÉ DE LA FONCTION : c'est le nom que `client_backup` vise par défaut,
# et une épreuve le confronte à ce défaut.
FONCTION_SAUVEGARDE = "sauvegarde"
APPLICATION_SAUVEGARDE = "backup"
GROUPE_SAUVEGARDE = "serveur_backup"
HOTE_SAUVEGARDE = "backup-01"


def pose_la_sauvegarde(eco, hote_autorite):
    """Ajoute la cible des sauvegardes aux trois fichiers du plan. Le souci,
    ou « »."""
    return pose_un_service(
        eco,
        hote_autorite,
        FONCTION_SAUVEGARDE,
        APPLICATION_SAUVEGARDE,
        GROUPE_SAUVEGARDE,
        HOTE_SAUVEGARDE,
    )


def flux_yaml(champs):
    """« { clé: valeur, … } » : une entrée du plan en YAML de flux.

    Les valeurs sont écrites TELLES QUELLES — un entier, une liste de flux —
    et l'appelant en répond ; une épreuve relit chaque entrée posée.
    """
    return (
        "{ " + ", ".join(f"{cle}: {valeur}" for cle, valeur in champs) + " }"
    )


# L'IDENTITÉ FÉDÉRÉE QUE LE BANC AJOUTE AU PLAN, et la base dont elle vit. Le
# modèle socle n'expose AUCUNE application : la recette du moteur sonde alors
# zéro hôte virtuel et passe à vide. L'identité est le service que toutes les
# applications exposées supposent, et elle s'expose elle-même ; elle se fédère
# à l'annuaire que le socle porte déjà.
#
# LE NOM DE L'APPLICATION EST CELUI QUE LE MOTEUR LIT, pas un choix : ses rôles
# cherchent l'émetteur OIDC sous cette clé du plan, et une épreuve le confronte
# au défaut du rôle qui le résout.
FONCTION_IDENTITE = "id-sso"
APPLICATION_IDENTITE = "keycloak"
GROUPE_IDENTITE = "serveur_keycloak"
PORT_IDENTITE = 8080
SOUS_DOMAINE_IDENTITE = "auth"
APPLICATION_BASES = "postgresql"
GROUPE_BASES = "serveur_postgresql"
PORT_BASES = 5432
SERVEUR_BD_IDENTITE = "sql-identite"
BASE_IDENTITE = "keycloak"
SECRET_BD_IDENTITE = "vault_bd_keycloak"

# LA FORGE QUI S'AUTHENTIFIE PAR L'IDENTITÉ : une application exposée, cliente
# OIDC, dont la recette sonde l'hôte virtuel. La plus légère que le moteur
# sache fédérer SANS rompre son contrat de dépendances : en SQLite, elle
# n'exige que l'edge, que le socle porte déjà.
APPLICATION_FORGE = "forgejo"
GROUPE_FORGE = "serveur_forgejo"
PORT_FORGE = 3000
SOUS_DOMAINE_FORGE = "forge"
BASE_FORGE = ("serveur_forgejo_bd", "sqlite")

# LE DIMENSIONNEMENT EST PLAFONNÉ, et c'est le terrain qui l'impose. Le moteur
# SOMME les cœurs des rôles d'un hôte : l'identité, sa base et la forge en
# réclameraient cinq, plus que tout un terrain imbriqué, et une VM qui demande
# autant de cœurs que son nœud n'en a laisse le reste de la flotte se les
# disputer. La mémoire suit la même borne ; le tas de la JVM se dimensionne
# sur elle.
RESSOURCES_IDENTITE = (("coeurs", 2), ("memoire", 4096))


def intrant_du_modele(eco, cle):
    """La valeur que les intrants du modèle donnent à `cle`, ou « »."""
    intrants = _lit_yaml(
        os.path.join(
            eco,
            "inventories",
            "production",
            "group_vars",
            "all",
            "10-intrants.yml",
        )
    )
    valeur = (intrants or {}).get(cle)
    return valeur.strip() if isinstance(valeur, str) else ""


def domaine_interne(eco):
    """Le domaine interne que les intrants du modèle déclarent, ou « »."""
    return intrant_du_modele(eco, "domaine_interne")


# LES APPLICATIONS CLIENTES OIDC que le banc expose, et l'adresse de retour
# que chacune annonce. L'identifiant du client est celui que le rôle de
# l'application présente — une épreuve le confronte à son défaut. `{nom}` est
# le nom de fournisseur que la forge dérive de l'organisation.
CLIENTS_OIDC = (
    ("forgejo", "forgejo", "/user/oauth2/{nom}/callback"),
    ("grafana", "grafana", "/login/generic_oauth"),
    ("oauth2_proxy", "icingaweb2", "/oauth2/callback"),
)


def texte_clients_oidc(registre, organisation):
    """Le `group_vars/serveur_keycloak.yml` qui déclare les clients OIDC, ou
    « ».

    DÉRIVÉ DU REGISTRE : un client par application cliente présente, sous le
    nom qu'elle expose. DES NOMS LITTÉRAUX, et non `{{ domaine_interne }}` :
    le moteur prouve que chaque URI de retour vise un nom que le plan expose,
    en lisant le fichier tel qu'il est écrit. Le nom de fournisseur de la
    forge est celui de l'organisation, en minuscules et sans espaces, comme
    son rôle le dérive.
    """
    if not (organisation or "").strip():
        return ""
    fournisseur = organisation.strip().lower().replace(" ", "-")
    entrees = []
    for application, client, retour in CLIENTS_OIDC:
        expose = ((registre or {}).get(application) or {}).get("expose") or []
        if not expose:
            continue
        base = f"https://{expose[0]}"
        entrees.append(
            f"  - clientId: {client}\n"
            f'    redirect_uris: ["{base}{retour.format(nom=fournisseur)}"]\n'
            f'    web_origins: ["{base}"]\n'
            f'    secret: "{{{{ vault_{client}_oidc }}}}"\n'
        )
    if not entrees:
        return ""
    return (
        "---\n# Posé par le banc : les applications qu'il expose"
        " s'authentifient par l'identité.\nserveur_keycloak_clients:\n"
        + "".join(entrees)
    )


def texte_forge():
    """Le `group_vars/serveur_forgejo.yml` du banc : la forge en SQLite."""
    cle, valeur = BASE_FORGE
    return f"""---
# Posé par le banc : sans serveur de bases à elle, la forge n'exige que l'edge.
{cle}: {valeur}
"""


def pose_un_fichier(chemin, texte):
    """Écrit `texte` à `chemin` s'il n'y est pas. Le souci, ou « ».

    UN FICHIER DU MODÈLE N'EST JAMAIS RÉÉCRIT : identique, rien à faire ;
    différent, le banc refuse en le nommant plutôt que d'effacer ce que le
    modèle déclare.
    """
    try:
        with open(chemin, encoding="utf-8") as lu:
            present = lu.read()
    except FileNotFoundError:
        return _ecrit(chemin, texte)
    except OSError as souci:
        return f"{os.path.basename(chemin)} : {souci.strerror or souci}"
    if present == texte:
        return ""
    return (
        f"{os.path.basename(chemin)} existe déjà et diffère : le banc ne le"
        " réécrit pas"
    )


def pose_une_application(eco, application, valeur):
    """Ajoute une application au registre, sur un hôte qui existe déjà. Le
    souci, ou « ». Déjà au plan, rien à poser."""
    chemin = os.path.join(eco, "plan", "applications.yml")
    registre = lit_applications(chemin)
    if registre is None:
        return "le registre des applications ne s'est pas lu"
    if application in registre:
        return ""
    return _recrit(
        chemin,
        lambda t: pose_sous_cle(t, "applications", application, valeur),
    )


def pose_la_base(eco, hote):
    """Déclare le serveur de bases et la base de l'identité. Le souci, ou « ».

    LA FORME EST CELLE QUE LE RÔLE RÉSOUT : il cherche l'entrée dont le
    consommateur est son groupe, puis lit le mot de passe sous le nom que
    l'entrée donne. Déjà déclarée, rien à poser.
    """
    chemin = os.path.join(eco, "plan", "bases-donnees.yml")
    lu = _lit_yaml(chemin)
    if lu is None:
        return "le registre des bases ne s'est pas lu"
    if BASE_IDENTITE in (lu.get("bases_donnees") or {}):
        return ""
    for cle, nom, valeur in (
        (
            "serveurs_bd",
            SERVEUR_BD_IDENTITE,
            flux_yaml(
                (
                    ("type", "postgres"),
                    ("hote", hote),
                    ("port", PORT_BASES),
                    ("groupe", GROUPE_BASES),
                )
            ),
        ),
        (
            "bases_donnees",
            BASE_IDENTITE,
            flux_yaml(
                (
                    ("serveur", SERVEUR_BD_IDENTITE),
                    ("base", BASE_IDENTITE),
                    ("proprietaire", BASE_IDENTITE),
                    ("secret", SECRET_BD_IDENTITE),
                    ("consommateur", GROUPE_IDENTITE),
                    ("portee", "groupe"),
                    ("usage", "principale"),
                )
            ),
        ),
    ):
        souci = _recrit(
            chemin, lambda t, c=cle, n=nom, v=valeur: pose_sous_cle(t, c, n, v)
        )
        if souci:
            return souci
    return ""


def _lit_yaml(chemin):
    """Le dictionnaire YAML de `chemin`, ou None. Ne lève jamais."""
    try:
        import yaml

        with open(chemin, encoding="utf-8") as lu:
            charge = yaml.safe_load(lu.read())
    except (ImportError, OSError, UnicodeDecodeError, ValueError):
        return None
    return charge if isinstance(charge, dict) else None


def pose_l_identite(eco, hote_autorite):
    """Ajoute l'identité fédérée, sa base, et la forge qui s'y authentifie. Le
    souci, ou « ».

    LA FORGE EST SUR L'HÔTE DE L'IDENTITÉ : une VM de plus ne tiendrait pas
    sur un terrain imbriqué. Elle est déclarée cliente OIDC, sous les noms que
    le plan expose.

    DANS LA ZONE DE L'ANNUAIRE, et non dans celle de l'autorité : c'est à lui
    qu'elle se fédère, et c'est la zone de l'identité dans la nomenclature du
    modèle. L'hôte de l'annuaire est LU au registre, jamais nommé ici.

    `hote_autorite` est reçu pour la signature commune des poses ; la zone
    vient de l'annuaire.
    """
    plan = os.path.join(eco, "plan")
    registre = lit_applications(os.path.join(plan, "applications.yml"))
    if registre is None:
        return "le registre des applications ne s'est pas lu"
    annuaire = (registre.get(APPLICATION_ANNUAIRE) or {}).get("hote")
    if not annuaire:
        return "aucun annuaire au plan : l'identité n'aurait rien à fédérer"
    domaine = domaine_interne(eco)
    if not domaine:
        return "le domaine interne du modèle ne s'est pas lu"
    souci = pose_un_service(
        eco,
        annuaire,
        FONCTION_IDENTITE,
        APPLICATION_IDENTITE,
        GROUPE_IDENTITE,
        hote_de_fonction(FONCTION_IDENTITE),
        champs_application=(
            ("port", PORT_IDENTITE),
            ("expose", f"[{SOUS_DOMAINE_IDENTITE}.{domaine}]"),
        ),
        champs_serveur=RESSOURCES_IDENTITE,
    )
    if souci:
        return souci
    # L'HÔTE EST RELU : un modèle qui déclare déjà l'identité la place où il
    # veut, et sa base la suit.
    registre = lit_applications(os.path.join(plan, "applications.yml")) or {}
    hote = (registre.get(APPLICATION_IDENTITE) or {}).get("hote")
    if not hote:
        return "l'identité posée ne nomme pas son hôte"
    souci = pose_une_application(
        eco,
        APPLICATION_BASES,
        flux_yaml(
            (("groupe", GROUPE_BASES), ("hote", hote), ("port", PORT_BASES))
        ),
    ) or pose_la_base(eco, hote)
    if souci:
        return souci
    souci = pose_une_application(
        eco,
        APPLICATION_FORGE,
        flux_yaml(
            (
                ("groupe", GROUPE_FORGE),
                ("hote", hote),
                ("port", PORT_FORGE),
                ("expose", f"[{SOUS_DOMAINE_FORGE}.{domaine}]"),
            )
        ),
    )
    if souci:
        return souci
    return pose_un_fichier(
        os.path.join(
            eco,
            "inventories",
            "production",
            "group_vars",
            f"{GROUPE_FORGE}.yml",
        ),
        texte_forge(),
    )


# L'OBSERVABILITÉ QUE LE BANC AJOUTE AU PLAN : métriques, journaux, tableaux.
# Les trois sur UN hôte, et ce n'est pas un choix : Prometheus n'accepte que
# la boucle locale, d'où lit le Grafana co-localisé. Leur présence active
# chez TOUS les hôtes l'exportateur de métriques et l'agent de journaux, et la
# recette juge alors chaque cible relevée.
FONCTION_OBSERVABILITE = "obs"
APPLICATION_METRIQUES = "prometheus"
GROUPE_METRIQUES = "serveur_prometheus"
APPLICATION_JOURNAUX = "loki"
GROUPE_JOURNAUX = "serveur_loki"
APPLICATION_TABLEAUX = "grafana"
GROUPE_TABLEAUX = "serveur_grafana"
PORT_TABLEAUX = 3000
SOUS_DOMAINE_TABLEAUX = "grafana"
RESSOURCES_OBSERVABILITE = (("coeurs", 2), ("memoire", 4096))


def pose_l_observabilite(eco, hote_autorite):
    """Ajoute métriques, journaux et tableaux au plan, sur un hôte. Le souci,
    ou « ». Les tableaux sont exposés, et s'authentifient par l'identité."""
    domaine = domaine_interne(eco)
    if not domaine:
        return "le domaine interne du modèle ne s'est pas lu"
    souci = pose_un_service(
        eco,
        hote_autorite,
        FONCTION_OBSERVABILITE,
        APPLICATION_METRIQUES,
        GROUPE_METRIQUES,
        hote_de_fonction(FONCTION_OBSERVABILITE),
        champs_serveur=RESSOURCES_OBSERVABILITE,
    )
    if souci:
        return souci
    plan = os.path.join(eco, "plan")
    registre = lit_applications(os.path.join(plan, "applications.yml")) or {}
    hote = (registre.get(APPLICATION_METRIQUES) or {}).get("hote")
    if not hote:
        return "les métriques posées ne nomment pas leur hôte"
    return pose_une_application(
        eco,
        APPLICATION_JOURNAUX,
        flux_yaml((("groupe", GROUPE_JOURNAUX), ("hote", hote))),
    ) or pose_une_application(
        eco,
        APPLICATION_TABLEAUX,
        flux_yaml(
            (
                ("groupe", GROUPE_TABLEAUX),
                ("hote", hote),
                ("port", PORT_TABLEAUX),
                ("expose", f"[{SOUS_DOMAINE_TABLEAUX}.{domaine}]"),
            )
        ),
    )


# LA SUPERVISION QUE LE BANC AJOUTE : le cœur qui reçoit les rapports, sa
# console, et la passerelle qui la met derrière l'identité. Sur l'hôte de
# l'observabilité, et ce n'est pas un choix : la console écoute sur le port
# de l'identité, et le dépôt de paquets qu'elle exige n'est ajouté que par le
# cœur. Sa présence active chez tous les hôtes le rapport de santé, et rend
# au dépôt de sauvegarde le rapport de ses vérifications.
APPLICATION_SUPERVISION = "icinga"
GROUPE_SUPERVISION = "serveur_icinga"
APPLICATION_CONSOLE = "icingaweb2"
GROUPE_CONSOLE = "serveur_icingaweb2"
PORT_CONSOLE = 8080
APPLICATION_PASSERELLE = "oauth2_proxy"
GROUPE_PASSERELLE = "serveur_oauth2_proxy"
PORT_PASSERELLE = 4180
SOUS_DOMAINE_SUPERVISION = "icinga"

# Les bases de la supervision, sur le serveur de bases de l'identité. La
# console se résout par son APPLICATION (portée `application`), le cœur par
# son groupe : c'est ce que chacun de leurs rôles cherche au registre.
BASES_SUPERVISION = (
    ("icingadb", "vault_bd_icingadb", GROUPE_SUPERVISION, "groupe"),
    ("icingaweb2", "vault_bd_icingaweb2", APPLICATION_CONSOLE, "application"),
)


def texte_console():
    """Le `group_vars/serveur_icingaweb2.yml` du banc : la console fait
    confiance à l'utilisateur que la passerelle lui transmet, et n'écoute que
    sur la boucle locale, d'où la passerelle la joint."""
    return """---
# Posé par le banc : la console derrière la passerelle d'identité.
serveur_icingaweb2_auth: "external"
serveur_icingaweb2_remote_user: "$http_x_forwarded_preferred_username"
serveur_icingaweb2_nginx_bind: "127.0.0.1:"
"""


def texte_passerelle():
    """Le `group_vars/serveur_oauth2_proxy.yml` du banc : le client OIDC de
    la console, et l'amont local qu'elle protège."""
    return f"""---
# Posé par le banc : la passerelle d'identité devant la console.
serveur_oauth2_proxy_client_id: "{APPLICATION_CONSOLE}"
serveur_oauth2_proxy_client_secret: "{{{{ vault_{APPLICATION_CONSOLE}_oidc }}}}"
serveur_oauth2_proxy_upstream: "http://127.0.0.1:{PORT_CONSOLE}"
"""


def pose_la_supervision(eco, hote_autorite):
    """Ajoute la supervision au plan, sur l'hôte de l'observabilité. Le
    souci, ou « ». Posée après l'identité, dont elle emprunte la base."""
    plan = os.path.join(eco, "plan")
    domaine = domaine_interne(eco)
    if not domaine:
        return "le domaine interne du modèle ne s'est pas lu"
    registre = lit_applications(os.path.join(plan, "applications.yml")) or {}
    hote = (registre.get(APPLICATION_METRIQUES) or {}).get("hote")
    if not hote:
        return (
            "aucun hôte d'observabilité au plan : la supervision n'a où aller"
        )
    for application, valeur in (
        (
            APPLICATION_SUPERVISION,
            flux_yaml((("groupe", GROUPE_SUPERVISION), ("hote", hote))),
        ),
        (
            APPLICATION_CONSOLE,
            flux_yaml(
                (
                    ("groupe", GROUPE_CONSOLE),
                    ("hote", hote),
                    ("port", PORT_CONSOLE),
                )
            ),
        ),
        (
            APPLICATION_PASSERELLE,
            flux_yaml(
                (
                    ("groupe", GROUPE_PASSERELLE),
                    ("hote", hote),
                    ("port", PORT_PASSERELLE),
                    ("expose", f"[{SOUS_DOMAINE_SUPERVISION}.{domaine}]"),
                )
            ),
        ),
    ):
        souci = pose_une_application(eco, application, valeur)
        if souci:
            return souci
    chemin = os.path.join(plan, "bases-donnees.yml")
    for base, secret, consommateur, portee in BASES_SUPERVISION:
        lu = _lit_yaml(chemin)
        if lu is None:
            return "le registre des bases ne s'est pas lu"
        if base in (lu.get("bases_donnees") or {}):
            continue
        valeur = flux_yaml(
            (
                ("serveur", SERVEUR_BD_IDENTITE),
                ("base", base),
                ("proprietaire", base),
                ("secret", secret),
                ("consommateur", consommateur),
                ("portee", portee),
                ("usage", "principale"),
            )
        )
        souci = _recrit(
            chemin,
            lambda t, n=base, v=valeur: pose_sous_cle(
                t, "bases_donnees", n, v
            ),
        )
        if souci:
            return souci
    variables = os.path.join(eco, "inventories", "production", "group_vars")
    return pose_un_fichier(
        os.path.join(variables, f"{GROUPE_CONSOLE}.yml"), texte_console()
    ) or pose_un_fichier(
        os.path.join(variables, f"{GROUPE_PASSERELLE}.yml"), texte_passerelle()
    )


# LA MÉMOIRE DES PETITS HÔTES, ramenée au plancher du moteur. Il dérive une
# marge de vingt pour cent au-dessus de la somme des rôles ; sur un terrain
# imbriqué qui porte toute la flotte, ce sont ces marges cumulées qui
# manquent. Un hôte qui déclare déjà sa mémoire garde la sienne.
#
# ET RIEN N'EST REPRIS : le plancher (`memoire_min`, le `balloon` de Proxmox)
# vaut la mémoire. Un terrain imbriqué qui porte toute la flotte passe le seuil
# où Proxmox reprend la mémoire de ses invités ; ses pages géantes font que la
# reprise ne lui rend presque rien, et l'invité, lui, travaille avec une
# fraction de la sienne.
MEMOIRE_SOBRE = 1024


def pose_champ(texte, hote, cle, valeur):
    """`texte` de serveurs.yml, `cle: valeur` posée sur l'entrée de `hote` si
    elle n'y est pas. Ou None si l'entrée ne se lit pas sur une ligne."""
    try:
        import yaml
    except ImportError:
        return None
    lignes = (texte or "").splitlines(keepends=True)
    motif = re.compile(rf"^(\s+){re.escape(hote)}\s*:\s*(\{{.*\}})\s*$")
    for i, ligne in enumerate(lignes):
        prise = motif.match(ligne.rstrip("\n"))
        if not prise:
            continue
        try:
            entree = yaml.safe_load(prise.group(2))
        except yaml.YAMLError:
            return None
        if not isinstance(entree, dict):
            return None
        if cle in entree:
            return texte
        entree[cle] = valeur
        champs = []
        for nom, val in entree.items():
            if isinstance(val, list):
                val = "[" + ", ".join(str(v) for v in val) + "]"
            champs.append((nom, val))
        lignes[i] = f"{prise.group(1)}{hote}: {flux_yaml(tuple(champs))}\n"
        return "".join(lignes)
    return None


def pose_la_sobriete(eco, hote_autorite):
    """Ramène au plancher la mémoire de chaque hôte qui n'en déclare pas, et
    pose son plancher de reprise à sa mémoire. Le souci, ou « ».
    `hote_autorite` est reçu pour la signature commune."""
    chemin = os.path.join(eco, "plan", "serveurs.yml")
    lu = _lit_yaml(chemin)
    if lu is None:
        return "le registre des serveurs ne s'est pas lu"
    for hote, entree in (lu.get("serveurs") or {}).items():
        if not isinstance(entree, dict):
            continue
        memoire = entree.get("memoire", MEMOIRE_SOBRE)
        for cle, valeur in (("memoire", memoire), ("memoire_min", memoire)):
            souci = _recrit(
                chemin,
                lambda t, h=hote, c=cle, v=valeur: pose_champ(t, h, c, v),
            )
            if souci:
                return f"{hote} : {souci}"
    return ""


def pose_les_clients_oidc(eco, hote_autorite):
    """Déclare à l'identité chaque application cliente exposée. Le souci, ou
    « ». Posé APRÈS les applications : le fichier en dérive.

    `hote_autorite` est reçu pour la signature commune des poses.
    """
    registre = lit_applications(os.path.join(eco, "plan", "applications.yml"))
    if registre is None:
        return "le registre des applications ne s'est pas lu"
    if APPLICATION_IDENTITE not in registre:
        return ""
    texte = texte_clients_oidc(
        registre, intrant_du_modele(eco, "organisation")
    )
    if not texte:
        return (
            "l'organisation du modèle ne s'est pas lue, ou aucune application"
            " cliente n'est exposée"
        )
    return pose_un_fichier(
        os.path.join(
            eco,
            "inventories",
            "production",
            "group_vars",
            f"{GROUPE_IDENTITE}.yml",
        ),
        texte,
    )


# LES APPLICATIONS QUI DÉTIENNENT UN ÉTAT, et que le banc fait donc sauvegarder.
# Le moteur prouve que tout détenteur d'état porte `client_backup` ; la recette
# restaure ensuite un instantané de chacun — l'annuaire compris, dont elle
# vérifie que le LDIF restauré se rejoue. Les hôtes sont LUS au registre.
APPLICATIONS_A_SAUVEGARDER = (
    APPLICATION_ANNUAIRE,
    APPLICATION_IDENTITE,
    APPLICATION_BASES,
    APPLICATION_FORGE,
    APPLICATION_METRIQUES,
    APPLICATION_JOURNAUX,
    APPLICATION_SUPERVISION,
)
INTEGRATION_SAUVEGARDE = "client_backup"


def ajoute_integration(texte, hote, integration):
    """`texte` de serveurs.yml, `integration` ajoutée à l'entrée de `hote`. Ou
    None.

    L'ENTRÉE EST RÉÉCRITE SUR SA LIGNE, le reste du fichier tel quel. Elle
    doit tenir sur une ligne en YAML de flux, comme toutes celles du modèle ;
    une autre forme fait refuser plutôt que réécrire au jugé. Déjà là, rien ne
    change.
    """
    try:
        import yaml
    except ImportError:
        return None
    lignes = (texte or "").splitlines(keepends=True)
    motif = re.compile(rf"^(\s+){re.escape(hote)}\s*:\s*(\{{.*\}})\s*$")
    for i, ligne in enumerate(lignes):
        prise = motif.match(ligne.rstrip("\n"))
        if not prise:
            continue
        try:
            entree = yaml.safe_load(prise.group(2))
        except yaml.YAMLError:
            return None
        if not isinstance(entree, dict):
            return None
        actuelles = entree.get("integrations") or []
        if not isinstance(actuelles, list):
            return None
        if integration in actuelles:
            return texte
        entree["integrations"] = actuelles + [integration]
        champs = []
        for cle, valeur in entree.items():
            if isinstance(valeur, list):
                valeur = "[" + ", ".join(str(v) for v in valeur) + "]"
            champs.append((cle, valeur))
        lignes[i] = f"{prise.group(1)}{hote}: {flux_yaml(tuple(champs))}\n"
        return "".join(lignes)
    return None


def pose_les_sauvegardes(eco, hote_autorite):
    """Fait porter `client_backup` à chaque hôte qui détient un état. Le
    souci, ou « ».

    `hote_autorite` est reçu pour la signature commune des poses.
    """
    plan = os.path.join(eco, "plan")
    registre = lit_applications(os.path.join(plan, "applications.yml"))
    if registre is None:
        return "le registre des applications ne s'est pas lu"
    hotes = []
    for application in APPLICATIONS_A_SAUVEGARDER:
        hote = (registre.get(application) or {}).get("hote")
        if hote and hote not in hotes:
            hotes.append(hote)
    for hote in hotes:
        souci = _recrit(
            os.path.join(plan, "serveurs.yml"),
            lambda t, h=hote: ajoute_integration(t, h, INTEGRATION_SAUVEGARDE),
        )
        if souci:
            return f"{hote} : {souci}"
    return ""


# CE QUE LE BANC AJOUTE AU PLAN, dans l'ordre où il l'ajoute. Une liste et non
# deux appels écrits à la suite : c'est elle qu'une épreuve interroge.
# L'IDENTITÉ VIENT APRÈS L'ANNUAIRE, à qui elle se fédère ; ses clients après
# les applications qu'ils déclarent ; les sauvegardes en dernier, une fois
# tous les détenteurs d'état au plan.
SERVICES_POSES = (
    pose_l_annuaire,
    pose_la_sauvegarde,
    pose_l_identite,
    pose_l_observabilite,
    pose_la_supervision,
    pose_les_clients_oidc,
    pose_les_sauvegardes,
    pose_la_sobriete,
)


def pose_un_serveur(eco, hote_autorite, fonction, hote, champs_serveur=()):
    """Ajoute un hôte SANS application : sa fonction à la nomenclature, l'hôte
    au registre des serveurs. Le souci, ou « ».

    Même dérivation que `pose_un_service` : la zone est celle de l'autorité, le
    rang le premier libre. Un hôte déjà au registre n'est pas reposé.

    L'hôte est posé « planifie » : c'est à l'appelant de l'activer, parce qu'un
    hôte sans application n'est couvert par aucune activation du banc.
    """
    plan = os.path.join(eco, "plan")
    try:
        with open(
            os.path.join(plan, "nomenclature.yml"), encoding="utf-8"
        ) as lu:
            nomenclature = lu.read()
        with open(os.path.join(plan, "serveurs.yml"), encoding="utf-8") as lu:
            serveurs = lu.read()
    except OSError as souci:
        return f"le plan ne s'est pas lu : {souci.strerror or souci}"
    if hote in (
        (_lit_yaml(os.path.join(plan, "serveurs.yml")) or {}).get("serveurs")
        or {}
    ):
        return ""
    fonctions = lit_fonctions(nomenclature)
    if fonctions is None:
        return "la nomenclature du plan ne s'est pas lue"
    zone = categorie_de(fonctions, fonction_de(serveurs, hote_autorite))
    rang = place_libre(fonctions, zone)
    if not zone or not rang:
        return f"aucune place au plan pour « {fonction} »"
    for fichier, cle, nom, valeur in (
        (
            "nomenclature.yml",
            "fonctions",
            fonction,
            f"{{ categorie: {zone}, service: {rang} }}",
        ),
        (
            "serveurs.yml",
            "serveurs",
            hote,
            flux_yaml(
                (("fonction", fonction), ("etat", "planifie")) + champs_serveur
            ),
        ),
    ):
        souci = _recrit(
            os.path.join(plan, fichier),
            lambda t, c=cle, n=nom, v=valeur: pose_sous_cle(t, c, n, v),
        )
        if souci:
            return souci
    return ""


# CE QUE LE TERRAIN GARDE POUR LUI, au-delà de la flotte : Proxmox lui-même,
# et le cache propre que `VeilleDuCache` laisse monter jusqu'à son seuil
# (2 Gio). Sous cette marge, le terrain reprend de la mémoire à ses invités,
# ou son hôte manque de la sienne.
MARGE_TERRAIN_MO = 4096


def souci_de_memoire(serveurs, memoire_mo):
    """« » si la flotte ACTIVE du plan tient sur le terrain, la marge gardée ;
    sinon ce qui manque, en Mio.

    UNE MÉMOIRE ILLISIBLE REFUSE : bâtir une flotte sans savoir si elle tient,
    c'est découvrir le manque au milieu d'une construction, quand le terrain
    reprend à ses invités. Un hôte actif sans `memoire` compte pour
    `MEMOIRE_SOBRE`, ce que la sobriété lui pose.
    """
    if memoire_mo is None:
        return "la mémoire du terrain ne s'est pas lue"
    if not isinstance(serveurs, dict):
        return "le registre des serveurs ne s'est pas lu"
    flotte = 0
    for entree in (serveurs.get("serveurs") or {}).values():
        if isinstance(entree, dict) and entree.get("etat") == "actif":
            flotte += int(entree.get("memoire", MEMOIRE_SOBRE))
    if flotte + MARGE_TERRAIN_MO <= memoire_mo:
        return ""
    return (
        f"la flotte active demande {flotte} Mio, plus {MARGE_TERRAIN_MO} Mio"
        f" de marge ; le terrain en offre {memoire_mo} : agrandir le terrain"
        " ou retirer un hôte"
    )


# L'HÔTE D'ERPLIBRE (P14). UNE VOIE PAR LANCEMENT : la flotte du banc et un
# hôte ERPLibre tiennent ensemble sur un terrain plus grand, mais pas deux
# hôtes ERPLibre. `ssh` : Set-OPS pose et équipe la VM, l'installateur d'ERPLibre
# s'y joue par SSH. La voie `dorsal` (application cliente du moteur) viendra
# avec sa pose d'application.
VOIES_ERPLIBRE = ("ssh",)
FONCTION_ERPLIBRE = "erplibre"
HOTE_ERPLIBRE = "erplibre-01"
# Base locale : PostgreSQL et Odoo sur la même VM, sans échange (le gabarit
# n'en a pas), et une installation qui compile des dépendances. Le plancher
# vaut la mémoire : rien ne lui est repris.
RESSOURCES_ERPLIBRE_SSH = (
    ("coeurs", 2),
    ("memoire", 3072),
    ("memoire_min", 3072),
    ("disque", "32G"),
)


def pose_erplibre(eco, hote_autorite, voie=""):
    """Pose l'hôte d'ERPLibre, actif si `voie` le demande. Le souci, ou « ».

    LE PLAN DU BANC PERSISTE d'un lancement à l'autre : un hôte posé une fois y
    resterait, et chaque lancement suivant le bâtirait. Sans voie, un hôte déjà
    posé repasse donc « planifie », que l'inventaire ignore ; il n'est jamais
    retiré, ce qui garde sa place dans la nomenclature.
    """
    chemin = os.path.join(eco, "plan", "serveurs.yml")
    if voie:
        if voie not in VOIES_ERPLIBRE:
            return f"voie ERPLibre inconnue : {voie}"
        souci = pose_un_serveur(
            eco,
            hote_autorite,
            FONCTION_ERPLIBRE,
            HOTE_ERPLIBRE,
            RESSOURCES_ERPLIBRE_SSH,
        )
        if souci:
            return souci
        return _recrit(
            chemin, lambda t: porte_l_etat(t, HOTE_ERPLIBRE, "actif")
        )
    serveurs = (_lit_yaml(chemin) or {}).get("serveurs") or {}
    if HOTE_ERPLIBRE not in serveurs:
        return ""
    return _recrit(
        chemin, lambda t: porte_l_etat(t, HOTE_ERPLIBRE, "planifie")
    )


# L'INSTALLATION D'ERPLIBRE, VOIE « ssh ». La commande est celle que le menu
# de todo envoie à une VM, prise telle quelle : deux copies d'une chaîne
# d'installation divergent, et c'est la copie du banc qui resterait verte
# pendant que le produit casse. Elle installe la branche `master` d'ERPLibre
# et ses dépôts d'addons sur leurs branches, comme une VM du menu QEMU.
# « prod » y désigne /opt/erplibre et son service, pas les commits gelés de
# manifest/ : le banc ne prouve pas le gel de production. Le prouver
# changerait qemu_deploy._qemu_erplibre_remote_cmd, et non le banc : FREEZE=1
# en argument de make, le Makefile remettant EL_FREEZE à 0 sans lui.
BRANCHE_ERPLIBRE = "master"
DELAI_INSTALLATION_ERPLIBRE = 3 * 3600
CIBLE_INSTALLATION_ERPLIBRE = "installer-erplibre"
CIBLE_JUGE_ERPLIBRE = "juger-erplibre"
SANTE_ERPLIBRE = "http://127.0.0.1:8069/web/health"
MARQUE_SANTE_ERPLIBRE = "SANTE-ERPLIBRE="

# Le juge, joué SUR l'hôte : la santé d'Odoo par sa boucle locale, attendue
# cinq minutes, le service venant d'être lancé. Il imprime le dernier code lu,
# et c'est ce code que le banc lit, pas seulement le code de retour.
SCRIPT_JUGE_ERPLIBRE = (
    "#!/bin/bash\n"
    "fin=$(( $(date +%s) + 300 ))\n"
    "while :; do\n"
    "  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10"
    f" {SANTE_ERPLIBRE})\n"
    f'  [ "$code" = 200 ] && '
    f'{{ echo "{MARQUE_SANTE_ERPLIBRE}$code"; exit 0; }}\n'
    '  [ "$(date +%s)" -ge "$fin" ] && '
    f'{{ echo "{MARQUE_SANTE_ERPLIBRE}$code"; exit 1; }}\n'
    "  sleep 10\n"
    "done\n"
)


def commande_installation_erplibre(branche=BRANCHE_ERPLIBRE):
    """Le bloc d'installation que le menu de todo envoie, en `prod`."""
    import sys

    if RACINE not in sys.path:
        sys.path.insert(0, RACINE)
    argv, sys.argv = sys.argv, ["todo.py"]
    try:
        from script.todo.todo import TODO

        return TODO.__new__(TODO)._qemu_erplibre_remote_cmd(branche, prod=True)
    finally:
        sys.argv = argv


def argv_script_sur(moteur, hote, script):
    """L'argv qui joue le fichier `script` sur `hote`, par l'inventaire du
    moteur : son compte de connexion, ses clés, son rebond.

    LE MODULE `script` COPIE LE FICHIER ET L'EXÉCUTE, rien ne passe par une
    ligne de commande citée : la chaîne d'installation porte des guillemets à
    plusieurs niveaux, qu'un `-a` libre découperait. SANS `become` : la
    chaîne élève elle-même ce qui doit l'être, comme sur une VM du menu.

    SANS TERMINAL : le connecteur ssh d'Ansible en alloue un par défaut
    (`-tt`). Sous un terminal, `needrestart`, qu'`unattended-upgrades` pose
    sur Debian, se croit interactif après chaque `apt-get` et attend une
    réponse que personne ne donnera ; sans terminal, il se contente de
    lister. Le banc n'a jamais personne devant l'écran.
    """
    return (
        "ansible",
        hote,
        "-i",
        chemin_inventaire(moteur),
        "-m",
        "ansible.builtin.script",
        "-a",
        script,
        "-e",
        "ansible_become=false",
        "-e",
        "ansible_ssh_use_tty=false",
    )


def env_des_voutes(identites):
    """Les identités de voûte du moteur, pour un `ansible` appelé SANS make.

    Le Makefile du moteur les exporte à chacune de ses cibles ; un appel direct
    ne les a pas, et l'inventaire, dont les `group_vars` sont chiffrés, ne se
    lit plus. Elles viennent du recensement du moteur, jamais recomposées.
    """
    liste = ",".join(
        f"{i.etiquette}@{i.cle}"
        for i in identites or ()
        if getattr(i, "etiquette", "") and getattr(i, "cle", "")
    )
    return {"ANSIBLE_VAULT_IDENTITY_LIST": liste} if liste else {}


def lit_sante_erplibre(sortie):
    """Le dernier code HTTP que le juge a imprimé, ou « »."""
    codes = re.findall(
        rf"{re.escape(MARQUE_SANTE_ERPLIBRE)}(\d{{3}})", sortie or ""
    )
    return codes[-1] if codes else ""


def installe_et_juge_erplibre(moteur, env, passe, secret="", dire=print):
    """Installe ERPLibre sur son hôte, puis juge sa santé. Rend les écarts.

    UN ÉCART, PAS UN ARRÊT : la flotte est bâtie, et la raser reste dû. Une
    installation en échec n'est pas jugée — sa cause suffit. Les deux journaux
    sont déposés, que le geste passe ou non.
    """
    import tempfile

    ecarts = []
    env = dict(env, **env_des_voutes(identites_du_moteur(moteur)))
    with tempfile.TemporaryDirectory(prefix="banc-erplibre-") as dossier:
        scripts = {}
        for nom, texte in (
            (
                CIBLE_INSTALLATION_ERPLIBRE,
                "#!/bin/bash\n" + commande_installation_erplibre() + "\n",
            ),
            (CIBLE_JUGE_ERPLIBRE, SCRIPT_JUGE_ERPLIBRE),
        ):
            chemin = os.path.join(dossier, f"{nom}.sh")
            with open(chemin, "w", encoding="utf-8") as fichier:
                fichier.write(texte)
            os.chmod(chemin, 0o700)
            scripts[nom] = chemin
        for nom, delai in (
            (CIBLE_INSTALLATION_ERPLIBRE, DELAI_INSTALLATION_ERPLIBRE),
            (CIBLE_JUGE_ERPLIBRE, 900),
        ):
            argv = argv_script_sur(moteur, HOTE_ERPLIBRE, scripts[nom])
            dire(f"    {nom} sur {HOTE_ERPLIBRE}")
            vu = runner_du_banc().jouer(argv, env=env, cwd=moteur, delai=delai)
            souci = ecrit_le_journal(
                chemin_journal(passe, nom), vu.sortie, secret
            )
            if souci:
                dire(f"      journal non déposé : {souci}")
            if nom == CIBLE_INSTALLATION_ERPLIBRE and vu.code != 0:
                ecarts.append(
                    "ERPLibre : installation en échec — "
                    + cause_de_l_echec(vu.sortie)
                )
                break
            if nom == CIBLE_JUGE_ERPLIBRE:
                code = lit_sante_erplibre(vu.sortie)
                if vu.code != 0 or code != "200":
                    ecarts.append(
                        f"ERPLibre : {SANTE_ERPLIBRE} rend « {code or '?'} »"
                    )
                else:
                    dire(f"      ERPLibre répond : {SANTE_ERPLIBRE} → 200")
    for ecart in ecarts:
        dire(f"      ⚠ {ecart}")
    return ecarts


def pose_un_service(
    eco,
    hote_autorite,
    fonction,
    application,
    groupe,
    hote,
    champs_application=(),
    champs_serveur=(),
):
    """Ajoute un service aux trois fichiers du plan. Le souci, ou « ».

    DÉRIVÉ, JAMAIS ÉCRIT. La zone est celle où vit déjà l'autorité de
    certification, et le rang le premier libre de cette zone. Un couple écrit ici
    poserait l'annuaire dans un réseau que personne n'a choisi — tout l'adressage
    de l'écosystème dérive de ces deux entiers.

    DÉJÀ ACTIF : cet hôte n'est pas au modèle, donc aucune activation ultérieure
    ne le nomme, et un hôte planifié n'entre dans aucun inventaire.

    LES TROIS FICHIERS OU AUCUN. Une fonction sans hôte, ou un hôte sans
    application, laisse un plan qui se lit mais ne déploie pas ce qu'il annonce.

    DÉJÀ AU PLAN, RIEN À POSER, ET C'EST UNE RÉUSSITE. Le banc n'ajoute l'annuaire
    que parce qu'un modèle peut l'omettre ; celui qui le déclare n'a besoin de
    rien. Traiter ce cas en refus ferait échouer la pose sur un plan PLUS complet
    que prévu — l'inverse exact de ce qu'on veut d'un modèle qui s'améliore.

    `champs_application` et `champs_serveur` sont des couples (clé, valeur en
    YAML de flux) ajoutés à l'entrée de l'application et à celle de l'hôte : un
    port et une exposition pour l'une, un dimensionnement pour l'autre.
    """
    plan = os.path.join(eco, "plan")
    if application in (
        lit_applications(os.path.join(plan, "applications.yml")) or {}
    ):
        return ""
    try:
        with open(
            os.path.join(plan, "nomenclature.yml"), encoding="utf-8"
        ) as lu:
            nomenclature = lu.read()
        with open(os.path.join(plan, "serveurs.yml"), encoding="utf-8") as lu:
            serveurs = lu.read()
    except OSError as souci:
        return f"le plan ne s'est pas lu : {souci.strerror or souci}"
    fonctions = lit_fonctions(nomenclature)
    if fonctions is None:
        return "la nomenclature du plan ne s'est pas lue"
    zone = categorie_de(fonctions, fonction_de(serveurs, hote_autorite))
    rang = place_libre(fonctions, zone)
    if not zone or not rang:
        return f"aucune place au plan pour « {fonction} »"
    for fichier, cle, nom, valeur in (
        (
            "nomenclature.yml",
            "fonctions",
            fonction,
            f"{{ categorie: {zone}, service: {rang} }}",
        ),
        (
            "serveurs.yml",
            "serveurs",
            hote,
            flux_yaml(
                (("fonction", fonction), ("etat", "actif")) + champs_serveur
            ),
        ),
        (
            "applications.yml",
            "applications",
            application,
            flux_yaml(
                (("groupe", groupe), ("hote", hote)) + champs_application
            ),
        ),
    ):
        souci = _recrit(
            os.path.join(plan, fichier),
            lambda t, c=cle, n=nom, v=valeur: pose_sous_cle(t, c, n, v),
        )
        if souci:
            return souci
    return ""


def amorcage_du_plan(moteur, instance):
    """Les hôtes d'amorçage que le plan d'`instance` dérive. Ou None.

    LU CHEZ LE MOTEUR, avant que le lien soit posé : son lecteur d'instance
    honore `SETOPS_INSTANCE`, si bien que le banc peut interroger un dépôt
    qu'il vient de copier sans avoir encore rien monté. Poser le lien d'abord
    obligerait à le retirer si l'amorçage refusait.
    """
    if not (moteur or "").strip() or not (instance or "").strip():
        return None
    vu = runner_du_banc().jouer(
        ("python3", "-B", CIBLE_AMORCAGE),
        env=dict(runner_du_banc().base(), SETOPS_INSTANCE=instance),
        cwd=moteur,
        fusionner=False,
        delai=60,
    )
    return lit_amorcage(vu.sortie) if vu.code == 0 else None


CIBLE_NOM_MONTE = (
    "import sys; sys.path.insert(0, 'scripts'); "
    "from raser import instance_active; print(instance_active()[1])"
)

# CE QUI PEUT VOYAGER EN VARIABLE DE `make` SANS SE FAIRE RECOUPER : un mot, et
# rien qu'un shell interprète. La CASSE n'est pas gardée — le moteur minuscule
# lui-même ce qu'il reçoit, et refuser une majuscule ferait buter le banc sur un
# changement amont sans danger. Ce qui est gardé est le blanc et le
# métacaractère, qui eux transforment la commande jouée.
FORME_NOM_MONTE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def lit_nom_monte(sortie):
    """Le nom court que `sortie` porte, ou « ».

    UNE SEULE LIGNE, ET SA FORME EST VÉRIFIÉE. Ce nom part en variable de `make`
    : une valeur porteuse d'un blanc ou d'un métacaractère y serait recoupée, et
    la cible s'en plaindrait sans dire d'où vient le mot de trop.
    """
    lignes = [l.strip() for l in (sortie or "").splitlines() if l.strip()]
    if len(lignes) != 1 or not FORME_NOM_MONTE.match(lignes[0]):
        return ""
    return lignes[0]


def nom_monte_du_moteur(moteur, instance):
    """Le nom court que le moteur EXIGE pour raser `instance`. Ou « ».

    DEMANDÉ À SA FONCTION, jamais recomposé. Le moteur dérive ce nom du dossier
    monté — préfixe retiré, minuscules — et REFUSE d'en raser un autre, parce
    que taper le nom est ce qui distingue une grappe jetable d'une production.
    Recopier sa règle ici la ferait diverger le jour où elle change, et le refus
    qui s'ensuit nomme ce qu'il a reçu sans dire qui l'a fabriqué.

    LU AVANT QUE LE LIEN SOIT POSÉ, comme l'amorçage : `SETOPS_INSTANCE` suffit
    au lecteur d'instance du moteur.
    """
    if not (moteur or "").strip() or not (instance or "").strip():
        return ""
    vu = runner_du_banc().jouer(
        ("python3", "-B", "-c", CIBLE_NOM_MONTE),
        env=dict(runner_du_banc().base(), SETOPS_INSTANCE=instance),
        cwd=moteur,
        fusionner=False,
        delai=60,
    )
    return lit_nom_monte(vu.sortie) if vu.code == 0 else ""


def etapes_resolues(etapes, nom):
    """`etapes`, la marque du nom monté remplacée par `nom`. Ou () sans nom.

    () REFUSE LA BOUCLE ENTIÈRE, et c'est voulu : jouer les étapes qui précèdent
    pour buter sur celle qui porte la marque bâtirait une flotte que le banc ne
    saurait plus raser.
    """
    if not (nom or "").strip():
        return ()
    court = nom.strip()
    return tuple(
        etape._replace(
            variables=tuple(
                (cle, court if valeur == NOM_MONTE else valeur)
                for cle, valeur in etape.variables
            )
        )
        for etape in etapes or ()
    )


def monte_localement(
    moteur,
    noeud,
    pont,
    stockage,
    hote_api,
    resolveur,
    erplibre="",
    memoire_mo=None,
):
    """Pose les deux dépôts du banc et les deux liens du moteur. Rend un `Montage`.

    LES LIENS SE JUGENT AVANT QUE RIEN NE SOIT CRÉÉ. Un lien occupé est celui
    d'un exploitant, et le remplacer dirigerait son geste suivant vers
    l'écosystème du banc, dont le rasage détruit tout ce que l'inventaire nomme.
    Créer les dépôts puis refuser laisserait deux dossiers que rien ne nomme.

    LE PLACEMENT N'EST PAS ÉCRIT ICI. Il nomme le VMID du gabarit, et le
    gabarit n'est exigé qu'une fois cette pose faite : l'écrire ici obligerait
    à inventer un numéro, ou à refuser une pose qui doit justement avoir lieu
    pour que le gabarit devienne préparable. `ecrit_le_placement` s'en charge
    quand ce VMID est connu ET conforme.

    L'ORDRE : l'underlay, puis le locataire, puis son index et ses hôtes
    d'amorçage, puis les liens. L'amorçage se lit AVANT les liens, par la
    variable d'instance ; les clés se posent APRÈS eux, le moteur nommant celle
    de l'hébergeur en résolvant son lien.

    NE LÈVE JAMAIS, et rend ce qu'elle a posé même en échec : c'est par ces
    chemins que le montage se défait, et rendre une absence laisserait sur le
    disque ce que plus rien ne nomme.

    `erplibre` nomme la voie d'ERPLibre de ce lancement, ou « » ; `memoire_mo`
    est la mémoire du nœud, à laquelle la flotte active du plan est comparée
    avant tout lien (voir `souci_de_memoire`).
    """
    import shutil

    vide = Montage("", "", (), (), "")
    chemins = chemins_du_banc(moteur)
    if chemins is None:
        return vide._replace(souci="le moteur n'a pas de dossier frère")
    _freres, site, eco = chemins

    for nom, cible in cibles_des_liens():
        etat = lien_etat(os.path.join(moteur, nom), cible)
        if etat not in (A_POSER, NOTRE):
            return vide._replace(souci=f"le lien « {nom} » est {etat}")

    pose = vide
    try:
        os.makedirs(site, exist_ok=True)
    except OSError as souci:
        return pose._replace(souci=f"{UNDERLAY_BANC} : {souci.strerror}")
    pose = pose._replace(underlay=site)
    for fichier, texte in (
        ("underlay.yml", texte_underlay(noeud, pont)),
        (
            "proxmox-hebergeur.yml",
            texte_hebergeur(hote_api, noeud, stockage, pont),
        ),
    ):
        souci = _ecrit(os.path.join(site, fichier), texte)
        if souci:
            return pose._replace(souci=souci)

    if not os.path.isdir(eco):
        try:
            shutil.copytree(os.path.join(moteur, MODELE_SOCLE), eco)
        except (OSError, shutil.Error) as souci:
            return pose._replace(souci=f"{ECOSYSTEME} : {souci}")
    else:
        vieux = modele_plus_recent(moteur, eco)
        if vieux:
            return pose._replace(
                souci=(
                    f"« {vieux} » du modèle est plus récent que la copie de"
                    f" {ECOSYSTEME} : défaire d'abord, sinon la boucle éprouve"
                    " un plan que le dépôt ne porte plus"
                )
            )
    pose = pose._replace(ecosysteme=eco)

    # LE PLACEMENT QUE LE BANC AJOUTE, dans un fichier qu'il possède : le
    # modèle du moteur ne déclare aucun résolveur d'amorçage, et le socle saute
    # alors la tâche qui écrit `/etc/resolv.conf` — que la capture du gabarit a
    # vidé. Le premier `apt` échoue ensuite sur le cache, sans dire un mot du
    # nom qu'il n'a pas résolu.
    groupe = os.path.join(
        eco, "inventories", INVENTAIRE_BANC, "group_vars", "all"
    )
    try:
        os.makedirs(groupe, exist_ok=True)
    except OSError as souci:
        return pose._replace(souci=f"{INTRANTS_BANC} : {souci.strerror}")
    souci = ecrit_les_intrants(
        eco, resolveur, restauration=RESTAURATION_A_LA_NAISSANCE
    )
    if souci:
        return pose._replace(souci=souci)

    hotes = amorcage_du_plan(moteur, eco)
    if not hotes:
        return pose._replace(souci="le plan ne dérive aucun hôte d'amorçage")
    # L'AMORÇAGE D'ABORD, ET SON ORDRE EST CELUI DU MOTEUR : l'autorité de
    # certification passe avant ce qui s'enrôle auprès d'elle, et cette
    # précédence est déclarée dans le plan. Ce que le banc couvre EN PLUS vient
    # après, sans ordre propre — `active_les_hotes` ne fait que poser un état.
    # L'ANNUAIRE AVANT LA LECTURE DES APPLICATIONS : posé après, il n'y serait
    # pas, et le magasin de courriel se déploierait vers une machine qu'aucun
    # plan ne nomme — en passant au vert.
    for pose_service in SERVICES_POSES:
        souci = pose_service(eco, hotes[0])
        if souci:
            return pose._replace(souci=souci)
    souci = pose_erplibre(eco, hotes[0], erplibre)
    if souci:
        return pose._replace(souci=f"ERPLibre : {souci}")
    couverts = hotes_couverts(os.path.join(eco, "plan", "applications.yml"))
    if couverts is None:
        return pose._replace(
            souci="le registre des applications ne s'est pas lu"
        )
    hotes = tuple(hotes) + tuple(h for h in couverts if h not in hotes)
    for fichier, transforme in (
        ("nomenclature.yml", lambda t: pose_index(t, INDEX_ECOSYSTEME)),
        ("serveurs.yml", lambda t: active_les_hotes(t, hotes)),
    ):
        souci = _recrit(os.path.join(eco, "plan", fichier), transforme)
        if souci:
            return pose._replace(souci=souci)
    souci = souci_de_memoire(
        _lit_yaml(os.path.join(eco, "plan", "serveurs.yml")), memoire_mo
    )
    if souci:
        return pose._replace(souci=souci)

    liens = []
    for nom, cible in cibles_des_liens():
        chemin = os.path.join(moteur, nom)
        if lien_etat(chemin, cible) == A_POSER:
            try:
                os.symlink(cible, chemin)
            except OSError as souci:
                return pose._replace(
                    liens=tuple(liens),
                    souci=f"le lien « {nom} » : {souci.strerror or souci}",
                )
        liens.append(chemin)
    return pose._replace(liens=tuple(liens))


# L'outil qui chiffre, et le nom de la voûte que le banc scelle. Le moteur la
# cherche à côté d'`underlay.yml`, dans le dépôt de l'hébergeur.
OUTIL_VOUTE = "ansible-vault"
VOUTE_UNDERLAY = "underlay.vault.yml"

# La voûte du LOCATAIRE, dont le chemin n'est déclaré nulle part : un inventaire
# charge `group_vars/all/` pour tous ses hôtes sans qu'on le lui demande, et une
# voûte posée ailleurs se déchiffrerait sans que rien ne la lise.
VOUTE_LOCATAIRE = "vault.yml"


def chemin_voute_locataire(eco):
    """Le chemin de la voûte du locataire sous `eco`, ou « »."""
    if not (eco or "").strip():
        return ""
    return os.path.join(
        eco.strip(),
        "inventories",
        INVENTAIRE_BANC,
        "group_vars",
        "all",
        VOUTE_LOCATAIRE,
    )


def ssh_args_du_moteur(moteur):
    """Les `ssh_args` que l'ansible.cfg du moteur déclare, ou None.

    LUS CHEZ LUI, jamais recopiés ici. Ils portent sa restriction aux clés et
    sa persistance de connexion ; une copie dériverait de la sienne le jour où
    il la change, et le banc jouerait alors sous des options que le moteur
    n'utilise plus.
    """
    if not (moteur or "").strip():
        return None
    chemin = os.path.join(moteur, "ansible.cfg")
    try:
        with open(chemin, encoding="utf-8") as fh:
            lignes = fh.read().splitlines()
    except OSError:
        return None
    for ligne in lignes:
        nu = ligne.strip()
        if nu.startswith("ssh_args") and "=" in nu:
            return nu.split("=", 1)[1].strip() or None
    return None


def saut_ansible(moteur, terrain):
    """L'environnement qui fait joindre la flotte PAR le terrain. Ou None.

    LA FLOTTE VIT DERRIÈRE LE TERRAIN. Ses adresses sont celles du réseau
    interne que le banc a posé, et la station n'y route pas : un `ansible -m
    ping` lancé d'ici attend sa borne entière puis déclare la flotte
    injoignable, alors qu'elle répond et que le terrain la joint. Le saut rend
    l'authentification à ssh au lieu de l'ouvrir : rien n'est publié.

    FERMÉ PAR DÉFAUT. Sans terrain nommé, ou sans `ssh_args` lisible chez le
    moteur, rend None : poser le seul saut perdrait sa restriction aux clés, et
    un hôte qui demanderait un mot de passe ferait attendre la borne au lieu
    d'échouer tout de suite.
    """
    args = ssh_args_du_moteur(moteur)
    if not args or not (terrain or "").strip():
        return None
    return {"ANSIBLE_SSH_ARGS": f"{args} -o ProxyJump={terrain.strip()}"}


def env_ansible(moteur):
    """L'environnement d'un outil ansible, bâti par le module du dépôt.

    L'OUTIL DE VOÛTE NE VIT PAS DANS LE PATH ORDINAIRE. Il est posé dans le venv
    que todo tient pour le moteur, et l'environnement neuf de l'exécuteur en
    retire au contraire le venv d'ERPLibre. Sans ce montage, chiffrer échoue sur
    « commande introuvable » — un message qui envoie installer ansible sur une
    machine qui l'a déjà.
    """
    import sys

    if RACINE not in sys.path:
        sys.path.insert(0, RACINE)
    from script.setops import ansible_env

    return ansible_env.environnement(RACINE, moteur, runner_du_banc().base())


def argv_chiffrer(chemin, identite):
    """L'argv qui chiffre la voûte `chemin` sous `identite`, ou None.

    `-` EN SOURCE, et c'est tout l'intérêt : le clair arrive par l'entrée
    standard et ne touche jamais le disque. Chiffrer un fichier posé en clair
    laisserait le secret dans les blocs libérés et dans toute sauvegarde prise
    entre les deux gestes.

    `--output` ÉCRASE, et c'est voulu : la voûte du banc ne porte que le jeton du
    banc, et un second passage y remplace un jeton révoqué par le neuf. Ce n'est
    PAS le cas d'une voûte de production, où l'écrasement perd les autres
    secrets — d'où le fait que cette fonction nomme un chemin plutôt que d'en
    dériver un.

    `--vault-id étiquette@clé` : l'étiquette est inscrite dans l'en-tête du
    fichier, et c'est par elle que le moteur retrouve laquelle de ses clés
    l'ouvre. Chiffré sans elle, le fichier s'ouvre encore, mais le moteur essaie
    toutes ses clés et ne dit pas laquelle a servi.
    """
    if not (chemin or "").strip() or identite is None:
        return None
    if not (identite.etiquette or "").strip():
        return None
    if not (identite.cle or "").strip():
        return None
    return (
        OUTIL_VOUTE,
        "encrypt",
        "--vault-id",
        f"{identite.etiquette.strip()}@{identite.cle.strip()}",
        "--output",
        chemin.strip(),
        "-",
    )


def lire_jeton(terrain, elevation):
    """Crée l'utilisateur d'API et son jeton sur `terrain`, et rend son secret.

    C'EST LE SEUL MOMENT OÙ LE SECRET EXISTE : la grappe ne l'affiche qu'à la
    création du jeton, et ne le redonne jamais. Rendu à l'appelant, il ne va
    qu'à deux endroits — l'environnement d'un geste, ou l'outil qui le chiffre —
    et rien ne le journalise en chemin.

    Rend « » dès que quoi que ce soit échoue. Une chaîne vide REFUSE la suite
    plutôt que d'envoyer un secret tronqué, qui rendrait un 401 que rien
    n'explique.
    """
    fait = joue_sur(terrain, cmds_jeton(), elevation)
    return lit_jeton(fait.sortie) if fait.reussi else ""


def scelle(voute, identite, clair, secrets, moteur):
    """Chiffre `clair` dans `voute` sous `identite`. Rend le souci, ou « ».

    Le clair PASSE PAR L'ENTRÉE STANDARD de l'outil, jamais par un fichier ni
    par une ligne de commande — une ligne de commande se lit dans la table des
    processus de la machine, par n'importe quel compte.

    Le souci rendu est EXPURGÉ de `secrets` : la plainte d'un outil de
    chiffrement cite parfois ce qu'il a reçu, et ce qu'il a reçu est le clair.

    `moteur` sert à bâtir l'environnement de l'outil, qui ne vit pas dans le PATH
    ordinaire, et à lui donner son répertoire de travail.
    """
    if not (clair or "").strip():
        return "aucun clair à sceller"
    argv = argv_chiffrer(voute, identite)
    if argv is None:
        return "la voûte ou son identité manque"
    vu = runner_du_banc().jouer(
        argv,
        env=env_ansible(moteur),
        cwd=moteur or None,
        entree=clair,
        delai=120,
    )
    if vu.code == 0:
        return ""
    plainte = expurge_tous(vu.sortie, secrets).strip()[-200:]
    return f"{OUTIL_VOUTE} : {plainte}"


def scelle_jeton(voute, identite, secret, moteur):
    """Chiffre le jeton d'API dans `voute` sous `identite`. Le souci, ou « »."""
    if not (secret or "").strip():
        return "aucun secret à sceller"
    return scelle(voute, identite, texte_voute(secret), (secret,), moteur)


def scelle_les_secrets(voute, identite, secrets, moteur):
    """Chiffre les secrets du locataire dans `voute`. Le souci, ou « »."""
    if not secrets:
        return "aucun secret à sceller"
    clair = texte_voute_locataire(secrets)
    if not clair:
        return "un secret du locataire est vide"
    return scelle(voute, identite, clair, tuple(secrets.values()), moteur)


# L'ÉTAT DU GABARIT, vocabulaire CLOS. Une machine NAÎT en q35 ou ne le sera
# jamais proprement : convertir le chipset sous un système installé remplace son
# matériel virtuel, et chacune des pannes qui s'ensuivent ressemble à autre
# chose qu'à sa cause. Le banc le MESURE donc, et refuse plutôt que de cloner un
# gabarit qui le trahirait. Il ne le bâtit que sur demande et sur ABSENCE,
# jamais par-dessus une VM qui porte déjà son nom.
GABARIT_ABSENT = "absent"
GABARIT_PAS_MODELE = "pas_modele"
GABARIT_MATERIEL = "materiel"
GABARIT_CONFORME = "conforme"
ETATS_GABARIT = (
    GABARIT_ABSENT,
    GABARIT_PAS_MODELE,
    GABARIT_MATERIEL,
    GABARIT_CONFORME,
)

# CE QUE LA PROCÉDURE DU MOTEUR EXIGE DU MATÉRIEL VIRTUEL, et la vérifier est ce
# qu'elle appelle « le dernier moment où la correction est gratuite » : le gabarit
# lègue ces valeurs à chacun de ses clones.
#
# `q35` est PCIe là où le défaut est PCI : la topologie des bus décide des noms
# d'interfaces prédictibles, qui en dérivent, et des chemins de disques. Une VM
# clonée d'un gabarit au mauvais chipset démarre avec une configuration réseau qui
# désigne une interface inexistante.
MATERIEL_GABARIT = (("machine", "q35"), ("bios", "ovmf"))

# Où la procédure du moteur se lit, cité au refus : sans elle, « gabarit non
# conforme » laisse chercher quoi corriger.
PROCEDURE_GABARIT = "docs/exploitation/procedure-template-debian13-proxmox.md"


# Ce qu'un stockage doit savoir porter pour accueillir un clone : des IMAGES de
# disque. Un stockage à sauvegardes ou à modèles de conteneur ne l'accepte pas, et
# le clonage échoue alors sur un message qui parle du stockage sans dire pourquoi.
CONTENU_IMAGES = "images"


def cmds_noeuds():
    """La commande qui nomme les nœuds de la grappe."""
    return ["pvesh get /nodes --output-format json"]


def lit_noeuds(sortie):
    """Les nœuds EN LIGNE de la grappe, ou None.

    En ligne seulement : cloner sur un nœud éteint échoue après avoir attendu,
    et l'attente ressemble à un clonage lent.

    Fermé par défaut : ce qui n'est pas une liste d'objets nommés fait refuser
    toute la lecture. Une grappe sans nœud en ligne rend `()`.
    """
    lu = _json_liste(sortie)
    if lu is None:
        return None
    vus = []
    for entree in lu:
        if not isinstance(entree, dict):
            return None
        nom = entree.get("node")
        if not isinstance(nom, str) or not nom.strip():
            return None
        if (entree.get("status") or "") != "online":
            continue
        vus.append(nom.strip())
    return tuple(vus)


def lit_memoire_du_noeud(sortie, noeud):
    """La mémoire de `noeud` en Mio, telle que la grappe la déclare. Ou None.

    `maxmem` est ce que le nœud OFFRE à ses invités, en octets : c'est lui qui
    borne la flotte, pas la mémoire libre d'un instant. Fermé par défaut : un
    nœud absent, ou un `maxmem` qui n'est pas un entier positif, rend None.
    """
    lu = _json_liste(sortie)
    if lu is None or not (noeud or "").strip():
        return None
    for entree in lu:
        if isinstance(entree, dict) and entree.get("node") == noeud.strip():
            octets = entree.get("maxmem")
            if isinstance(octets, int) and octets > 0:
                return octets // (1024 * 1024)
            return None
    return None


def cmds_stockages():
    """La commande qui dit ce que chaque stockage de la grappe accepte."""
    return ["pvesh get /storage --output-format json"]


def lit_stockages(sortie):
    """Les stockages qui acceptent des IMAGES de disque, ou None.

    Le contenu accepté est déclaré par le stockage lui-même : le deviner de son
    nom se tromperait sur toute grappe qui nomme ses stockages autrement que la
    nôtre.

    Fermé par défaut, et un stockage sans contenu déclaré NE COMPTE PAS : ce
    n'est pas « il accepte tout », c'est « on ne sait pas », et on ne pose pas
    une VM sur un stockage dont on ne sait rien.
    """
    lu = _json_liste(sortie)
    if lu is None:
        return None
    vus = []
    for entree in lu:
        if not isinstance(entree, dict):
            return None
        nom = entree.get("storage")
        if not isinstance(nom, str) or not nom.strip():
            return None
        contenu = entree.get("content")
        if not isinstance(contenu, str):
            continue
        if CONTENU_IMAGES in [c.strip() for c in contenu.split(",")]:
            vus.append(nom.strip())
    return tuple(vus)


def _json_liste(sortie):
    """La liste JSON que `sortie` porte, ou None. Fermé par défaut.

    Partagé par les lecteurs de la grappe : ils reçoivent tous une liste
    d'objets, et tous doivent refuser la même chose — une plainte de l'outil,
    une réponse tronquée, un objet là où une liste est attendue.
    """
    texte = sortie or ""
    debut = texte.find("[")
    if debut < 0:
        return None
    try:
        lu, _fin = json.JSONDecoder().raw_decode(texte[debut:])
    except ValueError:
        return None
    return lu if isinstance(lu, list) else None


# Ce que la sonde de sortie imprime : l'interface qui porte la route par défaut,
# puis son adresse. Deux faits sur deux lignes d'une SEULE commande, l'exécuteur
# ne rendant que la sortie de la dernière.
SONDE_SORTIE = (
    "s=$(ip -o -4 route show default | awk '{for(i=1;i<NF;i++)"
    'if($i=="dev")print $(i+1)}\' | head -1); '
    "printf 'sortie=%s\\n' \"$s\"; "
    'ip -o -4 addr show dev "$s" 2>/dev/null'
    " | awk '{print \"adresse=\" $4}' | head -1"
)


def cmds_sortie():
    """La commande qui dit par où le terrain sort, et sous quelle adresse."""
    return [SONDE_SORTIE]


def lit_sortie(sortie):
    """(interface de sortie, adresse sans préfixe), ou None.

    L'INTERFACE EST CELLE DE LA ROUTE PAR DÉFAUT, pas un nom deviné. C'est elle
    que le masquage du pont doit viser : viser la mauvaise laisse les VM se
    parler entre elles sans jamais sortir, et le symptôme — « apt ne répond
    pas » — n'envoie pas regarder une règle de traduction d'adresses.

    L'ADRESSE EST CELLE PAR LAQUELLE ON JOINT L'API de la grappe. Fermé par
    défaut : les deux lignes sont exigées, une interface sans adresse ne
    permettant pas de joindre son hyperviseur.
    """
    interface, adresse = "", ""
    for ligne in (sortie or "").splitlines():
        nu = ligne.strip()
        if nu.startswith("sortie="):
            interface = nu[7:].strip()
        elif nu.startswith("adresse="):
            adresse = nu[8:].strip().split("/")[0]
    if not interface or not adresse:
        return None
    return (interface, adresse)


def vmid_lisible(vmid):
    """`vmid` en entier positif, ou 0. Ne lève jamais.

    UN VMID VIENT DE L'EMPREINTE, donc d'un fichier qu'un éditeur ouvre : le
    convertir sans filet ferait LEVER sur le chemin de la défaite, et une
    exception y remplace le verdict par une trace.
    """
    try:
        lu = int(vmid)
    except (TypeError, ValueError):
        return 0
    return lu if lu > 0 else 0


def cmds_config_vm(vmid):
    """La commande qui rend la configuration d'une VM. Vide si le VMID n'en est
    pas un : on n'interroge pas la grappe sur un numéro qu'on n'a pas lu."""
    lu = vmid_lisible(vmid)
    return [f"qm config {lu}"] if lu else []


def lit_gabarit(sortie, nom=GABARIT):
    """Le VMID de la VM nommée `nom`, 0 si aucune, ou None si on n'a pas lu.

    APPARIEMENT STRICT SUR LE NOM, comme l'effacement : c'est par le nom que le
    clonage du moteur cherche sa source, et « un nom qui ne correspond pas se
    solde par un clonage qui ne trouve rien ». Un nom qui CONTIENT le nôtre n'est
    pas le nôtre.

    Deux VM du même nom rendent None : le clonage ne saurait pas laquelle prendre,
    et choisir pour lui serait deviner.

    UNE ENTRÉE SANS NOM EST UN DOUTE, PAS UNE ABSENCE. La grappe tient le nom
    d'une VM des relevés de son démon d'état : tant qu'il n'a pas parlé — un
    nœud qui redémarre, un stockage qui ne répond plus —, la VM est listée
    sans nom. La lire « pas la nôtre » ferait conclure à un gabarit absent, et
    `--batir-gabarit` en bâtirait un second du même nom.
    """
    texte = sortie or ""
    debut = texte.find("[")
    if debut < 0:
        return None
    try:
        lu, _fin = json.JSONDecoder().raw_decode(texte[debut:])
    except ValueError:
        return None
    if not isinstance(lu, list):
        return None
    attendu = (nom or "").strip()
    if not attendu:
        return None
    trouves = []
    for entree in lu:
        if not isinstance(entree, dict):
            return None
        nom_vu = entree.get("name")
        if not isinstance(nom_vu, str) or not nom_vu.strip():
            return None
        if nom_vu.strip() != attendu:
            continue
        vmid = entree.get("vmid")
        if isinstance(vmid, bool) or not isinstance(vmid, int) or vmid < 1:
            return None
        trouves.append(vmid)
    if len(trouves) > 1:
        return None
    return trouves[0] if trouves else 0


def lit_conformite_gabarit(sortie):
    """L'état du gabarit d'après sa configuration. Ou None si elle ne se lit pas.

    FERMÉ PAR DÉFAUT SUR CHAQUE CLÉ : une clé ABSENTE vaut non conforme, et ce
    n'est pas un excès de prudence — `qm config` n'imprime que ce qui diffère du
    défaut, et ces défauts sont justement le chipset PCI et le micrologiciel
    d'amorçage hérité que la procédure refuse. Une absence dit donc « c'est le
    défaut », pas « on ne sait pas ».

    `template` distingue une VM VIVANTE d'un modèle. Cloner une VM vivante n'est
    pas la même opération, et le moteur suppose un modèle.
    """
    texte = sortie or ""
    if not texte.strip():
        return None
    lu = {}
    for ligne in texte.splitlines():
        if ":" not in ligne or ligne.startswith((" ", "\t")):
            continue
        cle, valeur = ligne.split(":", 1)
        lu[cle.strip()] = valeur.strip()
    if not lu:
        return None
    if lu.get("template") != "1":
        return GABARIT_PAS_MODELE
    for cle, attendu in MATERIEL_GABARIT:
        if lu.get(cle) != attendu:
            return GABARIT_MATERIEL
    return GABARIT_CONFORME


def dit_gabarit(etat, nom=GABARIT):
    """Ce que l'écran dit d'un gabarit non conforme, ou « » s'il l'est.

    LE REFUS CITE LA PROCÉDURE. « Gabarit non conforme » laisse chercher quoi
    corriger, et un gabarit présent ne se corrige pas par le banc : l'écran
    doit dire où sa fabrication est décrite.
    """
    if etat == GABARIT_CONFORME:
        return ""
    attendu = ", ".join(f"{c} : {v}" for c, v in MATERIEL_GABARIT)
    raisons = {
        GABARIT_ABSENT: (
            f"aucune VM nommée « {nom} » sur la grappe ; --batir-gabarit"
            " le bâtit sans écran"
        ),
        GABARIT_PAS_MODELE: (
            f"« {nom} » existe mais n'est pas un modèle : le convertir"
        ),
        GABARIT_MATERIEL: (
            f"« {nom} » n'a pas le matériel voulu ({attendu}) ; il ne se"
            " corrige PAS après coup, il se réinstalle"
        ),
    }
    return (
        raisons.get(etat, f"état du gabarit illisible : {etat!r}")
        + f" — voir {PROCEDURE_GABARIT} chez le moteur"
    )


# Où le nœud reçoit les pièces de la fabrication : l'installateur, l'initrd
# porteur du preseed, la clé, le journal série. Retiré une fois le gabarit
# converti — l'initrd porte le hachage du mot de passe root.
DOSSIER_GABARIT = "/var/lib/vz/setops-banc-gabarit"

# Le compte que Cloud-Init donne au gabarit, et dont chaque clone hérite : le
# moteur ne pose aucune clé au clonage, il entre dans sa flotte par celui-ci.
UTILISATEUR_GABARIT = "ansible"

# La version de Debian que la procédure du moteur décrit.
CODE_DEBIAN_GABARIT = "trixie"

# Bornes de la fabrication, en secondes. L'installation sans écran dure une
# dizaine de minutes sur un hyperviseur imbriqué ; une borne existe pour
# qu'une installation figée rende la main, pas pour hâter le geste.
BORNE_INSTALLATION = 90 * 60
BORNE_AGENT = 20 * 60
BORNE_PREMIER_DEMARRAGE = 30 * 60
PAUSE_SONDE = 20

# Le nettoyage du moteur, la seule de ses trois cibles de gabarit qui ne
# dépende pas du plan du site. Son hôte s'ajoute au moment de jouer.
ETAPE_NETTOYAGE = Etape("nettoyer-modele", (), "~2 min", True, True)


def fabrique():
    """Le module qui compose les commandes du gabarit, chargé à l'appel."""
    import sys

    chemin = os.path.join(RACINE, "long_test")
    if chemin not in sys.path:
        sys.path.insert(0, chemin)
    import setops_gabarit

    return setops_gabarit


def attend(sonde, borne, pause=PAUSE_SONDE, dormir=None, horloge=None):
    """Rejoue `sonde` jusqu'à ce qu'elle rende vrai ou que `borne` secondes
    passent. Rend son dernier verdict.

    La sonde est jouée UNE FOIS DE PLUS à l'échéance : une machine qui
    répond juste à la borne répond, et la refuser ferait jeter une heure
    d'installation sur une seconde. `dormir` et `horloge` s'injectent, pour
    qu'une épreuve n'attende pas.
    """
    import time

    dormir = dormir or time.sleep
    horloge = horloge or time.monotonic
    fin = horloge() + borne
    while True:
        vu = sonde()
        if vu or horloge() >= fin:
            return vu
        dormir(pause)


def hache(secret):
    """Le hachage crypt(3) de `secret`, ou « ».

    LE SECRET PASSE PAR L'ENTRÉE STANDARD : sur la ligne de commande, il se
    lirait dans la table des processus.
    """
    vu = runner_du_banc().jouer(
        fabrique().ARGV_HACHAGE, entree=secret, fusionner=False, delai=60
    )
    return (vu.sortie or "").strip() if vu.code == 0 else ""


def cle_du_gabarit():
    """La clé publique de l'exploitant, sur une ligne, ou « ».

    C'est celle par laquelle le moteur entrera dans chaque clone. Ce qui n'a
    pas la forme d'une clé PUBLIQUE est refusé, et rien n'est déposé.
    """
    import sys

    chemin = os.path.join(RACINE, "long_test")
    if chemin not in sys.path:
        sys.path.insert(0, chemin)
    import descente

    fichier = descente.cle_publique()
    try:
        with open(fichier, encoding="utf-8") as lu:
            cle = lu.read().strip()
    except (OSError, TypeError, ValueError):
        return ""
    return cle if fabrique().FORME_CLE_PUBLIQUE.match(cle) else ""


def autorite_du_cache():
    """L'autorité du cache de téléchargement que la station porte, ou « ».

    Lue là où le service du cache l'écrit, comme le fait le labo pour ses
    propres machines : sans cache sur la station, rien n'est déposé.
    """
    import sys

    chemin = os.path.join(RACINE, "long_test")
    if chemin not in sys.path:
        sys.path.insert(0, chemin)
    import descente

    try:
        with open(descente.CACHE_CA, encoding="utf-8") as lu:
            return lu.read()
    except OSError:
        return ""


def dans_l_invite(terrain, elevation, vmid, commande, borne=60):
    """Joue `commande` dans le gabarit, par l'agent. Rend (code, sortie), ou
    None si l'agent n'a pas rendu de verdict lisible."""
    G = fabrique()
    cmd = G.cmd_dans_l_invite(vmid, commande, borne)
    if not cmd:
        return None
    fait = joue_sur(terrain, [cmd], elevation, delai=borne + 120)
    return G.lit_invite(fait.sortie) if fait.reussi else None


def retire_l_ebauche(terrain, elevation, vmid):
    """Retire la VM d'une fabrication manquée. Rend ce qui en a été dit.

    LE NOM EST VÉRIFIÉ D'ABORD, ET UN MODÈLE N'EST JAMAIS RETIRÉ : le VMID a
    été choisi libre, mais une grappe partagée a pu le donner à un autre
    entre-temps. Une VM introuvable n'a rien à retirer — `qm create` a pu
    échouer avant de rien créer.
    """
    config = joue_sur(terrain, cmds_config_vm(vmid), elevation)
    if not config.reussi:
        # « ABSENTE » SEULEMENT QUAND LA GRAPPE LE DIT : une panne de ssh
        # n'est pas une absence, et la taire laisserait l'ébauche refuser le
        # lancement suivant sans que l'écran l'ait annoncée.
        if "does not exist" in (config.sortie or ""):
            return f"aucune VM {vmid} à retirer"
        return (
            f"l'ébauche {vmid} n'a pas pu être vérifiée ; si elle existe,"
            f" elle fera refuser le prochain lancement : qm destroy {vmid}"
        )
    if not effacable(GABARIT, lit_nom_vm(config.sortie)):
        return f"VM {vmid} laissée : elle ne porte pas le nom du gabarit"
    if any(
        ligne.split(":", 1)[1].strip() == "1"
        for ligne in config.sortie.splitlines()
        if ligne.startswith("template:")
    ):
        return f"VM {vmid} laissée : c'est un modèle"
    fait = joue_sur(terrain, cmds_effacer_vm(vmid, GABARIT), elevation)
    if not fait.reussi:
        return (
            f"l'ébauche {vmid} n'a pas pu être retirée ; elle fera refuser"
            f" le prochain lancement : qm destroy {vmid}"
        )
    return f"ébauche {vmid} retirée"


def gabarit_a_batir(etat, demande):
    """Le banc doit-il bâtir le gabarit ?

    SUR DEMANDE ET SUR ABSENCE SEULEMENT. Un gabarit présent mais non
    conforme ne se corrige pas, il se réinstalle — et le remplacer
    détruirait une VM que l'exploitant a peut-être bâtie lui-même. Un état
    non lu ne vaut pas absence : bâtir sur un doute créerait un second
    gabarit du même nom, et le clonage ne saurait plus lequel prendre.
    """
    return bool(demande) and etat == GABARIT_ABSENT


def batit_le_gabarit(moteur, mesures, dire=print):
    """Bâtit le gabarit doré sur le terrain, sans écran. Rend le souci, ou « ».

    APPELÉ SUR UN GABARIT ABSENT SEULEMENT, et l'appelant le RE-MESURE
    ensuite : ce qui a été bâti est jugé par le même lecteur que ce qu'aurait
    bâti l'exploitant, jamais sur la parole de la fabrication.

    LE BANC NE JOUE NI `preparer-modele` NI `verifier-modele` du moteur. Le
    premier exige un serveur d'artefacts et un résolveur au plan du site, que
    le site du banc ne déclare pas, et le second juge ce que le premier a
    posé. Le banc constate à leur place ce que la procédure fait vérifier
    avant la remise — racine, échange, EFI, paquets du relais, matériel —
    puis joue le nettoyage du moteur.

    UNE FABRICATION MANQUÉE RETIRE SON ÉBAUCHE : une VM du nom du gabarit qui
    n'est pas un modèle ferait refuser chaque lancement suivant.
    """
    G = fabrique()
    terrain, elevation = mesures.terrain, mesures.elevation
    reseau = G.reseau_de_fabrique(CIDR_PONT_BANC)
    if not reseau:
        return f"{CIDR_PONT_BANC} ne laisse aucune adresse au gabarit"
    cle = cle_du_gabarit()
    if not cle:
        return (
            "aucune clé publique ssh lisible dans ~/.ssh : le moteur"
            " n'entrerait dans aucun clone"
        )
    vus = joue_sur(terrain, cmds_vmids(), elevation)
    vmid = gabarit_libre(lit_vmids(vus.sortie) if vus.reussi else None)
    if not vmid:
        return (
            f"aucun VMID libre de {VMID_GABARIT_DEPART} à"
            f" {VMID_GABARIT_FIN - 1}, ou la grappe n'a pas répondu"
        )
    try:
        souci = installe_le_gabarit(moteur, mesures, vmid, reseau, cle, dire)
    except BaseException:
        # UNE INTERRUPTION — une frappe, un signal — LAISSERAIT L'ÉBAUCHE : une
        # VM du nom du gabarit qui n'en est pas un, qui ferait refuser chaque
        # lancement suivant. Elle est retirée, puis l'interruption suit son
        # cours.
        dire(f"    {retire_l_ebauche(terrain, elevation, vmid)}")
        # Verdict ignoré : l'interruption l'emporte, et rien ne la retient.
        joue_sur(terrain, G.cmds_menage(DOSSIER_GABARIT), elevation)
        raise
    if souci:
        souci = f"{souci} — {retire_l_ebauche(terrain, elevation, vmid)}"
    # LE MÉNAGE SUIT LA RÉUSSITE COMME L'ÉCHEC : l'initrd porte le hachage
    # root. Il ne fait pas échouer la fabrication — ce qui reste n'est
    # lisible que par root, et la plainte le dit.
    menage = joue_sur(terrain, G.cmds_menage(DOSSIER_GABARIT), elevation)
    if not menage.reussi:
        dire(f"    ⚠ {DOSSIER_GABARIT} n'a pas été retiré du nœud")
    return souci


def installe_le_gabarit(moteur, mesures, vmid, reseau, cle, dire=print):
    """Les gestes de la fabrication, du dépôt de l'installateur à la
    conversion. Rend le souci, ou « ». `batit_le_gabarit` décide du reste."""
    G = fabrique()
    terrain, elevation = mesures.terrain, mesures.elevation
    adresse, prefixe, passerelle, masque = reseau
    hachage = hache(forge_opaque())
    texte = G.preseed(
        GABARIT, adresse, passerelle, mesures.resolveur, hachage, masque=masque
    )
    if not texte:
        return (
            "le preseed ne se compose pas : hachage, adresse ou résolveur"
            " manquant"
        )
    noyau, _initrd, porteur, journal = G.chemins_installateur(DOSSIER_GABARIT)

    dire(
        f"    installateur {CODE_DEBIAN_GABARIT} déposé, preseed dans l'initrd"
    )
    fait = joue_sur(
        terrain,
        G.cmds_preparer_installateur(
            DOSSIER_GABARIT, G.urls_installateur(CODE_DEBIAN_GABARIT), texte
        ),
        elevation,
    )
    if not fait.reussi:
        return f"installateur non déposé : {fait.sortie.strip()[-300:]}"

    dire(f"    VM {vmid} sur {mesures.stockage}, installation sans écran")
    argv = G.argv_creation(vmid, GABARIT, mesures.stockage, mesures.pont)
    amorce = G.cmds_amorcer(
        vmid, argv, G.args_amorce(noyau, porteur, journal=journal)
    )
    fait = joue_sur(terrain, amorce, elevation)
    if not fait.reussi:
        return f"VM {vmid} non amorcée : {fait.sortie.strip()[-300:]}"

    def eteinte():
        vu = joue_sur(terrain, [G.cmd_statut(vmid)], elevation, delai=60)
        return vu.reussi and G.lit_statut(vu.sortie) == "stopped"

    if not attend(eteinte, BORNE_INSTALLATION):
        fin = joue_sur(
            terrain, [f"tail -c 1500 {shlex.quote(journal)}"], elevation
        )
        return (
            f"l'installateur ne s'est pas éteint en"
            f" {BORNE_INSTALLATION // 60} min ; fin du journal série :"
            f" {fin.sortie.strip()[-600:]}"
        )

    dire("    installé ; identité Cloud-Init, premier démarrage")
    apres = G.cmds_apres_installation(vmid, mesures.stockage)
    identite = G.cmds_identite(
        vmid,
        UTILISATEUR_GABARIT,
        cle,
        DOSSIER_GABARIT,
        adresse,
        prefixe,
        passerelle,
        mesures.resolveur,
    )
    if not apres or not identite:
        return "l'identité Cloud-Init ne se compose pas"
    fait = joue_sur(terrain, apres + identite, elevation)
    if not fait.reussi:
        return f"identité non posée : {fait.sortie.strip()[-300:]}"

    def agent():
        return joue_sur(
            terrain, [G.cmd_agent(vmid)], elevation, delai=60
        ).reussi

    if not attend(agent, BORNE_AGENT):
        return f"l'agent invité ne répond pas en {BORNE_AGENT // 60} min"

    for argv in G.cmds_dans_le_gabarit(vmid):
        lu = G.lit_invite(
            joue_sur(terrain, [shlex.join(argv)], elevation).sortie
        )
        if lu is None or lu[0] != 0:
            return (
                f"le réseau du gabarit n'a pas été délégué à Cloud-Init : {lu}"
            )

    # LE CACHE DU LABO INTERCEPTE TOUT CE QUI SORT, la flotte comprise : elle
    # sort par le terrain. Son autorité, quand la station en porte une, entre
    # dans le gabarit, et chaque clone lui fait confiance.
    pem = autorite_du_cache()
    if pem:
        lu = dans_l_invite(
            terrain, elevation, vmid, G.commande_autorite(pem), 120
        )
        if lu is None or lu[0] != 0:
            return (
                f"l'autorité du cache n'est pas entrée dans le gabarit : {lu}"
            )

    dire("    attente de la fin du premier démarrage (Cloud-Init, apt)")
    lu = dans_l_invite(
        terrain,
        elevation,
        vmid,
        G.ATTENTE_PREMIER_DEMARRAGE,
        BORNE_PREMIER_DEMARRAGE,
    )
    if lu is None or lu[0] != 0:
        return f"le premier démarrage ne s'est pas tu : {lu}"

    lu = dans_l_invite(terrain, elevation, vmid, G.CONSTATS_SYSTEME)
    ecarts = G.ecarts_systeme(lu[1]) if lu and lu[0] == 0 else None
    if ecarts is None:
        return f"le système posé ne s'est pas décrit : {lu}"
    if ecarts:
        return "le système posé s'écarte de la procédure : " + "; ".join(
            ecarts
        )

    dire("    nettoyage du moteur")
    saut = saut_ansible(moteur, terrain)
    if saut is None:
        return (
            "aucun saut vers le gabarit : le moteur ne déclare pas ses"
            " options ssh"
        )
    souci = joue_une_etape(
        moteur,
        dict(env_ansible(moteur), **saut),
        ETAPE_NETTOYAGE._replace(variables=(("MODELE_HOTE", adresse),)),
        passe="gabarit",
        dire=dire,
    )
    if souci:
        return souci

    config = joue_sur(terrain, cmds_config_vm(vmid), elevation)
    ecarts = G.ecarts_materiel(config.sortie) if config.reussi else None
    if ecarts is None:
        return f"la configuration de la VM {vmid} ne s'est pas lue"
    if ecarts:
        return "le matériel s'écarte de la procédure : " + "; ".join(ecarts)

    dire("    extinction propre, conversion en modèle")
    fait = joue_sur(terrain, G.cmds_conversion(vmid), elevation)
    if not fait.reussi:
        return f"conversion refusée : {fait.sortie.strip()[-300:]}"
    return ""


def cmds_effacer_vm(vmid, nom):
    """Les commandes qui effacent une VM du banc, le nom VÉRIFIÉ d'abord.

    L'appelant confronte le nom avec `effacable` avant de jouer la suite : ces
    commandes ne protègent rien par elles-mêmes, elles supposent le constat
    fait.
    """
    lu = vmid_lisible(vmid)
    if not lu:
        return []
    return [
        f"qm stop {lu} --skiplock 1 || true",
        f"qm destroy {lu} --purge 1",
    ]


def effacable(nom_attendu, nom_vu):
    """Le VMID porte-t-il encore le nom que l'empreinte lui donne ?

    Appariement STRICT, comme celui du labo : un VMID réattribué porte un autre
    nom, et l'effacer détruirait le travail de quelqu'un d'autre. Une lecture
    vide REFUSE au lieu de conclure.
    """
    attendu = (nom_attendu or "").strip()
    return bool(attendu) and (nom_vu or "").strip() == attendu


def a_defaire(empreinte):
    """Ce que le banc a posé, dans l'ordre INVERSE de la pose.

    Les VM d'abord, le pont et l'utilisateur d'API en dernier. Défaire le
    pont avant les VM leur retirerait leur réseau sans les effacer.
    LES LIENS PARTENT AVANT LES DÉPÔTS. Tant qu'ils sont montés, les gestes du
    moteur agissent ; le dépôt retiré sous un lien qui tient, le moteur nomme un
    inventaire qui n'existe plus et refuse en parlant d'une instance absente au
    lieu d'une instance démontée. Démonter d'abord rend l'état lisible.

    L'écosystème part ensuite : son plan nomme les VM, et le rasage s'y appuie.
    L'UNDERLAY PART APRÈS LUI, et c'est lui qui borne tout l'ordre : raser le
    locataire passe par la grappe, la grappe se joint par le jeton, et le jeton
    vit dans la voûte de l'underlay. Le défaire plus tôt retirerait au banc le
    moyen de défaire le reste.

    LES CLÉS PARTENT EN DERNIER, pour la même raison poussée d'un cran : la clé
    ouvre la voûte qui porte le jeton. Elle survit donc à tout ce qui passe par
    la grappe, et ne s'efface qu'une fois qu'il n'y a plus rien à joindre.
    """
    if empreinte is None or not nous(empreinte):
        return ()
    terrain = empreinte.terrain
    gestes = [
        Geste(terrain, VM, str(vmid), nom)
        for vmid, nom in reversed(empreinte.vms or ())
    ]
    # LES INTERFACES DE VLAN AVANT LEUR PONT. Retirer le pont d'abord laisse
    # des strophes qui nomment un parent disparu, et le montage des interfaces
    # s'en plaint à chaque démarrage de l'hôte sans que rien ne dise d'où elles
    # viennent.
    gestes += [
        Geste(terrain, SVI, f"{empreinte.pont}.{vlan}", str(vlan))
        for vlan in reversed(empreinte.zones or ())
        if empreinte.pont
    ]
    if empreinte.pont:
        gestes.append(Geste(terrain, PONT, empreinte.pont, empreinte.pont))
    gestes.append(
        Geste(terrain, API, empreinte.utilisateur, empreinte.utilisateur)
    )
    gestes += [
        Geste(terrain, LIEN, chemin, os.path.basename(chemin))
        for chemin in empreinte.liens or ()
    ]
    gestes.append(
        Geste(terrain, ECO, empreinte.ecosysteme, empreinte.ecosysteme)
    )
    gestes.append(
        Geste(terrain, UNDERLAY, empreinte.underlay, empreinte.underlay)
    )
    gestes += [
        Geste(terrain, CLE, chemin, os.path.basename(chemin))
        for chemin in empreinte.cles or ()
    ]
    return tuple(gestes)


def nous(empreinte):
    """Cette empreinte est-elle celle du BANC ?

    Rien ne rattachait au banc les noms qu'elle porte : `lit_empreinte` valide
    des FORMES — un entier au-dessus de zéro, un nom non vide — jamais une
    appartenance. Une empreinte nommant un écosystème de production passait, et
    ses VM s'effaçaient dès que leur nom concordait.

    L'écosystème, l'utilisateur d'API et le terrain doivent être ceux que ce
    module NOMME. C'est la même idée que le `cree` du labo : « le seul champ qui
    dise que la machine est à NOUS ».
    """
    if empreinte is None:
        return False
    return (
        empreinte.ecosysteme == ECOSYSTEME
        and empreinte.underlay == UNDERLAY_BANC
        and empreinte.utilisateur == UTILISATEUR_API
        and bool(empreinte.terrain)
    )


def cle_du_banc(chemin):
    """Ce chemin de clé est-il celui d'une voûte du BANC ?

    `--detruire` EFFACE CE QUE L'EMPREINTE NOMME, et l'empreinte est un fichier
    JSON qu'un éditeur ouvre. Sans cette épreuve, y écrire le chemin de la clé
    de voûte d'une production suffirait à la faire effacer — la clé sans
    laquelle plus rien ne s'y déchiffre, et qu'aucune sauvegarde de dépôt ne
    contient puisqu'elle vit exprès dehors.

    Le moteur nomme une clé d'après son dépôt, en minuscules. Seuls les deux
    dépôts du banc y répondent. L'épreuve porte sur le NOM DE BASE : elle dit
    « ce n'est pas une clé du banc », pas « ce chemin est sûr ».
    """
    attendus = {
        f"setops-vault-{nom.lower()}" for nom in (ECOSYSTEME, UNDERLAY_BANC)
    }
    return os.path.basename((chemin or "").rstrip(os.sep)) in attendus


def lien_du_banc(chemin):
    """Ce chemin de lien est-il l'un des deux que le banc monte ?

    Même raison que pour les clés, et même portée : le NOM DE BASE doit être
    l'un des deux que le moteur lit. Ce que le verbe y ajoute est de n'effacer
    qu'un LIEN — jamais un dossier, jamais un fichier ordinaire.
    """
    return os.path.basename((chemin or "").rstrip(os.sep)) in LIENS


def lit_empreinte(texte):
    """L'`Empreinte` que porte `texte`, ou None.

    Fermée par défaut : un VMID qui n'est pas un entier au-dessus de zéro, ou
    une VM sans nom, font refuser TOUTE l'empreinte. Une empreinte partielle
    ferait effacer ce qu'elle nomme en laissant le reste, et le reste est
    justement ce qu'on ne saurait plus retrouver.
    """
    try:
        lu = json.loads(texte or "")
    except (ValueError, TypeError):
        return None
    if not isinstance(lu, dict):
        return None
    vms = []
    brutes = lu.get("vms")
    if brutes is not None and not isinstance(brutes, list):
        return None
    for brute in brutes or ():
        if not isinstance(brute, (list, tuple)) or len(brute) != 2:
            return None
        vmid, nom = brute
        if isinstance(vmid, bool) or not isinstance(vmid, int) or vmid < 1:
            return None
        if not isinstance(nom, str) or not nom.strip():
            return None
        if any(vmid == deja for deja, _n in vms):
            # DEUX VM SUR UN VMID N'ONT PAS DE MAÎTRE, comme deux pools sur un
            # VMID dans le devis. L'appelant confronte le nom geste par geste :
            # le premier refuserait, le second concorderait, et la destruction
            # partirait sur un enregistrement qui se contredit.
            return None
        vms.append((vmid, nom.strip()))
    zones = []
    etiquettes = lu.get("zones")
    if etiquettes is not None and not isinstance(etiquettes, list):
        return None
    for brute in etiquettes or ():
        # Une étiquette hors de la plage 802.1Q ne nomme aucune interface : le
        # geste de défaite porterait alors sur un nom qui n'existe pas, et
        # l'écran annoncerait un retrait qui n'a pas eu lieu.
        if isinstance(brute, bool) or not isinstance(brute, int):
            return None
        if not 2 <= brute <= 4094 or brute in zones:
            return None
        zones.append(brute)
    chemins = {}
    for cle, appartient in (("liens", lien_du_banc), ("cles", cle_du_banc)):
        brutes = lu.get(cle)
        if brutes is not None and not isinstance(brutes, list):
            return None
        vues = []
        for brute in brutes or ():
            # UN CHEMIN QUI N'EST PAS AU BANC FAIT REFUSER TOUTE L'EMPREINTE, et
            # non seulement lui : une empreinte à qui l'on a ajouté une ligne
            # n'est plus celle que le banc a écrite, et ce qu'elle nomme
            # d'ailleurs ne se vérifie pas.
            if not isinstance(brute, str) or not appartient(brute):
                return None
            vues.append(brute)
        chemins[cle] = tuple(vues)
    return Empreinte(
        terrain=str(lu.get("terrain") or ""),
        ecosysteme=str(lu.get("ecosysteme") or ""),
        underlay=str(lu.get("underlay") or ""),
        pont=str(lu.get("pont") or ""),
        utilisateur=str(lu.get("utilisateur") or ""),
        vms=tuple(vms),
        liens=chemins["liens"],
        cles=chemins["cles"],
        zones=tuple(zones),
    )


def ecrit_empreinte(empreinte) -> str:
    """L'empreinte en JSON, telle qu'elle se relit.

    Rendue comme TEXTE et non écrite ici : le fichier se pose par l'appelant,
    qui sait où, et l'épreuve relit ce texte sans toucher au disque.
    """
    return json.dumps(
        {
            "terrain": empreinte.terrain,
            "ecosysteme": empreinte.ecosysteme,
            "underlay": empreinte.underlay,
            "pont": empreinte.pont,
            "utilisateur": empreinte.utilisateur,
            "vms": [list(v) for v in empreinte.vms],
            "liens": list(empreinte.liens),
            "cles": list(empreinte.cles),
            "zones": list(empreinte.zones),
        },
        sort_keys=True,
    )


def mesure_le_terrain(moteur, terrain):
    """Relève tout ce que les préalables jugent, sans rien poser. Ne lève jamais.

    AUCUNE ÉCRITURE ICI. Chaque commande jouée est une lecture : l'élévation, la
    configuration réseau, les VMID de la grappe, la configuration du gabarit. Un
    banc qui poserait en mesurant ne pourrait plus refuser sans avoir déjà sali
    le terrain.

    L'élévation se mesure EN PREMIER, parce que toutes les autres en dépendent :
    lues sans droits, elles rendraient « commande introuvable » et le banc
    conclurait à un terrain vierge.
    """
    elevation = elevation_du_terrain(terrain)
    liens = tuple(
        lien_etat(os.path.join(moteur, nom), cible)
        for nom, cible in cibles_des_liens()
    )
    vide = Mesures(
        terrain or "", elevation, liens, None, "", 0, None, interfaces=None
    )
    if elevation not in (TEL_QUEL, ELEVE):
        return vide

    interfaces = joue_sur(terrain, ["cat /etc/network/interfaces"], elevation)
    pont = (
        pont_du_banc(interfaces.sortie, pont_deja_nomme())
        if interfaces.reussi
        else ""
    )

    noeuds = joue_sur(terrain, cmds_noeuds(), elevation)
    lus = lit_noeuds(noeuds.sortie) if noeuds.reussi else None

    stockages = joue_sur(terrain, cmds_stockages(), elevation)
    portants = lit_stockages(stockages.sortie) if stockages.reussi else None

    dehors = joue_sur(terrain, cmds_sortie(), elevation)
    dedans = lit_sortie(dehors.sortie) if dehors.reussi else None

    nommeur = joue_sur(terrain, cmds_resolveur(), elevation)
    resolveur = lit_resolveur(nommeur.sortie) if nommeur.reussi else ""

    return vide._replace(
        index_libre=index_libre(instances_freres(moteur), INDEX_ECOSYSTEME),
        pont=pont,
        interfaces=interfaces.sortie if interfaces.reussi else None,
        # LE PREMIER, et le banc n'en CHOISIT pas : une grappe de banc n'a qu'un
        # nœud et qu'un stockage à images. Sur une grappe qui en a plusieurs,
        # choisir pour l'exploitant serait deviner où il veut se poser — et c'est
        # ce que le fichier de placement sert à écrire, qui est à lui.
        noeud=(lus or ("",))[0] if lus else "",
        stockage=(portants or ("",))[0] if portants else "",
        uplink=(dedans or ("", ""))[0],
        adresse_api=(dedans or ("", ""))[1],
        resolveur=resolveur,
        memoire_mo=(
            lit_memoire_du_noeud(noeuds.sortie, lus[0])
            if noeuds.reussi and lus
            else None
        ),
    )


def pont_deja_nomme(chemin=""):
    """Le pont que l'empreinte en place nomme, ou « ». Ne lève jamais.

    Lu SANS juger : ce n'est pas ici qu'on décide s'il est réutilisable, mais
    dans `pont_du_banc`, qui confronte ce nom au terrain. Une empreinte absente
    ou illisible rend « », et le banc prend alors un nom libre — ce qui est le
    comportement d'un premier lancement.
    """
    try:
        with open(chemin or chemin_empreinte(), encoding="utf-8") as lu:
            empreinte = lit_empreinte(lu.read())
    except OSError:
        return ""
    return empreinte.pont if empreinte and nous(empreinte) else ""


def instances_freres(moteur):
    """Ce que le moteur découvre chez ses dossiers frères, ou None.

    DEMANDÉ AU MOTEUR, jamais deviné du nom d'un dossier : c'est lui qui décide
    ce qui compte pour une instance — un `plan/nomenclature.yml` ici, un
    `SITE-*/underlay.yml` là — et sa règle a déjà changé une fois.
    """
    vu = runner_du_banc().jouer(
        ("python3", "-B", "-c", SONDE_INSTANCES),
        env=runner_du_banc().base(),
        cwd=moteur,
        fusionner=False,
        delai=60,
    )
    if vu.code != 0:
        return None
    try:
        lu = json.loads(vu.sortie or "")
    except (ValueError, TypeError):
        return None
    return lu if isinstance(lu, list) else None


class Chantier:
    """Ce que le banc a posé, écrit sur disque à CHAQUE ajout.

    NOMMÉ D'ABORD, POSÉ ENSUITE, et l'ordre n'est pas un détail. Écrite APRÈS la
    pose, une interruption entre les deux — une coupure, un délai dépassé, une
    frappe — laisserait sur la grappe un objet que plus rien ne nomme, et
    `--detruire` ne défait que ce que l'empreinte nomme. Nommé d'abord, le pire
    cas est un nom sans objet : tous les gestes de défaite tolèrent l'absence,
    et l'écran le dit.

    L'ÉCRITURE EST ATOMIQUE. Le fichier est écrit à côté puis déplacé : tronqué
    par une coupure au mauvais moment, il deviendrait illisible, et une empreinte
    illisible fait refuser TOUTE la défaite — c'est-à-dire tout laisser en place.
    """

    def __init__(self, terrain, chemin=""):
        self.chemin = chemin or chemin_empreinte()
        self.empreinte = Empreinte(
            terrain=terrain,
            ecosysteme=ECOSYSTEME,
            underlay=UNDERLAY_BANC,
            pont="",
            utilisateur=UTILISATEUR_API,
            vms=(),
        )

    def nomme(self, **champs):
        """Ajoute au nom ce qui va être posé, puis écrit. Rend le souci, ou « ».

        Rendu et non levé : l'appelant décide s'il continue. Mais il ne DOIT pas
        poser ce qu'il n'a pas pu nommer — c'est exactement ce que le souci dit.
        """
        self.empreinte = self.empreinte._replace(**champs)
        return self.ecrit()

    def ecrit(self):
        """Écrit l'empreinte. Rend le souci, ou « »."""
        try:
            os.makedirs(os.path.dirname(self.chemin), exist_ok=True)
            cote = self.chemin + ".chantier"
            with open(cote, "w", encoding="utf-8") as ouvert:
                ouvert.write(ecrit_empreinte(self.empreinte))
            os.replace(cote, self.chemin)
        except OSError as souci:
            return f"empreinte non écrite : {souci.strerror or souci}"
        return ""


def vaults_du_banc():
    """Le module du dépôt qui lit les voûtes du moteur, chargé à l'appel."""
    import sys

    if RACINE not in sys.path:
        sys.path.insert(0, RACINE)
    from script.setops import vaults

    return vaults


def voutes_du_moteur(moteur):
    """Les voûtes que le moteur recense, ou None. Ne lève jamais.

    DEMANDÉ AU MOTEUR : c'est lui qui décide où vit la clé de chaque voûte, et
    son nom dérive du dépôt qui la porte. Le recomposer ici le ferait diverger le
    jour où sa règle change — et une clé posée au mauvais nom n'ouvre rien.
    """
    vaults = vaults_du_banc()
    vu = runner_du_banc().jouer(
        vaults.ARGV_ETAT,
        env=env_ansible(moteur),
        cwd=moteur,
        fusionner=False,
        delai=60,
    )
    return vaults.lit_etat(vu.sortie)


def identites_du_moteur(moteur):
    """Les identités de voûte que le moteur recense, ou (). Ne lève jamais.

    LUES UNE FOIS pour tous les rôles : le recensement est un appel au moteur, et
    le refaire par voûte ferait dépendre le nombre d'appels du nombre de voûtes.
    """
    vaults = vaults_du_banc()
    vu = runner_du_banc().jouer(
        vaults.ARGV_IDENTITES,
        env=env_ansible(moteur),
        cwd=moteur,
        fusionner=False,
        delai=60,
    )
    return tuple(vaults.lit_identites(vu.sortie) or ())


def voutes_siennes(voutes):
    """Les voûtes du BANC parmi celles que le moteur recense. Ou ().

    LE MOTEUR NOMME TOUT CE QU'IL CONNAÎT, pas seulement le banc : un dépôt
    frère posé à côté — une instance réelle, un site — entre dans son
    recensement dès qu'il est là.

    CE QU'UNE CLÉ DE TROP COÛTE : posée puis NOMMÉE dans l'empreinte, elle
    s'efface au `--detruire` suivant. Une voûte dont la clé est partie ne se
    déchiffre plus par personne — cette clé vit exprès HORS du dépôt, donc
    aucune sauvegarde de celui-ci ne la contient.

    LE MÊME PRÉDICAT AUX DEUX BOUTS, et c'est là que la faute était : la
    relecture de l'empreinte refuse depuis toujours une clé qui n'est pas au
    banc, l'écriture ne s'en servait pas. Le banc écrivait donc une empreinte
    que sa propre relecture rejetait, et le refus disait « illisible » — ce qui
    ne nomme pas le dépôt de trop.
    """
    return tuple(
        v for v in voutes or () if cle_du_banc(getattr(v, "chemin", ""))
    )


def identite_de_role(voutes, identites, role):
    """L'identité de la voûte tenue par `role`, ou None. Ne lève jamais.

    APPARIÉE PAR LE CHEMIN DE LA CLÉ, jamais par l'étiquette : l'étiquette dérive
    du nom du dépôt, et deviner cette dérivation reviendrait à la recopier. Le
    chemin, lui, vient des deux recensements du moteur — celui des états et celui
    des identités — donc l'appariement est le SIEN.

    LE RÔLE DÉCIDE DE CE QUE LA VOÛTE PORTE. Celle de l'hébergeur porte le jeton
    d'API, parce que les deux lecteurs du moteur superposent les deux voûtes et
    que la sienne l'emporte. Celle du locataire porte les secrets que ses rôles
    exigent, et ne sort pas de son dépôt.
    """
    voute = next((v for v in voutes or () if v.role == role), None)
    if voute is None:
        return None
    return next((i for i in identites or () if i.cle == voute.chemin), None)


def pose_le_banc(moteur, mesures, chantier, dire=print, erplibre=""):
    """Pose ce que le banc exige. Rend (souci, secret). Ne lève jamais.

    LE SECRET EST RENDU À SON SEUL APPELANT, qui le garde en mémoire pour la
    passe qui le porte par l'environnement, et ne le donne à rien d'autre. Il est
    DÉJÀ scellé dans la voûte quand cette fonction rend : la passe par la voûte
    n'en a donc pas besoin, et c'est exactement ce qu'elle prouve.

    NOMMÉ AVANT POSÉ, à chaque pas : c'est le chantier qui écrit, et un pas qui
    n'a pas pu être nommé n'est pas joué.

    L'ORDRE SUIT LES DÉPENDANCES MESURÉES, et chacune a sa raison. Le pont
    d'abord, conscient des VLAN, parce qu'une carte étiquetée sur un pont qui ne
    filtre pas démarre et reste injoignable. L'utilisateur d'API et son jeton
    ensuite : la grappe ne se joint que par lui, et son secret ne s'affiche qu'à
    sa création. Les deux dépôts et leurs liens après, parce que le moteur nomme
    la voûte de l'hébergeur en RÉSOLVANT un lien — sans lui, il ne la nomme pas.
    Les clés enfin, et le jeton scellé dedans.

    S'ARRÊTE AU PREMIER ÉCHEC. Ce qui suit suppose ce qui précède : poser la
    suite sur un pont qui n'a pas monté ferait des VM injoignables, et le
    diagnostic partirait sur la VM.
    """
    terrain, elevation = mesures.terrain, mesures.elevation

    souci = chantier.nomme(pont=mesures.pont)
    if souci:
        return souci, ""
    dire(f"  · pont {mesures.pont} en {CIDR_PONT_BANC}, conscient des VLAN")
    fait = joue_sur(
        terrain,
        cmds_pont(mesures.pont, CIDR_PONT_BANC, mesures.uplink),
        elevation,
    )
    if not fait.reussi:
        return f"le pont n'est pas posé : {fait.sortie.strip()[-200:]}", ""
    vu = joue_sur(terrain, cmds_constater_pont(mesures.pont), elevation)
    constat = lit_constat_pont(vu.sortie, mesures.pont) if vu.reussi else None
    mac = proxmox_deploy().mac_du_pont(mesures.pont)
    if constat is None or not constat.tient(CIDR_PONT_BANC, mac):
        # DEBOUT MAIS NON FILTRANT est le pire des trois états : une carte
        # taguée y démarre et reste injoignable, et la panne ne se voit ni à la
        # création, ni dans un code de retour. Debout SANS SON ADRESSE, le
        # pont laisse la flotte sans passerelle, et sans sa MAC ses
        # sous-interfaces refusent de monter.
        return (
            f"le pont n'est pas utilisable : {constat}, attendu"
            f" {CIDR_PONT_BANC} et {mac}",
            "",
        )

    dire(f"  · utilisateur d'API {UTILISATEUR_API} et son jeton")
    secret = lire_jeton(terrain, elevation)
    if not secret:
        return (
            "le jeton d'API n'a pas été créé, ou son secret ne s'est pas lu",
            "",
        )

    chemins = chemins_du_banc(moteur)
    if chemins is None:
        return "le moteur n'a pas de dossier frère", secret
    _freres, site, eco = chemins
    souci = chantier.nomme(
        liens=tuple(
            os.path.join(moteur, nom) for nom, _c in cibles_des_liens()
        )
    )
    if souci:
        return souci, secret
    dire(f"  · {UNDERLAY_BANC} et {ECOSYSTEME}, puis les {len(LIENS)} liens")
    montage = monte_localement(
        moteur,
        mesures.noeud,
        mesures.pont,
        mesures.stockage,
        mesures.adresse_api,
        mesures.resolveur,
        erplibre=erplibre,
        memoire_mo=mesures.memoire_mo,
    )
    if not montage.complet:
        return montage.souci or "le montage local n'est pas complet", secret

    voutes = voutes_du_moteur(moteur)
    if not voutes:
        return "le moteur n'a pas dit ses voûtes", secret
    siennes = voutes_siennes(voutes)
    if not siennes:
        return "aucune voûte du banc parmi celles du moteur", secret
    souci = chantier.nomme(cles=tuple(v.chemin for v in siennes))
    if souci:
        return souci, secret
    dire(f"  · les {len(siennes)} clés de voûte")
    vaults = vaults_du_banc()
    for voute in siennes:
        pose = vaults.poser_cle(voute.chemin)
        if pose.resultat not in (vaults.POSEE, vaults.DEJA_LA):
            return (
                f"la clé de {voute.nom} : {pose.souci or pose.resultat}",
                secret,
            )

    # SES VOÛTES À LUI, ici aussi : le recensement du moteur porte celles des
    # dépôts frères, et un site réel y tient le rôle d'hébergeur comme le sien.
    # Le banc scellerait alors son jeton sous une clé qui n'est pas la sienne.
    identites = identites_du_moteur(moteur)
    identite = identite_de_role(siennes, identites, vaults.HEBERGEUR)
    if identite is None:
        return "l'identité de la voûte de l'hébergeur ne s'est pas lue", secret
    dire(f"  · le jeton scellé dans {VOUTE_UNDERLAY}")
    souci = scelle_jeton(
        os.path.join(site, VOUTE_UNDERLAY), identite, secret, moteur
    )
    if souci:
        return souci, secret

    # LES SECRETS QUE LE LOCATAIRE EXIGE, forgés ici parce que le modèle du
    # moteur n'en déclare aucun : ses rôles assertionnent chacun le sien non
    # vide, et l'assertion nomme le secret sans dire qui aurait dû le poser.
    # La voûte du locataire n'est pas celle de l'hébergeur : la seconde porte le
    # jeton et l'emporte sur la première, qui ne sort pas de son dépôt.
    identite = identite_de_role(siennes, identites, vaults.INSTANCE)
    if identite is None:
        return "l'identité de la voûte du locataire ne s'est pas lue", secret
    secrets, souci = forge_les_secrets()
    if souci:
        return f"les secrets du locataire : {souci}", secret
    souci = _ecrit(
        os.path.join(
            eco,
            "inventories",
            INVENTAIRE_BANC,
            "group_vars",
            "all",
            CLE_SAUVEGARDE_BANC,
        ),
        texte_cle_sauvegarde(cle_publique(secrets.get(CLE_SAUVEGARDE, ""))),
    )
    if souci:
        return f"la clé publique de sauvegarde : {souci}", secret
    dire(f"  · les {len(secrets)} secrets du locataire scellés")
    return (
        scelle_les_secrets(
            chemin_voute_locataire(eco), identite, secrets, moteur
        ),
        secret,
    )


def moteur_du_banc():
    """Le chemin du moteur, tel que le manifeste le DÉCLARE. Ou « ».

    Lu dans la déclaration plutôt qu'écrit ici : c'est le manifeste qui décide où
    le moteur est cloné, et c'est lui aussi qui porte son épingle. Un chemin
    écrit dans le banc dériverait du sien le jour où le manifeste bouge, et le
    banc éprouverait alors un autre moteur que celui que le dépôt épingle.
    """
    import sys

    if RACINE not in sys.path:
        sys.path.insert(0, RACINE)
    from script.setops import engine

    decl = engine.declaration(RACINE)
    if decl is None or not decl.path:
        return ""
    chemin = os.path.join(RACINE, decl.path)
    return chemin if os.path.isdir(chemin) else ""


def chemin_inventaire(moteur):
    """L'inventaire que le générateur du moteur écrit pour le banc."""
    return os.path.join(
        moteur, "instance", "inventories", INVENTAIRE_BANC, "hosts.yml"
    )


def ecrit_les_intrants(eco, resolveur, restauration=False):
    """Écrit les `group_vars` que le banc ajoute au locataire. Le souci, ou
    « ». Réécrit à chaque appel : le fichier est au banc, pas au modèle."""
    groupe = os.path.join(
        eco, "inventories", INVENTAIRE_BANC, "group_vars", "all"
    )
    try:
        os.makedirs(groupe, exist_ok=True)
    except OSError as souci:
        return f"{INTRANTS_BANC} : {souci.strerror}"
    return _ecrit(
        os.path.join(groupe, INTRANTS_BANC),
        texte_intrants_du_banc(resolveur, restauration),
    )


# LA REPRISE APRÈS SINISTRE, jouée dans chaque passe, la recette tenue : la
# flotte est rasée SAUF la cible des sauvegardes, puis reconstruite avec la
# restauration active. Chaque détenteur d'état doit revenir de son dépôt, et
# ce qu'il a remis doit être ce qu'il portait.
#
# LA CIBLE DES SAUVEGARDES N'EST PAS RASÉE, et c'est tout le sujet : son dépôt
# EST la donnée. Rasée puis redéployée avant les autres, elle répondrait
# « aucun dépôt », que le moteur lit comme une première vie : tout reviendrait
# vide, et sans échec.
#
# LE MOTEUR JUGE, LE BANC EXIGE. `restauration-etat` dit ce que chaque jeu est
# devenu ; les témoins comparent l'état vivant à l'instantané d'avant le
# rasage ; l'empreinte de la racine de l'autorité dit si c'est la même. Le
# banc exige `restaure` de chaque jeu, IDENTIQUE ou CONFORME de chaque témoin,
# et la même empreinte : un « sans objet » n'est pas une reprise.
ETAPE_EMPREINTE = Etape("ca-empreinte", (), "~10 s", False, False)
ETAPE_ETAT_RESTAURATION = Etape("restauration-etat", (), "~30 s", False, False)
ETAPE_TEMOINS = Etape("temoins-etat", (), "~1 min", False, False)
ETAT_RESTAURE = "restaure"
TEMOINS_TENUS = ("IDENTIQUE", "CONFORME")


def hotes_actifs(inventaire):
    """Les hôtes actifs de l'inventaire généré, triés. Ou None."""
    try:
        hotes = inventaire["all"]["children"][GROUPE_ACTIFS]["hosts"]
    except (KeyError, TypeError):
        return None
    return tuple(sorted(hotes)) if isinstance(hotes, dict) else None


def _par_hote(sortie):
    """(hôte, ligne) de chaque ligne d'une sortie d'ansible, l'hôte étant
    celui du dernier en-tête `ok: [hôte]` ou `fatal: [hôte]` lu."""
    hote = ""
    for ligne in (sortie or "").splitlines():
        tete = re.match(r"^(?:ok|changed|fatal|failed): \[([^\]]+)\]", ligne)
        if tete:
            hote = tete.group(1)
        yield hote, ligne


def jeux_restaures(sortie):
    """{« hôte/jeu »: état} lu dans la sortie de `restauration-etat`."""
    jeux = {}
    for hote, ligne in _par_hote(sortie):
        prise = re.search(r"jeu (\S+) : (?:etat=(\S+)|(EN ATTENTE))", ligne)
        if prise:
            jeux[f"{hote}/{prise.group(1)}"] = prise.group(2) or "EN_ATTENTE"
    return jeux


def verdicts_temoins(sortie):
    """({« hôte/jeu »: verdict}, {hôtes sans objet}) des témoins."""
    verdicts, sans_objet = {}, set()
    for hote, ligne in _par_hote(sortie):
        prise = re.search(
            r'"\s+(\S+)\s+(IDENTIQUE|CONFORME|ECART)\s+\d+', ligne
        )
        if prise:
            verdicts[f"{hote}/{prise.group(1)}"] = prise.group(2)
        elif "SANS OBJET" in ligne and hote:
            sans_objet.add(hote)
    return verdicts, sans_objet


def empreinte_de(sortie):
    """L'empreinte de la racine que `ca-empreinte` imprime, ou « »."""
    for ligne in reversed((sortie or "").splitlines()):
        if re.fullmatch(r"[0-9a-f]{64}", ligne.strip()):
            return ligne.strip()
    return ""


def ecarts_de_reprise(etat, temoins, avant, apres):
    """Ce qui manque à une reprise, nommé. () si elle tient."""
    ecarts = []
    jeux = jeux_restaures(etat)
    if not jeux:
        ecarts.append("aucun jeu lu par restauration-etat")
    ecarts += [
        f"{jeu} : {valeur}"
        for jeu, valeur in sorted(jeux.items())
        if valeur != ETAT_RESTAURE
    ]
    verdicts, sans_objet = verdicts_temoins(temoins)
    ecarts += [f"{hote} : témoins sans objet" for hote in sorted(sans_objet)]
    ecarts += [
        f"témoin {jeu} : {verdict}"
        for jeu, verdict in sorted(verdicts.items())
        if verdict not in TEMOINS_TENUS
    ]
    ecarts += [
        f"témoin {jeu} : absent" for jeu in sorted(set(jeux) - set(verdicts))
    ]
    if not avant or avant != apres:
        ecarts.append(
            f"racine de l'autorité : {avant or '?'} avant, {apres or '?'} après"
        )
    return tuple(ecarts)


def joue_une_lecture(
    moteur, env, etape, passe, secret, dire=print, echec_lisible=False
):
    """Joue une cible du moteur qui LIT, et rend sa sortie. « » si elle a
    échoué : l'appelant juge ce qu'il n'a pas pu lire.

    `echec_lisible` : L'ÉCHEC EST LUI-MÊME UN VERDICT. `temoins-etat` échoue
    précisément quand un témoin est en ECART, et sa sortie dit lequel ; la
    jeter ferait lire « absent » chacun des témoins qu'elle a jugés. Seule la
    borne atteinte rend alors « ».

    LES AUTRES LECTURES GARDENT LE « » : leur échec vient d'un HÔTE, et un
    hôte qui n'a rien imprimé disparaîtrait de la liste des jeux attendus au
    lieu de faire dire « aucun jeu lu »."""
    argv = runner_du_banc().cible(
        moteur, etape.cible, etape.variables, confirmer=etape.confirmer
    )
    dire(f"    {runner_du_banc().cite(argv)}")
    vu = runner_du_banc().jouer(argv, env=env, cwd=moteur, delai=DELAI_ETAPE)
    souci = ecrit_le_journal(
        chemin_journal(passe, etape.cible), vu.sortie, secret
    )
    if souci:
        dire(f"      journal non déposé : {souci}")
    if vu.code == 0 or (echec_lisible and vu.code is not None):
        return vu.sortie
    return ""


def joue_la_reprise(
    moteur,
    mesures,
    eco,
    env,
    etapes,
    passe,
    secret,
    dire,
    recettes,
    erplibre="",
):
    """Rase la flotte sauf ses sauvegardes, la reconstruit en restaurant, et
    juge la reprise. Rend (souci, écarts).

    Le souci arrête la passe : un geste du moteur a échoué. Les écarts disent
    une reprise qui n'a pas tenu, et la passe va quand même jusqu'au rasage.
    LA RESTAURATION REVIENT À SA VALEUR DE NAISSANCE QUOI QU'IL ARRIVE.

    Avec `erplibre`, son hôte reconstruit est réinstallé puis jugé : la voie
    « ssh » n'en sauvegarde rien encore, il renaît neuf.
    """
    par_cible = {e.cible: e for e in etapes}
    raser = par_cible.get("raser")
    if raser is None or "reconstruire" not in par_cible:
        return "la boucle n'a pas de quoi raser et reconstruire", ()
    hotes = hotes_actifs(lit_inventaire(chemin_inventaire(moteur)))
    if not hotes or HOTE_SAUVEGARDE not in hotes:
        return "l'inventaire ne nomme pas la cible des sauvegardes", ()
    dire("    — reprise après sinistre —")
    avant = empreinte_de(
        joue_une_lecture(moteur, env, ETAPE_EMPREINTE, passe, secret, dire)
    )
    souci = joue_une_etape(
        moteur, env, par_cible["sauvegarder-maintenant"], passe, secret, dire
    )
    if souci:
        return souci, ()
    for hote in hotes:
        if hote == HOTE_SAUVEGARDE:
            continue
        souci = joue_une_etape(
            moteur,
            env,
            raser._replace(variables=raser.variables + (("HOTE", hote),)),
            passe,
            secret,
            dire,
        )
        if souci:
            return souci, ()
    souci = ecrit_les_intrants(eco, mesures.resolveur, restauration=True)
    if souci:
        return souci, ()
    try:
        souci = joue_une_etape(
            moteur,
            env,
            par_cible["reconstruire"],
            passe,
            secret,
            dire,
            recettes,
        )
        if souci:
            return souci, ()
        etat = joue_une_lecture(
            moteur, env, ETAPE_ETAT_RESTAURATION, passe, secret, dire
        )
        temoins = joue_une_lecture(
            moteur, env, ETAPE_TEMOINS, passe, secret, dire, echec_lisible=True
        )
        apres = empreinte_de(
            joue_une_lecture(moteur, env, ETAPE_EMPREINTE, passe, secret, dire)
        )
    finally:
        retour = ecrit_les_intrants(
            eco, mesures.resolveur, restauration=RESTAURATION_A_LA_NAISSANCE
        )
    if retour:
        return (
            "la restauration n'est pas revenue à sa valeur de naissance :"
            f" {retour}",
            (),
        )
    ecarts = list(ecarts_de_reprise(etat, temoins, avant, apres))
    if erplibre:
        ecarts += installe_et_juge_erplibre(moteur, env, passe, secret, dire)
    # LA RECETTE EST REJOUÉE SUR LA FLOTTE RESTAURÉE : elle doit fonctionner,
    # pas seulement porter ses données.
    souci = joue_une_etape(
        moteur, env, par_cible["valider"], passe, secret, dire, recettes
    )
    if souci:
        return souci, ecarts
    if not ecarts:
        dire("      reprise tenue : chaque jeu restauré, témoins conformes")
    return "", tuple(f"reprise : {e}" for e in ecarts)


def joue_une_passe(
    moteur,
    mesures,
    chantier,
    passe,
    secret,
    dire=print,
    recettes=None,
    garder=False,
    erplibre="",
):
    """Joue les cibles du moteur pour une passe. Rend le souci, ou « ».

    `erplibre` : la voie de l'hôte ERPLibre, installé et jugé après chaque
    reconstruction. Ses écarts rejoignent les recettes EN FIN de passe, comme
    ceux de la reprise : une recette rejouée qui tient efface celles d'avant,
    et ne doit pas effacer un ERPLibre qui ne répond pas.

    `garder` laisse la flotte DEBOUT : la reprise est jouée, le rasage final
    ne l'est pas, et sa commande est dite pour le faire plus tard. La flotte
    reste là pour une mesure ; `--detruire` refuse tant qu'elle vit.

    L'INVENTAIRE D'ABORD, LES ZONES ENSUITE, LA CONSTRUCTION APRÈS. Le générateur
    vient d'écrire quelles étiquettes et quelles passerelles les hôtes attendent ;
    sans une interface routée par zone, ils démarrent dans un domaine où aucune
    adresse ne répond et la construction ne les joint jamais. Le partage se fait
    sur `confirmer` : ce qui n'écrit pas prépare, ce qui écrit bâtit.

    LES DEUX PASSES NE PROUVENT PAS LA MÊME CHOSE. `env` porte le jeton par
    l'ENVIRONNEMENT, ce que le playbook du moteur accepte en repli : elle valide
    la GRAPPE. `voute` ne le porte pas du tout — le secret est dans la voûte, et
    l'environnement d'un geste est construit à neuf sans aucun `PROXMOX_*` : elle
    valide le CHEMIN DE TODO. Donner le secret aux deux ne prouverait plus rien
    de la voûte.
    """
    env = env_ansible(moteur)
    # LE SAUT D'ABORD : sans lui, la première cible qui interroge la flotte
    # attend sa borne puis la déclare injoignable, et le refus parle d'une
    # flotte muette là où c'est la route qui manque.
    saut = saut_ansible(moteur, mesures.terrain)
    if saut is None:
        return (
            "aucun saut vers la flotte : le terrain n'est pas nommé, ou"
            " l'ansible.cfg du moteur ne déclare pas de ssh_args"
        )
    env = dict(env, **saut)
    if passe == PASSE_ENV:
        env = dict(env, **environnement_api(mesures.adresse_api, secret))

    # LE NOM AVANT LA PREMIÈRE ÉTAPE. `raser` ferme la boucle et exige le nom
    # monté ; le demander seulement à son tour ferait bâtir une flotte avant de
    # découvrir qu'on ne sait pas la défaire.
    chemins = chemins_du_banc(moteur)
    if chemins is None:
        return "le moteur n'a pas de dossier frère où vivent ses dépôts"
    etapes = etapes_resolues(
        ETAPES_BOUCLE, nom_monte_du_moteur(moteur, chemins[2])
    )
    if not etapes:
        return "le moteur n'a pas dit le nom de l'écosystème monté"

    # LA PRÉPARATION EST CE QUI PRÉCÈDE LE PREMIER GESTE QUI ÉCRIT, et non
    # tout ce qui n'écrit pas : la recette n'écrit rien et se joue APRÈS la
    # construction, qu'elle juge.
    premier = next(
        (i for i, e in enumerate(etapes) if e.confirmer), len(etapes)
    )
    for etape in etapes[:premier]:
        souci = joue_une_etape(moteur, env, etape, passe, secret, dire)
        if souci:
            return souci

    souci = route_les_zones(moteur, mesures, chantier, env, dire)
    if souci:
        return souci

    de_la_passe, reprises, d_erplibre = [], (), []
    for etape in etapes[premier:]:
        # LA REPRISE AVANT LE RASAGE FINAL : elle a besoin d'une flotte
        # sauvegardée et de sa cible des sauvegardes, que le rasage emporte.
        if etape.cible == "raser":
            souci, reprises = joue_la_reprise(
                moteur,
                mesures,
                chemins[2],
                env,
                etapes,
                passe,
                secret,
                dire,
                de_la_passe,
                erplibre=erplibre,
            )
            if souci:
                return souci
            if garder:
                argv = runner_du_banc().cible(
                    moteur, etape.cible, etape.variables, confirmer=True
                )
                dire("    flotte gardée debout ; la raser ensuite :")
                dire(f"      {runner_du_banc().cite(argv)}")
                continue
        souci = joue_une_etape(
            moteur, env, etape, passe, secret, dire, de_la_passe
        )
        if souci:
            return souci
        if erplibre and etape.cible == "reconstruire":
            d_erplibre += installe_et_juge_erplibre(
                moteur, env, passe, secret, dire
            )
    de_la_passe.extend(d_erplibre)
    # LES ÉCARTS DE LA REPRISE APRÈS LES RECETTES : une recette rejouée qui
    # tient remplace celles d'avant, jamais une reprise qui n'a pas tenu.
    de_la_passe.extend(reprises)
    if recettes is not None:
        recettes.extend(de_la_passe)
    # Sa plainte est dite par elle-même et ne fait pas échouer la passe.
    rend_l_espace(mesures.terrain, mesures.elevation, dire)
    return ""


# CE QUE LE RASAGE LIBÈRE N'EST RENDU QU'À LA DEMANDE. Détruire une flotte
# efface ses disques du système de fichiers du terrain, mais un terrain qui est
# lui-même une VM garde ces blocs alloués dans son image tant qu'aucun TRIM ne
# les nomme. Chaque passe bâtit des dizaines de gigaoctets : sans ce geste,
# l'image du terrain croît de passe en passe jusqu'à remplir son hôte, et
# l'hyperviseur de l'hôte suspend le terrain au milieu d'une construction.
CMD_RENDRE = "fstrim -a"


def rend_l_espace(terrain, elevation, dire=print):
    """Demande au terrain de rendre les blocs libérés. Rend « » ou la plainte.

    NE FAIT PAS ÉCHOUER LA PASSE : la boucle a été jouée et rasée, et ce qu'elle
    prouve reste vrai. La plainte est DITE, parce qu'un terrain qui ne rend rien
    remplira son hôte à la passe suivante.
    """
    fait = joue_sur(terrain, [CMD_RENDRE], elevation)
    if fait.reussi:
        dire("    espace libéré rendu à l'hôte du terrain")
        return ""
    plainte = (
        f"l'espace libéré n'est pas rendu ({CMD_RENDRE}, code {fait.code}) :"
        " le terrain gardera ces blocs dans son image"
    )
    dire(f"    ⚠ {plainte}")
    return plainte


# UN TERRAIN IMBRIQUÉ GARDE SON CACHE DISQUE DANS LA MÉMOIRE DE SON HÔTE. Le
# clonage d'une flotte lit le gabarit et écrit chaque disque : le noyau du
# terrain en garde une dizaine de gigaoctets en cache, des pages que l'hôte a
# dû fournir et qu'il ne récupère pas — le report des pages libres ne rend que
# les pages LIBRES, et une page en cache ne l'est pas. Le terrain atteint sa
# mémoire entière, et c'est son hôte qui manque : le noyau de l'hôte tue alors
# la VM du terrain au milieu d'une construction. Le cache PROPRE se jette sans
# rien perdre ; ce qui sert encore se relit du disque.
#
# UNE VEILLE, ET NON UN GESTE APRÈS UNE ÉTAPE. La reprise clone au début de
# `reconstruire`, puis déploie pendant une heure : un vidage à la fin de
# l'étape viendrait après le pic qu'il devait éviter.
CACHE_SEUIL_KO = 2 * 1024 * 1024
CACHE_PERIODE = 120
CACHE_VIDE = "cache-vide"


def commande_cache(
    seuil_ko=CACHE_SEUIL_KO,
    meminfo="/proc/meminfo",
    cible="/proc/sys/vm/drop_caches",
):
    """La commande qui jette le cache propre au-delà de `seuil_ko`, et
    imprime CACHE_VIDE quand elle l'a fait. Rend 0 sous le seuil : ne rien
    avoir à jeter n'est pas un échec. UN CACHE ILLISIBLE EN EST UN : sans
    nombre lu, elle échoue sans rien jeter, et VeilleDuCache s'en plaint."""
    return (
        f"c=$(awk '/^Cached:/ {{print $2}}' {meminfo}) && [ -n \"$c\" ]"
        f' && {{ [ "$c" -le {int(seuil_ko)} ]'
        f" || {{ echo 1 > {cible} && echo {CACHE_VIDE}; }}; }}"
    )


class VeilleDuCache:
    """Vide le cache du terrain toutes les `periode` secondes tant qu'elle est
    ouverte. S'emploie en `with` ; ne lève jamais.

    NE FAIT RIEN ÉCHOUER : la boucle qu'elle protège juge ce qu'elle bâtit, et
    un cache qui reste plein n'invalide aucune recette. LA PLAINTE EST DITE UNE
    FOIS : un terrain qui refuse le vidage le refuse à chaque tour, et la
    redire toutes les deux minutes noierait la sortie de la boucle.
    """

    def __init__(self, terrain, elevation, dire=print, periode=CACHE_PERIODE):
        self.terrain, self.elevation = terrain, elevation
        self.dire, self.periode = dire, periode
        self.vidages, self.plainte = 0, ""
        self._fin = threading.Event()
        self._fil = threading.Thread(target=self._veille, daemon=True)

    def _veille(self):
        while not self._fin.wait(self.periode):
            fait = joue_sur(
                self.terrain, [commande_cache()], self.elevation, delai=60
            )
            if fait.reussi:
                self.vidages += CACHE_VIDE in fait.sortie
            elif not self.plainte:
                self.plainte = (
                    f"le cache du terrain n'est pas vidé (code {fait.code}) :"
                    " son hôte peut manquer de mémoire"
                )
                self.dire(f"    ⚠ {self.plainte}")

    def __enter__(self):
        self._fil.start()
        return self

    def __exit__(self, type_exc, *_exc):
        self._fin.set()
        # SORTIE SUR EXCEPTION — un Ctrl-C le plus souvent — SANS ATTENDRE :
        # le fil peut être au milieu d'un vidage borné à 60 s, et l'attendre
        # retient l'arrêt d'autant. Le fil est un démon, il meurt avec le
        # banc ; son vidage en cours, dans sa propre session, finit seul.
        self._fil.join(timeout=1 if type_exc else 90)
        if self.vidages:
            self.dire(f"  · cache du terrain vidé {self.vidages} fois")
        return False


# CE QUI DIT POURQUOI, et ce n'est pas la fin de la sortie. Ansible imprime sa
# cause sur une ligne « fatal: [hôte]: FAILED! => {…} », puis chaque niveau de
# `make` empile la sienne par-dessus. Les derniers caractères portent donc la
# pile — « Error 2 » trois fois — et taisent la tâche qui a échoué. Pire, ils
# coupent au milieu de la cause quand elle dépasse à peine la fenêtre.
MARQUES_CAUSE = ("fatal:", "failed:")


def cause_de_l_echec(sortie, taille=400):
    """La cause que `sortie` porte, ou sa queue à défaut. Rend « » si vide.

    LA DERNIÈRE CAUSE, pas la première : un jeu de rôles qui rattrape une tâche
    et échoue plus loin en imprime plusieurs, et c'est celle qui a arrêté le
    geste qui explique le code de retour.

    COUPÉE PAR LA TÊTE, là où la queue est prise à défaut de mieux. Une ligne
    d'ansible est un objet dont le message vient tôt ; en garder la fin rendrait
    l'accolade fermante.
    """
    texte = (sortie or "").strip()
    if not texte:
        return ""
    lignes = texte.splitlines()
    marques = [
        i
        for i, ligne in enumerate(lignes)
        if ligne.lstrip().lower().startswith(MARQUES_CAUSE)
    ]
    if not marques:
        return texte[-taille:]
    bloc = _bloc_de_cause(lignes, marques[-1])
    # LE MESSAGE D'ABORD, LE RESTE ENSUITE. Un objet d'ansible porte son
    # explication sous « msg » et le reste est de la mécanique — l'assertion
    # évaluée, `changed: false`. Rendre l'objet entier noierait la phrase qui
    # dit quoi faire dans des champs dont aucun ne l'apprend.
    message = next((l for l in bloc if l.startswith('"msg"')), "")
    if message:
        return f"{bloc[0]} {message}"[:taille]
    return " ".join(bloc)[:taille]


def _bloc_de_cause(lignes, debut):
    """La cause en `debut` et, si elle s'ouvre, les lignes qui la ferment.

    UNE CAUSE TIENT PARFOIS SUR PLUSIEURS LIGNES : ansible imprime son objet en
    clair dès qu'une valeur porte un retour, et la ligne de tête se réduit alors
    à « fatal: [hôte]: FAILED! => { ». N'en garder qu'elle rend un refus qui
    nomme l'hôte et rien d'autre.
    """
    tete = lignes[debut]
    bloc = [tete.strip()]
    if not tete.rstrip().endswith("{"):
        return bloc
    for suite in lignes[debut + 1 :]:
        bloc.append(suite.strip())
        if suite.strip() == "}":
            break
    return bloc


def dossier_journal(base=""):
    """Le dossier où le banc dépose les sorties du moteur."""
    racine = base or os.path.join(os.path.expanduser("~"), ".erplibre")
    return os.path.join(racine, "longtest", "journal")


def chemin_journal(passe, cible, base=""):
    """Où le banc dépose la sortie d'une étape. Ou « » sans passe ni cible.

    DANS LE DOSSIER DU LABO, à côté de l'empreinte : ce qu'une séance laisse se
    cherche à un seul endroit.

    UN FICHIER PAR (PASSE, CIBLE), ÉCRASÉ À CHAQUE LANCEMENT. Le nombre de
    fichiers ne dépend donc que du plan, jamais du nombre de séances — un
    journal qui s'accumule finit par n'être plus lu du tout.
    """
    if not (passe or "").strip() or not (cible or "").strip():
        return ""
    return os.path.join(
        dossier_journal(base), f"{passe.strip()}-{cible.strip()}.log"
    )


def ecrit_le_journal(chemin, texte, secret=""):
    """Dépose `texte` en 0600. Rend le souci, ou « ». Ne lève jamais.

    LE MODE PROTÈGE CE QU'ON N'A PAS SU NOMMER. Le banc ne connaît que les
    secrets QU'IL a posés ; la sortie du moteur peut en porter d'autres, et une
    liste de valeurs à retirer est par construction incomplète. Le jeton, lui,
    est retiré parce qu'on le connaît — les deux défenses se CUMULENT, elles ne
    se remplacent pas.

    LE MODE EST RÉIMPOSÉ, pas seulement demandé : `O_CREAT` ne l'applique qu'à
    la CRÉATION, si bien qu'un fichier déjà là sous un mode large le garderait,
    et le journal deviendrait lisible par tout compte de la machine. `fchmod`
    sur le descripteur ouvert le corrige sans fenêtre.

    SANS SUIVRE DE LIEN. Le dossier peut être partagé : un autre compte y pose
    ce NOM en lien vers un fichier qu'on a le droit d'écrire, et l'ouverture le
    TRONQUERAIT avant d'y écrire.

    UNE SORTIE VIDE S'ÉCRIT QUAND MÊME : qu'une étape n'ait rien imprimé est un
    fait, et un fichier absent se lirait comme une étape qui n'a pas joué.
    """
    if not (chemin or "").strip():
        return "aucun journal à déposer"
    try:
        os.makedirs(os.path.dirname(chemin), mode=0o700, exist_ok=True)
        descripteur = os.open(
            chemin,
            os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW,
            0o600,
        )
        os.fchmod(descripteur, 0o600)
        with os.fdopen(descripteur, "w", encoding="utf-8") as tenu:
            tenu.write(expurge(texte or "", secret))
    except OSError as souci:
        return f"{os.path.basename(chemin)} : {souci.strerror or souci}"
    return ""


def recette_seule(sortie):
    """L'échec dont `sortie` témoigne est-il celui de la SEULE recette ?

    Vrai quand une ligne s'ouvre sur `MARQUE_RECETTE` : le moteur ne l'imprime
    qu'après avoir bâti et déployé sans faute, puisqu'il s'arrête à la première
    étape en échec. Sans la marque, l'échec est celui de la construction.
    """
    return any(
        ligne.lstrip().startswith(MARQUE_RECETTE)
        for ligne in (sortie or "").splitlines()
    )


# LES VERDICTS QUE LA RECETTE DU MOTEUR DOIT AU MOINS DÉCLARER, parce que le
# banc pose ce qu'ils jugent. Le banc exige « OK » de TOUS ceux qu'elle
# déclare : le moteur rend « SANS OBJET » ou « À CONFIRMER » quand il ne peut
# pas conclure — légitime chez un exploitant, dont le compte d'amorçage a
# changé de secret ; pas sur une flotte que le banc vient de faire naître avec
# tout ce que ces verdicts demandent. Un verdict ABSENT compte aussi : le jeu
# qui le porte n'a pas tourné.
VERDICTS_EXIGES = (
    "✔ Prometheus",
    "✔ Endpoints HTTPS",
    "✔ Identité fédérée",
    "✔ Clients OIDC",
    "✔ Compte de l'annuaire",
)


def verdicts_de_recette(sortie):
    """{titre de tâche: [message, …]} de chaque tâche « ✔ » de la sortie.

    LU DANS LA SORTIE D'ANSIBLE TELLE QU'ELLE S'IMPRIME : l'en-tête de tâche,
    puis une ligne `"msg": "…"` par hôte, chaîne JSON qu'on décode.
    """
    verdicts, courant = {}, None
    for ligne in (sortie or "").splitlines():
        tache = re.match(r"^TASK \[(.*)\]", ligne)
        if tache:
            courant = (
                tache.group(1) if tache.group(1).startswith("✔") else None
            )
            if courant:
                verdicts.setdefault(courant, [])
            continue
        message = re.match(r'^\s*"msg": (".*")\s*,?\s*$', ligne)
        if courant and message:
            try:
                verdicts[courant].append(json.loads(message.group(1)))
            except ValueError:
                verdicts[courant].append(message.group(1))
    return verdicts


def verdicts_exigibles(moteur, exiges=VERDICTS_EXIGES):
    """Les verdicts que la recette du moteur déclare, tous exigés « OK ».

    LUS DANS SA RECETTE, pas supposés : un moteur plus ancien ne juge pas
    tout ce que le banc pose, et exiger un verdict qu'il ne sait pas rendre
    ferait échouer chaque lancement sur l'outil, pas sur la flotte. Un verdict
    qu'il DÉCLARE et ne rend pas reste un échec. Recette illisible : `exiges`.
    """
    try:
        with open(
            os.path.join(moteur, "playbooks", "valider.yml"), encoding="utf-8"
        ) as lu:
            texte = lu.read()
    except OSError:
        return tuple(exiges)
    return tuple(
        dict.fromkeys(
            re.findall(r'^\s*-?\s*name:\s*"(✔[^"]*)"', texte, re.MULTILINE)
        )
    )


def exigences_non_tenues(sortie, exiges=VERDICTS_EXIGES):
    """Les verdicts exigés qui manquent ou ne disent pas « OK », nommés."""
    verdicts = verdicts_de_recette(sortie)
    manques = []
    for titre in exiges:
        messages = verdicts.get(titre)
        if not messages:
            manques.append(f"{titre} : absent de la recette")
            continue
        manques += [
            f"{titre} : {m[:160]}"
            for m in messages
            if not m.lstrip().startswith("OK")
        ]
    return manques


def joue_une_etape(
    moteur, env, etape, passe="", secret="", dire=print, recettes=None
):
    """Joue une cible du moteur et LIT son verdict. Rend le souci, ou « ».

    LE VERDICT SE LIT, code ET sortie : plusieurs gestes du moteur rendent zéro
    en ayant trouvé un écart, et un appelant qui ne lirait que le code
    annoncerait une réussite qui n'a pas eu lieu.

    UNE RECETTE NON TENUE N'ARRÊTE PAS LA BOUCLE quand l'appelant tend
    `recettes` : la flotte est bâtie et déployée, et la raser reste dû. La cause
    y est ajoutée, l'étape rend « », et c'est à l'appelant de rendre le verdict
    qui la nomme. Sans `recettes`, tout échec reste un souci. Est une recette
    l'étape marquée telle, ou l'échec qui suit la marque du moteur.
    """
    argv = runner_du_banc().cible(
        moteur, etape.cible, etape.variables, confirmer=etape.confirmer
    )
    dire(f"    {runner_du_banc().cite(argv)}")
    vu = runner_du_banc().jouer(argv, env=env, cwd=moteur, delai=DELAI_ETAPE)
    # DÉPOSÉ QUE L'ÉTAPE PASSE OU NON. Une étape verte ne dit rien d'elle-même,
    # et ce qu'elle a fait n'existe qu'au moment où elle le fait : garder la
    # sortie du seul échec oblige à rejouer une boucle d'une heure pour
    # répondre à « qu'a-t-elle posé, au juste ».
    #
    # UN JOURNAL PERDU NE PERD PAS LE LANCEMENT : on le dit et on continue.
    souci = ecrit_le_journal(
        chemin_journal(passe, etape.cible), vu.sortie, secret
    )
    if souci:
        dire(f"      journal non déposé : {souci}")
    # UNE RECETTE VERTE QUI N'A PAS JUGÉ ce que le banc a posé ne tient pas :
    # ses verdicts exigés passent par la même porte qu'un échec de recette.
    manques = (
        exigences_non_tenues(vu.sortie, verdicts_exigibles(moteur))
        if etape.recette
        else []
    )
    if vu.code == 0 and manques and recettes is not None:
        souci = f"make {etape.cible} : " + " ; ".join(manques)
        recettes.append(souci)
        dire(f"      recette non tenue — {souci}")
        return ""
    if vu.code != 0:
        souci = f"make {etape.cible} : {cause_de_l_echec(vu.sortie)}"
        if recettes is not None and (
            etape.recette or recette_seule(vu.sortie)
        ):
            recettes.append(souci)
            dire(f"      recette non tenue — {souci}")
            return ""
        return souci
    # LA RECETTE REJOUÉE QUI TIENT REMPLACE CELLES D'AVANT dans la même passe :
    # elle juge la même flotte, et plus complètement, puisque la sauvegarde
    # immédiate lui a donné l'instantané qui manquait. Ce qui est remplacé est
    # DIT, jamais tu.
    if etape.recette and recettes:
        for ancienne in recettes:
            dire(f"      remplacée par la recette rejouée — {ancienne}")
        recettes.clear()
    return ""


def route_les_zones(moteur, mesures, chantier, env, dire=print):
    """Pose une interface routée par zone du plan. Rend le souci, ou « ».

    DÉRIVÉE DE L'INVENTAIRE QUI VIENT D'ÊTRE APPLIQUÉ, jamais recalculée : c'est
    le moteur qui tire l'étiquette et la passerelle de chaque zone du seul index
    du plan.
    """
    zones = zones_a_router(lit_inventaire(chemin_inventaire(moteur)))
    if zones is None:
        return "l'inventaire généré ne s'est pas lu"
    if not zones:
        return (
            "l'inventaire n'a aucun hôte actif : rien à router, rien à bâtir"
        )
    souci = chantier.nomme(zones=tuple(z.vlan for z in zones))
    if souci:
        return souci
    for zone in zones:
        dire(f"    interface routée {mesures.pont}.{zone.vlan} → {zone.cidr}")
        fait = joue_sur(
            mesures.terrain,
            cmds_svi(zone, mesures.pont, mesures.uplink),
            mesures.elevation,
        )
        if not fait.reussi:
            return (
                f"la zone {zone.vlan} n'est pas routée :"
                f" {fait.sortie.strip()[-200:]}"
            )
    return ""


def plan(passes, terrain, batir=False, garder=False, erplibre=""):
    """Les étapes, dans l'ordre, avec la durée annoncée de chacune.

    `garder` : le rasage final de la dernière passe est annoncé SAUTÉ.
    `erplibre` : l'hôte ERPLibre et sa voie sont annoncés.

    IMPRIMÉ AVANT TOUTE CRÉATION, et c'est la règle de ce dossier : un plan
    qu'on lit après coup ne sert plus à décider.

    UNE DURÉE ANNONCÉE LE DIT. Les deux gestes d'inventaire sont chronométrés ;
    la reconstruction et le rasage ne le sont pas encore, et un plan qui les
    donnerait du même ton promettrait un temps que personne n'a relevé.
    """
    etapes = [
        (f"terrain : {terrain or '(aucun)'}", ""),
        (f"underlay du banc : {UNDERLAY_BANC}", "~20 s"),
        (f"locataire du banc : {ECOSYSTEME}", "~20 s"),
        # LES LIENS AVANT LES CLÉS, parce que le moteur nomme la clé de la voûte
        # de l'hébergeur en RÉSOLVANT le lien. Sans lui, il ne la nomme pas.
        (f"les {len(LIENS)} liens du moteur", "~1 s"),
        (f"les {len(LIENS)} clés de voûte", "~1 s"),
        ("pont du banc, conscient des VLAN", "~30 s"),
        # APRÈS l'inventaire dans le temps, mais annoncé ici : les zones à
        # router se DÉRIVENT de l'inventaire généré, donc le plan ne peut pas
        # les nommer avant de l'avoir. Il dit ce qu'il fera, pas combien.
        ("une interface routée par zone du plan", "~10 s"),
        ("utilisateur d'API et son jeton", "~10 s"),
    ]
    if erplibre:
        etapes.append(
            (
                f"hôte ERPLibre {HOTE_ERPLIBRE} : voie « {erplibre} »,"
                " installé et jugé après chaque reconstruction",
                "~1 h annoncé",
            )
        )
    etapes += [
        (
            "gabarit doré : bâti sans écran s'il est absent"
            if batir
            else "gabarit doré : mesuré (--batir-gabarit le bâtit)",
            "~25 min annoncé" if batir else "~5 s",
        ),
    ]
    for passe in passes or ():
        ou = (
            "par l'environnement"
            if passe == PASSE_ENV
            else "par la voûte, chemin de todo"
        )
        etapes.append((f"passe « {passe} » — {ou}", ""))
        etapes += [
            (
                f"  make {etape.cible}"
                + ("  (écrit)" if etape.confirmer else ""),
                etape.duree + ("" if etape.mesuree else " annoncé"),
            )
            for etape in ETAPES_BOUCLE
            if etape.cible != "raser"
        ]
        etapes.append(
            (
                "  reprise : sauvegarde, rasage sauf "
                f"{HOTE_SAUVEGARDE}, reconstruction restaurée, témoins",
                "~50 min annoncé",
            )
        )
        if passe_gardee(garder, passe, passes):
            etapes.append(
                ("  rasage final sauté : la flotte reste debout", "")
            )
            continue
        etapes += [
            (
                f"  make {etape.cible}"
                + ("  (écrit)" if etape.confirmer else ""),
                etape.duree + ("" if etape.mesuree else " annoncé"),
            )
            for etape in ETAPES_BOUCLE
            if etape.cible == "raser"
        ]
    return tuple(etapes)


def chemin_empreinte(base=""):
    """Où le banc note ce qu'il a posé.

    Le dossier du labo, partagé avec les rapports des descentes : ce qui se
    défait se cherche à un seul endroit.
    """
    racine = base or os.path.join(os.path.expanduser("~"), ".erplibre")
    return os.path.join(racine, "longtest", "setops_banc.json")


def dire_plan(passes, terrain, batir=False, garder=False, erplibre=""):
    """Imprime le plan. Rien n'est créé par cette fonction."""
    print("── le plan ──")
    for quoi, duree in plan(passes, terrain, batir, garder, erplibre):
        print(f"  {quoi}" + (f"   ({duree})" if duree else ""))


def dire_manquants(prealables):
    """Imprime ce qui manque, en distinguant l'absent de l'illisible."""
    for vu in manquants(prealables):
        marque = "✗" if vu.tenu is False else "?"
        print(f"  {marque} {vu.quoi}" + (f" — {vu.dit}" if vu.dit else ""))


def principal(argv=None):
    """La CLI du banc. Rend un code du vocabulaire clos."""
    import argparse

    analyseur = argparse.ArgumentParser(description=__doc__)
    analyseur.add_argument("--dry-run", action="store_true")
    analyseur.add_argument("--detruire", action="store_true")
    analyseur.add_argument(
        "--terrain",
        default="",
        help="l'alias ssh de la grappe jetable ; déduit du dernier étage posé",
    )
    analyseur.add_argument(
        "--passe",
        choices=PASSES,
        action="append",
        help="la passe à jouer ; les deux dans l'ordre si l'on n'en dit aucune",
    )
    analyseur.add_argument(
        "--batir-gabarit",
        action="store_true",
        help="bâtir le gabarit doré s'il est ABSENT ; jamais le remplacer",
    )
    analyseur.add_argument(
        "--erplibre",
        choices=VOIES_ERPLIBRE,
        default="",
        help="ajouter l'hôte ERPLibre, par cette voie (une par lancement)",
    )
    analyseur.add_argument(
        "--garder-la-flotte",
        action="store_true",
        help="ne pas raser la flotte à la fin de la DERNIÈRE passe",
    )
    analyseur.add_argument(
        "--rapport",
        action="store_true",
        help="relire le rapport du dernier lancement ; rien n'est créé",
    )
    analyseur.add_argument(
        "--planifier",
        default="",
        metavar="HH:MM",
        help="lancer le banc chaque nuit à cette heure (minuteur de session)",
    )
    analyseur.add_argument(
        "--deplanifier",
        action="store_true",
        help="retirer le lancement planifié",
    )
    args = analyseur.parse_args(argv)
    passes = tuple(args.passe) if args.passe else PASSES

    if args.rapport:
        return relis_le_rapport()
    if args.deplanifier:
        return deplanifie()
    if args.detruire:
        return defaire(args.dry_run)

    terrain = args.terrain.strip() or terrain_deduit()
    if args.planifier:
        return planifie(args.planifier, terrain)
    dire_plan(
        passes,
        terrain,
        args.batir_gabarit,
        args.garder_la_flotte,
        args.erplibre,
    )
    if args.dry_run:
        return SORTIE_OK

    # LA SORTIE EST DOUBLÉE DANS UN TAMPON : le rapport de fin en garde la
    # queue, qui porte le verdict et sa cause, pour qu'un lancement de nuit se
    # relise le matin sans rouvrir son journal.
    import io
    import sys
    import time
    from contextlib import redirect_stdout

    debut = time.time()
    tampon = io.StringIO()
    with redirect_stdout(Double(sys.stdout, tampon)):
        code = lance(args, passes, terrain)
    souci = ecrit_le_journal(
        chemin_rapport(),
        texte_rapport(
            debut,
            time.time(),
            code,
            terrain,
            passes,
            tampon.getvalue(),
            {p: verdicts_de_la_passe(p, debut) for p in passes},
        ),
    )
    if souci:
        print(f"  rapport non déposé : {souci}")
    return code


def lance(args, passes, terrain):
    """Le lancement réel, de la mesure du terrain au verdict. Rend un code
    du vocabulaire clos."""
    # UN SEUL BANC À LA FOIS, ni pendant une autre épreuve longue : deux
    # lancements poseraient le même pont et raseraient la même flotte, et un
    # lancement de nuit tomberait sur celui qu'on a lancé à la main.
    autres = autres_epreuves()
    if autres is None or autres:
        print(
            "\n  ⛔ une autre épreuve longue tourne"
            f" ({autres if autres else 'verrou illisible'}) : rien n'est lancé."
        )
        return SORTIE_OUTILLAGE

    moteur = moteur_du_banc()
    if not moteur:
        print("\n  ⛔ le moteur n'est pas là : voir l'écran d'état de todo.")
        return SORTIE_OUTILLAGE

    # LES PRÉALABLES SONT TOUS DITS, tenus compris. Ne montrer que ce qui
    # manque laisse croire que le reste n'a pas été regardé, et c'est justement
    # ce qu'on veut pouvoir relire après coup.
    print("\n── les préalables ──")
    mesures = mesure_le_terrain(moteur, terrain)
    vus = prealables(mesures)
    for prealable in vus:
        marque = (
            "✓"
            if prealable.tenu
            else ("✗" if prealable.tenu is False else "?")
        )
        print(f"  {marque} {prealable.quoi}")
        if prealable.dit:
            print(f"      {prealable.dit}")
    if juge(vus) != SORTIE_OK:
        print("\n  rien n'a été tenté.")
        return SORTIE_OUTILLAGE

    print("\n── la pose ──")
    chantier = Chantier(terrain)
    souci, secret = pose_le_banc(
        moteur, mesures, chantier, erplibre=args.erplibre or ""
    )
    if souci:
        # EXPURGÉ, comme tout ce que le banc montre : la plainte d'un outil cite
        # parfois ce qu'il a reçu, et ce qu'il a reçu est le secret.
        print(f"\n  ⛔ {expurge(souci, secret)}")
        print(f"     ce qui est posé est nommé dans {chantier.chemin}")
        return SORTIE_NON_CONCLUANTE

    # LE GABARIT EST EXIGÉ ICI, le site debout : c'est lui qui rend sa
    # préparation possible. Refuser maintenant laisse la pose en place, que
    # `--detruire` reprend, et rend NON_CONCLUANTE — la boucle n'a pas joué.
    print("\n── le gabarit ──")
    vu = mesure_le_gabarit(terrain, mesures.elevation)
    if gabarit_a_batir(vu.etat, args.batir_gabarit):
        print("  · absent : bâti sans écran")
        souci = batit_le_gabarit(moteur, mesures)
        if souci:
            print(f"\n  ⛔ {souci}")
            print(f"     ce qui est posé est nommé dans {chantier.chemin}")
            return SORTIE_NON_CONCLUANTE
        vu = mesure_le_gabarit(terrain, mesures.elevation)
    exige = exigence_du_gabarit(vu.etat)
    marque = "✓" if exige.tenu else ("✗" if exige.tenu is False else "?")
    print(f"  {marque} {exige.quoi}")
    if exige.dit:
        print(f"      {exige.dit}")
    verdict = juge_le_gabarit(exige)
    if verdict != SORTIE_OK:
        print("\n  ⛔ la boucle clone ce gabarit : sans lui elle ne part pas.")
        print(f"     ce qui est posé est nommé dans {chantier.chemin}")
        return verdict

    # LE PLACEMENT NOMME CE VMID-LÀ, celui que le nom vient de trouver et que
    # la conformité vient de valider. C'est le clonage du moteur qui le lit.
    souci = ecrit_le_placement(moteur, mesures, vu.vmid)
    if souci:
        print(f"\n  ⛔ {souci}")
        print(f"     ce qui est posé est nommé dans {chantier.chemin}")
        return SORTIE_NON_CONCLUANTE
    print(f"  · placement : le gabarit est en {vu.vmid}")
    # DIT AVANT, PAS APRÈS. La boucle dure une heure : savoir où regarder
    # pendant qu'elle tourne vaut mieux que l'apprendre une fois finie.
    print(f"  · sorties du moteur : {dossier_journal()}")

    recettes = []
    with VeilleDuCache(mesures.terrain, mesures.elevation):
        for passe in passes:
            print(f"\n── passe « {passe} » ──")
            souci = joue_une_passe(
                moteur,
                mesures,
                chantier,
                passe,
                secret,
                recettes=recettes,
                garder=passe_gardee(args.garder_la_flotte, passe, passes),
                erplibre=args.erplibre or "",
            )
            if souci:
                print(f"\n  ⛔ {expurge(souci, secret)}")
                print(f"     ce qui est posé est nommé dans {chantier.chemin}")
                return SORTIE_NON_CONCLUANTE

    print(f"\n  ✓ le banc est allé au bout des {len(passes)} passe(s).")
    print(f"     défaire : {os.path.basename(__file__)} --detruire")
    return verdict_des_recettes(recettes, secret)


def passe_gardee(garder, passe, passes):
    """Vrai si `passe` doit laisser sa flotte debout.

    SEULE LA DERNIÈRE la garde : la passe suivante rebâtit de zéro, et elle ne
    le peut que sur une flotte rasée. `garder` doit valoir exactement True.
    """
    return garder is True and bool(passes) and passe == passes[-1]


class Double:
    """Un flux qui écrit à deux endroits : la sortie réelle et un tampon."""

    def __init__(self, reel, tampon):
        self.reel, self.tampon = reel, tampon

    def write(self, texte):
        self.tampon.write(texte)
        return self.reel.write(texte)

    def flush(self):
        self.reel.flush()


def autres_epreuves():
    """Les PID des autres épreuves longues vivantes, ou None si le verrou ne
    se lit pas. NE PAS SAVOIR N'EST PAS UNE PERMISSION."""
    import sys

    chemin = os.path.join(RACINE, "long_test")
    if chemin not in sys.path:
        sys.path.insert(0, chemin)
    try:
        import descente
    except ImportError:
        return None
    return descente.autre_descente()


# LE RAPPORT DU DERNIER LANCEMENT, à côté des journaux de ses étapes : ce
# qu'un lancement de nuit a prouvé se relit le matin, sans rouvrir la sortie.
RAPPORT = "banc-rapport.txt"
NOMS_DES_CODES = {
    SORTIE_OK: "OK",
    SORTIE_OUTILLAGE: "OUTILLAGE (rien n'a été tenté)",
    SORTIE_NON_CONCLUANTE: "NON CONCLUANTE (la boucle n'a pas abouti)",
    SORTIE_RECETTE: "RECETTE NON TENUE",
}
# Combien de lignes de la fin de la sortie le rapport garde.
QUEUE_RAPPORT = 25


def chemin_rapport(base=""):
    """Où le banc dépose le rapport de son dernier lancement."""
    return os.path.join(dossier_journal(base), RAPPORT)


def verdicts_de_la_passe(passe, depuis=0.0):
    """Les verdicts de la recette jouée dans `passe` DEPUIS `depuis`, ou {}.

    UN JOURNAL PLUS ANCIEN N'EST PAS CE LANCEMENT : il appartient à un
    lancement précédent, et ses « OK » se liraient comme ceux d'une recette
    que celui-ci n'a jamais atteinte.
    """
    chemin = chemin_journal(passe, "valider")
    try:
        if os.path.getmtime(chemin) < depuis:
            return {}
        with open(chemin, encoding="utf-8") as lu:
            return verdicts_de_recette(lu.read())
    except OSError:
        return {}


def texte_rapport(debut, fin, code, terrain, passes, sortie, verdicts):
    """Le rapport d'un lancement : quand, où, le code, les verdicts de
    chaque passe, et la fin de la sortie, qui porte la cause."""
    import time

    def heure(t):
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))

    minutes = max(0, int((fin - debut) // 60))
    lignes = [
        f"Banc Set-OPS — {heure(debut)} → {heure(fin)} ({minutes} min)",
        f"Terrain : {terrain or '(aucun)'} ; passes : {', '.join(passes)}",
        f"Code : {code} — {NOMS_DES_CODES.get(code, 'inconnu')}",
        "",
        "── verdicts de la recette ──",
    ]
    for passe in passes:
        lignes.append(f"passe « {passe} » :")
        messages = verdicts.get(passe) or {}
        if not messages:
            lignes.append("  (aucune recette lue)")
        for titre, liste in messages.items():
            lignes += [f"  {titre} : {m}" for m in liste]
    lignes += ["", "── fin de la sortie ──"]
    lignes += (sortie or "").rstrip().splitlines()[-QUEUE_RAPPORT:]
    return "\n".join(lignes) + "\n"


def relis_le_rapport():
    """Imprime le rapport du dernier lancement. Rien n'est créé."""
    try:
        with open(chemin_rapport(), encoding="utf-8") as lu:
            print(lu.read(), end="")
    except FileNotFoundError:
        print("  aucun lancement n'a encore déposé de rapport.")
        return SORTIE_OK
    except OSError as souci:
        print(f"  ⛔ rapport illisible : {souci.strerror}")
        return SORTIE_OUTILLAGE
    return SORTIE_OK


# LE LANCEMENT PLANIFIÉ : un minuteur systemd DE SESSION, au nom de
# l'exploitant, qui lance le banc chaque nuit. De session et non du système :
# le banc tourne avec les clés et les voûtes de l'exploitant, et un service
# du système n'y aurait pas accès. Le terrain est FIGÉ à la planification :
# déduit à chaque nuit, il pourrait changer sans que personne l'ait choisi.
UNITE_BANC = "setops-banc"
FORME_HEURE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def dossier_unites(base=""):
    """Où vivent les unités systemd de session de l'exploitant."""
    return os.path.join(
        base or os.path.expanduser("~"), ".config", "systemd", "user"
    )


def texte_service(racine, python, terrain, journal):
    """L'unité qui lance le banc, ou « » sans terrain.

    `--batir-gabarit` : une nuit qui trouve le gabarit absent le rebâtit
    plutôt que de s'arrêter à la porte. La sortie s'ajoute à un journal à
    côté des autres ; le rapport du lancement, lui, est écrasé à chaque fois.
    """
    if not (terrain or "").strip():
        return ""
    banc = os.path.join(racine, "long_test", "setops_banc.py")
    cible = shlex.quote(terrain.strip())
    return f"""[Unit]
Description=Banc du moteur Set-OPS (lancement planifié)

[Service]
Type=oneshot
WorkingDirectory={racine}
Environment=PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
ExecStart={python} {banc} --terrain {cible} --batir-gabarit
StandardOutput=append:{os.path.join(journal, "banc-planifie.log")}
StandardError=inherit
"""


def texte_minuteur(heure):
    """Le minuteur quotidien à `heure` (HH:MM), ou « » si elle ne se lit pas.

    `Persistent=false` : une nuit manquée — poste éteint — ne se rattrape pas
    au réveil, au moment où l'exploitant reprend la main sur le terrain.
    """
    if not FORME_HEURE.match((heure or "").strip()):
        return ""
    return f"""[Unit]
Description=Banc du moteur Set-OPS, chaque nuit

[Timer]
OnCalendar=*-*-* {heure.strip()}:00
Persistent=false

[Install]
WantedBy=timers.target
"""


def planifie(heure, terrain, base="", systemctl=None):
    """Pose et active le lancement planifié. Rend un code."""
    import sys

    service = texte_service(
        RACINE, sys.executable, terrain, dossier_journal(base)
    )
    minuteur = texte_minuteur(heure)
    if not service or not minuteur:
        print(
            "  ⛔ une heure HH:MM et un terrain sont exigés"
            f" (heure « {heure} », terrain « {terrain or '?'} »)."
        )
        return SORTIE_OUTILLAGE
    dossier = dossier_unites(base)
    try:
        os.makedirs(dossier, exist_ok=True)
        os.makedirs(dossier_journal(base), mode=0o700, exist_ok=True)
    except OSError as souci:
        print(f"  ⛔ {dossier} : {souci.strerror}")
        return SORTIE_OUTILLAGE
    for nom, texte in (
        (f"{UNITE_BANC}.service", service),
        (f"{UNITE_BANC}.timer", minuteur),
    ):
        souci = _ecrit(os.path.join(dossier, nom), texte)
        if souci:
            print(f"  ⛔ {souci}")
            return SORTIE_OUTILLAGE
    jouer = systemctl or _systemctl_de_session
    for gestes in (
        ("daemon-reload",),
        ("enable", "--now", f"{UNITE_BANC}.timer"),
    ):
        code, sortie = jouer(gestes)
        if code != 0:
            print(
                f"  ⛔ systemctl --user {' '.join(gestes)} : {sortie.strip()}"
            )
            return SORTIE_OUTILLAGE
    print(
        f"  ✓ le banc se lancera chaque nuit à {heure.strip()}, sur"
        f" « {terrain} »."
    )
    # UNE SESSION FERMÉE ARRÊTE LES MINUTEURS DE SESSION, sauf si l'exploitant
    # demeure : c'est à lui de l'accepter, le banc ne le pose pas.
    print(
        "    sans « loginctl enable-linger », il ne tourne que pendant une"
        " session ouverte."
    )
    return SORTIE_OK


def deplanifie(base="", systemctl=None):
    """Retire le lancement planifié. Rend un code. Absent, rien à faire."""
    jouer = systemctl or _systemctl_de_session
    # Verdict ignoré : un minuteur déjà absent ne se désactive pas, et c'est
    # le retrait des fichiers qui décide.
    jouer(("disable", "--now", f"{UNITE_BANC}.timer"))
    for nom in (f"{UNITE_BANC}.service", f"{UNITE_BANC}.timer"):
        try:
            os.remove(os.path.join(dossier_unites(base), nom))
        except FileNotFoundError:
            pass
        except OSError as souci:
            print(f"  ⛔ {nom} : {souci.strerror}")
            return SORTIE_OUTILLAGE
    # Verdict ignoré : les fichiers sont retirés, systemd les oubliera au
    # plus tard à la prochaine session.
    jouer(("daemon-reload",))
    print("  ✓ plus aucun lancement planifié.")
    return SORTIE_OK


def _systemctl_de_session(gestes):
    """(code, sortie) de `systemctl --user <gestes>`."""
    vu = runner_du_banc().jouer(
        ("systemctl", "--user") + tuple(gestes), delai=60
    )
    return vu.code, vu.sortie or ""


def verdict_des_recettes(recettes, secret="", dire=print):
    """Le code de sortie que les recettes non tenues commandent.

    NOMMÉES, PAS COMPTÉES : « la recette n'a pas tenu » sans dire laquelle
    renvoie au journal, alors que la cause est déjà là.
    """
    if not recettes:
        return SORTIE_OK
    dire(
        # « rasée » n'y est pas : une flotte gardée debout ne l'est pas, et
        # le rasage est dit par la passe elle-même.
        "\n  ⚠ bâtie et déployée — mais la recette du moteur n'a pas tenu :"
    )
    for recette in recettes:
        dire(f"     · {expurge(recette, secret)}")
    return SORTIE_RECETTE


def terrain_deduit():
    """Le terrain que le dernier étage posé par le labo offre, ou « »."""
    import sys

    if RACINE not in sys.path:
        sys.path.insert(0, RACINE)
    chemin = os.path.join(RACINE, "long_test")
    if chemin not in sys.path:
        sys.path.insert(0, chemin)
    try:
        import descente
    except ImportError:
        return ""
    return terrain_par_defaut(
        descente.dernier_rapport("deep_proxmox", "deep-pve")
    )


def lit_nom_vm(sortie):
    """Le nom que `qm config` donne à cette VM, ou « ».

    « » dit « pas su lire », et l'appariement du nom REFUSE alors l'effacement :
    un VMID se réattribue, et effacer sans avoir lu le nom détruirait le travail
    de quelqu'un d'autre.
    """
    for ligne in (sortie or "").splitlines():
        if ligne.startswith("name:"):
            return ligne.split(":", 1)[1].strip()
    return ""


def cmds_utilisateurs():
    """La commande qui nomme les utilisateurs que la grappe connaît."""
    return ["pveum user list --output-format json"]


def lit_utilisateurs(sortie):
    """Les identifiants d'utilisateur que la grappe déclare, ou None.

    Fermé par défaut : ce qui n'est pas une liste d'objets identifiés fait
    refuser toute la lecture. Une lecture qui conclurait à tort « il n'est pas
    là » laisserait sur la grappe un compte d'ADMINISTRATION que le banc croit
    avoir retiré.
    """
    lu = _json_liste(sortie)
    if lu is None:
        return None
    vus = []
    for entree in lu:
        if not isinstance(entree, dict):
            return None
        nom = entree.get("userid")
        if not isinstance(nom, str) or not nom.strip():
            return None
        vus.append(nom.strip())
    return tuple(vus)


def cmds_effacer_api(utilisateur=UTILISATEUR_API):
    """La commande qui retire l'utilisateur d'API et, avec lui, son jeton.

    Retirer l'utilisateur emporte ses jetons et ses entrées de contrôle d'accès :
    les retirer séparément laisserait, si l'un des gestes échouait, un compte
    d'administration sur une grappe que le banc croit avoir quittée.
    """
    return [f"pveum user delete {shlex.quote(utilisateur)}"]


def api_a_retirer(presents, utilisateur):
    """Ce compte d'API est-il à retirer ? None si on ne sait pas.

    SÉPARÉE DU GESTE pour être éprouvable sans grappe : c'est la seule décision
    de la défaite dont l'erreur laisse un ACCÈS OUVERT, et une décision qu'on ne
    peut éprouver que contre une machine n'est pas éprouvée.

    None n'est pas False. « La grappe n'a pas dit ses comptes » et « le compte
    n'y est plus » commandent des suites opposées : la première laisse un souci,
    la seconde est une réussite.
    """
    if presents is None:
        return None
    return (utilisateur or "") in presents


def defait_un_geste(geste, moteur, elevation, dire=print):
    """Défait un geste. Rend le souci, ou « ». Ne lève jamais.

    TOLÈRE L'ABSENCE. L'empreinte nomme AVANT que la pose ait lieu : un nom sans
    objet est donc le cas normal d'une pose interrompue, et non une panne. Ce qui
    n'est PAS toléré est d'effacer autre chose que ce qui est nommé.

    LE RÉSEAU MASQUÉ PART AVEC LA STROPHE. La descente d'une interface joue son
    `post-down`, qui retire la règle de traduction d'adresses : la nommer une
    seconde fois ici la ferait dériver de la strophe.
    """
    genre, vise = geste.genre, geste.vise

    if genre == VM:
        if not vmid_lisible(vise):
            return f"« {vise} » n'est pas un VMID : rien n'est effacé"
        vu = joue_sur(geste.terrain, cmds_config_vm(vise), elevation)
        if not vu.reussi:
            # Une VM déjà absente n'est pas une panne : `qm config` échoue, et
            # il n'y a rien à effacer.
            return ""
        if not effacable(geste.nom, lit_nom_vm(vu.sortie)):
            return (
                f"la VM {vise} ne porte plus le nom « {geste.nom} » :"
                " rien n'est effacé"
            )
        fait = joue_sur(
            geste.terrain, cmds_effacer_vm(vise, geste.nom), elevation
        )
        return "" if fait.reussi else f"la VM {vise} n'a pas été effacée"

    if genre in (SVI, PONT):
        cmds = interface_teardown_cmds_du_banc(vise)
        fait = joue_sur(geste.terrain, cmds, elevation)
        return "" if fait.reussi else f"l'interface {vise} n'a pas été retirée"

    if genre == API:
        # ON DEMANDE D'ABORD S'IL EST LÀ, et ce n'est pas du zèle : un
        # utilisateur déjà absent fait échouer la commande exactement comme un
        # vrai refus. Confondre les deux ferait annoncer une défaite complète
        # alors qu'un compte d'ADMINISTRATION, et le jeton qui va avec, restent
        # sur la grappe — c'est le seul geste de cette liste dont l'échec
        # silencieux laisse un accès ouvert.
        vu = joue_sur(geste.terrain, cmds_utilisateurs(), elevation)
        a_retirer = api_a_retirer(
            lit_utilisateurs(vu.sortie) if vu.reussi else None, vise
        )
        if a_retirer is None:
            return (
                "la grappe n'a pas dit ses utilisateurs :"
                f" « {vise} » n'est pas retiré"
            )
        if not a_retirer:
            return ""
        fait = joue_sur(geste.terrain, cmds_effacer_api(vise), elevation)
        if fait.reussi:
            return ""
        return f"l'utilisateur d'API « {vise} » n'a pas été retiré"

    if genre == LIEN:
        return _retire_lien(vise)

    if genre in (ECO, UNDERLAY):
        return _retire_depot(moteur, genre)

    if genre == CLE:
        return _retire_cle(vise)

    return f"genre inconnu : {genre!r}"


def interface_teardown_cmds_du_banc(nom):
    """Les commandes qui retirent une interface, bâties par le module du dépôt."""
    import sys

    if RACINE not in sys.path:
        sys.path.insert(0, RACINE)
    from script.proxmox import proxmox_deploy as pve

    return list(pve.interface_teardown_cmds(nom))


def _retire_lien(chemin):
    """Retire un lien du moteur. N'efface QUE des liens. Rend le souci, ou « »."""
    if not lien_du_banc(chemin):
        return f"« {chemin} » n'est pas un lien du banc : rien n'est retiré"
    try:
        if not os.path.lexists(chemin):
            return ""
        if not os.path.islink(chemin):
            # NI DOSSIER NI FICHIER ORDINAIRE. Le banc ne pose QUE des liens à
            # ces deux noms : un dossier y est le checkout d'un exploitant, et
            # un fichier ordinaire y est quelque chose que personne d'ici n'a
            # écrit. Effacer l'un détruirait un plan, effacer l'autre un
            # fichier dont on ne sait rien.
            return f"« {chemin} » n'est pas un lien : rien n'est retiré"
        os.remove(chemin)
    except OSError as souci:
        return f"{chemin} : {souci.strerror or souci}"
    return ""


def _retire_depot(moteur, genre):
    """Efface l'un des deux dépôts du banc. Rend le souci, ou « ».

    LE CHEMIN EST DÉRIVÉ, pas lu dans l'empreinte : il dérive du moteur, et le
    lire d'un fichier qu'un éditeur ouvre donnerait à ce fichier le pouvoir de
    faire effacer n'importe quel dossier.
    """
    import shutil

    chemins = chemins_du_banc(moteur)
    if chemins is None:
        return "le moteur n'a pas de dossier frère : rien n'est effacé"
    _freres, site, eco = chemins
    chemin = eco if genre == ECO else site
    try:
        if not os.path.isdir(chemin):
            return ""
        shutil.rmtree(chemin)
    except OSError as souci:
        return f"{chemin} : {souci.strerror or souci}"
    return ""


def _retire_cle(chemin):
    """Efface une clé de voûte DU BANC. Rend le souci, ou « ».

    La clé sans laquelle une voûte ne s'ouvre plus : le garde de NOM est ce qui
    empêche une empreinte modifiée de faire effacer celle d'une production. Il
    est le seul garde ici, et il suffit — l'effacement ne SUIT PAS un lien, si
    bien qu'un lien posé à notre nom perd le lien et non sa cible.
    """
    if not cle_du_banc(chemin):
        return f"« {chemin} » n'est pas une clé du banc : rien n'est effacé"
    try:
        if not os.path.lexists(chemin):
            return ""
        os.remove(chemin)
    except OSError as souci:
        return f"{chemin} : {souci.strerror or souci}"
    return ""


def defaire(dry_run=False):
    """Défait ce que l'empreinte nomme, ou dit pourquoi il ne défait rien.

    REFUSE PENDANT QU'UNE AUTRE ÉPREUVE TOURNE : elle pourrait être en train de
    poser ce que celle-ci s'apprête à effacer, et l'empreinte ne serait plus à
    jour de ce qu'elle a créé.
    """
    import sys

    chemin = os.path.join(RACINE, "long_test")
    if chemin not in sys.path:
        sys.path.insert(0, chemin)
    try:
        import descente
    except ImportError:
        # NE PAS SAVOIR N'EST PAS UNE PERMISSION. Le garde protège contre
        # l'effacement de ce qu'une autre épreuve est en train de poser ; sans
        # lui, on ne détruit pas.
        print("  ⛔ le verrou des épreuves longues est illisible.")
        return SORTIE_NON_CONCLUANTE
    vivante = descente.autre_descente()
    if vivante:
        print(f"  ⛔ {vivante} tourne : rien ne sera détruit.")
        return SORTIE_NON_CONCLUANTE
    try:
        with open(chemin_empreinte(), encoding="utf-8") as tenu:
            empreinte = lit_empreinte(tenu.read())
    except FileNotFoundError:
        print("  aucune empreinte : rien à défaire.")
        return SORTIE_OK
    except OSError as souci:
        # PRÉSENTE MAIS ILLISIBLE. Rendue en succès, `--detruire` annonçait
        # qu'il n'y avait rien à défaire pendant que des VM, un gabarit, un
        # pont et un utilisateur d'API Administrator restaient sur la grappe.
        print(f"  ⛔ empreinte illisible : {souci.strerror or souci}")
        return SORTIE_NON_CONCLUANTE
    if empreinte is None:
        print(f"  ⛔ empreinte illisible : {chemin_empreinte()}")
        return SORTIE_NON_CONCLUANTE
    elevation = elevation_du_terrain(empreinte.terrain)
    gestes = a_defaire(empreinte)
    if not gestes:
        if not nous(empreinte):
            print(
                "  ⛔ cette empreinte n'est pas celle du banc : rien touché."
            )
            return SORTIE_NON_CONCLUANTE
        print("  l'empreinte ne nomme rien : rien à défaire.")
        return SORTIE_OK
    print(f"── à défaire, sur {empreinte.terrain} ──")
    for geste in gestes:
        print(f"  {geste.genre:<11} {geste.vise:<42} {geste.nom}")
    if dry_run:
        return SORTIE_OK
    if elevation not in (TEL_QUEL, ELEVE):
        # SANS ÉLÉVATION, RIEN NE SE DÉFAIT SUR LA GRAPPE, et les gestes locaux
        # partiraient quand même : l'empreinte serait alors effacée alors que le
        # pont, les interfaces et l'utilisateur d'API restent. On refuse en bloc.
        print(
            f"  ⛔ le terrain ne se joue pas ({elevation}) : rien n'est défait."
        )
        return SORTIE_NON_CONCLUANTE

    # REFUSÉ EN BLOC ET AVANT TOUT GESTE. La boucle qui suit continue sur un
    # souci : refuser au seul pont laisserait retirer les dépôts derrière lui,
    # et avec eux le moyen de raser la flotte que le refus vient de nommer.
    refus = refus_du_pont(
        empreinte.pont,
        vms_vivantes_du_pont(empreinte.terrain, empreinte.pont, elevation),
        {str(vmid) for vmid, _nom in empreinte.vms or ()},
    )
    if refus:
        print(f"  ⛔ {refus}")
        print("     rien n'est défait.")
        return SORTIE_NON_CONCLUANTE
    print()
    moteur = moteur_du_banc()
    soucis = []
    for geste in gestes:
        souci = defait_un_geste(geste, moteur, elevation)
        print(f"  {'✗' if souci else '✓'} {geste.genre:<11} {geste.nom}")
        if souci:
            print(f"      {souci}")
            soucis.append(souci)
    if soucis:
        # L'EMPREINTE RESTE. Elle nomme encore ce qui n'a pas été défait, et
        # c'est par elle qu'on y revient ; l'effacer perdrait les noms.
        print(
            f"\n  {len(soucis)} geste(s) n'ont pas abouti :"
            f" l'empreinte reste en place."
        )
        return SORTIE_NON_CONCLUANTE
    try:
        os.remove(chemin_empreinte())
    except OSError:
        # Tout est défait : une empreinte qui survit nommerait du vide, ce qui
        # se voit et ne détruit rien.
        pass
    print("\n  ✓ tout ce que l'empreinte nommait est défait.")
    return SORTIE_OK


if __name__ == "__main__":
    raise SystemExit(principal())
