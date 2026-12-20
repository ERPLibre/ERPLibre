#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Installer Apertus pour de bon, et vérifier qu'il répond.

Ce que les tests unitaires ne peuvent pas prouver. `test_assistant_apertus.py`
vérifie que les étapes sortent dans le bon ordre et que leurs commandes se
parsent ; il ne lance rien. Or ce qui casse une installation n'est pas la
syntaxe d'une commande : c'est un gestionnaire de paquets qui n'a pas le
moteur, un service qui ne démarre pas, un dépôt de quantification déplacé, un
gabarit de chat qui laisse fuir ses jetons spéciaux. Cela se mesure en
installant.

Le test tourne sur la machine locale par défaut, et sur n'importe quelle
destination ssh par `--hote`. Il ne CRÉE aucune machine : la création de VM a
ses propres tests, et la mêler ici confondrait deux échecs — celui d'un
hyperviseur et celui d'un installateur.

Le modèle par défaut est le Mini 0,5 B, le plus petit téléchargement réel de
la famille. Le but est d'exercer le chemin, pas d'éprouver le lien réseau ;
`--modele 8b-q4` demande le vrai, sciemment.

Chaque course réelle écrit un rapport,
~/.erplibre/longtest/apertus-<horodatage>.json, AVANT sa première commande,
puis à chaque étape : il dit, pour le moteur, son service, son activation au
démarrage et le modèle, si la course les a trouvés déjà là ou les a posés.
`--detruire` lit tous les rapports encore ouverts — une reprise en laisse
plusieurs —, montre ce qu'il défera et ce qu'il garde, demande « OUI », et ne
défait que ce que les courses ont posé. Sans rapport, il ne touche à rien :
rien ne prouve alors que quoi que ce soit vienne du test.

  ./long_test/apertus_install.py                     # ici, Ollama, Mini 0.5B
  ./long_test/apertus_install.py --dry-run           # le plan, rien de lancé
  ./long_test/apertus_install.py --hote <alias-ssh>  # ailleurs
  ./long_test/apertus_install.py --moteur llamacpp   # un autre moteur
  ./long_test/apertus_install.py --moteur vllm --gpu 0.5  # part de mémoire GPU
  ./long_test/apertus_install.py --ecoute reseau     # toutes les interfaces
  ./long_test/apertus_install.py --detruire          # défaire ce que la course a posé
"""

import argparse
import contextlib
import json
import os
import shlex
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RACINE)

from script.todo.assistant import apertus as apt  # noqa: E402

# Délai d'une requête de vérification, en secondes. Un modèle qui vient d'être
# chargé répond lentement au premier appel : le poids monte en mémoire pendant
# que la requête attend.
BUDGET_REPONSE = 180

# DEUX sondes, parce que le test mesure deux choses différentes et qu'une
# seule question les confondrait.
#
# La première éprouve le TUYAU : le moteur écoute, le gabarit de chat est
# appliqué, le modèle répond dans la langue qu'on lui parle. Saluer est la
# seule tâche qu'un modèle de n'importe quelle taille réussit, donc son échec
# accuse l'installation et rien d'autre. C'est elle qui décide du code de
# retour.
SONDE_TUYAU = ("Dis bonjour.", "onjour")

# La seconde éprouve le MODÈLE, et son échec n'est pas celui de l'installation.
# Une variante distillée à 0,5 milliard de paramètres parle un français correct
# et se trompe sur un calcul de deux chiffres : c'est la propriété du modèle,
# pas un défaut du tuyau. Le résultat est rapporté, et ne fait échouer que les
# variantes non distillées.
SONDE_MODELE = (
    "Combien font deux plus deux ? Réponds par un seul chiffre.",
    "4",
)

# Le rapport : ~/.erplibre/longtest/<NOM_BASE>-<horodatage>.json, le dossier et
# la forme des autres tests longs. « outil » le distingue des rapports des
# autres tests, qui partagent le dossier.
NOM_BASE = "apertus"
OUTIL = "apertus_install"
SCRIPT = os.path.basename(__file__)

# Le code d'une commande arrêtée faute d'avoir fini à temps, celui de
# timeout(1) : un code de retour à part, que le verdict nomme.
CODE_DELAI = 124

# Délais des commandes, en secondes. Une étape sans délai qui attend un miroir
# muet ou une invite invisible fige le test sans rien dire ; un délai trop
# court fait échouer une installation saine. D'où un défaut large, et plus
# large pour le paquet (vLLM tire plusieurs gigaoctets de dépendances) et pour
# le modèle (le 70B pèse plus de 40 Go).
DELAI_SONDE = 60
DELAI_ETAPE = 30 * 60
DELAIS = {
    "paquet": 60 * 60,
    "tirer": 6 * 60 * 60,
}

# Les valeurs de `--ecoute`, et l'adresse que chacune passe au moteur. Le
# test ne pose aucune clé d'API : il tourne sans coffre ni question, et une
# clé générée ici ne pourrait se ranger nulle part.
ECOUTES = {"locale": apt.ECOUTE_LOCALE, "reseau": apt.ECOUTE_RESEAU}

# Le tunnel vers un moteur distant doit accepter une connexion dans ce délai,
# en secondes : ssh s'authentifie et ouvre sa redirection en quelques secondes,
# et ExitOnForwardFailure le fait sortir dès qu'elle est refusée.
DELAI_TUNNEL = 30

# Combien de fois, une seconde d'écart, demander au démon Ollama la liste de
# ses modèles avant de déclarer leur présence inconnue. Un démon qu'on vient
# de lancer met un instant à ouvrir son port.
ESSAIS_LISTE = 10

# Après un Ctrl-C relayé à une étape, les secondes qu'on lui laisse pour sortir
# d'elle-même avant de tuer son groupe.
GRACE_INTERRUPTION = 10

# Combien de fois, une seconde d'écart, vérifier qu'une chose défaite est bien
# partie : un serveur qui reçoit SIGTERM répond encore le temps de s'arrêter.
ESSAIS_RESTE = 10


def interrompre(proc, grace=GRACE_INTERRUPTION):
    """Relaie un Ctrl-C au groupe de `proc`, le tue s'il n'est pas sorti dans
    `grace` secondes, et récolte `proc`.

    Le Ctrl-C du terminal ne frappe que le groupe de premier plan ; une étape
    lancée dans son propre groupe ne le reçoit pas et survivrait au script,
    hors de tout rapport. Le SIGKILL final atteint aussi ce qui ignore SIGINT,
    comme une commande mise en arrière-plan par un shell non interactif.
    """
    try:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGINT)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=grace)
    finally:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        if proc.stdout:
            proc.stdout.close()


def lance(commande, montrer=True, delai=DELAI_ETAPE):
    """Une commande shell, son code et sa sortie fusionnée.

    La commande tourne dans son propre groupe de processus : à l'expiration
    de `delai`, tout le groupe est tué — le shell ET ce qu'il a lancé — et
    le code rendu est CODE_DELAI, sortie suivie du délai dépassé. Une
    interruption pendant l'attente (Ctrl-C) passe par `interrompre`, puis
    remonte : l'étape ne survit pas au script.
    """
    if montrer:
        print(f"    $ {commande}")
    try:
        proc = subprocess.Popen(
            commande,
            shell=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            process_group=0,
        )
    except OSError as souci:
        return 127, str(souci)
    try:
        sortie, _ = proc.communicate(timeout=delai)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
        try:
            sortie, _ = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            # Un descendant sorti du groupe garde le tuyau ouvert : la
            # sortie déjà lue est perdue, le verdict ne l'est pas.
            sortie = ""
        return CODE_DELAI, f"{sortie or ''}\ndélai de {delai} s dépassé"
    except BaseException:
        interrompre(proc)
        raise
    return proc.returncode, sortie or ""


def cible_de(hote):
    """La cible au format qu'attend `apertus.etapes`."""
    if not hote:
        return {
            "kind": "local",
            "destination": "",
            "host": "127.0.0.1",
            "label": "local",
        }
    return {"kind": "ssh", "destination": hote, "host": hote, "label": hote}


def port_libre():
    """Un port TCP libre de la boucle locale, choisi par le noyau."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as prise:
        prise.bind(("127.0.0.1", 0))
        return prise.getsockname()[1]


def accepte(port):
    """Vrai si 127.0.0.1:`port` accepte une connexion TCP."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def tunnel(hote, port, delai=DELAI_TUNNEL):
    """(processus, racine, erreur) pour joindre le moteur depuis ici.

    Un moteur distant écoute sur la boucle locale de SA machine : il n'est
    pas joignable d'ici sans redirection. Le test en ouvre une plutôt que de
    demander au moteur d'écouter sur toutes les interfaces, ce qui
    l'exposerait au réseau pour la durée d'un test. Sous `--ecoute reseau`,
    la sonde passe encore par le tunnel : la boucle locale fait partie de
    toutes les interfaces, et le verdict reste comparable.

    Le côté local de la redirection est un port ÉPHÉMÈRE, jamais celui du
    moteur : un moteur local sur ce port-là répondrait à la place de l'hôte
    distant, et le test réussirait pour une machine qu'il n'a pas jointe.
    `ExitOnForwardFailure` fait sortir ssh quand la redirection est refusée ;
    la racine n'est rendue qu'une fois le port local ouvert, ssh vivant.
    Sinon : (None, "", raison), le processus ssh arrêté.
    """
    if not hote:
        return None, f"http://127.0.0.1:{port}", ""
    local = port_libre()
    proc = subprocess.Popen(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "ExitOnForwardFailure=yes",
            "-N",
            "-L",
            f"{local}:127.0.0.1:{port}",
            hote,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
    )
    fin = time.monotonic() + delai
    while True:
        code = proc.poll()
        if code is not None:
            erreur = (proc.stderr.read() if proc.stderr else "") or ""
            return None, "", f"le tunnel ssh s'est fermé (code {code}) : {erreur}"
        if accepte(local):
            return proc, f"http://127.0.0.1:{local}", ""
        if time.monotonic() >= fin:
            arreter(proc)
            return None, "", f"le tunnel ssh n'accepte rien après {delai} s"
        time.sleep(0.2)


def arreter(proc):
    """Termine `proc`, et le tue s'il ne sort pas dans les 5 s."""
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def interroge(racine, reference, question):
    """Poser une question au modèle. Rend (ok, texte).

    Température nulle : le test compare une réponse, et un tirage aléatoire
    rendrait l'échec intermittent.
    """
    corps = json.dumps(
        {
            "model": reference,
            "max_tokens": 60,
            "temperature": 0,
            "messages": [{"role": "user", "content": question}],
        }
    ).encode()
    requete = urllib.request.Request(
        f"{racine}/chat/completions",
        data=corps,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(requete, timeout=BUDGET_REPONSE) as rep:
            charge = json.loads(rep.read().decode())
    except (urllib.error.URLError, OSError, ValueError) as souci:
        return False, str(souci)
    try:
        texte = charge["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return False, json.dumps(charge)[:400]
    return True, texte


# ---------------------------------------------------------------------------
# Le rapport : ce que la course a trouvé, ce qu'elle a posé.
# ---------------------------------------------------------------------------

# Statuts d'une étape au rapport. « deja_fait » : son test de complétion
# répondait oui avant qu'elle ne tourne, la course n'a rien posé. « fait » et
# « echec » : la commande a tourné. « incertain » : la présence d'avant n'a
# pas pu être lue ; la commande a tourné, mais rien ne prouve que ce qu'elle
# a laissé vienne d'elle.
DEJA_FAIT = "deja_fait"
FAIT = "fait"
ECHEC = "echec"
INCERTAIN = "incertain"


def dossier_rapports():
    return os.path.expanduser("~/.erplibre/longtest")


def ecrire_rapport(chemin, rapport):
    """Écrit `rapport` par un fichier voisin renommé : une écriture
    interrompue laisse l'ancien rapport entier, jamais tronqué."""
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    temporaire = chemin + ".tmp"
    with open(temporaire, "w", encoding="utf-8") as fh:
        json.dump(rapport, fh, indent=2)
    os.replace(temporaire, chemin)


def course_vivante(pid, proc="/proc"):
    """Le processus `pid`, autre que celui-ci, est-il ce script en cours ?

    Le PID seul ne suffit pas, les numéros se réutilisent : la ligne de
    commande, lue dans `proc`/<pid>/cmdline, doit nommer ce script.
    """
    if not pid or pid == os.getpid():
        return False
    try:
        with open(f"{proc}/{int(pid)}/cmdline", "rb") as fh:
            brut = fh.read()
    except (OSError, ValueError):
        return False
    return any(
        os.path.basename(os.fsdecode(a)) == SCRIPT for a in brut.split(b"\0") if a
    )


def etat_modele_ollama(cible, reference, essais=ESSAIS_LISTE, pause=1.0):
    """True/False : le démon Ollama de `cible` liste ou non `reference` ;
    None quand il ne répond pas après `essais` demandes."""
    commande = apt.enrobe(cible, "ollama list")
    for rang in range(essais):
        code, sortie = lance(commande, montrer=False, delai=DELAI_SONDE)
        if code == 0:
            return reference in sortie
        if rang + 1 < essais:
            time.sleep(pause)
    return None


def demarrage_ollama(cible):
    """True/False : l'unité systemd d'Ollama est activée au démarrage ou non ;
    None quand la cible ne répond pas dans les délais."""
    code, _ = lance(
        apt.enrobe(cible, "systemctl is-enabled --quiet ollama"),
        montrer=False,
        delai=DELAI_SONDE,
    )
    if code == 0:
        return True
    if code in (CODE_DELAI, 255):
        return None
    return False


def jouer(liste, depart=1, noter=None, sondes=None):
    """Les étapes dans l'ordre, arrêt à la première critique en échec.

    Rend le rang en échec, ou 0. Une étape déjà faite se saute : relancer le
    test après un succès partiel ne retélécharge rien.

    `noter(cle, statut)` reçoit le statut de chaque étape atteinte (DEJA_FAIT,
    FAIT, ECHEC, INCERTAIN), y compris de celle qu'une interruption arrête.
    `sondes[cle]()`, quand elle existe, remplace le test de complétion de
    l'étape : True = déjà fait, False = absent, None = présence inconnue,
    l'étape tourne alors et se note INCERTAIN.
    """
    noter = noter or (lambda cle, statut: None)
    sondes = sondes or {}
    total = len(liste)
    for rang, etape in enumerate(liste, 1):
        if rang < depart:
            continue
        print(f"\n  → {rang}/{total} {etape.cle}")
        incertain = False
        if etape.cle in sondes:
            present = sondes[etape.cle]()
            if present:
                print("    ⏭ déjà fait")
                noter(etape.cle, DEJA_FAIT)
                continue
            incertain = present is None
        elif etape.deja_fait:
            fait, _ = lance(etape.deja_fait, montrer=False, delai=DELAI_SONDE)
            if fait == 0:
                print("    ⏭ déjà fait")
                noter(etape.cle, DEJA_FAIT)
                continue
        delai = DELAIS.get(etape.cle, DELAI_ETAPE)
        debut = time.time()
        try:
            code, sortie = lance(etape.commande, delai=delai)
        except BaseException:
            # Interrompue en route, la commande a pu poser une partie de ce
            # qu'elle installe : le rapport le dit avant que l'arrêt remonte.
            noter(etape.cle, INCERTAIN if incertain else ECHEC)
            raise
        ecoule = int(time.time() - debut)
        if incertain:
            noter(etape.cle, INCERTAIN)
        else:
            noter(etape.cle, FAIT if code == 0 else ECHEC)
        queue = "\n".join(sortie.strip().splitlines()[-8:])
        if code == 0:
            print(f"    ✅ {ecoule} s")
            continue
        motif = f"délai de {delai} s dépassé" if code == CODE_DELAI else f"code {code}"
        if not etape.critique:
            print(f"    ⚠️  {motif}, {ecoule} s — non critique, on poursuit")
            continue
        print(f"    ⛔ {motif}, {ecoule} s")
        print("    " + queue.replace("\n", "\n    "))
        return rang
    return 0


# L'ordre où les gestes se jouent, par sorte : le modèle d'abord, puisque
# « ollama rm » parle au démon, puis le service, puis son activation.
ORDRE_GESTES = ("modele", "service", "demarrage")


@dataclass(frozen=True)
class Defaire:
    """Un geste du défaire : sa sorte (une de ORDRE_GESTES), ce qu'il retire,
    sa commande, et la commande qui répond 0 tant que la chose est encore là
    — c'est elle, et non le code du geste, qui dit si le retrait a eu lieu."""

    sorte: str
    quoi: str
    commande: str
    reste: str


def plan_defaire(rapport):
    """(gestes, gardés) d'après un rapport de course.

    `gestes` : les Defaire de ce que la course a posé, dans l'ordre où ils
    se jouent — le modèle d'abord, puisque « ollama rm » parle au démon,
    puis le service, puis son activation au démarrage. `gardés` : (chose,
    raison) de ce qui reste en place.

    Le moteur n'est jamais retiré : selon l'hôte il vient du gestionnaire de
    paquets ou de l'installateur amont, qui pose aussi un compte système et
    une unité, et il peut servir d'autres modèles. Le plan le dit.
    """
    moteur_cle = rapport.get("moteur") or ""
    if moteur_cle not in apt.MOTEURS or rapport.get("modele") not in apt.MODELES:
        return [], [("rapport", "moteur ou modèle inconnu : rien n'est défait")]
    moteur = apt.MOTEURS[moteur_cle]
    reference = rapport.get("reference") or ""
    cible = cible_de(rapport.get("hote") or "")
    etapes = rapport.get("etapes") or {}
    avant = rapport.get("avant") or {}
    # Le port que la course a retenu ; un rapport qui n'en note pas vient
    # d'une course qui servait sur le port par défaut.
    port = rapport.get("port") if type(rapport.get("port")) is int else None
    service_de = {
        e.cle: e for e in apt.etapes(moteur_cle, rapport["modele"], cible, port=port)
    }
    gestes, gardes = [], []

    paquet = etapes.get("paquet")
    if paquet == FAIT:
        gardes.append(
            (
                f"moteur {moteur.nom}",
                "posé par ce test, laissé en place : il peut servir d'autres"
                " modèles, et se retire par l'outil qui l'a installé",
            )
        )
    elif paquet == DEJA_FAIT:
        gardes.append((f"moteur {moteur.nom}", "déjà là avant le test"))
    moteur_pose = paquet == FAIT

    # Un tirage en échec ou interrompu compte comme posé : sa sonde avait
    # établi l'absence du modèle, tout ce qu'il en reste vient donc de lui.
    tirer = etapes.get("tirer")
    if tirer in (FAIT, ECHEC) and moteur_cle == "ollama":
        ref = shlex.quote(reference)
        gestes.append(
            Defaire(
                sorte="modele",
                quoi=f"modèle {reference}",
                commande=apt.enrobe(cible, f"ollama rm {ref}"),
                # Un démon muet ne prouve pas l'absence : le modèle compte
                # alors pour encore là.
                reste=apt.enrobe(
                    cible,
                    "sh -c "
                    + shlex.quote(
                        "l=$(ollama list 2>/dev/null) || exit 0;"
                        f' printf "%s\\n" "$l" | grep -qF {ref}'
                    ),
                ),
            )
        )
    elif tirer in (FAIT, ECHEC):
        gardes.append(
            (
                f"modèle {reference}",
                f"aucun retrait connu pour {moteur.nom} : ses fichiers restent"
                " dans son cache",
            )
        )
    elif tirer == DEJA_FAIT:
        gardes.append((f"modèle {reference}", "déjà là avant le test"))
    elif tirer == INCERTAIN:
        gardes.append(
            (f"modèle {reference}", "sa présence avant le test n'a pas été lue")
        )

    service = etapes.get("service")
    # Seul l'installateur d'Ollama démarre son service : sous les autres
    # moteurs, un serveur que l'étape de service a trouvé en marche n'est
    # pas de ce test, même quand le moteur l'est.
    service_pose = (moteur_pose and moteur_cle == "ollama") or service in (FAIT, ECHEC)
    reste = service_de["service"].deja_fait if "service" in service_de else ""
    if service_pose and "service" in service_de:
        if moteur_cle == "ollama":
            # Le démon du compte seulement, comme la désinstallation du
            # menu : « pkill -x ollama » arrêterait aussi les clients et le
            # démon d'un autre utilisateur. Le reste se lit de même, sans
            # quoi un processus étranger garderait le rapport ouvert.
            motif = shlex.quote(apt.MOTIF_OLLAMA)
            arret = (
                "sudo -n systemctl stop ollama 2>/dev/null"
                f" || pkill {apt.DU_COMPTE} -f -- {motif}"
            )
            reste = apt.enrobe(
                cible,
                "sh -c "
                + shlex.quote(
                    "systemctl is-active --quiet ollama 2>/dev/null"
                    f" || pgrep {apt.DU_COMPTE} -f -- {motif} >/dev/null"
                ),
            )
        else:
            motif = apt.motif_service(
                moteur_cle, reference, apt.port_effectif(moteur_cle, port)
            )
            # Le compte courant seulement : le serveur d'un autre
            # utilisateur, à la même ligne de commande, n'est pas le nôtre.
            arret = f"pkill {apt.DU_COMPTE} -f -- {shlex.quote(motif)}"
        gestes.append(
            Defaire(
                sorte="service",
                quoi=f"service {moteur.nom}",
                commande=apt.enrobe(cible, arret),
                reste=reste,
            )
        )
    elif service == DEJA_FAIT:
        gardes.append((f"service {moteur.nom}", "déjà actif avant le test"))

    if moteur_cle == "ollama" and service_pose:
        demarrage = avant.get("demarrage")
        if demarrage is False:
            gestes.append(
                Defaire(
                    sorte="demarrage",
                    quoi="activation d'Ollama au démarrage",
                    commande=apt.enrobe(cible, "sudo -n systemctl disable ollama"),
                    reste=apt.enrobe(cible, "systemctl is-enabled --quiet ollama"),
                )
            )
        elif demarrage:
            gardes.append(
                ("activation d'Ollama au démarrage", "déjà active avant le test")
            )
        else:
            gardes.append(
                (
                    "activation d'Ollama au démarrage",
                    "son état avant le test n'a pas été lu",
                )
            )
    return gestes, gardes


def rapports_ouverts(dossier=None, hote=None):
    """[(chemin, rapport)] des rapports de ce test encore ouverts, du plus
    récent au plus ancien.

    Écartés : les rapports d'un autre test, ceux d'une course à blanc, ceux
    déjà défaits, ceux d'une course encore VIVANTE, et ceux d'un autre hôte
    quand `hote` est donné. Un rapport qui n'a rien posé reste : ce qu'il
    garde et pourquoi fait partie du plan montré.
    """
    dossier = dossier or dossier_rapports()
    try:
        fichiers = sorted(
            f
            for f in os.listdir(dossier)
            if f.startswith(NOM_BASE + "-") and f.endswith(".json")
        )
    except OSError:
        return []
    ouverts = []
    for nom in reversed(fichiers):
        chemin = os.path.join(dossier, nom)
        try:
            with open(chemin, encoding="utf-8") as fh:
                rapport = json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(rapport, dict) or rapport.get("outil") != OUTIL:
            continue
        if rapport.get("dry_run") or rapport.get("defait"):
            continue
        if hote is not None and (rapport.get("hote") or "") != hote:
            continue
        if course_vivante(rapport.get("pid")):
            print(f"  ⏳ course EN COURS ({rapport['pid']}) : {nom} ignoré")
            continue
        ouverts.append((chemin, rapport))
    return ouverts


def plan_commun(rapports):
    """(gestes, gardés, cles_de) : le plan de plusieurs rapports fondu en un.

    Une reprise laisse un rapport par course, et la dernière trouve « déjà
    là » ce que la première a posé : chaque rapport ne dit qu'une part de ce
    qui est à défaire. `gestes` : [(hôte, Defaire)], sans doublon de
    commande sur un même hôte, triés par ORDRE_GESTES. `gardés` : [(hôte,
    chose, raison)], une raison par chose — celle du plus ancien rapport, le
    plus proche de l'état d'avant le test — et rien de ce qu'un geste
    défait. `cles_de[chemin]` : les (hôte, commande) des gestes d'un
    rapport, pour le marquer défait quand tous ont réussi.
    """
    gestes, vus, cles_de, gardes_par_rapport = [], set(), {}, []
    for chemin, rapport in rapports:
        lieu = rapport.get("hote") or ""
        siens, gardes = plan_defaire(rapport)
        cles_de[chemin] = {(lieu, g.commande) for g in siens}
        for geste in siens:
            if (lieu, geste.commande) not in vus:
                vus.add((lieu, geste.commande))
                gestes.append((lieu, geste))
        gardes_par_rapport.append([(lieu, c, r) for c, r in gardes])
    gestes.sort(key=lambda lg: ORDRE_GESTES.index(lg[1].sorte))
    defaits = {(lieu, g.quoi) for lieu, g in gestes}
    gardes, dites = [], set()
    for liste in reversed(gardes_par_rapport):
        for lieu, chose, raison in liste:
            if (lieu, chose) in defaits or (lieu, chose) in dites:
                continue
            dites.add((lieu, chose))
            gardes.append((lieu, chose, raison))
    return gestes, gardes, cles_de


def rafraichir_sudo():
    """Renouvelle le jeton sudo en avant-plan, invite comprise : les gestes
    du défaire passent par « sudo -n », qui ne demande rien."""
    with contextlib.suppress(OSError):
        subprocess.run(["sudo", "-v"], check=False)


def encore_la(geste, essais=ESSAIS_RESTE, pause=1.0):
    """Vrai si la chose que `geste` retire répond encore après `essais`
    vérifications, `pause` secondes d'écart : un arrêt prend un instant."""
    for rang in range(essais):
        code, _ = lance(geste.reste, montrer=False, delai=DELAI_SONDE)
        if code != 0:
            return False
        if rang + 1 < essais:
            time.sleep(pause)
    return True


def detruire(hote=None, dry_run=False, dossier=None):
    """--detruire : défait ce que les rapports ouverts disent avoir posé,
    après une confirmation « OUI ». Rend 0 quand tout est défait ou qu'il
    n'y a rien à défaire, 1 sur un refus ou quand une chose reste en place.

    Tous les rapports ouverts sont lus et leurs plans fondus (`plan_commun`) :
    un seul « OUI » pour l'ensemble. Un rapport n'est marqué défait que si
    tous ses gestes ont réussi. Sans rapport, rien n'est touché : un moteur,
    un service ou un modèle qu'aucun rapport ne nomme n'est pas prouvé venir
    du test.
    """
    rapports = rapports_ouverts(dossier, hote)
    if not rapports:
        print("  aucun rapport d'installation Apertus à défaire : rien à faire.")
        print("  (ce qu'aucun rapport ne nomme n'est pas prouvé venir du test)")
        return 0
    gestes, gardes, cles_de = plan_commun(rapports)
    plusieurs_hotes = len({lieu for lieu, _g in gestes} | {g[0] for g in gardes}) > 1

    def ou(lieu):
        return f" [{cible_de(lieu)['label']}]" if plusieurs_hotes else ""

    print("  rapports :")
    for chemin, rapport in rapports:
        print(
            f"    {chemin} — {cible_de(rapport.get('hote') or '')['label']},"
            f" {rapport.get('moteur')}, {rapport.get('modele')}"
        )
    if gestes:
        print("\n  défait (posé par ces courses) :")
        for lieu, geste in gestes:
            print(f"    - {geste.quoi}{ou(lieu)}")
            print(f"      $ {geste.commande}")
    if gardes:
        print("\n  gardé :")
        for lieu, chose, raison in gardes:
            print(f"    - {chose}{ou(lieu)} : {raison}")
    if not gestes:
        print("\n  rien à défaire : ces rapports ne nomment rien que le test ait posé.")
        return 0
    if dry_run:
        print("\n  --dry-run : rien ne sera défait.")
        return 0
    if input("\n  Défaire tout cela ? (tapez OUI) : ").strip() != "OUI":
        print("  annulé.")
        return 1
    if any(not lieu and "sudo" in g.commande for lieu, g in gestes):
        rafraichir_sudo()
    debout = set()
    for lieu, geste in gestes:
        print(f"\n  → {geste.quoi}{ou(lieu)}")
        lance(geste.commande, delai=DELAI_SONDE * 2)
        if encore_la(geste):
            print("    ⚠ encore là")
            debout.add((lieu, geste.commande))
        else:
            print("    ✅ défait")
    quand = time.strftime("%Y-%m-%d %H:%M:%S")
    for chemin, rapport in rapports:
        if not cles_de[chemin] & debout:
            rapport["defait"] = quand
            ecrire_rapport(chemin, rapport)
    if debout:
        restes = [
            f"{g.quoi}{ou(lieu)}" for lieu, g in gestes if (lieu, g.commande) in debout
        ]
        print(f"\n  ⚠ encore en place : {', '.join(restes)}")
        return 1
    print("\n  🧹 tout ce que ce test avait posé est défait.")
    return 0


def juger(reponses, modele, lieu=""):
    """Le verdict des deux sondes ; rend le code de sortie. `lieu` complète
    la ligne du succès : la cible et la durée.

    `reponses` : {"tuyau": (ok, texte), "modele": (ok, texte)}. Le tuyau
    échoue sur une absence de réponse, sur un jeton spécial « <| » qui fuit
    (gabarit de chat non appliqué) et sur une réponse qui ne contient pas
    SONDE_TUYAU[1]. La sonde du modèle ne fait échouer qu'un modèle non
    distillé.
    """
    ok, texte = reponses["tuyau"]
    if not ok:
        print(f"⛔ le moteur écoute mais ne répond pas : {texte[:300]}")
        return 1
    propre = texte.strip()
    print(f"   {SONDE_TUYAU[0]}")
    print(f"   → {propre[:200]}")
    if "<|" in propre:
        print(
            "⛔ des jetons spéciaux fuient dans la réponse : le gabarit de"
            " chat n'est pas appliqué."
        )
        return 1
    if SONDE_TUYAU[1] not in propre:
        print("⛔ le modèle répond, mais pas à ce qu'on lui demande.")
        return 1

    ok, texte = reponses["modele"]
    juste = ok and SONDE_MODELE[1] in texte.strip()
    print(f"   {SONDE_MODELE[0]}")
    print(f"   → {(texte or '').strip()[:200]}")
    print(f"\n✅ le tuyau tient : Apertus répond{lieu}.")
    if juste:
        return 0
    if modele.distille:
        # La variante distillée se trompe sans que l'installation soit en
        # cause : le tuyau vient d'être prouvé par la sonde précédente.
        print(
            "⚠️  mais ce modèle distillé répond faux à un calcul simple."
            " Prendre le 8B pour des réponses factuelles."
        )
        return 0
    print("⛔ un modèle non distillé devrait répondre juste ici.")
    return 1


def choisir_port(cible, moteur_cle, modele_cle):
    """Le port où servir sur la cible, par la sonde de `apertus`.

    Celui d'un serveur de ce modèle déjà lancé par nous, sinon le premier
    port libre à partir du port par défaut. None, après l'avoir dit, quand
    aucun port de la plage n'est libre. Une sonde qui ne répond pas rend le
    port par défaut : la première étape dira que la cible manque. Une sonde
    à qui manque curl ou pgrep le rend aussi, après avoir nommé l'outil.
    """
    moteur = apt.MOTEURS[moteur_cle]
    if not moteur.port_au_lancement:
        return moteur.port
    code, sortie = lance(
        apt.enrobe(cible, apt.sonde_port(moteur_cle, modele_cle)),
        montrer=False,
        delai=DELAI_SONDE,
    )
    port = apt.port_lu(moteur_cle, sortie) if code == 0 else None
    if port is not None:
        return port
    if apt.MARQUE_AUCUN_PORT in sortie:
        print(f"⛔ {sortie.strip()[-200:]}")
        return None
    if apt.MARQUE_OUTIL in sortie:
        print(f"⚠️  {sortie.strip()[-200:]} ; port {moteur.port} sans sonde")
    return moteur.port


def _fraction(texte):
    """Le type argparse de --gpu : `apertus.fraction_gpu`, son refus en
    erreur d'usage."""
    try:
        return apt.fraction_gpu(texte)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"{texte!r} : une fraction au-dessus de 0 et au plus 1"
        ) from None


def principal(argv=None):
    vue = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    vue.add_argument("--hote", default="", help="destination ssh ; vide = ici")
    vue.add_argument("--moteur", default="ollama", choices=sorted(apt.MOTEURS))
    vue.add_argument("--modele", default="mini-0.5b", choices=sorted(apt.MODELES))
    vue.add_argument(
        "--gpu",
        type=_fraction,
        default=None,
        help="part de mémoire GPU que vLLM peut réserver ; absent = son défaut",
    )
    vue.add_argument(
        "--ecoute",
        choices=sorted(ECOUTES),
        default="locale",
        help="où le moteur écoute sur la cible : locale (127.0.0.1) ou reseau"
        " (toutes les interfaces) ; Ollama garde celle de son service",
    )
    vue.add_argument("--dry-run", action="store_true")
    vue.add_argument(
        "--detruire",
        action="store_true",
        help="défaire ce que les rapports ouverts disent avoir posé"
        " (moteur et modèle lus au rapport)",
    )
    args = vue.parse_args(argv)

    if args.detruire:
        print(f"🧹 {SCRIPT} --detruire")
        return detruire(hote=args.hote or None, dry_run=args.dry_run)

    cible = cible_de(args.hote)
    moteur = apt.MOTEURS[args.moteur]
    modele = apt.MODELES[args.modele]
    reference = modele.reference[args.moteur]

    # À blanc, rien ne part vers la cible : le port est celui par défaut.
    port = (
        moteur.port if args.dry_run else choisir_port(cible, args.moteur, args.modele)
    )
    if port is None:
        return 1
    ecoute = ECOUTES[args.ecoute]
    liste = apt.etapes(
        args.moteur, args.modele, cible, port=port, gpu=args.gpu, ecoute=ecoute
    )
    print(f"🇨🇭 {cible['label']} — {moteur.nom} ({moteur.licence})")
    print(
        f"   {modele.nom_pour(args.moteur)} —"
        f" {apt.taille_pour(modele, args.moteur) / 1024**3:.1f} Go"
    )
    print(f"   {reference}")
    print(f"   contexte {apt.contexte_utile(modele)}, port {port}, écoute {ecoute}")
    print()
    print(apt.plan_lisible(liste))
    if args.dry_run:
        return 0

    horodatage = time.strftime("%Y%m%d-%H%M%S")
    chemin = os.path.join(dossier_rapports(), f"{NOM_BASE}-{horodatage}.json")
    rapport = {
        "outil": OUTIL,
        "dry_run": False,
        "pid": os.getpid(),
        "horodatage": horodatage,
        "hote": args.hote,
        "moteur": args.moteur,
        "modele": args.modele,
        "reference": reference,
        "port": port,
        "gpu": args.gpu,
        "ecoute": ecoute,
        "avant": {},
        "etapes": {},
    }
    # Écrit AVANT la première commande : une course tuée en route laisse
    # quand même la trace de ce qu'elle avait commencé.
    ecrire_rapport(chemin, rapport)
    print(f"\n  rapport : {chemin}")

    def noter(cle, statut):
        rapport["etapes"][cle] = statut
        ecrire_rapport(chemin, rapport)

    sondes = {}
    if args.moteur == "ollama":
        sondes["tirer"] = lambda: etat_modele_ollama(cible, reference)

    debut = time.time()
    try:
        if args.moteur == "ollama":
            rapport["avant"]["demarrage"] = demarrage_ollama(cible)
            ecrire_rapport(chemin, rapport)
        echec = jouer(liste, noter=noter, sondes=sondes)
    except KeyboardInterrupt:
        print("\n⛔ interrompu : l'étape en cours est notée au rapport.")
        print(f"   défaire : ./long_test/{SCRIPT} --detruire")
        return 130
    if echec:
        print(f"\n⛔ arrêté à l'étape {echec}/{len(liste)}.")
        print("   reprise : relancer, les étapes faites se sautent.")
        print(f"   défaire : ./long_test/{SCRIPT} --detruire")
        return 1

    proc, racine, erreur = tunnel(args.hote, port)
    if erreur:
        print(f"\n⛔ {erreur.strip()[:300]}")
        print("   rien n'a été sondé : le moteur distant n'a pas été joint.")
        return 1
    reponses = {}
    try:
        for nom, (question, _) in (
            ("tuyau", SONDE_TUYAU),
            ("modele", SONDE_MODELE),
        ):
            reponses[nom] = interroge(f"{racine}{moteur.chemin}", reference, question)
    finally:
        if proc:
            arreter(proc)
    ecoule = int(time.time() - debut)
    print()
    code = juger(reponses, modele, f" sur {cible['label']} en {ecoule} s")
    print(f"   défaire : ./long_test/{SCRIPT} --detruire")
    return code


if __name__ == "__main__":
    sys.exit(principal())
