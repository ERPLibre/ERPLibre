#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Installer Apertus : quelles étapes, dans quel ordre, sur quelle machine.

Le module est PUR. Il ne lit aucun fichier, n'ouvre aucune connexion et
n'exécute rien : il rend des listes d'`Etape` que l'appelant lance, et des
dictionnaires que l'appelant affiche. La persistance vit dans
`apertus_state`, l'exécution dans le mixin du menu. Cette séparation est ce
qui permet de tester l'ordre des étapes et le texte des commandes sans
machine ni réseau.

**L'ordre des étapes porte une garantie.** La version du moteur se vérifie
AVANT que le modèle ne se télécharge. Un moteur trop ancien ne connaît pas
l'activation xIELU d'Apertus : il accepte le fichier, puis produit du
charabia ou refuse de charger. Placer le contrôle après le téléchargement
coûte plusieurs gigaoctets pour apprendre une version.

**Le contexte par défaut est un piège mémoire.** Le cache clé-valeur d'un
Apertus 8B occupe 128 Kio par jeton — deux tenseurs, 32 couches, 8 têtes KV,
128 de dimension, 2 octets. Accepter les 65 536 jetons du modèle réserve donc
8 Gio par-dessus les poids. Les moteurs sont lancés avec un contexte plafonné.

**Aucun GGUF officiel n'existe.** L'éditeur publie ses poids et des
quantifications MLX et vLLM, pas de GGUF. Tout chemin passant par Ollama,
llama.cpp ou LocalAI dépend donc d'un quantificateur tiers, et le catalogue
ci-dessous ne retient que des dépôts qui déclarent leur licence.

**La famille 1.5 n'est pas visée.** Elle porte une autre architecture, exige
un fork épinglé de la bibliothèque de transformeurs et un compte pour être
téléchargée. Aucun des quatre moteurs ne la sert aujourd'hui.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass, field, replace

# Le modèle par défaut et le moteur par défaut, quand rien n'a été choisi.
MOTEUR_DEFAUT = "ollama"
MODELE_DEFAUT = "8b-q4"

# Plafond de contexte appliqué au lancement, en jetons. Le cache clé-valeur
# d'un 8B coûte 128 Kio par jeton : 8192 tient dans 1 Gio, 65536 en
# demanderait 8. Un modèle dont le contexte natif est plus court garde le
# sien.
CONTEXTE_PLAFOND = 8192

# Marge disque exigée en plus de la taille du modèle, en octets. Couvre les
# fichiers intermédiaires d'un téléchargement et le fichier de service.
MARGE_DISQUE = 2 * 1024**3

# Taille de groupe de la quantification MLX. C'est le défaut de l'outil, et
# le descendre gagne de la qualité contre de la mémoire.
MLX_GROUPE = 64

# Les générations de GPU NVIDIA, de la plus ancienne à la plus récente : les
# colonnes NVIDIA du tableau matériel de la documentation de vLLM, de Volta à
# Hopper, puis Blackwell (SM 10.x), que ce tableau ne liste pas.
# `Modele.vllm_gpu` en nomme une ou plusieurs ; l'ordre dit si d'autres, plus
# récentes, les suivent.
GPU_NVIDIA = ("Volta", "Turing", "Ampere", "Ada", "Hopper", "Blackwell")

# Les deux adresses d'écoute qu'offre l'installation. La boucle locale garde
# le modèle sur la cible : seul un tunnel ssh l'atteint d'ailleurs. Le joker
# ouvre toutes les interfaces, donc l'API à toute machine qui joint la cible.
ECOUTE_LOCALE = "127.0.0.1"
ECOUTE_RESEAU = "0.0.0.0"

# Les fichiers, RELATIFS au compte de la cible, qui portent la clé d'API d'un
# moteur protégé : la clé nue, que le service exporte dans la variable de son
# moteur, et l'en-tête complet, que curl lit par « -H @fichier ». Ni l'un ni
# l'autre ne passe la clé sur une ligne de commande, que /proc montre à tout
# compte de la machine ; l'environnement d'un processus, lui, ne se lit que
# par son propriétaire.
FICHIER_CLE = ".apertus-key"
FICHIER_ENTETE = ".apertus-key.header"

# Les noms qui désignent la boucle locale de la cible au bout d'un tunnel.
BOUCLES = ("127.0.0.1", "localhost", "::1")


@dataclass(frozen=True)
class Moteur:
    """Un logiciel qui sert le modèle sur une API HTTP.

    `version_min` est la première version qui connaît l'activation xIELU ;
    au-dessous, le modèle se charge mal ou pas du tout. `version_cmd` rend
    cette version sur la sortie standard, et `version_regex` en extrait le
    numéro. `chemin` est la racine de l'API compatible OpenAI, ce que sonde
    déjà le registre des serveurs du CLI.
    """

    cle: str
    nom: str
    licence: str
    port: int
    chemin: str
    version_min: str
    version_cmd: str
    version_regex: str
    binaire: str
    # Les autres noms sous lesquels le MÊME moteur s'installe. llama.cpp a
    # remplacé ses binaires par un exécutable unifié, et les paquets de
    # distribution livrent encore les anciens : chercher un seul nom déclare
    # absent un moteur présent.
    alias: tuple[str, ...] = ()
    # Le noyau que le moteur exige, tel que « uname -s » le rend. Vide = tous.
    # MLX est la pile d'Apple : elle ne s'installe pas ailleurs, et l'annoncer
    # tôt vaut mieux qu'un pip qui échoue à la compilation.
    plateforme: str = ""
    # Vrai quand le service charge un modèle qui doit DÉJÀ être sur le disque.
    # Ollama lance un démon qui ignore les modèles, et les trois autres tirent
    # le leur au premier lancement ; MLX, lui, refuse de démarrer sur un
    # chemin qui n'existe pas encore. L'ordre des étapes en dépend.
    modele_avant_service: bool = False
    # Ce qui doit précéder toute commande du moteur. Un installateur sans
    # privilège écrit sous le compte, et un shell non interactif n'a pas ce
    # répertoire sur son chemin : sans ce préfixe, l'étape suivante ne trouve
    # pas ce que la précédente vient de poser.
    prefixe: str = ""
    # Vrai quand le moteur reçoit son port sur SA ligne de commande. Le motif
    # qui le désigne s'y borne alors : deux serveurs du même moteur sur deux
    # ports ne se confondent pas, ni à l'arrêt ni à la sonde.
    port_au_lancement: bool = False
    # Vrai quand l'installation ou le service du moteur passe par sudo. Le
    # contrôle de sudo n'entre dans le plan que pour lui : un moteur posé sous
    # le compte n'a que faire d'un sudo qui réclame un mot de passe.
    sudo: bool = False
    # L'option qui fixe l'adresse d'écoute sur la ligne de commande du
    # moteur. Vide : le moteur n'en reçoit aucune, et c'est son propre
    # service qui décide — Ollama écoute sur la boucle locale.
    option_ecoute: str = ""
    # La variable d'environnement où le moteur lit sa clé d'API. Vide : il
    # n'en connaît aucune, et rien ne le protège une fois ouvert au réseau.
    variable_cle: str = ""
    # Vrai quand la clé ne garde qu'une partie des routes du moteur : ouvert
    # au réseau, il sert les autres à qui le joint, clé ou non.
    cle_partielle: bool = False

    @property
    def binaires(self) -> tuple[str, ...]:
        """Tous les noms qui valent « le moteur est là »."""
        return (self.binaire,) + self.alias

    @property
    def presence(self) -> str:
        """La commande qui répond 0 quand le moteur est installé."""
        tests = " || ".join(
            f"command -v {nom} >/dev/null 2>&1" for nom in self.binaires
        )
        return f"sh -c {shlex.quote(self.prefixe + tests)}"

    @property
    def version_test(self) -> str:
        """La commande qui LIT la version, l'affiche, et échoue si elle est
        trop ancienne.

        La comparaison vit dans le shell et non dans le lanceur, de sorte que
        le rendu texte et le rendu plein écran s'arrêtent exactement au même
        endroit sans qu'aucun des deux ne porte de cas particulier. La version
        trouvée est imprimée AVANT le test : c'est elle que le message
        d'erreur cite. Une version illisible n'imprime rien : le diagnostic
        dit alors le binaire introuvable plutôt qu'une version trop ancienne.
        """
        lecture = "{ " + self.prefixe + self.version_cmd + " ; } 2>&1"
        if self.cle == "llamacpp":
            seuil = self.version_min.lstrip("b")
            garde = f'[ "$v" -ge {seuil} ]'
            # « version: N » d'abord, la forme que le serveur imprime ; puis
            # « bN » ou « build N » bornés de part et d'autre par autre chose
            # qu'une lettre ou un chiffre. Sans ces bornes, le « b » d'une
            # empreinte de commit (« 1b2c3d4e ») ou de « built with » se lit
            # comme un numéro de construction. La sortie est gardée dans `s` :
            # les deux lectures la relisent, dans cet ordre, sans relancer le
            # binaire.
            borne = "[^[:alnum:]]"
            relit = """printf '%s\\n' "$s" | grep -oE"""
            return "sh -c " + shlex.quote(
                f"s=$({lecture}); "
                f"v=$({{ {relit} 'version: [0-9]+'; "
                f"{relit} '(^|{borne})(b|build )[0-9]+({borne}|$)'; }}"
                " | head -1 | grep -oE '[0-9]+' | head -1); "
                f'test -n "$v" && echo "b$v" && {garde}'
            )
        garde = (
            "[ \"$(printf '%s\\n%s\\n' "
            f'"{self.version_min}" "$v" | sort -V | head -1)" '
            f'= "{self.version_min}" ]'
        )
        extrait = r'grep -oE "[0-9]+\.[0-9]+\.[0-9]+" | head -1'
        return "sh -c " + shlex.quote(
            f'v=$({lecture} | {extrait}); echo "$v"; test -n "$v" && {garde}'
        )


MOTEURS: dict[str, Moteur] = {
    "ollama": Moteur(
        cle="ollama",
        nom="Ollama",
        licence="MIT",
        port=11434,
        chemin="/v1",
        # xIELU arrive dans les sources embarquées à cette version. Aucune
        # note de version ne le mentionne : seul un diff des sources le dit.
        version_min="0.12.6",
        version_cmd="ollama --version",
        version_regex=r"(\d+\.\d+\.\d+)",
        binaire="ollama",
        sudo=True,
    ),
    "llamacpp": Moteur(
        cle="llamacpp",
        nom="llama.cpp",
        licence="MIT",
        port=8080,
        chemin="/v1",
        # Numéro de construction, pas un numéro sémantique : la comparaison
        # se fait sur l'entier.
        version_min="b6671",
        version_cmd="llama --version 2>&1 || llama-server --version 2>&1",
        # Trois formes pour le même numéro : « version: 6671 (8a8c4ce0) »,
        # que le serveur imprime, « b6671 » et « build 6671 ». Le « b » nu est
        # borné : une empreinte de commit en hexadécimal en contient, et la
        # lire donnerait un moteur trop ancien alors qu'il convient.
        version_regex=(
            r"version: (\d+)|(?<![0-9A-Za-z])(?:b|build )(\d+)(?![0-9A-Za-z])"
        ),
        binaire="llama",
        alias=("llama-server",),
        prefixe='PATH="$HOME/.local/bin:$PATH"; ',
        port_au_lancement=True,
        option_ecoute="--host",
        variable_cle="LLAMA_API_KEY",
    ),
    "localai": Moteur(
        cle="localai",
        nom="LocalAI",
        licence="MIT",
        port=8080,
        chemin="/v1",
        # Hérite du support par son moteur llama.cpp embarqué.
        version_min="4.0.0",
        version_cmd="local-ai --version",
        version_regex=r"(\d+\.\d+\.\d+)",
        binaire="local-ai",
        # Son script amont pose le binaire sous /usr/local par sudo.
        sudo=True,
        # « --address » prend l'hôte ET le port ; son défaut, « :8080 »,
        # écoute sur toutes les interfaces.
        option_ecoute="--address",
        variable_cle="LOCALAI_API_KEY",
    ),
    "mlx": Moteur(
        cle="mlx",
        nom="MLX (Apple Silicon)",
        licence="MIT",
        port=8080,
        chemin="/v1",
        # La version où l'activation xIELU d'Apertus est arrivée dans
        # `mlx_lm/models/activations.py` : un jour après la sortie du modèle.
        version_min="0.27.1",
        version_cmd=(
            "python3 -c 'import importlib.metadata as m; print(m.version(\"mlx-lm\"))'"
        ),
        version_regex=r"(\d+\.\d+\.\d+)",
        binaire="mlx_lm.server",
        prefixe='PATH="$HOME/.venv.mlx/bin:$PATH"; ',
        plateforme="Darwin",
        modele_avant_service=True,
        port_au_lancement=True,
        # mlx_lm.server n'a aucune clé d'API : ouvert au réseau, il sert qui
        # le joint.
        option_ecoute="--host",
    ),
    "vllm": Moteur(
        cle="vllm",
        nom="vLLM",
        licence="Apache-2.0",
        port=8000,
        chemin="/v1",
        # Apertus y est entré avant la sortie publique du modèle.
        version_min="0.10.2",
        # Sous le préfixe, « python3 » est celui de l'environnement du
        # moteur : la métadonnée du paquet se lit sans importer la pile
        # d'apprentissage profond, qui coûte plusieurs secondes. Une
        # installation par pipx n'expose pas ce python, d'où le repli sur le
        # binaire lui-même.
        version_cmd=(
            "python3 -c 'import importlib.metadata as m;"
            ' print(m.version("vllm"))\' 2>/dev/null || vllm --version'
        ),
        version_regex=r"(\d+\.\d+\.\d+)",
        binaire="vllm",
        # L'environnement que pose `_installe_vllm`, puis le répertoire d'un
        # installateur par compte : la présence, la version et le service
        # trouvent ainsi le même binaire.
        prefixe='PATH="$HOME/.venv.vllm/bin:$HOME/.local/bin:$PATH"; ',
        port_au_lancement=True,
        # Sans « --host », vLLM écoute sur toutes les interfaces.
        option_ecoute="--host",
        variable_cle="VLLM_API_KEY",
        # Le serveur de vLLM ne vérifie la clé que sous « /v1 » ; ses autres
        # routes, de génération comprise, répondent sans elle.
        cle_partielle=True,
    ),
}


@dataclass(frozen=True)
class Modele:
    """Un jeu de poids, et la façon de le nommer selon le moteur.

    `reference` associe une clé de moteur à la chaîne que ce moteur attend :
    les quatre veulent quatre formes incompatibles pour les mêmes poids.
    Sous vLLM la référence est un build quantifié propre à ce moteur, et non
    les poids pleins : la quantification choisie s'y retrouve. `taille` sert
    à la vérification de place AVANT téléchargement ; elle est approchée pour
    les variantes dont la taille de fichier n'est pas publiée, et la marge
    disque couvre l'écart. `taille_vllm` la remplace sous vLLM.

    `nom` est le nom nu du modèle ; ce qui s'affiche est `nom_pour(moteur)`,
    qui y ajoute la distillation et le schéma du build que CE moteur tire :
    `schemas` pour les moteurs qui ne lisent pas le GGUF, `schema` sinon.
    """

    cle: str
    nom: str
    depot: str
    contexte: int
    taille: int
    distille: bool
    reference: dict[str, str]
    # Le dépôt à CONVERTIR quand aucun build MLX n'est publié. La conversion
    # télécharge les poids pleins avant d'écrire la version quantifiée, donc
    # elle demande bien plus de place que le résultat : `place_requise` en
    # tient compte. Vide = un build existe, rien à convertir.
    mlx_source: str = ""
    # Taille des poids pleins à télécharger pour cette conversion, en octets.
    mlx_source_taille: int = 0
    # Taille de ce que vLLM télécharge, en octets : la somme des fichiers
    # safetensors de sa référence. vLLM ne lit pas le GGUF que mesure
    # `taille`, et ses builds pèsent autre chose. 0 = `taille`.
    taille_vllm: int = 0
    # Le build vLLM vient d'un compte tiers, ni l'éditeur du modèle ni un
    # fournisseur qui publie ses évaluations : le menu le signale sous vLLM.
    vllm_communautaire: bool = False
    # La génération de GPU NVIDIA à partir de laquelle le build vLLM a ses
    # noyaux natifs, nommée telle que le menu l'affiche. « A/B » nomme deux
    # générations consécutives qui les ont toutes deux nativement ; la
    # dernière décide de la phrase. Chaque nom figure dans `GPU_NVIDIA`, dont
    # l'ordre dit s'il existe des générations plus récentes :
    # `vllm_gpu_suivants`. Sur un GPU plus
    # ancien, vLLM se rabat par défaut sur un noyau qui ne quantifie que les
    # poids, s'il en tourne un (Marlin : Turing et suivants), et calcule les
    # activations en 16 bits. Vide = aucune exigence propre au build.
    vllm_gpu: str = ""
    # Le schéma de quantification du build GGUF, celui que tirent Ollama,
    # llama.cpp et LocalAI, que le nom affiché porte entre parenthèses.
    # Vide = le nom n'en porte aucun.
    schema: str = ""
    # Clé de moteur → schéma du build que CE moteur tire, quand ce n'est pas
    # le GGUF : vLLM et MLX ont leurs propres builds. Un moteur absent prend
    # `schema`.
    schemas: dict[str, str] = field(default_factory=dict)

    def nom_pour(self, moteur_cle: str = "", distille: str = "distillé") -> str:
        """Le nom affiché du modèle quand `moteur_cle` le sert.

        Les parenthèses portent `distille` pour un modèle distillé, puis le
        schéma de ce que ce moteur télécharge : `schemas[moteur_cle]`, sinon
        `schema`. Sans moteur, le nom du build GGUF, que décrivent `taille`
        et le guide. `distille` est le mot affiché, que l'appelant traduit ;
        le défaut sert les sorties en français seul. Aucune qualité = le nom
        nu.
        """
        schema = self.schemas.get(moteur_cle) or self.schema
        qualites = ([distille] if self.distille else []) + ([schema] if schema else [])
        return f"{self.nom} ({', '.join(qualites)})" if qualites else self.nom

    @property
    def vllm_gpu_suivants(self) -> bool:
        """Vrai quand une génération de `GPU_NVIDIA` plus récente que
        `vllm_gpu` existe : la phrase dit alors « à partir de », sinon
        « sur ». Faux sans exigence de GPU."""
        if not self.vllm_gpu:
            return False
        derniere = self.vllm_gpu.split("/")[-1]
        return GPU_NVIDIA.index(derniere) < len(GPU_NVIDIA) - 1


_GGUF_8B = "unsloth/Apertus-8B-Instruct-2509-GGUF"
_GGUF_MINI_15 = "mradermacher/Apertus-v1.1-1.5B-Instruct-GGUF"
_GGUF_MINI_05 = "mradermacher/Apertus-v1.1-0.5B-Instruct-GGUF"
_GGUF_70B = "unsloth/Apertus-70B-Instruct-2509-GGUF"

# Les builds quantifiés du 8B que vLLM charge, au format compressed-tensors
# et sous licence déclarée. L'éditeur n'en publie aucun pour le 8B.
# NVFP4 : poids et activations en virgule flottante sur 4 bits, groupes de
# 16, dont seuls les GPU Blackwell calculent les activations en FP4 ; FP8 :
# poids et activations sur 8 bits, échelle dynamique, natifs à partir d'Ada
# et de Hopper.
_VLLM_8B_Q4 = "llmat/Apertus-8B-Instruct-2509-NVFP4"
_VLLM_8B_Q8 = "RedHatAI/Apertus-8B-Instruct-2509-FP8-dynamic"

# Les builds MLX. Ceux du 8B viennent de `mlx-community`, ceux de la famille
# Mini sont les quantifications OFFICIELLES de l'éditeur — les seules de tout
# son catalogue qui servent sur du matériel Apple, les autres visant vLLM.
# Tous sont en quantification affine entière de MLX, groupes de 64 : 4 ou 8
# bits selon le build, 6 bits pour les plongements et la tête des Mini.
_MLX_8B = "mlx-community/Apertus-8B-Instruct-2509"
_MLX_MINI_15 = "swiss-ai/Apertus-v1.1-1.5B-Instruct-MLX-INT4"
_MLX_MINI_05 = "swiss-ai/Apertus-v1.1-0.5B-Instruct-MLX-INT4"

# Où atterrissent les modèles convertis à la main, RELATIVEMENT au compte.
# Le chemin est relatif exprès : « $HOME » pris dans des apostrophes simples
# ne s'étend pas, et toutes les commandes d'ici sont citées d'un bloc. Les
# appelants passent donc par `sous_le_compte`, qui laisse le dollar dehors.
MLX_LOCAL = ".apertus-mlx"

# Les poids pleins du 70B, à convertir puisque personne ne publie de build MLX
# de ce modèle. Le quatrième chiffre est ce que la conversion télécharge.
_HF_70B = "swiss-ai/Apertus-70B-Instruct-2509"

MODELES: dict[str, Modele] = {
    "8b-q4": Modele(
        cle="8b-q4",
        nom="Apertus 8B Instruct",
        depot="swiss-ai/Apertus-8B-Instruct-2509",
        contexte=65536,
        taille=5_060_000_000,
        distille=False,
        reference={
            "ollama": f"hf.co/{_GGUF_8B}:Q4_K_M",
            "llamacpp": f"{_GGUF_8B}:Q4_K_M",
            "localai": (
                f"huggingface://{_GGUF_8B}/Apertus-8B-Instruct-2509-Q4_K_M.gguf"
            ),
            "vllm": _VLLM_8B_Q4,
            "mlx": f"{_MLX_8B}-4bit",
        },
        taille_vllm=6_074_019_112,
        vllm_communautaire=True,
        vllm_gpu="Blackwell",
        schema="Q4_K_M",
        schemas={"vllm": "NVFP4", "mlx": "MLX INT4"},
    ),
    "8b-q8": Modele(
        cle="8b-q8",
        nom="Apertus 8B Instruct",
        depot="swiss-ai/Apertus-8B-Instruct-2509",
        contexte=65536,
        taille=8_570_000_000,
        distille=False,
        reference={
            "ollama": f"hf.co/{_GGUF_8B}:Q8_0",
            "llamacpp": f"{_GGUF_8B}:Q8_0",
            "localai": (f"huggingface://{_GGUF_8B}/Apertus-8B-Instruct-2509-Q8_0.gguf"),
            "vllm": _VLLM_8B_Q8,
            "mlx": f"{_MLX_8B}-8bit",
        },
        taille_vllm=9_129_722_400,
        vllm_gpu="Ada/Hopper",
        schema="Q8_0",
        schemas={"vllm": "FP8", "mlx": "MLX INT8"},
    ),
    "mini-1.5b": Modele(
        cle="mini-1.5b",
        nom="Apertus Mini 1.5B Instruct",
        depot="swiss-ai/Apertus-v1.1-1.5B-Instruct",
        # La distillation coûte le contexte : 4096 jetons au lieu de 65536.
        contexte=4096,
        taille=1_200_000_000,
        distille=True,
        reference={
            "ollama": f"hf.co/{_GGUF_MINI_15}:Q4_K_M",
            "llamacpp": f"{_GGUF_MINI_15}:Q4_K_M",
            "localai": (
                f"huggingface://{_GGUF_MINI_15}/Apertus-v1.1-1.5B-Instruct.Q4_K_M.gguf"
            ),
            "vllm": "swiss-ai/Apertus-v1.1-1.5B-Instruct",
            "mlx": _MLX_MINI_15,
        },
        # Les poids bf16 : vLLM ne lit pas le GGUF.
        taille_vllm=3_020_063_528,
        schema="Q4_K_M",
        schemas={"vllm": "BF16", "mlx": "MLX INT4"},
    ),
    "mini-0.5b": Modele(
        cle="mini-0.5b",
        nom="Apertus Mini 0.5B Instruct",
        depot="swiss-ai/Apertus-v1.1-0.5B-Instruct",
        contexte=4096,
        taille=500_000_000,
        distille=True,
        reference={
            "ollama": f"hf.co/{_GGUF_MINI_05}:Q4_K_M",
            "llamacpp": f"{_GGUF_MINI_05}:Q4_K_M",
            "localai": (
                f"huggingface://{_GGUF_MINI_05}/Apertus-v1.1-0.5B-Instruct.Q4_K_M.gguf"
            ),
            "vllm": "swiss-ai/Apertus-v1.1-0.5B-Instruct",
            "mlx": _MLX_MINI_05,
        },
        taille_vllm=1_145_165_288,
        schema="Q4_K_M",
        schemas={"vllm": "BF16", "mlx": "MLX INT4"},
    ),
    # Le 70B. Il ne tient que sur une machine qui a de la mémoire à revendre —
    # 20 Gio de cache clé-valeur au contexte plein, contre 8 pour le 8B, parce
    # qu'il paie ses 80 couches. Sur un moteur dense il lit TOUS ses poids à
    # chaque jeton : compter quelques jetons par seconde, pas quelques dizaines.
    "70b-q4": Modele(
        cle="70b-q4",
        nom="Apertus 70B Instruct",
        depot=_HF_70B,
        contexte=65536,
        taille=43_720_000_000,
        distille=False,
        reference={
            "ollama": f"hf.co/{_GGUF_70B}:Q4_K_M",
            "llamacpp": f"{_GGUF_70B}:Q4_K_M",
            "localai": (
                f"huggingface://{_GGUF_70B}/Apertus-70B-Instruct-2509-Q4_K_M.gguf"
            ),
            # Le seul build quantifié du 70B qui déclare sa licence et chiffre
            # ce que la quantification coûte : ~0,6 % de moyenne sous le bf16.
            "vllm": "RedHatAI/Apertus-70B-Instruct-2509-quantized.w4a16",
            # Personne ne publie de build MLX de ce modèle : il se convertit.
            "mlx": f"{MLX_LOCAL}/Apertus-70B-Instruct-2509-4bit",
        },
        mlx_source=_HF_70B,
        mlx_source_taille=141_200_000_000,
        taille_vllm=39_860_403_512,
        schema="Q4_K_M",
        # vLLM : poids entiers sur 4 bits par groupes de 128, activations en
        # 16 bits. MLX : la conversion locale, sur `MLX_GROUPE`.
        schemas={"vllm": "INT4 W4A16", "mlx": "MLX INT4"},
    ),
}


@dataclass(frozen=True)
class Etape:
    """Une étape d'installation, sa commande et son test de complétion.

    `cle` est stable et jamais traduite : elle sert de clé de reprise, donc
    la renommer invalide les progressions enregistrées. `label` est une clé
    de traduction. `deja_fait` est une commande dont le code de retour 0
    signifie « rien à faire ici », ce qui rend l'installation rejouable sans
    tout refaire. Une étape non `critique` qui échoue laisse la suite courir.
    """

    cle: str
    label: str
    commande: str
    deja_fait: str = ""
    critique: bool = True


def sous_le_compte(chemin: str) -> str:
    """Un chemin relatif au compte, cité pour le shell, dollar au-dehors.

    `"$HOME"/x` s'étend ; `'$HOME/x'` non. Toute commande d'ici étant citée
    d'un bloc, le chemin se recolle de cette façon-là et pas d'une autre.
    """
    return '"$HOME"/' + shlex.quote(chemin)


def contexte_utile(modele: Modele) -> int:
    """Le contexte demandé au moteur : celui du modèle, plafonné."""
    return min(modele.contexte, CONTEXTE_PLAFOND)


# Les modèles dont la référence vLLM n'est pas celle qu'a servie une
# installation notée SANS champ `reference` : un tel journal vient d'une
# version qui servait, sous vLLM, les poids pleins `Modele.depot` du 8B pour
# ses deux quantifications.
_VLLM_POIDS_PLEINS_SANS_NOTE = frozenset({"8b-q4", "8b-q8"})


def reference_posee(moteur_cle: str, modele_cle: str, notee=None) -> str:
    """La référence qu'une installation sert, d'après son journal.

    `notee` est le champ `reference` du journal : non vide, il fait foi,
    car le catalogue peut avoir changé de build depuis le lancement. Absent,
    la référence du catalogue, sauf pour un modèle de
    `_VLLM_POIDS_PLEINS_SANS_NOTE` sous vLLM, qui servait ses poids pleins.
    La désinstallation arrête ce serveur-là, et l'installation refuse de
    reprendre par-dessus un autre build du même modèle.
    """
    if isinstance(notee, str) and notee:
        return notee
    modele = MODELES[modele_cle]
    if moteur_cle == "vllm" and modele_cle in _VLLM_POIDS_PLEINS_SANS_NOTE:
        return modele.depot
    return modele.reference[moteur_cle]


def taille_pour(modele: Modele, moteur_cle: str = "") -> int:
    """Ce que le moteur télécharge pour ce modèle, en octets.

    vLLM tire des safetensors et non le GGUF des autres moteurs : sa taille
    propre, quand le catalogue la porte, remplace celle du GGUF.
    """
    if moteur_cle == "vllm" and modele.taille_vllm:
        return modele.taille_vllm
    return modele.taille


def place_requise(modele: Modele, moteur_cle: str = "") -> int:
    """Octets à avoir libres avant de lancer.

    Le modèle, à la taille que CE moteur télécharge, et la marge — plus, sur
    un moteur qui doit CONVERTIR les poids, la version pleine : la
    conversion la télécharge avant d'écrire la quantifiée, et les deux
    coexistent sur le disque. Ignorer ce terme promet 45 Go là où il en faut
    185, et l'échec arrive après une heure de téléchargement.
    """
    besoin = taille_pour(modele, moteur_cle) + MARGE_DISQUE
    if moteur_cle == "mlx" and modele.mlx_source:
        besoin += modele.mlx_source_taille
    return besoin


def enrobe(cible: dict, commande: str) -> str:
    """La commande telle qu'elle se lance depuis ici, locale ou distante.

    Une cible distante reçoit `BatchMode=yes` : une invite de mot de passe
    sous un `ssh` non interactif attend sans rien afficher, et le menu paraît
    figé. Les options de confiance d'hôte ne sont jamais forcées — un hôte
    déclaré dans la configuration ssh de l'utilisateur garde la sienne.
    """
    if cible.get("kind") == "local":
        return commande
    destination = cible.get("destination", "")
    return (
        "ssh -o BatchMode=yes -o ConnectTimeout=10 "
        f"{shlex.quote(destination)} {shlex.quote(commande)}"
    )


def ecoute_lue(valeur) -> str:
    """L'adresse d'écoute que note un journal : `ECOUTE_RESEAU` s'il la
    nomme, `ECOUTE_LOCALE` pour tout le reste. Un journal écrit avant que le
    choix n'existe, ou illisible, rend la boucle locale, la seule adresse
    qu'on ne regrette pas d'avoir supposée."""
    return ECOUTE_RESEAU if valeur == ECOUTE_RESEAU else ECOUTE_LOCALE


def _ecoute(moteur: Moteur, ecoute: str, port: int) -> str:
    """Les options qui fixent l'adresse d'écoute, espace en tête, ou une
    chaîne vide pour un moteur qui n'en reçoit aucune.

    LocalAI prend l'hôte et le port d'une seule valeur ; les autres prennent
    l'hôte seul, leur port passant par « --port ».
    """
    if not moteur.option_ecoute:
        return ""
    valeur = f"{ecoute}:{port}" if moteur.cle == "localai" else ecoute
    return f" {moteur.option_ecoute} {shlex.quote(valeur)}"


def _curl(cle: bool) -> str:
    """« curl », suivi de l'en-tête d'autorisation quand le moteur est
    protégé par une clé. L'en-tête vient du fichier `FICHIER_ENTETE` de la
    cible : la clé n'entre pas dans la ligne de commande de curl."""
    if not cle:
        return "curl"
    return f"curl -H @{sous_le_compte(FICHIER_ENTETE)}"


# Imprimée par le service quand le fichier de la clé manque ou est vide :
# lancer le moteur sans elle l'ouvrirait sans protection.
MARQUE_CLE = "apertus: API key file missing"


def _exporte_cle(moteur: Moteur, cle: bool) -> str:
    """Le fragment de shell qui exporte la clé dans la variable du moteur,
    ou une chaîne vide sans clé.

    La valeur est lue dans `FICHIER_CLE` par le shell de la cible. Un
    fichier absent ou vide arrête le service sous `MARQUE_CLE` : sans cette
    garde, le moteur partirait sans clé, ouvert à qui le joint.
    """
    if not cle or not moteur.variable_cle:
        return ""
    var = moteur.variable_cle
    return (
        f"{var}=$(cat {sous_le_compte(FICHIER_CLE)} 2>/dev/null); "
        f'[ -n "${var}" ] || {{ echo "{MARQUE_CLE}"; exit 1; }}; '
        f"export {var}; "
    )


def pose_cle() -> str:
    """La commande qui écrit, sur la cible, la clé reçue sur son entrée
    standard : `FICHIER_CLE` et `FICHIER_ENTETE`, en 0600.

    La clé n'arrive que par l'entrée standard et ne repart que par
    « printf », intégré au shell : elle ne figure dans aucune ligne de
    commande. Une entrée vide sort 1 sans rien écrire.
    """
    script = (
        "umask 077; k=$(cat); "
        '[ -n "$k" ] || exit 1; '
        f'printf "%s" "$k" > {sous_le_compte(FICHIER_CLE)} && '
        f'printf "Authorization: Bearer %s\\n" "$k" > {sous_le_compte(FICHIER_ENTETE)}'
    )
    return "sh -c " + shlex.quote(script)


def sonde_modeles(moteur_cle: str, port: int, cle: bool = False) -> str:
    """La commande qui imprime, SUR la cible, le catalogue que sert le
    moteur sur sa boucle locale. Elle sort en erreur quand rien n'y répond.

    C'est la vérification d'une cible distante dont le moteur n'écoute que
    sur sa boucle locale : la requête part de la cible elle-même, par la
    même connexion que l'installation.
    """
    moteur = MOTEURS[moteur_cle]
    return (
        f"{_curl(cle)} -fsS --max-time 5"
        f" http://127.0.0.1:{int(port)}{moteur.chemin}/models"
    )


def modeles_lus(sortie: str):
    """Les noms d'un catalogue « /v1/models » imprimé par `sonde_modeles`,
    dans l'ordre, ou None quand la sortie n'en est pas un."""
    import json

    texte = (sortie or "").strip()
    debut = texte.find("{")
    if debut < 0:
        return None
    try:
        donnees = json.loads(texte[debut:])
    except ValueError:
        return None
    entrees = donnees.get("data") if isinstance(donnees, dict) else None
    if not isinstance(entrees, list):
        return None
    noms = []
    for entree in entrees:
        nom = entree.get("id") if isinstance(entree, dict) else None
        if isinstance(nom, str) and nom and nom not in noms:
            noms.append(nom)
    return noms


# Détecte le gestionnaire de paquets plutôt que la distribution : c'est lui
# qui décide de la commande, et deux distributions parentes le partagent.
_GESTIONNAIRE = (
    "if command -v pacman >/dev/null 2>&1; then echo pacman; "
    "elif command -v apt-get >/dev/null 2>&1; then echo apt; "
    "elif command -v dnf >/dev/null 2>&1; then echo dnf; "
    "else echo none; fi"
)


def _installe_ollama() -> str:
    """Installe Ollama par le paquet de la distribution, et se rabat sur
    l'installateur amont dès que le paquet ne s'installe pas.

    Le repli n'est pas une précaution de style. Une base de paquets locale
    plus ancienne que la rotation des miroirs réclame une version qu'aucun
    miroir ne porte plus, et l'installation échoue avec un 404 sur CHAQUE
    miroir — un état que rien dans la commande ne laisse prévoir.

    Rafraîchir la base sans mettre le système à jour fabriquerait une mise à
    jour partielle, et mettre le système à jour est une décision qui
    appartient à l'utilisateur, pas à un installateur de modèle. L'amont pose
    un binaire autonome sous /usr/local et ne touche à aucune bibliothèque du
    système : c'est la sortie qui ne coûte rien à personne.
    """
    amont = "curl -fsSL https://ollama.com/install.sh | sh"
    return "sh -c " + shlex.quote(
        "if command -v pacman >/dev/null 2>&1; then "
        f"sudo pacman -S --needed --noconfirm ollama || {{ {amont} ; }}; "
        "elif command -v apt-get >/dev/null 2>&1; then "
        f"sudo apt-get install -y ollama 2>/dev/null || {{ {amont} ; }}; "
        f"else {amont}; fi"
    )


def _installe_llamacpp() -> str:
    """Installe llama.cpp par l'installateur amont, sans privilège.

    Les paquets de distribution sont fréquemment antérieurs à la
    construction qui connaît xIELU, et l'utilisateur ne l'apprendrait qu'au
    chargement du modèle. L'installateur amont pose un binaire récent sous
    le compte courant.
    """
    return "sh -c " + shlex.quote("curl -fsSL https://llama.app/install.sh | sh")


def _installe_localai() -> str:
    """Installe LocalAI par son script amont.

    Le script pose le binaire et rien d'autre : le service est écrit à
    l'étape suivante, et le premier appel télécharge encore l'image du
    moteur d'inférence, qui a sa propre étape.
    """
    return "sh -c 'curl -fsSL https://localai.io/install.sh | sh'"


def _installe_mlx() -> str:
    """Installe mlx-lm dans un environnement virtuel dédié.

    Ni privilège ni gestionnaire de paquets : MLX est une roue Python, et
    l'isoler évite qu'elle ne déplace les dépendances du système. Rien à
    compiler — Apple publie des roues pour son propre silicium.
    """
    return "sh -c " + shlex.quote(
        'python3 -m venv "$HOME/.venv.mlx" && '
        '"$HOME/.venv.mlx/bin/pip" install --upgrade pip && '
        '"$HOME/.venv.mlx/bin/pip" install "mlx-lm>=0.27.1"'
    )


def _installe_vllm() -> str:
    """Installe vLLM dans un environnement virtuel dédié.

    L'installation tire une pile d'apprentissage profond de plusieurs
    gigaoctets ; la confiner évite qu'elle ne déplace les dépendances du
    système. Le noyau CUDA fusionné pour xIELU n'est PAS installé : son
    dépôt ne porte aucune licence, ce qu'un projet sous licence libre ne
    peut pas embarquer. Le repli en Python pur est automatique et correct,
    et ne coûte que de la vitesse.
    """
    return (
        'sh -c \'python3 -m venv "$HOME/.venv.vllm" && '
        '"$HOME/.venv.vllm/bin/pip" install --upgrade pip && '
        '"$HOME/.venv.vllm/bin/pip" install vllm\''
    )


_INSTALLE = {
    "mlx": _installe_mlx,
    "ollama": _installe_ollama,
    "llamacpp": _installe_llamacpp,
    "localai": _installe_localai,
    "vllm": _installe_vllm,
}


# Les lignes que les commandes impriment SUR LA CIBLE quand elles s'arrêtent
# pour une raison nommable. Elles restent en anglais et fixes : le rendu plein
# écran les montre telles quelles, et le rendu texte les reconnaît pour en
# donner la phrase traduite. Le port suit, après « : » ; après
# `MARQUE_PORT_PRIS` vient encore « , not » et la référence attendue, parce
# qu'un autre build d'Apertus sur le port tient aussi la place.
MARQUE_PORT_PRIS = "apertus: port taken by another model"
MARQUE_MORT = "apertus: engine died at startup"
MARQUE_CHARGE = "apertus: engine still loading"


def _ere(texte: str) -> str:
    """`texte` cité pour une expression régulière étendue (pkill, pgrep)."""
    return "".join("\\" + c if c in ".[]()*+?{}|^$\\" else c for c in texte)


# Les options de « pgrep » et « pkill » qui bornent la recherche aux
# processus du compte courant. Sur un hôte partagé, le serveur d'un autre
# utilisateur peut porter la même ligne de commande : il n'est pas le nôtre,
# ni à reprendre, ni à attendre, ni à arrêter. Le shell de la cible étend
# l'identifiant, d'où le « $( ) » laissé hors de toute citation simple.
DU_COMPTE = '-u "$(id -u)"'

# Le motif « pgrep -f » / « pkill -f » du démon Ollama : « ollama serve »
# ancré en tête de la ligne, chemin admis devant. Un client « ollama run »
# du même compte n'est pas le démon.
MOTIF_OLLAMA = "^([^ ]*/)?ollama serve( |$)"


def motif_service(moteur_cle: str, reference: str, port: int | None = None) -> str:
    """Le motif « pgrep -f » / « pkill -f » du service détaché d'un moteur
    autre qu'Ollama.

    Il nomme la ligne de commande que `_service` lance, référence comprise et
    bornée par une espace ou la fin : un motif plus court viserait aussi bien
    un autre moteur — « llama » se lit dans « ollama » — ou le même moteur
    servant un autre modèle. Sur un moteur qui reçoit son port en argument,
    `port` borne aussi le port : un second serveur du même modèle, ailleurs,
    reste hors d'atteinte. Pour MLX, le chemin d'un modèle converti
    localement arrive développé (« $HOME » remplacé), d'où le préfixe de
    répertoire admis devant la référence. La première lettre entre crochets
    empêche le motif de se reconnaître dans la ligne du shell qui le porte.
    """
    ref = _ere(reference) + "( |$)"
    texte = {
        "llamacpp": f"-hf {ref}",
        "mlx": rf"mlx_lm\.server --model ([^ ]*/)?{ref}",
        "localai": f"local-ai run {ref}",
        "vllm": f"vllm serve {ref}",
    }[moteur_cle]
    if port is not None and MOTEURS[moteur_cle].port_au_lancement:
        texte += f".*--port {int(port)}( |$)"
    return f"[{texte[0]}]{texte[1:]}"


# Combien de ports, à partir du port par défaut du moteur, l'installation
# essaie avant de renoncer. Dix couvrent plusieurs serveurs voisins sans
# balayer une plage qu'un autre service revendique.
PORTS_ESSAYES = 10

MARQUE_AUCUN_PORT = "apertus: no free port"
# Imprimée par `sonde_port` avant le port d'un serveur qui sert DÉJÀ ce
# modèle et qu'elle reprend : le port ne dit alors rien d'un conflit.
MARQUE_REPRIS = "apertus: this model already serves on"
# Imprimée par `sonde_port`, suivie du nom de l'outil, quand curl ou pgrep
# manque sur la cible : sans eux, la sonde ne distingue pas un port libre
# d'un port tenu.
MARQUE_OUTIL = "apertus: probe tool missing"


def sonde_port(moteur_cle: str, modele_cle: str) -> str:
    """La commande qui imprime, sur la cible, le port où servir ce modèle.

    Elle ne vaut que pour un moteur qui reçoit son port en argument. Deux
    passes sur les `PORTS_ESSAYES` ports qui suivent le port par défaut. La
    première cherche NOTRE serveur de ce modèle, par le motif borné de
    `motif_service` et le compte courant : il est repris là où il tourne,
    jamais doublé. La seconde prend le premier port qui refuse la
    connexion — curl sort alors 7. Un port qui répond est tenu, même s'il
    sert ce modèle : un serveur qu'aucun processus du compte ne porte n'est
    pas le nôtre, sa clé et son écoute ne sont pas les nôtres, et la
    désinstallation ne pourrait pas l'arrêter. Sans port retenu, la
    commande imprime `MARQUE_AUCUN_PORT` et sort 1.

    Un port repris porte `MARQUE_REPRIS` sur la ligne qui le précède ; un
    port libre est imprimé seul. Sans curl ou sans pgrep, la commande
    imprime `MARQUE_OUTIL` et l'outil, et sort 2 avant de rien sonder :
    curl absent sortirait 127 partout, et la plage entière passerait pour
    tenue.
    """
    moteur = MOTEURS[moteur_cle]
    reference = MODELES[modele_cle].reference[moteur_cle]
    premier, dernier = moteur.port, moteur.port + PORTS_ESSAYES - 1
    plage = f"$(seq {premier} {dernier})"
    script = (
        "for o in curl pgrep; do command -v $o >/dev/null 2>&1"
        f' || {{ echo "{MARQUE_OUTIL}: $o"; exit 2; }}; done; '
        f"m={shlex.quote(motif_service(moteur_cle, reference))}; "
        f"for p in {plage}; do "
        f'pgrep {DU_COMPTE} -f -- "$m.*--port $p( |\\$)" >/dev/null 2>&1'
        f' && {{ echo "{MARQUE_REPRIS}: $p"; echo "$p"; exit 0; }}; done; '
        f"for p in {plage}; do "
        f'curl -sS --max-time 3 "http://127.0.0.1:$p{moteur.chemin}/models"'
        " >/dev/null 2>&1; "
        '[ "$?" -eq 7 ] && { echo "$p"; exit 0; }; '
        f'done; echo "{MARQUE_AUCUN_PORT}: {premier}-{dernier}"; exit 1'
    )
    return "sh -c " + shlex.quote(script)


def port_lu(moteur_cle: str, sortie: str) -> int | None:
    """Le port qu'a imprimé `sonde_port`, ou None s'il n'est pas lisible ou
    sort de la plage essayée."""
    moteur = MOTEURS[moteur_cle]
    for ligne in reversed((sortie or "").strip().splitlines()):
        ligne = ligne.strip()
        if ligne.isdigit():
            port = int(ligne)
            if moteur.port <= port < moteur.port + PORTS_ESSAYES:
                return port
            return None
    return None


def _catalogue(moteur: Moteur, port: int, cle: bool = False) -> str:
    """La commande qui imprime le catalogue servi sur `port`, ou échoue."""
    return (
        f"{_curl(cle)} -fsS --max-time 5"
        f" http://127.0.0.1:{port}{moteur.chemin}/models 2>/dev/null"
    )


def _sert_exactement(
    moteur: Moteur, reference: str, port: int, cle: bool = False
) -> str:
    """Le test qui répond 0 quand le moteur sert EXACTEMENT `reference`.

    vLLM sert le modèle sous la référence passée en argument, et son
    catalogue la cite entre guillemets : la chercher avec ses guillemets
    écarte un autre Apertus comme une référence suffixée.
    """
    cite = shlex.quote(f'"{reference}"')
    return f"{_catalogue(moteur, port, cle)} | grep -qF {cite}"


def _le_notre(moteur: Moteur, reference: str, port: int, test: str) -> str:
    """`test`, réservé à NOTRE serveur de `reference` sur `port`.

    Un test de complétion qui ne regarde que le port reconnaît aussi le
    serveur d'un autre compte qui sert la même chose : l'étape se sauterait,
    et l'installation tiendrait ce serveur pour le sien, lui présenterait
    sa clé et l'inscrirait au registre. Le script sort donc 1 tant qu'aucun
    processus du compte ne porte le motif borné de `motif_service`. Sans
    `pgrep` sur la cible, la garde se tait, comme l'attente de vLLM, plutôt
    que de refuser un serveur qui est peut-être le nôtre.
    """
    motif = motif_service(moteur.cle, reference, port)
    return (
        f"m={shlex.quote(motif)}; "
        "if command -v pgrep >/dev/null 2>&1; then "
        f'pgrep {DU_COMPTE} -f -- "$m" >/dev/null 2>&1 || exit 1; fi; ' + test
    )


def fraction_gpu(texte) -> float | None:
    """La part de mémoire GPU que vLLM peut réserver, lue d'une saisie.

    Vide ou None rend None : rien n'est passé, vLLM garde son propre
    défaut. Sinon un nombre dans ]0, 1], la virgule décimale admise ;
    au-dehors, ValueError. Zéro ne réserverait rien, et vLLM refuse
    au-delà de un.
    """
    if texte is None:
        return None
    if isinstance(texte, (int, float)) and not isinstance(texte, bool):
        valeur = float(texte)
    else:
        brut = str(texte).strip().replace(",", ".")
        if not brut:
            return None
        valeur = float(brut)
    if not 0 < valeur <= 1:
        raise ValueError(texte)
    return valeur


def _service_vllm(
    moteur: Moteur,
    modele: Modele,
    port: int,
    gpu: float | None = None,
    ecoute: str = ECOUTE_LOCALE,
    cle: bool = False,
) -> tuple[str, str]:
    """Le service vLLM, gardé contre les deux relances qui trompent.

    Deux gardes précèdent le lancement, dans cet ordre. NOTRE serveur encore
    en train de charger n'ouvre pas son port : `pgrep` sur le motif borné le
    voit, et l'étape sort 0 sans en lancer un second. Un AUTRE serveur qui
    répond sur le port fait sortir l'étape en erreur, son catalogue imprimé
    sous `MARQUE_PORT_PRIS`. Le binaire lancé est celui que la présence a
    trouvé, sous le même préfixe. Le sous-mot « serve » passe par une
    variable : écrit en clair à côté de la référence, il ferait reconnaître
    le motif dans la ligne du shell même qui porte ce script.

    `gpu`, quand il est donné, passe en `--gpu-memory-utilization` ; absent,
    rien n'est passé et vLLM réserve sa part par défaut. `ecoute` passe en
    `--host` : sans lui, vLLM écouterait sur toutes les interfaces. `cle`
    exporte la clé du compte dans `VLLM_API_KEY`, et les sondes la
    présentent.
    """
    reference = modele.reference[moteur.cle]
    motif = motif_service(moteur.cle, reference, port)
    script = (
        moteur.prefixe
        + f"m={shlex.quote(motif)}; "
        + f'if pgrep {DU_COMPTE} -f -- "$m" >/dev/null 2>&1; then '
        + f'echo "{MARQUE_CHARGE}: {port}"; exit 0; fi; '
        + f"if c=$({_catalogue(moteur, port, cle)}); then "
        + f'echo "{MARQUE_PORT_PRIS}: {port}, not {reference}"; '
        + 'printf "%s\\n" "$c" | head -c 2000; echo; exit 1; fi; '
        + _exporte_cle(moteur, cle)
        + "s=serve; "
        + f'nohup vllm "$s" {shlex.quote(reference)} --port {port}'
        + _ecoute(moteur, ecoute, port)
        + f" --max-model-len {contexte_utile(modele)}"
        + (f" --gpu-memory-utilization {gpu:g}" if gpu else "")
        + ' </dev/null >"$HOME/.apertus-vllm.log" 2>&1 & sleep 5'
    )
    return (
        "sh -c " + shlex.quote(script),
        "sh -c "
        + shlex.quote(
            _le_notre(
                moteur, reference, port, _sert_exactement(moteur, reference, port, cle)
            )
        ),
    )


def _service(
    moteur: Moteur,
    modele: Modele,
    port: int,
    gpu: float | None = None,
    ecoute: str = ECOUTE_LOCALE,
    cle: bool = False,
) -> tuple[str, str]:
    """La commande qui met le moteur à écouter sur `port`, et son test de
    complétion.

    Ollama pose son propre service ; les trois autres se lancent détachés,
    parce qu'aucun ne livre d'unité systemd prête à l'emploi. `port` ne
    change rien aux moteurs qui ne le reçoivent pas en argument.

    `ecoute` est l'adresse que reçoit tout moteur qui a une option pour
    elle, la boucle locale par défaut : vLLM et LocalAI écouteraient sinon
    sur toutes les interfaces. Ollama garde celle de son service. `cle` dit
    que le moteur est protégé : sa clé est exportée depuis `FICHIER_CLE`, et
    les tests de complétion présentent `FICHIER_ENTETE`.
    """
    contexte = contexte_utile(modele)
    reference = modele.reference[moteur.cle]
    if moteur.cle == "ollama":
        return (
            "sh -c 'sudo systemctl enable --now ollama 2>/dev/null "
            "|| (nohup ollama serve >/dev/null 2>&1 & sleep 2)'",
            "pgrep -x ollama >/dev/null",
        )
    if moteur.cle == "llamacpp":
        # « llama serve » est la forme actuelle ; les paquets de distribution
        # livrent encore « llama-server », d'où le repli. Le dépôt et la
        # quantification tiennent en UNE référence : « -hf » attend
        # « <compte>/<dépôt>[:quant] » et refuse un nom de fichier accolé.
        lance = (
            f"llama serve -hf {shlex.quote(reference)}"
            f" --port {port} --ctx-size {contexte} --jinja"
            + _ecoute(moteur, ecoute, port)
        )
        repli = lance.replace("llama serve", "llama-server", 1)
        interne = shlex.quote(f"{lance} || {repli}")
        return (
            "sh -c "
            + shlex.quote(
                moteur.prefixe
                + _exporte_cle(moteur, cle)
                + f"nohup sh -c {interne}"
                + ' >"$HOME/.apertus-llamacpp.log" 2>&1 & sleep 3'
            ),
            "sh -c "
            + shlex.quote(
                _le_notre(
                    moteur,
                    reference,
                    port,
                    f"{_curl(cle)} -fsS http://127.0.0.1:{port}/health >/dev/null",
                )
            ),
        )
    if moteur.cle == "mlx":
        # Aucun plafond de contexte à passer : MLX n'alloue pas son cache
        # d'avance, il grandit avec la conversation. Le plafond des autres
        # moteurs existe pour empêcher une réservation initiale de plusieurs
        # gigaoctets, et cette réservation n'a pas lieu ici.
        #
        # Le modèle est déjà sur le disque quand le service part — il passe
        # avant lui —, mais le charger prend plus que les quelques secondes
        # d'un lancement : le service attend que le catalogue réponde, au
        # lieu de laisser l'étape d'écoute échouer sur un serveur qui charge
        # encore. Un serveur mort au chargement ne répondra jamais : l'attente
        # sort 3 sous `MARQUE_MORT`, la fin de son journal à la suite, comme
        # celle de vLLM, au lieu de patienter dix minutes.
        racine = f"http://127.0.0.1:{port}{moteur.chemin}/models"
        attente = (
            f"for _ in $(seq 1 {ATTENTE_SONDES}); do "
            f"curl -fsS {racine} >/dev/null 2>&1 && exit 0; "
            'kill -0 "$p" 2>/dev/null || {'
            f' echo "{MARQUE_MORT}: {port}"; '
            'tail -n 20 "$HOME/.apertus-mlx.log" 2>/dev/null; exit 3; }; '
            f"sleep {ATTENTE_DELAI}; done; exit 1"
        )
        return (
            "sh -c "
            + shlex.quote(
                moteur.prefixe
                + "nohup mlx_lm.server --model "
                + (
                    sous_le_compte(reference)
                    if modele.mlx_source
                    else shlex.quote(reference)
                )
                + f" --port {port}"
                + _ecoute(moteur, ecoute, port)
                + ' >"$HOME/.apertus-mlx.log" 2>&1 & p=$!; '
                + attente
            ),
            "sh -c "
            + shlex.quote(
                _le_notre(moteur, reference, port, f"curl -fsS {racine} >/dev/null")
            ),
        )
    if moteur.cle == "localai":
        # LocalAI garde son port : un serveur qui y répond déjà sans être
        # LocalAI — le test de complétion, « /readyz », l'aurait reconnu —
        # tient la place. Lancé quand même, LocalAI échouerait à écouter en
        # arrière-plan, et l'attente puis les contrôles passeraient sur
        # l'autre serveur.
        #
        # LocalAI range ses modèles et ses backends sous le répertoire
        # COURANT. Sur la cible locale, la commande hérite de celui du CLI,
        # la racine du dépôt : elle part donc du répertoire personnel, celui
        # que mesure l'étape de place et celui où arrive une session ssh.
        return (
            "sh -c "
            + shlex.quote(
                'cd "$HOME" || exit 1; '
                f"if c=$({_catalogue(moteur, moteur.port, cle)}); then "
                f'echo "{MARQUE_PORT_PRIS}: {moteur.port}, not {reference}"; '
                'printf "%s\\n" "$c" | head -c 2000; echo; exit 1; fi; '
                + _exporte_cle(moteur, cle)
                + f"nohup local-ai run {shlex.quote(reference)}"
                + _ecoute(moteur, ecoute, moteur.port)
                + ' >"$HOME/.apertus-localai.log" 2>&1 & sleep 3'
            ),
            "sh -c "
            + shlex.quote(
                _le_notre(moteur, reference, moteur.port, _pret_localai(moteur, cle))
            ),
        )
    return _service_vllm(moteur, modele, port, gpu, ecoute, cle)


# Nombre de sondes d'attente et délai entre deux, pour un moteur qui tire le
# modèle à son premier lancement. Le produit borne l'attente à dix minutes.
#
# Une attente FIXE ne peut pas marcher ici : un modèle déjà en cache se charge
# en quelques secondes, un premier téléchargement de plusieurs gigaoctets prend
# des minutes, et le moteur répond 503 tant qu'il n'a pas fini. Un modèle d'un
# demi-milliard de paramètres DÉJÀ téléchargé met une huitaine de secondes à
# charger : c'est déjà plus qu'une attente de cinq secondes, et le plus petit
# cas possible.
ATTENTE_SONDES = 120
ATTENTE_DELAI = 5


def _pret_localai(moteur: Moteur, cle: bool = False) -> str:
    """Le test qui répond 0 quand LocalAI lui-même écoute sur son port.

    « /readyz » est propre à LocalAI : llama.cpp, MLX et vLLM ne servent pas
    ce chemin, si bien qu'un autre serveur sur le même port ne passe pas pour
    lui.
    """
    return f"{_curl(cle)} -fsS http://127.0.0.1:{moteur.port}/readyz >/dev/null 2>&1"


def _tirer(
    moteur: Moteur, modele: Modele, port: int, cle: bool = False
) -> tuple[str, str]:
    """La commande qui rapatrie les poids, et son test de complétion.

    Seul Ollama sépare le téléchargement du service. Les trois autres tirent
    le modèle à leur premier lancement, et l'étape devient une ATTENTE : on
    sonde jusqu'à ce que le moteur annonce le modèle, parce qu'il répond 503
    pendant tout le chargement et qu'aucune durée fixe ne couvre à la fois un
    cache chaud et un téléchargement neuf.
    """
    reference = modele.reference[moteur.cle]
    if moteur.cle == "ollama":
        return (
            f"ollama pull {shlex.quote(reference)}",
            f"ollama list | grep -qF {shlex.quote(reference)}",
        )
    if moteur.cle == "mlx" and modele.mlx_source:
        # Personne ne publie de build MLX de ce modèle : on le fabrique. La
        # conversion tire les poids pleins puis écrit la version quantifiée,
        # donc elle dure et elle occupe les deux tailles à la fois.
        local = sous_le_compte(reference)
        return (
            "sh -c "
            + shlex.quote(
                moteur.prefixe
                + f"mlx_lm.convert --hf-path {shlex.quote(modele.mlx_source)}"
                + f" --mlx-path {local}"
                + f" -q --q-bits 4 --q-group-size {MLX_GROUPE}"
            ),
            "sh -c " + shlex.quote(f"test -f {local}/config.json"),
        )
    if moteur.cle == "mlx":
        return (
            "sh -c "
            + shlex.quote(
                moteur.prefixe
                + f"mlx_lm.generate --model {shlex.quote(reference)}"
                + " --prompt ping --max-tokens 1 >/dev/null"
            ),
            # Le répertoire du cache naît au premier octet reçu : un
            # téléchargement coupé le laisse, ses blobs en « .incomplete ».
            # Seul un instantané complet, sans blob inachevé, dit le modèle
            # obtenu — et c'est ce test qui fait sauter l'étape de place.
            "sh -c "
            + shlex.quote(
                'd="$HOME/.cache/huggingface/hub/models--'
                + reference.replace("/", "--")
                + '"; ls "$d"/snapshots/*/config.json >/dev/null 2>&1'
                + ' && ! ls "$d"/blobs/*.incomplete >/dev/null 2>&1'
            ),
        )
    if moteur.cle == "vllm":
        return _tirer_vllm(moteur, modele, port, cle)
    if moteur.cle == "localai":
        return _tirer_localai(moteur, modele, cle)
    atteste = (
        f"{_curl(cle)} -fsS http://127.0.0.1:{port}{moteur.chemin}/models"
        " 2>/dev/null | grep -qi apertus"
    )
    attente = (
        f"for _ in $(seq 1 {ATTENTE_SONDES}); do "
        f"{atteste} && exit 0; sleep {ATTENTE_DELAI}; done; exit 1"
    )
    return (
        "sh -c " + shlex.quote(attente),
        "sh -c " + shlex.quote(_le_notre(moteur, reference, port, atteste)),
    )


def _tirer_localai(
    moteur: Moteur, modele: Modele, cle: bool = False
) -> tuple[str, str]:
    """L'attente de LocalAI, qui n'atteste que LocalAI.

    Un catalogue qui annonce Apertus ne suffit pas : llama.cpp ou MLX
    peuvent servir Apertus sur le même port. Le catalogue ne compte que
    lorsque « /readyz » répond aussi. Un port qui sert un catalogue sans
    « /readyz » est tenu par un autre serveur : l'attente sort 2 sous
    `MARQUE_PORT_PRIS` au lieu de patienter dix minutes.
    """
    reference = modele.reference[moteur.cle]
    pret = _pret_localai(moteur, cle)
    annonce = f"{_catalogue(moteur, moteur.port, cle)} | grep -qi apertus"
    attente = (
        f"for _ in $(seq 1 {ATTENTE_SONDES}); do "
        f"if {pret}; then {annonce} && exit 0; "
        f"elif c=$({_catalogue(moteur, moteur.port, cle)}); then "
        f'echo "{MARQUE_PORT_PRIS}: {moteur.port}, not {reference}"; '
        'printf "%s\\n" "$c" | head -c 2000; echo; exit 2; fi; '
        f"sleep {ATTENTE_DELAI}; done; exit 1"
    )
    return (
        "sh -c " + shlex.quote(attente),
        "sh -c "
        + shlex.quote(
            _le_notre(moteur, reference, moteur.port, f"{pret} && {annonce}")
        ),
    )


def _tirer_vllm(
    moteur: Moteur, modele: Modele, port: int, cle: bool = False
) -> tuple[str, str]:
    """L'attente de vLLM, qui exige la référence EXACTE et s'arrête tôt.

    vLLM n'ouvre son port qu'une fois le modèle chargé : un catalogue qui
    répond SANS la référence vient donc d'un autre serveur, et l'attente
    sort 2 sous `MARQUE_PORT_PRIS` au lieu de patienter dix minutes. Un
    serveur dont le processus a disparu ne répondra jamais : l'attente sort
    3 sous `MARQUE_MORT`, suivie de la fin de son journal, qui porte la
    cause. Sans `pgrep` sur la cible, ce second contrôle se tait plutôt que
    de déclarer mort un serveur vivant.
    """
    reference = modele.reference[moteur.cle]
    motif = motif_service(moteur.cle, reference, port)
    cite = shlex.quote(f'"{reference}"')
    attente = (
        f"m={shlex.quote(motif)}; r={cite}; "
        f"for _ in $(seq 1 {ATTENTE_SONDES}); do "
        f"if c=$({_catalogue(moteur, port, cle)}); then "
        'printf "%s" "$c" | grep -qF "$r" && exit 0; '
        f'echo "{MARQUE_PORT_PRIS}: {port}, not {reference}"; '
        'printf "%s\\n" "$c" | head -c 2000; echo; exit 2; fi; '
        "if command -v pgrep >/dev/null 2>&1"
        f' && ! pgrep {DU_COMPTE} -f -- "$m" >/dev/null 2>&1; then '
        f'echo "{MARQUE_MORT}: {port}"; '
        'tail -n 20 "$HOME/.apertus-vllm.log" 2>/dev/null; exit 3; fi; '
        f"sleep {ATTENTE_DELAI}; done; exit 1"
    )
    return (
        "sh -c " + shlex.quote(attente),
        "sh -c "
        + shlex.quote(
            _le_notre(
                moteur, reference, port, _sert_exactement(moteur, reference, port, cle)
            )
        ),
    )


def _service_et_modele(
    moteur: Moteur, modele: Modele, srv_cmd, srv_fait, tirer_cmd, tirer_fait
) -> list[Etape]:
    """Le démarrage du service et l'obtention du modèle, dans le bon ordre.

    L'ordre n'est pas une préférence. Un démon qui ignore les modèles se lance
    d'abord, et le modèle se tire ensuite ; un moteur qui charge un chemin au
    démarrage exige que ce chemin EXISTE, donc la conversion passe devant. À
    l'envers, le service échouerait sur un répertoire absent et l'étape de
    conversion suivrait un serveur déjà mort.
    """
    service = Etape(
        cle="service",
        label="Start the service",
        commande=srv_cmd,
        deja_fait=srv_fait,
        # Un hôte sans systemd sert quand même le modèle : c'est l'étape
        # d'écoute qui tranche, pas celle-ci.
        critique=False,
    )
    modele_pret = Etape(
        cle="tirer",
        # Convertir et tirer ne se ressemblent pas : l'une dure des minutes,
        # l'autre peut durer une heure et occuper le double sur le disque.
        label=(
            "Convert the model"
            if moteur.cle == "mlx" and modele.mlx_source
            else "Pull the model"
        ),
        commande=tirer_cmd,
        deja_fait=tirer_fait,
    )
    if moteur.modele_avant_service:
        # La conversion devient alors critique : un service lancé sur rien
        # n'apprend rien à personne.
        return [replace(modele_pret, critique=True), service]
    return [service, modele_pret]


def port_effectif(moteur_cle: str, port: int | None = None) -> int:
    """Le port où le moteur écoute : `port` s'il le reçoit en argument et
    qu'il est donné, son port par défaut sinon."""
    moteur = MOTEURS[moteur_cle]
    if port is None or not moteur.port_au_lancement:
        return moteur.port
    return int(port)


def etapes(
    moteur_cle: str,
    modele_cle: str,
    cible: dict,
    port: int | None = None,
    gpu: float | None = None,
    ecoute: str = ECOUTE_LOCALE,
    cle: bool = False,
) -> list[Etape]:
    """Les étapes ordonnées d'une installation, prêtes à lancer.

    La vérification de version précède le téléchargement : c'est la seule
    contrainte d'ordre que le reste du code doit préserver. `port` est celui
    que `sonde_port` a retenu sur la cible ; absent, le port par défaut du
    moteur. `gpu` est la part de mémoire GPU que vLLM peut réserver, lue par
    `fraction_gpu` ; les autres moteurs l'ignorent.

    `ecoute` est l'adresse où le moteur écoute, la boucle locale par
    défaut ; un moteur sans option d'écoute l'ignore. `cle` dit que le
    moteur est protégé par une clé d'API, déjà posée sur la cible par
    `pose_cle` : l'étape `cle` vérifie sa présence avant le service, et
    toute sonde du moteur la présente. Un moteur sans variable de clé
    l'ignore.
    """
    moteur = MOTEURS[moteur_cle]
    modele = MODELES[modele_cle]
    reference = modele.reference[moteur.cle]
    requis = place_requise(modele, moteur.cle)
    port = port_effectif(moteur_cle, port)
    cle = bool(cle and moteur.variable_cle)
    ecoute = ecoute_lue(ecoute)
    service_cmd, service_fait = _service(moteur, modele, port, gpu, ecoute, cle)
    tirer_cmd, tirer_fait = _tirer(moteur, modele, port, cle)
    racine = f"http://127.0.0.1:{port}{moteur.chemin}"

    brutes = [
        Etape(
            cle="atteindre",
            label="Reach the target",
            commande="true",
        ),
    ]
    if moteur.plateforme:
        # AVANT tout le reste, et surtout avant la place disque : un moteur
        # qui n'existe pas pour ce noyau ne mérite pas qu'on mesure un disque.
        brutes.append(
            Etape(
                cle="plateforme",
                label="Check the platform",
                commande=(
                    "sh -c "
                    + shlex.quote(
                        f'test "$(uname -s)" = {shlex.quote(moteur.plateforme)}'
                    )
                ),
            )
        )
    if moteur.sudo:
        brutes.append(
            Etape(
                cle="sudo",
                label="Check sudo",
                # Un hôte qui réclame un mot de passe se signale ici plutôt
                # que de bloquer sans rien afficher au milieu d'une
                # installation.
                commande="sudo -n true 2>/dev/null || test ! -x /usr/bin/sudo",
            )
        )
    brutes += [
        Etape(
            cle="place",
            label="Check free space",
            # « df -P » est la sortie POSIX, que rendent aussi les df de BSD
            # et de macOS : la quatrième colonne de la deuxième ligne est la
            # place disponible, en Kio sous « -k ». La comparaison se fait en
            # Kio, arrondis au-dessus : un awk qui imprimerait des octets
            # passerait en notation scientifique au-delà de 2^31.
            commande=(
                'sh -c \'libre=$(df -Pk "$HOME" | awk "NR==2{print \\$4}"); '
                f'test "$libre" -ge {-(-requis // 1024)}\''
            ),
            # Le modèle déjà obtenu n'a plus à trouver sa place : une
            # reprise ou une seconde installation exigerait sinon une
            # seconde fois la taille de poids qui sont déjà sur le disque.
            deja_fait=tirer_fait,
        ),
        Etape(
            cle="paquet",
            label="Install the engine",
            commande=_INSTALLE[moteur.cle](),
            deja_fait=moteur.presence,
        ),
        Etape(
            cle="version",
            label="Check the engine version",
            # Placée AVANT le téléchargement : un moteur trop ancien se
            # découvre pour quelques octets plutôt que pour plusieurs Go.
            commande=moteur.version_test,
        ),
    ]
    if cle:
        brutes.append(
            Etape(
                cle="cle",
                label="Check the API key",
                commande="sh -c "
                + shlex.quote(
                    f"test -s {sous_le_compte(FICHIER_CLE)}"
                    f" && test -s {sous_le_compte(FICHIER_ENTETE)}"
                ),
            )
        )
    brutes += [
        *_service_et_modele(
            moteur, modele, service_cmd, service_fait, tirer_cmd, tirer_fait
        ),
        Etape(
            cle="ecouter",
            label="Check it listens",
            commande=f"{_curl(cle)} -fsS {racine}/models >/dev/null",
        ),
        Etape(
            cle="repondre",
            label="Check it answers",
            commande=(
                f"{_curl(cle)} -fsS {racine}/chat/completions "
                "-H 'Content-Type: application/json' -d "
                + shlex.quote(
                    '{"model": "%s", "max_tokens": 8, "messages": '
                    '[{"role": "user", "content": "ping"}]}' % reference
                )
                + " | grep -q content"
            ),
        ),
    ]
    return [
        Etape(
            cle=e.cle,
            label=e.label,
            commande=enrobe(cible, e.commande),
            deja_fait=enrobe(cible, e.deja_fait) if e.deja_fait else "",
            critique=e.critique,
        )
        for e in brutes
    ]


def desinstaller(
    moteur_cle: str,
    modele_cle: str,
    cible: dict,
    port: int | None = None,
    reference: str | None = None,
    service_lance: bool = False,
    cle: bool = False,
    modele_tire: bool = False,
) -> list[Etape]:
    """Les étapes qui défont l'installation, chacune sortant 0 quand ce
    qu'elle retire n'est plus là.

    `port` est celui que l'installation a retenu ; absent, le port par
    défaut du moteur, le seul qu'une installation sans port noté a pu
    prendre. `reference` est celle que l'installation sert, lue au journal
    par `reference_posee` ; absente, celle du catalogue. Le motif d'arrêt
    la nomme : un build lancé avant un changement du catalogue reste ainsi
    à portée.

    Sous Ollama, le démon sert tous les modèles de la machine : seul le
    nôtre est déchargé puis retiré, et seulement si `modele_tire` dit que
    l'installation l'a tiré elle-même. Un modèle déjà présent, dont l'étape
    de téléchargement a été sautée, appartient à qui l'a posé avant, et
    reste. « ollama rm » d'un modèle déjà absent
    échoue ; l'étape sort alors 0 si le démon répond et ne le liste plus.
    Le démon n'est arrêté, et son démarrage automatique retiré, que si
    `service_lance` dit que l'installation l'a lancé elle-même — le
    journal le note quand une étape qui le démarre a tourné au lieu d'être
    sautée (`lance_le_service`). « systemctl » atteint aussi le démon que
    l'unité amont fait tourner sous le compte « ollama » ; « pkill », borné
    au compte courant, ne sert qu'à un démon lancé hors systemd.
    Le retrait passe avant l'arrêt : « ollama rm » parle au démon.

    Sous les autres moteurs, le service est notre processus détaché, et
    l'arrêter est le seul geste : ses poids restent dans le cache du moteur,
    qui peut les partager avec d'autres modèles. « pkill » sort 1 quand rien
    ne correspond, ce qui veut dire « déjà arrêté » : seul un code au-delà
    compte comme un échec.

    Le moteur lui-même n'est jamais retiré. Il sert peut-être d'autres
    modèles, et un menu qui désinstalle plus que ce qu'il a posé surprend.

    `cle` dit que l'installation a posé une clé d'API : ses deux fichiers
    sont retirés après l'arrêt du serveur qui les lisait.
    """
    moteur = MOTEURS[moteur_cle]
    reference = reference or MODELES[modele_cle].reference[moteur.cle]
    gestes = []
    if moteur.cle == "ollama":
        ref = shlex.quote(reference)
        if modele_tire:
            gestes.append(
                (
                    "retrait",
                    "Remove the model",
                    f"ollama stop {ref} >/dev/null 2>&1; ollama rm {ref}"
                    f" || {{ l=$(ollama list) && ! printf '%s\\n' \"$l\""
                    f" | grep -qF {ref}; }}",
                )
            )
        if service_lance:
            gestes.append(
                (
                    "arret",
                    "Stop the service",
                    "sudo systemctl disable --now ollama 2>/dev/null"
                    f" || pkill {DU_COMPTE} -f -- {shlex.quote(MOTIF_OLLAMA)}",
                )
            )
    else:
        # Le motif borné au moteur, à la référence et au port : un motif nu
        # arrêterait tous les serveurs du moteur, et « llama » arrêterait
        # aussi Ollama.
        motif = motif_service(moteur.cle, reference, port_effectif(moteur_cle, port))
        gestes.append(
            (
                "arret",
                "Stop the service",
                f"pkill {DU_COMPTE} -f -- {shlex.quote(motif)}; test $? -le 1",
            )
        )
    if cle:
        gestes.append(
            (
                "cle",
                "Remove the API key",
                f"rm -f {sous_le_compte(FICHIER_CLE)} {sous_le_compte(FICHIER_ENTETE)}",
            )
        )
    return [
        Etape(
            cle=cle,
            label=label,
            commande=enrobe(cible, "sh -c " + shlex.quote(commande)),
            critique=False,
        )
        for cle, label, commande in gestes
    ]


def plan_lisible(liste: list[Etape]) -> str:
    """Le plan tel qu'il s'affiche avant la confirmation, une ligne par étape."""
    largeur = max((len(e.cle) for e in liste), default=0)
    return "\n".join(
        f"  {rang}. {e.cle.ljust(largeur)}  {e.commande}"
        for rang, e in enumerate(liste, 1)
    )


def contexte_reprise(etat: dict, liste: list[Etape]) -> dict:
    """L'état d'une installation interrompue, en données pures.

    Aucune entrée-sortie ici, volontairement : l'écran texte et l'écran
    plein rendent TOUS DEUX ce dictionnaire, et c'est la seule façon de
    garantir qu'ils ne décrivent jamais deux états différents.

    `etapes` porte une icône par étape — faite, échouée, pas encore
    atteinte — et `reprise_a` est le rang, à partir de 1, de la première
    étape qui reste à jouer.
    """
    faites = int(etat.get("etape_faite") or 0)
    echouee = etat.get("etape_echouee") or ""
    detail = []
    for rang, e in enumerate(liste, 1):
        if e.cle == echouee:
            icone = "⛔"
        elif rang <= faites:
            icone = "✅"
        else:
            icone = "⬜"
        detail.append({"rang": rang, "cle": e.cle, "label": e.label, "icone": icone})
    return {
        "cible": etat.get("cible", ""),
        "moteur": etat.get("moteur", ""),
        "modele": etat.get("modele", ""),
        "debut": etat.get("debut", ""),
        "etapes": detail,
        "faites": faites,
        "total": len(liste),
        "reprise_a": min(faites + 1, len(liste)) if liste else 1,
        "tentatives": int(etat.get("tentatives") or 0),
        "secondes": int(etat.get("secondes") or 0),
        "erreur": etat.get("erreur") or "",
        "code": etat.get("code"),
    }


def tire_le_modele(moteur_cle: str, etape_cle: str) -> bool:
    """Vrai quand l'étape `etape_cle`, si elle TOURNE au lieu d'être sautée,
    pose les poids que la désinstallation retire : le téléchargement
    d'Ollama, seul moteur dont la désinstallation retire le modèle. Les
    autres gardent leurs poids dans le cache du moteur."""
    return moteur_cle == "ollama" and etape_cle == "tirer"


def lance_le_service(moteur_cle: str, etape_cle: str) -> bool:
    """Vrai quand l'étape `etape_cle`, si elle TOURNE au lieu d'être sautée,
    peut démarrer le service du moteur : le journal le note alors pour que
    la désinstallation l'arrête.

    L'étape de service le fait sous tout moteur. Sous Ollama, l'étape
    d'installation aussi : l'installateur amont écrit l'unité systemd,
    l'active et la démarre, si bien que l'étape de service qui suit trouve
    le démon en marche et se saute. Cette étape ne tourne que si aucun
    binaire Ollama n'était là, donc aucun démon d'avant ne peut être pris
    pour le nôtre.
    """
    return etape_cle == "service" or (moteur_cle == "ollama" and etape_cle == "paquet")


# Les étapes à partir desquelles une installation a pu laisser quelque chose
# sur la cible : un serveur lancé, des poids tirés.
_ETAPES_QUI_POSENT = ("service", "tirer")


def a_pose(etat: dict) -> bool:
    """Vrai quand l'installation que décrit `etat`, une entrée du journal, a
    pu laisser un serveur ou des poids sur la cible.

    C'est le cas d'une installation terminée, de celle dont l'étape de
    service a tourné (`service_lance`), et de celle qui a atteint la
    première étape de service ou de téléchargement de SA liste : l'étape en
    échec si elle est notée, sinon celle qui suit les étapes franchies, qui
    a pu être interrompue en route. Un journal qui nomme un moteur ou un
    modèle inconnu rend faux : rien ici ne saurait le défaire.
    """
    moteur, modele = etat.get("moteur"), etat.get("modele")
    if moteur not in MOTEURS or modele not in MODELES:
        return False
    if etat.get("fin") or etat.get("service_lance"):
        return True
    cles = [
        e.cle
        for e in etapes(moteur, modele, {"kind": "local"}, cle=bool(etat.get("cle")))
    ]
    echouee = etat.get("etape_echouee")
    if echouee in cles:
        atteinte = cles.index(echouee)
    else:
        atteinte = int(etat.get("etape_faite") or 0)
    return atteinte >= min(cles.index(c) for c in _ETAPES_QUI_POSENT)


def version_suffisante(moteur_cle: str, brut: str) -> bool:
    """Vrai si la version lue atteint celle qu'Apertus exige.

    llama.cpp se numérote par construction — « b6671 » — et les trois autres
    par composants. Les deux se comparent en listes d'entiers, ce qui suffit
    ici parce qu'aucun des minimums ne porte de suffixe de pré-version.
    """
    import re

    moteur = MOTEURS[moteur_cle]
    trouve = re.search(moteur.version_regex, brut or "")
    if not trouve:
        return False
    attendu = re.search(moteur.version_regex, moteur.version_min)
    if not attendu:
        return False

    def pieces(correspondance):
        # Le premier groupe rempli : l'expression de llama.cpp en a un par
        # forme de numéro.
        texte = next(g for g in correspondance.groups() if g)
        return [int(x) for x in texte.split(".") if x.isdigit()]

    return pieces(trouve) >= pieces(attendu)
