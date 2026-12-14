#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le moteur commun aux tests longs : descendre étage par étage.

Ce module ne sait rien de Proxmox ni de libvirt. Il sait ce qui est vrai de
TOUTE descente imbriquée, et qui a coûté cher à apprendre :

* un étage doit être inscrit au rapport à l'instant où sa machine existe, pas
  au retour de la fonction qui la crée ;
* le délai de chaque étape croît avec la profondeur, parce que c'est
  exactement ce qu'on mesure ;
* attendre un enfant dont le PARENT ne répond plus est une attente perdue ;
* on ne détruit jamais d'après un nom, et jamais ce qu'on n'a pas créé.

Chaque pile fournit ses VERBES en héritant de `Descente` : comment créer un
enfant, comment installer, ce que « le noyau convient » veut dire, comment
remettre les services debout, comment contrôler qu'un étage peut héberger le
suivant. Le reste est ici, écrit une fois.
"""

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RACINE)

from script.proxmox import nesting  # noqa: E402
from script.proxmox import proxmox_deploy as pve  # noqa: E402
from script.todo import qemu_privilege  # noqa: E402

# Les scripts qui lancent une descente. Le verrou les cherche TOUS : deux
# descentes de piles différentes se disputeraient la RAM, le disque et
# ~/.ssh/config aussi sûrement que deux de la même.
SCRIPTS = (
    "deep_proxmox.py",
    "deep_qemu.py",
    "install_nixos.py",
    "install_erplibre_home.py",
    "qemu_cache.py",
    "usb_passthrough.py",
    "qemu_memory.py",
    "pve_memory.py",
    "call_infra.py",
)

# L'autorité du cache de téléchargement, telle que le service l'écrit sur
# l'hôte. Une seule définition pour tout long_test/ : une seconde dériverait
# en silence, et un test qui pose la mauvaise autorité échoue comme s'il n'en
# posait aucune.
CACHE_CA = "/var/lib/erplibre_go_qemu_cache/ca.crt"


def drapeaux_cache():
    """Les drapeaux de cache à passer à la CLI QEMU pour une VM locale.

    Le détournement est TRANSPARENT et vaut pour tout le pont libvirt : une
    VM créée ici est interceptée qu'elle le demande ou non. Ne rien passer ne
    la laisse donc pas en direct — elle reçoit un certificat qu'elle ne
    reconnaît pas, et chaque téléchargement HTTPS échoue sur « self-signed
    certificate in certificate chain » : l'image, puis le gestionnaire de
    paquets, puis tout le reste de l'étage.

    Deux issues, et elles se valent pour le test : approuver l'autorité quand
    l'hôte en porte une, ou demander une exception par adresse MAC sinon. Sur
    un hôte sans cache, l'exception ne fait rien et le dit — la CLI n'exige
    pas d'installer un cache pour pouvoir s'en passer.
    """
    if os.path.isfile(CACHE_CA):
        return ["--cache-ca", CACHE_CA]
    return ["--cache-bypass"]


def virsh_local(*args, invite=False):
    """Argv d'un virsh sur qemu:///system de CETTE machine.

    Sans sudo quand la socket répond à l'utilisateur — le groupe libvirt
    actif dans la session suffit à lire, détruire et retirer un domaine.
    Sinon sudo, et « -n » sauf si `invite` ET qu'un terminal est là : une
    lecture ne doit jamais attendre un mot de passe, et sans terminal
    personne ne le tapera. L'URI est toujours explicite : implicite, un
    utilisateur viserait qemu:///session, où aucun de ces domaines n'existe.
    """
    argv = qemu_privilege.virsh_argv(*args)
    if argv[0] == "sudo" and not (invite and sys.stdin.isatty()):
        argv.insert(1, "-n")
    return argv


# Une étape bloquée ne doit pas bloquer le test : chaque appel est borné, et le
# journal dit lequel a expiré. Généreux, parce que chaque étage est plus lent
# que le précédent — c'est précisément ce qu'on mesure.
DELAIS = {
    "creation": 1200,
    "ssh": 2400,
    "install": 7200,
    "reboot": 2400,
    "reparation": 600,
    "controle": 180,
}


def dire(msg, journal=None):
    ligne = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(ligne, flush=True)
    if journal:
        with open(journal, "a", encoding="utf-8") as fh:
            fh.write(ligne + "\n")


def capacite_hote():
    """(cœurs, RAM disponible en Mo, disque libre en Go) de la machine réelle.

    « available » et non « free » : c'est ce que le noyau promet de rendre sans
    mettre la machine à genoux.
    """
    coeurs = os.cpu_count() or 2
    ram = 0
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for ligne in fh:
                if ligne.startswith("MemAvailable:"):
                    ram = int(ligne.split()[1]) // 1024
                    break
    except OSError:
        pass
    disque = 0
    try:
        st = os.statvfs("/var/lib/libvirt/images")
        disque = (st.f_bavail * st.f_frsize) // (1024**3)
    except OSError:
        pass
    return coeurs, ram, disque


CAPACITE_CMD = (
    "nproc | sed s/^/COEURS=/; "
    "grep MemAvailable /proc/meminfo | sed s/^/MEM=/; "
    "df --output=avail -BG /var/lib/libvirt/images 2>/dev/null"
    " | tail -1 | sed s/^/DISQUE=/"
)


def parse_capacite(texte):
    """(cœurs, RAM en Mo, disque en Go) lus chez l'hôte, ou (0, 0, 0).

    Zéro quand la ligne manque, jamais une valeur inventée : un plan
    dimensionné sur une capacité supposée annoncerait des étages qui ne
    tiennent pas.
    """
    propre = pve.strip_ssh_noise(texte or "")

    def lire(motif, diviseur=1):
        trouve = re.search(motif, propre, re.M)
        return int(trouve.group(1)) // diviseur if trouve else 0

    return (
        lire(r"^COEURS=\s*(\d+)"),
        # « MEM=MemAvailable:  7056288 kB » : le sed colle un « = », pas un
        # deux-points. L'expression attendait le second et rendait zéro — un
        # plan dimensionné sur zéro mébioctet n'annonce aucun étage.
        lire(r"^MEM=MemAvailable:\s*(\d+)", 1024),
        lire(r"^DISQUE=\s*(\d+)"),
    )


def capacite_distante(hote):
    """Ce dont dispose la RACINE quand la descente en emprunte une.

    `capacite_hote()` lit la machine LOCALE. Partir d'un hôte distant sans
    lire le sien dimensionnerait le plan d'après une machine qui n'héberge
    rien — on annoncerait dix étages sur un serveur qui n'en porte pas deux.
    """
    code, out = pve.run(dict(hote, sudo=""), CAPACITE_CMD, 120)
    if code:
        return 0, 0, 0
    return parse_capacite(out)


def module_qemu():
    """deploy_qemu.py chargé comme module : il porte le catalogue d'images."""
    import importlib.util

    chemin = os.path.join(RACINE, "script/qemu/deploy_qemu.py")
    spec = importlib.util.spec_from_file_location("deploy_qemu", chemin)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def cle_publique(creer=True):
    """La clé publique que reçoivent les VM : la clé par défaut de
    l'utilisateur, sinon une clé propre aux tests longs. Sans clé, une VM
    démarre sans accès ssh et chaque test échoue à l'attente de ssh. Les
    appelants dérivent la clé privée en ôtant « .pub ». `creer` faux (un
    essai à blanc) rend le chemin de la clé propre sans la créer."""
    for nom in ("id_ed25519.pub", "id_rsa.pub"):
        chemin = os.path.expanduser(f"~/.ssh/{nom}")
        if os.path.exists(chemin):
            return chemin
    return cle_jetable(creer=creer)


def cle_jetable(dossier="~/.erplibre/longtest/ssh", creer=True):
    """Une paire ed25519 sans phrase de passe, créée au premier appel dans
    un dossier 0700 hors de ~/.ssh, puis réutilisée : elle n'ouvre que les
    VM jetables et ne change pas l'identité ssh de l'utilisateur. Rend le
    chemin de la clé publique, ou "" quand ssh-keygen échoue ; `creer`
    faux rend ce chemin sans rien écrire ni lancer."""
    dossier = os.path.expanduser(dossier)
    prive = os.path.join(dossier, "id_ed25519")
    if os.path.exists(prive + ".pub") or not creer:
        return prive + ".pub"
    try:
        os.makedirs(dossier, mode=0o700, exist_ok=True)
        fini = subprocess.run(
            [
                "ssh-keygen",
                "-q",
                "-t",
                "ed25519",
                "-N",
                "",
                "-C",
                "erplibre-longtest",
                "-f",
                prive,
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if fini.returncode != 0 or not os.path.exists(prive + ".pub"):
        return ""
    return prive + ".pub"


def nom_etage(niveau, base):
    return f"{base}-{niveau}"


def alias_de(parent_alias, nom):
    """L'alias ssh d'une machine `nom` : celui du parent, puis son nom.

    Chaîné, parce qu'un nom seul ne dit pas PAR OÙ passer : deux descentes
    peuvent avoir un « -2 », et OpenSSH doit savoir de quel parent il rebondit.
    """
    court = re.sub(r"[^A-Za-z0-9._-]", "-", parent_alias)
    return f"{court}+{nom}"


def alias_etage(niveau, parent_alias, base):
    """L'alias ssh de l'étage `niveau` d'une descente de préfixe `base`."""
    return alias_de(parent_alias, nom_etage(niveau, base))


def etiquette_de_course(chemin_json):
    """L'étiquette d'une course, tirée de l'horodatage de son rapport, ou "".

    « <préfixe>-AAAAMMJJ-HHMMSS.json » donne « AAAAMMJJHHMMSS » : l'horodatage
    entier, aussi fin que celui du rapport. Deux descentes parties du même
    hôte emprunté ne se disputent donc ni un nom de VM ni un alias ssh, même
    lancées dans la même minute : seules deux courses de la même seconde le
    feraient, et celles-là partageraient déjà leur rapport. Un nom d'étage
    reste loin des 63 caractères d'une étiquette DNS.
    """
    m = re.search(r"(\d{8})-(\d{6})", os.path.basename(chemin_json or ""))
    return f"{m.group(1)}{m.group(2)}" if m else ""


class Descente:
    """Un étage après l'autre, et ce qu'on en sait.

    Classe de BASE : elle mène la descente, tient le rapport et refuse de
    détruire ce qu'elle n'a pas créé. Ce qu'elle ne sait pas faire, elle le
    demande à la pile qui en hérite — les six crochets plus bas.
    """

    # Une descente sans racine part d'une VM qu'elle crée elle-même : c'est
    # le cas ordinaire, et ces défauts le disent au niveau de la CLASSE plutôt
    # que du constructeur, pour qu'une instance montée à la main les ait aussi.
    racine = None
    profondeur_racine = 0

    # Ce que chaque pile déclare.
    OUTIL = ""  # « deep_proxmox » : écrit au rapport, filtre --detruire
    NOM_BASE = ""  # « deep-pve » : préfixe des noms de machines
    DISTRO = ""  # la clé du catalogue d'images de deploy_qemu

    # ------------------------------------------------------------------ #
    # Les crochets. Chacun rend True quand l'étape a été CONSTATÉE.
    # ------------------------------------------------------------------ #
    def preparer_parent(self, parent):
        """Ce qu'il faut du parent pour créer chez lui, ou None."""
        raise NotImplementedError

    def creer_enfant(self, parent, niveau, res, prepare, noter=None):
        """Rend (identité, adresse), ou (None, None).

        `noter` reçoit l'identité AVANT la première commande qui peut créer
        la machine — sinon une création qui échoue à mi-chemin laisse une VM
        que le rapport ne nomme nulle part.
        """
        raise NotImplementedError

    def installer(self, hote):
        """Pose la pile sur l'étage."""
        raise NotImplementedError

    def noyau_convient(self, noyau):
        """`uname -r` annonce-t-il le noyau qu'on attend ?"""
        raise NotImplementedError

    def remettre_debout(self, hote):
        """Les services de la pile répondent-ils, une fois redémarrés ?"""
        raise NotImplementedError

    def rallumer_a_froid(self, parent, nom):
        """Éteindre puis rallumer la machine DEPUIS SON PARENT. Rend True si
        la pile sait le faire.

        Un redémarrage demandé à l'invité — « systemctl reboot » — peut le
        laisser bloqué dans son micrologiciel : constaté une fois au troisième
        étage, pointeur d'instruction immobile pendant 46 minutes, pas un
        octet lu. Un démarrage à FROID, lui, repart d'un processus neuf, et
        les trois essais faits ensuite ont tous abouti.

        La cause du gel n'est pas établie ; le remède ne l'attend pas. Une
        descente ne doit pas passer six heures à guetter une machine qui ne
        reviendra jamais, quand son parent peut la rallumer.
        """
        return False

    def controler(self, hote):
        """Cet étage peut-il HÉBERGER le suivant ?

        Sixième étape, et elle n'existait pas : le contrôle du stockage était
        celui du DÉBUT de l'étage suivant, si bien qu'un étage marqué
        « terminé » pouvait être incapable d'héberger quoi que ce soit — et le
        compteur d'étages atteints mentait d'autant.
        """
        raise NotImplementedError

    def base_course(self):
        """Le préfixe des machines de CETTE course.

        Sous une racine empruntée, il porte l'étiquette de la course
        (etiquette_de_course) : les noms et alias d'une descente précédente
        gardée sur le même hôte restent à elle, et la suivante n'est plus
        refusée faute de nom libre. Une descente locale garde le préfixe nu,
        celui de sa machine de tête.
        """
        if self.racine and self.etiquette:
            return f"{self.NOM_BASE}-{self.etiquette}"
        return self.NOM_BASE

    def nom_etage(self, niveau):
        return nom_etage(niveau, self.base_course())

    def alias_etage(self, niveau, parent_alias):
        return alias_etage(niveau, parent_alias, self.base_course())

    def __init__(
        self,
        plan,
        journal,
        dry_run=False,
        chemin_json=None,
        racine=None,
        profondeur_racine=0,
    ):
        # `racine` : un hôte qui EXISTE DÉJÀ, chez qui la descente s'installe
        # au lieu de créer sa propre machine de tête. Il n'est pas un étage —
        # il n'est pas compté, pas détruit, et son entrée ~/.ssh/config est
        # celle de l'utilisateur.
        self.racine = racine
        # Sa profondeur d'imbrication à LUI. Sans elle, le premier enfant
        # d'une racine déjà au troisième étage héritait des délais du premier :
        # quatre fois trop courts, exactement le défaut que `delai` raconte
        # avoir corrigé.
        self.profondeur_racine = profondeur_racine
        self.plan = plan
        self.journal = journal
        self.chemin_json = chemin_json
        self.etiquette = etiquette_de_course(chemin_json)
        self.dry_run = dry_run
        self.etages = []
        self.interrompu = False
        self.niveau_courant = 1

    def dire(self, msg):
        dire(msg, self.journal)

    def delai(self, etape):
        """Le délai de cette étape, à l'étage courant.

        Constant, il contredisait la raison d'être du script : au quatrième
        étage un invité tournait 36 fois moins vite. Une installation de dix
        minutes au premier étage en demande des heures au quatrième, et le
        plafond fixe la déclarait échouée — en concluant à un mur
        d'imbrication là où il n'y avait qu'un délai trop court.

        Le facteur est CARRÉ et borné : chaque étage ajoute une couche
        d'hyperviseur à traverser, mais un facteur illimité rendrait un
        échec réel indiscernable d'une attente sans fin.
        """
        # La profondeur ABSOLUE : celle de la racine plus celle de l'étage.
        # Un enfant de niveau 1 posé dans une racine déjà au troisième étage
        # est en réalité au quatrième, et ses délais doivent le savoir.
        profondeur = self.profondeur_racine + max(1, self.niveau_courant)
        facteur = min(profondeur, 5) ** 2
        return DELAIS[etape] * facteur

    # ---------------------------------------------------------------- #
    # Parler aux machines
    # ---------------------------------------------------------------- #
    def executer(self, hote, remote, delai, etiquette, montrer=False):
        if self.dry_run:
            argv = pve.ssh_argv(
                hote, pve.wrap_privilege(remote, hote.get("sudo") or "")
            )
            print("      " + " ".join(shlex.quote(a) for a in argv)[:200])
            return 0, ""
        debut = time.time()
        code, sortie = pve.run(hote, remote, delai)
        if code or montrer:
            self.dire(
                f"      {etiquette} : code {code} en {int(time.time() - debut)} s"
            )
        if code:
            for ligne in pve.strip_ssh_noise(sortie).strip().splitlines()[-5:]:
                self.dire(f"        {ligne}")
        return code, sortie

    def attendre_ssh(self, hote, delai, parent=None):
        """Attend que la machine réponde. Rend les secondes, ou None.

        Des connexions COURTES successives : cloud-init régénère les clés
        d'hôte et redémarre sshd au premier démarrage, ce qui tuerait une
        session longue.

        `parent` : si l'hôte qui HÉBERGE la machine attendue cesse de
        répondre, l'attente s'arrête tout de suite. Un étage qui redémarre
        éteint tous ceux qu'il porte : sans ce garde, la descente attendrait
        son délai entier un ssh qui ne peut plus aboutir, puis conclurait
        « jamais joignable en ssh » d'une machine dont l'hôte n'existe plus.
        """
        if self.dry_run:
            return 0
        debut = time.time()
        # SANS privilège : wrap_privilege transformerait « true » en
        # « sudo sh -c true », et un sudo qui réclame un mot de passe — le
        # temps que cloud-init écrive /etc/sudoers.d — se lisait « jamais
        # joignable en ssh ». Le transport marchait ; c'est le diagnostic qui
        # était faux.
        sonde = dict(hote, sudo="")
        sonde_parent = dict(parent, sudo="") if parent else None
        while time.time() - debut < delai:
            code, _o = pve.run(sonde, "true", 60)
            if code == 0:
                return int(time.time() - debut)
            if sonde_parent is not None:
                code_parent, _p = pve.run(sonde_parent, "true", 60)
                if code_parent != 0:
                    self.dire(
                        f"      ✗ l'hôte {sonde_parent['target']} ne répond"
                        " plus : l'attente n'aboutira pas"
                    )
                    return None
            time.sleep(15)
        return None

    def redemarrer_et_verifier(self, hote, parent=None, nom=""):
        """Redémarre, attend le retour, exige le noyau voulu.

        L'installation pose le noyau sans redémarrer — lancée par ssh, un
        reboot couperait sa session et ferait passer l'installation pour un
        échec. Sans ce redémarrage, la machine reste sur le noyau cloud de
        Debian, dépouillé de tout netfilter : ni pont NAT, ni invité.

        Ce que « le bon noyau » veut dire appartient à la pile :
        `noyau_convient`.
        """
        if self.dry_run:
            print("      reboot, puis btime changé ET le noyau attendu")
            return True
        # L'instant de démarrage AVANT : le noyau seul ne prouve rien. Rejoué
        # sur un étage déjà installé, le script est idempotent et ne redémarre
        # pas ; vingt secondes après l'ordre, sshd répond encore et la machine
        # tourne DÉJÀ sur -pve. On validait donc un redémarrage qui n'avait pas
        # eu lieu, et l'étape suivante tombait sur une machine en train de
        # s'éteindre — avec un diagnostic sans rapport. Même piège que celui
        # corrigé dans le suivi d'installation, refait ici.
        _c, out = pve.run(dict(hote, sudo=""), "stat -c %Y /proc/1", 60)
        avant = pve.strip_ssh_noise(out).strip()
        pve.run(hote, "systemctl reboot", 60)
        debut = time.time()
        while time.time() - debut < self.delai("reboot"):
            time.sleep(20)
            code, out = pve.run(dict(hote, sudo=""), "uname -r; stat -c %Y /proc/1", 60)
            lignes = pve.strip_ssh_noise(out).strip().splitlines()
            if code or len(lignes) < 2:
                continue
            noyau, apres = lignes[0].strip(), lignes[-1].strip()
            if not self.noyau_convient(noyau):
                continue
            if avant and apres == avant:
                continue  # elle n'a pas encore redémarré
            self.dire(f"      noyau {noyau} après {int(time.time() - debut)} s")
            return True
        # Une seule reprise, et seulement si le parent peut la donner : la
        # machine est peut-être bloquée dans son micrologiciel, où un
        # redémarrage demandé à l'invité ne la sortira jamais. Une fois, pas
        # deux — une boucle de rallumage cacherait un vrai échec.
        if parent and nom and self.rallumer_a_froid(parent, nom):
            self.dire("      ↻ rallumée à froid par son parent")
            return self.redemarrer_et_verifier(hote)
        self.dire("      ✗ pas revenue sur le noyau attendu")
        return False

    def preparer_systeme(self, hote):
        """Gel de cloud-init et réparation de /etc/hosts. Vrai pour TOUTE pile.

        `manage_etc_hosts: True` fait réécrire /etc/hosts à chaque démarrage :
        le nom de la machine cesse de résoudre vers son adresse réelle, et les
        services qui s'y fient tombent sans dire pourquoi.
        """
        if self.dry_run:
            print("      gel cloud-init + /etc/hosts")
            return True
        _c, out = pve.run(dict(hote, sudo=""), 'printf %s "$SSH_CONNECTION"', 30)
        ip = pve.ssh_server_ip(out)
        if not ip:
            self.dire("      ✗ adresse d'accès inconnue")
            return False
        for cmd, etiquette in (
            (pve.cloud_hosts_freeze_cmd(), "gel cloud-init"),
            (pve.hosts_repair_cmd(ip), "/etc/hosts"),
        ):
            code, sortie = self.executer(hote, cmd, self.delai("reparation"), etiquette)
            if code or "-KO" in pve.strip_ssh_noise(sortie):
                self.dire(f"      ✗ {etiquette}")
                return False
        # Ce « return True » manquait, et l'étape échouait donc SANS RIEN
        # DIRE : « ✗ étage 1 systeme » et pas une ligne de cause. Une fonction
        # qui rend None là où l'appelant attend un booléen ne ment pas à
        # moitié — elle dit « non ».
        return True

    def creer_etage1(self, res):
        """Une VM locale, par la CLI QEMU/KVM. Le seul étage sur du métal."""
        nom = self.nom_etage(1)
        # SANS sudo : la CLI écrit le disque et le seed par l'API des volumes
        # de libvirt, et ne préfixe de sudo que la commande qui exige root.
        argv = [
            os.path.join(RACINE, ".venv.erplibre/bin/python"),
            os.path.join(RACINE, "script/qemu/deploy_qemu.py"),
            "--distro",
            self.DISTRO,
            "--name",
            nom,
            "--vcpus",
            str(res["vcpu"]),
            "--memory",
            str(res["ram"]),
            "--disk-size",
            f"{res['disque']}G",
        ]
        pub = cle_publique(creer=not self.dry_run)
        if pub:
            argv += ["--ssh-key", pub]
        argv += drapeaux_cache()
        if self.dry_run:
            print("      " + " ".join(shlex.quote(a) for a in argv))
            return nom
        res_proc = subprocess.run(argv, timeout=DELAIS["creation"] * 3)
        if res_proc.returncode:
            self.dire("      ✗ la CLI QEMU/KVM a échoué")
            return None
        # L'entrée ~/.ssh/config, que la CLI n'écrit PAS. Sans elle,
        # « ssh <alias> » rend « Name or service not known » et la descente
        # attend son plein délai avant de conclure « jamais joignable », sur
        # une VM qui répond pourtant à son adresse.
        from script.todo.todo import TODO

        todo = TODO.__new__(TODO)
        ip = todo._qemu_vm_ip_now(nom)
        if not ip:
            self.dire(f"      ✗ {nom} créée mais sans adresse")
            return None
        self.dire(f"      {nom} : {ip}")
        prive = cle_publique()[:-4] if cle_publique() else None
        todo._write_ssh_config_entry([nom], "erplibre", ip, identity_file=prive)
        return nom

    @staticmethod
    def uuid_libvirt(nom):
        """L'UUID du domaine `nom`, ou "". C'est lui qui l'identifie.

        Un nom se réutilise ; un UUID non. Sans lui, « --detruire » effaçait
        « deep-pve-1 » quel qu'il soit — la VM d'une descente précédente qu'on
        voulait garder, ou une machine sans rapport qui porte ce nom.
        """
        try:
            res = subprocess.run(
                virsh_local("domuuid", nom),
                capture_output=True,
                text=True,
                timeout=60,
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        return "" if res.returncode else res.stdout.strip()

    def parcourir(self):
        # Sans racine, le premier étage est une VM qu'on crée en local. Avec
        # une racine, TOUS les étages sont des enfants — le premier compris.
        parent = self.racine
        parent_alias = (self.racine or {}).get("target", "")
        for res in self.plan["niveaux"]:
            niveau = res["niveau"]
            self.niveau_courant = niveau
            debut = time.time()
            etage = {
                "niveau": niveau,
                "ressources": res,
                "etape": "creation",
                "ok": False,
            }
            self.dire(
                f"  ── étage {niveau} : {res['vcpu']} vCPU,"
                f" {res['ram']} Mo, {res['disque']} Go"
            )
            if parent is None:
                nom = self.creer_etage1(res)
                if not nom:
                    self.etages.append(etage)
                    self.interrompu = True
                    break
                alias = nom
                etage["nom"] = nom
                # « cree » : NOUS l'avons faite. C'est de ce seul champ que
                # dépend le droit de la détruire. Avant lui, ce qui protégeait
                # une machine que nous n'avions pas créée était un effet de
                # bord — l'absence des clés qu'une descente écrit.
                etage["cree"] = True
                # L'UUID, et non le nom : c'est de lui que « --detruire » se
                # servira. Un nom se réutilise, un UUID non.
                etage["uuid"] = self.uuid_libvirt(nom)
                # Le domaine libvirt existe : le rapport doit exister aussi.
                self._sauver(etage)
            else:
                prepare = self.preparer_parent(parent)
                if not prepare:
                    etage["etape"] = "parent"
                    self.etages.append(etage)
                    self.interrompu = True
                    break

                def noter(
                    numero,
                    etage=etage,
                    parent_alias=parent_alias,
                    niveau=niveau,
                ):
                    # « identite » et non « vmid » : un VMID chez Proxmox,
                    # un UUID libvirt ailleurs. Le champ ancien est gardé pour
                    # les rapports écrits avant ce changement.
                    etage["identite"] = str(numero)
                    etage["vmid"] = numero
                    etage["parent_alias"] = parent_alias
                    etage["cree"] = True
                    # Le nom est ÉCRIT, non déduit du numéro d'étage à la
                    # relecture : si nom_etage change un jour, un rapport
                    # ancien désignerait des machines qui ne sont pas les
                    # siennes.
                    etage["nom"] = self.nom_etage(niveau)
                    self._sauver(etage)

                identite, adresse = self.creer_enfant(
                    parent, niveau, res, prepare, noter
                )
                if identite is None:
                    self.etages.append(etage)
                    self.interrompu = True
                    break
                etage["identite"] = str(identite)
                etage["vmid"] = identite
                etage["cree"] = True
                # Le parent est noté AVANT tout autre contrôle : c'est le seul
                # enregistrement de ce qu'on vient de créer, et --detruire s'en
                # sert. Sans lui, une VM abandonnée juste après « qm create »
                # n'était nommée nulle part.
                etage["parent_alias"] = parent_alias
                self._sauver(etage)
                alias = self.alias_etage(niveau, parent_alias)
                if not self.dry_run:
                    self.ecrire_alias(alias, adresse, parent_alias)
            cible = {"target": alias, "sudo": "sudo ", "jump": ""}
            etage["alias"] = alias

            etage["etape"] = "ssh"
            attente = self.attendre_ssh(cible, self.delai("ssh"), parent)
            if attente is None:
                self.dire("      ✗ jamais joignable en ssh")
                self.etages.append(etage)
                self.interrompu = True
                break
            etage["ssh_secondes"] = attente
            self.dire(f"      ssh après {attente} s")

            # Les quatre étapes qui suivent le ssh. « controle » est la
            # sixième et elle est NOUVELLE : sans elle, un étage était déclaré
            # terminé sans qu'on sache s'il pouvait héberger le suivant.
            for etape, action in (
                ("install", lambda: self.installer(cible)),
                (
                    "reboot",
                    lambda: self.redemarrer_et_verifier(
                        cible, parent, etage.get("nom", "")
                    ),
                ),
                ("systeme", lambda: self.preparer_systeme(cible)),
                ("services", lambda: self.remettre_debout(cible)),
                ("controle", lambda: self.controler(cible)),
            ):
                etage["etape"] = etape
                self._sauver(etage)
                if not action():
                    self.etages.append(etage)
                    return self.rapport(interrompu=True)

            # En dry-run, aucune étape n'est lancée : les marquer « atteintes »
            # rendrait un rapport indiscernable d'une vraie réussite, JSON
            # compris, avec un code de sortie 0.
            etage["etape"] = "plan" if self.dry_run else "termine"
            etage["ok"] = not self.dry_run
            etage["secondes"] = int(time.time() - debut)
            self.etages.append(etage)
            self._sauver()
            self.dire(f"      ✓ étage {niveau} en {etage['secondes']} s")
            parent, parent_alias = cible, alias
        return self.rapport(interrompu=self.interrompu)

    def ecrire_alias(self, alias, adresse, parent_alias):
        """Une entrée ~/.ssh/config pour joindre l'enfant à travers le parent."""
        from script.todo.todo import TODO

        todo = TODO.__new__(TODO)
        prive = cle_publique()[:-4] if cle_publique() else None
        todo._write_ssh_config_entry(
            [alias],
            "erplibre",
            adresse,
            proxy_jump=parent_alias or None,
            identity_file=prive,
        )

    def _etat(self, interrompu, en_cours=None):
        """Le rapport, à cet instant. `en_cours` : l'étage pas encore rangé."""
        etages = list(self.etages)
        if en_cours is not None and en_cours not in etages:
            etages.append(en_cours)
        return {
            # La racine EMPRUNTÉE, si la descente en avait une. Hors de
            # « etages » : elle n'est pas un étage atteint, et l'y mettre
            # décalerait de un le compte et le code de sortie. « jump » est
            # le rebond qui la joint : le défaire la rejoint par
            # joindre_racine, avec lui, comme à la création.
            "racine": (
                {
                    "alias": self.racine.get("target"),
                    "jump": self.racine.get("jump") or "",
                    "profondeur": self.profondeur_racine,
                    "cree": False,
                }
                if self.racine
                else None
            ),
            # L'outil qui a écrit ce rapport : dernier_rapport ne retient que
            # ceux de la pile qui défait. Sans lui, « deep_qemu --detruire »
            # prendrait le rapport le plus récent, fût-il Proxmox.
            "outil": self.OUTIL,
            "demandee": self.plan["demandee"],
            "atteignable": self.plan["atteignable"],
            "atteinte": sum(1 for e in etages if e.get("ok")),
            "interrompu": interrompu,
            # Un essai à blanc n'a rien créé : ce champ l'écarte du défaire,
            # où il se lirait comme une descente réussie.
            "dry_run": self.dry_run,
            "etages": etages,
        }

    def _sauver(self, en_cours=None):
        """Écrit le rapport PARTIEL, dès qu'une VM existe.

        Il ne s'écrivait qu'à la fin. Une descente tuée au quatrième étage —
        c'est arrivé — laissait quatre machines réelles et « --detruire »
        répondait « aucun rapport : rien à défaire » : le seul enregistrement
        du couple (alias du parent, VMID) mourait avec le processus. Il fallait
        alors les retrouver et les détruire à la main, c'est-à-dire par leur
        nom, ce que tout le reste de ce fichier s'applique à ne pas faire.

        Marqué « interrompu » jusqu'au bout : un rapport partiel ne doit jamais
        se lire comme une descente terminée.
        """
        if self.dry_run or not self.chemin_json:
            return
        temporaire = self.chemin_json + ".tmp"
        try:
            etat = self._etat(interrompu=True, en_cours=en_cours)
            # Le PID de la descente qui écrit : c'est ce qui distingue un
            # rapport ABANDONNÉ d'un rapport en cours d'écriture. Le rapport
            # final, lui, n'en porte pas — la descente est finie.
            etat["pid"] = os.getpid()
            with open(temporaire, "w", encoding="utf-8") as fh:
                json.dump(etat, fh, indent=2)
            os.replace(temporaire, self.chemin_json)
        except OSError as err:
            self.dire(f"      ⚠ rapport non écrit : {err}")

    def rapport(self, interrompu=False):
        etat = self._etat(interrompu)
        atteint = etat["atteinte"]
        print("")
        if self.dry_run:
            self.dire(
                f"  plan annoncé sur {len(self.etages)} étage(s) — rien n'a été créé"
            )
        else:
            self.dire(f"  profondeur atteinte : {atteint} / {self.plan['demandee']}")
            # Deux causes très différentes rendaient le même « 5 / 10 » : la
            # machine trop petite pour dix, ou un étage tombé en route. La
            # première n'est pas un défaut du code, la seconde si.
            if atteint == self.plan["atteignable"] < self.plan["demandee"]:
                self.dire(
                    f"  (plan borné à {self.plan['atteignable']} par le"
                    f" {self.plan['arret']} : tout le plan a tenu)"
                )
            elif atteint < self.plan["atteignable"]:
                self.dire(
                    f"  (le plan annonçait {self.plan['atteignable']} :"
                    " un étage est tombé, voir plus haut)"
                )
        for e in self.etages:
            if self.dry_run:
                marque, detail = "·", "plan"
            else:
                marque = "✓" if e["ok"] else "✗"
                detail = f"{e.get('secondes', '—')} s" if e["ok"] else e["etape"]
            self.dire(f"    {marque} étage {e['niveau']:2d}  {detail}")
        return etat


# argv[0] d'un interpréteur Python : python, python3, python3.12, une
# construction suffixée (python3.13t, python3.12d), pypy3, chemin d'un venv
# compris.
_INTERPRETE = re.compile(r"(?:python|pypy)[0-9.]*[dmt]*")
# Une grappe d'options courtes qui finit par -m : la valeur, collée
# (« -mpaquet.module », « -Impaquet.module ») ou vide quand le module est
# l'argument suivant (« -m », « -Im »).
_MODULE = re.compile(r"-[A-Za-z]*m(.*)")


def _execute_un_script(arguments):
    """La ligne de commande `arguments` (liste de str) est-elle un
    interpréteur Python dont un argument nomme un des SCRIPTS ?

    argv[0] doit être un interpréteur : un shell, un « timeout » ou un
    éditeur qui nomme le script n'exécute pas de Python. Après lui, TOUS les
    arguments comptent, par leur basename ; un module donné à -m compte par
    son dernier composant, « paquet.module » valant « module.py ». Un
    débogueur (pydevd, debugpy), un profileur (cProfile) ou coverage occupe
    la place du script et ne reçoit le test long qu'en argument : seul un
    balayage de toute la ligne le voit, sans liste d'enveloppes à tenir.

    Le verrou protège une destruction : un processus Python qui nomme un
    script sans l'exécuter fait refuser à tort, ce qui coûte un message,
    alors qu'une descente manquée se fait détruire son arbre.
    """
    if not arguments or not _INTERPRETE.fullmatch(os.path.basename(arguments[0])):
        return False
    reste = iter(arguments[1:])
    for argument in reste:
        module = _MODULE.fullmatch(argument)
        if module:
            valeur = module.group(1) or next(reste, "")
            nom = valeur.rsplit(".", 1)[-1] + ".py"
        else:
            nom = os.path.basename(argument)
        if nom in SCRIPTS:
            return True
    return False


def _lance_une_descente(pid, proc="/proc"):
    """`pid` est-il un interpréteur Python dont la ligne de commande nomme
    UN des scripts de descente ?

    La ligne de commande, lue dans `proc`/<pid>/cmdline, passe par
    _execute_un_script : seul un interpréteur Python compte, pas un shell
    qui nomme le script. Le script se compare par NOM DE FICHIER, pas
    par suffixe : « test_longtest_install_nixos.py » n'est pas
    « install_nixos.py », et le chemin complet qu'un interpréteur reçoit se
    reconnaît toujours.
    """
    try:
        with open(f"{proc}/{int(pid)}/cmdline", "rb") as fh:
            brut = fh.read()
    except (OSError, ValueError):
        return False
    # Chaque argument se termine par NUL, le dernier compris.
    arguments = [os.fsdecode(a) for a in brut.split(b"\0")]
    if arguments and not arguments[-1]:
        arguments.pop()
    # LES scripts, tous : deux tests longs se disputent la RAM, le disque et
    # ~/.ssh/config aussi sûrement que deux descentes de la même pile.
    return _execute_un_script(arguments)


def descente_vivante(pid):
    """Le processus `pid` est-il une descente EN COURS ?

    Le PID seul ne suffirait pas : les numéros se réutilisent, et rien ne dit
    qu'un rapport vieux d'une semaine ne porte pas le PID d'un shell
    d'aujourd'hui. La ligne de commande est donc lue aussi.
    """
    return bool(pid) and _lance_une_descente(pid)


def _ascendance(pid, proc="/proc"):
    """`pid` et ses ancêtres, lus de parent en parent dans `proc`/<pid>/stat.

    Le nom de commande, entre parenthèses, peut contenir espaces et
    parenthèses : le parent est le 2e champ après la DERNIÈRE « ) ». La
    remontée s'arrête sur un stat illisible, sur le PID 0 et sur un PID
    déjà vu.
    """
    vus = set()
    while pid > 0 and pid not in vus:
        vus.add(pid)
        try:
            with open(f"{proc}/{pid}/stat", "rb") as fh:
                stat = fh.read()
            pid = int(stat[stat.rindex(b")") + 1 :].split()[1])
        except (OSError, ValueError, IndexError):
            break
    return vus


def autre_descente(proc="/proc", moi=None):
    """Les PID des AUTRES descentes vivantes, lues dans `proc`.

    `moi` (os.getpid() par défaut) et tous ses ancêtres sont exclus : le
    shell ou le lanceur qui a démarré ce processus nomme souvent le script,
    et ce processus-ci peut lui-même en être un.

    Le contrôle ne dépend d'aucun rapport : une descente lancée avant que le
    rapport porte un PID n'en écrit jamais, et détruire pendant qu'une
    descente tourne n'est jamais juste, quel que soit le rapport choisi.
    /proc plutôt que pgrep : « pgrep -f » attrape aussi le shell qui
    l'invoque.
    """
    exclus = _ascendance(os.getpid() if moi is None else moi, proc)
    vivants = []
    try:
        entrees = os.listdir(proc)
    except OSError:
        return vivants
    for entree in entrees:
        if not entree.isdigit() or int(entree) in exclus:
            continue
        if _lance_une_descente(entree, proc):
            vivants.append(int(entree))
    return sorted(vivants)


def joindre_racine(cible, jump=""):
    """Le dict d'hôte d'une racine empruntée, ou None si elle ne répond pas.

    `sudo` est DÉDUIT, pas supposé : sur un hôte joint en root, préfixer les
    commandes de « sudo » échoue là où l'image n'en a pas, et sur un hôte
    joint en utilisateur, ne pas le mettre échoue partout.
    """
    hote = {"target": cible, "jump": jump or "", "sudo": ""}
    code, out = pve.run(hote, "id -u", 60)
    if code:
        dire(f"  ✗ {cible} : injoignable en ssh.")
        return None
    if pve.strip_ssh_noise(out).strip() != "0":
        hote["sudo"] = "sudo "
        code, _o = pve.run(hote, "true", 60)
        if code:
            dire(f"  ✗ {cible} : sudo demande un mot de passe.")
            return None
    return hote


def profondeur_de(cible):
    """La profondeur d'imbrication de `cible`, d'après sa chaîne de rebonds.

    C'est la seule mesure lisible de l'extérieur, et elle est exacte pour
    les hôtes qu'une descente a déployés : elle écrit elle-même ces entrées,
    un ProxyJump par étage.
    """
    try:
        from script.todo.todo import TODO

        return nesting.depth_from_jumps(TODO._ssh_jump_depth(cible))
    except Exception:  # noqa: BLE001 - une profondeur inconnue vaut 1
        return 1


def mener(argv, description, famille, classe, couts=None):
    """La ligne de commande, le plan, la descente et le rapport.

    Identique d'une pile à l'autre à quatre choses près : ce qu'on annonce, la
    famille — qui nomme les fichiers et filtre les rapports —, la classe qui
    porte les verbes, et ce que coûte un étage.
    """
    parseur = argparse.ArgumentParser(description=description)
    # Trois par défaut, et c'est une MESURE, pas une prudence : les trois
    # premiers étages coûtent 280, 495 et 1 064 secondes — une demi-heure en
    # tout. Le quatrième en a coûté 7 h 18 d'installation et 4 h 20 d'amorçage
    # sur la même machine. Un défaut à dix promettait ce qu'aucune machine ne
    # peut tenir ; la profondeur reste un paramètre, et c'est à qui la demande
    # de savoir ce qu'il demande.
    parseur.add_argument("--depth", type=int, default=3)
    parseur.add_argument("--dry-run", action="store_true")
    parseur.add_argument("--detruire", action="store_true")
    # Partir d'un hôte qu'on POSSÈDE DÉJÀ. Créer une VM de tête pour héberger
    # un hyperviseur qu'on a sous la main coûte cinq minutes et un étage
    # d'imbrication — donc de la lenteur — pour rien.
    parseur.add_argument(
        "--hote",
        default="",
        help="partir d'un hôte existant (alias ssh ou user@adresse)"
        " au lieu de créer une VM de premier étage",
    )
    parseur.add_argument("--jump", default="", help="rebond ssh pour joindre --hote")
    parseur.add_argument(
        "--rapport",
        default="",
        help="avec --detruire : le rapport à défaire (chemin, ou nom dans"
        " ~/.erplibre/longtest) au lieu du plus récent",
    )
    args = parseur.parse_args(argv)

    journal = os.path.expanduser(
        f"~/.erplibre/longtest/{famille.nom_base}-{time.strftime('%Y%m%d-%H%M%S')}.log"
    )
    os.makedirs(os.path.dirname(journal), exist_ok=True)
    if args.detruire:
        # « --dry-run » était ignoré ici : la prudence naturelle avant une
        # destruction détruisait pour de vrai.
        return detruire(
            famille, journal, dry_run=args.dry_run, jump=args.jump, choisi=args.rapport
        )

    racine, profondeur_racine = None, 0
    if args.hote:
        racine = joindre_racine(args.hote, args.jump)
        if racine is None:
            return 1
        profondeur_racine = profondeur_de(args.hote)
        # La capacité de la RACINE, pas celle d'ici. Dimensionner le plan sur
        # la machine locale quand les étages vivent ailleurs annoncerait des
        # étages qui ne tiennent pas.
        coeurs, ram, disque = capacite_distante(racine)
        if not coeurs:
            print(f"\n  ✗ {args.hote} : capacité illisible.\n")
            return 1
        print(f"\n  racine : {args.hote}, déjà au niveau {profondeur_racine}")
    else:
        coeurs, ram, disque = capacite_hote()
    ou = args.hote or "machine locale"
    print(f"\n  {ou} : {coeurs} cœurs, {ram} Mo disponibles, {disque} Go de disque")
    plan = nesting.nesting_plan(args.depth, coeurs, ram, disque, couts)
    print(f"\n  {'étage':>5}  {'vCPU':>4}  {'RAM':>9}  {'disque':>8}")
    for n in plan["niveaux"]:
        print(
            f"  {n['niveau']:>5}  {n['vcpu']:>4}  {n['ram']:>6} Mo  {n['disque']:>5} Go"
        )
    if plan["arret"]:
        # Les TROIS plafonds, pas seulement celui qui borne : sans eux on
        # ajoute la ressource nommée sans savoir de combien, ni laquelle
        # bornera ensuite.
        plafonds = " · ".join(
            f"{nom} {valeur}" for nom, valeur in plan["plafonds"].items()
        )
        print(
            f"\n  ⚠ demandée {plan['demandee']}, atteignable"
            f" {plan['atteignable']} — c'est le {plan['arret']} qui borne"
            f"\n    profondeur permise par chaque ressource : {plafonds}"
        )
    if not plan["niveaux"]:
        if args.depth < 1:
            print(f"\n  profondeur demandée : {args.depth} — rien à faire.\n")
            return 0
        print("\n  ✗ pas même un étage ne tient sur cette machine.\n")
        return 1
    print(f"\n  journal : {journal}")
    if args.dry_run:
        print("  --dry-run : rien ne sera créé.\n")
    chemin = journal[:-4] + ("-dryrun.json" if args.dry_run else ".json")
    descente = classe(plan, journal, args.dry_run, chemin, racine, profondeur_racine)
    # La racine est-elle en état d'héberger ? Le même contrôle que celui de
    # fin d'étage — un hôte emprunté n'a pas été préparé par nous, et rien ne
    # garantit que sa pile est debout.
    if racine and not args.dry_run and not descente.controler(racine):
        print(f"\n  ✗ {args.hote} ne peut pas héberger d'étage.\n")
        return 1
    rapport = descente.parcourir()
    with open(chemin, "w", encoding="utf-8") as fh:
        json.dump(rapport, fh, indent=2)
    print(f"\n  rapport : {chemin}\n")
    # En essai à blanc, c'est le PLAN qui est complet ou non — aucune
    # profondeur n'a été atteinte. Hors essai, « non nul » ne suffisait pas :
    # une descente morte au deuxième étage sur dix rendait 0.
    if args.dry_run:
        return 0 if rapport["atteignable"] == rapport["demandee"] else 1
    return 0 if rapport["atteinte"] == rapport["demandee"] else 1


class Famille:
    """Ce qu'une pile doit dire d'elle aux fonctions qui détruisent.

    Trois choses, et pas une de plus : son nom d'outil — qui filtre les
    rapports —, le préfixe de ses machines, et comment on défait une machine
    imbriquée chez son parent.

    `detruire_une(parent_alias, identite, nom, journal)` rend True quand la
    machine a disparu. Pour l'enfant d'une racine EMPRUNTÉE, elle reçoit en
    plus `hote=`, le dict que rend joindre_racine : une pile qui peut partir
    d'un hôte existant (--hote) doit l'accepter.

    `sonder_une`, facultative, prend les mêmes arguments et ne fait que lire :
    elle dit ce que detruire_une ferait, et rend False quand celle-ci
    échouerait. « --detruire --dry-run » l'appelle quand la pile la fournit.
    """

    def __init__(self, outil, nom_base, detruire_une, sonder_une=None):
        self.outil = outil
        self.nom_base = nom_base
        self.detruire_une = detruire_une
        self.sonder_une = sonder_une


def dernier_rapport(outil="", prefixe=""):
    """Le rapport le plus récent qui NOMME quelque chose à défaire, ou {}.

    C'est le SEUL enregistrement de ce que la descente a créé : un couple
    (alias du parent, VMID) par étage. Détruire d'après lui, et non d'après
    les noms, est toute la différence entre défaire son propre travail et
    effacer une machine qui se trouve porter un nom voisin.

    Sont ÉCARTÉS, outre les essais à blanc et les rapports d'une autre pile :

    * celui d'une descente VIVANTE. Le rapport s'écrit VM par VM : la
      descente en cours en a un sur le disque, et c'est le plus récent. Le
      retenir ferait détruire l'arbre sous le processus qui installe encore.

    * celui qui n'a RIEN créé (nomme_une_machine). Un second lancement qui
      meurt avant toute création — « le disque existe déjà », parent refusé —
      écrit un rapport sous un horodatage plus tardif. Retenu, il masquerait
      le rapport qui nomme les VM réelles : « 0 VM imbriquée(s) », puis
      l'étage 1 visé par son NOM, « --remove-all-storage » emportant les
      étages 2 et suivants sans les avoir arrêtés ni nommés.

    * celui qui est DÉFAIT (marquer_defait) : ses machines sont parties, et
      le relire masquerait le rapport plus ancien d'une descente encore
      debout, qui devient ainsi le suivant à défaire.
    """
    dossier = dossier_rapports()
    try:
        fichiers = sorted(f for f in os.listdir(dossier) if f.endswith(".json"))
    except OSError:
        return {}
    for nom in reversed(fichiers):
        rapport, raison = rapport_defaisable(os.path.join(dossier, nom), outil, prefixe)
        if raison.startswith("descente EN COURS"):
            dire(f"  ⏳ {raison} : {nom} ignoré")
        if rapport:
            return rapport
    return {}


def dossier_rapports():
    return os.path.expanduser("~/.erplibre/longtest")


def rapport_defaisable(chemin, outil="", prefixe=""):
    """(rapport, "") si le rapport `chemin` peut être défait, sinon ({}, raison).

    Les filtres de dernier_rapport, pour un fichier : « --rapport » nomme un
    rapport précis, et il passe par les mêmes refus que le plus récent.
    """
    nom = os.path.basename(chemin)
    try:
        with open(chemin, encoding="utf-8") as fh:
            rapport = json.load(fh)
    except (OSError, ValueError):
        return {}, "rapport illisible"
    if rapport.get("dry_run"):
        return {}, "essai à blanc : il n'a rien créé"
    # Le rapport d'une AUTRE pile. Le dossier et le motif « *.json » sont
    # partagés : sans ce filtre, « deep_qemu --detruire » prendrait le
    # rapport le plus récent — pouvant être celui d'une descente Proxmox —
    # et lancerait « virsh undefine » d'après lui.
    #
    # Un rapport écrit avant le champ « outil » n'en a pas. Le refuser le
    # rendrait indéfaisable, et le laisser passer ramènerait le danger :
    # c'est le NOM DE FICHIER qui tranche, puisqu'il porte le préfixe de
    # la pile — « deep-pve-<horodatage>.json ».
    if outil:
        declare = rapport.get("outil")
        if declare != outil and not (
            declare is None and prefixe and nom.startswith(prefixe)
        ):
            return {}, f"rapport d'une autre pile ({declare or '?'})"
    if descente_vivante(rapport.get("pid")):
        return {}, f"descente EN COURS ({rapport['pid']})"
    if rapport.get("defait"):
        return {}, f"déjà défait ({rapport['defait']})"
    if not any(nomme_une_machine(e) for e in rapport.get("etages") or []):
        return {}, "il ne nomme aucune machine créée"
    rapport["fichier"] = chemin
    return rapport, ""


def marquer_defait(chemin):
    """Note dans le rapport qu'il est défait ; rend False si l'écriture échoue.

    L'écriture passe par un fichier voisin renommé : interrompue, elle laisse
    le rapport tel qu'il était, jamais tronqué.
    """
    try:
        with open(chemin, encoding="utf-8") as fh:
            rapport = json.load(fh)
        rapport["defait"] = time.strftime("%Y-%m-%d %H:%M:%S")
        temporaire = chemin + ".tmp"
        with open(temporaire, "w", encoding="utf-8") as fh:
            json.dump(rapport, fh, indent=2)
        os.replace(temporaire, chemin)
    except (OSError, ValueError):
        return False
    return True


def nomme_une_machine(etage):
    """L'étage désigne-t-il une machine que la descente a créée ?

    Il faut « cree » (vrai par défaut : les rapports anciens ne l'ont pas)
    ET une trace de la machine : identité chez le parent, UUID, nom ou alias.
    parcourir inscrit aussi l'étage dont la création n'a pas eu lieu —
    parent refusé, création échouée — avec son seul niveau : un rapport qui
    n'a que ceux-là n'a rien créé, et il ne doit pas masquer un rapport plus
    ancien qui nomme ses machines.
    """
    return bool(
        etage.get("cree", True)
        and (
            identite_de(etage)
            or etage.get("uuid")
            or etage.get("nom")
            or etage.get("alias")
        )
    )


def identite_de(etage):
    """L'identifiant de la machine SUR SON PARENT, ou "".

    Un VMID chez Proxmox, un UUID libvirt ailleurs — d'où une chaîne, et non
    un entier. « vmid » est l'ancien nom du champ : les rapports écrits avant
    ce changement le portent encore, et ils doivent rester défaisables.
    """
    valeur = etage.get("identite") or etage.get("vmid")
    return "" if valeur in (None, "") else str(valeur)


def a_defaire(rapport, nom_base=""):
    """[(niveau, parent_alias, vmid, nom)] du plus PROFOND au plus haut.

    Trié sur le niveau LU dans le rapport, pas déduit du nom. La version
    d'avant comptait les « + » de l'alias — or `alias_etage` remplace le « + »
    du parent par un « - », donc chaque alias en portait exactement UN et le
    tri ne triait rien. La destruction partait du plus HAUT : « qm destroy
    --purge » sur l'étage 2 emportait le disque contenant les étages 3 et
    suivants, sans les avoir arrêtés ni nommés.
    """
    etages = [
        e
        for e in (rapport.get("etages") or [])
        if identite_de(e)
        and e.get("parent_alias")
        # « cree » est le seul champ qui dise que la machine est à NOUS. Les
        # deux autres conditions ne protégeaient que par accident : elles
        # tenaient parce que rien ne décrivait un hôte emprunté. Depuis qu'une
        # descente peut PARTIR d'une machine existante, il faut le dire.
        and e.get("cree", True)
    ]
    etages.sort(key=lambda e: -int(e["niveau"]))
    return [
        (
            int(e["niveau"]),
            e["parent_alias"],
            identite_de(e),
            # Le nom ÉCRIT par la descente. Le déduire du numéro d'étage
            # supposait que nom_etage ne changera jamais — un rapport ancien
            # aurait alors nommé des machines qui ne sont pas les siennes.
            e.get("nom") or (nom_base and nom_etage(int(e["niveau"]), nom_base)),
        )
        for e in etages
    ]


def rafraichir_pools():
    """Fait relire leur répertoire aux pools libvirt actifs. Rend sans rien
    dire, réussite ou non.

    « undefine --remove-all-storage » ne retire que les disques que libvirt
    connaît comme volumes. Un disque écrit hors libvirt (par root, sous
    sudo) n'en est un qu'après relecture de son pool ; sinon libvirt le
    déclare non géré et le laisse, en root 0600, hors de portée de
    l'utilisateur. Ce n'est qu'une relecture : un échec n'empêche pas la
    destruction, il laisse seulement ce disque-là.
    """
    try:
        pools = subprocess.run(
            virsh_local("pool-list", "--name"),
            capture_output=True,
            text=True,
            timeout=60,
        )
        if pools.returncode:
            return
        for pool in pools.stdout.split():
            subprocess.run(
                virsh_local("pool-refresh", pool),
                capture_output=True,
                text=True,
                timeout=120,
            )
    except (OSError, subprocess.SubprocessError):
        return


def etat_racine(journal, nom, attendu=None, cree=True, muet=False):
    """Ce qu'est le domaine libvirt local `nom` pour ce rapport, sans y toucher.

    Rend « absente » (aucun domaine), « pas créée » (ni UUID ni preuve que la
    descente l'a créé : rien à défaire), « nôtre » (l'UUID noté, ou à défaut
    le nom d'un rapport ancien), ou "" quand il ne faut PAS y toucher : un
    autre UUID sous ce nom, ou un état illisible. `muet` tait les messages,
    pour un contrôle préalable dont l'appelant redit lui-même le refus.
    """
    # `nom` est OBLIGATOIRE : une fonction qui lance
    # « virsh undefine --remove-all-storage » ne devine pas sa cible. Elle le
    # faisait — `nom_etage(1)` — et le repli désignait la machine numéro 1 de
    # la pile, quelle que soit celle dont parlait le rapport.
    existe = subprocess.run(
        virsh_local("dominfo", nom),
        capture_output=True,
        text=True,
        env=dict(os.environ, LC_ALL="C"),
    )
    if existe.returncode:
        message = (existe.stderr or "").strip()
        # Seul un refus de virsh qui dit « domaine inconnu » vaut « déjà
        # défait » ; sudo qui refuse ou libvirtd arrêté ne disent rien de la
        # machine, qui peut tourner : la compter défaite la laisserait
        # debout sans que personne le sache.
        if "failed to get domain" in message.lower() or (
            "domain not found" in message.lower()
        ):
            if not muet:
                dire(f"    — {nom} : aucun domaine libvirt", journal)
            return "absente"
        if not muet:
            dire(
                f"    ✗ virsh dominfo {nom} : {message[:160] or 'échec'}"
                " — l'état de la machine est inconnu, rien touché",
                journal,
            )
        return ""
    if attendu:
        vu = Descente.uuid_libvirt(nom)
        if vu != attendu:
            if not muet:
                dire(
                    f"    ✗ {nom} : UUID {vu or '—'} au lieu de {attendu} —"
                    " ce n'est PAS notre machine, rien touché",
                    journal,
                )
            return ""
    elif cree:
        if not muet:
            dire(f"    ⚠ {nom} : rapport sans UUID, identifié par son NOM", journal)
    else:
        # Ni UUID, ni preuve que la machine est à nous : on ne touche à rien.
        # Une descente PARTIE d'un hôte existant n'a jamais d'UUID libvirt
        # local ; le repli par le nom aurait effacé un homonyme, disques
        # compris, avec « --remove-all-storage ».
        if not muet:
            dire(f"    — {nom} : pas créé par cette descente, rien touché", journal)
        return "pas créée"
    return "nôtre"


def detruire_etage1(journal, nom, dry_run=False, attendu=None, cree=True):
    """Le domaine libvirt du premier étage — le SEUL qui en soit un.

    La boucle d'avant tournait sur trente niveaux avec une condition morte, et
    sa branche « niveau == 1 » était vraie même quand la descente n'avait
    jamais rien créé : « virsh undefine --remove-all-storage » partait alors
    sur un domaine qui pouvait être n'importe quoi, sortie capturée, sans un
    mot.

    `attendu` : l'UUID que le rapport a noté à la création. C'est LUI qui
    identifie la machine, pas son nom. Un nom se réutilise — la VM d'une
    descente précédente qu'on voulait garder, ou une machine sans rapport qui
    porte celui-là — et « --remove-all-storage » efface un disque pour de bon.
    Un rapport ancien n'a pas d'UUID : on procède alors comme avant, par le
    nom, faute de mieux, mais en le disant.
    """
    etat = etat_racine(journal, nom, attendu, cree)
    if not etat:
        return False
    if etat != "nôtre":
        return True
    if dry_run:
        dire(f"    [à blanc] virsh undefine {nom} --remove-all-storage", journal)
        return True
    # Les gestes visent l'UUID vérifié quand il y en a un : entre la
    # vérification et le geste, le nom peut être passé à un autre domaine.
    cible = attendu or nom
    # La réservation DHCP que deploy_qemu.py a posée part avant la
    # définition, qui seule dit quelle MAC la VM portait.
    subprocess.run(
        [
            "sh",
            "-c",
            module_qemu().ip_release_shell(cible, shlex.join(virsh_local(invite=True))),
        ],
        capture_output=True,
        text=True,
    )
    rafraichir_pools()
    # « --remove-all-storage » retire les VOLUMES du domaine — disque dans
    # son pool, seed dans le sien — et laisse l'image de base du cache, qui
    # n'est pas un disque du domaine.
    subprocess.run(
        virsh_local("destroy", cible, invite=True),
        capture_output=True,
        text=True,
    )
    res = subprocess.run(
        virsh_local("undefine", cible, "--nvram", "--remove-all-storage", invite=True),
        capture_output=True,
        text=True,
    )
    if res.returncode:
        dire(f"    ✗ virsh undefine {nom} : {res.stderr.strip()[:160]}", journal)
        return False
    # Les journaux libvirt du domaine, que « undefine » garde : seulement
    # après un undefine réussi. Leur dossier appartient à root : l'effacement
    # passe par sudo hors root, même quand virsh n'en a pas besoin, « -n »
    # sans terminal comme pour virsh_local.
    sudo_rm = ""
    if os.geteuid() != 0:
        sudo_rm = "sudo " if sys.stdin.isatty() else "sudo -n "
    subprocess.run(
        [
            "sh",
            "-c",
            module_qemu().logs_remove_shell(nom, shlex.join(virsh_local()), sudo_rm),
        ],
        capture_output=True,
        text=True,
    )
    dire(f"    ✓ {nom} (libvirt)", journal)
    return True


def racines_du_rapport(rapport, nom_base=""):
    """[(nom, uuid, cree)] des machines de niveau 1, dans l'ordre du rapport.

    Une descente en inscrit une ; un test long qui crée une VM par système en
    inscrit une par machine encore debout. Sans aucune entrée de niveau 1, la
    liste porte une seule racine, nommée `nom_etage(1, nom_base)` et sans
    UUID : detruire_etage1 la cherche alors par son nom, et le dit.

    Un rapport qui porte une racine EMPRUNTÉE (--hote) n'a aucune racine
    libvirt locale : son étage 1 est un enfant créé chez le nœud, défait là
    par a_defaire. La liste est alors vide ; le lire comme un domaine local
    ferait effacer, par son NOM, un homonyme qui n'a rien à voir.
    """
    if rapport.get("racine"):
        return []
    racines = [
        (
            e.get("nom") or nom_etage(1, nom_base),
            e.get("uuid"),
            bool(e.get("cree", True)),
        )
        for e in (rapport.get("etages") or [])
        if int(e.get("niveau", 0)) == 1
    ]
    return racines or [(nom_etage(1, nom_base), None, True)]


def _sonder(famille, liste, emprunte, joindre, journal):
    """L'essai à blanc du défaire : chaque machine lue chez son parent.

    Rend le nombre de machines que le défaire ne pourrait pas atteindre. Le
    nœud emprunté est rejoint comme au défaire — rebond, sudo déduit —, ce
    qui dit déjà s'il répond.
    """
    if not famille.sonder_une:
        return 0
    dire("\n  état chez les parents :", journal)
    echecs = 0
    for _niveau, parent_alias, identite, nom in liste:
        if emprunte and parent_alias == emprunte.get("alias"):
            hote = joindre(parent_alias)
            ok = bool(hote) and famille.sonder_une(
                parent_alias, identite, nom, journal, hote=hote
            )
            if not hote:
                dire(
                    f"    ✗ {nom} ({identite}) sur {parent_alias} : injoignable",
                    journal,
                )
        else:
            ok = famille.sonder_une(parent_alias, identite, nom, journal)
        echecs += not ok
    return echecs


def detruire(famille, journal=None, dry_run=False, jump="", choisi="", avant=None):
    """Défait ce que le DERNIER rapport dit avoir créé, du plus profond.

    Rien d'autre : chaque machine visée est nommée par le rapport, avec
    l'identifiant noté à sa création, jamais choisie d'après un préfixe de
    nom. Les étages imbriqués partent d'abord, chez leur parent, puis CHAQUE
    machine de niveau 1 (racines_du_rapport). Une seule confirmation couvre
    le tout.

    Un rapport à racine EMPRUNTÉE (--hote) n'a aucune racine locale : tous
    ses étages sont défaits chez leur parent, le nœud emprunté rejoint par
    joindre_racine avec le rebond que le rapport a noté.

    `jump`, le --jump de la ligne de commande, remplace le rebond noté au
    rapport : un rapport écrit sans lui, ou dont le rebond a changé, se
    défait quand même. `choisi`, le --rapport de la ligne de commande,
    nomme le rapport à défaire — un chemin, ou un nom du dossier des
    rapports — au lieu du plus récent, avec les mêmes refus
    (rapport_defaisable).

    Un défaire dont rien ne reste debout marque son rapport « défait » :
    relancé, il passe au rapport précédent au lieu de relire celui-ci.

    Chaque racine locale est lue avant tout (etat_racine) : quand le rapport
    a des étages imbriqués, une racine qui n'est pas celle du rapport, ou
    dont l'état se lit mal, arrête le défaire avant qu'un seul ne parte.

    En essai à blanc, rien n'est arrêté ni détruit : chaque machine imbriquée
    est seulement lue chez son parent (_sonder), chaque racine en local, et le
    code dit si le défaire les atteindrait toutes.

    `avant(a_blanc)` : ce que l'appelant défait hors des VM (bases,
    processus), sous les mêmes garde-fous. Il n'est appelé ni quand une
    descente tourne ni sans rapport ; avec `dry_run`, il l'est à blanc
    (`a_blanc` vrai) après la liste des VM ; sinon après la confirmation,
    avant la première VM, et jamais sur un refus.

    Rend 0 quand rien ne reste debout, 1 quand une descente tourne, quand la
    confirmation est refusée, ou quand une racine ou un étage reste debout ;
    en essai à blanc, 1 quand une machine imbriquée serait hors d'atteinte.
    """
    # Avant tout : refuser tant qu'une descente tourne. Elle installe encore
    # sur les machines qu'on s'apprête à détruire, et son rapport peut être
    # celui qu'on vient de choisir.
    autres = autre_descente()
    if autres:
        dire(
            f"  ⛔ une descente tourne ({', '.join(map(str, autres))}) :"
            " rien ne sera détruit.",
            journal,
        )
        dire("  Attendre qu'elle finisse, ou l'arrêter d'abord.", journal)
        return 1
    if choisi:
        chemin = choisi
        if os.path.sep not in chemin:
            chemin = os.path.join(dossier_rapports(), chemin)
        rapport, raison = rapport_defaisable(chemin, famille.outil, famille.nom_base)
        if not rapport:
            dire(f"  ✗ {chemin} : {raison}, rien à défaire.", journal)
            return 1
    else:
        rapport = dernier_rapport(famille.outil, famille.nom_base)
    if not rapport:
        dire("  aucun rapport de descente : rien à défaire.", journal)
        dire(
            "  (les entrées ~/.ssh/config orphelines : menu de nettoyage)",
            journal,
        )
        return 0
    emprunte = rapport.get("racine") or {}
    liste = a_defaire(rapport, famille.nom_base)
    racines = racines_du_rapport(rapport, famille.nom_base)
    total = len(liste) + len(racines)
    dire(f"  rapport : {rapport.get('fichier')}", journal)
    if emprunte:
        dire(
            f"  {len(liste)} VM créée(s) depuis l'hôte emprunté"
            f" {emprunte.get('alias')} :",
            journal,
        )
    else:
        dire(
            f"  {len(liste)} VM imbriquée(s) + "
            + (
                "l'étage 1 :" if len(racines) == 1 else f"{len(racines)} VM d'étage 1 :"
            ),
            journal,
        )
    for niveau, parent_alias, identite, nom in liste:
        dire(
            f"    étage {niveau:2d}  {nom} ({identite}) sur {parent_alias}",
            journal,
        )
    for nom, _uuid, _cree in racines:
        dire(f"    étage  1  {nom} (libvirt)", journal)
    # Le nœud emprunté se joint comme à la création : par son rebond, sudo
    # déduit à nouveau, une seule fois pour tous ses enfants. None : il ne
    # répond pas, et ses enfants restent debout sans qu'on les touche.
    noeud = {}
    rebond = jump or emprunte.get("jump") or ""

    def joindre(alias):
        if alias not in noeud:
            noeud[alias] = joindre_racine(alias, rebond)
        return noeud[alias]

    # Les racines locales sont LUES avant tout le reste. Une racine qui n'est
    # pas celle du rapport — même nom, autre UUID : une descente plus récente
    # — porte des étages qui ne sont pas les siens non plus, joints par les
    # mêmes alias : défaire ceux-ci d'abord détruirait le travail d'une autre.
    etrangeres = [
        (nom, uuid, cree)
        for nom, uuid, cree in racines
        if not etat_racine(journal, nom, uuid, cree and not emprunte, muet=True)
    ]
    if dry_run:
        hors_atteinte = _sonder(famille, liste, emprunte, joindre, journal)
        for nom, uuid, cree in racines:
            etat_racine(journal, nom, uuid, cree and not emprunte)
        hors_atteinte += len(etrangeres)
        if avant is not None:
            avant(True)
        dire("\n  --dry-run : rien ne sera détruit.", journal)
        if hors_atteinte:
            dire(f"  ⚠ {hors_atteinte} machine(s) hors d'atteinte du défaire.", journal)
        return 1 if hors_atteinte else 0
    # Sans étage imbriqué, chaque racine se défait seule et detruire_etage1
    # refuse déjà celle qui n'est pas la nôtre : seule une chaîne d'étages
    # sous une racine douteuse justifie de tout arrêter.
    if etrangeres and liste:
        for nom, uuid, cree in etrangeres:
            etat_racine(journal, nom, uuid, cree and not emprunte)
        dire(
            "  ⛔ une racine n'est pas celle du rapport, ou se lit mal :"
            " rien ne sera détruit.",
            journal,
        )
        return 1
    # Une confirmation, parce que « --purge » emporte les disques et que le
    # menu lance cette option d'une seule touche.
    reponse = input("\n  Détruire tout cela ? (tapez OUI) : ").strip()
    if reponse != "OUI":
        dire("  annulé.", journal)
        return 1
    if avant is not None:
        avant(False)
    faits, detruits, echecs = 0, [], []
    for niveau, parent_alias, identite, nom in liste:
        if emprunte and parent_alias == emprunte.get("alias"):
            hote = joindre(parent_alias)
            if hote:
                ok = famille.detruire_une(
                    parent_alias, identite, nom, journal, hote=hote
                )
            else:
                dire(
                    f"    ✗ {nom} ({identite}) sur {parent_alias} : rien touché",
                    journal,
                )
                ok = False
        else:
            ok = famille.detruire_une(parent_alias, identite, nom, journal)
        if ok:
            faits += 1
            detruits.append(niveau)
        else:
            echecs.append((niveau, nom))
    # Chaque racine compte pour un dans le total, défaite ou non : le
    # décompte final se lit contre len(liste) + len(racines). L'échec de
    # l'une n'arrête pas les suivantes. Sous une racine empruntée, le repli
    # par le NOM est refusé même si une racine locale était listée.
    debout = []
    for nom, uuid, cree in racines:
        if detruire_etage1(journal, attendu=uuid, nom=nom, cree=cree and not emprunte):
            faits += 1
        else:
            debout.append(nom)
    # Un étage imbriqué vit dans le disque de son parent. Celui qui n'a pas
    # été défait est emporté quand une machine plus haut dans sa chaîne l'a
    # été : la racine locale, ou un étage de niveau inférieur. Sinon il est
    # DEBOUT — toujours le cas de l'étage 1 d'un hôte emprunté, qu'aucun
    # disque à nous ne contient. Sous une racine empruntée, detruire_etage1
    # rend vrai pour une racine qu'il refuse de toucher : ce refus n'emporte
    # aucun disque, et ne vaut donc pas racine défaite.
    racine_defaite = bool(racines) and not debout and not emprunte
    emportes = [
        (n, nom) for n, nom in echecs if racine_defaite or any(d < n for d in detruits)
    ]
    restes = [e for e in echecs if e not in emportes]
    niveaux_restes = {n for n, _nom in restes}
    # Les alias ssh des seules machines défaites : une machine encore debout
    # (et ce qu'elle contient) garde les siens, ils servent à l'atteindre.
    restant = {
        id(e)
        for e in rapport.get("etages") or []
        if (
            int(e.get("niveau", 0)) == 1
            and not e.get("parent_alias")
            and (e.get("nom") or nom_etage(1, famille.nom_base)) in debout
        )
        or (e.get("parent_alias") and int(e.get("niveau", 0)) in niveaux_restes)
    }
    retirer_alias(
        dict(
            rapport,
            etages=[
                e
                for e in rapport.get("etages") or []
                if id(e) not in restant and not (debout and int(e.get("niveau", 0)) > 1)
            ],
        ),
        journal,
        famille.nom_base,
    )
    if not debout and not restes:
        if not marquer_defait(rapport["fichier"]):
            dire(f"  ⚠ {rapport['fichier']} : impossible d'y noter « défait »", journal)
        # Tout est défait ; l'écart dit combien l'ont été avec le disque de
        # leur parent plutôt que par leur propre destruction.
        porteur = "de l'étage 1" if racine_defaite else "de leur parent"
        dire(
            f"\n  {total} / {total} défait(s)."
            + (
                f"  ({len(emportes)} injoignable(s), emporté(s) avec le"
                f" disque {porteur}.)"
                if emportes
                else ""
            ),
            journal,
        )
        return 0
    defaits = faits + len(emportes)
    if debout:
        dire(
            f"\n  {defaits} / {total} défait(s)."
            f"  ⚠ l'étage 1 est DEBOUT ({', '.join(debout)}) :"
            " ce qu'il contient vit encore.",
            journal,
        )
    else:
        dire(
            f"\n  {defaits} / {total} défait(s).  ⚠ encore debout chez leur"
            " parent : " + ", ".join(f"{nom} (étage {n})" for n, nom in sorted(restes)),
            journal,
        )
    return 1


def retirer_alias(rapport, journal=None, nom_base=""):
    """Retire de ~/.ssh/config les entrées de la descente défaite.

    Sans cela, elles survivaient aux machines : des entrées mortes dont le
    ProxyJump désigne un hôte qui n'existe plus, et qu'on retrouve plus tard
    sans savoir à quoi elles servaient.
    """
    alias = []
    for etage in rapport.get("etages") or []:
        # Seulement les nôtres. L'entrée ssh d'un hôte EMPRUNTÉ appartient à
        # l'utilisateur : il l'a écrite pour sa propre machine et elle lui sert
        # ailleurs.
        if not etage.get("cree", True):
            continue
        nom = etage.get("alias")
        if not nom:
            # L'étage abandonné avant l'écriture de son alias : le calculer
            # d'après le NOM noté, qui porte l'étiquette de sa course, et à
            # défaut d'après (niveau, alias du parent) — les rapports anciens.
            parent = etage.get("parent_alias")
            if parent and etage.get("nom"):
                nom = alias_de(parent, etage["nom"])
            elif parent:
                nom = alias_etage(int(etage["niveau"]), parent, nom_base)
        if nom and nom not in alias:
            alias.append(nom)
    if not alias:
        return
    try:
        from script.todo.todo import TODO

        TODO.__new__(TODO)._write_ssh_config_entry(
            [], "erplibre", "", also_drop=tuple(alias)
        )
    except Exception as err:  # noqa: BLE001 - jamais bloquer la destruction
        dire(f"  ⚠ entrées ~/.ssh/config non retirées : {err}", journal)
