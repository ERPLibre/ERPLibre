#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le menu de l'assistant LLM : quel serveur, et la conversation.

La frontière avec `script/todo/assistant/` est nette : ici on DEMANDE (quel
serveur, quelle adresse, quelle question) et on affiche ; là-bas on reconnaît,
on classe et on parle. Ce fichier ne connaît ni l'ordre des sondes, ni la forme
d'une réponse d'API.

Mixin de la classe TODO : ses méthodes vivent sur la même instance que celles
des autres fichiers, elles s'appellent donc par « self. » sans rien importer.
Le fil d'Ariane l'exige — `_menu_header` dérive les miettes de la pile
d'appels en retenant les cadres dont la variable locale `self` EST l'instance
TODO. Une fonction de module n'en laisse aucune, et c'est pourquoi le
sous-menu VPN n'apparaît pas dans son propre fil.

Trois contraintes d'affichage sont mesurées, pas supposées.

`click.prompt` réimprime TOUTE sa chaîne d'invite à chaque entrée vide, et une
question collée sur plusieurs lignes lui devient autant de tours — une ligne
collée valant « 0 » déclenche alors une entrée de menu. La conversation lit
donc par `input()`, sur une invite d'une seule ligne, et toute commande porte
une barre oblique initiale.

`click.prompt` lève `Abort` sur Ctrl+C comme sur Ctrl+D, et le seul rattrapage
vit dans `__main__` : sans capture locale, une interruption pendant une
réponse termine le CLI entier. Chaque boucle d'ici l'attrape et rend la main
au menu.

Le dépôt n'a ni pager, ni progression sur place : la sortie s'ajoute ligne à
ligne. Une réponse longue se ferme sur une ligne de pied, jamais sur un
défilement piloté.
"""

from __future__ import annotations

import collections
import json
import os
import shlex
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import click

from script.todo.assistant import capabilities as llm_caps
from script.todo.assistant import fingerprint as llm_fp
from script.todo.assistant import mesure as llm_mesure
from script.todo.assistant import perf_tui as llm_perf
from script.todo.assistant import servers as llm_servers
from script.todo.todo_couleur import retour
from script.todo.todo_i18n import get_lang, t

# Les commandes que cette boucle sert, DANS L'ORDRE où « /? » les liste. Elle
# décide de ce qui paraît ; `chat.COMMANDS` fournit le texte de chaque ligne.
# Un nom qui figure ici sans figurer là-bas fait lever le premier « /? », donc
# les deux s'ajoutent ensemble.
COMMANDES_PHASE_1 = (
    "/?",
    "/q",
    "/new",
    "/gpt",
    "/srv",
    "/model",
    "/dossier",
    "/tui",
    "/ctx",
    "/m",
    "/save",
)

# La racine de CETTE installation, dont la configuration IA se copie
# ailleurs : la copie refuse une cible locale qui la désigne.
_RACINE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Le catalogue se choisit par LETTRE. Le menu qui précède numérote ses
# entrées ; une seconde liste numérotée juste après invite à retaper un
# numéro de menu, et c'est une régression que le menu VPN a déjà payée. Un
# chiffre reste accepté comme rang, parce que le doigt vient d'en taper un.
LETTRES = "abcdefghijklmnopqrstuvwxyz"

# Les marques de compatibilité. Seule une exigence CONTREDITE par un champ
# réellement lu sur le serveur grise ; l'inconnu et l'estimé restent
# exécutables, sans quoi le catalogue se viderait devant un serveur qui
# n'annonce rien — c'est-à-dire devant la plupart.
MARQUE = {"ok": "✅", "unknown": "⚠️", "no": "⛔"}

# Ce qu'une description a le droit d'occuper. Le dépôt n'interroge jamais la
# largeur du terminal ; soixante-dix caractères tiennent partout, indentation
# comprise.
LARGEUR = 70

# Les répondants dont on collecte l'empreinte à la fois. Chaque collecte
# attend le réseau, jusqu'à son budget de 2 s quand l'écouteur accepte sans
# parler HTTP : k écouteurs muets coûtent ceil(k / 8) × 2 s au lieu de k × 2 s.
# Le plafond évite de frapper tous les ports d'un même hôte en même temps.
PARALLELE_EMPREINTES = 8

# Le délai d'une connexion pour la purge des serveurs muets. Celui du balayage,
# 0,3 s, est taillé pour un réseau local : un serveur distant lent y passerait
# pour mort, et la purge retire ce qu'elle croit mort.
PURGE_DELAI = 2.0

# Le nombre de séances qu'on propose de reprendre. Une liste sans fin oblige
# à défiler pour atteindre « nouvelle conversation », qui est en tête, et les
# séances anciennes se retrouvent par leur fichier plutôt que par ce menu.
REPRISES_MAX = 15

# Les outils qui touchent la machine, par opposition à ceux qui la lisent. La
# liste est FERMÉE : un outil qu'elle ne nomme pas n'est pas réputé
# inoffensif, il est seulement inconnu — d'où l'affichage de la liste
# complète à côté de cet avertissement.
OUTILS_QUI_ECRIVENT = ("Write", "Edit", "Bash", "NotebookEdit", "Agent")

# Le délai d'un montage de tunnel. Il borne l'attente d'un hôte injoignable
# ou d'une authentification qui attend une frappe : sans lui, un `ssh -f`
# tiendrait le menu jusqu'à ce que la pile TCP renonce d'elle-même.
DELAI_TUNNEL = 40

# Le groupe du coffre où l'installation d'Apertus range les clés d'API
# qu'elle génère, une entrée par cible.
GROUPE_COFFRE_APERTUS = "Apertus"

# Le serveur distant que le coffre sait déjà servir. Il porte une poignée comme
# les autres : c'est elle, et non son adresse, qui a le droit de circuler.
REPLI_OPENAI = llm_servers.Server(
    handle="server-0",
    label="OpenAI",
    host="api.openai.com",
    port=443,
    software="openai",
    model="gpt-4o",
    hosting="global",
    secret_ref="kdbx",
)


class AssistantMenuMixin:
    """Le menu de l'assistant LLM : quel serveur, et la conversation."""

    def _llm_state(self):
        """L'état de la session : serveur choisi, sonde locale, destinations
        déjà confirmées.

        Vit sur l'instance et meurt avec le CLI. Rien n'en descend sur le
        disque : une table de qui a répondu décrit des machines que personne
        n'a désignées.
        """
        if getattr(self, "_llm_session", None) is None:
            self._llm_session = {
                "serveur": None,
                "sonde": None,
                "confirmes": set(),
                "contextes": set(),
                "gpt": None,
                "gpts": None,
                "tunnels": None,
                "seance": "",
                "seance_fichier": None,
                "seance_dossier": "",
                "rang_depart": 0,
                "mesures": [],
            }
        return self._llm_session

    def _llm_tunnels(self):
        """Les tunnels que déclare la configuration SSH, lus une fois.

        Lire coûte un sous-processus par alias, d'où le résultat gardé pour
        la session. Ce qui vieillit dans cette lecture est la DÉCLARATION, et
        elle vit dans un fichier que le menu ne modifie pas ; l'ÉTAT du
        tunnel — monté ou non — n'en fait pas partie et se resonde à chaque
        balayage.
        """
        from script.todo.assistant import discover as llm_disc

        state = self._llm_state()
        # `get` et non `[]` : une case de CACHE absente se lit comme « pas
        # encore lu », qui est exactement ce qu'elle veut dire.
        if state.get("tunnels") is None:
            state["tunnels"] = llm_disc.ssh_forwards(
                list_aliases=self._ssh_config_hosts,
                resolve_all=self._ssh_resolve_all,
            )
        return state["tunnels"]

    def _llm_loopback_ports(self):
        """Les ports à frapper sur la boucle locale, sans doublon.

        Les ports connus, puis l'extrémité locale de chaque tunnel déclaré.
        Un tunnel porte le port qu'on lui a donné, et aucune liste ne le
        devine : la configuration SSH est le seul endroit qui le nomme, et
        sans elle un service n'est joignable que par un port dont personne
        n'a entendu parler.
        """
        ports = list(llm_fp.PORTS)
        for tunnel in self._llm_tunnels():
            if tunnel.local_port not in ports:
                ports.append(tunnel.local_port)
        return ports

    def _llm_probe_loopback(self):
        """Ce qui écoute sur la boucle locale, sondé une fois par session.

        Les ports connus se testent en quelques millisecondes : la sonde est
        donc gratuite et ne mérite aucune question. Son résultat nourrit les
        étiquettes du menu, pour qu'une première utilisation n'ait pas à
        choisir entre configurer et abandonner.

        Les extrémités des tunnels déclarés n'en font PAS partie, et c'est ce
        qui borne le coût : les lire demande un sous-processus par alias, et
        cette sonde-ci tourne pendant qu'un écran s'affiche, où rien n'a le
        droit de lancer quoi que ce soit. Les tunnels rejoignent la boucle
        locale quand une RECHERCHE est demandée, qui est une action.
        """
        state = self._llm_state()
        if state["sonde"] is not None:
            return state["sonde"]
        trouves = []
        for port in llm_fp.PORTS:
            corps = llm_fp.collect("127.0.0.1", port, budget=0.4)
            if not corps:
                continue
            empreinte = llm_fp.identify(corps, port=port, host="127.0.0.1")
            if empreinte.software:
                trouves.append((port, empreinte))
        state["sonde"] = trouves
        return trouves

    def _llm_current(self):
        """Le serveur en usage : celui qu'on a choisi, le premier connu, ou
        celui que la boucle locale vient d'offrir. `None` quand il n'y en a
        aucun, et le repli distant prend alors la question."""
        state = self._llm_state()
        if state["serveur"]:
            return state["serveur"]
        connus = llm_servers.load(get_config=self._llm_get_config)
        if connus:
            state["serveur"] = connus[0]
            return connus[0]
        for port, empreinte in self._llm_probe_loopback():
            serveur = llm_servers.Server(
                handle="server-1",
                label=empreinte.software,
                host="127.0.0.1",
                port=port,
                software=empreinte.software,
                model=self._llm_default_model(empreinte),
                hosting=self._llm_hebergement("127.0.0.1", port),
                secret_ref="",
            )
            state["serveur"] = serveur
            return serveur
        return None

    def _llm_hebergement(self, adresse, port, *, lire_tunnels=False):
        """La classe d'hébergement de `adresse:port` : loopback, lan ou global.

        Un port de la boucle locale qu'un tunnel déclaré lie se classe par ce
        que le tunnel joint (`discover.hosting_du_tunnel`) : son extrémité
        locale ne dit rien de l'endroit où part le trafic. Toute autre
        adresse se classe par elle-même.

        Les tunnels ne sont lus que si `lire_tunnels` le demande, ou s'ils
        l'ont déjà été dans la session : les lire lance un `ssh -G` par
        alias, et le serveur en usage se calcule pendant qu'un écran
        s'affiche. Non lus, ils ne comptent pas, et la boucle locale reste
        `loopback`.
        """
        from script.todo.assistant import discover as llm_disc

        classe = llm_caps.classify_hosting(adresse)
        if classe != llm_caps.HOSTING_ORDER[0]:
            return classe
        if lire_tunnels:
            tunnels = self._llm_tunnels()
        else:
            tunnels = self._llm_state().get("tunnels") or ()
        for tunnel in tunnels:
            if tunnel.local_port == port and (
                llm_caps.classify_hosting(tunnel.bind) == llm_caps.HOSTING_ORDER[0]
            ):
                return llm_disc.hosting_du_tunnel(tunnel)
        return classe

    def _llm_get_config(self, keys):
        return self.config_file.get_config_value(keys)

    def _llm_set_config(self, keys, value):
        self.config_file.set_config_value(keys, value)

    @staticmethod
    def _llm_count(nombre, singulier, pluriel):
        """« 1 hôte » ou « 254 hôtes » : le nombre, et le nom qui s'accorde.

        Le français comme l'anglais accordent le nom sur le nombre. Une ligne
        de résumé qui annonce « 1 hôtes » se lit comme un défaut de l'outil,
        et c'est la seule chose qu'on retienne de la ligne.
        """
        return f"{nombre} {t(singulier if abs(nombre) == 1 else pluriel)}"

    @staticmethod
    def _llm_label(serveur):
        """« ollama · petit-modele:7b » — ce qui tient dans une étiquette.

        Le logiciel et le modèle suffisent à situer une destination ; l'adresse
        n'y figure pas, elle appartient à la fiche du serveur.
        """
        if serveur is None:
            return t("no server yet")
        if serveur.model:
            return f"{serveur.software} · {serveur.model}"
        return serveur.software

    @staticmethod
    def _llm_default_model(empreinte):
        """Le modèle qu'on retient d'office pour un serveur qu'on découvre.

        Un modèle SERVI d'abord, le premier du catalogue ensuite. Un moteur
        réparti annonce tout ce qu'il SAIT faire tourner — des centaines
        d'entrées — et n'en tient qu'une poignée chargée : en retenir une au
        hasard ouvre une conversation dont chaque question rend un refus, et
        le refus n'arrive qu'APRÈS la première question.

        Le catalogue reste le repli parce qu'un serveur qui ne distingue pas
        les deux n'annonce que ce qu'il sert, et parce que ne rien retenir
        vaudrait moins qu'un nom à corriger.
        """
        if empreinte.served:
            return empreinte.served[0]
        return empreinte.models[0] if empreinte.models else ""

    def _llm_resolve_model(self, serveur):
        """Le serveur, son modèle remplacé quand il n'est plus servable.

        Ce qu'un moteur tient chargé CHANGE pendant qu'on s'en sert : un
        modèle retenu à la découverte ne désigne plus forcément celui qui
        répond, et la question se repose donc à chaque ouverture plutôt
        qu'une fois pour toutes.

        La lecture ne frappe qu'un chemin, et seulement chez les logiciels
        qui distinguent annoncer et servir. Partout ailleurs elle ne touche
        pas le réseau et rend vide, ce qui se lit « il ne le dit pas » et
        jamais « rien n'est servable » : traiter ce silence comme un refus
        rendrait tout serveur inutilisable.
        """
        sert = llm_fp.collect_served(
            serveur.software, serveur.host, serveur.port, budget=2.0
        )
        if not sert or serveur.model in sert:
            return serveur
        dit = t("%s is not loaded; this server serves %s.") % (
            serveur.model,
            sert[0],
        )
        print(f"  ℹ {dit}")
        return replace(serveur, model=sert[0])

    def _llm_pick_model(self, serveur, filtre=""):
        """Choisir un modèle du serveur. Rend le serveur modifié, ou None.

        Le catalogue n'est pas enregistré — un serveur retenu ne garde qu'UN
        nom de modèle — donc il se relit ici. C'est une commande explicite,
        et c'est ce qui rend la relecture acceptable là où elle ne le serait
        pas à l'affichage d'un écran.

        `filtre` retient les modèles dont le nom le contient, casse ignorée.
        Il existe parce qu'un moteur réparti en annonce des centaines, et
        qu'une liste de cette longueur ne se choisit pas : le menu n'a ni
        pagination ni défilement piloté.

        Les modèles SERVIS passent devant et portent une marque. L'ordre du
        catalogue est celui du serveur, et il ne met pas en tête ce qui
        répond.
        """
        empreinte = llm_fp.identify(
            llm_fp.collect(serveur.host, serveur.port, budget=2.0),
            port=serveur.port,
            host=serveur.host,
        )
        sert = set(empreinte.served)
        # Les servis d'abord, chacun dans l'ordre où le serveur les nomme.
        noms = [nom for nom in empreinte.models if nom in sert]
        noms += [nom for nom in empreinte.models if nom not in sert]
        for nom in empreinte.served:
            if nom not in noms:
                # Servi sans figurer au catalogue : le serveur se contredit,
                # et c'est le servi qui a raison puisque c'est lui qui répond.
                noms.insert(0, nom)
        if filtre:
            filtre = filtre.lower()
            noms = [nom for nom in noms if filtre in nom.lower()]
        if not noms:
            print(f"  {t('No model under that name on this server.')}")
            return None
        for rang, nom in enumerate(noms, 1):
            marque = f"  ({t('loaded')})" if nom in sert else ""
            print(f"  [{rang}] {nom}{marque}")
        try:
            reponse = click.prompt(t("Which model"))
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return None
        # `_llm_rang` rend un INDEX, pas un rang : il a déjà retiré le un.
        index = self._llm_rang(reponse, len(noms))
        if index is None:
            print(t("Command not found !"))
            return None
        choisi = noms[index]
        if choisi == serveur.model:
            return None
        return replace(serveur, model=choisi)

    def _llm_remember_model(self, serveur):
        """Écrire le modèle choisi sur le serveur ENREGISTRÉ qui lui répond.

        Un choix explicite mérite de survivre au menu, mais tout serveur en
        usage n'est pas un serveur enregistré : le repli distant n'en est pas
        un, et celui qu'offre la sonde de la boucle locale non plus. On ne
        touche donc qu'une entrée dont l'hôte ET le port correspondent, et on
        n'en crée aucune.
        """
        connus = llm_servers.load(get_config=self._llm_get_config)
        rangs = [
            rang
            for rang, connu in enumerate(connus)
            if connu.host == serveur.host and connu.port == serveur.port
        ]
        if not rangs:
            return
        # Une entrée qui porte déjà ce modèle suffit. Sinon une SEULE entrée
        # change, celle de la poignée en usage si elle est là : réécrire
        # toutes celles de l'adresse en ferait des doublons exacts.
        if any(connus[rang].model == serveur.model for rang in rangs):
            return
        rang = next((r for r in rangs if connus[r].handle == serveur.handle), rangs[0])
        connus[rang] = replace(connus[rang], model=serveur.model)
        llm_servers.save(
            llm_servers.assign_handles(connus),
            set_config=self._llm_set_config,
        )

    def _llm_say_served(self, serveur):
        """Après un refus, nommer ce que le serveur sert vraiment.

        Une panne de réseau et un modèle absent se ressemblent dans le texte
        d'une erreur, et la forme de ce texte appartient à chaque logiciel.
        On repose donc au serveur la question « que sers-tu » au lieu de lire
        son message, et on ne parle que si sa réponse contredit ce qu'on
        demandait — un silence ne dit rien et se tait.
        """
        sert = llm_fp.collect_serving(
            serveur.software, serveur.host, serveur.port, budget=2.0
        )
        if sert == ():
            self._llm_say_runs_nothing(serveur)
            return
        if not sert or serveur.model in sert:
            return
        print(f"  {t('This server does not serve %s.') % serveur.model}")
        print(f"  {t('It serves: %s') % ', '.join(sert)}")
        print(f"  💡 {t('/model changes it, /model <text> filters')}")

    @staticmethod
    def _llm_loaded(connus):
        """Ce que tourne chaque couple hôte:port qui sait le dire, en parallèle.

        Rend {couple: noms chargés}, un tuple vide pour un serveur qui dit ne
        rien faire tourner ; un couple dont le logiciel ne distingue pas
        annoncer et servir n'est pas frappé. Une interruption rend ce qui est
        connu jusque-là, soit rien : la liste s'affiche sans les marques.
        """
        couples = sorted(
            {
                (s.host, s.port, s.software)
                for s in connus
                if s.software in llm_fp.SERVED_PATHS
            }
        )
        if not couples:
            return {}

        def lire(couple):
            return llm_fp.collect_serving(couple[2], couple[0], couple[1], budget=1.0)

        with ThreadPoolExecutor(max_workers=PARALLELE_EMPREINTES) as pool:
            try:
                lus = list(pool.map(lire, couples))
            except KeyboardInterrupt:
                pool.shutdown(cancel_futures=True)
                return {}
        return {(h, p): sert for (h, p, _), sert in zip(couples, lus)}

    def _llm_runs_nothing(self, serveur):
        """Vrai, et dit, quand le serveur affirme ne faire tourner aucun modèle.

        La conversation ne s'ouvre pas alors : chaque question rendrait le
        même refus, et le premier n'arriverait qu'après l'avoir tapée. Seul
        un logiciel qui distingue annoncer et servir peut l'affirmer ; un
        silence ou une réponse illisible ne ferment rien.
        """
        sert = llm_fp.collect_serving(
            serveur.software, serveur.host, serveur.port, budget=2.0
        )
        if sert != ():
            return False
        self._llm_say_runs_nothing(serveur)
        return True

    @staticmethod
    def _llm_say_runs_nothing(serveur):
        logiciel = serveur.software or serveur.label
        print(f"{MARQUE['no']} {t('%s runs no model right now.') % logiciel}")
        print(f"   {t('Start one in it, then open the conversation again.')}")

    @staticmethod
    def _llm_found_label(alias, adresse, port, empreinte):
        """Le nom qu'on donne d'office à un serveur qu'on vient de trouver.

        Il n'est PAS demandé : une découverte en rend plusieurs d'un coup, et
        trois invites de nommage entre la trouvaille et l'usage font
        abandonner. Il se corrige ensuite comme n'importe quel nom.

        Derrière un tunnel, l'adresse ne distingue rien — tout est sur la
        boucle locale, seul le port change — et trois lignes identiques à un
        chiffre près ne se choisissent pas. L'alias est alors ce qui sépare,
        et le modèle ce qui départage. Sans tunnel, l'adresse et le port
        restent la seule chose qui sépare deux serveurs du même logiciel.

        L'alias dit quelle entrée a DÉCLARÉ ce point de terminaison, et non
        sur quelle machine le serveur tourne : l'appelant ne le fournit que
        pour un port qu'aucune autre cible ne couvrait, sans quoi l'étiquette
        nommerait une machine distante devant un service local.
        """
        if not alias:
            return f"{empreinte.software} ({adresse}:{port})"
        modele = AssistantMenuMixin._llm_default_model(empreinte)
        return f"{alias} · {empreinte.software} {modele}".rstrip()

    # ------------------------------------------------------------------
    # Les agents IA

    def _harnais_etats(self):
        """L'état de chaque harnais déclaré, lu une fois par affichage."""
        from script.todo.assistant.harness import registre as reg

        return reg.etats()

    @staticmethod
    def _harnais_libelle(etat, compte=""):
        """« ⛔ Open Code  (binaire introuvable) » — et jamais rien de moins.

        Le verdict et sa raison sont sur la MÊME ligne que le nom : un écran
        qui grise sans dire pourquoi envoie chercher une installation là où
        c'est un adaptateur qui manque, ou l'inverse.
        """
        from script.todo.assistant.harness import registre as reg

        marque = "" if etat.verdict == reg.OK else f"{MARQUE['no']} "
        detail = compte or (t(etat.raison) if etat.raison else "")
        suffixe = f"  ({detail})" if detail else ""
        icone = etat.harnais.icone
        return f"{marque}{icone} {etat.harnais.nom}{suffixe}"

    def prompt_assistant_ia(self):
        """Les agents, les modèles, et l'outillage qui les entoure.

        Un agent et un serveur de modèle vivent dans le même écran mais dans
        deux sections : le premier s'adresse par identifiant de session, le
        second par port, et rien de ce qu'on sait de l'un ne s'applique à
        l'autre. Les mêler dans une seule section ferait partager les mêmes
        chiffres à deux modèles mentaux.

        En tête, les seuls harnais qu'un adaptateur pilote : un harnais
        qu'aucun écran ne sait ouvrir n'y gagnerait qu'un numéro qui répond
        « non utilisable ». Les autres sont sous « Autres harnais… ». Leur
        pose, quand ce dépôt la connaît, est dans « Installer un harnais… ».

        Un harnais mesuré mais absent garde son numéro et sa place. Le taire
        donnerait un écran qui change de numérotation d'une machine à
        l'autre, et cacherait justement l'information qui sert — qu'il
        existe, et qu'une installation suffirait.
        """
        from script.todo.assistant.harness import registre as reg

        print(f"🤖 {t('An agent, a model, a conversation.')}")
        while True:
            etats = self._harnais_etats()
            devant = [e for e in etats if e.harnais.verifie]
            autres = [e for e in etats if not e.harnais.verifie]
            serveur = self._llm_current()
            # Les deux listes se construisent EN MÊME TEMPS, une action par
            # entrée. Tenues séparément, elles se décalent d'un cran sans que
            # rien ne lève : l'entrée s'affiche et une autre part.
            choices = [{"section": t("Agents")}]
            actions = []
            for etat in devant:
                compte = ""
                if etat.verdict == reg.OK:
                    if etat.harnais.cle == "claude":
                        compte = self._claude_compte()
                    elif etat.harnais.cle == "opencode":
                        compte = self._opencode_compte()
                choices.append(
                    {"prompt_description": self._harnais_libelle(etat, compte)}
                )
                actions.append(lambda e=etat: self._harnais_ouvrir(e))
            choices.append(
                {"prompt_description": (f"{t('Other harnesses…')}  ({len(autres)})")}
            )
            actions.append(lambda: self._harnais_autres(autres))
            choices.append({"section": t("Direct model")})
            choices.append(
                {
                    "prompt_description": (
                        f"{t('LLM servers')}  ({self._llm_label(serveur)})"
                    )
                }
            )
            actions.append(self.prompt_assistant_llm)
            choices.append(
                {
                    "prompt_description": (
                        f"{t('Apertus - The open LLM, here or on a server')}"
                        f"  ({self._apertus_label()})"
                    )
                }
            )
            actions.append(self._apertus_menu)
            choices.append(
                {
                    "prompt_description": (
                        f"{t('Open models - engines, licences and resources')}"
                        f"  ({self._panorama_label()})"
                    )
                }
            )
            actions.append(self._panorama)
            choices.append({"prompt_description": self._llm_gpt_label()})
            actions.append(self._llm_gpt_catalogue)
            choices.append(
                {
                    "prompt_description": (
                        f"{t('Specialised agents')}  ({self._llm_specialistes_label()})"
                    )
                }
            )
            actions.append(self._llm_specialistes)
            choices.append(
                {
                    "prompt_description": (
                        f"{t('Background agents')}  ({self._llm_courses_label()})"
                    )
                }
            )
            actions.append(self._llm_courses)
            choices.append({"section": t("Measure")})
            choices.append({"prompt_description": t("Agent telemetry (TUI)")})
            actions.append(self._agents_telemetrie)
            choices.append(
                {
                    "prompt_description": (
                        f"{t('Telemetry hooks')}  ({self._agents_hooks_etat()})"
                    )
                }
            )
            actions.append(self._agents_hooks)
            choices.append(
                {
                    "prompt_description": (
                        f"{t('Disk and cleanup')}  ({self._agents_volume()})"
                    )
                }
            )
            actions.append(self._agents_disque)
            choices.append(
                {
                    "prompt_description": (
                        f"{t('MCP servers')}  ({self._agents_mcp_compte()})"
                    )
                }
            )
            actions.append(self._agents_mcp)
            choices.append({"section": t("Tooling")})
            for cle, methode in (
                (
                    "Configure Claude Code configurations",
                    self._prompt_claude_configs,
                ),
                (
                    "Claude Code plugins - marketplaces and ERPLibre list",
                    self.prompt_execute_claude_plugins,
                ),
                (
                    "RTK - CLI proxy to reduce LLM token consumption",
                    self.prompt_execute_rtk,
                ),
                (
                    "Show the context given to Claude",
                    self._show_claude_context,
                ),
                (
                    "Odoo skills for Claude - install, check upstream",
                    self.prompt_execute_skills_odoo,
                ),
                (
                    "Add an automation with Claude in todo.py",
                    self._claude_add_automation,
                ),
            ):
                choices.append({"prompt_description": t(cle)})
                actions.append(methode)
            # En dernier, pour ne décaler aucun numéro au-dessus.
            poses = sum(1 for e in etats if e.chemin)
            choices.append({"section": t("Installation")})
            choices.append(
                {
                    "prompt_description": (
                        f"{t('Install a harness…')}"
                        f"  ({poses}/{len(etats)} {t('installed')})"
                    )
                }
            )
            actions.append(self._ia_installation)
            try:
                status = click.prompt(self.fill_help_info(choices))
            except (KeyboardInterrupt, click.exceptions.Abort):
                print()
                return
            print()
            if status == "0":
                return
            try:
                rang = int(status)
            except ValueError:
                print(t("Command not found !"))
                continue
            if 1 <= rang <= len(actions):
                actions[rang - 1]()
            else:
                print(t("Command not found !"))

    def _harnais_poser(self, harnais):
        """Offrir la pose d'un harnais absent, quand ce dépôt la connaît.

        La commande s'affiche AVANT la question. Elle tire un script d'un site
        amont et le passe à un shell : un « o » donné par réflexe sur une
        invite qui n'a rien montré n'est pas un consentement.

        Un harnais dont la pose n'est pas mesurée l'annonce, au lieu d'offrir
        un bouton qui lancerait une devinette. C'est la règle que le registre
        tient déjà pour le répertoire de configuration.

        Une fois posé, le binaire est vu par CE menu : la routine de pose
        ajoute son répertoire au PATH du processus. Les autres shells, eux,
        ne relisent leur PATH qu'à leur ouverture, et la routine le dit en
        terminant.
        """
        from script.todo.assistant.harness import registre as reg

        pose = reg.installation(harnais)
        if pose is None:
            print(f"   {t('This repository has not measured its install.')}")
            return
        from script.todo import dev_tools

        commande = pose[0]
        # Une pose lue dans la documentation officielle, que ce dépôt n'a pas
        # encore lancée, ne se présente pas comme éprouvée.
        if harnais.binaire in dev_tools.AGENTS_AUTRES:
            print(f"   {t('Its official installer, not yet run by this repository:')}")
        else:
            print(f"   {t('This repository knows how to install it:')}")
        print(f"   {commande}")
        try:
            reponse = click.prompt(t("Install it now? (y/n)"), default="n")
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        if reponse.strip().lower() not in ("o", "oui", "y", "yes"):
            return
        self._shell_install_upstream_tool(harnais.binaire, pose)

    def _ia_installation(self):
        """Le menu Installation : chaque harnais connu, présent ou non.

        Tous y figurent, mesurés ou non : poser un binaire ne demande pas
        d'adaptateur. Un harnais dont ce dépôt ne connaît pas la pose le dit
        sur sa ligne, et son entrée ne mène qu'à ce constat. L'ordre est
        celui du registre, si bien qu'un numéro ne bouge pas quand un
        harnais s'installe.

        Les entrées sont écrites en toutes lettres, une méthode sans argument
        chacune : l'arbre de la télémétrie ne relance que ce qu'il lit dans
        le source, et un test vérifie qu'elles suivent le registre.
        """
        from script.todo.assistant.harness import registre as reg

        print(f"📦 {t('Which harness to install?')}")
        while True:
            presents = {e.harnais.cle: e.chemin for e in self._harnais_etats()}
            harnais_de = {h.cle: h for h in reg.HARNAIS}
            choices = []
            actions = []
            for cle, libelle, methode in (
                ("claude", "Install Claude Code", self._ia_installer_claude),
                ("opencode", "Install opencode", self._ia_installer_opencode),
                ("hermes", "Install Hermes", self._ia_installer_hermes),
                ("codex", "Install Codex", self._ia_installer_codex),
                ("gemini", "Install Gemini CLI", self._ia_installer_gemini),
                ("aider", "Install Aider", self._ia_installer_aider),
                ("goose", "Install Goose", self._ia_installer_goose),
            ):
                if reg.installation(harnais_de[cle]) is None:
                    note = t("install not measured")
                elif presents.get(cle):
                    note = t("installed")
                else:
                    note = ""
                suffixe = f"  ({note})" if note else ""
                choices.append({"prompt_description": f"{t(libelle)}{suffixe}"})
                actions.append(methode)
            try:
                status = click.prompt(self.fill_help_info(choices))
            except (KeyboardInterrupt, click.exceptions.Abort):
                print()
                return
            print()
            if status == "0":
                return
            try:
                rang = int(status)
            except ValueError:
                print(t("Command not found !"))
                continue
            if 1 <= rang <= len(actions):
                actions[rang - 1]()
            else:
                print(t("Command not found !"))

    def _ia_installer_claude(self):
        """Entrée « Install Claude Code » d'Installation, sans argument : l'arbre la relance."""
        self._ia_installer("claude")

    def _ia_installer_opencode(self):
        """Entrée « Install opencode » d'Installation, sans argument : l'arbre la relance."""
        self._ia_installer("opencode")

    def _ia_installer_hermes(self):
        """Entrée « Install Hermes » d'Installation, sans argument : l'arbre la relance."""
        self._ia_installer("hermes")

    def _ia_installer_codex(self):
        """Entrée « Install Codex » d'Installation, sans argument : l'arbre la relance."""
        self._ia_installer("codex")

    def _ia_installer_gemini(self):
        """Entrée « Install Gemini CLI » d'Installation, sans argument : l'arbre la relance."""
        self._ia_installer("gemini")

    def _ia_installer_aider(self):
        """Entrée « Install Aider » d'Installation, sans argument : l'arbre la relance."""
        self._ia_installer("aider")

    def _ia_installer_goose(self):
        """Entrée « Install Goose » d'Installation, sans argument : l'arbre la relance."""
        self._ia_installer("goose")

    def _ia_installer(self, cle):
        """Poser le harnais `cle`, présent ou non, par `_harnais_poser`.

        Un harnais déjà présent dit d'abord où il est : l'installateur amont
        tire sa dernière version, ce qui en fait aussi la mise à
        jour. La commande s'affiche et un oui est exigé dans les deux cas.
        """
        from script.todo.assistant.harness import registre as reg

        harnais = next(h for h in reg.HARNAIS if h.cle == cle)
        chemin = reg.etat_de(harnais).chemin
        if chemin:
            print(f"{MARQUE['ok']} {harnais.nom} : {chemin}")
            print(f"   {t('Installing again fetches the latest version.')}")
        self._harnais_poser(harnais)

    def _harnais_ouvrir(self, etat):
        """L'écran d'un harnais, ou la raison pour laquelle il n'y en a pas."""
        from script.todo.assistant.harness import registre as reg

        if etat.verdict != reg.OK:
            print(f"{MARQUE['no']} {t('This harness is not usable here:')}")
            print(f"   {etat.harnais.nom} — {t(etat.raison)}")
            if etat.verdict == reg.ABSENT:
                self._harnais_poser(etat.harnais)
            return
        if etat.harnais.cle == "claude":
            self.prompt_claude_sessions()
            return
        if etat.harnais.cle == "opencode":
            self.prompt_opencode_seances()
            return
        if etat.harnais.cle == "aider":
            self._aider_menu()
            return
        print(f"{MARQUE['no']} {t(reg.SANS_ADAPTATEUR)}")

    @staticmethod
    def _harnais_lancer(argv, env=None):
        """Lancer un harnais dans CE terminal, à la racine du dépôt.

        Le terminal lui est rendu tel quel — entrée, sortie, signaux — parce
        qu'un harnais est interactif : une sortie capturée le laisserait
        attendre une frappe qu'aucun écran ne montre. `env` s'AJOUTE à
        l'environnement courant. Rend le code de sortie, ou None quand le
        binaire ne se lance pas.
        """
        import signal

        from script.todo.system_io_menu import _sans_signal

        environnement = {**os.environ, **env} if env else None
        # Ctrl+C revient au harnais seul. Sans ce gestionnaire, le menu le
        # reçoit aussi et subprocess.run tue l'enfant par SIGKILL un quart de
        # seconde plus tard, là où Aider, au premier Ctrl+C, ne fait
        # qu'interrompre la réponse en cours.
        precedent = signal.signal(signal.SIGINT, _sans_signal)
        try:
            return subprocess.run(
                argv,
                cwd=AssistantMenuMixin._agents_racine(),
                env=environnement,
                check=False,
            ).returncode
        except OSError as erreur:
            print(f"{MARQUE['no']} {argv[0]} : {erreur}")
            return None
        finally:
            signal.signal(signal.SIGINT, precedent or signal.default_int_handler)

    def _aider_menu(self):
        """Aider : le lancer, lui poser une question, relire son historique.

        Les entrées sont écrites en toutes lettres, une méthode sans argument
        chacune, pour que l'arbre de la télémétrie les relance. Chaque ligne
        dit le serveur vers lequel Aider partira : celui du menu LLM, ou sa
        propre configuration quand aucun n'est choisi.
        """
        from script.todo.assistant.agents import disque
        from script.todo.assistant.harness import aider

        print(f"🔩 {t('Aider, the pair programmer in the terminal.')}")
        while True:
            vers = self._aider_destination()
            trace = aider.historique(self._agents_racine())
            lu = (
                disque.octets_lisibles(trace[1])
                if trace
                else t("none in this repository")
            )
            choices = []
            actions = []
            for libelle, note, methode in (
                ("Launch Aider here", vers, self._aider_lancer),
                (
                    "Ask Aider a question",
                    t("ask mode, edits nothing"),
                    self._aider_question,
                ),
                ("Read Aider's history", lu, self._aider_historique),
            ):
                choices.append({"prompt_description": f"{t(libelle)}  ({note})"})
                actions.append(methode)
            try:
                status = click.prompt(self.fill_help_info(choices))
            except (KeyboardInterrupt, click.exceptions.Abort):
                print()
                return
            print()
            if status == "0":
                return
            try:
                rang = int(status)
            except ValueError:
                print(t("Command not found !"))
                continue
            if 1 <= rang <= len(actions):
                actions[rang - 1]()
            else:
                print(t("Command not found !"))

    def _aider_destination(self):
        """Ce que dit la ligne : le serveur LLM en usage, ou la configuration
        propre d'Aider. Ne sonde rien : l'affichage d'un menu ne frappe pas le
        réseau, le lancement le fait."""
        serveur = self._llm_state().get("serveur")
        if serveur is None:
            connus = llm_servers.load(get_config=self._llm_get_config)
            serveur = connus[0] if connus else None
        if serveur is None:
            return t("its own configuration")
        if not serveur.model:
            return f"{serveur.label} · {t('no model chosen')}"
        return self._llm_label(serveur)

    def _aider_branche(self):
        """(arguments, environnement) vers le serveur en usage, ou None.

        Sans serveur choisi, Aider part sur sa propre configuration, après un
        oui : elle peut viser un fournisseur en nuage. Rend alors ((), None).
        Rend None — rien ne part — quand le serveur dit ne faire tourner
        aucun modèle, quand il n'a pas de modèle retenu, ou quand une
        destination tierce n'est pas retapée.

        Un tiers se retape à CHAQUE lancement, sans profiter de la
        confirmation que la conversation garde pour la session : Aider
        n'envoie pas seulement ce qu'on tape, mais une carte des fichiers
        suivis du dépôt.
        """
        from script.todo.assistant.harness import aider

        serveur = self._llm_current()
        if serveur is None:
            print(f"   {t('No LLM server chosen: Aider uses its own configuration.')}")
            print(
                f"   {t('It may target a cloud provider, with a map of this repository.')}"
            )
            if not self._aider_oui(t("Launch it anyway? (y/N)")):
                return None
            return (), None
        if not serveur.model:
            print(f"{MARQUE['no']} {t('This server has no model chosen yet.')}")
            print(f"   {t('Choose one in LLM servers, then come back.')}")
            return None
        if self._llm_runs_nothing(serveur):
            return None
        if serveur.hosting == "global" and not self._aider_retape(serveur):
            return None
        cle = self._llm_server_key(serveur)
        arguments, env = aider.branchement(
            llm_servers.base_url(serveur), serveur.model, cle
        )
        print(f"   {t('Aider talks to %s.') % self._llm_label(serveur)}")
        return arguments, env

    def _llm_server_key(self, serveur):
        """La clé propre au serveur : son entrée du coffre (« kdbx:<titre> »),
        la clé OpenAI pour le repli `kdbx` nu d'api.openai.com, sinon aucune.

        Jamais la clé d'un autre serveur : un serveur protégé qui recevait la
        clé OpenAI la refusait, et l'apprenait au passage. Le `kdbx` nu ne
        vaut la clé OpenAI que pour api.openai.com lui-même : une fiche
        éditée ou copiée qui le porte pour un autre hôte ne reçoit rien.
        """
        reference = (serveur.secret_ref or "").strip()
        if reference.startswith("kdbx:"):
            return self._llm_server_token(serveur)
        if reference == "kdbx" and self._llm_est_openai(serveur):
            return self._llm_openai_key()
        return ""

    @staticmethod
    def _llm_est_openai(serveur):
        """Vrai pour le repli distant ou un serveur dont l'hôte est
        api.openai.com, sans casse ni point final."""
        if serveur is REPLI_OPENAI:
            return True
        hote = (serveur.host or "").strip().lower().rstrip(".")
        return hote == REPLI_OPENAI.host

    def _aider_oui(self, question):
        """Un oui explicite ; Entrée, Ctrl+C et tout le reste valent non."""
        try:
            reponse = click.prompt(question, default="n", show_default=False)
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return False
        return self._is_yes(reponse)

    @staticmethod
    def _aider_retape(serveur):
        """L'adresse d'un tiers retapée, pour ce lancement seulement."""
        print(f"⚠ {t('Aider sends this third party a map of this repository.')}")
        print(f"   {t('This destination is a third party. Retype it to confirm:')}")
        try:
            frappe = click.prompt(serveur.host).strip()
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return False
        if frappe != serveur.host:
            print(t("Destination not retyped — nothing was sent."))
            return False
        return True

    def _aider_lancer(self):
        """Aider interactif, à la racine du dépôt, ses commits laissés à
        l'opérateur (`harness/aider.py`)."""
        from script.todo.assistant.harness import aider

        branche = self._aider_branche()
        if branche is None:
            return
        arguments, env = branche
        self._harnais_lancer(aider.argv_lancer("aider", arguments), env)

    def _aider_question(self):
        """Une question en mode `ask` : Aider répond et ne modifie rien."""
        from script.todo.assistant.harness import aider

        try:
            question = click.prompt(
                t("Question for Aider"), default="", show_default=False
            ).strip()
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        if not question:
            return
        branche = self._aider_branche()
        if branche is None:
            return
        arguments, env = branche
        with aider.question_en_fichier(question) as fichier:
            self._harnais_lancer(aider.argv_question("aider", fichier, arguments), env)

    def _aider_historique(self):
        """Les dernières lignes de l'historique d'Aider dans ce dépôt."""
        from script.todo.assistant.harness import aider

        trace = aider.historique(self._agents_racine())
        if trace is None:
            print(t("Aider has no history in this repository yet."))
            return
        chemin, _, lignes = trace
        print(f"📜 {chemin}")
        for ligne in lignes:
            print(f"  {ligne}")

    # Ce que l'écran nomme comme source de ce qu'il montre. Les deux ne
    # portent pas la même chose : la base sait sortir du répertoire courant,
    # le CLI non, et l'écran ne doit pas offrir une portée qu'il n'a pas.
    SOURCES = {"base": "its database", "cli": "its command line"}

    @staticmethod
    def _opencode_lancer(argv):
        """La sortie d'une lecture, ou "" quand l'outil ne répond pas.

        Capturée et non diffusée : le listage se décode avant de s'afficher,
        là où les statistiques se montrent telles quelles.
        """
        import subprocess

        try:
            fini = subprocess.run(argv, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            return ""
        return fini.stdout if fini.returncode == 0 else ""

    def _opencode_seances(self, *, partout=False):
        """Les séances, les plus récentes d'abord, et LA SOURCE qui a répondu.

        La base d'abord : une lecture de moins d'une milliseconde qui porte
        déjà le coût de chaque séance, là où le CLI demande deux commandes et
        près de deux secondes pour moins, et se tronque au-delà de 60 ko.

        Le CLI en repli, parce que le schéma de la base est celui d'un
        logiciel tiers que personne ne promet stable. Il ne sait pas sortir du
        répertoire courant : `partout` est donc sans effet sur lui, et l'écran
        le dit plutôt que d'annoncer une portée qu'il n'a pas.
        """
        from script.todo.assistant.harness import opencode as oc

        ici = None if partout else os.getcwd()
        seances = oc.lire_base(repertoire=ici)
        if seances is not None:
            return seances, "base"
        return oc.decoder_liste(self._opencode_lancer(oc.argv_lister())), "cli"

    def _opencode_compte(self):
        """Ce que l'entrée du menu annonce, sans mentir sur la portée.

        La BASE seulement, jamais le repli par le CLI. Celui-ci coûte un
        lancement d'Open Code — près de deux secondes — et ce libellé se
        recalcule à chaque affichage du menu, donc après chaque geste, y
        compris ceux qui n'ont rien à voir avec ce harnais. L'écran qui suit,
        lui, a le droit de payer : on le lui a demandé.

        Base muette, suffixe vide : un compte inventé vaudrait moins que pas
        de compte du tout.
        """
        from script.todo.assistant.harness import opencode as oc

        seances = oc.lire_base(repertoire=os.getcwd())
        if seances is None:
            return ""
        if not seances:
            return t("nothing here")
        return self._llm_count(len(seances), "session here", "sessions here")

    def prompt_opencode_seances(self):
        """Les séances d'Open Code, et ce qu'elles ont coûté.

        **L'écran DIT sa portée avant de lister.** Le listage d'Open Code ne
        voit que le répertoire d'où il est lancé, là où celui de Claude Code
        voit la machine entière. Présenter les deux de la même façon
        annoncerait « aucune séance » à quelqu'un qui en a vingt dans le
        répertoire d'à côté, et le laisserait chercher une panne.

        **Aucun titre n'est affiché.** Celui d'une séance est engendré par le
        modèle à partir de la conversation : c'est du contenu résumé, pas un
        champ structurel, et il n'a pas plus sa place ici que le titre d'une
        session de Claude Code.
        """
        from script.todo.assistant.harness import opencode as oc

        partout = False
        while True:
            seances, source = self._opencode_seances(partout=partout)
            elargi = partout and source == "base"
            titre = (
                "Sessions everywhere on this machine"
                if elargi
                else "Sessions opened from this directory"
            )
            print(f"{t(titre)} :")
            if not elargi:
                print(f"  {os.getcwd()}")
            if not seances:
                # Trois vides qui n'appellent pas le même geste : la machine
                # n'en porte aucune, ce répertoire n'en porte aucune, ou le
                # CLI ne sait regarder que là. Le troisième invite à changer
                # de répertoire, les deux autres non.
                if elargi:
                    vide = "No Open Code session on this machine."
                elif source == "base":
                    vide = "None in this directory."
                else:
                    vide = "None here. The listing sees this directory only."
                print(f"  {MARQUE['unknown']} {t(vide)}")
            for seance in seances:
                print(f"  {self._opencode_ligne(seance)}")
            print(f"  {t('read from')} {t(self.SOURCES[source])}")
            choices = [
                {"prompt_description": t("What one session cost")},
                {
                    "prompt_description": t(
                        "Statistics, by tool and by model (all projects)"
                    )
                },
                {
                    "prompt_description": t(
                        "This directory only"
                        if elargi
                        else "Every directory of this machine"
                    )
                },
            ]
            try:
                status = click.prompt(self.fill_help_info(choices))
            except (KeyboardInterrupt, click.exceptions.Abort):
                print()
                return
            print()
            if status == "0":
                return
            if status == "1":
                self._opencode_cout(seances)
            elif status == "2":
                self.execute.exec_command_live(
                    " ".join(oc.argv_statistiques()), source_erplibre=False
                )
            elif status == "3":
                # Le CLI ne sait pas sortir du répertoire courant : basculer
                # alors qu'il a répondu afficherait la même liste sous un
                # autre titre, ce qui se lit comme un écran cassé.
                if source != "base":
                    print(f"{MARQUE['no']} {t('The database is not readable.')}")
                else:
                    partout = not partout
            else:
                print(t("Command not found !"))

    @staticmethod
    def _opencode_ligne(seance):
        """« <id>  AAAA-MM-JJ hh:mm » — ce qui DISTINGUE une séance.

        La date et non le répertoire. Le listage étant cadré sur le répertoire
        courant, celui d'une séance vaut presque toujours celui que l'en-tête
        vient d'afficher : en colonne, il est constant et n'aide à rien, alors
        que sans la date deux séances du même dossier sont identiques à
        l'écran. Il reparaît quand il diffère, qui est le seul cas où il
        apprend quelque chose.
        """
        ligne = f"{seance.identifiant}  {seance.quand}".rstrip()
        ailleurs = seance.repertoire and seance.repertoire != os.getcwd()
        return f"{ligne}  {seance.repertoire}" if ailleurs else ligne

    def _opencode_cout(self, seances):
        """Le coût d'une séance choisie : jetons, cache, lignes touchées."""
        from script.todo.assistant.harness import opencode as oc

        if not seances:
            print(f"{MARQUE['unknown']} {t('No session to read here.')}")
            return
        choices = [{"prompt_description": self._opencode_ligne(s)} for s in seances]
        try:
            rang = click.prompt(self.fill_help_info(choices))
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        print()
        if rang == "0":
            return
        if not rang.isdigit() or not 1 <= int(rang) <= len(seances):
            print(t("Command not found !"))
            return
        seance = seances[int(rang) - 1]
        # La base rend le résumé avec la séance : quand il est là, aucune
        # commande n'est lancée, et la troncature de l'export ne peut pas
        # frapper. Le repli ne sert que lorsque la base n'a pas répondu.
        resume = seance.resume
        brut = ""
        if resume is None:
            try:
                argv = oc.argv_exporter(seance.identifiant)
            except ValueError as souci:
                print(f"{MARQUE['no']} {souci}")
                return
            brut = self._opencode_lancer(argv)
            resume = oc.decoder_export(brut)
        if resume is None:
            # None n'est pas un résumé à zéro : le dire évite de chercher une
            # séance gratuite là où rien n'a pu être lu. Et nommer QUI a
            # failli évite de chercher le défaut ici : sur une longue séance,
            # c'est l'outil qui sort avant d'avoir vidé son tampon.
            if oc.semble_tronque(brut):
                print(f"{MARQUE['no']} {t('Open Code cut its own output.')}")
                print(f"   {t('It happens past roughly 60 kB of export.')}")
            else:
                print(f"{MARQUE['no']} {t('This session could not be read.')}")
            return
        print(f"  {resume.modele} · {resume.fournisseur} · {resume.agent}")
        print(f"  {t('cost')} {resume.cout:.4f} $")
        print(f"  {t('tokens')} {resume.jetons}  ({t('cache read')} {resume.cache_lu})")
        print(
            f"  +{resume.lignes_ajoutees} −{resume.lignes_retirees}"
            f"  {self._llm_count(resume.fichiers, 'file', 'files')}"
        )

    def _harnais_autres(self, autres):
        """Les harnais qu'aucun adaptateur ne pilote : les lancer tels quels.

        Un harnais installé se lance dans ce terminal, à la racine du dépôt,
        sans rien de plus : aucun écran ne sait lire ses séances. Un harnais
        absent garde sa ligne, marquée, et son entrée propose sa pose quand
        ce dépôt la connaît. L'ordre est celui du registre, si bien qu'un
        numéro ne bouge pas quand un harnais s'installe.
        """
        from script.todo.assistant.harness import registre as reg

        print(f"{t('The harnesses this repository knows by name')} :")
        while True:
            par_cle = {e.harnais.cle: e for e in self._harnais_etats()}
            courants = [par_cle.get(e.harnais.cle, e) for e in autres]
            choices = []
            actions = []
            for etat in courants:
                choices.append(
                    {"prompt_description": self._harnais_autre_libelle(etat)}
                )
                actions.append(lambda e=etat: self._harnais_autre_ouvrir(e))
            try:
                status = click.prompt(self.fill_help_info(choices))
            except (KeyboardInterrupt, click.exceptions.Abort):
                print()
                return
            print()
            if status == "0":
                return
            try:
                rang = int(status)
            except ValueError:
                print(t("Command not found !"))
                continue
            if 1 <= rang <= len(actions):
                actions[rang - 1]()
            else:
                print(t("Command not found !"))

    @staticmethod
    def _harnais_autre_libelle(etat):
        """« ✅ 🔩 Aider  (installé, se lance tel quel…) » : la marque sépare
        un binaire présent d'un absent, la raison dit ce que l'entrée fera."""
        from script.todo.assistant.harness import registre as reg

        marque = MARQUE["no"] if etat.verdict == reg.ABSENT else MARQUE["ok"]
        nom = f"{etat.harnais.icone} {etat.harnais.nom}"
        return f"{marque} {nom}  ({t(etat.raison)})"

    def _harnais_autre_ouvrir(self, etat):
        """Lancer un harnais installé, ou proposer la pose d'un absent."""
        from script.todo.assistant.harness import registre as reg

        if etat.verdict == reg.ABSENT:
            print(f"{MARQUE['no']} {etat.harnais.nom} — {t(etat.raison)}")
            self._harnais_poser(etat.harnais)
            return
        print(f"▶ {etat.chemin}")
        self._harnais_lancer([etat.chemin])

    def _claude_compte(self):
        """« 6 · 5 vivantes », ou ce qui le remplace quand il n'y a rien."""
        flotte = self._claude_flotte()
        if not flotte:
            return t("No session on this machine.")
        vivantes = sum(1 for session in flotte if session.live)
        return f"{len(flotte)} · {vivantes} {t('live')}"

    def prompt_assistant_llm(self):
        """Le sous-menu : parler à un serveur, ou décider auquel."""
        print(f"🤖 {t('A server, a gpt tool, a conversation.')}")
        while True:
            serveur = self._llm_current()
            if serveur is None:
                repli = t("no local server — via api.openai.com")
                parler = f"{t('Free question')}  ({repli})"
            else:
                parler = f"{t('Free question')}  ({self._llm_label(serveur)})"
            connus = llm_servers.load(get_config=self._llm_get_config)
            compte = f"{len(connus)}" if connus else t("no server yet")
            choices = [
                {"section": t("Talk")},
                {"prompt_description": parler},
                {"prompt_description": self._llm_gpt_label()},
                {"section": t("Server")},
                {"prompt_description": (f"{t('Known servers')}  ({compte})")},
                {"prompt_description": t("Search for a server…")},
                {
                    "prompt_description": (
                        f"{t('Server card')}  ({t('what it says it can do')})"
                    )
                },
                {"section": t("Deployment")},
                {"prompt_description": self._llm_models_label()},
                {
                    "prompt_description": t(
                        "Copy this AI configuration to another installation"
                    )
                },
            ]
            try:
                status = click.prompt(self.fill_help_info(choices))
            except (KeyboardInterrupt, click.exceptions.Abort):
                print()
                return
            print()
            if status == "0":
                return
            elif status == "1":
                self._llm_reprendre()
            elif status == "2":
                self._llm_gpt_catalogue()
            elif status == "3":
                self._llm_servers()
            elif status == "4":
                self._llm_search()
            elif status == "5":
                self._llm_server_card()
            elif status == "6":
                self._llm_models()
            elif status == "7":
                self._llm_copier_config()
            else:
                print(t("Command not found !"))

    # ------------------------------------------------------------------
    # Les serveurs

    def _llm_servers(self):
        """Lister, choisir, ajouter à la main, supprimer.

        Une liste vide tombe dans la recherche plutôt que d'imprimer une
        erreur : l'entrée n'a jamais de raison d'être une impasse.

        Chaque ligne dit, quand son serveur le sait, que rien n'y tourne ou
        que son modèle n'y est pas chargé : c'est au moment de choisir qu'on
        en a besoin, pas après une conversation refusée.
        """
        connus = llm_servers.load(get_config=self._llm_get_config)
        if not connus:
            print(t("no server yet"))
            self._llm_search()
            return
        while True:
            state = self._llm_state()
            charges = self._llm_loaded(connus)
            choices = []
            en_usage = self._llm_fiche_en_usage(connus, state["serveur"])
            for serveur in connus:
                marque = f"  ({t('in use')})" if serveur is en_usage else ""
                sert = charges.get((serveur.host, serveur.port))
                if sert == ():
                    marque += f"  ({MARQUE['no']} {t('no model loaded')})"
                elif sert and serveur.model and serveur.model not in sert:
                    marque += f"  ({t('model not loaded')})"
                choices.append(
                    {
                        "prompt_description": (
                            f"{serveur.label} — {self._llm_label(serveur)}{marque}"
                        )
                    }
                )
            choices.append({"section": t("Server")})
            choices.append({"prompt_description": t("Add a server by hand")})
            choices.append({"prompt_description": t("Delete a server")})
            choices.append(
                {
                    "prompt_description": t(
                        "Purge unreachable, duplicate or stale servers"
                    )
                }
            )
            try:
                status = click.prompt(self.fill_help_info(choices))
            except (KeyboardInterrupt, click.exceptions.Abort):
                print()
                return
            print()
            if status == "0":
                return
            try:
                rang = int(status)
            except ValueError:
                print(t("Command not found !"))
                continue
            if 1 <= rang <= len(connus):
                self._llm_state()["serveur"] = connus[rang - 1]
                print(f"✅ {self._llm_label(connus[rang - 1])}")
            elif rang == len(connus) + 1:
                self._llm_add_server()
                connus = llm_servers.load(get_config=self._llm_get_config)
            elif rang == len(connus) + 2:
                self._llm_delete_server(connus)
                connus = llm_servers.load(get_config=self._llm_get_config)
            elif rang == len(connus) + 3:
                self._llm_purge_servers(connus)
                connus = llm_servers.load(get_config=self._llm_get_config)
            else:
                print(t("Command not found !"))

    def _llm_add_server(self):
        """Saisir un hôte et un port, puis reconnaître ce qui répond.

        La reconnaissance passe par le corps de la réponse : un port ne dit
        jamais quel logiciel écoute derrière lui. Ctrl+C à toute étape, la
        reconnaissance comprise, rend la main au menu sans rien enregistrer.
        """
        try:
            host = click.prompt(t("Host or IP")).strip()
            port = int(click.prompt(t("Port")).strip())
            corps = llm_fp.collect(host, port, budget=2.0)
            empreinte = llm_fp.identify(corps, port=port, host=host)
            if not empreinte.software:
                print(f"⚠ {t('Answered, not identified')}")
            label = click.prompt(t("Name for this server")).strip() or host
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        except ValueError:
            print(t("Command not found !"))
            return
        connus = llm_servers.load(get_config=self._llm_get_config)
        neuf = llm_servers.Server(
            handle="",
            label=label,
            host=host,
            port=port,
            software=empreinte.software or "",
            model=self._llm_default_model(empreinte),
            hosting=self._llm_hebergement(host, port, lire_tunnels=True),
            secret_ref="",
        )
        deja = self._llm_already_known(connus, neuf)
        if deja is not None:
            print(f"{MARQUE['ok']} {t('Already known: %s') % deja.label}")
            return
        connus.append(neuf)
        llm_servers.save(
            llm_servers.assign_handles(connus),
            set_config=self._llm_set_config,
        )
        print(f"✅ {label}")

    @staticmethod
    def _llm_fiche_en_usage(connus, courant):
        """La fiche de `connus` qui est le serveur en usage, ou `None`.

        L'identité exacte d'abord. Le modèle en usage peut ensuite différer
        de celui de sa fiche — une séance reprise sur son propre modèle, un
        modèle résolu à l'ouverture — et la fiche se reconnaît alors à son
        hôte, son port et son logiciel. La poignée ne fait que départager
        deux fiches de ce même trio : elle se rattribue par le rang, et
        seule elle désignerait une autre fiche dès qu'une fiche d'avant part.
        """
        if courant is None:
            return None
        cle = llm_servers.identity(courant)
        exacte = next((c for c in connus if llm_servers.identity(c) == cle), None)
        if exacte is not None:
            return exacte
        lieu = cle[:3]
        memes = [c for c in connus if llm_servers.identity(c)[:3] == lieu]
        return next(
            (c for c in memes if c.handle == courant.handle),
            memes[0] if memes else None,
        )

    @staticmethod
    def _llm_already_known(connus, serveur):
        """L'entrée de `connus` qui est déjà `serveur`, ou `None`.

        L'identité est celle du registre — hôte, port, logiciel, modèle —, si
        bien qu'un même serveur retenu avec un autre modèle reste distinct.
        """
        cle = llm_servers.identity(serveur)
        return next((c for c in connus if llm_servers.identity(c) == cle), None)

    def _llm_purge_servers(self, connus):
        """Retirer d'un coup les serveurs dont le port n'accepte plus rien.

        La sonde est une connexion TCP, comme celle du balayage : un serveur
        TLS y répond aussi bien qu'un serveur en clair, là où une lecture
        HTTP le compterait mort. Un couple hôte:port porté par plusieurs
        fiches n'est frappé qu'une fois. Les muets s'affichent AVANT la
        confirmation : un tunnel SSH fermé ou une machine éteinte rendent le
        même silence qu'un serveur disparu, et seul l'opérateur les
        distingue.

        Les doublons partent avec eux, sous la même confirmation : parmi les
        serveurs qui répondent, la première entrée de chaque identité reste
        (`servers.deduplicate`).

        Part aussi la fiche dont le serveur ne LISTE plus le modèle. C'est le
        catalogue qui fait foi, pas ce qui tourne : exo annonce tout ce qu'il
        sait charger, si bien qu'une fiche exo sans instance reste. Une fiche
        sans modèle, ou dont le serveur ne laisse pas lire sa liste, reste :
        une liste illisible n'est pas une liste vide.
        """
        from script.todo.assistant import discover as llm_disc

        couples = list(dict.fromkeys((s.host, s.port) for s in connus))
        combien = self._llm_count(len(couples), "server", "servers")
        print(f"🔎 {combien} · {t('Ctrl+C interrupts')}", flush=True)
        reglages = self._llm_sweep_tuning()
        reglages["timeout"] = max(reglages.get("timeout", 0.0), PURGE_DELAI)
        try:
            touches = set(
                llm_disc.sweep(couples, on_event=self._llm_sweep_printer(), **reglages)
            )
        except KeyboardInterrupt:
            print(f"\n⏹ {t('answer interrupted')}")
            return
        muets = [s for s in connus if (s.host, s.port) not in touches]
        vivants = [s for s in connus if (s.host, s.port) in touches]
        restants = llm_servers.deduplicate(vivants)
        doublons = [s for s in vivants if not any(s is r for r in restants)]
        catalogues = self._llm_catalogues({(s.host, s.port) for s in restants})
        if catalogues is None:
            return
        perimes = [
            s
            for s in restants
            if s.model
            and catalogues.get((s.host, s.port))
            and not self._llm_announced(s.model, catalogues[(s.host, s.port)])
        ]
        restants = [s for s in restants if not any(s is p for p in perimes)]
        if not muets and not doublons and not perimes:
            print(f"{MARQUE['ok']} {t('Every server answers, as listed.')}")
            return
        for titre, liste in (
            (t("Not answering:"), muets),
            (t("Duplicates of an entry kept:"), doublons),
            (t("Model no longer announced:"), perimes),
        ):
            if not liste:
                continue
            print(titre)
            for serveur in liste:
                annonce = ""
                if serveur in perimes:
                    noms = catalogues[(serveur.host, serveur.port)]
                    suite = ", …" if len(noms) > 3 else ""
                    annonce = f"  ({t('announces')} {', '.join(noms[:3])}{suite})"
                print(
                    f"  {MARQUE['no']} {serveur.label}"
                    f"  ({serveur.host}:{serveur.port})"
                    f" — {self._llm_label(serveur)}{annonce}"
                )
        retires = len(muets) + len(doublons) + len(perimes)
        try:
            reponse = click.prompt(
                f"{t('Remove the listed servers (%s)?') % retires} (o/N)",
                default="n",
                show_default=False,
            )
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        if not self._is_yes(reponse):
            print(t("Cancelled."))
            return
        llm_servers.save(
            llm_servers.assign_handles(restants),
            set_config=self._llm_set_config,
        )
        # Le serveur en usage ne retombe que s'il était parmi les retirés pour
        # silence ou pour modèle périmé : un serveur de session absent du
        # registre n'a pas été sondé, et un doublon retiré laisse son jumeau.
        state = self._llm_state()
        courant = state.get("serveur")
        muets_couples = {(s.host, s.port) for s in muets}
        perimes_ids = {llm_servers.identity(s) for s in perimes}
        if courant is not None and (
            (courant.host, courant.port) in muets_couples
            or llm_servers.identity(courant) in perimes_ids
        ):
            state["serveur"] = None
        self._llm_recaler_courant(self._llm_fiche_en_usage(connus, courant))
        print(f"✅ {t('Servers removed: %s') % retires}")

    def _llm_catalogues(self, couples):
        """Le catalogue de chaque couple hôte:port, lu en parallèle.

        Rend {couple: noms annoncés}, un tuple vide pour un serveur qui ne
        laisse rien lire, ou `None` si l'opérateur interrompt la lecture.
        """
        couples = sorted(couples)

        def lire(couple):
            corps = llm_fp.collect(*couple, budget=2.0)
            if not corps:
                return ()
            return tuple(llm_fp.identify(corps, port=couple[1], host=couple[0]).models)

        with ThreadPoolExecutor(max_workers=PARALLELE_EMPREINTES) as pool:
            try:
                return dict(zip(couples, pool.map(lire, couples)))
            except KeyboardInterrupt:
                pool.shutdown(cancel_futures=True)
                print(f"\n⏹ {t('answer interrupted')}")
                return None

    @staticmethod
    def _llm_announced(modele, catalogue):
        """Vrai si `modele` figure au catalogue, casse et « :latest » ignorés.

        Ollama nomme « llama3 » et « llama3:latest » le même modèle : sans
        cette équivalence, une fiche saine passerait pour périmée.
        """

        def forme(nom):
            nom = nom.lower()
            return nom[: -len(":latest")] if nom.endswith(":latest") else nom

        return forme(modele) in {forme(nom) for nom in catalogue}

    def _llm_delete_server(self, connus):
        """Supprimer un serveur, son nom retapé en entier.

        Une frappe sur « o » se donne par réflexe ; recopier un nom oblige à
        regarder ce qu'on retire.
        """
        # L'entrée est choisie par son RANG, jamais par son nom. Deux
        # serveurs peuvent porter la même étiquette — elle retombe sur l'hôte
        # quand le nom est laissé vide — et filtrer dessus retirait les deux.
        # L'hôte et le port sont affichés pour que le choix soit possible.
        for rang, serveur in enumerate(connus, 1):
            print(f"[{rang}] {serveur.label}  ({serveur.host}:{serveur.port})")
        try:
            brut = click.prompt(t("Delete a server")).strip()
            if not brut:
                return
            if not brut.isdigit() or not 1 <= int(brut) <= len(connus):
                print(t("Command not found !"))
                return
            rang = int(brut) - 1
            cible = connus[rang]
            frappe = click.prompt(
                t("Type the server name in full to delete it:"),
                prompt_suffix=" ",
            ).strip()
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        # Le nom retapé CONFIRME, il ne sélectionne pas : c'est le rang qui
        # désigne, et un homonyme ne peut donc plus partir avec.
        if not cible.label or frappe != cible.label:
            print(t("Destination not retyped — nothing was sent."))
            return
        restants = [s for i, s in enumerate(connus) if i != rang]
        llm_servers.save(
            llm_servers.assign_handles(restants),
            set_config=self._llm_set_config,
        )
        # Le serveur en usage ne tombe que si C'EST la fiche retirée, lue
        # par `_llm_fiche_en_usage` dans la liste d'avant le retrait. Une
        # voisine au même hôte et port le laisse en place, sa poignée recalée.
        state = self._llm_state()
        fiche = self._llm_fiche_en_usage(connus, state.get("serveur"))
        if fiche is cible:
            state["serveur"] = None
        self._llm_recaler_courant(fiche)

    def _llm_recaler_courant(self, fiche):
        """Redonner au serveur en usage la poignée que le registre lui donne
        MAINTENANT.

        Les poignées se rattribuent par le rang : après un retrait, celle du
        serveur en usage peut désigner une autre fiche, que `/model`
        réécrirait alors à sa place. `fiche` est l'entrée qu'il était dans
        le registre AVANT le retrait, lue par `_llm_fiche_en_usage` tant
        que sa poignée la désignait encore ; elle est retrouvée par son
        identité exacte. Sans fiche, ou si elle est partie, le serveur perd
        une poignée qui ne le désigne plus.
        """
        state = self._llm_state()
        courant = state.get("serveur")
        if courant is None:
            return
        connus = llm_servers.load(get_config=self._llm_get_config)
        meme = None
        if fiche is not None:
            cle = llm_servers.identity(fiche)
            meme = next((c for c in connus if llm_servers.identity(c) == cle), None)
        if meme is not None:
            state["serveur"] = replace(courant, handle=meme.handle)
        elif any(c.handle == courant.handle for c in connus):
            state["serveur"] = replace(courant, handle=llm_servers.UNASSIGNED_HANDLE)

    def _llm_search(self):
        """Où chercher un serveur.

        La question se pose ICI, au moment où l'on cherche, et non à l'entrée
        du menu : une première utilisation doit pouvoir répondre sans avoir
        rien à configurer.

        Les réseaux détectés sont LISTÉS, jamais devinés. Une machine porte
        souvent deux /24 — celui qui sort et celui d'un pont de
        virtualisation — et « le réseau local » ne désigne alors rien de
        précis ; le pont est signalé comme tel et le choix reste entier.
        """
        from script.todo.assistant import discover as llm_disc

        while True:
            reseaux = llm_disc.local_networks()
            # Le compte est CALCULÉ et non écrit : les tunnels déclarés
            # s'ajoutent aux ports connus, donc un nombre figé dans
            # l'étiquette annoncerait moins de travail qu'il n'y en a.
            ports_ici = self._llm_loopback_ports()
            choices = [
                {
                    "prompt_description": (
                        f"{t('Here (127.0.0.1)')}"
                        f"  ({self._llm_count(len(ports_ici), 'port', 'ports')}"
                        f", {t('instant')})"
                    )
                },
                {"prompt_description": t("The QEMU VMs of this machine (virsh)")},
                {"prompt_description": t("The hosts of ~/.ssh/config")},
            ]
            for interface in reseaux:
                pont = f" ({t('libvirt bridge')})" if interface.is_bridge else ""
                choices.append(
                    {
                        "prompt_description": (
                            f"{t('local network of this machine')}"
                            f"  {interface.cidr}"
                            f" · {interface.name}{pont}"
                        )
                    }
                )
            choices.append({"prompt_description": t("An address I type")})
            choices.append({"prompt_description": t("A network I type (CIDR)")})
            choices.append(
                {"prompt_description": t("The networks of a machine over SSH")}
            )
            print(t("Where should I look for a server?"))
            try:
                status = click.prompt(self.fill_help_info(choices))
            except (KeyboardInterrupt, click.exceptions.Abort):
                print()
                return
            print()
            if status == "0":
                return
            try:
                rang = int(status)
            except ValueError:
                print(t("Command not found !"))
                continue
            if rang == 1:
                self._llm_state()["sonde"] = None
                self._llm_probe_and_keep(["127.0.0.1"], tunnels=self._llm_tunnels())
            elif rang == 2:
                self._llm_search_qemu()
            elif rang == 3:
                self._llm_search_ssh()
            elif 4 <= rang <= 3 + len(reseaux):
                self._llm_search_network(reseaux[rang - 4])
            elif rang == 4 + len(reseaux):
                self._llm_add_server()
            elif rang == 5 + len(reseaux):
                self._llm_search_cidr()
            elif rang == 6 + len(reseaux):
                self._llm_search_remote()
            else:
                print(t("Command not found !"))

    def _llm_search_qemu(self):
        """Les VM libvirt de la machine comme cibles.

        Le résolveur d'adresse est celui qui ne PATIENTE pas : celui qui
        attend tient le menu jusqu'à dix minutes par VM, et une VM éteinte
        suffit à le déclencher.
        """
        from script.todo.assistant import discover as llm_disc

        vms = llm_disc.qemu_hosts(
            list_domains=self._qemu_list_domains,
            vm_ip=self._qemu_vm_ip_now,
        )
        if not vms:
            print(t("libvirt answers, no VM defined"))
            return
        adresses = []
        for nom, adresse in vms:
            if adresse:
                adresses.append(adresse)
            else:
                print(f"  {nom} — {t('Host without an address — listed as unknown')}")
        if adresses:
            self._llm_probe_and_keep(adresses)

    def _llm_search_ssh(self):
        """Les machines déjà connues de la configuration SSH comme cibles.

        Une entrée sans `HostName` n'est jamais écartée : `ssh -G` rend alors
        l'alias comme nom d'hôte, et le DNS ou /etc/hosts le résout souvent.

        Les TUNNELS déclarés par ces mêmes entrées sont sondés avec elles, et
        c'est souvent eux qui répondent : un service derrière un pare-feu qui
        ne laisse passer que le port de ssh n'ouvre aucun port vu du dehors,
        et ne se joint que par l'extrémité locale de sa redirection. Sonder
        les seuls noms d'hôte annonce alors vide un hôte qui sert des
        modèles.
        """
        from script.todo.assistant import discover as llm_disc

        hotes = llm_disc.ssh_hosts(
            list_aliases=self._ssh_config_hosts,
            resolve=self._ssh_resolve,
        )
        tunnels = self._llm_tunnels()
        if not hotes and not tunnels:
            print(t("~/.ssh/config absent — nothing to probe"))
            return
        self._llm_probe_and_keep([hote for _, hote, _ in hotes], tunnels=tunnels)

    def _llm_search_cidr(self):
        """Balayer un réseau que la machine ne porte pas.

        Les réseaux proposés sont ceux que les interfaces portent. Or un
        serveur vit souvent AILLEURS, derrière la passerelle : quand le CLI
        tourne dans une VM, le « réseau local » qu'il voit est celui de
        l'hyperviseur, et le vrai parc est hors-lien. Rien d'autre dans ce
        menu n'atteint ce cas — la saisie d'une adresse ne prend qu'un hôte,
        et la table de voisinage est link-local, donc elle ne connaîtra
        jamais un hôte routé.
        """
        try:
            cidr = click.prompt(t("Network in CIDR form")).strip()
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        self._llm_sweep_cidr(cidr)

    def _llm_search_remote(self):
        """Lire les réseaux d'une machine joignable en SSH, et en balayer un.

        La machine du dessus porte les bons préfixes quand celle-ci n'en voit
        que ceux de son hyperviseur. Les réseaux se LISENT là-bas et se
        balayent D'ICI : la table de routage locale décide de l'accès, et une
        route par défaut suffit d'ordinaire. L'hôte distant n'a besoin que
        d'un accès en lecture, et rien n'est balayé depuis lui.
        """
        from script.todo.assistant import discover as llm_disc

        try:
            alias = click.prompt(t("Host reachable over SSH")).strip()
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        if not alias:
            return
        print(f"  {t('Reading the networks it carries…')}", flush=True)
        reseaux = llm_disc.remote_networks(alias)
        if not reseaux:
            print(f"⚠ {t('That host did not answer, or carries no network.')}")
            return
        choices = []
        for interface in reseaux:
            pont = f" ({t('libvirt bridge')})" if interface.is_bridge else ""
            choices.append(
                {"prompt_description": (f"{interface.cidr} · {interface.name}{pont}")}
            )
        print(t("read on %s, swept from here") % alias)
        try:
            status = click.prompt(self.fill_help_info(choices))
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        print()
        if status == "0":
            return
        try:
            rang = int(status)
        except ValueError:
            print(t("Command not found !"))
            return
        if 1 <= rang <= len(reseaux):
            self._llm_sweep_cidr(reseaux[rang - 1].cidr)
        else:
            print(t("Command not found !"))

    def _llm_search_network(self, interface):
        """Balayer un réseau porté par une interface."""
        self._llm_sweep_cidr(interface.cidr)

    def _llm_sweep_cidr(self, cidr):
        """Confirmer, puis balayer le réseau nommé.

        C'est la seule action de ce menu qui atteigne des machines que
        personne n'a désignées, d'où une confirmation qui nomme le réseau et
        les comptes exacts.

        Le défaut est le réseau ENTIER, et non les hôtes que la table de
        voisinage dit avoir déjà parlé. Rétrécir par défaut paraissait plus
        prudent, et se retourne : la table ne porte souvent que la
        passerelle, le balayage se réduit alors à une adresse, et le résumé
        annonce un /24 vide là où une seule adresse a été vue. Un faux
        négatif présenté comme un fait coûte plus cher que les connexions
        épargnées. La confirmation nomme le compte, donc le consentement est
        informé dans les deux sens.

        La lettre « v » restreint aux hôtes déjà vus, pour un réseau chargé
        où l'on cherche vite. Une lettre plutôt qu'un troisième numéro : un
        numéro juste après un menu numéroté invite à retaper une entrée de
        menu.
        """
        from script.todo.assistant import discover as llm_disc

        jobs = llm_disc.plan_sweep(cidr, skip=self._qemu_host_addresses())
        if not jobs:
            print(f"⚠ {t('Wider than a /24 is refused.')}")
            print(
                t("The /24 is an assumption: a prefix does not follow from an address.")
            )
            return
        toutes = sorted({ip for ip, _ in jobs})
        voisins = set(llm_disc.neigh_hosts(llm_disc.run_ip(["neigh"])))
        deja_vus = [adresse for adresse in toutes if adresse in voisins]
        print(f"⚠ {t('Sweeping the network reaches machines you did not name.')}")
        question = t("Sweep %s addresses × %s ports on %s?") % (
            len(toutes),
            len(llm_fp.PORTS),
            cidr,
        )
        rappel = (
            f", « v » = {self._llm_count(len(deja_vus), 'host', 'hosts')}"
            if deja_vus
            else ""
        )
        try:
            reponse = click.prompt(f"{question} (o/N{rappel})")
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        cibles = toutes
        restreint = False
        if reponse.strip().lower() == "v" and deja_vus:
            cibles = deja_vus
            restreint = True
        elif not self._is_yes(reponse):
            return
        self._llm_probe_and_keep(cibles, cible=cidr, restreint=restreint)

    @staticmethod
    def _llm_sweep_tuning():
        """Les réglages du balayage, lus dans les préférences.

        Le menu les lit et les passe ; le module de découverte ne connaît pas
        les préférences, ce qui le laisse testable sans le disque. Une valeur
        illisible ou hors bornes retombe sur le défaut du module plutôt que de
        propager un réglage qui fabriquerait des faux négatifs.
        """
        from script.todo import todo_prefs

        reglages = {}
        try:
            ouvriers = int(todo_prefs.get("assistant_sweep_workers"))
            if ouvriers > 0:
                reglages["workers"] = ouvriers
        except (TypeError, ValueError):
            pass
        try:
            delai = float(todo_prefs.get("assistant_sweep_timeout"))
            if delai > 0:
                reglages["timeout"] = delai
        except (TypeError, ValueError):
            pass
        return reglages

    def _llm_sweep_printer(self):
        """L'imprimeur d'événements du balayage.

        Les touches seulement, plus un battement : une ligne par hôte mort
        ferait 254 lignes de rien, et le silence d'un balayage de plusieurs
        secondes se lit comme un blocage.
        """

        def imprimer(event):
            genre = event[0]
            if genre == "hit":
                print(f"  ✓ {event[1]}:{event[2]}")
            elif genre == "heartbeat":
                print(
                    f"  ⏳ {event[1]}/{event[2]} {t('ports')}"
                    f" ({self._fmt_dur(event[3])})"
                )

        return imprimer

    def _llm_probe_and_keep(self, adresses, *, cible=None, restreint=False, tunnels=()):
        """Frapper, reconnaître, puis proposer de garder.

        Le balayage n'ouvre que des connexions ; la reconnaissance, elle,
        coûte une requête HTTP par étage et ne part donc QUE vers les hôtes
        qui ont accepté. C'est ce qui rend un /24 abordable.

        `restreint` dit que les adresses sont un SOUS-ENSEMBLE de ce que
        `cible` nomme. L'absence de trouvaille se dit alors autrement : un
        réseau dont on n'a vu qu'une adresse n'est pas un réseau vide, et
        l'annoncer comme tel est un faux négatif.

        `tunnels` porte des extrémités locales à frapper EN PLUS du produit
        adresses × ports. Ce sont des couples précis et non un produit : un
        tunnel nomme son port, et le croiser avec les autres adresses
        frapperait des portes que personne n'a déclarées. Un tunnel déclaré
        dont le port ne répond pas n'est pas une absence de serveur mais un
        tunnel à monter, et il est proposé comme tel.
        """
        from script.todo.assistant import discover as llm_disc

        adresses = list(dict.fromkeys(adresses))
        jobs = [(adresse, port) for adresse in adresses for port in llm_fp.PORTS]
        # Ce que le produit couvrait DÉJÀ. Un tunnel qui y tombe n'ajoute
        # aucune cible, et surtout il n'en nomme aucune : le port aurait été
        # frappé sans lui, donc ce qui répond peut tout aussi bien être un
        # service local qui occupe ce port — celui-là même qui empêche le
        # tunnel de se lier. Seuls les tunnels HORS du produit prêtent leur
        # alias à l'étiquette.
        produit = set(jobs)
        propres = []
        for tunnel in tunnels:
            couple = (tunnel.bind, tunnel.local_port)
            if couple in produit:
                continue
            produit.add(couple)
            propres.append(tunnel)
            jobs.append(couple)
        etiquette = cible or ", ".join(adresses[:3]) or t("SSH tunnels")
        combien = self._llm_count(len(adresses), "host", "hosts")
        combien_ports = self._llm_count(len(llm_fp.PORTS), "port", "ports")
        entete = f"🔎 {etiquette} · {combien} × {combien_ports}"
        if tunnels:
            entete += f" · {self._llm_count(len(tunnels), 'tunnel', 'tunnels')}"
        # Vidée avant que la piscine démarre : un balayage silencieux de
        # plusieurs secondes se lit comme un blocage, et l'en-tête est ce qui
        # dit ce qu'on attend et comment l'interrompre.
        print(f"{entete} · {t('Ctrl+C interrupts')}", flush=True)
        debut = time.monotonic()
        try:
            touches = llm_disc.sweep(
                jobs,
                on_event=self._llm_sweep_printer(),
                **self._llm_sweep_tuning(),
            )
            touches = touches + self._llm_mount_tunnels(tunnels, touches)
        except KeyboardInterrupt:
            print(f"\n⏹ {t('answer interrupted')}")
            return
        duree = time.monotonic() - debut
        # Les collectes partent ensemble ; `map` rend les corps dans l'ordre
        # des touches, et l'affichage reste sur ce fil, donc les lignes
        # suivent cet ordre quel que soit le répondant qui finit le premier.
        with ThreadPoolExecutor(max_workers=PARALLELE_EMPREINTES) as pool:
            try:
                corps_recus = list(
                    pool.map(
                        lambda touche: llm_fp.collect(*touche, budget=2.0),
                        touches,
                    )
                )
            except KeyboardInterrupt:
                # Les collectes en cours finissent dans leur budget ; celles
                # qui attendent encore leur tour ne partent pas.
                pool.shutdown(cancel_futures=True)
                print(f"\n⏹ {t('answer interrupted')}")
                return
        trouves = []
        for (adresse, port), corps in zip(touches, corps_recus):
            empreinte = llm_fp.identify(corps, port=port, host=adresse)
            if not empreinte.software:
                print(f"  ⚠ {adresse}:{port} {t('Answered, not identified')}")
                continue
            # La version est jointe par un espace SEULEMENT si elle existe :
            # la moitié des étages n'en publient aucune, et une ligne qui
            # porte deux espaces d'affilée se lit comme un champ vide qu'on a
            # oublié de remplir.
            nomme = " ".join(
                part for part in (empreinte.software, empreinte.version) if part
            )
            print(
                f"  → {adresse}:{port} · {nomme} ·"
                f" {self._llm_count(len(empreinte.models), 'model', 'models')}"
            )
            trouves.append((adresse, port, empreinte))
        if not trouves:
            print(
                "⚠ "
                + t("No server on %s (%s, %s, %ss).")
                % (
                    etiquette,
                    self._llm_count(len(adresses), "host", "hosts"),
                    self._llm_count(len(llm_fp.PORTS), "port", "ports"),
                    f"{duree:.0f}",
                )
            )
            if restreint:
                print(f"  ⚠ {t('Only part of that network was swept.')}")
            self._llm_nothing_found()
            return
        mot = t("server recognized") if len(trouves) == 1 else t("servers recognized")
        print(
            f"  {len(trouves)} {mot},"
            f" {self._llm_count(len(adresses), 'host swept', 'hosts swept')}"
            f" ({self._fmt_dur(duree)})"
        )
        self._llm_keep(trouves, tunnels=propres, declares=tunnels)

    def _llm_mount_tunnels(self, tunnels, touches):
        """Proposer de monter les tunnels déclarés qui ne répondent pas.

        Rend les couples qui ont accepté APRÈS montage, à joindre à ceux du
        balayage. Rien n'est lancé sans un oui.

        Un port de tunnel fermé ne dit pas la même chose qu'un port fermé
        ordinaire : la déclaration prouve que quelqu'un a désigné ce service,
        et seul le processus qui porte la redirection manque. Le taire
        laisserait l'utilisateur devant un « aucun serveur » qu'un mot
        corrige.

        Les tunnels sont groupés par ALIAS parce que c'est l'unité que ssh
        monte : une commande ouvre toutes les redirections d'une entrée, et
        poser la question par port en poserait trois pour un seul oui.

        Le compte annoncé est celui des tunnels SANS RÉPONSE, et non « aucun
        n'est monté » : une entrée dont deux redirections sur trois tournent
        déjà est le cas exact où la troisième vient d'être ajoutée au
        fichier, et affirmer qu'aucune ne tient y serait faux.
        """
        from script.todo.assistant import discover as llm_disc

        vivants = set(touches)
        morts = {}
        for tunnel in tunnels:
            if (tunnel.bind, tunnel.local_port) not in vivants:
                morts.setdefault(tunnel.alias, []).append(tunnel)
        repris = []
        for alias, dormants in morts.items():
            combien = self._llm_count(
                len(dormants),
                "declared tunnel without an answer",
                "declared tunnels without an answer",
            )
            print(f"  ⚠ {alias} — {combien}")
            try:
                reponse = click.prompt(f"{t('Mount the tunnels of %s?') % alias} (o/N)")
            except (KeyboardInterrupt, click.exceptions.Abort):
                print()
                return repris
            if not self._is_yes(reponse):
                continue
            if not self._llm_mount_tunnel(alias):
                continue
            repris += llm_disc.sweep(
                [(one.bind, one.local_port) for one in dormants],
                on_event=self._llm_sweep_printer(),
                **self._llm_sweep_tuning(),
            )
        return repris

    def _llm_mount_tunnel(self, alias, redirections=()):
        """Monter les redirections d'un alias par un ssh détaché. Vrai si
        elles tiennent.

        `redirections` sont des arguments « -L » à monter EN PLUS de celles
        que la configuration déclare : un tunnel ouvert pour la session
        seulement, vers une destination qu'aucune entrée ne porte.

        `ExitOnForwardFailure` est ce qui rend le code de retour croyable :
        sans lui, un ssh détaché rend 0 alors qu'aucune redirection n'a pu
        être liée, et le menu annoncerait un tunnel monté devant un port
        fermé. Le port déjà pris par un tunnel oublié est le cas courant, et
        c'est exactement celui-là qu'il attrape.

        Sa contrepartie est que le montage est TOUT OU RIEN : une entrée dont
        une redirection est déjà liée échoue en entier, y compris pour les
        ports libres. Le message d'erreur de ssh nomme alors le port en
        cause, et c'est lui qu'on rapporte — l'issue est de défaire le tunnel
        partiel, ce que ce menu ne fait pas à la place de l'utilisateur :
        tuer un processus que quelqu'un d'autre utilise ne se devine pas.

        Aucune redirection n'est passée en argument : les `LocalForward` de
        l'entrée suffisent, et les recopier ici les ferait diverger du
        fichier au premier changement.
        """
        import subprocess

        commande = [
            "ssh",
            "-f",
            "-N",
            "-o",
            "ExitOnForwardFailure=yes",
            *redirections,
            alias,
        ]
        try:
            res = subprocess.run(
                commande,
                capture_output=True,
                text=True,
                timeout=DELAI_TUNNEL,
            )
        except (OSError, subprocess.SubprocessError) as souci:
            print(f"  ⚠ {souci}")
            return False
        if res.returncode:
            # Tronqué : ssh raconte volontiers la négociation entière, et le
            # menu n'a pas de pagination.
            print(f"  ⚠ {res.stderr.strip()[:200]}")
            return False
        return True

    def _llm_keep(self, trouves, tunnels=(), declares=(), reglages=None):
        """Proposer de garder ce qui a été reconnu.

        Seuls les serveurs RETENUS descendent sur le disque. Aucun rapport de
        balayage, aucune table de vivacité, aucun résultat négatif : la liste
        de qui a répondu parmi 254 adresses décrit des machines que personne
        n'a nommées, et elle est plus sensible que le serveur voulu.

        `tunnels` prêtent leur alias à l'étiquette. `declares` sont TOUS les
        tunnels déclarés, et décident de l'hébergement : un couple qu'un
        tunnel lie est classé par ce que le tunnel joint
        (`discover.hosting_du_tunnel`), jamais par son adresse locale, qui
        est toujours la boucle locale. Un tunnel tombé dans le produit des
        ports connus compte ici aussi : ce qui répond peut être lui, et le
        classer local retirerait la retape d'un tiers.

        `reglages` associe un couple (adresse, port) aux champs de sa fiche
        que l'appelant connaît mieux que l'adresse : l'hébergement d'un
        serveur joint par un tunnel, que l'adresse locale classerait sur la
        boucle locale, ou la référence au coffre d'un serveur protégé. Ils
        remplacent ceux que la fiche aurait reçus.
        """
        from script.todo.assistant import discover as llm_disc

        try:
            reponse = click.prompt(f"{t('Keep them all')} (o/N)")
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        if not self._is_yes(reponse):
            print(t("nothing kept"))
            return
        alias_de = {
            (tunnel.bind, tunnel.local_port): tunnel.alias for tunnel in tunnels
        }
        tunnel_de = {}
        for tunnel in (*tunnels, *declares):
            tunnel_de.setdefault((tunnel.bind, tunnel.local_port), tunnel)
        connus = llm_servers.load(get_config=self._llm_get_config)
        ajoutes = 0
        for adresse, port, empreinte in trouves:
            neuf = llm_servers.Server(
                handle="",
                label=self._llm_found_label(
                    alias_de.get((adresse, port), ""),
                    adresse,
                    port,
                    empreinte,
                ),
                host=adresse,
                port=port,
                software=empreinte.software,
                model=self._llm_default_model(empreinte),
                hosting=(
                    llm_disc.hosting_du_tunnel(tunnel_de[(adresse, port)])
                    if (adresse, port) in tunnel_de
                    else llm_caps.classify_hosting(adresse)
                ),
                secret_ref="",
            )
            neuf = replace(neuf, **(reglages or {}).get((adresse, port), {}))
            # La liste s'allonge pendant la boucle : un même serveur touché
            # deux fois dans ce balayage n'entre qu'une fois.
            if self._llm_already_known(connus, neuf) is None:
                connus.append(neuf)
                ajoutes += 1
        if ajoutes:
            llm_servers.save(
                llm_servers.assign_handles(connus),
                set_config=self._llm_set_config,
            )
        print(f"✅ {ajoutes} {t('kept')}")
        if ajoutes < len(trouves):
            print(f"   {len(trouves) - ajoutes} {t('already known')}")

    def _llm_nothing_found(self):
        """Les suites concrètes, pour qu'un balayage vide ne soit pas une
        impasse. Le repli distant en est une : il répond aujourd'hui.

        En prose, et sans crochets numérotés : la question « où chercher »
        revient juste après avec sa propre numérotation, et deux séries de
        numéros qui ne se correspondent pas font retaper le mauvais.
        """
        print(
            f"  {t('Look somewhere else')} · {t('Type an address')}"
            f" · {t('Carry on with the OpenAI API (key from the vault)')}"
        )
        astuce = t('A local server: "ollama serve" listens on 11434.')
        print(f"  💡 {astuce}")

    def _llm_server_card(self):
        """Ce que le serveur en usage annonce savoir faire.

        Une capacité qu'il n'annonce pas s'affiche comme inconnue, jamais
        comme absente : la plupart des serveurs n'annoncent rien, et confondre
        les deux ferait passer un silence pour un refus.
        """
        serveur = self._llm_current()
        if serveur is None:
            print(t("no server yet"))
            return
        print(f"  {serveur.label} — {serveur.host}:{serveur.port}")
        print(f"  {t(self._llm_hosting_key(serveur.hosting))}")
        empreinte = llm_fp.identify(
            llm_fp.collect(serveur.host, serveur.port, budget=2.0),
            port=serveur.port,
            host=serveur.host,
        )
        caps = llm_caps.read(empreinte, serveur.host, serveur.port)
        for nom in (
            "context_window",
            "parameters",
            "tool_calling",
            "vision",
            "json_output",
        ):
            valeur = getattr(caps, nom)
            marque = " (?)" if valeur is None else ""
            print(f"  {nom}: {valeur}{marque}")

    @staticmethod
    def _llm_hosting_key(hosting):
        """La clé i18n qui nomme une classe d'hébergement."""
        return {
            "loopback": "this machine",
            "lan": "local network",
            "global": "third party",
        }.get(hosting, "third party")

    # ------------------------------------------------------------------
    # Les modèles d'un serveur connu

    def _llm_models_label(self):
        """L'étiquette de l'entrée modèles, et ce qu'elle promet.

        Dire dès le menu qu'une famille n'offre rien évite d'ouvrir un écran
        pour n'y trouver qu'un refus. Sans serveur, l'étiquette le dit aussi :
        l'entrée reste choisissable et mène à la liste des serveurs.
        """
        from script.todo.assistant import models as llm_models

        serveur = self._llm_current()
        if serveur is None:
            glose = t("no server yet")
        elif not llm_models.gere(serveur.software):
            glose = t("nothing offered here")
        else:
            glose = self._llm_label(serveur)
        return f"{t('Models on a server')}  ({glose})"

    def _llm_models(self):
        """Poser ou retirer un modèle sur le serveur en usage.

        Sans serveur, l'entrée tombe dans la liste des serveurs plutôt que
        d'imprimer une erreur : une entrée de menu n'a jamais de raison
        d'être une impasse.
        """
        from script.todo.assistant import models as llm_models

        serveur = self._llm_current()
        if serveur is None:
            print(t("no server yet"))
            self._llm_servers()
            return
        table = llm_models.famille(serveur.software)
        if table is None or not (table.pose or table.retrait):
            raison = table.raison_pose if table else llm_models.REFUS_FAMILLE
            print(f"⛔ {t(raison)}")
            return
        jeton = self._llm_server_token(serveur)
        while True:
            print(f"  {serveur.label} — {self._llm_label(serveur)}")
            presents = llm_models.listing(serveur, jeton=jeton)
            self._llm_models_show(presents)
            choices = [
                {"section": t("Models")},
                {"prompt_description": t("Install a model")},
                {"prompt_description": t("Remove a model")},
            ]
            try:
                status = click.prompt(self.fill_help_info(choices))
            except (KeyboardInterrupt, click.exceptions.Abort):
                print()
                return
            print()
            if status == "0":
                return
            if status == "1":
                self._llm_model_pose(serveur, jeton)
            elif status == "2":
                self._llm_model_retrait(serveur, jeton, presents)
            else:
                print(t("Command not found !"))

    def _llm_models_show(self, presents):
        """Ce que le serveur porte déjà, choisi par LETTRE.

        Le menu qui suit numérote ses entrées ; une seconde liste numérotée
        juste avant invite à retaper un numéro de menu.
        """
        if not presents:
            print(f"  {t('No model on this server.')}")
            return
        marques = [
            f"{LETTRES[rang]}) {nom}"
            for rang, nom in enumerate(presents[: len(LETTRES)])
        ]
        print(f"  {self._llm_count(len(presents), 'model', 'models')} :")
        print(f"    {'  '.join(marques)}")

    def _llm_model_pose(self, serveur, jeton):
        """Poser un modèle, sa destination retapée d'abord.

        Une pose tire plusieurs gigaoctets sur une machine qui n'est pas
        toujours celle-ci, et un serveur classé tiers est tenu pour tel ici
        comme ailleurs : la confirmation est celle de tout premier envoi.
        """
        from script.todo.assistant import models as llm_models

        if not self._llm_confirm_third_party(serveur):
            return
        try:
            nom = click.prompt(t("Model name")).strip()
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        if not nom:
            print(t("Nothing to do."))
            return
        print(f"🔎 {t('Pulling — Ctrl+C interrupts')}", flush=True)
        issue = llm_models.pose(
            serveur,
            nom,
            jeton=jeton,
            sur_evenement=self._llm_models_printer,
        )
        self._llm_models_verdict(issue, serveur)

    def _llm_model_retrait(self, serveur, jeton, presents):
        """Retirer un modèle, son nom retapé en entier.

        Un retrait est irréversible chez le serveur, et les poids se
        retéléchargent par gigaoctets : recopier le nom oblige à regarder ce
        qu'on retire, là où « o » se tape par réflexe.
        """
        from script.todo.assistant import models as llm_models

        table = llm_models.famille(serveur.software)
        if table is not None and table.retrait is None:
            print(f"⛔ {t(table.raison_retrait)}")
            return
        if not presents:
            print(t("No model on this server."))
            return
        try:
            # La lettre DÉSIGNE, la frappe CONFIRME. Désigner seul suffirait à
            # perdre des gigaoctets sur une touche voisine ; retaper seul
            # ferait recopier un nom long depuis l'écran du dessus.
            choix = click.prompt(t("Remove a model")).strip()
            rang = self._llm_rang(choix, len(presents))
            if rang is None:
                print(t("Command not found !"))
                return
            vise = presents[rang]
            frappe = click.prompt(
                t("Type the model name in full to remove it:"),
                prompt_suffix=" ",
            ).strip()
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        if frappe != vise:
            print(t("Destination not retyped — nothing was sent."))
            return
        self._llm_models_verdict(
            llm_models.retrait(serveur, frappe, jeton=jeton), serveur
        )

    def _llm_models_verdict(self, issue, serveur):
        """Dire ce qu'a donné une pose ou un retrait, et périmer le cache.

        Les marques ✅/⚠️/⛔ du catalogue gpt se lisent dans un cache dont la
        clé porte le modèle : sans cette péremption, un modèle fraîchement
        posé garderait les verdicts de l'ancien.
        """
        detail = f" {issue.brut}" if issue.brut else ""
        if issue.note:
            detail += f" {t(issue.note)}"
        if issue.ok:
            print(f"✅ {t(issue.detail)}{detail}")
            state = self._llm_state()
            state["caps"] = None
            state["caps_cle"] = None
        else:
            print(f"⛔ {t(issue.detail)}{detail}")

    def _llm_models_printer(self, event):
        """Rendre un événement de pose. Le module n'imprime pas lui-même."""
        genre = event[0]
        if genre == "etat":
            print(f"  ✓ {event[1]}")
        elif genre == "octets":
            part = 100 * event[1] // max(event[2], 1)
            print(f"  ⏳ {part}%")
        elif genre == "fini":
            print(f"  ✅ {event[1]}")

    def _llm_server_token(self, serveur):
        """La clé de ce serveur, lue dans le coffre, ou une chaîne vide.

        `secret_ref` vaut « kdbx:<titre d'entrée> » : la clé elle-même n'est
        jamais dans la configuration. Elle reste en mémoire du processus et
        n'entre dans aucun argument — /proc expose la ligne de commande de
        chaque processus à tout compte de la machine.

        Un coffre absent ou fermé rend une chaîne vide plutôt que de lever :
        une famille qui accepte une clé sans l'exiger répond quand même.
        """
        reference = (serveur.secret_ref or "").strip()
        if not reference.startswith("kdbx:"):
            return ""
        titre = reference[len("kdbx:") :].strip()
        if not titre:
            return ""
        kp = self.kdbx_manager.get_kdbx()
        if not kp:
            return ""
        entree = kp.find_entries_by_title(titre, first=True)
        return getattr(entree, "password", "") or ""

    # ------------------------------------------------------------------
    # Copier cette configuration IA vers une autre installation

    def _llm_copier_config(self):
        """Copier la configuration IA d'ici vers un ERPLibre EXISTANT, sur
        cette machine ou sur un hôte de ~/.ssh/config.

        Rien ne s'écrit avant quatre refus possibles : la cible locale qui
        est cette installation même, la cible que la sonde identifie comme
        ce même répertoire de cette machine — un alias SSH qui revient ici
        —, une installation qui n'est pas PRÊTE — absente, inachevée, ou que
        la sonde n'a pas pu lire —, puis le chemin qui n'est pas retapé en
        entier. Ce qui part FUSIONNE avec ce que la cible porte déjà
        (`assistant/transfert.py`).

        L'identité d'ici ne se calcule que si la sonde en a rendu une
        complète : sans elle, rien ne se compare et rien ne se refuse.

        Poser un ERPLibre neuf est l'affaire de `Exécution › Déployer ›
        [1]` : cette entrée n'en pose aucun.

        Le ✅ final ne s'imprime que si CHAQUE article a été écrit ; un seul
        raté le remplace par une ligne ⚠, sous les lignes ⛔ qui disent
        lesquels.
        """
        from script.todo import erplibre_target

        cible = self._deploy_cible()
        if cible is None:
            return
        if not cible.alias and erplibre_target.meme_installation(cible.path, _RACINE):
            print(
                "⛔ "
                + t(
                    "This is the installation the configuration comes from"
                    " — nothing was written."
                )
            )
            return
        code, sortie, _ = self._cible_executer(
            cible, erplibre_target.sonde_shell(cible.path), delai=32
        )
        distante = erplibre_target.identite(sortie)
        if len(distante) == len(erplibre_target.IDENTITE) and (
            erplibre_target.meme_identite(
                distante, erplibre_target.identite_locale(_RACINE)
            )
        ):
            print(
                "⛔ "
                + t(
                    "This is this same installation, reached through another"
                    " name — nothing was written:"
                )
                + f" {cible.alias or cible.path}"
            )
            return
        etat = erplibre_target.lire_installation(code, sortie)
        if etat != erplibre_target.PRETE:
            refus = {
                erplibre_target.ABSENTE: t("No ERPLibre there — nothing was written:"),
                erplibre_target.INCOMPLETE: t(
                    "The ERPLibre there is not installed yet — finish its"
                    " install first:"
                ),
                erplibre_target.TROP_ANCIENNE: t(
                    "The ERPLibre there is too old to receive this configuration"
                    " (needs 1.8.0) — nothing was written:"
                ),
            }.get(etat, t("The probe said nothing — nothing was written:"))
            print(f"⛔ {refus} {cible.path}")
            return
        articles = self._llm_transfert_choix(cible)
        if not articles:
            if articles is not None:
                print(t("Nothing to do."))
            return
        try:
            frappe = click.prompt(
                t("Type the target path in full to write there:"),
                prompt_suffix=" ",
            ).strip()
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        if frappe != cible.path:
            print(t("Destination not retyped — nothing was sent."))
            return
        if self._llm_transfert_poser(cible, articles):
            print(f"✅ {erplibre_target.lieu(cible)}")
        else:
            print(
                f"⚠ {t('Copy incomplete — see the ⛔ lines above:')}"
                f" {erplibre_target.lieu(cible)}"
            )

    def _llm_transfert_choix(self, cible):
        """Ce qui partira vers l'installation désignée. None si l'on renonce.

        Rend une liste d'articles, vide quand l'utilisateur dit non.
        """
        articles = self._llm_transfert_articles(cible)
        choices = [
            {"section": t("Transfer")},
            {"prompt_description": t("Everything")},
            {"prompt_description": t("Choose…")},
        ]
        print(t("Which part of this AI configuration to copy?"))
        try:
            status = click.prompt(self.fill_help_info(choices))
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return None
        print()
        if status == "0":
            return []
        if status == "1":
            return [a for a in articles if not a["reserve"]]
        if status != "2":
            print(t("Command not found !"))
            return None
        return self._llm_transfert_granulaire(articles)

    def _llm_transfert_granulaire(self, articles):
        """Un numéro par article, plusieurs numéros à la fois.

        Les articles RÉSERVÉS ne sont jamais pris par « tout » : celui qui
        porte la liste des noms interdits déplace des noms de clients sur une
        autre machine, et ne part que nommé un par un.
        """
        etiquettes = []
        for rang, article in enumerate(articles, 1):
            garde = "  ⚠" if article["reserve"] else ""
            print(f"[{rang}] {article['label']}{garde}")
            if article["glose"]:
                print(f"      {article['glose']}")
            etiquettes.append(str(rang))
        try:
            reponse = click.prompt(t("Choose…"))
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return None
        # Un seul numéro qu'on ne sait pas lire annule toute la saisie :
        # l'écarter en gardant les autres, comme la confondre avec un « rien »,
        # ferait passer un doigt qui a glissé pour une décision, sans un mot.
        # Les séparateurs sont ceux de `_parse_index_selection`.
        if any(n not in etiquettes for n in reponse.replace(",", " ").split()):
            print(t("Command not found !"))
            return None
        pris = self._parse_index_selection(reponse, etiquettes)
        return [articles[int(n) - 1] for n in pris]

    def _llm_transfert_articles(self, cible):
        """Ce qui PEUT partir, un article par ligne de l'écran granulaire.

        Un serveur par ligne, et non une ligne pour la liste : la classe
        d'hébergement est par serveur et change de sens d'une machine à
        l'autre, et un seul oui/non forcerait à déplacer un tiers pour
        déplacer une boucle locale.

        Les commandes Claude Code ne se COPIENT pas : elles se posent depuis
        le checkout de la cible, sans le nom ni le courriel de l'opérateur
        d'ici. Une cible LOCALE ne les offre pas : `~/.claude` y est le
        compte de l'opérateur lui-même, qui a déjà les siennes.
        """
        connus = llm_servers.load(get_config=self._llm_get_config)
        articles = []
        for serveur in connus:
            glose = t(self._llm_hosting_key(serveur.hosting))
            if serveur.hosting == "loopback":
                boucle = t("points at the target's own loopback")
                glose = f"{glose} — {boucle}"
            articles.append(
                {
                    "genre": "serveur",
                    "label": f"{serveur.label} — {self._llm_label(serveur)}",
                    "glose": glose,
                    "reserve": False,
                    "valeur": serveur,
                }
            )
        if cible.alias:
            articles.append(
                {
                    "genre": "claude",
                    "label": t("The Claude Code commands"),
                    "glose": t("copied from the target checkout when absent there"),
                    "reserve": False,
                    "valeur": None,
                }
            )
        articles.append(
            {
                "genre": "noms",
                "label": t("The forbidden-names list"),
                "glose": t(
                    "carries client, database and host names; without it no"
                    " third-party send is allowed"
                ),
                "reserve": True,
                "valeur": None,
            }
        )
        return articles

    def _llm_transfert_poser(self, cible, articles):
        """Porter les articles retenus sur l'installation désignée, en
        fusionnant avec ce qu'elle porte déjà.

        La liste des serveurs part par l'ENTRÉE STANDARD et jamais par la
        ligne de commande : elle porte des adresses, et une ligne de commande
        se lit dans un journal comme dans la table des processus. L'écran
        n'annonce que des comptes et des noms de gabarits.

        Le fichier privé n'est JAMAIS recopié en bloc : il porte aussi le mot
        de passe du coffre et les profils VPN. La charge se bâtit clé par clé,
        et la fusion s'écrit par `set_config_value` de là-bas.

        Rend vrai quand chaque article retenu a été écrit.
        """
        from script.todo.assistant import transfert as llm_transfert

        reussi = True
        serveurs = [a["valeur"] for a in articles if a["genre"] == "serveur"]
        if serveurs:
            charge = llm_transfert.payload_serveurs(serveurs)
            bloc = llm_transfert.bloc_fusion_serveurs(
                cible.path, list(llm_servers.CONFIG_KEYS)
            )
            code, sortie, erreur = self._cible_executer(cible, bloc, json.dumps(charge))
            if code == 0 and llm_transfert.jeton_vu(sortie, llm_transfert.FUSION_OK):
                comptes = llm_transfert.lire_comptes(sortie)
                print(
                    f"  ✅ {t('Servers added:')}"
                    f" {comptes.get(llm_transfert.AJOUTES, 0)}"
                    f" · {t('already there, kept:')}"
                    f" {comptes.get(llm_transfert.DEJA, 0)}"
                )
            else:
                reussi = False
                print(
                    f"  ⛔ {t('Servers not written:')}"
                    f" {self._llm_transfert_raison(erreur)}"
                )
        if any(a["genre"] == "claude" for a in articles):
            reussi = self._llm_transfert_claude(cible) and reussi
        if any(a["genre"] == "noms" for a in articles):
            reussi = self._llm_transfert_noms(cible) and reussi
        return reussi

    def _llm_transfert_raison(self, erreur):
        """La raison d'un bloc raté, telle que l'écran la montre.

        La dernière ligne de l'erreur, qui porte l'exception d'une trace
        Python ; le jeton de forme du programme de fusion devient une phrase
        traduite. Sans aucune erreur écrite, une phrase le dit plutôt qu'une
        ligne vide. Une adresse IP y est masquée : celle de l'hôte qu'un ssh
        raté n'a pas joint arrive sur cette ligne, qui ne doit porter que la
        cause ; le lieu de la cible, lui, s'écrit comme l'opérateur l'a tapé
        sur les lignes ✅ et ⚠.
        """
        from script.todo.assistant import transfert as llm_transfert

        raison = llm_transfert.derniere_ligne(erreur)
        if raison == llm_transfert.FORME:
            return t(
                "the target's private configuration is not in the expected"
                " form — nothing was written"
            )
        if not raison:
            return t("no error output")
        return llm_transfert.masquer_adresses(raison, t("<address>"))

    def _llm_transfert_claude(self, cible):
        """Poser les commandes Claude Code absentes du compte de la cible.

        Une ligne par gabarit : posé, gardé parce que présent, ou absent du
        checkout de la cible — un checkout plus ancien n'a pas tous les
        gabarits d'ici. Un `/commit` posé dit en plus s'il a reçu l'identité
        git de la cible ou gardé celle de l'exemple. Rend faux quand le bloc
        sort en non nul, c'est-à-dire quand une copie a réellement raté ; un
        gabarit absent n'en est pas une.
        """
        from script.todo.assistant import transfert as llm_transfert

        bloc = llm_transfert.bloc_commandes_claude(
            cible.path, self._QEMU_AIDEV_CLAUDE_CMDS
        )
        code, sortie, erreur = self._cible_executer(cible, bloc)
        print(f"  {t('The Claude Code commands')}")
        for nom in llm_transfert.lire_noms(sortie, llm_transfert.POSE):
            print(f"    ✅ /{nom}")
        for nom in llm_transfert.lire_noms(sortie, llm_transfert.IDENTITE):
            print(f"    ✅ /{nom} — {t('git identity of the target account')}")
        for nom in llm_transfert.lire_noms(sortie, llm_transfert.SANS_IDENTITE):
            avis = t("no git identity on the target, example identity kept")
            print(f"    ⚠ /{nom} — {avis}")
        for nom in llm_transfert.lire_noms(sortie, llm_transfert.GARDE):
            print(f"    = /{nom} — {t('already there, kept')}")
        for nom in llm_transfert.lire_noms(sortie, llm_transfert.ABSENT):
            print(f"    ⚠ /{nom} — {t('missing from the target checkout')}")
        if code != 0:
            print(f"    ⛔ {self._llm_transfert_raison(erreur)}")
            return False
        return True

    def _llm_transfert_noms(self, cible):
        """Ajouter la liste des noms interdits d'ici à celle de la cible.

        C'est le seul article qui déplace des noms de clients sur une autre
        machine. Il ne part que nommé, jamais par « tout », et son absence
        là-bas REFUSE tout envoi vers un tiers — ce qui est un défaut de
        configuration et non une panne. La liste de la cible est gardée :
        ce qui arrive s'y AJOUTE.

        Rend vrai quand l'union a été écrite. Une liste absente ICI est un
        raté : l'article a été demandé, et rien n'est parti.
        """
        from script.lib_identifiant import NOMS_INTERDITS
        from script.todo.assistant import transfert as llm_transfert

        try:
            with open(NOMS_INTERDITS, encoding="utf-8") as fh:
                contenu = fh.read()
        except OSError:
            print(f"  ⛔ {t('The forbidden-names list')} — {t('Not found')}")
            return False
        code, sortie, erreur = self._cible_executer(
            cible, llm_transfert.bloc_noms_union(cible.path), contenu
        )
        if code == 0 and llm_transfert.jeton_vu(sortie, llm_transfert.NOMS_OK):
            ajoutes = llm_transfert.lire_comptes(sortie).get(
                llm_transfert.NOMS_AJOUTES, 0
            )
            print(
                f"  ✅ {t('The forbidden-names list')} — {t('names added:')} {ajoutes}"
            )
            return True
        print(
            f"  ⛔ {t('The forbidden-names list')} —"
            f" {self._llm_transfert_raison(erreur)}"
        )
        return False

    # ------------------------------------------------------------------
    # Les sessions Claude Code de la machine

    def prompt_claude_sessions(self):
        """Voir les sessions locales, en interroger une, ou la reprendre.

        Sous « Assistant › IA » et non sous le sous-menu LLM : une session est
        processus adressé par identifiant, un serveur est un hôte adressé par
        port. Les mêler dans une seule liste numérotée ferait partager cinq
        numéros à deux modèles mentaux, alors que toutes les entrées Claude
        vivent déjà ici.
        """
        # L'emoji vit dans la valeur traduite, jamais dans le code : le
        # mettre aux deux endroits en imprime deux.
        print(t("Claude Code - local sessions"))
        while True:
            flotte = self._claude_flotte()
            vivantes = sum(1 for session in flotte if session.live)
            compte = (
                f"{len(flotte)} · {vivantes} {t('live')}"
                if flotte
                else t("No session on this machine.")
            )
            detaches = self._claude_compte_detaches(flotte)
            choices = [
                {"prompt_description": (f"{t('List local sessions')}  ({compte})")},
                {"prompt_description": t("Ask a question to a session")},
                {"prompt_description": t("Resume a session in a new terminal")},
                {"section": t("Background")},
                {
                    "prompt_description": (
                        f"{t('Attach a background agent')}  ({detaches})"
                    )
                },
                {"prompt_description": t("Read a background agent's output")},
                {
                    "prompt_description": t(
                        "Stop, restart or delete a background agent…"
                    )
                },
                {"section": t("Inspect")},
                {"prompt_description": t("Context and environment of a session")},
            ]
            try:
                status = click.prompt(self.fill_help_info(choices))
            except (KeyboardInterrupt, click.exceptions.Abort):
                print()
                return
            print()
            if status == "0":
                return
            elif status == "1":
                self._claude_lister(flotte)
            elif status == "2":
                self._claude_questionner(flotte)
            elif status == "3":
                self._claude_reprendre(flotte)
            elif status == "4":
                self._claude_attacher()
            elif status == "5":
                self._claude_journal()
            elif status == "6":
                self._claude_gerer()
            elif status == "7":
                self._claude_contexte(flotte)
            else:
                print(t("Command not found !"))

    # ------------------------------------------------------------------
    def _agents_mcp_compte(self):
        """Ce que l'entrée annonce SANS toucher au réseau.

        Le compte des serveurs déclarés localement, ou la mention qu'il faut
        interroger. `claude mcp list` contrôle la santé de chaque serveur en
        réseau : l'appeler pour afficher une entrée de menu ferait attendre à
        chaque passage.
        """
        from script.todo.assistant.agents import mcp

        declares = mcp.declares(depot=self._agents_racine())
        return (
            self._llm_count(len(declares), "declared", "declared")
            if declares
            else t("to be queried")
        )

    def _agents_mcp(self):
        """Les serveurs MCP : les déclarations d'ici, et l'interrogation.

        Les deux populations sont séparées à l'écran parce qu'elles ne se
        connaissent pas de la même façon. Une déclaration locale se lit dans
        un fichier ; un connecteur de compte n'existe dans aucun fichier et
        ne se sait qu'en demandant.
        """
        from script.todo.assistant.agents import mcp

        while True:
            declares = mcp.declares(depot=self._agents_racine())
            print(f"{t('Locally declared MCP servers')} :")
            if declares:
                for serveur in declares:
                    cible = serveur.cible or "—"
                    print(
                        f"  {serveur.origine:<14} {serveur.nom:<20}"
                        f" {serveur.transport:<6} {cible}"
                    )
            else:
                print(f"  {t('no server declared here')}")
            print(f"  {t('Account connectors live in no file here.')}")
            choices = [
                {"prompt_description": t("Query the servers (network)")},
                {"prompt_description": t("Detail one server (network)")},
            ]
            try:
                status = click.prompt(self.fill_help_info(choices))
            except (KeyboardInterrupt, click.exceptions.Abort):
                print()
                return
            print()
            if status == "0":
                return
            if status == "1":
                self._agents_mcp_lancer(mcp.argv_lister())
            elif status == "2":
                self._agents_mcp_detail()
            else:
                print(t("Command not found !"))

    def _agents_mcp_detail(self):
        """Détailler un serveur nommé. Lecture seule."""
        from script.todo.assistant.agents import mcp

        try:
            nom = click.prompt(t("Server name")).strip()
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        if not nom:
            return
        try:
            argv = mcp.argv_detail(nom)
        except ValueError as souci:
            print(f"{MARQUE['no']} {souci}")
            return
        self._agents_mcp_lancer(argv)

    def _agents_mcp_lancer(self, argv):
        """Lancer une commande de lecture, en disant qu'elle attend le réseau."""
        print(f"  {t('Checking over the network…')}", flush=True)
        self.execute.exec_command_live(" ".join(argv), source_erplibre=False)

    @staticmethod
    def _agents_volume():
        """Le volume total, pour l'entrée du menu. Vide si rien n'est là."""
        from script.todo.assistant.agents import disque

        total = sum(p.octets for p in disque.mesurer())
        return disque.octets_lisibles(total) if total else t("nothing")

    def _agents_disque(self):
        """Ce que Claude Code occupe, et ce qui se retire sans regret.

        L'écran descend d'un cran sous le total : l'historique se range par
        session, et une session porte un plus gros fichier capturé. « 10 Go »
        n'est pas une information sur laquelle agir ; « 10 Go dont 10 Go en un
        seul fichier » dit que quelque chose d'énorme est entré par accident.

        Une session VIVANTE n'est jamais proposée. Elle écrit encore, et
        retirer son historique sous elle laisserait une session qui croit
        pouvoir restaurer ce qui n'existe plus.

        Un listage qui n'a PAS répondu ferme la garde de la même façon, et
        l'écran le dit autrement : « non demandé » et non « vivante ». Les
        deux protègent également, mais la seconde est une mesure et la
        première une absence de mesure, et confondre les deux envoie chercher
        des sessions à fermer qui n'existent pas.
        """
        from script.todo.assistant.agents import disque

        while True:
            postes = disque.mesurer()
            # La question est POSÉE, elle n'est pas devinée. Se fier à la
            # présence du binaire sur le PATH laissait la garde tomber en
            # ouvert dès que le listage échouait autrement : compte
            # déconnecté, version qui ignore la sous-commande, délai dépassé,
            # sortie qui n'est pas du JSON. `live()` rend None dans tous ces
            # cas, et `historiques` ne propose alors rien.
            vivantes = self._claude_vivantes()
            # La garde tombe fermée quand le listage n'a pas répondu, et
            # l'écran doit dire POURQUOI. Marquer chaque session « vivante,
            # non proposée » affirmerait un fait qu'on n'a pas mesuré, et
            # enverrait chercher des sessions à fermer qui n'existent pas.
            repondu = vivantes is not None
            histoires = disque.historiques(vivantes=vivantes)
            print(f"{t('What Claude Code occupies')} :")
            for poste in postes:
                if not poste.present:
                    continue
                print(
                    f"  {disque.octets_lisibles(poste.octets):>10}"
                    f"  {self._llm_count(poste.fichiers, 'file', 'files'):>16}"
                    f"  {poste.nom}"
                )
            print(f"\n{t('File history, per session')} :")
            for histoire in histoires:
                if not repondu:
                    marque = MARQUE["unknown"]
                    detail = t("not asked: the listing did not answer")
                elif histoire.vivante:
                    marque, detail = MARQUE["no"], t("alive, not offered")
                else:
                    marque, detail = MARQUE["ok"], t("removable")
                print(
                    f"  {marque} {disque.octets_lisibles(histoire.octets):>10}"
                    f"  {t('largest')} {disque.octets_lisibles(histoire.plus_gros)}"
                    f"  {histoire.session[:8]}  ({detail})"
                )
            retirables = [h for h in histoires if h.retirable]
            if not retirables:
                print(f"  {MARQUE['unknown']} {t('Nothing can be removed:')}")
                print(
                    f"     {t('every session with a history is alive.')}"
                    if repondu
                    else f"     {t('the listing did not answer, so nothing is offered.')}"
                )
            choices = [{"prompt_description": t("Remove one session's file history")}]
            try:
                status = click.prompt(self.fill_help_info(choices))
            except (KeyboardInterrupt, click.exceptions.Abort):
                print()
                return
            print()
            if status == "0":
                return
            if status != "1":
                print(t("Command not found !"))
                continue
            if not retirables:
                print(f"{MARQUE['unknown']} {t('Nothing can be removed:')}")
                continue
            self._agents_retirer_historique(retirables)

    def _agents_retirer_historique(self, retirables):
        """Retirer l'historique d'UNE session, son identifiant retapé.

        Rien ne reconstitue un historique : c'est ce qui permet de restaurer
        une version antérieure d'un fichier de cette session. Le préfixe
        affiché ne suffit donc pas, comme pour la suppression d'un agent.
        """
        import shutil

        from script.todo.assistant.agents import disque

        for histoire in retirables:
            print(
                f"  {disque.octets_lisibles(histoire.octets):>10}  {histoire.session}"
            )
        print(f"{MARQUE['no']} {t('This loses the ability to restore a file')}")
        print(f"   {t('to an earlier version within that session.')}")
        try:
            frappe = click.prompt(
                t("Type the session identifier in full to delete it:"),
                prompt_suffix=" ",
                default="",
                show_default=False,
            ).strip()
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        choisie = [h for h in retirables if h.session == frappe]
        if not choisie:
            print(t("Nothing has been sent."))
            return
        try:
            chemin = disque.chemin_historique(choisie[0].session)
            shutil.rmtree(chemin)
        except (OSError, ValueError) as souci:
            print(f"{MARQUE['no']} {souci}")
            return
        print(
            f"{MARQUE['ok']} {disque.octets_lisibles(choisie[0].octets)} {t('freed')}"
        )

    def _agents_hooks_etat(self):
        """« global », « dépôt », « les deux », « illisible » ou « aucun ».

        Les deux endroits sont nommés parce qu'ils ne se remplacent pas : le
        global mesure toute la machine, celui du dépôt mesure ce dépôt pour
        tout clone. Un utilisateur qui pose le global et voit ses appels
        manquer doit pouvoir apprendre que le dépôt en portait un autre.

        Un fichier de réglages qu'on n'a pas su relire n'est pas un fichier
        sans hooks. Le confondre avec « aucun posé » invite à en poser un
        par-dessus, et deux blocs de hooks écrivent chaque événement deux
        fois. L'écran de pose le distinguait déjà ; le libellé du menu, qui
        est ce qu'on lit d'abord, non.

        Un endroit posé dans une forme antérieure, ou dont un fichier nommé
        est introuvable, porte la même marque : son compte est vrai, et rien
        ne s'enregistre, ou Claude Code est bloqué.
        """
        from script.todo.assistant.agents import pose

        racine = self._agents_racine()
        etat = pose.etat(racine_depot=racine)
        a_voir = pose.anciennes_formes(racine_depot=racine) or pose.introuvables(
            racine_depot=racine
        )
        poses = [nom for nom, (_, actifs) in etat.items() if actifs]
        inconnus = [nom for nom, (_, actifs) in etat.items() if actifs is None]
        if len(poses) == 2:
            libelle = t("both")
        elif poses:
            libelle = t("global") if poses[0] == pose.GLOBAL else t("repository")
        elif inconnus:
            return t("unreadable settings")
        else:
            return t("none installed")
        # Un endroit posé, l'autre illisible ou à réparer : le libellé est
        # vrai et incomplet, et la marque est ce qui le dit.
        return f"{libelle} {MARQUE['unknown']}" if inconnus or a_voir else libelle

    @staticmethod
    def _agents_racine():
        """La racine du dépôt, pour le fichier de réglages qu'il porte."""
        return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

    def _agents_hooks(self):
        """Poser ou retirer les hooks, et dire ce que chaque endroit porte.

        Rien n'est écrit sans que l'écran ait d'abord montré les deux états :
        poser à l'aveugle sur une machine où le dépôt en porte déjà ferait
        écrire deux fois chaque événement, par deux processus.

        Un endroit dont nos entrées n'ont pas la forme sûre est signalé avec
        le choix qui le répare : reposer au même endroit réécrit nos entrées,
        puisque la fusion les remplace au lieu de les doubler.

        Un fichier que nos entrées nomment et qui est introuvable l'est aussi :
        sous la forme sûre, rien ne s'enregistre plus, sans autre signe. Le
        global se répare en reposant, qui écrit les chemins de CE checkout,
        affichés pour qu'on ne les pose pas depuis un checkout voué à
        disparaître ; au dépôt, reposer n'y changerait rien, et la consigne
        dit quoi installer.
        """
        from script.todo.assistant.agents import journal, pose

        reparer = {pose.GLOBAL: "1", pose.DEPOT: "2"}
        while True:
            etat = pose.etat(racine_depot=self._agents_racine())
            anciennes = pose.anciennes_formes(racine_depot=self._agents_racine())
            manquants = pose.introuvables(racine_depot=self._agents_racine())
            print(f"{t('Where the telemetry hooks are installed')} :")
            for endroit in (pose.GLOBAL, pose.DEPOT):
                chemin, actifs = etat[endroit]
                if actifs is None:
                    # Un fichier illisible n'est pas un fichier sans hooks :
                    # l'annoncer « aucun posé » inviterait à poser par-dessus.
                    print(
                        f"  {MARQUE['unknown']} {chemin}"
                        f"  ({t('unreadable, nothing will be written')})"
                    )
                    continue
                marque = MARQUE["ok"] if actifs else MARQUE["no"]
                if actifs and (endroit in anciennes or endroit in manquants):
                    # Posé, mais rien ne s'enregistre ou Claude Code bloque :
                    # le ✅ dirait le contraire des lignes qui suivent.
                    marque = MARQUE["unknown"]
                compte = (
                    f"{len(actifs)}/{len(journal.EVENEMENTS)}"
                    if actifs
                    else t("none installed")
                )
                print(f"  {marque} {chemin}  ({compte})")
                if endroit in anciennes:
                    # La forme antérieure sort en 2 quand son script manque,
                    # ce qui bloque chaque appel d'outil des sessions.
                    consigne = t(
                        "Older hook form: it blocks Claude Code if its script"
                        " goes missing. Rewrite it with"
                    )
                    print(f"    {MARQUE['unknown']} {consigne} [{reparer[endroit]}]")
                for absent in manquants.get(endroit, ()):
                    # Seul le script manquant fait sortir la forme antérieure
                    # en 2 ; un interpréteur introuvable sort en 127.
                    if endroit in anciennes and pose.SIGNATURE in absent:
                        texte = t(
                            "older form with its script missing: Claude Code"
                            " refuses every tool call and prompt now:"
                        )
                        marque = MARQUE["no"]
                    else:
                        texte = t("names a missing file, nothing is recorded:")
                        marque = MARQUE["unknown"]
                    print(f"    {marque} {texte} {absent}")
                if endroit in manquants and endroit not in anciennes:
                    if endroit == pose.GLOBAL:
                        print(
                            f"    {MARQUE['unknown']}"
                            f" {t('Rewrite the hooks with')} [{reparer[endroit]}],"
                            f" {t('which writes the paths of this checkout:')}"
                            f" {self._agents_racine()}"
                        )
                    else:
                        consigne = t(
                            "The repository's hooks name python3 from the PATH"
                            " and their script from this checkout: install what"
                            " is missing, or remove those hooks from Assistant ›"
                            " IA › Telemetry hooks."
                        )
                        print(f"    {MARQUE['unknown']} {consigne}")
            print(
                f"  {t('The log lives under')} {journal.RACINE},"
                f" {journal.RETENTION_JOURS} {t('days')}"
            )
            choices = [
                {"prompt_description": t("Install into ~/.claude (this machine)")},
                {"prompt_description": t("Install into the repository (every clone)")},
                {"prompt_description": t("Remove from ~/.claude")},
                {"prompt_description": t("Remove from the repository")},
            ]
            try:
                status = click.prompt(self.fill_help_info(choices))
            except (KeyboardInterrupt, click.exceptions.Abort):
                print()
                return
            print()
            if status == "0":
                return
            geste = {
                "1": (pose.poser, pose.GLOBAL),
                "2": (pose.poser, pose.DEPOT),
                "3": (pose.retirer, pose.GLOBAL),
                "4": (pose.retirer, pose.DEPOT),
            }.get(status)
            if geste is None:
                print(t("Command not found !"))
                continue
            faire, endroit = geste
            try:
                chemin = faire(endroit, racine_depot=self._agents_racine())
            except OSError as souci:
                print(f"{MARQUE['no']} {souci}")
                continue
            print(f"{MARQUE['ok']} {chemin}")
            if endroit == pose.DEPOT:
                print(f"{MARQUE['unknown']} {t('That file is tracked by git.')}")

    def _agents_telemetrie(self):
        """L'écran vivant de la télémétrie des agents.

        Textual n'est pas une dépendance dure du CLI : `ensure` répond à sa
        place à la question « est-il là, et sinon veut-on l'installer ».
        """
        from script.todo import textual_setup

        if not textual_setup.ensure():
            return
        from script.todo.assistant.agents import tui

        # L'écran rend une commande quand il sort pour la laisser passer :
        # « claude attach » prend le terminal et ne peut pas le partager avec
        # une application qui le tient déjà.
        commande = tui.run_tui()
        if commande:
            self._ouvrir_plein_ecran(commande)

    @staticmethod
    def _claude_transcription(session):
        """Le fichier de transcription d'une session, ou la chaîne vide.

        Trouvé par l'identifiant et non par le nom de répertoire de projet :
        celui-ci encode le chemin de travail en tirets, et la transformation
        ne s'inverse pas.
        """
        import glob

        motif = os.path.expanduser(f"~/.claude/projects/*/{session.session_id}.jsonl")
        trouves = glob.glob(motif)
        return trouves[0] if trouves else ""

    def _claude_contexte(self, flotte):
        """Ce qu'une session porte : son contexte, puis son environnement.

        Les deux blocs disent leur DISPONIBILITÉ avant leur contenu. Trois
        causes produisent le même vide et n'appellent pas le même geste : la
        version du CLI n'écrit pas l'enregistrement, le processus appartient à
        un autre compte, le processus est mort. Un zéro partout transformerait
        l'inconnu en « il n'y a rien », ce qui est le message le plus trompeur
        d'un écran de diagnostic.
        """
        from script.todo.assistant.agents import contexte as ctx
        from script.todo.assistant.agents import environnement as env

        session = self._claude_choisir(flotte)
        if session is None:
            return
        from script.todo.assistant import claude_sessions as cs

        vue = cs.displayable(session)
        print(f"\n{vue['id']} · {vue['dir']} · {vue['branch']}")

        chemin = self._claude_transcription(session)
        if not chemin:
            print(f"{MARQUE['unknown']} {t('No transcript for this session.')}")
        else:
            self._claude_contexte_bloc(ctx.lire(chemin), ctx)

        # `live` et non `pid` : une session reprenable garde le pid du
        # processus qui l'a écrite, et un pid se réemploie. Lire
        # /proc/<pid>/environ sur une session éteinte montre l'environnement
        # d'un AUTRE processus, sous le nom de celle-ci.
        liste = env.variables(session.pid) if session.live else None
        self._claude_environ_bloc(session, liste, env)
        if liste:
            self._claude_devoiler(session, liste, env)

    def _claude_devoiler(self, session, liste, env):
        """Démasquer UNE variable, nommée et sur demande.

        C'est la soupape de la liste blanche, qui masque par construction
        toute variable neuve et utile. Une à la fois, et jamais le bloc : un
        écran qui démasque tout d'un coup rend copiable ce que le noyau
        réservait au propriétaire du processus.

        Les SECRETS n'y entrent pas. Le paquet tient deux paliers, et ils ne
        disent pas la même chose : « masqué » veut dire « ce nom n'est pas
        déclaré », et se lève à la demande ; « secret » veut dire « la
        longueur même est un renseignement », et ne se lève pas. Les
        confondre laisse taper le nom d'une clé d'API pour la voir en clair,
        ce qui rend inutile tout le reste du module.
        """
        masquees = [v.nom for v in liste if not v.visible and not v.secret]
        if not masquees:
            return
        try:
            nom = click.prompt(
                t("Unmask one variable (empty to skip):"),
                prompt_suffix=" ",
                default="",
                show_default=False,
            ).strip()
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        if not nom:
            return
        if nom in {v.nom for v in liste if v.secret}:
            # Le dire plutôt que de répondre « aucune de ce nom » : la
            # variable EXISTE, et c'est le refus qui est l'information.
            print(f"{MARQUE['no']} {t('A secret is never unmasked here.')}")
            return
        if nom not in masquees:
            print(f"{MARQUE['unknown']} {t('No masked variable by that name.')}")
            return
        valeur = env.devoile(session.pid, nom)
        if valeur is None:
            print(f"{MARQUE['no']} {t('unreadable: the process is gone')}")
            return
        print(f"   {nom} = {valeur}")

    @staticmethod
    def _claude_contexte_bloc(contexte, ctx):
        """Le bloc « contexte » : ce que la session a chargé."""
        print(f"\n {t('CONTEXT')}")
        if contexte.modele:
            print(
                f"   {t('model'):<14} {contexte.modele}"
                f"  {contexte.modele_id}"
                f"  {t('knowledge cutoff')} {contexte.coupure}"
            )
        else:
            print(f"   {t('model'):<14} {t('not carried by this CLI version')}")
        if contexte.plateforme:
            git = t("git repository") if contexte.depot_git else ""
            print(
                f"   {t('machine'):<14} {contexte.plateforme} · {contexte.shell} {git}"
            )
        if contexte.skills >= 0:
            print(f"   {t('skills'):<14} {contexte.skills}")
        if contexte.annonces_permissions:
            print(
                f"   {t('permissions'):<14}"
                f" {contexte.annonces_permissions} {t('announcements')}"
                f" · {t('latest')} {contexte.derniere_permission}"
            )
        fichiers = ctx.instructions_affichables(contexte)
        if fichiers:
            print(f"   {t('instructions'):<14} {len(contexte.instructions)}")
            for chem, origine, octets in fichiers:
                print(f"       {origine:<12} {chem:<50} {octets}")
        else:
            print(f"   {t('instructions'):<14} {t('not carried by this CLI version')}")
        for nom, code, duree in contexte.hooks:
            detail = f" · {code} · {duree} ms" if code else ""
            print(f"   {t('hook'):<14} {nom}{detail}")

    @staticmethod
    def _claude_environ_bloc(session, liste, env):
        """Le bloc « environnement » : les noms, et ce qu'on montre des valeurs.

        Une valeur ne s'affiche que si son nom est déclaré et que sa valeur a
        la forme attendue. Le reste montre sa FORME — le noyau réserve déjà ce
        fichier au propriétaire du processus, et un écran qui recopie une
        valeur en clair casse cette frontière pour de bon.
        """
        print(f"\n {t('ENVIRONMENT')}")
        if liste is None:
            print(f"   {MARQUE['no']} {t('unreadable: the process is gone')}")
            return
        print(
            f"   /proc/{session.pid}/environ · {env.resume(liste)}"
            f"  ({t('total · in clear · masked · secret')})"
        )
        for variable in liste:
            marque = "🔒" if variable.secret else ("  " if variable.visible else "· ")
            print(f"   {marque} {variable.nom:<28} {variable.forme}")
        absentes = env.familles_absentes(liste)
        if absentes:
            print(
                f"   {MARQUE['unknown']} {t('No')} "
                + ", ".join(f"{f}*" for f in absentes)
            )
            print(f"      {t('The process carries the login shell environment,')}")
            print(f"      {t('frozen at exec; Claude Code sets its own in children.')}")

    # ------------------------------------------------------------------
    # Les agents d'arrière-plan

    @staticmethod
    def _claude_detaches(flotte):
        """Les agents détachés VIVANTS, dans l'ordre de la flotte.

        Un agent détaché se pilote par `attach`, `logs`, `stop`, `respawn` et
        `rm` ; un terminal se reprend par `--resume` et se questionne par une
        copie branchée. Les mélanger ferait proposer `stop` sur la fenêtre où
        l'on travaille.

        La vivacité est exigée en plus du genre, et c'est ce qui sépare deux
        choses que la flotte réunit : le registre annonce ce qui TOURNE, et un
        balayage des transcriptions annonce ce qui se REPREND. Une session
        dormante n'a ni genre ni processus — la compter comme un agent
        d'arrière-plan afficherait un agent là où il n'y a qu'un fichier.

        Un agent d'arrière-plan déjà SORTI n'est donc pas ici non plus. Il
        existe — `rm` sait encore nettoyer son arbre de travail — mais il
        faut `claude agents --all` pour le voir, et la flotte ne le demande
        pas encore.
        """
        from script.todo.assistant.harness import claude as adaptateur

        return [s for s in flotte if s.live and adaptateur.est_arriere_plan(s)]

    def _claude_compte_detaches(self, flotte):
        """« 2 » ou « aucun » — ce que l'entrée affiche avant qu'on y entre."""
        detaches = self._claude_detaches(flotte)
        return str(len(detaches)) if detaches else t("no background agent")

    def _claude_choisir_detache(self):
        """L'agent détaché désigné par un rang, ou `None`.

        Aucun détaché n'est une réponse et non une panne : la liste des
        sessions montre alors ce qui tourne, et l'écran le dit plutôt que
        d'ouvrir un choix vide.
        """
        detaches = self._claude_detaches(self._claude_flotte())
        if not detaches:
            print(f"{MARQUE['unknown']} {t('no background agent')}")
            return None
        return self._claude_choisir(detaches)

    def _claude_lancer_action(self, sous_commande, session):
        """Lancer UNE des cinq sous-commandes, avec la confirmation qu'elle
        mérite.

        Trois niveaux, et l'écart entre les deux derniers est tout : `respawn`
        coupe le travail en cours et se demande, `rm` supprime la session ET
        son arbre de travail et se fait retaper. Une frappe sur « o » se donne
        par réflexe ; recopier un identifiant oblige à regarder ce qu'on
        détruit.
        """
        from script.todo.assistant.harness import claude as adaptateur

        exigence = adaptateur.confirmation_exigee(sous_commande)
        if exigence == "oui" and not self._claude_dit_oui(session):
            return
        if exigence == "id" and not self._claude_retape_id(session):
            return
        argv = adaptateur.argv_action(sous_commande, session.poignee)
        # La ligne passe par un shell : chaque mot est cité, l'identifiant
        # venant tel quel du listage de l'outil.
        self.execute.exec_command_live(
            " ".join(shlex.quote(m) for m in argv), source_erplibre=False
        )

    def _claude_dit_oui(self, session):
        """Une confirmation simple, pour ce qui coupe sans détruire."""
        from script.todo.assistant import claude_sessions as cs

        vue = cs.displayable(session)
        print(f"{MARQUE['unknown']} {t('The work in progress is cut.')}")
        try:
            reponse = click.prompt(
                f"{vue['id']} — {t('Restart it? (y/N)')}",
                prompt_suffix=" ",
                default="",
                show_default=False,
            ).strip()
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return False
        return self._is_yes(reponse)

    def _claude_retape_id(self, session):
        """L'identifiant retapé en entier avant une suppression.

        `claude rm` supprime la session ET son arbre de travail, et rien ne la
        récupère. Le préfixe affiché ne suffit donc pas : c'est l'identifiant
        complet qui se recopie.
        """
        print(f"{MARQUE['no']} {t('This deletes the session and its worktree.')}")
        print(f"   {session.session_id}")
        try:
            frappe = click.prompt(
                t("Type the session identifier in full to delete it:"),
                prompt_suffix=" ",
                default="",
                show_default=False,
            ).strip()
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return False
        # Un identifiant VIDE rendrait la comparaison vraie sur une frappe
        # d'Entrée : la garde la plus forte du paquet s'ouvrirait sur rien.
        if not session.session_id or frappe != session.session_id:
            print(t("Nothing has been sent."))
            return False
        return True

    def _ouvrir_plein_ecran(self, commande):
        """Lancer une commande qui EXIGE un terminal, ou la faire copier.

        Le lanceur ordinaire passe par un tube et lit la sortie : un programme
        plein écran n'y trouve pas le terminal qu'il réclame, et l'utilisateur
        perd l'écran sans obtenir la session. Sans fenêtre possible, la
        commande est donc IMPRIMÉE plutôt que lancée là où elle ne survivrait
        pas.
        """
        if not getattr(self.execute, "cmd_source_default", ""):
            print(t("No terminal can be opened here. Paste this command:"))
            print(f"  {commande}")
            return
        self.execute.exec_command_live(commande, source_erplibre=False, new_window=True)

    def _claude_attacher(self):
        """Ouvrir un agent détaché dans une fenêtre à lui.

        Comme la reprise d'une session : c'est un programme plein écran, et le
        tube du lanceur ordinaire ne fournit pas le terminal qu'il exige. Sans
        fenêtre possible, la commande est IMPRIMÉE plutôt que lancée là où
        elle ne survivrait pas.
        """
        import shlex

        from script.todo.assistant.harness import claude as adaptateur

        session = self._claude_choisir_detache()
        if session is None:
            return
        argv = adaptateur.argv_action(adaptateur.ATTACHER, session.poignee)
        self._ouvrir_plein_ecran(" ".join(shlex.quote(m) for m in argv))

    def _claude_journal(self):
        """Imprimer la sortie récente d'un agent détaché. Elle ne fait que lire."""
        from script.todo.assistant.harness import claude as adaptateur

        session = self._claude_choisir_detache()
        if session is None:
            return
        self._claude_lancer_action(adaptateur.JOURNAL, session)

    def _claude_gerer(self):
        """Arrêter, relancer ou supprimer — trois dommages, trois questions."""
        from script.todo.assistant.harness import claude as adaptateur

        session = self._claude_choisir_detache()
        if session is None:
            return
        choices = [
            {"prompt_description": t("Stop it, keeping its conversation")},
            {"prompt_description": t("Restart it on the current binary")},
            {"prompt_description": t("Delete it, and its worktree")},
        ]
        from script.todo.assistant import claude_sessions as cs

        vue = cs.displayable(session)
        print(f"{vue['id']} · {vue['dir']}")
        try:
            status = click.prompt(self.fill_help_info(choices))
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        print()
        sous = {
            "1": adaptateur.ARRETER,
            "2": adaptateur.RELANCER,
            "3": adaptateur.SUPPRIMER,
        }.get(status)
        if status == "0":
            return
        if sous is None:
            print(t("Command not found !"))
            return
        self._claude_lancer_action(sous, session)

    @staticmethod
    def _claude_vivantes():
        """Les identifiants des sessions qui TOURNENT, ou None.

        None veut dire « le listage n'a pas répondu », ce qui n'est pas
        « aucune session ne tourne ». Seul l'appelant qui protège un geste
        destructeur a besoin de la différence, et c'est pour lui qu'elle
        remonte jusqu'ici.
        """
        from script.todo.assistant import claude_sessions as cs

        try:
            trouvees = cs.live()
        except Exception:
            return None
        if trouvees is None:
            return None
        return {s.session_id for s in trouvees if s.live}

    def _claude_flotte(self):
        """La flotte, relue à chaque tour du menu.

        Relue et non gardée : une session démarre ou s'arrête dans un autre
        terminal pendant qu'on regarde la liste, et une liste périmée
        proposerait d'écrire dans un processus qui n'est plus là.
        """
        from script.todo.assistant import claude_sessions as cs

        return cs.fleet()

    def _claude_lister(self, flotte):
        """Afficher la flotte, sans rien lire d'une transcription.

        Ce qui paraît vient du registre, que tout compte de la machine peut
        déjà lire. Le titre d'une session, lui, vit dans la transcription, et
        celle-ci est sous un répertoire que le système ferme à son
        propriétaire : cette frontière n'est pas à rouvrir pour décorer une
        liste.
        """
        from script.todo.assistant import claude_sessions as cs

        if not flotte:
            print(t("No session on this machine."))
            return
        for rang, session in enumerate(flotte, 1):
            vue = cs.displayable(session)
            if vue["live"]:
                etat = (
                    f"{vue['kind']} · {t(vue['status'] or 'idle')}"
                    f" · {t('held by pid %s') % vue['pid']}"
                )
            else:
                etat = t("resumable, not running")
            print(f"  [{rang}] {vue['id']}  {etat}")
            print(
                f"        {vue['dir']}"
                f"{'  ' + vue['branch'] if vue['branch'] else ''}"
                f"{'  ' + vue['version'] if vue['version'] else ''}"
            )

    def _claude_choisir(self, flotte):
        """La session désignée par un rang, ou `None`."""
        if not flotte:
            print(t("No session on this machine."))
            return None
        self._claude_lister(flotte)
        try:
            reponse = click.prompt(t("Choice")).strip()
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return None
        if not reponse.isdigit():
            return None
        rang = int(reponse) - 1
        return flotte[rang] if 0 <= rang < len(flotte) else None

    def _llm_courses_label(self):
        """Ce qui tourne et ce qui attend d'être lu, avant qu'on entre."""
        from script.todo.assistant.agents import fond as llm_fond

        vues = llm_fond.courses()
        if not vues:
            return t("none")
        tournent = sum(1 for un in vues if un.etat == llm_fond.EN_COURS)
        finis = sum(1 for un in vues if un.etat == llm_fond.FINI)
        parts = []
        if tournent:
            parts.append(t("%s running") % tournent)
        if finis:
            parts.append(self._llm_count(finis, "returned", "returned-plural"))
        return ", ".join(parts) or t("none")

    def _llm_specialistes_label(self):
        """Combien d'agents sont déclarés, et combien peuvent écrire.

        Le second compte figure DANS l'étiquette du menu : ce qui écrit se
        dit avant qu'on entre, pas seulement une fois dedans.
        """
        from script.todo.assistant.agents import specialistes as llm_specs

        connus = llm_specs.catalogue()
        combien = self._llm_count(len(connus), "agent", "agents")
        ecrivains = sum(1 for un in connus if self._llm_outils_qui_ecrivent(un.outils))
        if not ecrivains:
            return combien
        return f"{combien}, {t('%s can write') % ecrivains}"

    def _llm_specialistes(self):
        """Les agents spécialisés du dépôt, et ce qu'on leur confie.

        Les OUTILS de chaque agent paraissent à côté de son rôle, et une
        seconde fois avant l'envoi : plusieurs déclarent `Write` et `Edit`,
        donc l'appel peut écrire dans l'arbre de travail. Le dire une fois
        dans une liste qu'on parcourt ne suffit pas — on choisit un agent
        pour ce qu'il fait, pas pour ce qu'il peut.
        """
        import shutil

        from script.todo.assistant.agents import specialistes as llm_specs

        connus = llm_specs.catalogue()
        if not connus:
            print(t("No specialised agent is declared here."))
            return
        if not shutil.which("claude"):
            print(t("claude is not on the PATH."))
            return
        choices = []
        for un in connus:
            choices.append({"prompt_description": self._llm_ligne_specialiste(un)})
        print(f"\n{t('Specialised agents')}")
        try:
            status = click.prompt(self.fill_help_info(choices))
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        print()
        rang = self._llm_ligne_choisie(status, len(connus))
        if rang is None:
            return
        self._llm_specialiste_agir(connus[rang - 1])

    @staticmethod
    def _llm_ligne_specialiste(un):
        """Un agent, en une ligne : ce qu'il fait, et ce qu'il peut."""
        from script.todo.assistant.agents import specialistes as llm_specs

        parts = [un.cle, llm_specs.role(un.description)]
        if un.outils:
            parts.append("(" + ", ".join(un.outils) + ")")
        if un.origine and un.origine != "dépôt":
            parts.append(un.origine)
        return " · ".join(part for part in parts if part)

    def _llm_specialiste_agir(self, un):
        """Ce que l'agent peut, puis la question.

        Les outils se disent une SECONDE fois ici, après la liste : on
        choisit un agent pour ce qu'il fait, et c'est au moment de lancer
        qu'on regarde ce qu'il peut.
        """
        ecrit = self._llm_outils_qui_ecrivent(un.outils)
        print(f"\n🧑‍🔧 {un.cle} · {un.modele or t('default model')}")
        print(f"  {t('tools')}: {', '.join(un.outils) or t('read-only')}")
        if ecrit:
            print(f"  ⚠ {t('May write here: %s') % ', '.join(ecrit)}")
        choices = [
            {"prompt_description": t("Ask a question")},
            {"prompt_description": t("Run it in the background")},
        ]
        try:
            status = click.prompt(self.fill_help_info(choices))
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        print()
        rang = self._llm_ligne_choisie(status, 2)
        if rang == 1:
            self._llm_specialiste_question(un)
        elif rang == 2:
            self._llm_specialiste_fond(un)

    def _llm_specialiste_fond(self, un):
        """Détache l'agent, et dit où sa réponse arrivera.

        Rien ne s'affiche à la fin : le menu ne tient plus le processus. La
        liste des courses est le seul endroit où le résultat revient, et
        c'est elle qu'on nomme AVANT de lancer.
        """
        import uuid

        from script.todo.assistant import backends as llm_backends
        from script.todo.assistant.agents import fond as llm_fond
        from script.todo.assistant.context import repo_root as llm_racine

        try:
            question = click.prompt(t("Write your question "))
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        depot = str(llm_racine())
        argv = llm_backends.claude_argv(
            session_id=None,
            cwd=depot,
            fork=False,
            agent=un.cle,
            outils=un.outils,
        )
        jour = llm_fond.maintenant()[:10]
        cle = f"{jour}-{uuid.uuid4().hex[:8]}"
        course = llm_fond.lancer(
            cle, un.cle, question, argv, cwd=depot, outils=un.outils
        )
        if course is None:
            print(f"⚠ {t('Could not start it:')}")
            return
        print(f"  → {t('Running in the background')} ({course.cle})")
        print(f"  {t('Its answer lands in')} : {t('Background agents')}")

    def _llm_courses(self):
        """Les agents détachés : ce qui tourne, ce qui est revenu.

        Un agent PERDU est parti sans rendre d'enveloppe : la machine a
        redémarré, le processus a été tué, le binaire a refusé. Le dire
        ainsi vaut mieux que de le laisser « en cours » pour toujours.
        """
        from script.todo.assistant.agents import fond as llm_fond

        vues = llm_fond.courses()
        if not vues:
            print(t("No background agent has been started."))
            return
        choices = [{"prompt_description": self._llm_ligne_course(vue)} for vue in vues]
        print(f"\n{t('Background agents')}")
        try:
            status = click.prompt(self.fill_help_info(choices))
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        print()
        rang = self._llm_ligne_choisie(status, len(vues))
        if rang is None:
            return
        vue = vues[rang - 1]
        print(f"\n🧑‍🔧 {vue.agent} · {vue.etat}")
        if vue.resultat:
            print(vue.resultat)
        if vue.cout is not None:
            print(f"── {vue.cout} USD ──")

    @staticmethod
    def _llm_ligne_course(vue):
        """Une course, en une ligne de liste."""
        quand = (vue.debut or "")[:16].replace("T", " ")
        parts = [quand, vue.agent, vue.etat]
        if vue.cout is not None:
            parts.append(f"{vue.cout} USD")
        return " · ".join(part for part in parts if part)

    @staticmethod
    def _llm_outils_qui_ecrivent(outils):
        """Ceux des outils qui touchent la machine. Fonction PURE.

        La liste est FERMÉE et nommée ici : un outil inconnu ne compte pas
        comme inoffensif, il compte comme inconnu — et c'est pourquoi la
        ligne des outils s'affiche en entier à côté de celle-ci.
        """
        return tuple(un for un in outils if un in OUTILS_QUI_ECRIVENT)

    def _llm_specialiste_question(self, un):
        """Une question à l'agent, la réponse au terminal."""
        from script.todo.assistant import backends as llm_backends
        from script.todo.assistant.context import repo_root as llm_racine

        try:
            question = click.prompt(t("Write your question "))
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        backend = llm_backends.ClaudeCliBackend(
            session_id=None,
            cwd=str(llm_racine()),
            fork=False,
            agent=un.cle,
            outils=un.outils,
        )
        try:
            texte, faits = backend.send([{"role": "user", "content": question}])
        except Exception as panne:  # noqa: BLE001
            print(f"⚠ {panne}")
            return
        print(texte)
        cout = faits.get("cost_usd") or faits.get("total_cost_usd")
        if cout:
            print(f"── {cout} USD ──")

    def _claude_questionner(self, flotte):
        """Poser UNE question à une session, sans ouvrir de terminal.

        Deux garde-fous, et le second vient d'une mesure. L'invite part sur
        l'entrée standard : la ligne de commande d'un processus est lisible
        par tout compte de la machine, et une question porte du contexte.

        Et l'outil ne REFUSE pas de reprendre une session qu'un terminal
        tient : son garde-fou écarte délibérément les détenteurs interactifs.
        Deux écritures simultanées scindent alors la transcription, et une
        branche est perdue de la continuation. Une copie est donc branchée par
        défaut, et écrire dans la session tenue exige de retaper le pid du
        détenteur — recopier un nombre oblige à regarder ce qu'on fait.
        """
        import shutil

        from script.todo.assistant import backends as llm_backends
        from script.todo.assistant import claude_sessions as cs

        if not shutil.which("claude"):
            print(t("claude is not on the PATH."))
            return
        session = self._claude_choisir(flotte)
        if session is None:
            return
        fork = True
        detenteur = cs.held_by(session)
        if detenteur:
            avis = t("This session is open elsewhere. A branch would be lost.")
            print(f"⚠ {avis}")
            print(f"  [1] {t('Branch a copy (recommended)')}")
            print(f"  [2] {t('Write into the held session')}")
            try:
                choix = click.prompt(t("Choice")).strip()
            except (KeyboardInterrupt, click.exceptions.Abort):
                print()
                return
            if choix == "2":
                try:
                    frappe = click.prompt(
                        t("Type the pid of the holder to write into it:"),
                        prompt_suffix=" ",
                    ).strip()
                except (KeyboardInterrupt, click.exceptions.Abort):
                    print()
                    return
                if frappe != detenteur:
                    print(t("Nothing has been sent."))
                    return
                fork = False
            elif choix != "1":
                return
        try:
            question = click.prompt(t("Write your question "))
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        print(f"  {t('read-only: Read, Glob, Grep')}")
        backend = llm_backends.ClaudeCliBackend(
            session_id=session.session_id, cwd=session.cwd, fork=fork
        )
        try:
            texte, faits = backend.send([{"role": "user", "content": question}])
        except Exception as panne:
            print(f"⚠ {panne}")
            return
        print(texte)
        cout = faits.get("cost_usd") or faits.get("total_cost_usd")
        if cout:
            print(f"── {cout} USD ──")

    def _claude_reprendre(self, flotte):
        """Reprendre une session dans sa propre fenêtre.

        Une session interactive est un programme plein écran : elle a besoin
        d'un vrai terminal, que le tube du lanceur ordinaire ne fournit pas.
        Sans fenêtre possible — ni gnome-terminal, ni son équivalent — la
        commande est IMPRIMÉE plutôt que lancée sur un tube où elle ne
        survivrait pas.
        """
        import shlex
        import shutil

        chemin = shutil.which("claude")
        if not chemin:
            print(t("claude is not on the PATH."))
            return
        session = self._claude_choisir(flotte)
        if session is None:
            return
        commande = f"{shlex.quote(chemin)} --resume {shlex.quote(session.session_id)}"
        if not getattr(self.execute, "cmd_source_default", ""):
            print(t("No terminal can be opened here. Paste this command:"))
            print(f"  cd {shlex.quote(session.cwd)} && {commande}")
            return
        self.execute.exec_command_live(
            f"cd {shlex.quote(session.cwd)} && {commande}",
            source_erplibre=False,
            new_window=True,
        )

    # ------------------------------------------------------------------
    # Le catalogue d'outils gpt

    def _llm_gpts(self):
        """Le catalogue, chargé une fois par session, avec ses problèmes.

        Chargé une seule fois parce que la liste des fichiers ne change pas
        pendant qu'on parle, et qu'un rechargement à chaque affichage relirait
        le disque pour rien.
        """
        state = self._llm_state()
        if state.get("gpts") is None:
            from script.todo.assistant import gpt as llm_gpt

            state["gpts"], state["gpt_problemes"] = llm_gpt.load_all()
        return state["gpts"], state["gpt_problemes"]

    def _llm_gpt_label(self):
        """L'étiquette de l'entrée du catalogue, avec ses comptes.

        Le nombre de compatibles se dit dès le menu : ouvrir un catalogue pour
        y découvrir que rien ne convient est une visite perdue.
        """
        gpts, problemes = self._llm_gpts()
        if not gpts:
            fatals = [souci for souci in problemes if souci.fatal]
            if fatals:
                return f"{t('gpt tools')}  ({len(fatals)} ⚠)"
            return f"{t('gpt tools')}  ({t('no gpt tool yet')})"
        compatibles = sum(
            1 for _, verdict, _ in self._llm_apparier(gpts) if verdict == "ok"
        )
        return f"{t('gpt tools')}  ({len(gpts)}, {compatibles} {t('compatible')})"

    def _llm_apparier(self, gpts):
        """[(gpt, verdict, raison)] — chaque outil confronté au serveur.

        Les capacités sont lues UNE fois par session et par serveur : chaque
        lecture coûte une requête au serveur, et la réponse ne change pas
        entre deux affichages du même catalogue.
        """
        from script.todo.assistant import capabilities as caps_mod

        serveur = self._llm_current() or REPLI_OPENAI
        state = self._llm_state()
        cle = (serveur.host, serveur.port, serveur.model)
        if state.get("caps_cle") != cle:
            from script.todo.assistant import fingerprint as fp_mod

            empreinte = fp_mod.identify(
                fp_mod.collect(serveur.host, serveur.port, budget=2.0),
                port=serveur.port,
                host=serveur.host,
            )
            state["caps"] = caps_mod.read(empreinte, serveur.host, serveur.port)
            state["caps_cle"] = cle
        caps = state["caps"]
        hosting = serveur.hosting
        return [
            (outil,) + caps_mod.match(outil.requires, caps, hosting) for outil in gpts
        ]

    def _llm_gpt_catalogue(self):
        """Choisir un outil, par lettre.

        Une lettre plutôt qu'un numéro : le menu qui précède numérote ses
        entrées, et une seconde liste numérotée juste après fait retaper un
        numéro de menu. Un chiffre reste accepté comme rang, parce que le
        doigt vient d'en taper un.

        Un outil ⛔ imprime sa raison et re-demande : il n'est jamais avalé en
        silence, et jamais lancé.
        """
        gpts, problemes = self._llm_gpts()
        fatals = [souci for souci in problemes if souci.fatal]
        if not gpts:
            for souci in fatals:
                self._llm_dire_probleme(souci)
            if not fatals:
                print(t("no gpt tool yet"))
            return
        while True:
            appariement = self._llm_apparier(gpts)
            serveur = self._llm_current() or REPLI_OPENAI
            print(f"{t('Which gpt tool?')}    {self._llm_label(serveur)}")
            for rang, (outil, verdict, raison) in enumerate(appariement):
                marque = MARQUE.get(verdict, "")
                # Le nom sur sa ligne, la description en dessous : un nom de
                # gpt est une phrase, et les deux bout à bout dépassent la
                # largeur d'un terminal — une entrée qui s'enroule se lit
                # moins bien que deux lignes assumées.
                print(f"  [{LETTRES[rang]}] {marque} {t(outil.name)}")
                print(f"        {t(outil.description)[:LARGEUR]}")
            print(f"  {retour(t('Back'))}")
            if any(v != "ok" for _, v, _ in appariement):
                print(
                    f"      ⚠️ {t('a requirement could not be checked')}"
                    f" · ⛔ {t('a requirement is contradicted')}"
                )
            if fatals:
                print(
                    f"      ⚠ {len(fatals)} {t('unreadable gpt files')}"
                    f" — [?] {t('details')}"
                )
            try:
                reponse = click.prompt(t("Choice")).strip().lower()
            except (KeyboardInterrupt, click.exceptions.Abort):
                print()
                return
            if reponse in ("0", ""):
                return
            # « ? » et non une lettre : les rangs sont eux-mêmes des
            # lettres, et « d » désignait donc à la fois la quatrième entrée
            # et ce détail-ci. La branche étant testée avant le rang, le
            # quatrième outil devenait injoignable dès qu'un fichier gpt était
            # illisible — l'écran n'affichant aucun chiffre pour le rattraper.
            if reponse == "?" and fatals:
                for souci in problemes:
                    self._llm_dire_probleme(souci)
                continue
            rang = self._llm_rang(reponse, len(appariement))
            if rang is None:
                print(t("Command not found !"))
                continue
            outil, verdict, raison = appariement[rang]
            if verdict == "no":
                print(f"  ⛔ {self._llm_raison(outil, raison)}")
                continue
            self._llm_state()["gpt"] = outil
            print(f"✅ {t(outil.name)}")
            self._llm_conversation()
            return

    @staticmethod
    def _llm_rang(reponse, combien):
        """Le rang désigné par une lettre ou par un chiffre, sinon `None`."""
        if len(reponse) == 1 and reponse in LETTRES:
            rang = LETTRES.index(reponse)
            return rang if rang < combien else None
        if reponse.isdigit():
            rang = int(reponse) - 1
            return rang if 0 <= rang < combien else None
        return None

    def _llm_raison(self, outil, raison):
        """La raison d'un refus, ses trous remplis.

        Les clés portent des `%s` que seul l'appelant peut remplir : lui seul
        tient à la fois l'exigence déclarée et ce que le serveur annonce.
        """
        modele = t(raison)
        if "%s" not in modele:
            return modele
        caps = self._llm_state().get("caps")
        serveur = self._llm_current() or REPLI_OPENAI
        for champ in ("context_window", "parameters"):
            if champ in raison:
                return modele % (
                    outil.requires.get(champ),
                    getattr(caps, champ, None),
                )
        return modele % (t(self._llm_hosting_key(serveur.hosting)),)

    @staticmethod
    def _llm_dire_probleme(souci):
        """Un problème de chargement, traduit, avec son détail brut."""
        nom = f"{souci.stem} : " if souci.stem else ""
        detail = f" {souci.detail}" if souci.detail else ""
        print(f"  ⚠ {nom}{t(souci.key)}{detail}")

    # ------------------------------------------------------------------
    # La porte du contexte déclaré

    def _llm_demander_entrees(self, outil):
        """Les entrées déclarées, demandées une par une. `None` si l'on sort.

        Une valeur saisie n'est PAS validée ici : elle est substituée dans la
        commande, et c'est le contrôle du contexte qui la voit ensuite, avec
        la liste d'autorisation et le refus des métacaractères. Valider deux
        fois inviterait à valider différemment.
        """
        valeurs = {}
        for entree in outil.inputs:
            nom = entree.get("name")
            defaut = entree.get("default") or ""
            invite = f"{nom}" + (f" [{defaut}]" if defaut else "")
            try:
                donnee = click.prompt(invite, default=defaut).strip()
            except (KeyboardInterrupt, click.exceptions.Abort):
                print()
                return None
            if not donnee and entree.get("required"):
                print(t("Nothing has been sent."))
                return None
            valeurs[nom] = donnee
        return valeurs

    def _llm_context_gate(self, outil, serveur):
        """Assembler le contexte déclaré, le montrer, et demander.

        Rend le texte à joindre, ou `None` quand rien ne doit partir.

        La confirmation vaut pour la session et pour ce couple (outil,
        serveur) : la re-demander à chaque tour ferait cliquer sans lire, ce
        qui est le contraire de ce qu'une porte sert à obtenir. Un tiers est
        la seule exception — là, il n'y a pas de rattrapage.
        """
        from script import lib_identifiant
        from script.todo.assistant import context as ctx

        sources = outil.context or {}
        if not sources.get("files") and not sources.get("commands"):
            return ""
        entrees = self._llm_demander_entrees(outil)
        if entrees is None:
            return None
        termes = lib_identifiant.termes_interdits()
        texte, trouvailles = ctx.assemble(
            files=sources.get("files") or (),
            commands=sources.get("commands") or (),
            inputs=entrees,
            termes=termes,
        )
        verdict, cle = ctx.gate(
            trouvailles, serveur.hosting, names_checkable=bool(termes)
        )
        if verdict == ctx.BLOQUER:
            print(f"⛔ {t(cle)}")
            return None
        state = self._llm_state()
        sceau = (outil.stem, serveur.host, serveur.port)
        if verdict == ctx.OK and sceau in state["contextes"]:
            return texte
        if not self._llm_montrer_contexte(texte, trouvailles, cle):
            return None
        state["contextes"].add(sceau)
        return texte

    def _llm_montrer_contexte(self, texte, trouvailles, cle):
        """Montrer ce qui va partir, et demander. Vrai si l'on continue.

        Ce que la porte montre est ce qui décide : la taille, la tête, la
        queue, et chaque trouvaille nommée par sa source. Un aperçu qu'on ne
        peut pas relire ne vaut pas mieux qu'aucun aperçu.
        """
        lignes = texte.splitlines()
        print(f"── {t('What is about to be sent')} ──")
        print(f"   {len(texte)} {t('characters')}, {len(lignes)} {t('lines')}")
        for ligne in lignes[:6]:
            print(f"   {ligne[:100]}")
        if len(lignes) > 12:
            print(f"   … {len(lignes) - 12} …")
        for ligne in lignes[-6:] if len(lignes) > 12 else []:
            print(f"   {ligne[:100]}")
        if trouvailles:
            print(f"   ⚠ {len(trouvailles)} {t(cle)}")
            for trouvaille in trouvailles[:8]:
                print(
                    f"     {trouvaille['source']} · {trouvaille['motif']}"
                    f" · {trouvaille['extrait']}"
                )
        print(f"   {t('What the filter checks')}")
        try:
            reponse = click.prompt(f"[c] {t('continue')} · [0] {t('cancel')}")
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return False
        if reponse.strip().lower() != "c":
            print(t("Nothing has been sent."))
            return False
        return True

    # ------------------------------------------------------------------
    # La conversation

    def _llm_openai_key(self):
        """La clé du coffre, ou une chaîne vide quand il n'en porte aucune.

        La clé reste en mémoire du processus : /proc expose la ligne de
        commande de chaque processus à tout compte de la machine, et aucun
        caviardage n'atteint argv. Le filtre du dépôt masque « API_KEY » et
        « Bearer » dans une trace, ce qui est le dernier rempart et non le
        premier.
        """
        kp = self.kdbx_manager.get_kdbx()
        if not kp:
            return ""
        titre = self.config_file.get_config_value(["kdbx_config", "openai", "kdbx_key"])
        entree = kp.find_entries_by_title(titre, first=True)
        return getattr(entree, "password", "") or ""

    def _llm_confirm_third_party(self, serveur):
        """Retaper la destination avant le premier envoi vers un tiers.

        Une frappe sur « o » se donne par réflexe ; recopier l'adresse oblige
        à regarder où part le texte. La confirmation vaut pour la session et
        pour cette destination seulement.
        """
        if serveur.hosting != "global":
            return True
        state = self._llm_state()
        if serveur.host in state["confirmes"]:
            return True
        avis = t("This destination is a third party. Retype it to confirm:")
        print(f"⚠ {avis}")
        try:
            frappe = click.prompt(serveur.host).strip()
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return False
        if frappe != serveur.host:
            print(t("Destination not retyped — nothing was sent."))
            return False
        state["confirmes"].add(serveur.host)
        return True

    def _llm_serveur_du_dossier(self, vu):
        """Le serveur d'un dossier ou d'une séance, retrouvé parmi les connus.
        `None` sinon.

        `vu` est un `sessions.Dossier` ou un `sessions.Resume` : les deux
        portent l'hôte, le port et le modèle de leur en-tête. C'est le
        COUPLE hôte-port qui désigne la machine, le modèle se posant par
        dessus. Un serveur retiré depuis laisse le dossier sans défaut, et
        la conversation s'ouvre sur celui du menu — mieux que de refuser
        d'ouvrir pour une adresse qui n'existe plus.
        """
        if vu is None or not vu.hote or not vu.port:
            return None
        connus = llm_servers.load(get_config=self._llm_get_config)
        for connu in connus:
            if connu.host == vu.hote and connu.port == vu.port:
                return replace(connu, model=vu.modele or connu.model)
        return None

    def _llm_ligne_dossier(self, vu):
        """Un dossier, en une ligne de liste."""
        combien = self._llm_count(vu.seances, "session", "sessions")
        parts = [f"📁 {vu.nom}", combien, vu.modele or vu.logiciel]
        if vu.outil:
            parts.append(vu.outil)
        return " · ".join(part for part in parts if part)

    def _llm_dossier(self, nom):
        """Les séances d'un dossier, et de quoi en ouvrir une neuve.

        Le serveur du dossier prime sur celui du menu pour une conversation
        NEUVE : c'est ce qui rend un dossier utile, puisqu'un fil de travail
        garde son modèle sans qu'on le rechoisisse à chaque fois. Une reprise
        suit le serveur de SA séance, que `_llm_conversation` lit dans son
        en-tête. Rien ne change le serveur du menu avant qu'une conversation
        s'ouvre : revenir par 0 le laisse tel qu'il était.
        """
        from script.todo.assistant import sessions as llm_seances

        vus = llm_seances.dossiers()
        vu = next((un for un in vus if un.nom == nom), None)
        du_dossier = self._llm_serveur_du_dossier(vu)
        gardees = llm_seances.lister(combien=REPRISES_MAX, dossier=nom)
        choices = [{"prompt_description": t("New conversation here")}]
        if gardees:
            choices.append({"section": t("Resume")})
            for garde in gardees:
                choices.append({"prompt_description": self._llm_ligne_seance(garde)})
        print(f"\n📁 {nom}")
        try:
            status = click.prompt(self.fill_help_info(choices))
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        print()
        rang = self._llm_ligne_choisie(status, 1 + len(gardees))
        if rang is None:
            return
        if rang == 1:
            self._llm_conversation(dossier=nom, serveur=du_dossier)
        else:
            self._llm_conversation(reprise=gardees[rang - 2].chemin)

    @staticmethod
    def _llm_ligne_choisie(status, combien):
        """Le numéro d'une ligne choisie, ou None pour « rien ».

        Rend None sur le retour comme sur une entrée qui ne désigne aucune
        ligne : l'appelant n'a qu'un cas à traiter, et aucune frappe ne
        tombe dans une branche qu'elle ne visait pas.

        La LECTURE reste chez l'appelant, et ce n'est pas un oubli : la
        cartographie des menus reconnaît un menu à son appel de
        `fill_help_info`, et le remonter ici ferait passer cette aide pour
        un menu de plus, sans fil d'Ariane et sans étiquette.
        """
        if status == "0":
            return None
        try:
            rang = int(status)
        except ValueError:
            print(t("Command not found !"))
            return None
        if not 1 <= rang <= combien:
            print(t("Command not found !"))
            return None
        return rang

    def _llm_reprendre(self):
        """Les dossiers, les séances isolées, ou une conversation neuve.

        Le choix passe AVANT la conversation parce qu'une question posée à un
        modèle en appelle une autre : reprendre un fil est le cas courant, en
        ouvrir un sans rapport avec aucun autre l'exception.

        Les séances RANGÉES ne paraissent pas ici : elles s'atteignent par
        leur dossier, et les lister deux fois ferait douter qu'il s'agisse
        des mêmes. Sans dossier ni séance, la conversation s'ouvre
        directement — une liste d'une seule entrée demande une frappe pour
        ne rien apprendre.
        """
        from script.todo.assistant import sessions as llm_seances

        rangees = llm_seances.dossiers()
        isolees = llm_seances.lister(combien=REPRISES_MAX, dossier="")
        if not rangees and not isolees:
            self._llm_conversation()
            return
        choices = [{"prompt_description": t("Start a new conversation")}]
        if rangees:
            choices.append({"section": t("Folders")})
            for vu in rangees:
                choices.append({"prompt_description": self._llm_ligne_dossier(vu)})
        if isolees:
            choices.append({"section": t("Resume")})
            for garde in isolees:
                choices.append({"prompt_description": self._llm_ligne_seance(garde)})
        combien = 1 + len(rangees) + len(isolees)
        try:
            status = click.prompt(self.fill_help_info(choices))
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        print()
        rang = self._llm_ligne_choisie(status, combien)
        if rang is None:
            return
        if rang == 1:
            self._llm_conversation()
        elif rang <= 1 + len(rangees):
            self._llm_dossier(rangees[rang - 2].nom)
        else:
            depart = rang - 2 - len(rangees)
            self._llm_conversation(reprise=isolees[depart].chemin)

    @staticmethod
    def _llm_ligne_seance(vue):
        """Une séance, en une ligne de liste.

        La date situe, le modèle explique ce qui a répondu, et le TITRE —
        la première question — est ce qui fait reconnaître la séance : deux
        conversations du même après-midi sur le même modèle ne se
        distinguent pas autrement.
        """
        quand = (vue.debut or "")[:16].replace("T", " ")
        combien = AssistantMenuMixin._llm_count(vue.tours, "turn", "turns")
        parts = [quand, vue.modele or vue.logiciel or "?", combien]
        if vue.outil:
            parts.append(vue.outil)
        ligne = " · ".join(part for part in parts if part)
        return f"{ligne} — {vue.titre}" if vue.titre else ligne

    def _llm_ask_ui(self):
        """Écran plein ou tours en ligne, demandé une fois puis mémorisé.

        Le choix se pose ICI plutôt qu'à l'entrée du menu : il dépend de ce
        qu'on vient faire — copier une réponse depuis le terminal appelle les
        tours en ligne, suivre une longue génération appelle l'écran.

        Rend None quand Ctrl+C ou Ctrl+D coupe la question : l'appelant
        rend alors la main au menu, sans ouvrir ni l'un ni l'autre.
        """
        from script.todo import todo_prefs

        choisi = todo_prefs.get("chat_ui")
        if choisi in ("tui", "cli"):
            return choisi
        print(f"\n{t('Interface:')}")
        print(f"  [1] {t('TUI form')}")
        print(f"  [2] {t('Classic questions (line by line)')} *")
        print(f"  {t('(change the default in TODO > Configuration)')}")
        try:
            reponse = input(t("Choice (1-2, default 2): ")).strip()
        except (KeyboardInterrupt, click.exceptions.Abort, EOFError):
            print()
            return None
        return "tui" if reponse == "1" else "cli"

    def _llm_conversation_tui(self, conversation, invite, *, nouvelle=None):
        """La conversation en plein écran. Rend vrai si l'écran a bien tenu.

        Faux quand la bibliothèque manque ou que le terminal ne peut pas
        l'héberger : l'appelant enchaîne alors sur les tours en ligne, qui
        n'ont aucun prérequis.

        `nouvelle()` ouvre une séance neuve quand l'écran vide l'historique.
        L'archiviste lit le fichier de séance À CHAQUE tour, et non une fois
        pour toutes : après `/new`, les tours vont au fichier neuf.
        """
        from script.todo import textual_setup
        from script.todo.assistant import chat as llm_chat

        if not textual_setup.ensure():
            return False
        try:
            from script.todo.chat_form import run_chat
        except ImportError:
            return False
        from script.todo.assistant import sessions as llm_seances

        run_chat(
            conversation,
            invite,
            on_save=lambda: self._llm_save(conversation),
            archiver=lambda tour: llm_seances.noter(
                self._llm_state().get("seance_fichier"), tour
            ),
            on_new=nouvelle,
            ranger=self._llm_ranger,
            aide=[(nom, t(llm_chat.COMMANDS[nom])) for nom in COMMANDES_PHASE_1],
        )
        return True

    def _llm_conversation(self, reprise=None, dossier="", serveur=None):
        """La boucle de conversation.

        `reprise` est le chemin d'une séance gardée : ses tours repartent
        dans l'historique, et la suite s'ajoute AU MÊME fichier. Rouvrir sur
        un fichier neuf couperait la conversation en deux au milieu. Une
        reprise repart contre le serveur et le modèle de SA séance quand le
        registre le connaît encore, et non contre celui du menu.

        `dossier` range la séance neuve dès son ouverture. Une reprise garde
        le sien : il appartient à la séance, pas à la façon dont on y est
        entré.

        `serveur` impose le serveur de la conversation. Le serveur choisi
        ainsi — ou lu dans la séance reprise — ne devient celui du menu
        qu'une fois les confirmations passées, quand la conversation
        s'ouvre vraiment.

        `/new` et `/model` vident l'historique ET ouvrent une séance neuve,
        dans le même dossier : les tours d'avant restent dans leur fichier,
        et une reprise ne les rejoue pas avec ceux d'après.

        L'invite d'une ligne EST la ligne d'état : elle porte le serveur et le
        modèle, elle est réimprimée par la lecture à chaque tour, et elle ne
        peut donc pas défiler hors de l'écran. Le bloc d'en-tête, lui, ne
        s'imprime qu'une fois.
        """
        from script.todo.assistant import backends as llm_backends
        from script.todo.assistant import chat as llm_chat
        from script.todo.assistant import sessions as llm_seances

        self._llm_quiet_http()
        if serveur is None and reprise is not None:
            serveur = self._llm_serveur_du_dossier(llm_seances.resume(reprise))
        impose = serveur is not None
        if serveur is None:
            serveur = self._llm_current()
        cle = ""
        if serveur is None:
            serveur = REPLI_OPENAI
            cle = self._llm_openai_key()
            if not cle:
                print(t("The vault holds no OpenAI key: configure a server or a key."))
                return
            print(f"↑ {t('via api.openai.com (key from the vault)')}")
        elif serveur.secret_ref:
            cle = self._llm_server_key(serveur)
        if self._llm_runs_nothing(serveur):
            return
        if not self._llm_confirm_third_party(serveur):
            return
        print(t("Every turn is written under ~/.erplibre, and nowhere else."))
        print(t("Commands start with a slash. /? lists them."))
        outil = self._llm_state().get("gpt")
        systeme = ""
        if outil is not None:
            joint = self._llm_context_gate(outil, serveur)
            if joint is None:
                # La porte a refusé, ou l'utilisateur a annulé : rien ne part,
                # et la conversation ne s'ouvre pas avec un contexte amputé.
                return
            systeme = "\n\n".join(part for part in (outil.system, joint) if part)
        serveur = self._llm_resolve_model(serveur)
        etat = self._llm_state()
        etat["mesures"] = []
        if reprise is None:
            self._llm_seance_neuve(serveur, outil, dossier)
        else:
            # La reprise garde l'identifiant du fichier : les tours qui
            # suivent appartiennent à la même séance, dans le journal des
            # mesures comme dans la conversation.
            vue = llm_seances.resume(reprise)
            etat["seance"] = (vue.seance if vue else "") or self._llm_seance()
            etat["rang_depart"] = vue.tours if vue else 0
            etat["seance_fichier"] = reprise
            etat["seance_dossier"] = vue.dossier if vue else ""

        def ouvrir(cible):
            """Le backend et la conversation d'un serveur, l'invite avec.

            Refaite telle quelle quand le modèle change : le backend porte le
            modèle, et l'invite le nomme à chaque tour.
            """
            neuf = llm_backends.HttpBackend(
                cible,
                cible.model,
                api_key=cle or None,
                params=dict(outil.params) if outil is not None else None,
            )
            # Le RADICAL du nom de fichier, et non le nom traduit : celui-ci
            # est une phrase, et l'invite d'état est réimprimée à chaque tour.
            # Un radical est court, stable, et désigne le fichier sans
            # ambiguïté.
            marque_outil = f" · {outil.stem}" if outil is not None else ""
            return (
                llm_chat.Conversation(neuf, system=systeme),
                f"{self._llm_label(cible)}{marque_outil}"
                f" · {t(self._llm_hosting_key(cible.hosting))} ▸ ",
            )

        conversation, invite = ouvrir(serveur)
        if reprise is not None:
            # Les tours repartent dans l'historique : le modèle reçoit au
            # tour suivant ce qu'il aurait reçu sans l'interruption.
            conversation.turns = llm_seances.charger(reprise)
            combien = self._llm_count(len(conversation.turns) // 2, "turn", "turns")
            print(f"  ↩ {t('%s resumed') % combien}")
        interface = self._llm_ask_ui()
        if interface is None:
            return
        # Le serveur imposé ne devient celui du menu qu'ICI : la porte du
        # contexte et le choix de l'interface peuvent encore annuler, et une
        # conversation qui ne s'ouvre pas laisse le menu comme il était.
        if impose:
            etat["serveur"] = serveur
        if interface == "tui" and self._llm_conversation_tui(
            conversation,
            invite,
            nouvelle=lambda: self._llm_seance_neuve(
                serveur, outil, etat.get("seance_dossier", "")
            ),
        ):
            return
        while True:
            try:
                ligne = input(invite)
            except (KeyboardInterrupt, click.exceptions.Abort, EOFError):
                # Ctrl+C et Ctrl+D rendent la main au menu. Sans cette
                # capture, `Abort` remonterait jusqu'à `__main__`, qui termine
                # le CLI entier.
                print()
                return
            commande, reste = llm_chat.parse_command(ligne)
            if commande == "/q":
                return
            if commande == "/?":
                for nom in COMMANDES_PHASE_1:
                    print(f"  {nom}  {t(llm_chat.COMMANDS[nom])}")
                continue
            if commande == "/new":
                jetes = conversation.reset()
                self._llm_seance_neuve(serveur, outil, etat.get("seance_dossier", ""))
                print(f"  {jetes} {t('turns dropped')}")
                continue
            if commande == "/gpt":
                self._llm_gpt_catalogue()
                return
            if commande == "/srv":
                self._llm_servers()
                return
            if commande == "/model":
                autre = self._llm_pick_model(serveur, reste)
                if autre is None:
                    continue
                serveur = autre
                self._llm_state()["serveur"] = serveur
                self._llm_remember_model(serveur)
                # L'historique est VIDÉ, pour la raison qui le vide sur un
                # changement de serveur : les tours d'avant ont été écrits
                # par un autre modèle, et les lui rejouer comme les siens lui
                # prête des mots qu'il n'a pas dits.
                conversation, invite = ouvrir(serveur)
                self._llm_seance_neuve(serveur, outil, etat.get("seance_dossier", ""))
                print(f"✅ {self._llm_label(serveur)}")
                continue
            if commande == "/dossier":
                print(self._llm_ranger(reste))
                continue
            if commande == "/tui":
                self._llm_tui(conversation, serveur, outil)
                continue
            if commande == "/ctx":
                for message in conversation.last_sent:
                    print(f"  [{message['role']}] {message['content']}")
                continue
            if commande == "/save":
                self._llm_save(conversation)
                continue
            if commande == "/m":
                reste = self._llm_multiline()
            elif commande is not None:
                print(t("Command not found !"))
                continue
            if not reste.strip():
                continue
            tour, prise = self._llm_tour(conversation, serveur, outil, reste)
            if tour.role == "error":
                print(f"⚠ {tour.text}")
                self._llm_say_served(serveur)
                continue
            if tour.interrupted:
                print(f"⏹ {t('answer interrupted')}")
            # Le pied de ligne dit ce que la réponse a coûté et où l'écrire.
            # Il paraît à CHAQUE tour depuis qu'il porte des mesures : la
            # longueur seule n'apprenait rien sous deux lignes, un débit et
            # un délai de premier jeton en apprennent autant sur une ligne
            # que sur trente.
            combien = self._llm_count(len(tour.text.splitlines()), "line", "lines")
            print(
                f"── {combien} · {llm_perf.pied(prise)}"
                f" · {t('/save to write it to a file')} ──"
            )

    def _llm_tour(self, conversation, serveur, outil, question):
        """Un tour posé AU FIL, mesuré et journalisé. Rend (tour, mesure).

        Le texte s'imprime fragment par fragment plutôt qu'en un bloc, et
        c'est ce qui rend le délai du premier jeton observable : c'est lui
        qui sépare un serveur lent d'un modèle lent, et aucune mesure prise
        après coup ne le retrouve.

        Un backend qui ne diffuse pas n'appelle jamais le fil ; sa réponse
        s'imprime alors entière, et le délai reste inconnu plutôt que nul.
        """
        import time

        from script.todo.assistant import chat as llm_chat
        from script.todo.assistant import sessions as llm_seances

        etat = self._llm_state()
        mesures = self._llm_mesures()
        debut = time.monotonic()
        premier = [None]

        def au_fil(morceau):
            if premier[0] is None:
                premier[0] = time.monotonic() - debut
            print(morceau, end="", flush=True)

        fichier = etat.get("seance_fichier")
        llm_seances.noter(fichier, llm_chat.Turn("user", question))
        tour = conversation.ask(question, on_chunk=au_fil)
        llm_seances.noter(fichier, tour)
        duree = time.monotonic() - debut
        if premier[0] is None:
            # Rien n'est passé par le fil : personne n'a encore rien imprimé.
            print(tour.text)
        else:
            # Le dernier fragment ne finit pas la ligne, et l'invite suivante
            # se collerait à la fin de la réponse.
            print()
        mesures.append(
            llm_mesure.mesurer(
                seance=self._llm_seance(),
                rang=etat.get("rang_depart", 0) + len(mesures) + 1,
                serveur=serveur,
                outil=outil,
                question=question,
                duree=duree,
                premier=premier[0],
                faits=conversation.last_meta,
                interrompu=bool(tour.interrupted),
                erreur="BackendError" if tour.role == "error" else "",
            )
        )
        prise = mesures[-1]
        try:
            llm_mesure.ecrire(prise)
        except Exception:  # noqa: BLE001
            # Compter ne doit jamais interrompre une conversation.
            pass
        return tour, prise

    def _llm_mesures(self):
        """Les mesures de cette séance, créées à la première demande.

        `setdefault` et non un accès direct : un état de session fabriqué à
        la main n'a pas de raison de porter toutes les cases, et une case
        absente dit « aucun tour encore », jamais une panne.
        """
        return self._llm_state().setdefault("mesures", [])

    def _llm_ranger(self, nom):
        """Range la conversation en cours dans un dossier, ou l'en sort.
        Rend la ligne qui le dit, sans l'imprimer.

        Un nom vide l'en sort, ce qui est un geste et non une erreur : une
        conversation rangée par mégarde doit pouvoir en ressortir sans qu'on
        aille éditer un fichier. La ligne est RENDUE parce que deux écrans
        la montrent : la boucle en ligne l'imprime, l'écran plein la peint
        dans son fil, où une impression brouillerait l'affichage.
        """
        from script.todo.assistant import sessions as llm_seances

        etat = self._llm_state()
        fichier = etat.get("seance_fichier")
        if fichier is None:
            return f"⚠ {t('This conversation is not being kept.')}"
        propre = llm_seances.nom_dossier(nom)
        if not llm_seances.ranger(fichier, propre):
            return f"⚠ {t('Could not file this conversation.')}"
        # Le dossier suit la conversation : une séance ouverte par `/new`
        # après ce rangement s'y range aussi.
        etat["seance_dossier"] = propre
        if propre:
            return f"  📁 {t('Filed under %s') % propre}"
        return f"  📂 {t('Taken out of its folder.')}"

    def _llm_seance_neuve(self, serveur, outil, dossier=""):
        """Ouvre le fichier d'une séance neuve et en fait la séance en cours.

        Un identifiant NEUF par séance. Le garder d'une conversation à
        l'autre les fait tomber dans le même fichier : deux échanges sans
        rapport s'y suivent, la liste n'en montre qu'un, et le reprendre
        rejoue les deux comme s'ils n'en faisaient qu'un. Le rang des
        mesures repart de zéro avec l'identifiant, et `dossier` range la
        séance dès son en-tête.
        """
        from script.todo.assistant import sessions as llm_seances

        etat = self._llm_state()
        etat["seance"] = ""
        etat["rang_depart"] = 0
        etat["mesures"] = []
        etat["seance_dossier"] = llm_seances.nom_dossier(dossier)
        etat["seance_fichier"] = llm_seances.ouvrir(
            self._llm_seance(),
            serveur,
            outil=outil.stem if outil else "",
            dossier=dossier,
        )
        return etat["seance_fichier"]

    def _llm_seance(self):
        """L'identifiant opaque de cette séance de conversation.

        Il relie les tours d'une même séance dans le journal sans rien dire
        de la machine ni de l'utilisateur : un rang seul ne les relierait pas
        d'un fichier mensuel à l'autre, et une heure de départ nommerait
        quand quelqu'un était devant son écran.
        """
        import uuid

        etat = self._llm_state()
        if not etat.get("seance"):
            etat["seance"] = uuid.uuid4().hex[:12]
        return etat["seance"]

    def _llm_tui(self, conversation, serveur, outil):
        """L'écran vivant : le tableau des tours, le flux, la saisie.

        L'écran REPREND la conversation en cours — même objet, même
        historique — et la liste des mesures est partagée : les tours posés
        là comptent dans la même séance, et revenir à l'invite texte ne perd
        ni l'un ni l'autre.
        """
        from script.todo import textual_setup
        from script.todo.assistant import perf_tui as llm_ecran

        if not textual_setup.ensure():
            return
        from script.todo.assistant import sessions as llm_seances

        mesures = self._llm_mesures()
        fichier = self._llm_state().get("seance_fichier")
        llm_ecran.run_tui(
            conversation,
            serveur,
            mesures=mesures,
            outil=outil,
            seance=self._llm_seance(),
            depart=self._llm_state().get("rang_depart", 0) + len(mesures),
            archiver=lambda tour: llm_seances.noter(fichier, tour),
        )

    @staticmethod
    def _llm_quiet_http():
        """Retirer la ligne de journal que le client HTTP écrit par requête.

        `todo.py` pose un gestionnaire sur le logger RACINE à l'import, et
        `httpx` journalise chaque requête en INFO : sans ceci, « HTTP Request:
        POST … 200 OK » s'imprime au-dessus de CHAQUE réponse, au milieu de la
        conversation.

        Brancher un niveau est le travail de L'APPLICATION, pas d'une
        bibliothèque : la méthode vit donc dans le menu, et non dans
        `backends.py`. `openai` porte son propre logger pour la même raison.

        La liste porte DEUX noms de transport parce que le client `openai` ne
        choisit pas toujours le même : le venv installe `httpx` et `httpx2`
        côte à côte, et c'est la version du client qui décide lequel émet.
        Ne nommer que l'un laisse la ligne passer sans que rien ne le signale,
        puisqu'une ligne de journal n'est pas une panne.
        """
        import logging

        for nom in ("httpx", "httpx2", "httpcore", "openai"):
            logging.getLogger(nom).setLevel(logging.WARNING)

    @staticmethod
    def _llm_multiline():
        """Une question sur plusieurs lignes, terminée par une ligne « . ».

        Une question collée ligne à ligne deviendrait autant de tours, donc
        autant d'appels facturés, et une ligne collée valant « 0 » aurait
        déclenché une entrée de menu avant que les commandes ne portent une
        barre oblique. Ce mode rend un envoi unique.
        """
        lignes = []
        while True:
            try:
                suite = input("… ")
            except (KeyboardInterrupt, EOFError):
                print()
                break
            if suite.strip() == ".":
                break
            lignes.append(suite)
        return "\n".join(lignes)

    def _llm_save(self, conversation):
        """Écrire la conversation sous ~/.erplibre/assistant/.

        Le répertoire se crée en 0700 et le fichier en 0600 : `~/.erplibre`
        est lisible par tous les comptes de la machine, et une conversation
        porte ce que la session y a collé.

        Le nom porte l'identifiant de SÉANCE, et non le nombre de tours :
        deux conversations de la même longueur portaient le même nom, et la
        seconde effaçait la première sans un mot. Le nombre de tours reste
        dans le nom, parce qu'il dit d'un coup d'œil ce qu'on rouvre.
        """
        base = os.path.join(os.path.expanduser("~/.erplibre"), "assistant")
        os.makedirs(base, mode=0o700, exist_ok=True)
        os.chmod(base, 0o700)
        chemin = os.path.join(
            base,
            f"conversation-{self._llm_seance()}-{len(conversation.turns)}.md",
        )
        drapeaux = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        with os.fdopen(os.open(chemin, drapeaux, 0o600), "w") as fichier:
            fichier.write(conversation.transcript())
        print(f"✅ {t('Conversation written to')} {chemin}")

    # ------------------------------------------------------------------
    # Apertus : installer un LLM ouvert, ici ou sur une autre machine.
    # ------------------------------------------------------------------

    def _apertus_state(self):
        """Les choix de la session : cible, moteur, modèle.

        Vit sur l'instance. Seule la PROGRESSION d'une installation descend
        sur le disque, et elle descend hors du dépôt. À sa création, la
        session adopte ce que le journal note pour la cible par défaut.
        """
        if getattr(self, "_apertus_session", None) is None:
            from script.todo.assistant import apertus as apt

            self._apertus_session = {
                "cible": {
                    "kind": "local",
                    "destination": "",
                    "host": "127.0.0.1",
                    "label": t("Here (127.0.0.1)"),
                },
                "moteur": apt.MOTEUR_DEFAUT,
                "modele": apt.MODELE_DEFAUT,
                # La part de mémoire GPU demandée à vLLM ; None : son défaut.
                "gpu": None,
            }
            self._apertus_adopter()
        return self._apertus_session

    def _apertus_pose(self):
        """(moteur, modèle, port, référence) de ce que le journal note pour
        la cible.

        Le journal fait foi : il dit ce qui a été POSÉ, là où la session dit
        seulement ce que le menu propose. Un journal vide ou qui nomme une
        clé inconnue — écrit par une autre version — rend les choix de la
        session, le port par défaut de leur moteur et la référence du
        catalogue. La référence notée passe avant celle du catalogue, qui
        peut avoir changé de build depuis le lancement.
        """
        from script.todo.assistant import apertus as apt
        from script.todo.assistant import apertus_state as apt_state

        state = self._apertus_state()
        etat = apt_state.lire(self._apertus_cle(state["cible"]))
        moteur, modele = etat.get("moteur"), etat.get("modele")
        if moteur not in apt.MOTEURS or modele not in apt.MODELES:
            moteur, modele = state["moteur"], state["modele"]
            return (
                moteur,
                modele,
                apt.MOTEURS[moteur].port,
                apt.MODELES[modele].reference[moteur],
            )
        port = etat.get("port")
        if type(port) is not int or not 0 < port < 65536:
            port = None
        reference = apt.reference_posee(moteur, modele, etat.get("reference"))
        return moteur, modele, apt.port_effectif(moteur, port), reference

    def _apertus_adopter(self):
        """La session prend le moteur, le modèle et la part de mémoire GPU
        que le journal note pour sa cible. Rien ne change quand le journal
        ne nomme rien de connu ; une part illisible redevient le défaut."""
        from script.todo.assistant import apertus as apt
        from script.todo.assistant import apertus_state as apt_state

        state = self._apertus_state()
        etat = apt_state.lire(self._apertus_cle(state["cible"]))
        if etat.get("moteur") in apt.MOTEURS and etat.get("modele") in apt.MODELES:
            state["moteur"], state["modele"] = etat["moteur"], etat["modele"]
            try:
                state["gpu"] = apt.fraction_gpu(etat.get("gpu"))
            except ValueError:
                state["gpu"] = None

    @staticmethod
    def _apertus_cle(cible):
        """La clé durable d'une cible dans le fichier de progression.

        La destination elle-même, parce qu'elle ne bouge pas, sauf pour une
        VM : son adresse est un bail que le réseau virtuel rattribue, et la
        VM qui en hérite recevrait la désinstallation d'une autre. Elle porte
        donc sa propre clé, « qemu:<nom> ». La poignée « server-N » du
        registre ne peut pas servir non plus : elle se rattribue par rang à
        chaque chargement, et supprimer un voisin ferait hériter une machine
        de la progression d'une autre.
        """
        return cible.get("journal") or cible.get("destination") or "local"

    def _apertus_port(self):
        """Le port où Apertus écoute sur la cible choisie.

        Celui que le journal note pour cette cible quand il nomme le moteur
        de la session : l'installation a pu prendre un port libre autre que
        celui du moteur. Le port par défaut sinon, le seul qu'une
        installation sans port noté a pu prendre.
        """
        from script.todo.assistant import apertus as apt

        state = self._apertus_state()
        moteur, _modele, port, _reference = self._apertus_pose()
        if moteur == state["moteur"]:
            return port
        return apt.MOTEURS[state["moteur"]].port

    def _apertus_choisir_port(self, moteur_cle, modele_cle, cible):
        """Le port où servir ce modèle sur la cible : le premier élément de
        `_apertus_sonder_port`."""
        return self._apertus_sonder_port(moteur_cle, modele_cle, cible)[0]

    def _apertus_sonder_port(self, moteur_cle, modele_cle, cible):
        """(port, repris) : le port où servir ce modèle sur la cible, sondé
        sur la cible, et si c'est celui de notre serveur qui y tourne déjà.

        Seul un moteur qui reçoit son port en argument se sonde ; les autres
        gardent le leur. La sonde reprend notre serveur là où il tourne, et
        sinon prend le premier port libre à partir du port par défaut. Rend
        None quand aucun port de la plage n'est libre, après l'avoir dit.
        Une cible injoignable, ou à qui manque un outil de la sonde, rend le
        port par défaut : les étapes diront ce qui manque, dans le plan que
        l'utilisateur lit.

        Le message suit la raison du port : un serveur de ce modèle repris
        est dit repris, et seul un port libre pris plus loin dit le port par
        défaut tenu.
        """
        import re

        from script.todo.assistant import apertus as apt

        moteur = apt.MOTEURS[moteur_cle]
        if not moteur.port_au_lancement:
            return moteur.port, False
        code, sortie = self.execute.exec_command_live(
            apt.enrobe(cible, apt.sonde_port(moteur_cle, modele_cle)),
            source_erplibre=False,
            quiet=True,
            return_status_and_output=True,
        )
        texte = "\n".join(sortie or [])
        port = apt.port_lu(moteur_cle, texte) if code == 0 else None
        if port is not None:
            repris = apt.MARQUE_REPRIS in texte
            if repris:
                print(
                    "ℹ️  "
                    + t("%s already serves this model on port %s; it is reused.")
                    % (moteur.nom, port)
                )
            elif port != moteur.port:
                print(
                    "ℹ️  "
                    + t("Port %s is taken on this target; %s will listen on %s.")
                    % (moteur.port, moteur.nom, port)
                )
            return port, repris
        if apt.MARQUE_AUCUN_PORT in texte:
            print(
                "⛔ "
                + t("No free port from %s to %s on this target.")
                % (moteur.port, moteur.port + apt.PORTS_ESSAYES - 1)
            )
            return None, False
        outil = re.search(re.escape(apt.MARQUE_OUTIL) + r": (\S+)", texte)
        if outil:
            phrase = t(
                "%s is missing on this target; the port is not probed, %s keeps %s."
            )
            print("⚠️  " + phrase % (outil.group(1), moteur.nom, moteur.port))
        return moteur.port, False

    def _apertus_note(self):
        """L'écoute et le titre de clé que le journal note pour la cible.

        {"ecoute": adresse, "cle": titre du coffre, vide sans clé}. Lus
        seulement quand le journal nomme le moteur de la session, comme le
        port : une autre installation ne dit rien de celle-ci. Sinon, la
        boucle locale et aucune clé, ce que tout moteur fait par défaut.
        """
        from script.todo.assistant import apertus as apt
        from script.todo.assistant import apertus_state as apt_state

        state = self._apertus_state()
        etat = apt_state.lire(self._apertus_cle(state["cible"]))
        if etat.get("moteur") != state["moteur"]:
            return {"ecoute": apt.ECOUTE_LOCALE, "cle": ""}
        titre = etat.get("cle")
        return {
            "ecoute": apt.ecoute_lue(etat.get("ecoute")),
            "cle": titre if isinstance(titre, str) else "",
        }

    def _apertus_ecoute(self, moteur_cle, cible):
        """Demander où le moteur écoutera, et s'il est protégé par une clé.

        Rend (adresse, titre du coffre), le titre vide sans clé, ou None
        quand on renonce. Le défaut proposé est la préférence
        `apertus_listen`, et la réponse la remplace. Un moteur sans option
        d'écoute ne pose pas la question : il garde la boucle locale.

        Ouvrir au réseau sert l'API à toute machine qui joint la cible. Un
        moteur qui lit une clé propose d'en générer une, rangée dans le
        coffre — c'est là que la conversation lit la clé d'un serveur
        protégé. Sans coffre configuré ou ouvrable, la clé ne pourrait pas
        être relue : le moteur reste alors sur la boucle locale.
        """
        from script.todo import todo_prefs
        from script.todo.assistant import apertus as apt

        moteur = apt.MOTEURS[moteur_cle]
        if not moteur.option_ecoute:
            print(
                "ℹ️  "
                + t("%s listens on 127.0.0.1, as its own service decides.") % moteur.nom
            )
            return apt.ECOUTE_LOCALE, ""
        defaut = "2" if todo_prefs.get("apertus_listen") == "network" else "1"
        print(t("Listen on:"))
        print(f"  [1] {t('Local only (127.0.0.1)')}")
        print(f"  [2] {t('Whole network (0.0.0.0)')}")
        try:
            choix = click.prompt(t("Choice"), default=defaut).strip()
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return None
        if choix not in ("1", "2"):
            print(t("Command not found !"))
            return None
        todo_prefs.set("apertus_listen", "network" if choix == "2" else "loopback")
        if choix == "1":
            return apt.ECOUTE_LOCALE, ""
        print(
            "⚠️  "
            + t(
                "%s will answer every machine that reaches this target;"
                " nothing filters who asks."
            )
            % moteur.nom
        )
        if not moteur.variable_cle:
            print("⚠️  " + t("%s takes no API key.") % moteur.nom)
            return apt.ECOUTE_RESEAU, ""
        if moteur.cle_partielle:
            # La clé de ce moteur ne garde qu'une partie de ses routes : les
            # autres répondent sans elle à toute machine qui joint la cible.
            # Seule la boucle locale, jointe par un tunnel ssh, ferme tout.
            print(
                "⚠️  "
                + t(
                    "%s checks the API key only on its /v1 routes; its other"
                    " routes answer without it. Local only, reached through an"
                    " SSH tunnel, closes them all."
                )
                % moteur.nom
            )
            question = t("Listen on the whole network anyway?")
            if not self._aider_oui(f"{question} (o/N)"):
                return apt.ECOUTE_LOCALE, ""
        question = t("Protect it with a generated API key, kept in the vault?")
        if not self._aider_oui(f"{question} (o/N)"):
            return apt.ECOUTE_RESEAU, ""
        if self._apertus_coffre() is None:
            print(
                "⛔ "
                + t("No vault to keep the key in; %s listens on 127.0.0.1 instead.")
                % moteur.nom
            )
            return apt.ECOUTE_LOCALE, ""
        return apt.ECOUTE_RESEAU, f"Apertus {self._apertus_cle(cible)}"

    def _apertus_coffre(self):
        """Le coffre ouvert, ou None quand aucun n'est configuré ou qu'il ne
        s'ouvre pas. Un chemin absent de la configuration rend None sans
        ouvrir le sélecteur de fichier du gestionnaire."""
        config = getattr(self, "config_file", None)
        gestion = getattr(self, "kdbx_manager", None)
        if not (config and gestion and config.get_config_value(["kdbx", "path"])):
            return None
        try:
            return gestion.get_kdbx() or None
        except Exception:
            return None

    def _apertus_poser_cle(self, cible, titre):
        """Ranger la clé d'API sous `titre` dans le coffre, puis la poser sur
        la cible. Vrai quand les deux ont abouti.

        Une entrée qui porte déjà une clé la garde : un serveur relancé par
        une nouvelle tentative continue de lire la même. La clé passe sur
        l'entrée standard de `apertus.pose_cle`, jamais dans une ligne de
        commande ni dans le journal de session.
        """
        import secrets

        from script.todo.assistant import apertus as apt

        kp = self._apertus_coffre()
        if kp is None:
            print("⛔ " + t("The vault cannot be opened; nothing was run."))
            return False
        entree = kp.find_entries_by_title(titre, first=True)
        jeton = getattr(entree, "password", "") or ""
        if not jeton:
            jeton = secrets.token_urlsafe(32)
            try:
                if entree is None:
                    groupe = next(
                        (
                            g
                            for g in kp.root_group.subgroups
                            if g.name == GROUPE_COFFRE_APERTUS
                        ),
                        None,
                    ) or kp.add_group(kp.root_group, GROUPE_COFFRE_APERTUS)
                    kp.add_entry(groupe, titre, "", jeton)
                else:
                    entree.password = jeton
                kp.save()
            except Exception as souci:
                print(f"⛔ {t('The vault could not keep the key:')} {souci}")
                return False
        try:
            fini = subprocess.run(
                apt.enrobe(cible, apt.pose_cle()),
                shell=True,
                input=jeton,
                text=True,
                capture_output=True,
                timeout=DELAI_TUNNEL,
            )
        except (OSError, subprocess.SubprocessError) as souci:
            print(f"⛔ {souci}")
            return False
        if fini.returncode:
            print(
                "⛔ "
                + t("The key could not be written on the target.")
                + f" {(fini.stderr or '').strip()[:200]}"
            )
            return False
        print("🔑 " + t("API key kept in the vault under %s.") % titre)
        return True

    def _apertus_jeton(self, titre):
        """La clé d'API rangée sous `titre`, ou une chaîne vide."""
        if not titre:
            return ""
        return self._llm_server_token(
            llm_servers.Server(
                handle="",
                label="",
                host="",
                port=0,
                software="",
                model="",
                hosting="",
                secret_ref=f"kdbx:{titre}",
            )
        )

    @staticmethod
    def _apertus_http_get(jeton):
        """Le transport de `fingerprint.collect` pour un serveur protégé, ou
        None pour le transport ordinaire.

        Il présente `jeton` en en-tête « Authorization » : sans lui, un
        moteur protégé répond 401 à son catalogue, et Apertus paraît absent.
        Le corps est plafonné comme celui du transport ordinaire.
        """
        if not jeton:
            return None
        import http.client
        import urllib.parse

        def get(url, delai):
            morceaux = urllib.parse.urlsplit(url)
            lien = http.client.HTTPConnection(
                morceaux.hostname or "", morceaux.port or 80, timeout=delai
            )
            try:
                lien.request(
                    "GET",
                    morceaux.path or "/",
                    headers={"Authorization": f"Bearer {jeton}"},
                )
                reponse = lien.getresponse()
                return reponse.status, reponse.read(llm_fp.CATALOG_CAP)
            finally:
                lien.close()

        return get

    def _apertus_sonde_distante(self, cible, moteur_cle, port, cle):
        """Les modèles Apertus que sert le moteur, demandés SUR la cible par
        la même connexion que l'installation. None quand rien n'y répond.

        C'est ce qui vérifie un moteur qui n'écoute que sur la boucle locale
        de sa machine : une requête d'ici n'y arriverait pas.
        """
        from script.todo.assistant import apertus as apt

        code, sortie = self.execute.exec_command_live(
            apt.enrobe(cible, apt.sonde_modeles(moteur_cle, port, cle)),
            source_erplibre=False,
            quiet=True,
            return_status_and_output=True,
        )
        noms = apt.modeles_lus("\n".join(sortie or [])) if code == 0 else None
        if noms is None:
            return None
        return self._apertus_presents(noms, moteur_cle)

    def _apertus_acces(self, cible, port, ecoute):
        """(hôte, port, tunnel) par où joindre le moteur D'ICI, ou None.

        Une cible locale se joint sur la boucle locale, un moteur ouvert au
        réseau sur l'adresse de sa cible. Un moteur distant qui n'écoute que
        sur la boucle locale de sa machine se joint par un tunnel ssh, rendu
        en troisième : `_apertus_tunnel`.

        Un moteur ouvert au réseau que cette machine n'atteint pas — un
        pare-feu sur la cible, une cible joignable seulement par rebond —
        se joint aussi par le tunnel : il écoute sur toutes les interfaces,
        donc sur la boucle locale de sa machine.

        Un alias qui passe par un rebond (`ProxyJump`, `ProxyCommand`) se
        joint TOUJOURS par le tunnel : son `HostName` est une adresse vue
        du rebond, et la même adresse, d'ici, peut être une autre machine,
        qui recevrait la clé d'API et les questions.
        """
        from script.todo.assistant import apertus as apt

        if cible.get("kind") == "local":
            return "127.0.0.1", port, None
        injoignable = rebond = False
        if ecoute == apt.ECOUTE_RESEAU:
            rebond = self._apertus_par_rebond(cible)
            if not rebond:
                if self._apertus_repond_ici(cible["host"], port):
                    return cible["host"], port, None
                injoignable = True
        tunnel = self._apertus_tunnel(
            cible, port, injoignable=injoignable, rebond=rebond
        )
        if tunnel is None:
            return None
        return tunnel.bind, tunnel.local_port, tunnel

    def _apertus_par_rebond(self, cible):
        """Vrai quand ssh joint la cible par une autre machine. Un alias
        comme une adresse tapée ou une VM : un motif `Host` de
        `~/.ssh/config` peut poser un rebond sur une adresse. Une cible que
        ssh ne résout pas compte comme un rebond : l'adresse directe n'est
        prise que lorsque ssh dit qu'il y va lui-même."""
        from script.todo.assistant import discover as llm_disc

        if cible.get("kind") == "local":
            return False
        try:
            config = self._ssh_resolve(cible["destination"]) or {}
        except Exception:
            return True
        if not config:
            return True
        for cle in (llm_disc.SSH_PROXYJUMP_KEY, llm_disc.SSH_PROXYCOMMAND_KEY):
            valeur = str(config.get(cle) or "").strip().lower()
            if valeur and valeur != llm_disc.SSH_PROXY_NONE:
                return True
        return False

    def _apertus_tunnel(self, cible, port, injoignable=False, rebond=False):
        """Le tunnel qui mène à la boucle locale de la cible sur `port`, en
        état de servir, ou None. `injoignable` dit que le moteur écoute sur
        le réseau sans répondre d'ici, `rebond` qu'il écoute sur le réseau
        d'une cible jointe par rebond : l'annonce du tunnel le dit au lieu
        de prétendre qu'il n'écoute que sur sa boucle locale.

        Trois sources, dans cet ordre. Un `LocalForward` que
        `~/.ssh/config` déclare déjà pour l'alias vers ce port : monté s'il
        ne répond pas, après un oui, par le chemin du balayage. Un tunnel
        ouvert plus tôt dans la session. Sinon un tunnel neuf, sur le
        premier port libre d'ici à partir de celui du moteur : déclaré dans
        `~/.ssh/config` quand la cible est un alias et qu'on y consent — il
        survit alors à la session et le balayage des serveurs le retrouve —,
        ouvert pour la session seulement sinon. Rien n'est écrit ni lancé
        sans un oui.
        """
        from script.todo.assistant import apertus as apt
        from script.todo.assistant import discover as llm_disc

        destination = cible["destination"]
        declare = next(
            (
                f
                for f in self._llm_tunnels()
                if f.alias == destination and f.host in apt.BOUCLES and f.port == port
            ),
            None,
        )
        if declare is not None:
            if self._apertus_repond_ici(declare.bind, declare.local_port):
                return declare
            question = t("Mount the tunnels of %s?") % destination
            if self._aider_oui(f"{question} (o/N)") and self._llm_mount_tunnel(
                destination
            ):
                return declare
            return None
        ouverts = self._apertus_state().setdefault("tunnels", {})
        ouvert = ouverts.get((destination, port))
        if ouvert is not None and self._apertus_repond_ici(
            ouvert.bind, ouvert.local_port
        ):
            return ouvert
        local = self._apertus_port_ici(port)
        if local is None:
            print(
                "⛔ "
                + t("No free port from %s to %s on this machine.")
                % (port, port + apt.PORTS_ESSAYES - 1)
            )
            return None
        if rebond:
            print(
                t(
                    "The engine listens on the network of %s, which ssh reaches"
                    " through a jump host; an SSH tunnel reaches it from"
                    " 127.0.0.1:%s here."
                )
                % (cible["destination"], local)
            )
        elif injoignable:
            print(
                t(
                    "%s does not answer from this machine (a firewall?); an"
                    " SSH tunnel reaches the engine from 127.0.0.1:%s here."
                )
                % (f"{cible['host']}:{port}", local)
            )
        else:
            print(
                t(
                    "The engine listens only on the target's own 127.0.0.1; an"
                    " SSH tunnel reaches it from 127.0.0.1:%s here."
                )
                % local
            )
        tunnel = llm_disc.Forward(
            alias=destination,
            bind=llm_disc.LOOPBACK,
            local_port=local,
            host="127.0.0.1",
            port=port,
        )
        if cible.get("alias"):
            ligne = f"LocalForward 127.0.0.1:{local} 127.0.0.1:{port}"
            print(f"   Host {destination}  ·  {ligne}")
            question = t("Declare it in ~/.ssh/config?")
            if self._aider_oui(f"{question} (o/N)"):
                if self._apertus_declarer_tunnel(destination, ligne):
                    # La déclaration lue en début de session est périmée.
                    self._llm_state()["tunnels"] = None
                    return tunnel if self._llm_mount_tunnel(destination) else None
        question = t("Open it for this session only?")
        if not self._aider_oui(f"{question} (o/N)"):
            return None
        redirection = ["-L", f"127.0.0.1:{local}:127.0.0.1:{port}"]
        if not self._llm_mount_tunnel(destination, redirection):
            return None
        ouverts[(destination, port)] = tunnel
        return tunnel

    def _apertus_declarer_tunnel(self, alias, ligne):
        """Ajouter `ligne` au bloc « Host » de `alias` dans ~/.ssh/config.
        Vrai quand elle y est.

        L'écriture passe par `_ssh_config_replace`, qui remplace le fichier
        d'un seul geste. Un alias qu'aucun bloc du fichier ne nomme seul —
        déclaré par un motif, dans un fichier inclus, ou avec d'autres hôtes
        qui hériteraient du tunnel — n'est pas modifié : le dire vaut mieux
        qu'un bloc créé à côté.
        """
        chemin = os.path.expanduser("~/.ssh/config")
        try:
            with open(chemin, encoding="utf-8") as fichier:
                contenu = fichier.read()
        except OSError as souci:
            print(f"⛔ {souci}")
            return False
        neuf = self._ssh_config_add_line(contenu, alias, ligne)
        if neuf is None:
            print(
                "⚠️  "
                + t("No Host block of ~/.ssh/config names %s alone; it is left as is.")
                % alias
            )
            return False
        if neuf != contenu:
            try:
                self._ssh_config_replace(chemin, neuf)
            except OSError as souci:
                print(f"⛔ {souci}")
                return False
        print(f"✅ {t('Added to ~/.ssh/config:')} {ligne}")
        return True

    def _apertus_port_ici(self, port):
        """Le premier port de cette machine, à partir de `port`, qu'aucun
        tunnel déclaré ne revendique et qui se lie. None si les
        `PORTS_ESSAYES` sont pris.

        Le port du moteur d'abord : le tunnel le rappelle. Un moteur local
        qui l'occupe déjà le fait passer — sinon il répondrait à la place de
        la cible.
        """
        from script.todo.assistant import apertus as apt

        pris = {f.local_port for f in self._llm_tunnels()}
        pris |= {
            f.local_port for f in self._apertus_state().get("tunnels", {}).values()
        }
        for candidat in range(port, port + apt.PORTS_ESSAYES):
            if candidat not in pris and self._apertus_port_libre_ici(candidat):
                return candidat
        return None

    @staticmethod
    def _apertus_port_libre_ici(port):
        """Vrai quand 127.0.0.1:`port` se lie sur cette machine."""
        import socket

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as prise:
            try:
                prise.bind(("127.0.0.1", port))
            except OSError:
                return False
        return True

    @staticmethod
    def _apertus_repond_ici(hote, port):
        """Vrai quand `hote`:`port` accepte une connexion depuis ici."""
        import socket

        try:
            with socket.create_connection((hote, port), timeout=1):
                return True
        except OSError:
            return False

    @staticmethod
    def _apertus_duree(secondes):
        """Une durée en minutes et secondes, sans mot à traduire."""
        secondes = int(secondes or 0)
        return f"{secondes // 60}:{secondes % 60:02d}"

    @staticmethod
    def _apertus_gio(octets):
        """Des octets en gigaoctets, à une décimale."""
        return f"{(octets or 0) / 1024**3:.1f} Go"

    @staticmethod
    def _apertus_nom(modele, moteur_cle=""):
        """Le nom affiché du modèle sous `moteur_cle`, la distillation
        traduite : `Modele.nom_pour`, que le catalogue garde sans i18n."""
        return modele.nom_pour(moteur_cle, t("distilled"))

    @staticmethod
    def _apertus_mises_en_garde(modele, moteur_cle, courtes=False):
        """Ce que le build vLLM du modèle impose, traduit, une phrase par
        réserve.

        Lu dans `vllm_communautaire` et `vllm_gpu` du modèle, et seulement
        sous vLLM : les autres moteurs servent d'autres builds. `courtes`
        rend les formes brèves que le menu Apertus et la liste des modèles
        logent entre parenthèses ; sinon des phrases, pour le plan. La
        phrase du GPU dit « sur » la génération nommée, ou « à partir »
        d'elle quand `vllm_gpu_suivants` sait des générations plus récentes.
        Liste vide = rien à signaler.
        """
        if moteur_cle != "vllm":
            return []
        notes = []
        if modele.vllm_communautaire:
            notes.append(
                t("community build")
                if courtes
                else t(
                    "Community build, published by neither the model's"
                    " publisher nor a vendor."
                )
            )
        if modele.vllm_gpu:
            if courtes:
                phrase = (
                    t("native from NVIDIA %s on")
                    if modele.vllm_gpu_suivants
                    else t("native on NVIDIA %s")
                )
            elif modele.vllm_gpu_suivants:
                phrase = t(
                    "Its native kernels need an NVIDIA %s GPU or newer; on an"
                    " older one, vLLM falls back by default to 16-bit"
                    " activations if a weight-only kernel runs there (Marlin:"
                    " Turing or later)."
                )
            else:
                phrase = t(
                    "Its native kernels need an NVIDIA %s GPU; on an older one,"
                    " vLLM falls back by default to 16-bit activations if a"
                    " weight-only kernel runs there (Marlin: Turing or later)."
                )
            notes.append(phrase % modele.vllm_gpu)
        return notes

    def _apertus_label(self):
        """Le suffixe de l'entrée du menu : où en est l'installation."""
        from script.todo.assistant import apertus_state as apt_state

        state = self._apertus_state()
        cle = self._apertus_cle(state["cible"])
        etat = apt_state.lire(cle)
        modele = apt_state.resume(cle)
        if modele == "step %s/%s - failed":
            # Un champ illisible se lit None, pas absent : `or` le ramène à 0.
            return t(modele) % (
                etat.get("etape_faite") or 0,
                etat.get("etapes_total") or 0,
            )
        if modele == "installed on %s":
            return t(modele) % (etat.get("fin", "") or "")[:10]
        return t(modele)

    def _apertus_menu(self):
        """L'écran d'Apertus : comprendre, préparer, installer, s'en servir."""
        from script.todo.assistant import apertus as apt

        print(f"🇨🇭 {t('Apertus, the open LLM of the Swiss Confederation.')}")
        while True:
            state = self._apertus_state()
            moteur = apt.MOTEURS[state["moteur"]]
            modele = apt.MODELES[state["modele"]]
            reserves = "".join(
                f" · {note}"
                for note in self._apertus_mises_en_garde(
                    modele, moteur.cle, courtes=True
                )
            )
            choices = [
                {"section": t("Understand")},
                {"prompt_description": t("Guide - what Apertus is, and how to use it")},
                {"section": t("Prepare")},
                {
                    "prompt_description": (
                        f"{t('Target - the machine to install on')}"
                        f"  ({state['cible']['label']})"
                    )
                },
                {
                    "prompt_description": (
                        f"{t('Engine - how to serve the model')}"
                        f"  ({moteur.nom}{self._apertus_gpu_suffixe()})"
                    )
                },
                {
                    "prompt_description": (
                        f"{t('Model - full 8B, or distilled Mini')}"
                        f"  ({self._apertus_nom(modele, moteur.cle)}{reserves})"
                    )
                },
                {"section": t("Install")},
                {
                    "prompt_description": (
                        f"{t('Install or resume')}  ({self._apertus_label()})"
                    )
                },
                {"prompt_description": t("Check and keep the server")},
                {"section": t("Use")},
                {"prompt_description": t("Chat with the model")},
                {"prompt_description": t("Uninstall")},
            ]
            actions = [
                self._apertus_guide,
                self._apertus_cible,
                self._apertus_moteur,
                self._apertus_modele,
                self._apertus_installer,
                self._apertus_verifier,
                self._apertus_discuter,
                self._apertus_desinstaller,
            ]
            try:
                status = click.prompt(self.fill_help_info(choices))
            except (KeyboardInterrupt, click.exceptions.Abort):
                print()
                return
            print()
            if status == "0":
                return
            try:
                rang = int(status)
            except ValueError:
                print(t("Command not found !"))
                continue
            if 1 <= rang <= len(actions):
                actions[rang - 1]()
            else:
                print(t("Command not found !"))

    def _apertus_guide(self):
        """Ce qu'est Apertus, en quelques lignes, et où lire le reste.

        Le menu dit le strict nécessaire pour choisir ; le guide complet vit
        dans la documentation, qui se relit sans lancer le CLI.
        """
        from script.todo.assistant import apertus as apt

        print("🇨🇭 Apertus — EPFL, ETH Zurich, CSCS — Apache-2.0")
        print(f"   {t('No official GGUF exists; this build is community-made.')}")
        print("   https://apertus-ai.org/")
        print()
        for cle, modele in apt.MODELES.items():
            marque = "🪶" if modele.distille else "🧠"
            print(
                f"  {marque} {cle:10} {self._apertus_nom(modele)}\n"
                f"     {modele.depot}\n"
                f"     {self._apertus_gio(modele.taille)},"
                f" {modele.contexte} ⇢ {apt.contexte_utile(modele)}"
            )
        print()
        for cle, moteur in apt.MOTEURS.items():
            print(
                f"  ⚙️  {cle:10} {moteur.nom:21} {moteur.licence:11}"
                f" :{moteur.port}{moteur.chemin}  ≥ {moteur.version_min}"
                + (f"  [{moteur.plateforme}]" if moteur.plateforme else "")
            )
        print()
        print("  📖 doc/APERTUS.md · doc/APERTUS.fr.md")

    def _apertus_cible(self):
        """Où installer : ici, une VM libvirt, un hôte ssh, une adresse tapée.

        La cible choisie, la session adopte le moteur et le modèle que le
        journal note pour elle : installer, reprendre et désinstaller visent
        alors ce qui y a vraiment été posé.

        Les énumérateurs sont ceux du balayage des serveurs — le résolveur
        d'adresse de VM est celui qui ne patiente pas, une VM éteinte suffit
        sinon à tenir le menu plusieurs minutes.
        """
        from script.todo.assistant import discover as llm_disc

        vms = llm_disc.qemu_hosts(
            list_domains=self._qemu_list_domains,
            vm_ip=self._qemu_vm_ip_now,
        )
        hotes = llm_disc.ssh_hosts(
            list_aliases=self._ssh_config_hosts,
            resolve=self._ssh_resolve,
        )
        choices = [{"prompt_description": t("Here (127.0.0.1)")}]
        cibles = [
            {
                "kind": "local",
                "destination": "",
                "host": "127.0.0.1",
                "label": t("Here (127.0.0.1)"),
            }
        ]
        for nom, adresse in vms:
            if not adresse:
                continue
            choices.append(
                {
                    "prompt_description": (
                        f"{t('The QEMU VMs of this machine (virsh)')}  {nom}"
                    )
                }
            )
            cibles.append(
                {
                    "kind": "ssh",
                    "destination": adresse,
                    "host": adresse,
                    "label": nom,
                    # L'adresse d'une VM est un bail DHCP, rattribuable à une
                    # autre VM : le journal la retrouve par son nom.
                    "journal": f"qemu:{nom}",
                }
            )
        for alias, hote, _port in hotes:
            choices.append(
                {"prompt_description": (f"{t('The hosts of ~/.ssh/config')}  {alias}")}
            )
            cibles.append(
                {
                    "kind": "ssh",
                    "destination": alias,
                    "host": hote or alias,
                    "label": alias,
                    # Un bloc « Host » le déclare : un tunnel peut s'y
                    # ajouter.
                    "alias": True,
                }
            )
        choices.append({"prompt_description": t("An address I type")})
        print(t("Where should I install Apertus?"))
        try:
            status = click.prompt(self.fill_help_info(choices))
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        print()
        if status == "0":
            return
        try:
            rang = int(status)
        except ValueError:
            print(t("Command not found !"))
            return
        if 1 <= rang <= len(cibles):
            self._apertus_state()["cible"] = cibles[rang - 1]
            self._apertus_adopter()
            return
        if rang != len(cibles) + 1:
            print(t("Command not found !"))
            return
        try:
            saisie = click.prompt(t("Host or IP")).strip()
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        if not saisie:
            print(t("Cancelled."))
            return
        self._apertus_state()["cible"] = {
            "kind": "ssh",
            "destination": saisie,
            "host": saisie,
            "label": saisie,
        }
        self._apertus_adopter()

    def _apertus_gpu_suffixe(self):
        """« , GPU 0.5 » quand vLLM est choisi avec une part fixée ; vide
        sinon."""
        state = self._apertus_state()
        if state["moteur"] != "vllm" or not state.get("gpu"):
            return ""
        return f", GPU {state['gpu']:g}"

    def _apertus_gpu(self):
        """Demander la part de mémoire GPU que vLLM peut réserver.

        Entrée seule garde la valeur courante ; « - » revient au défaut de
        vLLM, que rien ne passe. Une saisie hors de ]0, 1] est refusée et la
        valeur courante reste.
        """
        from script.todo.assistant import apertus as apt

        state = self._apertus_state()
        courante = state.get("gpu")
        try:
            saisie = click.prompt(
                t(
                    "GPU memory fraction for vLLM, above 0 and at most 1"
                    " (- for the vLLM default)"
                ),
                default=f"{courante:g}" if courante else "-",
                show_default=True,
            )
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        saisie = (saisie or "").strip()
        if saisie == "-":
            state["gpu"] = None
            return
        try:
            state["gpu"] = apt.fraction_gpu(saisie)
        except ValueError:
            print(t("A fraction above 0 and at most 1, such as 0.5."))

    def _apertus_moteur(self):
        """Quel logiciel sert le modèle. Les quatre sont sous licence libre.

        vLLM demande ensuite la part de mémoire GPU qu'il peut réserver :
        sans réponse, rien n'est passé et il garde son propre défaut.
        """
        from script.todo.assistant import apertus as apt

        cles = list(apt.MOTEURS)
        choices = []
        for c in cles:
            moteur = apt.MOTEURS[c]
            # La plateforme exigée se dit ICI. Apprise à l'étape 2 d'une
            # installation, elle aurait déjà coûté une question et un choix.
            ou = f", {moteur.plateforme}" if moteur.plateforme else ""
            choices.append(
                {
                    "prompt_description": (
                        f"{moteur.nom}  ({moteur.licence},"
                        f" :{moteur.port}, ≥ {moteur.version_min}{ou})"
                    )
                }
            )
        print(t("Which engine should serve the model?"))
        try:
            status = click.prompt(self.fill_help_info(choices))
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        print()
        if status == "0":
            return
        try:
            rang = int(status)
        except ValueError:
            print(t("Command not found !"))
            return
        if 1 <= rang <= len(cles):
            self._apertus_state()["moteur"] = cles[rang - 1]
            if cles[rang - 1] == "vllm":
                self._apertus_gpu()
        else:
            print(t("Command not found !"))

    def _apertus_modele(self):
        """Le 8B complet, ou un Mini distillé.

        La distillation se paie en contexte : les Mini plafonnent à 4096
        jetons là où le 8B en accepte 65536. Le libellé le porte, parce que
        c'est la surprise que le choix réserve.
        """
        from script.todo.assistant import apertus as apt

        cles = list(apt.MODELES)
        moteur_cle = self._apertus_state()["moteur"]
        choices = []
        for c in cles:
            modele = apt.MODELES[c]
            # Le contexte du modèle, et non une phrase qui nomme une taille :
            # la même phrase servait au 8B et au 70B, et annonçait « 8B » pour
            # les deux.
            note = (
                t("Distilled Mini - lighter, 4096 tokens only")
                if modele.distille
                else t("%s tokens of context") % modele.contexte
            )
            notes = [note] + self._apertus_mises_en_garde(
                modele, moteur_cle, courtes=True
            )
            choices.append(
                {
                    "prompt_description": (
                        f"{self._apertus_nom(modele, moteur_cle)}  ("
                        f"{self._apertus_gio(apt.taille_pour(modele, moteur_cle))}"
                        f" · {' · '.join(notes)})"
                    )
                }
            )
        print(t("Which model?"))
        try:
            status = click.prompt(self.fill_help_info(choices))
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        print()
        if status == "0":
            return
        try:
            rang = int(status)
        except ValueError:
            print(t("Command not found !"))
            return
        if 1 <= rang <= len(cles):
            self._apertus_state()["modele"] = cles[rang - 1]
        else:
            print(t("Command not found !"))

    def _apertus_ask_ui(self):
        """TUI ou invites en ligne, demandé une fois puis mémorisé.

        La préférence répond pour l'utilisateur qui a tranché ; « ask » pose
        la question à chaque installation. Rend None quand l'invite est
        interrompue (Ctrl+C, fin de l'entrée).
        """
        from script.todo import todo_prefs

        choisi = todo_prefs.get("apertus_progress")
        if choisi in ("tui", "cli"):
            return choisi
        print(f"\n{t('Interface:')}")
        print(f"  [1] {t('TUI form')}")
        print(f"  [2] {t('Classic questions (line by line)')} *")
        print(f"  {t('(change the default in TODO > Configuration)')}")
        try:
            choix = input(t("Choice (1-2, default 2): ")).strip()
        except (KeyboardInterrupt, EOFError):
            print()
            return None
        return "tui" if choix == "1" else "cli"

    def _apertus_jouer(self, liste, cle, depart, moteur_cle):
        """Joue les étapes à partir de `depart`, et s'arrête à la première
        qui échoue.

        Rend le rang de l'étape en échec, ou 0 si tout est passé. Une étape
        dont le test de complétion répond déjà 0 est sautée : c'est ce qui
        rend une reprise bon marché après un téléchargement réussi.

        L'étape de version est la seule dont le CODE DE RETOUR ne suffit
        pas : un moteur trop ancien répond 0 et annonce son numéro. La
        comparaison se fait donc sur sa sortie, avant que le modèle ne se
        télécharge.

        Un Ctrl+C pendant une étape note l'étape interrompue au journal et
        rend son rang, comme un écran plein fermé avant la fin : la reprise
        se propose alors au lieu que l'interruption ferme tout le CLI.
        """
        try:
            return self._apertus_jouer_etapes(liste, cle, depart, moteur_cle)
        except KeyboardInterrupt:
            from script.todo.assistant import apertus_state as apt_state

            rang = min(
                max(int(apt_state.lire(cle).get("etape_faite") or 0) + 1, depart),
                len(liste),
            )
            apt_state.interrompre(cle, liste[rang - 1].cle)
            print()
            print(
                "⏸  "
                + t("Interrupted before step %s/%s; Install or resume picks up there.")
                % (rang, len(liste))
            )
            return rang

    def _apertus_jouer_etapes(self, liste, cle, depart, moteur_cle):
        """Le corps de `_apertus_jouer`, sans la garde de l'interruption.

        Une étape qui peut démarrer le service ou tirer le modèle est notée
        AVANT de tourner : interrompue, elle a pu le faire. Sortie en erreur,
        elle rend au journal la valeur d'avant — un installateur qui échoue
        n'a rien démarré qu'une désinstallation doive arrêter.
        """
        from script.todo.assistant import apertus as apt
        from script.todo.assistant import apertus_state as apt_state

        debut = time.time()
        total = len(liste)
        for rang, etape in enumerate(liste, 1):
            if rang < depart:
                continue
            print(f"\n  → {rang}/{total} {t(etape.label)}")
            if etape.deja_fait:
                fait, _ = self.execute.exec_command_live(
                    etape.deja_fait,
                    source_erplibre=False,
                    quiet=True,
                    return_status_and_output=True,
                )
                if fait == 0:
                    apt_state.avancer(cle, rang, int(time.time() - debut))
                    continue
            avant = self._apertus_noter_marques(cle, moteur_cle, etape.cle)
            code, sortie = self.execute.exec_command_live(
                etape.commande,
                source_erplibre=False,
                return_status_and_output=True,
            )
            texte = "\n".join(sortie or [])
            if code != 0:
                self._apertus_rendre_marques(cle, liste, moteur_cle, etape.cle, avant)
                pourquoi = self._apertus_diagnostic(etape, moteur_cle, texte)
                if not etape.critique:
                    print(f"  ⚠️  {t(etape.label)} — {code}")
                    if pourquoi:
                        print(f"  ⚠️  {pourquoi}")
                    apt_state.avancer(cle, rang, int(time.time() - debut))
                    continue
                if pourquoi:
                    print(f"⛔ {pourquoi}")
                apt_state.noter_echec(cle, etape.cle, etape.label, code, texte)
                print(
                    "⛔ "
                    + t("Step %s/%s (%s) failed with code %s.")
                    % (rang, total, t(etape.label), code)
                )
                return rang
            apt_state.avancer(cle, rang, int(time.time() - debut))
        apt_state.terminer(cle, int(time.time() - debut))
        return 0

    def _apertus_noter_marques(self, cle, moteur_cle, etape_cle):
        """Note au journal ce que l'étape `etape_cle`, sur le point de
        tourner, peut poser : le service lancé, le modèle tiré. Rend le
        journal d'avant, que `_apertus_rendre_marques` relit sur un échec.
        """
        from script.todo.assistant import apertus as apt
        from script.todo.assistant import apertus_state as apt_state

        avant = apt_state.lire(cle)
        if apt.lance_le_service(moteur_cle, etape_cle):
            apt_state.noter_service(cle)
        if apt.tire_le_modele(moteur_cle, etape_cle):
            apt_state.noter_tire(cle)
        return avant

    def _apertus_rendre_marques(self, cle, liste, moteur_cle, etape_cle, avant):
        """Après l'échec de l'étape `etape_cle`, rend au journal les marques
        d'`avant` : un installateur qui échoue n'a, le plus souvent, rien
        posé qu'une désinstallation doive défaire.

        Le service fait exception quand il répond MAINTENANT alors que la
        marque d'avant était fausse : l'installateur d'Ollama démarre son
        unité en sortant, même en erreur, et une étape qui lance le service
        ne tourne que si aucun service ne répondait. Le test de complétion
        de l'étape de service tranche.
        """
        from script.todo.assistant import apertus as apt
        from script.todo.assistant import apertus_state as apt_state

        if apt.lance_le_service(moteur_cle, etape_cle):
            lance = bool(avant.get("service_lance"))
            if not lance:
                service = next((e for e in liste if e.cle == "service"), None)
                if service is not None and service.deja_fait:
                    code, _ = self.execute.exec_command_live(
                        service.deja_fait,
                        source_erplibre=False,
                        quiet=True,
                        return_status_and_output=True,
                    )
                    lance = code == 0
            apt_state.noter_service(cle, lance)
        if apt.tire_le_modele(moteur_cle, etape_cle):
            apt_state.noter_tire(cle, bool(avant.get("modele_tire")))

    def _apertus_diagnostic(self, etape, moteur_cle, texte):
        """Ce qu'une étape en échec apprend à l'utilisateur.

        Trois étapes échouent pour une raison qu'on peut nommer, et la
        nommer évite d'avoir à lire la sortie brute : la version du moteur,
        le sudo qui réclame un mot de passe, la place manquante. Les autres
        rendent une chaîne VIDE — leur sortie est déjà à l'écran, et répéter
        leur libellé sous la ligne qui le porte déjà n'ajoute rien.

        Un moteur INTROUVABLE se distingue d'un moteur trop ancien : la
        commande de version n'imprime alors aucun numéro, et annoncer une
        version périmée enverrait chercher une mise à jour là où il n'y a
        rien d'installé.

        Le service et l'attente du modèle impriment, sur la cible, une
        marque fixe quand un autre modèle tient le port ou que le moteur
        meurt au démarrage. La marque se reconnaît dans la sortie, et sa
        phrase traduite remplace la ligne anglaise.
        """
        import re

        from script.todo.assistant import apertus as apt

        if etape.cle == "cle" or apt.MARQUE_CLE in (texte or ""):
            return t(
                "The API key is missing on the target; Start over sets it again"
                " from the vault."
            )
        if etape.cle in ("service", "tirer"):
            for marque in (apt.MARQUE_PORT_PRIS, apt.MARQUE_MORT):
                trouve = re.search(
                    re.escape(marque) + r": (\d+)(?:, not (\S+))?", texte or ""
                )
                if not trouve:
                    continue
                if marque == apt.MARQUE_PORT_PRIS:
                    return t("Port %s already serves another model, not %s.") % (
                        trouve.group(1),
                        trouve.group(2) or "Apertus",
                    )
                return t("%s stopped while starting; the end of %s says why.") % (
                    apt.MOTEURS[moteur_cle].nom,
                    f"~/.apertus-{moteur_cle}.log",
                )
        if etape.cle == "version":
            moteur = apt.MOTEURS[moteur_cle]
            lignes = [x for x in (texte or "").strip().splitlines() if x]
            if not lignes:
                return f"{t('Binary not found at: ')}{moteur.binaire}"
            return t("%s %s is too old; Apertus needs %s (xIELU activation).") % (
                moteur.nom,
                lignes[-1][:40],
                moteur.version_min,
            )
        if etape.cle == "plateforme":
            return (
                t("This engine needs %s; this target runs something else.")
                % apt.MOTEURS[moteur_cle].plateforme
            )
        if etape.cle == "sudo":
            return t("This host needs an interactive sudo password.")
        if etape.cle == "place":
            modele = apt.MODELES[self._apertus_state()["modele"]]
            return t("Not enough space: %s needed, %s free.") % (
                self._apertus_gio(
                    apt.place_requise(modele, self._apertus_state()["moteur"])
                ),
                "?",
            )
        return ""

    def _apertus_jouer_tui(self, liste, cle, depart, moteur_cle):
        """Le même jeu d'étapes, en plein écran.

        Rend le rang de l'étape en échec, 0 si tout est passé, et None
        quand l'écran plein ne peut pas s'ouvrir — bibliothèque absente,
        terminal inapte. L'appelant retombe alors sur le rendu texte, qui
        n'a pas de prérequis.

        Le journal suit le rendu texte : une étape non critique en échec
        compte comme franchie, et l'étape qui peut lancer le service ou
        tirer le modèle est notée au lancement de sa commande, puis rendue
        sur un échec.
        Un écran fermé avant la fin rend le rang de la première étape qui
        n'a pas abouti, notée interrompue : l'installation se reprend là,
        au lieu de passer pour terminée. Un Ctrl+C pendant que l'étape en
        cours s'achève coupe aussi : ce que son fil note ensuite est ignoré,
        l'interruption étant déjà écrite.
        """
        from script.todo import textual_setup
        from script.todo.assistant import apertus as apt
        from script.todo.assistant import apertus_state as apt_state

        if not textual_setup.ensure():
            return None
        try:
            from script.todo.apertus_form import run_apertus_progress
        except ImportError:
            return None

        vu = {"rang": depart - 1, "coupe": False, "avant": {}}

        def lancement(rang, etape_cle):
            if not vu["coupe"]:
                vu["avant"] = self._apertus_noter_marques(cle, moteur_cle, etape_cle)

        def note(rang, etape_cle, code, texte, secondes, sautee=False):
            if vu["coupe"]:
                return
            vu["rang"] = rang
            etape = liste[rang - 1]
            if code != 0 and not sautee:
                self._apertus_rendre_marques(
                    cle, liste, moteur_cle, etape_cle, vu["avant"]
                )
            if code == 0 or not etape.critique:
                apt_state.avancer(cle, rang, secondes)
            else:
                apt_state.noter_echec(cle, etape_cle, etape.label, code, texte)

        try:
            echec = run_apertus_progress(
                liste, depart, on_step=note, on_launch=lancement
            )
        except KeyboardInterrupt:
            echec = None
        if echec is None:
            # L'étape coupée en route garde les marques notées à son
            # lancement : la désinstallation a de quoi défaire ce qu'elle a
            # pu poser.
            vu["coupe"] = True
            rang = min(vu["rang"] + 1, len(liste))
            apt_state.interrompre(cle, liste[rang - 1].cle)
            print(
                "⏸  "
                + t("Interrupted before step %s/%s; Install or resume picks up there.")
                % (rang, len(liste))
            )
            return rang
        if not echec:
            apt_state.terminer(cle)
        return echec

    def _apertus_reprise(self, ctx):
        """L'écran d'une installation interrompue : ce qui est fait, ce qui a
        cassé, et par où repartir.

        Le dictionnaire reçu vient de `apertus.contexte_reprise`, qui ne fait
        aucune entrée-sortie : le rendu texte et le rendu plein écran
        décrivent donc forcément le même état.

        Rend le rang de départ, ou None pour renoncer.
        """
        print(t("Interrupted install on %s.") % (ctx["debut"] or "?"))
        print()
        for etape in ctx["etapes"]:
            print(f"  {etape['icone']} {etape['rang']} {t(etape['label'])}")
        print()
        print(
            "  "
            + t("%s/%s steps, %s elapsed, %s attempts.")
            % (
                ctx["faites"],
                ctx["total"],
                self._apertus_duree(ctx["secondes"]),
                ctx["tentatives"],
            )
        )
        if ctx["erreur"]:
            print("  " + t("Last error: %s") % ctx["erreur"].strip()[-200:])
        print()
        choices = [
            {"prompt_description": (t("Resume at step %s") % ctx["reprise_a"])},
            {"prompt_description": t("Start over")},
            {"prompt_description": t("See the full last output")},
        ]
        while True:
            try:
                status = click.prompt(self.fill_help_info(choices))
            except (KeyboardInterrupt, click.exceptions.Abort):
                print()
                return None
            print()
            if status == "0":
                return None
            if status == "1":
                return ctx["reprise_a"]
            if status == "2":
                return 1
            if status == "3":
                print(ctx["erreur"] or t("Nothing to do."))
                continue
            print(t("Command not found !"))

    def _apertus_installer(self):
        """Installer Apertus sur la cible, ou reprendre une installation.

        Le plan complet s'affiche AVANT la confirmation : tirer plusieurs
        gigaoctets sur une machine qu'on ne possède pas se décide en voyant
        les commandes, pas après.

        Une installation neuve demande où le moteur écoutera
        (`_apertus_ecoute`) ; une reprise garde l'écoute et la clé que note
        le journal, comme une installation qui retrouve notre serveur en
        marche : il a été lancé avec elles. La clé d'une installation protégée se range dans le
        coffre et se pose sur la cible après le oui, avant la première
        étape.
        """
        from script.todo.assistant import apertus as apt
        from script.todo.assistant import apertus_state as apt_state

        state = self._apertus_state()
        cible = state["cible"]
        cle = self._apertus_cle(cible)
        moteur = apt.MOTEURS[state["moteur"]]
        modele = apt.MODELES[state["modele"]]

        depart = 1
        port = None
        repris = False
        etat = apt_state.lire(cle)
        a_reprendre = apt_state.a_reprendre(cle)
        pose = (etat.get("moteur"), etat.get("modele"))
        if pose != (state["moteur"], state["modele"]) and apt.a_pose(etat):
            # Le journal ne tient qu'une installation par cible : en ouvrir
            # une autre effacerait la seule trace d'un serveur qui tourne
            # peut-être encore, ou de poids sur le disque, et Désinstaller
            # ne saurait plus les atteindre.
            phrase = t(
                "This target already has %s with %s; uninstall it before"
                " installing another engine or model."
            )
            print(
                "⛔ "
                + phrase
                % (
                    apt.MOTEURS[pose[0]].nom,
                    self._apertus_nom(apt.MODELES[pose[1]], pose[0]),
                )
            )
            return
        if pose == (state["moteur"], state["modele"]):
            # Le même modèle, posé sous une référence que le catalogue ne
            # nomme plus : reprendre tirerait l'autre build à côté du
            # premier, et recommencer effacerait la seule trace de celui
            # qui tourne. La désinstallation, qui lit la référence notée,
            # passe d'abord.
            servie = self._apertus_pose()[3]
            if servie != modele.reference[moteur.cle]:
                phrase = t(
                    "This target serves %s, which the catalogue no longer names"
                    " for this model; remove it before installing %s."
                )
                print("⛔ " + phrase % (servie, modele.reference[moteur.cle]))
                return
        if a_reprendre and pose != (state["moteur"], state["modele"]):
            # Le rang noté désigne une étape d'une AUTRE liste : la reprendre
            # sauterait des étapes qui n'ont jamais tourné pour ce moteur.
            phrase = t(
                "The interrupted install on this target used %s and %s;"
                " this one starts over."
            )
            print(phrase % pose)
            a_reprendre = False
        note = self._apertus_note()
        ecoute, titre_cle = note["ecoute"], note["cle"]
        if a_reprendre:
            # Une reprise garde le port de la tentative : les étapes déjà
            # franchies y ont lancé le moteur.
            port = self._apertus_port()
            liste = apt.etapes(
                state["moteur"],
                state["modele"],
                cible,
                port=port,
                gpu=state["gpu"],
                ecoute=ecoute,
                cle=bool(titre_cle),
            )
            ctx = apt.contexte_reprise(apt_state.lire(cle), liste)
            depart = self._apertus_reprise(ctx)
            if depart is None:
                return
            if depart == 1:
                # Tout recommencer sonde de nouveau le port. Le journal reste
                # tel quel jusqu'à la confirmation, où `commencer` le
                # remplace : renoncer avant ne perd pas la trace de ce que la
                # tentative précédente a lancé. Une reprise, de même, ne
                # touche au journal qu'après le oui.
                port = None
        if port is None:
            port, repris = self._apertus_sonder_port(
                state["moteur"], state["modele"], cible
            )
            if port is None:
                return
            meme = pose == (state["moteur"], state["modele"])
            if repris and not meme:
                # Seule l'installation que le journal décrit sait comment le
                # serveur qui tourne a été lancé : un serveur qu'il ne décrit
                # pas se défait d'abord.
                phrase = t(
                    "%s already runs this model on port %s, launched outside"
                    " this install record; stop it before installing here."
                )
                print("⛔ " + phrase % (moteur.nom, port))
                return
            if repris or (meme and apt.a_pose(etat)):
                # Un serveur lancé par cette installation garde SON écoute et
                # SA clé : l'étape de service le trouve et se saute, si bien
                # qu'une autre réponse ne serait notée qu'au journal, et le
                # moteur resterait ouvert là où le journal le dit fermé. La
                # sonde ne le voit pas toujours — LocalAI ne reçoit pas de
                # port, une cible sans pgrep ne se sonde pas —, d'où le
                # journal, qui dit qu'il a pu être lancé.
                print(
                    "ℹ️  "
                    + t(
                        "This install keeps where the engine listens and its key;"
                        " uninstall it to change them."
                    )
                )
            else:
                choix = self._apertus_ecoute(state["moteur"], cible)
                if choix is None:
                    return
                ecoute, titre_cle = choix
        liste = apt.etapes(
            state["moteur"],
            state["modele"],
            cible,
            port=port,
            gpu=state["gpu"],
            ecoute=ecoute,
            cle=bool(titre_cle),
        )

        print(f"{t('Target')} : {cible['label']}")
        print(f"⚙️  {moteur.nom} ({moteur.licence})")
        print(
            f"🧠 {self._apertus_nom(modele, moteur.cle)} —"
            f" {self._apertus_gio(apt.taille_pour(modele, state['moteur']))},"
            f" {t('%s tokens of context') % apt.contexte_utile(modele)}"
        )
        besoin = apt.place_requise(modele, state["moteur"])
        print(f"💾 {self._apertus_gio(besoin)}")
        if moteur.option_ecoute:
            print(
                f"🔌 {ecoute}:{port}"
                + (f"  🔑 {titre_cle}" if titre_cle and moteur.variable_cle else "")
            )
        if moteur.cle == "vllm":
            print(f"   {modele.reference['vllm']}")
        for phrase in self._apertus_mises_en_garde(modele, moteur.cle):
            print(f"   ⚠️  {phrase}")
        if moteur.cle == "mlx" and modele.mlx_source:
            # La conversion tire les poids pleins AVANT d'écrire la version
            # quantifiée : annoncer la seule taille finale tromperait de 130 Go.
            print(
                "   " + t("No MLX build is published; the model is converted locally.")
            )
        print()
        print(t("Will execute:"))
        print(apt.plan_lisible(liste[depart - 1 :]))
        print()
        try:
            reponse = click.prompt(
                f"{t('Run these %s steps?') % (len(liste) - depart + 1)} (o/N)",
                default="n",
                show_default=False,
            )
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        if not self._is_yes(reponse):
            print(t("Cancelled."))
            return
        # La dernière question passe AVANT la première écriture : renoncer
        # à cette invite laisse le journal tel qu'il était.
        rendu = self._apertus_ask_ui()
        if rendu is None:
            print(t("Cancelled."))
            return

        if depart > 1:
            apt_state.reprendre(cle)
        else:
            # Une clé déjà rangée sous ce titre se garde : la reposer rend
            # au serveur repris le fichier qu'il lit, sans la changer.
            if titre_cle and not self._apertus_poser_cle(cible, titre_cle):
                return
            apt_state.commencer(
                cle,
                state["moteur"],
                state["modele"],
                len(liste),
                port=port,
                gpu=state["gpu"],
                reference=modele.reference[moteur.cle],
                ecoute=ecoute,
                cle=titre_cle,
            )
        echec = None
        if rendu == "tui":
            echec = self._apertus_jouer_tui(liste, cle, depart, state["moteur"])
        if echec is None:
            echec = self._apertus_jouer(liste, cle, depart, state["moteur"])
        print()
        if echec:
            return
        print("✅ " + t("Apertus answers on this target."))
        self._apertus_verifier()

    def _apertus_verifier(self):
        """Sonder la cible et proposer de retenir le serveur.

        Une cible distante se sonde d'abord SUR elle-même, par la connexion
        de l'installation : un moteur qui n'écoute que sur sa boucle locale
        ne répond pas d'ici, et le dire absent serait faux. Le serveur se
        retient ensuite là où il se joint d'ici — sa boucle locale, son
        adresse, ou l'extrémité locale d'un tunnel (`_apertus_acces`).

        L'enregistrement passe par le chemin existant du registre, qui
        n'a qu'un seul auteur dans tout le dépôt. L'hébergement noté est
        celui de la CIBLE : derrière un tunnel, l'adresse locale classerait
        sur la boucle locale un serveur d'une autre machine. Un serveur
        protégé est noté avec la référence de sa clé au coffre.

        Un serveur joint par un tunnel de session n'est pas retenu : la
        fiche survivrait au tunnel et désignerait un port d'ici libre, que
        n'importe quel processus pourrait prendre — et recevoir la clé. Seul
        un `LocalForward` déclaré, que le balayage remonte, le rend durable.
        """
        from script.todo.assistant import apertus as apt

        state = self._apertus_state()
        cible = state["cible"]
        moteur = apt.MOTEURS[state["moteur"]]
        port = self._apertus_port()
        note = self._apertus_note()
        cle = bool(note["cle"]) and bool(moteur.variable_cle)
        if cible.get("kind") != "local":
            presents = self._apertus_sonde_distante(cible, moteur.cle, port, cle)
            if presents is None:
                print(t("Nothing answers on port %s of this target.") % port)
                return
            if not presents:
                print(
                    t("%s answers on %s, without any Apertus model.")
                    % (moteur.nom, f"{cible['label']}:{port}")
                )
                return
            print(f"✅ {moteur.nom} — {cible['label']}:{port} · {', '.join(presents)}")
        acces = self._apertus_acces(cible, port, note["ecoute"])
        if acces is None:
            return
        hote, port_ici, tunnel = acces
        jeton = self._apertus_jeton(note["cle"]) if cle else ""
        corps = llm_fp.collect(
            hote, port_ici, budget=2.0, http_get=self._apertus_http_get(jeton)
        )
        empreinte = llm_fp.identify(corps, port=port_ici, host=hote) if corps else None
        if empreinte is None or not empreinte.software:
            if cible.get("kind") == "local":
                print(t("Apertus is not installed on this target."))
            else:
                # La sonde sur la cible a répondu : le moteur est posé.
                print(
                    t("%s answers on the target, but not from here through %s.")
                    % (moteur.nom, f"{hote}:{port_ici}")
                )
            return
        print(f"✅ {empreinte.software} — {hote}:{port_ici}")
        if any(tunnel is o for o in state.get("tunnels", {}).values()):
            print(
                t(
                    "This tunnel lasts only for this session, so the server is"
                    " not kept; declare the tunnel in ~/.ssh/config to keep it."
                )
            )
            return
        # L'hébergement se décide dans _llm_keep : un serveur joint par un
        # tunnel est classé par ce que le tunnel joint, un serveur joint
        # directement par son adresse, qui est alors celle de la cible.
        reglages = {}
        if cle:
            reglages["secret_ref"] = f"kdbx:{note['cle']}"
        # Le port noté, et non un balayage des ports connus : un port libre
        # pris par l'installation n'est pas forcément parmi eux.
        self._llm_keep(
            [(hote, port_ici, empreinte)],
            tunnels=[tunnel] if tunnel else (),
            reglages={(hote, port_ici): reglages},
        )

    def _apertus_discuter(self):
        """Entrée « Discuter avec le modèle » : Apertus, et nul autre serveur.

        La conversation générale parle au serveur courant du menu des
        serveurs LLM, qui peut servir un autre logiciel et un autre modèle.
        Le serveur se construit donc ici, depuis la cible et le moteur
        choisis, et devient le serveur courant pour le reste de la session.
        Une cible qui ne sert aucun Apertus propose l'installation, jamais
        un repli vers un autre serveur.
        """
        serveur = self._apertus_serveur(proposer=True)
        if serveur is None:
            return
        self._llm_state()["serveur"] = serveur
        self._llm_conversation()

    def _apertus_serveur(self, proposer):
        """Le serveur Apertus de la cible, son modèle choisi. `None` sinon.

        Une cible retenue au registre avec le même logiciel garde sa fiche,
        seul son modèle change. `proposer` offre l'installation quand rien ne
        sert Apertus ; le second passage, après l'installation, ne la
        propose plus.

        Le serveur se joint par `_apertus_acces` : un moteur distant qui
        n'écoute que sur sa boucle locale passe par un tunnel ssh, sondé
        d'abord sur la cible pour ne pas en ouvrir un vers rien. Sa fiche
        porte l'hébergement de la cible et, s'il est protégé, la référence
        de sa clé au coffre, que la conversation lui présente.
        """
        from script.todo.assistant import apertus as apt

        state = self._apertus_state()
        cible = state["cible"]
        moteur = apt.MOTEURS[state["moteur"]]
        port = self._apertus_port()
        note = self._apertus_note()
        cle = bool(note["cle"]) and bool(moteur.variable_cle)
        acces = None
        if cible.get("kind") == "local" or self._apertus_sonde_distante(
            cible, moteur.cle, port, cle
        ):
            acces = self._apertus_acces(cible, port, note["ecoute"])
        hote, port, _tunnel = acces or (cible["host"], port, None)
        adresse = f"{hote}:{port}"
        corps = None
        if acces is not None:
            jeton = self._apertus_jeton(note["cle"]) if cle else ""
            corps = llm_fp.collect(
                hote, port, budget=2.0, http_get=self._apertus_http_get(jeton)
            )
        empreinte = llm_fp.identify(corps, port=port, host=hote) if corps else None
        presents = self._apertus_presents(
            empreinte.models if empreinte else (), moteur.cle
        )
        if not presents:
            if empreinte is None and cible.get("kind") != "local":
                print(
                    f"{MARQUE['no']} "
                    + t("No Apertus can be reached on port %s of this target.") % port
                )
            elif empreinte is None:
                print(f"{MARQUE['no']} {t('Nothing answers on %s.') % adresse}")
            else:
                logiciel = empreinte.software or t("A server")
                dit = t("%s answers on %s, without any Apertus model.") % (
                    logiciel,
                    adresse,
                )
                print(f"{MARQUE['no']} {dit}")
            if not proposer:
                return None
            try:
                reponse = click.prompt(t("Install it now? (y/n)"), default="n")
            except (KeyboardInterrupt, click.exceptions.Abort):
                print()
                return None
            if not self._is_yes(reponse):
                return None
            self._apertus_installer()
            return self._apertus_serveur(proposer=False)
        modele = self._apertus_choisir(presents)
        if not modele:
            return None
        connus = llm_servers.load(get_config=self._llm_get_config)
        logiciel = empreinte.software or moteur.cle
        # Le logiciel compte autant que l'adresse : plusieurs moteurs se
        # partagent le port 8080, et une fiche d'un autre logiciel garderait
        # sa racine d'API et sa clé du coffre.
        fiche = next(
            (
                s
                for s in connus
                if (s.host, s.port, s.software) == (hote, port, logiciel)
            ),
            None,
        )
        if fiche is not None:
            return replace(fiche, model=modele)
        return llm_servers.Server(
            handle="",
            label="Apertus",
            host=hote,
            port=port,
            software=logiciel,
            model=modele,
            # La classe de la CIBLE : derrière un tunnel, `hote` est la
            # boucle locale d'ici et classerait local un serveur distant.
            hosting=llm_caps.classify_hosting(cible["host"]),
            secret_ref=f"kdbx:{note['cle']}" if cle else "",
        )

    @staticmethod
    def _apertus_presents(catalogue, moteur_cle):
        """Les noms Apertus d'un catalogue, tels qu'il faut les demander.

        Un nom se reconnaît à « apertus », casse ignorée : c'est ce que
        l'installation atteste sur llama.cpp et LocalAI, dont le nom servi
        n'est pas la référence. Sous MLX, le
        dépôt source d'une conversion figure au catalogue, qui lit le cache
        Hugging Face, alors que le moteur sert le répertoire converti : la
        source se remplace par la référence convertie, celle que l'étape
        « repondre » de l'installation interroge.
        """
        from script.todo.assistant import apertus as apt

        converti = {}
        if moteur_cle == "mlx":
            converti = {
                m.mlx_source.lower(): m.reference["mlx"]
                for m in apt.MODELES.values()
                if m.mlx_source
            }
        presents = []
        for nom in catalogue:
            if "apertus" not in nom.lower():
                continue
            nom = converti.get(nom.lower(), nom)
            if nom not in presents:
                presents.append(nom)
        return presents

    def _apertus_choisir(self, presents):
        """Le modèle servi à qui parler. Chaîne vide si on renonce.

        Celui choisi en « Modèle » est pris sans question quand le serveur le
        sert. Sinon la liste des Apertus présents se pose, même réduite à un
        seul : elle apprend que ce n'est pas le modèle choisi qui répondra.
        """
        from script.todo.assistant import apertus as apt

        state = self._apertus_state()
        moteur_cle = state["moteur"]
        voulu = apt.MODELES[state["modele"]]
        reference = voulu.reference.get(moteur_cle, "").lower()
        for nom in presents:
            if nom.lower() == reference:
                return nom
        # Un nom de modèle ne s'affiche que s'il désigne une seule entrée du
        # catalogue : deux entrées qui partagent une référence ne disent pas
        # laquelle est servie, et le nom brut le dit alors mieux.
        par_reference = collections.defaultdict(list)
        for m in apt.MODELES.values():
            par_reference[m.reference.get(moteur_cle, "").lower()].append(
                self._apertus_nom(m, moteur_cle)
            )
        noms = {ref: n[0] for ref, n in par_reference.items() if len(n) == 1}
        print(
            t("%s is not on this server. Which Apertus model?")
            % self._apertus_nom(voulu, moteur_cle)
        )
        choices = [
            {"prompt_description": noms.get(nom.lower(), nom)} for nom in presents
        ]
        try:
            status = click.prompt(self.fill_help_info(choices))
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return ""
        print()
        if status == "0":
            return ""
        try:
            rang = int(status)
        except ValueError:
            rang = 0
        if 1 <= rang <= len(presents):
            return presents[rang - 1]
        print(t("Command not found !"))
        return ""

    def _apertus_desinstaller(self):
        """Défaire ce que le journal note pour la cible : les gestes de
        `apertus.desinstaller`, selon le moteur. Le moteur reste posé.

        Le moteur, le modèle, le port et la note du service lancé sont ceux
        du journal de la cible : changer de moteur dans le menu ne fait pas
        désinstaller un modèle qui n'a jamais été posé, en laissant tourner
        celui qui l'a été. Le journal n'est oublié que si chaque geste a
        réussi, ou sur demande.

        La cible se retape en entier : le geste n'est pas réversible sans
        retélécharger plusieurs gigaoctets, et un menu qui l'exécute sur une
        confirmation d'une lettre se trompe de machine un jour.
        """
        from script.todo.assistant import apertus as apt
        from script.todo.assistant import apertus_state as apt_state

        state = self._apertus_state()
        cible = state["cible"]
        cle = self._apertus_cle(cible)
        etat = apt_state.lire(cle)
        if not etat:
            print(t("Apertus is not installed on this target."))
            return
        if (
            etat.get("moteur") not in apt.MOTEURS
            or etat.get("modele") not in apt.MODELES
        ):
            # Un journal écrit par une autre version nomme ce que celle-ci ne
            # sait pas défaire ; se rabattre sur les choix de la session
            # retirerait ce que le journal n'a jamais dit posé.
            phrase = t(
                "The install record of this target names %s and %s, which this"
                " version does not know; uninstall from the version that installed it."
            )
            print("⛔ " + phrase % (etat.get("moteur"), etat.get("modele")))
            return
        # Ce que le journal dit posé, et non ce que la session propose.
        moteur, modele, port, reference = self._apertus_pose()
        liste = apt.desinstaller(
            moteur,
            modele,
            cible,
            port=port,
            reference=reference,
            service_lance=bool(etat.get("service_lance")),
            cle=bool(etat.get("cle")),
            modele_tire=bool(etat.get("modele_tire")),
        )
        print(t("Will execute:"))
        print(apt.plan_lisible(liste))
        if moteur == "ollama" and not etat.get("modele_tire"):
            # Le plan sans retrait ne dit pas pourquoi : le modèle était là
            # avant, ou un journal plus ancien n'a pas noté qui l'a tiré.
            print(
                "ℹ️  "
                + t(
                    "%s stays: this install record does not say it pulled it;"
                    " ollama rm %s removes it."
                )
                % (reference, reference)
            )
        print()
        try:
            saisie = click.prompt(t("Retype the target in full to remove it")).strip()
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        if saisie != cible["label"]:
            print(t("Destination not retyped — nothing was sent."))
            return
        # Chaque étape joue, même après un échec : le service s'arrête même
        # quand le retrait des poids n'a pas abouti.
        echecs = []
        for rang, etape in enumerate(liste, 1):
            code = self.execute.exec_command_live(etape.commande, source_erplibre=False)
            if code != 0:
                echecs.append((rang, etape, code))
        if not echecs:
            apt_state.oublier(cle)
            print(t("Removed."))
            return
        # Le journal est la seule trace du moteur, du modèle, du port et de
        # la référence : il n'est effacé que sur demande explicite, une
        # cible injoignable ou un démon arrêté pouvant laisser le serveur.
        for rang, etape, code in echecs:
            print(
                "⛔ "
                + t("Step %s/%s (%s) failed with code %s.")
                % (rang, len(liste), t(etape.label), code)
            )
        print(t("The install record of this target is kept, so Uninstall can retry."))
        try:
            reponse = click.prompt(
                f"{t('Forget this install anyway?')} (o/N)",
                default="n",
                show_default=False,
            )
        except (KeyboardInterrupt, click.exceptions.Abort):
            print()
            return
        if self._is_yes(reponse):
            apt_state.oublier(cle)
            print(t("Forgotten."))

    # ------------------------------------------------------------------
    # Panorama : ce qui existe, ce que ça coûte, et depuis quand on le sait.
    # ------------------------------------------------------------------

    def _panorama_label(self):
        """L'âge du relevé, en suffixe de l'entrée de menu. Le menu lit
        l'horloge ; le module du panorama la reçoit.

        L'âge passe avant le verdict parce que c'est lui qui se vérifie : un
        lecteur qui voit « 200 jours » n'a pas besoin qu'on lui dise que
        c'est vieux.
        """
        from datetime import date

        from script.todo.assistant import panorama as pan

        aujourdhui = date.today()
        return (
            t("%s d") % pan.age_jours(aujourdhui) + f" · {t(pan.fraicheur(aujourdhui))}"
        )

    def _panorama(self):
        """Le panorama : les moteurs, les modèles, et la date du relevé."""
        from datetime import date

        from script.todo.assistant import panorama as pan

        print(f"🗺 {t('A survey has a shelf life; this one carries its date.')}")
        while True:
            choices = [
                {"prompt_description": (f"{t('The engines')}  ({len(pan.MOTEURS)})")},
                {
                    "prompt_description": (
                        f"{t('The open models')}  ({len(pan.MODELES)})"
                    )
                },
                {"prompt_description": t("The full guide")},
            ]
            aujourdhui = date.today()
            print(
                t("Surveyed on %s, %s days ago.")
                % (pan.DATE_RELEVE.isoformat(), pan.age_jours(aujourdhui))
                + f"  {t(pan.fraicheur(aujourdhui))}"
            )
            try:
                status = click.prompt(self.fill_help_info(choices))
            except (KeyboardInterrupt, click.exceptions.Abort):
                print()
                return
            print()
            if status == "0":
                return
            if status == "1":
                self._panorama_moteurs()
            elif status == "2":
                self._panorama_modeles()
            elif status == "3":
                print("  📖 doc/LLM_OUVERTS.md · doc/LLM_OUVERTS.fr.md")
            else:
                print(t("Command not found !"))

    @staticmethod
    def _panorama_dit(etiquette, valeur, largeur=22):
        """Une ligne de fiche : une étiquette alignée, puis sa valeur."""
        print(f"     {etiquette:<{largeur}} {valeur}")

    def _panorama_moteurs(self):
        """Les moteurs, une fiche chacun.

        Une fiche plutôt qu'un tableau : les colonnes utiles ici sont des
        phrases — les formats consommés, les plateformes — et un tableau les
        tronquerait ou déborderait de la largeur du terminal.
        """
        from script.todo.assistant import panorama as pan

        langue = get_lang()

        def ecrit(valeur):
            return pan.typographie(valeur, langue)

        for moteur in pan.MOTEURS.values():
            print(
                f"\n  ⚙️  {moteur.nom}  ·  {ecrit(moteur.licence)}"
                f"  ·  :{moteur.port}{moteur.api}"
            )
            self._panorama_dit(t("formats"), ecrit(moteur.formats))
            self._panorama_dit(t("platforms"), ecrit(moteur.plateformes))
            self._panorama_dit(t("minimum for Apertus"), ecrit(moteur.version_min))
            print(f"     ✅ {moteur.force[langue]}")
            print(f"     ⚠️  {moteur.faiblesse[langue]}")
        if pan.NON_RELEVES:
            print(f"\n  {t('Not surveyed yet: %s') % ', '.join(pan.NON_RELEVES)}")

    def _panorama_modeles(self):
        """Les modèles ouverts, une fiche chacun.

        Le cache par jeton est affiché à côté du contexte, et non ailleurs :
        c'est leur produit qui dit si une fenêtre annoncée est payable, et les
        séparer laisserait croire que le contexte est gratuit. La note vient
        en dernier, quand elle existe : certaines mises en garde — une
        fenêtre extrapolée, un champ qu'un agent doit renvoyer — n'existent
        que là.
        """
        from script.todo.assistant import panorama as pan

        langue = get_lang()

        def ecrit(valeur):
            return pan.typographie(valeur, langue)

        for modele in pan.MODELES.values():
            print(f"\n  🧠 {modele.nom}  ·  {modele.editeur}")
            self._panorama_dit(t("parameters"), ecrit(modele.parametres))
            self._panorama_dit(t("architecture"), modele.architecture[langue])
            self._panorama_dit(t("context"), ecrit(modele.contexte))
            self._panorama_dit(t("KV cache per token"), ecrit(modele.kv_par_jeton))
            self._panorama_dit(t("licence"), ecrit(modele.licence))
            self._panorama_dit(t("weights"), ecrit(modele.poids))
            self._panorama_dit(t("engines"), modele.moteurs[langue])
            self._panorama_dit(t("coding"), modele.codage[langue])
            print(f"     ✅ {modele.forces[langue]}")
            print(f"     ⚠️  {modele.faiblesses[langue]}")
            if modele.note[langue]:
                print(f"     ℹ️  {modele.note[langue]}")
