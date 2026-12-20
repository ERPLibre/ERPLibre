#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Panorama des modèles ouverts et des moteurs qui les servent.

CE FICHIER PÉRIME. C'est sa propriété la plus importante, et la seule que le
code doit traiter comme un fait plutôt que comme un défaut. Le paysage des
modèles ouverts bouge en semaines : un relevé de trois mois annonce des
modèles remplacés, des tailles fausses et des bancs d'essai qui ne servent
plus à comparer. `DATE_RELEVE` porte donc la date du relevé, et
`fraicheur()` la traduit en un verdict que le menu AFFICHE au lieu de le
taire. Un panorama qui ne dit pas son âge se fait croire.

Le module est PUR : aucune lecture de fichier, aucun réseau, aucune horloge.
`age_jours` et `fraicheur` EXIGENT le jour courant, que le menu leur passe —
sans quoi aucun test ne pourrait vérifier leurs seuils.

Les champs de PROSE — une force, une faiblesse, l'architecture — portent les
deux langues et tiennent en une phrase. Les champs de CHIFFRES sont écrits une
seule fois, dans la typographie française : une taille en gigaoctets se lit
pareil dans les deux langues, et la dupliquer inviterait une moitié à dériver
de l'autre. `typographie()` les rend dans celle de l'anglais — unités et
virgule décimale —, pour le menu comme pour la documentation. Les moteurs et le score
de codage mêlent les deux — des noms et des nombres, mais aussi « auto-déclaré »
ou « master seulement » — et portent donc les deux langues ; un test vérifie
que les deux disent les mêmes nombres. Le long format vit dans la
documentation, qui est déjà outillée pour le bilinguisme.

Ce que ce panorama n'est pas : un classement. Deux modèles à trois points
d'écart sur un banc d'essai sont à égalité, l'échafaudage qui les appelle
pesant autant que ce qui les sépare. Les colonnes servent à ÉCARTER ce qui ne
tient pas sur une machine, pas à couronner un gagnant.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

# Le jour du relevé. Toute modification des tables ci-dessous doit l'avancer :
# c'est ce que le lecteur regarde pour décider s'il fait confiance au reste.
DATE_RELEVE = date(2026, 12, 18)

# Les deux seuils, en jours. Le premier marque un relevé encore utilisable, le
# second un relevé à ne plus croire sans vérifier. Ils sont courts exprès —
# entre ces deux versions d'un même modèle il se passe parfois six semaines.
AGE_TIEDE = 45
AGE_FROID = 120

# Les trois états, du plus sûr au moins sûr. Les valeurs sont des clés de
# traduction : le module ne traduit pas, il désigne.
FRAIS = "survey is fresh"
TIEDE = "survey should be re-read"
FROID = "survey is stale — check before trusting it"


def age_jours(aujourdhui: date) -> int:
    """L'âge du relevé en jours, au jour `aujourdhui`.

    Le jour courant est un ARGUMENT obligatoire : appeler l'horloge ici
    rendrait les seuils intestables. Le menu lit l'horloge et la passe.
    """
    return (aujourdhui - DATE_RELEVE).days


def fraicheur(aujourdhui: date) -> str:
    """La clé de traduction qui dit s'il faut encore croire ce panorama."""
    jours = age_jours(aujourdhui)
    if jours <= AGE_TIEDE:
        return FRAIS
    if jours <= AGE_FROID:
        return TIEDE
    return FROID


@dataclass(frozen=True)
class Moteur:
    """Un logiciel qui sert un modèle sur une API HTTP.

    `formats` est le champ décisif à la lecture : il dit quels dépôts de poids
    sont utilisables, et c'est lui qui écarte un modèle bien plus souvent que
    la mémoire disponible.

    `force` et `faiblesse` tiennent en UNE phrase chacune, dans les deux
    langues. Le long format — pourquoi une version minimale existe, quel piège
    guette, ce qu'une mesure a montré — vit dans la documentation, où il se lit
    sans lancer le CLI et où le bilinguisme est déjà outillé.
    """

    cle: str
    nom: str
    licence: str
    port: int
    api: str
    formats: str
    plateformes: str
    version_min: str
    force: dict[str, str]
    faiblesse: dict[str, str]


# Les moteurs que le relevé n'a pas su décrire. Ils sont NOMMÉS plutôt que
# rangés dans la table avec des cases vides : une ligne dont la moitié des
# colonnes disent « non relevé » encombre sans renseigner, et un menu qui
# propose un moteur qu'il ne sait pas décrire promet plus qu'il ne tient.
# Vide, le menu n'affiche pas la ligne.
NON_RELEVES: tuple[str, ...] = ()


@dataclass(frozen=True)
class Modele:
    """Un modèle à poids ouverts.

    `kv_par_jeton` est la colonne la plus utile du tableau, et la moins
    connue. Le coût d'un contexte croît avec elle, pas avec le nombre de
    paramètres : un modèle de quatre milliards atteint le million de jetons
    quand un modèle dense de soixante-dix n'atteint pas le dixième, parce que
    le premier ne paie que huit couches d'attention sur trente-deux.

    `contexte` distingue le NATIF de l'annoncé, par une convention SANS LANGUE
    plutôt que par des mots — « natifs », « sans YaRN » ou « conseillés »
    s'afficheraient en français au lecteur anglophone, et un test le refuse :

        65 536                       le natif, nu
        262 144 → 1,01 M YaRN        natif, puis ce qu'une extrapolation atteint
        262 144 → 1,01 M             natif, puis une extension dont la carte
                                     ne nomme pas la méthode
        1 048 576 (config) ⚑ 256 K   ce que l'éditeur conseille vraiment
        204 800 (config)             seule la configuration l'affirme

    La distinction n'est pas cosmétique. Un contexte extrapolé se dégrade bien
    avant sa limite — un banc d'essai mesure près d'un quart de qualité perdue
    entre la tranche des 128 k et celle du million — et une configuration peut
    dire 262 144 sous une carte qui annonce un million : la colonne dit
    laquelle des deux sources elle lit.
    """

    cle: str
    nom: str
    editeur: str
    parametres: str
    architecture: dict[str, str]
    contexte: str
    licence: str
    poids: str
    kv_par_jeton: str
    moteurs: dict[str, str]
    codage: dict[str, str]
    forces: dict[str, str]
    faiblesses: dict[str, str]
    note: dict[str, str]


# Les colonnes que la documentation reprend, dans cet ordre. Leurs valeurs
# sont écrites une fois, en typographie française, et `typographie()` les
# rend dans la langue du lecteur : les dupliquer par langue inviterait une
# moitié à dériver de l'autre.
COLONNES_MOTEUR = (
    "nom",
    "licence",
    "port",
    "api",
    "formats",
    "plateformes",
    "version_min",
)
COLONNES_MODELE = (
    "nom",
    "editeur",
    "parametres",
    "contexte",
    "licence",
    "poids",
    "kv_par_jeton",
)


def _m(
    cle,
    nom,
    licence,
    port,
    api,
    formats,
    plateformes,
    vmin,
    ffr,
    fen,
    wfr,
    wen,
) -> Moteur:
    """Un moteur, écrit court. Les deux dernières paires sont force puis
    faiblesse, français d'abord."""
    return Moteur(
        cle=cle,
        nom=nom,
        licence=licence,
        port=port,
        api=api,
        formats=formats,
        plateformes=plateformes,
        version_min=vmin,
        force={"fr": ffr, "en": fen},
        faiblesse={"fr": wfr, "en": wen},
    )


# L'ordre va du plus abordable au plus spécialisé : c'est celui dans lequel on
# les essaie, et non celui de leurs performances.
MOTEURS: dict[str, Moteur] = {
    m.cle: m
    for m in (
        _m(
            "ollama",
            "Ollama",
            "MIT",
            11434,
            "/v1 + /api",
            "GGUF + safetensors (MLX)",
            "Linux, macOS, Windows",
            "0.12.6",
            "Une commande pour installer, et le pont hf.co ouvre tous les"
            " GGUF communautaires sans catalogue à tenir.",
            "One command to install, and the hf.co bridge opens every"
            " community GGUF with no catalogue to maintain.",
            "Apertus n'est pas dans sa bibliothèque officielle : la référence"
            " nue échoue, il faut passer par un dépôt tiers.",
            "Apertus is not in its official library: the bare reference"
            " fails, a third-party repository is required.",
        ),
        _m(
            "llamacpp",
            "llama.cpp",
            "MIT",
            8080,
            "/v1 + /health",
            "GGUF, NVFP4, MXFP4",
            "CPU, CUDA, Vulkan, Metal, SYCL, ROCm, OpenVINO",
            "b6671",
            "Il s'installe sans droits d'administration, publie un binaire"
            " CUDA pour ARM64 comme pour x86_64, et son gabarit de discussion"
            " s'applique tout seul.",
            "It installs without root, ships a CUDA binary for ARM64 as well"
            " as x86_64, and its chat template applies by itself.",
            "Un paquet de distribution est souvent plus vieux que le minimum,"
            " et l'échec n'arrive qu'après le téléchargement.",
            "A distribution package is often older than the minimum, and the"
            " failure arrives only after the download.",
        ),
        _m(
            "llamafile",
            "llamafile",
            "Apache-2.0",
            8080,
            "/v1 + /health",
            "GGUF",
            "Linux, macOS, Windows; CUDA, Metal, ROCm, Vulkan",
            "0.10.0",
            "Un seul exécutable sans Python ni CUDA à installer, qui parle les"
            " API OpenAI et Anthropic.",
            "A single executable with no Python or CUDA to install, speaking"
            " both the OpenAI and Anthropic APIs.",
            "Il embarque un llama.cpp figé à sa sortie : le support d'un"
            " modèle dépend de la version du llamafile, pas de llama.cpp.",
            "It embeds a llama.cpp frozen at release time: model support"
            " depends on the llamafile version, not on llama.cpp.",
        ),
        _m(
            "mlx",
            "mlx-lm (MLX)",
            "MIT",
            8080,
            "/v1 + /health",
            "safetensors MLX INT2-INT8, MXFP4, NVFP4, MXFP8",
            "Apple Silicon",
            "0.27.1",
            "Le cadre d'Apple, qui sert les quantifications officielles de la"
            " famille Mini, et sa branche principale lit déjà le texte"
            " d'Apertus v1.5.",
            "Apple's own framework, serving the Mini family's official"
            " quantizations, and its main branch already reads Apertus v1.5"
            " text.",
            "Son serveur n'implémente que des contrôles de sécurité"
            " élémentaires, de son propre aveu : jamais exposé sans"
            " mandataire devant.",
            "Its server implements only basic security checks, by its own"
            " admission: never exposed without a proxy in front.",
        ),
        _m(
            "localai",
            "LocalAI",
            "MIT",
            8080,
            "/v1 + /api + /readyz",
            "GGUF + safetensors (via backends)",
            "Linux x86_64 + ARM64, macOS ARM64, Windows x86_64",
            "3.6.0",
            "Un seul cœur devant plusieurs moteurs, qui parle les API OpenAI"
            " et Anthropic et distingue « démarré » de « prêt ».",
            "One core in front of several engines, speaking the OpenAI and"
            ' Anthropic APIs and separating "started" from "ready".',
            "Sa galerie ne contient aucune entrée Apertus, et chaque moteur"
            " est une image téléchargée quand un modèle la demande, pas à"
            " l'installation.",
            "Its gallery holds no Apertus entry, and each backend is an image"
            " pulled when a model needs it, not at install time.",
        ),
        _m(
            "vllm",
            "vLLM",
            "Apache-2.0",
            8000,
            "/v1 + /health + /version",
            "safetensors bf16, FP8, NVFP4, int4",
            "Linux + CUDA (x86_64, ARM64), ROCm; CPU avx512, ARM, Apple",
            "0.10.2",
            "Il consomme directement les poids officiels de l'éditeur, et le"
            " lot récupère tout : un flux contre trente-deux change"
            " l'échelle.",
            "It consumes the publisher's official weights directly, and"
            " batching recovers everything: one stream against thirty-two"
            " changes the scale.",
            "Il n'annonce ni ses outils ni la vision — seule la longueur de"
            " contexte paraît dans /v1/models — et sa voie processeur n'a"
            " toutes ses fonctions qu'avec avx512, souvent absent d'une"
            " machine virtuelle.",
            "It announces neither tools nor vision — only the context length"
            " appears in /v1/models — and its CPU path has its full feature"
            " set only with avx512, often absent from a virtual machine.",
        ),
        _m(
            "sglang",
            "SGLang",
            "Apache-2.0",
            30000,
            "/v1 + /health",
            "safetensors bf16, FP8, int4, GGUF",
            "Linux + CUDA (x86_64, ARM64), ROCm; CPU",
            "0.5.3",
            "Le lot et le décodage spéculatif sont à un drapeau près, et ses"
            " roues CUDA couvrent ARM64 comme x86_64.",
            "Batching and speculative decoding are one flag away, and its"
            " CUDA wheels cover ARM64 as well as x86_64.",
            "Il exige CUDA 13 avec son compilateur, et la 1.0 a retiré les"
            " options dépréciées de la série 0.5.",
            "It requires CUDA 13 with its compiler, and 1.0 removed the"
            " options deprecated during the 0.5 series.",
        ),
    )
}


def _deux_langues(valeur) -> dict[str, str]:
    """{"fr", "en"} depuis une chaîne sans langue ou une paire (fr, en)."""
    if isinstance(valeur, str):
        return {"fr": valeur, "en": valeur}
    francais, anglais = valeur
    return {"fr": francais, "en": anglais}


def _mod(
    cle,
    nom,
    editeur,
    parametres,
    architecture,
    contexte,
    licence,
    poids,
    kv,
    moteurs,
    codage,
    ffr,
    fen,
    wfr,
    wen,
    nfr,
    nen,
) -> Modele:
    """Un modèle, écrit court. Les trois dernières paires sont forces,
    faiblesses puis note, français d'abord.

    `architecture` est une paire (français, anglais). `moteurs` et `codage` sont une chaîne sans langue, rendue telle quelle
    dans les deux, ou une paire (français, anglais) dès qu'un mot s'y
    traduit."""
    return Modele(
        cle=cle,
        nom=nom,
        editeur=editeur,
        parametres=parametres,
        architecture=_deux_langues(architecture),
        contexte=contexte,
        licence=licence,
        poids=poids,
        kv_par_jeton=kv,
        moteurs=_deux_langues(moteurs),
        codage=_deux_langues(codage),
        forces={"fr": ffr, "en": fen},
        faiblesses={"fr": wfr, "en": wen},
        note={"fr": nfr, "en": nen},
    )


# L'ordre répond à la question que le lecteur pose, pas à un classement.
# Apertus d'abord, parce que c'est le sujet de ce dépôt. Puis ce qui TOURNE
# sur une machine modeste, du plus petit au plus lourd en paramètres totaux :
# c'est la liste dans laquelle on choisit. Les modèles qui NE TIENNENT PAS
# ferment la marche, du moins gros au plus gros, pour que le mur se voie au
# lieu de se deviner.
MODELES: dict[str, Modele] = {
    m.cle: m
    for m in (
        _mod(
            "apertus-8b-instruct-2509",
            "Apertus-8B-Instruct-2509",
            "Swiss AI Initiative (EPFL / ETH / CSCS)",
            "8,05 G dense",
            (
                "dense, GQA, 32 couches, xIELU",
                "dense, GQA, 32 layers, xIELU",
            ),
            "65 536",
            "Apache-2.0 + USAGE_POLICY",
            "bf16 16,1 Go · FP8 9,1 Go · NVFP4 6,1 Go",
            "128,0 Kio (2·32·8·128·2)",
            "vLLM, SGLang, llama.cpp, llamafile, MLX, Ollama, LocalAI",
            (
                "HumanEval@10 67,0 · MBPP 36,2 (auto-déclaré)",
                "HumanEval@10 67.0 · MBPP 36.2 (self-reported)",
            ),
            "Le seul Apertus confortable : 15,0 Gio en bf16, sa fenêtre de"
            " 65 K entière sur une machine, et tous les moteurs du relevé le"
            " servent sans correctif.",
            "The only comfortable Apertus: 15.0 GiB in bf16, its full 65 K"
            " window on one machine, and every surveyed engine serves it"
            " unpatched.",
            "Gabarit de discussion non standard dont les jetons spéciaux"
            " fuient s'il est mal appliqué, et 67,0 en HumanEval contre 97,0"
            " pour Qwen3-32B.",
            "A non-standard chat template whose special tokens leak when it"
            " is misapplied, and 67.0 on HumanEval against 97.0 for"
            " Qwen3-32B.",
            "Le modèle à épingler pour ce dépôt, pas v1.5 ; le noyau CUDA"
            " xIELU fusionné n'a aucune licence, donc un projet AGPL s'en"
            " tient au repli PyTorch.",
            "The model to pin for this repository, not v1.5; the fused xIELU"
            " CUDA kernel carries no licence, so an AGPL project stays on the"
            " PyTorch fallback.",
        ),
        _mod(
            "apertus-70b-instruct-2509",
            "Apertus-70B-Instruct-2509",
            "Swiss AI Initiative (EPFL / ETH / CSCS)",
            "70,6 G dense",
            (
                "dense, GQA, 80 couches, xIELU",
                "dense, GQA, 80 layers, xIELU",
            ),
            "65 536",
            "Apache-2.0 + USAGE_POLICY",
            "4 bits 39,9 Go · FP8 72,8 Go · bf16 141,2 Go",
            "320,0 Kio (2·80·8·128·2)",
            "vLLM, llama.cpp, Ollama, LocalAI",
            (
                "HumanEval@10 73,0 · MBPP 47,0 (auto-déclaré)",
                "HumanEval@10 73.0 · MBPP 47.0 (self-reported)",
            ),
            "Ouvert par ses données autant que par ses poids, 1811 langues,"
            " et une quantification 4 bits tient largement sur une machine à"
            " 39,9 Go.",
            "Open by its data as much as by its weights, 1811 languages, and"
            " a 4-bit quantization fits one machine with room to spare at"
            " 39.9 GB.",
            "Dense : les 40 Go de poids 4 bits sont relus à chaque jeton,"
            " 6,8 jet/s de plafond et 4 à 5 en pratique ; en bf16 il ne tient"
            " nulle part.",
            "Dense: its 40 GB of 4-bit weights are reread for every token, a"
            " 6.8 tok/s ceiling and 4 to 5 in practice; in bf16 it fits"
            " nowhere.",
            "Aucune quantification n'est officielle, et unsloth-bnb-4bit pèse"
            " 114,4 Go et non 40 : sa quantification « dynamique » laisse"
            " 52,5 G en bf16.",
            "No quantization is official, and unsloth-bnb-4bit weighs"
            " 114.4 GB rather than 40: its dynamic quantization leaves"
            " 52.5 G in bf16.",
        ),
        _mod(
            "apertus-v1.1-mini",
            "Apertus v1.1 Mini (0.5B, 1.5B, 4B)",
            "Swiss AI Initiative (EPFL / ETH / CSCS)",
            "0,5 / 1,5 / 4 G dense",
            (
                "dense, GQA, 20 / 16 / 24 couches",
                "dense, GQA, 20 / 16 / 24 layers",
            ),
            "4 096 (x3)",
            "Apache-2.0 + USAGE_POLICY",
            "4B 7,7 Go · 1.5B 3,0 Go · 0.5B 1,1 Go",
            "96,0 / 32,0 / 20,0 Kio (4B / 1,5B / 0,5B)",
            (
                "vLLM, llama.cpp (officielles en MLX)",
                "vLLM, llama.cpp (official builds in MLX)",
            ),
            ("aucun publié", "none published"),
            "Les six dépôts tiennent ensemble en 21,8 Gio, et le 1.5B"
            " plafonne à 90 jet/s : de quoi tout garder résident sur une"
            " petite machine.",
            "All six repositories fit together in 21.8 GiB, and the 1.5B tops"
            " out at 90 tok/s: enough to keep the whole family resident on a"
            " small machine.",
            "4 096 jetons de contexte, rédhibitoire pour un assistant de"
            " code, et le 4B-Instruct n'a aucun build NVFP4, ni officiel ni"
            " communautaire.",
            "A 4 096-token context, fatal for a coding assistant, and the"
            " 4B-Instruct has no NVFP4 build at all, official or community.",
            "Neuf des dix quantifications officielles sont en MLX, donc Apple"
            " uniquement ; la seule NVFP4 ne couvre que le 1,5 milliard.",
            "Nine of the ten official quantizations are MLX, hence"
            " Apple-only; the only NVFP4 one covers just the 1.5-billion"
            " model.",
        ),
        _mod(
            "apertus-v1.5-8b",
            "Apertus-v1.5-8B",
            "Swiss AI Initiative (EPFL / ETH / CSCS)",
            "8,90 G dense (multimodal)",
            (
                "dense, GQA, 32 couches, tours image et audio",
                "dense, GQA, 32 layers, image and audio towers",
            ),
            "262 144",
            "Apache-2.0 (gated)",
            "bf16 18,4 Go · FP8 11,4 Go · NVFP4 9,0 Go",
            "128,0 Kio (2·32·8·128·2)",
            (
                "llama.cpp ≥ b12898, mlx-lm main (texte) ; fork vLLM",
                "llama.cpp ≥ b12898, mlx-lm main (text); vLLM fork",
            ),
            (
                "HumanEval@1 68,8 · MBPP 51,8 (auto-déclaré)",
                "HumanEval@1 68.8 · MBPP 51.8 (self-reported)",
            ),
            "262 144 jetons sur une machine sans effort, 49,1 Gio pour un"
            " créneau plein, et la seule voie multimodale d'Apertus.",
            "262 144 tokens on one machine without strain, 49.1 GiB for a"
            " full slot, and Apertus's only multimodal path.",
            "vLLM exige encore le fork, la PR #50496 ayant manqué 0.35.0, et"
            " llama.cpp amont ne sert que le texte, sans GGUF du dépôt"
            " officiel chez les grands quantificateurs.",
            "vLLM still needs the fork, PR #50496 having missed 0.35.0, and"
            " upstream llama.cpp serves text only, with no GGUF of the"
            " official repository from the major quantizers.",
            "Depuis b12898 le convertisseur amont garde les 266 752 entrées du"
            " vocabulaire mais retire les tours image et audio ; les GGUF"
            " « -text- » antérieurs restent tronqués à 131 072.",
            "Since b12898 the upstream converter keeps the 266 752-entry input"
            " vocabulary but drops the image and audio towers; older -text-"
            " GGUFs remain truncated to 131 072.",
        ),
        _mod(
            "apertus-v1.5-70b",
            "Apertus-v1.5-70B",
            "Swiss AI Initiative (EPFL / ETH / CSCS)",
            "72,0 G dense (multimodal)",
            (
                "dense, GQA, 80 couches, tours image et audio",
                "dense, GQA, 80 layers, image and audio towers",
            ),
            "262 144",
            "Apache-2.0 (gated)",
            "W4A16 43,0 Go · FP8 76,2 Go · bf16 144,6 Go",
            "320,0 Kio (2·80·8·128·2)",
            (
                "llama.cpp ≥ b12898, mlx-lm main (texte) ; fork vLLM",
                "llama.cpp ≥ b12898, mlx-lm main (text); vLLM fork",
            ),
            (
                "HumanEval@1 70,3 · MBPP 61,4 (auto-déclaré)",
                "HumanEval@1 70.3 · MBPP 61.4 (self-reported)",
            ),
            "Un cache fp8 ouvre 262 144 sur une machine : le W4A16-KV8, seul"
            " build livré avec ses échelles fp8 calibrées, y tient en 40,0 Gio"
            " de poids et 40,0 Gio de cache, avec 35 Gio de marge.",
            "An fp8 cache opens 262 144 on one machine: W4A16-KV8, the only"
            " build shipping calibrated fp8 scales, fits in 40.0 GiB of"
            " weights and 40.0 GiB of cache, with 35 GiB to spare.",
            "Ce sont les 80 Gio de cache bf16 qui ferment la porte, pas les"
            " poids, et le débit plafonne entre 3,6 et 6,3 jet/s selon la"
            " quantification.",
            "It is the 80 GiB of bf16 cache that shuts the door, not the"
            " weights, and throughput tops out between 3.6 and 6.3 tok/s"
            " depending on quantization.",
            "Le seul build livré avec un cache fp8 calibré est le moins"
            " supporté, et le NVFP4 d'onprem-ai est mixte : NVFP4 sur les"
            " MLP, FP8 sur l'attention.",
            "The only build shipping a calibrated fp8 cache is the least"
            " supported, and onprem-ai's NVFP4 is mixed: NVFP4 on the MLPs,"
            " FP8 on attention.",
        ),
        _mod(
            "qwen3.5-4b",
            "Qwen3.5-4B",
            "Alibaba (Qwen)",
            "4,66 G dense (multimodal)",
            (
                "dense hybride multimodal, 8 couches d'attention sur 32",
                "hybrid multimodal dense, 8 attention layers of 32",
            ),
            "262 144 → 1,01 M YaRN",
            "Apache-2.0",
            "bf16 9,3 Go (8,7 Gio)",
            "32,0 Kio (2·8·4·256·2)",
            "vLLM, llama.cpp, Ollama, LocalAI",
            ("aucun publié", "none published"),
            "La preuve que le contexte ne suit pas la taille : quatre"
            " milliards de paramètres documentent 1,01 M de jetons, pour"
            " 39,5 Gio au total à cette longueur.",
            "Proof that context does not follow size: four billion parameters"
            " document 1.01 M tokens, for 39.5 GiB all told at that length.",
            "À 1,01 M, le cache vaut trois fois et demie le modèle, 30,8 Gio"
            " contre 8,7, et, étant dense, il plafonne à 34,1 jet/s sans"
            " aucun banc de code.",
            "At 1.01 M the cache is worth three and a half times the model,"
            " 30.8 GiB against 8.7, and being dense it tops out at 34.1 tok/s,"
            " with no coding benchmark.",
            "À garder au menu pour ce qu'il démontre, pas pour ce qu'il"
            " code : la longueur de contexte tient à l'encodage positionnel"
            " et à l'attention.",
            "Keep it on the menu for what it demonstrates, not for what it"
            " codes: context length comes from positional encoding and"
            " attention layout.",
        ),
        _mod(
            "gpt-oss-20b",
            "gpt-oss-20b",
            "OpenAI",
            "20,9 G · act. 3,6 G (MoE)",
            (
                "MoE, GQA, 24 couches dont 12 à fenêtre 128, 32 experts top-4",
                "MoE, GQA, 24 layers, 12 with a 128 window, 32 experts top-4",
            ),
            "131 072",
            "Apache-2.0",
            "MXFP4 13,8 Go · GGUF 12,1 Go",
            "48,0 Kio (2·24·8·64·2)",
            "vLLM, llama.cpp, Ollama, LocalAI",
            (
                "SWE-bench Verified 0,607 (auto-déclaré) · 0,340 OpenHands (indépendant)",
                "SWE-bench Verified 0.607 (self-reported) · 0.340 OpenHands (independent)",
            ),
            "Apache-2.0 pur en 12,8 Gio, et sa fenêtre entière n'ajoute que"
            " 6,0 Gio de cache, 3,0 si le moteur gère la fenêtre glissante :"
            " il tient sur une carte de 24 Go.",
            "Plain Apache-2.0 at 12.8 GiB, and its full window adds only"
            " 6.0 GiB of cache, 3.0 when the engine honours the sliding"
            " window: it fits a 24 GB card.",
            "Au banc que fait tourner NVIDIA, Nemotron 3.5 Lightning le"
            " dépasse sur Terminal-Bench 2.1, 0,246 contre 0,152, avec huit"
            " fois plus de contexte.",
            "On the bench NVIDIA runs, Nemotron 3.5 Lightning beats it on"
            " Terminal-Bench 2.1, 0.246 against 0.152, with eight times the"
            " context.",
            "Même recette que gpt-oss-120b : 12 de ses 24 couches ne gardent"
            " que 128 jetons de cache, d'où 24,0 Kio par jeton avec un moteur"
            " qui gère la fenêtre.",
            "Same recipe as gpt-oss-120b: 12 of its 24 layers keep only 128"
            " tokens of cache, hence 24.0 KiB per token on an engine that"
            " honours the window.",
        ),
        _mod(
            "qwen3.8-27b",
            "Qwen3.8-27B",
            "Alibaba (Qwen)",
            "27,8 G dense (multimodal)",
            (
                "dense hybride multimodal, 16 couches d'attention sur 64",
                "hybrid multimodal dense, 16 attention layers of 64",
            ),
            "262 144 → 1 M YaRN",
            "Apache-2.0",
            "Q4 17,6 Go · NVFP4 21,9 Go · FP8 30,9 Go · bf16 55,6 Go",
            "64,0 Kio (2·16·4·256·2) calc.",
            "vLLM, llama.cpp, Ollama, LocalAI",
            (
                "Terminal-Bench 2.1 0,798 (indépendant) · 0,730 (auto-déclaré)",
                "Terminal-Bench 2.1 0.798 (independent) · 0.730 (self-reported)",
            ),
            "Il frappe au-dessus de sa taille, 0,798 de Terminal-Bench"
            " indépendant pour 27,8 G, et sa fenêtre native entière ne coûte"
            " que 16 Gio de cache.",
            "It punches above its size, 0.798 on an independent"
            " Terminal-Bench for 27.8 G, and its whole native window costs"
            " only 16 GiB of cache.",
            "Dense, donc disqualifié sur le débit : son quasi-jumeau"
            " Qwen3.6-27B a été mesuré à 12,63 jet/s sur un nœud, sous la"
            " vitesse interactive.",
            "Dense, hence disqualified on throughput: its near-twin"
            " Qwen3.6-27B was measured at 12.63 tok/s on one node, below"
            " interactive speed.",
            "Filtrer sur les paramètres ACTIFS, jamais sur le total : un MoE"
            " de 229 G à 10 G tourne trois fois plus vite que ce dense"
            " de 27 G.",
            "Filter on ACTIVE parameters, never on the total: a 229 G MoE"
            " with 10 G active runs three times faster than this 27 G dense"
            " model.",
        ),
        _mod(
            "nemotron-3.5-lightning-30b-a3b",
            "Nemotron 3.5 Lightning 30B-A3B",
            "NVIDIA",
            "31,6 G · act. 3,5 G (MoE)",
            (
                "Mamba-2 + MoE, 6 couches d'attention sur 52, 128 experts top-6",
                "Mamba-2 + MoE, 6 attention layers of 52, 128 experts top-6",
            ),
            "1 048 576",
            "OpenMDW-1.1",
            "Q4_0 18,9 Go · NVFP4 21,6 Go · Q8_0 33,6 Go · bf16 65,8 Go",
            "6,0 Kio (2·6·2·128·2)",
            "vLLM, llama.cpp, Ollama, LocalAI",
            (
                "Terminal-Bench 2.1 0,24 (indépendant) · 0,246 (auto-déclaré)",
                "Terminal-Bench 2.1 0.24 (independent) · 0.246 (self-reported)",
            ),
            "L'un des caches les moins chers relevés, et un million de jetons"
            " que l'éditeur valide sur ce matériel : 26,1 Gio au total en"
            " NVFP4 avec un cache bf16, sous licence permissive.",
            "One of the cheapest caches on record, and a million tokens its"
            " publisher validates on this hardware: 26.1 GiB all told in"
            " NVFP4 with a bf16 cache, under a permissive licence.",
            "Codeur modeste, 0,24 de Terminal-Bench 2.1 mesuré par un tiers,"
            " et sur ce matériel son NVFP4 passe par des noyaux W4A16 Marlin,"
            " pas par le FP4 natif.",
            "A modest coder, 0.24 on Terminal-Bench 2.1 measured by a third"
            " party, and on this hardware its NVFP4 runs through W4A16 Marlin"
            " kernels, not native FP4.",
            "Remplace Nemotron 3 Nano 30B-A3B, de géométrie identique et"
            " mesuré à 0,07 au même banc tiers ; la configuration bf16 dit"
            " encore 262 144, celle du NVFP4 1 048 576.",
            "Replaces Nemotron 3 Nano 30B-A3B, of identical geometry and"
            " measured at 0.07 on the same third-party bench; the bf16"
            " configuration still says 262 144, the NVFP4 one 1 048 576.",
        ),
        _mod(
            "kimi-linear-48b-a3b",
            "Kimi-Linear-48B-A3B-Instruct",
            "Moonshot AI",
            "49,1 G · act. ~3 G (MoE)",
            (
                "MoE hybride, 7 couches MLA sur 27, le reste KDA",
                "hybrid MoE, 7 MLA layers of 27, the rest KDA",
            ),
            "1 048 576",
            "MIT",
            "bf16 98,3 Go · Q8_0 52,2 Go · Q4_K_M 30,1 Go",
            "7,9 Kio (MLA 7·576·2)",
            "vLLM, SGLang, llama.cpp",
            (
                "LiveCodeBench v6 45,7 (auto-déclaré)",
                "LiveCodeBench v6 45.7 (self-reported)",
            ),
            "Un million de jetons natifs pour 7,9 Gio de cache, car seules"
            " sept couches en gardent un, et le tout tient sur une machine"
            " même en bf16 à 98,3 Go.",
            "A native million tokens for 7.9 GiB of cache, since only seven"
            " layers keep one, and it all fits one machine even in bf16 at"
            " 98.3 GB.",
            "Un modèle de recherche dont le seul score de code est"
            " auto-déclaré, 45,7 en LiveCodeBench v6, et sans support Ollama"
            " confirmé.",
            "A research model whose only coding score is self-reported, 45.7"
            " on LiveCodeBench v6, and with no confirmed Ollama support.",
            "Son contexte vient de couches MLA sans encodage positionnel, pas"
            " de YaRN ; l'état récurrent KDA ajoute environ 40 Mio par"
            " séquence, quelle que soit la longueur.",
            "Its context comes from MLA layers with no positional encoding,"
            " not from YaRN; the KDA recurrent state adds about 40 MiB per"
            " sequence, whatever the length.",
        ),
        _mod(
            "qwen4-35b-a3b",
            "Qwen4-35B-A3B",
            "Alibaba (Qwen)",
            "35 G · act. 3 G (MoE) · 56,8 G",
            (
                "MoE hybride multimodal, 10 couches QSA sur 40, table n-gram 20 G",
                "hybrid multimodal MoE, 10 QSA layers of 40, 20 G n-gram table",
            ),
            "1 048 576",
            "Apache-2.0",
            "Q4_K_M 32,9 Go · NVFP4 46,9 Go · FP8 60,2 Go · bf16 113,6 Go",
            "20,0 Kio (2·10·2·256·2)",
            "vLLM (≥ 0.36, nightly), llama.cpp, Ollama",
            (
                "Terminal-Bench 4.1 0,212 (indépendant) · DeepSWE 61,8 (auto-déclaré)",
                "Terminal-Bench 4.1 0.212 (independent) · DeepSWE 61.8 (self-reported)",
            ),
            "Un million de jetons natifs, sans YaRN, sous Apache-2.0, pour"
            " 20 Kio de cache par jeton : 76 Gio au total en FP8 à 1 M sur"
            " une machine.",
            "A native million tokens, no YaRN, under Apache-2.0, at 20 KiB of"
            " cache per token: 76 GiB all told in FP8 at 1 M on one machine.",
            "Le « 35B » pèse 56,8 G avec sa table n-gram de 20 G, vLLM exige"
            " une préversion, et sur Terminal-Bench 4.1 il reste sous"
            " Qwen3.8-Flash-Next, 0,212 contre 0,242.",
            'The "35B" weighs 56.8 G with its 20 G n-gram table, vLLM needs a'
            " pre-release build, and on Terminal-Bench 4.1 it stays below"
            " Qwen3.8-Flash-Next, 0.212 against 0.242.",
            "Remplace Qwen3.5 et 3.6-35B-A3B, de géométrie identique ; sur"
            " GB10, la recette vLLM demande l'image qwen4, --kv-cache-dtype"
            " fp8 et un pilote R595+ pour l'encodeur visuel.",
            "Replaces Qwen3.5 and 3.6-35B-A3B, of identical geometry; on GB10"
            " the vLLM recipe asks for the qwen4 image, --kv-cache-dtype fp8"
            " and an R595+ driver for the vision encoder.",
        ),
        _mod(
            "nemotron-3.5-bolt-74b-a9b",
            "Nemotron 3.5 Bolt 74B-A9B (24GB)",
            "NVIDIA",
            "74,9 G · act. ~9 G (MoE)",
            (
                "Mamba-2 + LatentMoE, 8 couches d'attention sur 88, vision",
                "Mamba-2 + LatentMoE, 8 attention layers of 88, vision",
            ),
            "262 144",
            "OpenMDW-1.1",
            "2 bits 24,1 Go · GGUF 22,0 Go · bf16 149,8 Go",
            "8,0 Kio (2·8·2·128·2)",
            "vLLM, llama.cpp, Ollama",
            (
                "Terminal-Bench 2.1 0,510 (2 bits) · 0,539 (bf16) (auto-déclaré)",
                "Terminal-Bench 2.1 0.510 (2 bits) · 0.539 (bf16) (self-reported)",
            ),
            "Un 74,9 G livré en 24,1 Go grâce à des experts quantifiés en"
            " 2 bits, à 0,510 sur Terminal-Bench 2.1 selon l'éditeur contre"
            " 0,539 en bf16.",
            "A 74.9 G model shipped at 24.1 GB thanks to experts quantized to"
            " 2 bits, at 0.510 on Terminal-Bench 2.1 per its publisher"
            " against 0.539 in bf16.",
            "La perte à 2 bits n'est mesurée que par l'éditeur lui-même, et"
            " sur une machine de 128 Go Nemotron 3.5 Super VL en NVFP4 le"
            " domine.",
            "The 2-bit loss is measured only by the publisher itself, and on"
            " a 128 GB machine Nemotron 3.5 Super VL in NVFP4 dominates it.",
            "ollama run nemotron-3.5-bolt:74b-a9b sert ce 2 bits (25 Go,"
            " 256 K) ; sous llama.cpp, l'image demande en plus un mmproj de"
            " 1,7 Go.",
            "ollama run nemotron-3.5-bolt:74b-a9b serves this 2-bit build"
            " (25 GB, 256 K); under llama.cpp, image input needs an extra"
            " 1.7 GB mmproj.",
        ),
        _mod(
            "mistral-5-nano-preview",
            "Mistral 5 Nano (NemoChonk-Nano-95B-A7B-Preview)",
            "Mistral AI",
            "95,2 G · act. 6,7 G (MoE)",
            (
                "GDP + MoE, 8 couches d'attention creuse sur 72, MXFP4 natif",
                "GDP + MoE, 8 sparse attention layers of 72, native MXFP4",
            ),
            "1 048 576",
            "Mistral 5 Ecosystem Open-Weight License",
            "IQ2_M 37,0 Go · MXFP4 59,9 Go · MXFP4+FP8 63,3 Go",
            "8,0 Kio (2·8·1·256·2)",
            (
                "llama.cpp (master seulement), fork Mistral de vLLM",
                "llama.cpp (master only), Mistral's vLLM fork",
            ),
            (
                "AA Coding Agent Index v2.1 31,1 (auto-déclaré)",
                "AA Coding Agent Index v2.1 31.1 (self-reported)",
            ),
            "Le cache le plus léger des Mistral, 8 Gio pour un million de"
            " jetons, et 36,14 jet/s mesurés par un tiers en décodage sur ce"
            " silicium avec un GGUF MXFP4_MOE de 53,4 Go.",
            "The lightest cache of any Mistral, 8 GiB for a million tokens,"
            " and 36.14 tok/s measured by a third party decoding on this"
            " silicon with a 53.4 GB MXFP4_MOE GGUF.",
            "Une Preview qu'aucune version publiée d'un moteur ne charge :"
            " llama.cpp sur master seulement, vLLM par un fork qui n'annonce"
            " pas ce silicium, et rien de mesuré au-delà de 253 K.",
            "A preview that no released engine version loads: llama.cpp on"
            " master only, vLLM through a fork that does not list this"
            " silicon, and nothing measured beyond 253 K.",
            "Épingler dépôt et révision, c'est une Preview, et sa licence"
            " exige une licence séparée pour un service hébergé ou au-delà de"
            " 1 G$ de revenu sur douze mois.",
            "Pin the repository and the revision, it is a preview, and its"
            " licence requires a separate licence for a hosted service or"
            " above US$1 billion of revenue over twelve months.",
        ),
        _mod(
            "gpt-oss-120b",
            "gpt-oss-120b",
            "OpenAI",
            "116,8 G · act. 5,1 G (MoE)",
            (
                "MoE, GQA, 36 couches dont 18 à fenêtre 128, 128 experts top-4",
                "MoE, GQA, 36 layers, 18 with a 128 window, 128 experts top-4",
            ),
            "131 072",
            "Apache-2.0",
            "MXFP4 65,2 Go · GGUF 63,4 Go",
            "72,0 Kio (2·36·8·64·2)",
            "llama.cpp, Ollama, LocalAI, vLLM",
            (
                "SWE-bench Verified 0,624 (auto-déclaré) · 0,419 OpenHands (indépendant)",
                "SWE-bench Verified 0.624 (self-reported) · 0.419 OpenHands (independent)",
            ),
            "La chose la plus rapide vérifiée sur ce silicium : 1 956 jet/s"
            " en préremplissage, 60,57 en décodage, et sa fenêtre entière"
            " tient.",
            "The fastest thing verified on this silicon: 1 956 tok/s in"
            " prefill, 60.57 decoding, and its entire window fits.",
            "131 072 jetons, la moitié de ce qu'un agent de dépôt demande, et"
            " OpenAI n'a publié aucun modèle généraliste ouvert depuis le"
            " 5 août 2025.",
            "131 072 tokens, half of what a repository agent asks for, and"
            " OpenAI has published no open general-purpose model since"
            " 5 August 2025.",
            "Excellent en complétion locale ; un moteur qui gère sa fenêtre"
            " glissante ne paie que 36,0 Kio par jeton, et sans le noyau"
            " NVIDIA 6.17.1 son chargement passe de 22 s à 104 s.",
            "Excellent as local completion; an engine that honours its"
            " sliding window pays only 36.0 KiB per token, and without the"
            " NVIDIA 6.17.1 kernel its load time goes from 22 s to 104 s.",
        ),
        _mod(
            "mistral-small-4-119b-2603",
            "Mistral-Small-4-119B-2603",
            "Mistral AI",
            "119 G · act. 6,5 G (MoE)",
            (
                "MoE multimodal, MLA, 36 couches, 128 experts",
                "multimodal MoE, MLA, 36 layers, 128 experts",
            ),
            "8 192 → 1 048 576 YaRN (config) ⚑ 256 K",
            "Apache-2.0",
            "IQ4_XS 58,1 Go · NVFP4 70,8 Go · FP8 120,9 Go",
            "22,5 Kio (MLA 36·320·2)",
            "vLLM, llama.cpp",
            (
                "aucun publié exploitable (cartes en images)",
                "none usable (cards publish images)",
            ),
            "Apache-2.0, 6,5 G actifs et 65,9 Gio en NVFP4 sur une machine,"
            " avec un cache latent de 22,5 Kio qui paie sa fenêtre conseillée"
            " de 256 K en 5,6 Gio.",
            "Apache-2.0, 6.5 G active and 65.9 GiB in NVFP4 on one machine,"
            " with a 22.5 KiB latent cache that pays for its recommended 256 K"
            " window with 5.6 GiB.",
            "Aucun score de codage exploitable, ses cartes publiant leurs"
            " chiffres en images, et aucune entrée dans la bibliothèque"
            " Ollama : vLLM ou llama.cpp seulement.",
            "No usable coding score, its cards publishing their figures as"
            " images, and no entry in the Ollama library: vLLM or llama.cpp"
            " only.",
            "Un cache MLA se compte latent plus RoPE, 36·(256+64)·2 : lu comme"
            " une attention ordinaire à 32 têtes, il paraîtrait vingt-cinq"
            " fois plus cher, et llama.cpp, qui stocke V à part, monte à"
            " 40,5 Kio.",
            "An MLA cache counts latent plus RoPE, 36·(256+64)·2: read as"
            " ordinary attention with 32 heads it would look twenty-five times"
            " dearer, and llama.cpp, storing V separately, reaches 40.5 KiB.",
        ),
        _mod(
            "nemotron-3.5-super-vl-120b-a12b",
            "Nemotron 3.5 Super VL 120B-A12B",
            "NVIDIA",
            "124,5 G · act. ~12 G (MoE)",
            (
                "Mamba-2 + LatentMoE, 8 couches d'attention sur 88, vision",
                "Mamba-2 + LatentMoE, 8 attention layers of 88, vision",
            ),
            "1 048 576",
            "OpenMDW-1.1",
            "Q4_0 72,1 Go · NVFP4 75,0 Go · Q8_0 128,5 Go · bf16 248,9 Go",
            "8,0 Kio (2·8·2·128·2)",
            "vLLM, llama.cpp, Ollama",
            (
                "Terminal-Bench 2.1 0,628 (auto-déclaré, NVFP4)",
                "Terminal-Bench 2.1 0.628 (self-reported, NVFP4)",
            ),
            "Un million de jetons natifs sur une machine : 75,0 Go de poids"
            " NVFP4 plus 8,0 Gio de cache bf16, 77,8 Gio au total, et il lit"
            " le texte, l'image et la vidéo.",
            "A native million tokens on one machine: 75.0 GB of NVFP4 weights"
            " plus 8.0 GiB of bf16 cache, 77.8 GiB all told, and it reads"
            " text, images and video.",
            "Aucun chiffre de codage indépendant, et la table même de NVIDIA"
            " donne Qwen3.8-Flash-Next à 0,858 contre 0,607 sur"
            " Terminal-Bench 2.1, en bf16.",
            "No independent coding figure, and NVIDIA's own table gives"
            " Qwen3.8-Flash-Next 0.858 against 0.607 on Terminal-Bench 2.1,"
            " in bf16.",
            "Remplace Nemotron 3 Super 120B-A12B ; la recette de l'éditeur"
            " pour ce matériel exige une image vLLM nightly, une seule"
            " séquence et --gpu-memory-utilization 0.75.",
            "Replaces Nemotron 3 Super 120B-A12B; the publisher's recipe for"
            " this hardware needs a nightly vLLM image, a single sequence and"
            " --gpu-memory-utilization 0.75.",
        ),
        _mod(
            "mistral-medium-3.5-128b",
            "Mistral-Medium-3.5-128B",
            "Mistral AI",
            "127,7 G dense (Devstral Small 2 : 24 G dense)",
            (
                "dense multimodal, GQA, 88 couches",
                "multimodal dense, GQA, 88 layers",
            ),
            "262 144",
            "Modified MIT",
            "Q4_K_M 74,9 Go · FP8 133,6 Go · Devstral Small 2 Q4 15 Go",
            "352,0 Kio (2·88·8·128·2)",
            "vLLM, llama.cpp, Ollama",
            (
                "SWE-bench Verified 0,776 (auto-déclaré)",
                "SWE-bench Verified 0.776 (self-reported)",
            ),
            "Le successeur que Mistral désigne pour tous ses Devstral : 0,776"
            " de SWE-bench Verified contre 0,722, multimodal, et servi par"
            " vLLM, llama.cpp et Ollama.",
            "The successor Mistral names for all its Devstral models: 0.776"
            " on SWE-bench Verified against 0.722, multimodal, and served by"
            " vLLM,"
            " llama.cpp and Ollama.",
            "Dense : 74,9 Go relus à chaque jeton, 3,6 jet/s de plafond en Q4,"
            " et sa fenêtre pleine coûte 88 Gio de cache bf16, plus que ses"
            " poids.",
            "Dense: 74.9 GB reread for every token, a 3.6 tok/s ceiling in Q4,"
            " and its full window costs 88 GiB of bf16 cache, more than its"
            " weights.",
            "Devstral Small 2, sous Apache-2.0, reste le seul modèle dédié au"
            " code sous 24 Go ; les GGUF du 128B produits avant le commit c4be198"
            " de sa configuration dégradent le long contexte.",
            "Devstral Small 2, under Apache-2.0, remains the only dedicated"
            " coding model under 24 GB; 128B GGUFs made before commit c4be198 of"
            " its configuration degrade long context.",
        ),
        _mod(
            "qwen3.8-flash-next",
            "Qwen3.8-Flash-Next",
            "Alibaba (Qwen)",
            "125 G · act. 6 G (MoE) · 180 G",
            (
                "MoE hybride, 12 couches d'attention sur 48",
                "hybrid MoE, 12 attention layers of 48",
            ),
            "262 144 → 1 M YaRN",
            "qwen-community-1.0",
            "IQ4_XS 93,7 Go · NVFP4 132,7 Go · FP8 185,5 Go · bf16 360,0 Go",
            "24,0 Kio (2·12·2·256·2)",
            "llama.cpp, Ollama, LocalAI, vLLM",
            (
                "Terminal-Bench 2.1 0,861 (indépendant)",
                "Terminal-Bench 2.1 0.861 (independent)",
            ),
            "0,861 de Terminal-Bench 2.1 mesuré par un tiers, pour six"
            " milliards de paramètres actifs et 87,3 Gio de poids en IQ4_XS"
            " sur une machine.",
            "0.861 on Terminal-Bench 2.1 measured by a third party, for six"
            " billion active parameters and 87.3 GiB of weights in IQ4_XS on"
            " one machine.",
            "Sa licence exige un accord séparé pour tout service commercial"
            " de modèle ou d'assistant IA, quel que soit le revenu, et son"
            " million est extrapolé depuis 262 144.",
            "Its licence requires a separate agreement for any commercial"
            " model or AI-assistant service, whatever the revenue, and its"
            " million is extrapolated from 262 144.",
            "Le cache bf16 porte le total à 111,3 Gio, trop serré une fois"
            " les activations et les graphes comptés : passer le cache en"
            " 8 bits, fp8 sous vLLM ou q8_0 sous llama.cpp.",
            "A bf16 cache brings the total to 111.3 GiB, too tight once"
            " activations and graphs are counted: switch the cache to 8 bits,"
            " fp8 under vLLM or q8_0 under llama.cpp.",
        ),
        _mod(
            "minimax-m2.7",
            "MiniMax-M2.7",
            "MiniMax",
            "228,7 G · act. 10 G (MoE)",
            (
                "MoE, GQA, 62 couches, FP8 natif",
                "MoE, GQA, 62 layers, native FP8",
            ),
            "204 800 (config)",
            "MiniMax M2.7 Non-Commercial License",
            "UD-IQ4_XS 108,4 Go · NVFP4 139,9 Go · FP8 230,1 Go",
            "248,0 Kio (2·62·8·128·2)",
            "vLLM, SGLang, llama.cpp",
            (
                "Terminal-Bench 2.1 0,487 (indépendant) · SWE-Pro 56,2 (auto-déclaré)",
                "Terminal-Bench 2.1 0.487 (independent) · SWE-Pro 56.2 (self-reported)",
            ),
            "Dix milliards de paramètres actifs seulement, donc un décodage"
            " rapide, et une version 4 bits de 108,4 Go qui tient sur une"
            " machine.",
            "Only ten billion active parameters, hence fast decoding, and a"
            " 4-bit build at 108.4 GB that fits on one machine.",
            "Licence non commerciale : tout usage commercial exige l'accord"
            " écrit de MiniMax, et les 14 Gio laissés par les poids"
            " n'achètent que 59 K jetons de contexte.",
            "A non-commercial licence: any commercial use needs MiniMax's"
            " written authorization, and the 14 GiB left by the weights buy"
            " only 59 K tokens of context.",
            "Le 0,802 de SWE-bench Verified qui circule sous son nom est le"
            " chiffre auto-déclaré de M2.5 ; sa fenêtre pleine coûte 48,4 Gio"
            " de cache en bf16, 24,2 en fp8.",
            "The 0.802 SWE-bench Verified quoted under its name is M2.5's"
            " self-reported figure; its full window costs 48.4 GiB of cache"
            " in bf16, 24.2 in fp8.",
        ),
        _mod(
            "deepseek-v4-flash-0731",
            "DeepSeek-V4-Flash-0731",
            "DeepSeek",
            "304,2 G · act. ~13 G (MoE)",
            (
                "MoE, 43 couches : 21 CSA ÷4, 20 HCA ÷128, 2 SWA, DSpark fusionné",
                "MoE, 43 layers: 21 CSA ÷4, 20 HCA ÷128, 2 SWA, fused DSpark",
            ),
            "65 536 → 1 M YaRN",
            "MIT",
            "FP4+FP8 166,9 Go · NVFP4 175,6 Go · IQ3_XXS 104,2 Go · IQ2_XXS 90,9 Go",
            "6,7 Kio ((21·512/4 + 20·512/128 + 21·128/4)·2)",
            "vLLM, SGLang, llama.cpp",
            (
                "Terminal-Bench 2.1 0,670 (indépendant) · 0,827 (auto-déclaré)",
                "Terminal-Bench 2.1 0.670 (independent) · 0.827 (self-reported)",
            ),
            "Le seul mesuré sur deux machines reliées de ce matériel, 52,87"
            " jet/s, et son cache compressé loge l'IQ3_XXS avec la fenêtre de"
            " 1 M entière sur une seule : 103,8 Gio.",
            "The only one measured across two linked machines of this"
            " hardware, 52.87 tok/s, and its compressed cache fits the"
            " IQ3_XXS with the full 1 M window on one machine: 103.8 GiB.",
            "Un million de jetons étiré par YaRN depuis une base entraînée à"
            " 64 K, un TTFT de 89,36 s mesuré à 131 K, et une qualité à 3 bits"
            " que personne n'a mesurée.",
            "A million tokens YaRN-stretched from a base trained at 64 K, a"
            " TTFT of 89.36 s measured at 131 K, and a 3-bit quality nobody"
            " has measured.",
            "Huit dépôts Flash coexistent chez DeepSeek, dont -Vision-Exp qui"
            " ajoute la vue pour le même encombrement : épingler l'identifiant"
            " de dépôt et la révision, pas le nom.",
            "Eight Flash repositories coexist at DeepSeek, including"
            " -Vision-Exp, which adds vision at the same footprint: pin the"
            " repository ID and the revision, not the name.",
        ),
        _mod(
            "glm-5.3-flash",
            "GLM-5.3-Flash",
            "Z.ai / Zhipu (zai-org)",
            "321,3 G · act. 18 G (MoE)",
            (
                "MoE multimodal, 45 couches : 11 MLA creuses (DSA) + 34 KDA",
                "multimodal MoE, 45 layers: 11 sparse MLA (DSA) + 34 KDA",
            ),
            "1 048 576",
            "MIT",
            "FP8 328,3 Go · NVFP4 204,4 Go · IQ3_XXS 120,4 Go · IQ2_XXS 101,8 Go",
            "11,0 Kio (MLA 11·512·2)",
            (
                "vLLM, SGLang, llama.cpp (fork Unsloth)",
                "vLLM, SGLang, llama.cpp (Unsloth fork)",
            ),
            (
                "Terminal-Bench 2.1 0,629 (indépendant) · 0,843 (auto-déclaré)",
                "Terminal-Bench 2.1 0.629 (independent) · 0.843 (self-reported)",
            ),
            "Deux fois le score indépendant de V4-Flash-0731 sur"
            " Terminal-Bench 4.0, 0,374 contre 0,187, et un million de jetons"
            " pour 11,0 Gio de cache, sous MIT et multimodal.",
            "Twice V4-Flash-0731's independent score on Terminal-Bench 4.0,"
            " 0.374 against 0.187, and a million tokens for 11.0 GiB of cache,"
            " under MIT and multimodal.",
            "Le classement s'inverse sur Terminal-Bench 2.1, 0,629 contre"
            " 0,670, et une machine seule ne l'a fait décoder qu'à 17,72 jet/s,"
            " en 2 bits.",
            "The ranking flips on Terminal-Bench 2.1, 0.629 against 0.670, and"
            " a single machine decoded it at only 17.72 tok/s, in 2 bits.",
            "L'IQ3_XXS laisse 2,9 Gio, environ 275 K jetons de cache bf16 ;"
            " seul l'IQ2_XXS loge le million sur une machine, et aucun banc ne"
            " rejoue ces niveaux.",
            "The IQ3_XXS leaves 2.9 GiB, about 275 K tokens of bf16 cache; only"
            " the IQ2_XXS fits the million on one machine, and no benchmark"
            " replays those levels.",
        ),
        _mod(
            "mistral-5-flash-preview",
            "Mistral 5 Flash (NemoChonk-Flash-422B-A24B-Preview)",
            "Mistral AI",
            "422,1 G · act. 24,1 G (MoE)",
            (
                "GDP + MoE, 12 couches d'attention creuse sur 92, MXFP4 natif",
                "GDP + MoE, 12 sparse attention layers of 92, native MXFP4",
            ),
            "1 048 576",
            "Mistral 5 Ecosystem Open-Weight License",
            "Q3_K_M 210,6 Go · MXFP4_MOE 233,5 Go · MXFP4+FP8 258,3 Go",
            "12,0 Kio (2·12·1·256·2)",
            (
                "fork Mistral de vLLM, llama.cpp (master seulement)",
                "Mistral's vLLM fork, llama.cpp (master only)",
            ),
            (
                "AA Coding Agent Index v2.1 43 (indépendant)",
                "AA Coding Agent Index v2.1 43 (independent)",
            ),
            "Un cache minuscule pour 422 G, 12 Gio pour un million de jetons,"
            " et un score de codage agentique confirmé par un tiers, 43 à"
            " l'AA Coding Agent Index v2.1, pour 24,1 G actifs.",
            "A tiny cache for 422 G, 12 GiB for a million tokens, and an"
            " agentic coding score confirmed by a third party, 43 on the AA"
            " Coding Agent Index v2.1, for 24.1 G active.",
            "Deux machines tout juste, et seulement par un GGUF"
            " communautaire : 233,5 Go en MXFP4_MOE contre 251 Go, quand"
            " l'officiel à 258,3 Go et le MXFP4 de ggml-org à 255,1 Go"
            " débordent.",
            "Two machines barely, and only through a community GGUF: 233.5 GB"
            " in MXFP4_MOE against 251 GB, while the official 258.3 GB and"
            " ggml-org's 255.1 GB MXFP4 overflow.",
            "Comme MiniMax-M3.1-Flash, il tient sur deux machines sans être"
            " recommandé : aucune mesure de débit publiée, et le projecteur"
            " d'image ajoute 3,4 Go ; préversion, épingler la révision.",
            "Like MiniMax-M3.1-Flash, it fits two machines and is not"
            " recommended: no published throughput measurement, and the image"
            " projector adds 3.4 GB; a preview, pin the revision.",
        ),
        _mod(
            "minimax-m3.1-flash",
            "MiniMax-M3.1-Flash",
            "MiniMax",
            "~428 G · act. ~23 G (MoE)",
            (
                "MoE multimodal, GQA + attention creuse, 60 couches, NVFP4 natif",
                "multimodal MoE, GQA + sparse attention, 60 layers, native NVFP4",
            ),
            "1 048 576",
            "minimax-community",
            "UD-IQ3_XXS 160,0 Go · UD-Q3_K_XL 194,0 Go · NVFP4 250,1 Go",
            "120,0 Kio (2·60·4·128·2) + 15,0 Kio (60·128·2, inf.)",
            "vLLM, SGLang, llama.cpp",
            (
                "Terminal-Bench 4.1 0,258 (indépendant) · TB 4.0 0,381 (auto-déclaré)",
                "Terminal-Bench 4.1 0.258 (independent) · TB 4.0 0.381 (self-reported)",
            ),
            "Ses experts sont entraînés en NVFP4 plutôt que quantifiés après"
            " coup : le checkpoint officiel pèse 250,1 Go, et il garde le"
            " million de jetons de M3.",
            "Its experts are trained in NVFP4 rather than quantized after the"
            " fact: the official checkpoint weighs 250.1 GB, and it keeps"
            " M3's million-token window.",
            "Ne tient pas sur une machine, son plus petit GGUF pesant"
            " 129,4 Go, et ses 23 G actifs devraient décoder environ deux"
            " fois moins vite que les 10 G de M2.7.",
            "It does not fit one machine, its smallest GGUF weighing"
            " 129.4 GB, and its 23 G active should decode about half as fast"
            " as M2.7's 10 G.",
            "Malgré « Flash », c'est M3 réentraîné en NVFP4 (QAT) à géométrie"
            " identique, et la fiche de M3 le désigne comme successeur ; sur"
            " deux machines, seul l'UD-IQ3_XXS laisse place au million en"
            " fp8.",
            'Despite "Flash", it is M3 retrained in NVFP4 (QAT) with identical'
            " geometry, and M3's card names it as successor; on two machines,"
            " only UD-IQ3_XXS leaves room for the million in fp8.",
        ),
        _mod(
            "glm-5.3",
            "GLM-5.3",
            "Z.ai / Zhipu (zai-org)",
            "744 G · act. 40 G (MoE)",
            (
                "MoE, MLA, 78 couches, 256 experts routés",
                "MoE, MLA, 78 layers, 256 routed experts",
            ),
            "1 048 576",
            "license:other « glm-5.3 »",
            "IQ1_S 216,7 Go · IQ3_XXS 281,7 Go · IQ4_XS 365,3 Go · FP8 755,6 Go",
            "87,8 Kio (MLA 78·576·2)",
            "vLLM, SGLang, llama.cpp, KTransformers",
            (
                "Terminal-Bench 2.1 0,715 (indépendant) · 0,882 (auto-déclaré)",
                "Terminal-Bench 2.1 0.715 (independent) · 0.882 (self-reported)",
            ),
            "Un tiers le mesure à 0,389 sur Terminal-Bench 4.0, devant"
            " V4-Flash-0731 à 0,187 et V4.1-Flash-1017 à 0,318, avec un cache"
            " MLA de 87,8 Kio par jeton.",
            "A third party measures it at 0.389 on Terminal-Bench 4.0, ahead"
            " of V4-Flash-0731 at 0.187 and V4.1-Flash-1017 at 0.318, with an"
            " MLA cache of 87.8 KiB per token.",
            "Ne tient pas : 365,3 Go en 4 bits contre 251 Go pour deux"
            " machines ; seuls l'IQ1_S à 216,7 Go et un 2 bits à 238,6 Go y"
            " passent, qualité non mesurée.",
            "It does not fit: 365.3 GB in 4 bits against 251 GB for two"
            " machines; only the IQ1_S at 216.7 GB and a 2-bit build at"
            " 238.6 GB pass, quality unmeasured.",
            "Sa licence ajoute au MIT une revue de sécurité de Z.ai pour tout"
            " service hébergé de plus de 10 G$ US de revenu annuel : épingler"
            " GLM-5.2, resté MIT, si la pureté compte.",
            "Its licence adds to the MIT a Z.ai security review for any hosted"
            " service above 10 billion US dollars of yearly revenue: pin"
            " GLM-5.2, still MIT, if purity matters.",
        ),
        _mod(
            "deepseek-v4.1-flash-1214",
            "DeepSeek-V4.1-Flash-1214",
            "DeepSeek",
            "763,2 G · act. 16 G (MoE)",
            (
                "MoE multimodal, encodeur 20 + décodeur 20 couches, CSA2, Engram",
                "multimodal MoE, 20 encoder + 20 decoder layers, CSA2, Engram",
            ),
            "65 536 → 1 M YaRN",
            "MIT",
            "IQ1_S 233,0 Go · IQ2_XXS 300,5 Go · FP4+FP8 510,3 Go",
            "0,87 Kio (890 o, FP4)",
            (
                "vLLM, SGLang, llama.cpp (Engram par --ple)",
                "vLLM, SGLang, llama.cpp (Engram via --ple)",
            ),
            (
                "Terminal-Bench 4.1 0,450 (indépendant) · 0,611 (auto-déclaré)",
                "Terminal-Bench 4.1 0.450 (independent) · 0.611 (self-reported)",
            ),
            "Le plus petit cache du catalogue, 890 octets par jeton, soit"
            " 0,87 Gio pour un million de jetons, sous MIT et nativement"
            " multimodal.",
            "The smallest cache in the catalogue, 890 bytes per token, so"
            " 0.87 GiB for a million tokens, under MIT and natively"
            " multimodal.",
            "Une machine ne le tient qu'en lisant l'Engram et des experts"
            " depuis le disque, à un débit que personne n'a publié ; deux"
            " machines tiennent l'IQ1_S à 233,0 Go.",
            "One machine holds it only by reading the Engram and some experts"
            " from disk, at a speed nobody has published; two machines hold"
            " the IQ1_S at 233.0 GB.",
            "Troisième version sous ce nom après celle de septembre et la"
            " -1017, de même configuration, et sa carte dit l'extension à 1 M"
            " entraînée : épingler le suffixe -1214, le nom nu désigne la"
            " première.",
            "Third build under this name after September's and the -1017,"
            " with the same configuration, and its card says the 1 M extension"
            " was trained: pin the -1214 suffix, the bare name designates the"
            " first.",
        ),
        _mod(
            "kimi-k2.7-code",
            "Kimi K2.7-Code",
            "Moonshot AI",
            "1 000 G · act. 32 G (MoE)",
            (
                "MoE, MLA, 61 couches, INT4 natif",
                "MoE, MLA, 61 layers, native INT4",
            ),
            "262 144",
            "Modified MIT",
            "595,2 Go (INT4) · UD-IQ1_M 303,9 Go",
            "68,6 Kio (MLA 61·576·2)",
            (
                "vLLM, SGLang, llama.cpp (classe datacentre)",
                "vLLM, SGLang, llama.cpp (datacentre class)",
            ),
            (
                "Terminal-Bench 2.1 0,670 (indépendant)",
                "Terminal-Bench 2.1 0.670 (independent)",
            ),
            "Spécialisé code, sous une licence quasi MIT sans contrainte"
            " d'usage interne, et son cache reste minuscule : 18,4 Go pour"
            " 256 K.",
            "Code-specialized, under a near-MIT licence with no internal-use"
            " constraint, and its cache stays tiny: 18.4 GB for 256 K of"
            " context.",
            "Ne tient pas : 595,2 Go en INT4 natif, et même le GGUF"
            " communautaire à 1 bit pèse 303,9 Go contre 251 Go pour deux"
            " machines.",
            "It does not fit: 595.2 GB in native INT4, and even the 1-bit"
            " community GGUF weighs 303.9 GB against 251 GB for two"
            " machines.",
            "La variante highspeed n'a aucun poids publié : les vitesses qui"
            " en viennent ne sont pas reproductibles en auto-hébergement.",
            "The highspeed variant has no published weights: the speeds"
            " quoted from it are not reproducible when self-hosting.",
        ),
        _mod(
            "mistral-large-4-1t-a52b",
            "Mistral-Large-4-1T-A52B",
            "Mistral AI",
            "~1 000 G · act. 49 G (MoE)",
            (
                "MoE multimodal, MLA + DSA, 72 couches dont 63 cachées, 128 experts",
                "multimodal MoE, MLA + DSA, 72 layers, 63 of them cached, 128 experts",
            ),
            "512 → 1 048 576 YaRN (config)",
            "Mistral Ecosystem Open-Weight License",
            "IQ1_S 233,0 Go · NVFP4 610,0 Go · Q4_K_M 634,8 Go",
            "70,9 Kio (MLA 63·576·2, inf.)",
            (
                "vLLM, SGLang, llama.cpp (classe datacentre)",
                "vLLM, SGLang, llama.cpp (datacentre class)",
            ),
            (
                "AA Coding Agent Index v2.0 48 (indépendant)",
                "AA Coding Agent Index v2.0 48 (independent)",
            ),
            "Mille milliards de paramètres pour un cache de 70,9 Kio par jeton"
            " seulement, latent et partagé entre couches, et 48 à l'AA Coding"
            " Agent Index v2.0, score indépendant.",
            "A trillion parameters for a cache of only 70.9 KiB per token,"
            " latent and shared across layers, and 48 on the AA Coding Agent"
            " Index v2.0, an independent score.",
            "Ne tient pas : 634,8 Go en Q4_K_M et 610,0 Go en NVFP4 contre"
            " 251 Go pour deux machines ; seul un build 1 bit de 233,0 Go y"
            " entrerait, sans aucun banc à ce niveau.",
            "It does not fit: 634.8 GB in Q4_K_M and 610.0 GB in NVFP4 against"
            " 251 GB for two machines; only a 233.0 GB 1-bit build would"
            " squeeze in, with no benchmark at that level.",
            "Son million vient d'un YaRN de facteur 2048 depuis 512, recette"
            " inhabituelle à ne pas lire comme du natif ; son cache est inféré"
            " de params.json, 63 couches stockées sur 72.",
            "Its million comes from a factor-2048 YaRN from 512, an unusual"
            " recipe not to be read as native; its cache is inferred from"
            " params.json, 63 stored layers out of 72.",
        ),
        _mod(
            "qwen3.8-2.4t-a95b",
            "Qwen3.8-2.4T-A95B",
            "Alibaba (Qwen)",
            "2 446 G · act. 95 G (MoE)",
            (
                "MoE hybride, 23 couches d'attention sur 92, 512 experts, texte seul",
                "hybrid MoE, 23 attention layers of 92, 512 experts, text only",
            ),
            "262 144 → 1,01 M",
            "qwen3.8-max",
            "UD-Q1_0 397,3 Go · UD-IQ4_XS 1 310,9 Go · FP8 2 496,1 Go",
            "92,0 Kio (2·23·4·256·2)",
            ("vLLM, SGLang (classe datacentre)", "vLLM, SGLang (datacentre class)"),
            (
                "Terminal-Bench 2.1 0,866 · SWE-bench Pro 67,7 (auto-déclaré)",
                "Terminal-Bench 2.1 0.866 · SWE-bench Pro 67.7 (self-reported)",
            ),
            "Le premier Qwen de classe Max à poids ouverts, 0,866 de"
            " Terminal-Bench auto-déclaré, et 92 Kio de cache par jeton"
            " seulement pour 2 446 milliards de paramètres.",
            "The first Max-class Qwen with open weights, 0.866 self-reported"
            " on Terminal-Bench, and only 92 KiB of cache per token for"
            " 2 446 billion parameters.",
            "Ne tient pas : 397,3 Go même en 1 bit contre 251 Go pour deux"
            " machines, et 1 310,9 Go en 4 bits, soit environ onze machines"
            " pour les poids seuls.",
            "It does not fit: 397.3 GB even in 1 bit against 251 GB for two"
            " machines, and 1 310.9 GB in 4 bits, about eleven machines for"
            " the weights alone.",
            "Le 0,888 qu'un tiers mesure est celui de l'API Qwen3.8 Max"
            " (0902), dérivée de ces poids, et la licence exige un accord"
            " séparé pour un service de modèle au-delà de 50 M$ de revenus"
            " annuels.",
            "The 0.888 a third party measures belongs to the Qwen3.8 Max"
            " (0902) API, derived from these weights, and the licence requires"
            " a separate agreement for a model service above US$50M of annual"
            " revenue.",
        ),
        _mod(
            "kimi-k3.1-pro",
            "Kimi K3.1 Pro",
            "Moonshot AI",
            "2 800 G · act. 104 G (MoE)",
            (
                "MoE multimodal, 24 couches DSA sur 93, le reste KDA",
                "multimodal MoE, 24 DSA layers of 93, the rest KDA",
            ),
            "1 048 576",
            "Kimi K3.1-Pro License (Modified MIT +)",
            "MXFP4 1 561,3 Go · NVFP4 1 605,1 Go · IQ1_S 592,7 Go",
            "27,0 Kio (MLA 24·576·2) + 3,1 Kio (24·132, inf.)",
            (
                "vLLM, SGLang, llama.cpp (classe datacentre)",
                "vLLM, SGLang, llama.cpp (datacentre class)",
            ),
            (
                "Terminal-Bench 4.1 0,641, rang 5 (indépendant)",
                "Terminal-Bench 4.1 0.641, rank 5 (independent)",
            ),
            "Cinquième au Terminal-Bench 4.1 indépendant, devant Opus 5.5, et"
            " un cache d'environ 30 Kio par jeton pour 2 800 milliards de"
            " paramètres.",
            "Fifth on the independent Terminal-Bench 4.1, ahead of Opus 5.5,"
            " with a cache of about 30 KiB per token for 2 800 billion"
            " parameters.",
            "Ne tient pas : 1 561,3 Go, treize machines pour les poids seuls,"
            " et 57 Go relus par jeton décodé donneraient 4,8 jet/s.",
            "It does not fit: 1 561.3 GB, thirteen machines for the weights"
            " alone, and 57 GB reread per decoded token would give"
            " 4.8 tok/s.",
            "Comme K3, qu'il remplace, il renvoie reasoning_content, à"
            " repasser tel quel avec les tool_calls : un agent qui ne repasse"
            " que content perd le fil sans erreur.",
            "Like K3, which it replaces, it returns reasoning_content, to be"
            " passed back verbatim with tool_calls: an agent returning only"
            " content loses the thread with no error.",
        ),
    )
}


# Les en-têtes de colonne, par langue. Ce sont les SEULS mots de la table
# générée qui se traduisent : le reste est du chiffre et du nom propre.
ENTETES = {
    "fr": {
        "nom": "Nom",
        "licence": "Licence",
        "port": "Port",
        "api": "API",
        "formats": "Formats",
        "plateformes": "Plateformes",
        "version_min": "Minimum Apertus",
        "editeur": "Éditeur",
        "parametres": "Paramètres",
        "contexte": "Contexte",
        "poids": "Poids",
        "kv_par_jeton": "Cache KV/jeton",
    },
    "en": {
        "nom": "Name",
        "licence": "Licence",
        "port": "Port",
        "api": "API",
        "formats": "Formats",
        "plateformes": "Platforms",
        "version_min": "Apertus minimum",
        "editeur": "Publisher",
        "parametres": "Parameters",
        "contexte": "Context",
        "poids": "Weights",
        "kv_par_jeton": "KV cache/token",
    },
}


def markdown(lignes, colonnes, langue: str) -> str:
    """Les mêmes données, en tableau Markdown.

    La documentation reprend CE rendu et ne le recopie pas : un tableau
    recopié à la main dérive de la table qui fait autorité, et c'est dans la
    documentation que la dérive se voit le moins — personne ne relit un
    tableau de chiffres pour vérifier qu'il dit encore vrai.
    """
    entetes = ENTETES[langue]
    lignes_texte = [
        "| " + " | ".join(entetes[c] for c in colonnes) + " |",
        "|" + "|".join(["---"] * len(colonnes)) + "|",
    ]
    for ligne in tableau(lignes, colonnes, langue):
        lignes_texte.append("| " + " | ".join(ligne) + " |")
    return "\n".join(lignes_texte)


def tableau(lignes, colonnes, langue: str = "fr") -> list[list[str]]:
    """Les lignes demandées réduites aux colonnes demandées, en texte, dans
    la typographie de `langue`.

    Rend une liste de listes plutôt qu'un tableau formaté : le menu et la
    documentation n'alignent pas de la même façon, et un seul d'eux impose son
    format à l'autre si la mise en forme se décide ici.
    """
    return [
        [typographie(str(getattr(ligne, colonne)), langue) for colonne in colonnes]
        for ligne in lignes
    ]


# Les unités des colonnes de chiffres et leur symbole anglais.
_UNITES_EN = {"Go": "GB", "Gio": "GiB", "Mio": "MiB", "Kio": "KiB", "o": "B"}


def typographie(valeur: str, langue: str) -> str:
    """`valeur`, tirée d'une colonne de chiffres, dans la typographie de
    `langue`.

    Les valeurs sont écrites en français — « 16,1 Go », « 128,0 Kio »,
    « 1,01 M ». L'anglais y lit un point décimal, ses propres unités et un
    deux-points sans espace devant ; les sigles, les formats et
    l'arithmétique ne changent pas. Une unité ne se remplace que comme mot
    entier : « Go » dans un nom propre resterait tel quel. Le français rend
    la valeur inchangée.
    """
    if langue != "en":
        return valeur
    texte = re.sub(r"(?<=\d),(?=\d)", ".", valeur)
    texte = re.sub(
        r"(?<![\w.-])(Go|Gio|Mio|Kio|o)(?![\w.-])",
        lambda unite: _UNITES_EN[unite.group(1)],
        texte,
    )
    return texte.replace(" : ", ": ")
