<!---------------------------->
<!-- multilingual suffix: en, fr -->
<!-- no suffix: en -->
<!---------------------------->

<!-- [en] -->
# Open LLMs — the survey, and when it expires

This guide describes the open-weight models that can be run on a machine you
own, and the engines that serve them. It is the long form of what
`TODO › Assistant › IA › Open models` shows on one screen.

Its tables are not typed here: they are **generated** from
`script/todo/assistant/panorama.py`, which is the authority. A table copied by
hand drifts away from the data it claims to render, and documentation is where
that drift is least visible — nobody re-reads a table of numbers to check that
it is still true.

<!-- [fr] -->
# LLM ouverts — le relevé, et sa date de péremption

Ce guide décrit les modèles à poids ouverts qu'on peut faire tourner sur une
machine qui vous appartient, et les moteurs qui les servent. C'est la version
longue de ce que `TODO › Assistant › IA › Modèles ouverts` montre en un
écran.

Ses tableaux ne sont pas tapés ici : ils sont **générés** depuis
`script/todo/assistant/panorama.py`, qui fait autorité. Un tableau recopié à la
main dérive de la donnée qu'il prétend rendre, et c'est dans la documentation
que la dérive se voit le moins — personne ne relit un tableau de chiffres pour
vérifier qu'il dit encore vrai.

<!-- [en] -->
## 1. What this is, and when it expires

**This survey was taken on 2026-12-18.** That date is `DATE_RELEVE` in the
module, and it is the first thing to read, before any number below it.

A catalogue of models rots in weeks, not in years. The proof is in the survey
itself: `DeepSeek-V4.1-Flash-1214`, the build this guide lists, was published
**four days before** the survey was taken, and it is the third build to carry
that name in three months. Four days earlier, this guide would have listed a
different build under the same name, with different scores.

That is why the menu **shows the survey's age instead of hiding it**. The entry
carries the number of days, then a verdict:

| Age of the survey | What the menu says |
|---|---|
| 0 to 45 days | ✅ survey is fresh |
| 46 to 120 days | ⚠️ survey should be re-read |
| past 120 days | ⛔ survey is stale — check before trusting it |

The two thresholds are `AGE_TIEDE` and `AGE_FROID`, and they are short on
purpose: six weeks sometimes separate two generations of the same model.

**If you are reading this past those thresholds, trust the upstream sources
over these tables.** The publisher's own repository — its `config.json`, its
file sizes, its licence file — is the thing that is still true. A model card
says what a model is today; this guide says what it was on the day it was
surveyed. Where the two disagree, the guide is the one that is wrong.

Two more warnings belong here rather than further down.

**No official RAM or VRAM figure is published for any of these models**,
neither by the model cards nor by the project sites. Every hardware value in
this guide is *derived*: from verified file sizes, from the models' own
declared dimensions, and from a "quantization size plus one to two gigabytes of
margin" rule stated by a community quantizer. They are estimates, never vendor
specifications, and this guide says so each time it matters.

**The search-engine layer of the web is actively misleading on this subject.**
One widely-reproduced round-up consulted during the survey gives one model a 1 M
context where its own configuration says 262 144, invents a model that does not
exist, and quotes a 4-bit size off by a hundred gigabytes. Treat that kind of
overview as a lead to verify, never as data.

<!-- [fr] -->
## 1. Ce que c'est, et quand ça périme

**Ce relevé a été fait le 18 décembre 2026** (`2026-12-18`)**.** Cette date est
`DATE_RELEVE` dans le module, et c'est la première chose à lire, avant tout
chiffre placé en dessous.

Un catalogue de modèles périme en semaines, pas en années. La preuve est dans
le relevé lui-même : `DeepSeek-V4.1-Flash-1214`, la version que liste ce guide,
a été publiée **quatre jours avant** le relevé, et c'est la troisième version à
porter ce nom en trois mois. Quatre jours plus tôt, ce guide aurait listé sous
le même nom une autre version, avec d'autres scores.

C'est pourquoi le menu **affiche l'âge du relevé au lieu de le taire**.
L'entrée porte le nombre de jours, puis un verdict :

| Âge du relevé | Ce que dit le menu |
|---|---|
| 0 à 45 jours | ✅ relevé frais |
| 46 à 120 jours | ⚠️ relevé à relire |
| au-delà de 120 jours | ⛔ relevé périmé — vérifier avant de s'y fier |

Les deux seuils sont `AGE_TIEDE` et `AGE_FROID`, et ils sont courts exprès :
entre deux générations d'un même modèle il se passe parfois six semaines.

**Si vous lisez ceci au-delà de ces seuils, croyez les sources d'origine
plutôt que ces tableaux.** Le dépôt de l'éditeur — son `config.json`, la taille
de ses fichiers, son fichier de licence — est ce qui reste vrai. Une carte de
modèle dit ce qu'un modèle est aujourd'hui ; ce guide dit ce qu'il était le
jour du relevé. Quand les deux divergent, c'est le guide qui a tort.

Deux avertissements de plus tiennent ici plutôt que plus bas.

**Aucun chiffre officiel de RAM ni de VRAM n'est publié pour aucun de ces
modèles**, ni par les cartes de modèles, ni par les sites des projets. Toute
valeur matérielle de ce guide est *dérivée* : de tailles de fichiers vérifiées,
des dimensions que les modèles déclarent eux-mêmes, et d'une règle « taille de
la quantification plus une à deux marges de gigaoctet » énoncée par un
quantificateur communautaire. Ce sont des estimations, jamais des
spécifications d'éditeur, et ce guide le redit chaque fois que ça compte.

**La couche d'optimisation pour moteurs de recherche est activement trompeuse
sur ce sujet.** Un tour d'horizon très repris, consulté pendant le relevé, donne
à un modèle un contexte d'un million là où sa propre configuration dit 262 144,
invente un modèle qui n'existe pas, et cite une taille en 4 bits fausse de cent
gigaoctets. Traitez ce genre de synthèse comme une piste à vérifier, jamais
comme une donnée.

<!-- [en] -->
## 2. How to read the tables

Three ideas make the rest of this guide usable. Each of them is arithmetic, and
each of them contradicts something that people say about models.

### 2.1 The KV cache, and why it is the most useful column

Serving a model costs the weights **plus** a cache that grows with the
conversation. Nobody advertises it, and past a certain context length it is
larger than the model itself.

For a model with ordinary grouped-query attention, the cache costs, per token:

```text
2 (K and V)
  × the number of FULL-ATTENTION layers
  × kv_heads
  × head_dim
  × 2 bytes (fp16 or bf16)
```

Two traps live in that formula.

**Only full-attention layers count.** A hybrid model whose other layers are
linear-attention or state-space layers caches nothing in them. Multiplying by
the total layer count is the single most common way of being wrong here — for
one model in the table it would inflate the figure by a factor of eleven.

**A latent-attention (MLA) model does not have the factor of two.** Its cache
is one compressed latent vector per layer, plus the rotary dimensions, so:

```text
layers × (kv_lora_rank + qk_rope_head_dim) × 2 bytes
```

Applying the ordinary formula to an MLA model is wrong twice over: it doubles
the latent and it ignores the RoPE dimensions that must also be cached.

**A cache compressed along the sequence escapes both formulas.** One family
keeps one latent entry of 512 dimensions per four tokens in 21 of its layers,
one per 128 tokens in 20 others, plus a 128-dimension indexer entry per four
tokens; its first two layers keep only a sliding window of 128 tokens, a fixed
cost. Its cache is therefore (21 × 512 / 4 + 20 × 512 / 128 + 21 × 128 / 4) × 2
= 6 880 bytes, **6.7 KiB per token**, where reading it as ordinary latent
attention gives 48.4 — seven times too much. The same formula applied to the
family's larger sibling gives 9.62 GiB at a million tokens, the figure the vLLM
project publishes for it. The next generation of that family states 890 bytes
per token, with its main cache in FP4.

What that buys you, concretely: Apertus-8B costs 2 × 32 × 8 × 128 × 2 =
131 072 bytes, exactly **128 KiB per token**, so its native 65 536-token window
is **8 GiB of cache on top of the weights**. One latent-attention MoE in the
table costs 78 × 576 × 2 bytes, 87.8 KiB per token; a dense model with 88
layers costs **352 KiB per token**, four times as much, and its own
262 144-token window is 88 GiB of cache, more than its 4-bit weights.

The second trap is worth one figure. A 119 G mixture-of-experts in the table
has thirty-two attention heads. Counted with the ordinary formula it would cost
576 KiB per token, while its latent cache is 36 × (256 + 64) × 2 bytes =
**22.5 KiB**, more than twenty-five times less. An engine that stores the
values separately, as llama.cpp can, raises it to 40.5 KiB, still fourteen times
less.

**At a million tokens the cache can outgrow the weights.** The clearest case in
the table is a 4.7-billion-parameter model: 8.7 GiB of weights against 30.8 GiB
of cache at its 1 010 000 tokens. The cache is three and a half times the model.

### 2.2 Active parameters, not total, decide decode speed

Decoding one token means reading the parameters it activates out of memory.
The ceiling is therefore an arithmetic one:

```text
tokens per second ≤ memory bandwidth ÷ bytes read per token
```

On a machine with 273 GB/s of memory bandwidth, a **dense** 70-billion model
quantized to 4 bits reads about 40 GB per token, which caps it at 6.8 tokens
per second, and 4 to 5 in practice. A **sparse** mixture-of-experts of 229 G
total with only 10 G active reads a small fraction of itself, and its ceiling
is around 58 tokens per second — an order of magnitude apart, with the sparse
model being the *bigger* one on disk.

So: **filter on active parameters, never on the total, and never on "it
fits"**. The table's `Parameters` column gives both whenever they differ, and
the active figure is the one that predicts latency.

The ceilings in this guide are theoretical. One measurement anchors them: a
120-billion MoE with 5.1 G active was measured at **60.57 tokens per second**
decoding and 1 956 tokens per second in prefill, which is **61 % of its own
theoretical ceiling** of 99.4. Every throughput estimate here is the ceiling
scaled into that band, and is therefore derived — not a published figure.

### 2.3 Context length is not a function of model size

This is the idea that surprises people, and the table makes it visible.

A **4.7 G dense model** documents 1 010 000 tokens. A **70 G dense model** stops
at 65 536. The small one wins because only **8 of its 32 layers** are
full-attention, so its cache grows four times more slowly; the large one pays
all 80 of its layers on every token. Another model in the table keeps only
**6 attention layers out of 52** and pays 6 KiB per token, 6.0 GiB for its
1 048 576 tokens.

What actually sets a context length is (a) the positional encoding — the RoPE
base, YaRN or NTK interpolation, layers without positional encoding at all —
and (b) the attention layout, which decides whether the cache grows with the
tokens. Neither of them reads the parameter count.

### 2.4 The convention of the context column

The `Context` column carries no words, in either language, because the table is
generated once for both. A context described as "native" or "recommended"
would print in French to an English reader. The convention is therefore
made of symbols:

| What is printed | What it means |
|---|---|
| `65 536` | the native length, bare |
| `262 144 → 1,01 M YaRN` | native, then what an extrapolation reaches |
| `262 144 → 1,01 M` | native, then an extension whose method the card does not name |
| `1 048 576 (config) ⚑ 256 K` | the flag marks what the publisher actually recommends |
| `204 800 (config)` | only the configuration file asserts it |

The distinction is not cosmetic, and two facts justify it.

**An extrapolated context degrades well before its limit.** An independent
long-context benchmark evaluating 26 models across eight spans from 8 K to 1 M
measures a mean relative decline of **24.3 %** between the 8K-128K span and the
8K-1M span. The best model loses 8.5 %, the worst 60.5 %, and seven models out
of 26 change rank when the span widens — with confidence intervals of 1 to 2
points against gaps of 5 to 16, that is not noise.

**A configuration and a card can disagree, and the column says which one it
reads.** On one model family, the configuration files set 262 144 tokens while
the card announces up to a million, and explains the lower default by the
memory a longer window needs; its successor ships one build of the same model
with a configuration at 1 048 576 and another at 262 144. When a `(config)`
marker appears in the column, this is the class of situation it warns about:
read the card as well before sizing a machine.

One last consequence, worth stating plainly: **a million tokens is a capacity,
not a working window**. The same benchmark shows that dropping its entire 1 M
span saves 54.5 % of the token budget while preserving a Spearman correlation
of 0.997 against the full ranking. Secondary sources put the useful production
window between 200 and 400 K, and effective capacity is commonly cited at 60 to
70 % of the announced window.

<!-- [fr] -->
## 2. Comment lire les tableaux

Trois idées rendent utilisable tout le reste de ce guide. Chacune est de
l'arithmétique, et chacune contredit quelque chose qui se dit couramment sur
les modèles.

### 2.1 Le cache clé-valeur, et pourquoi c'est la colonne la plus utile

Servir un modèle coûte les poids **plus** un cache qui croît avec la
conversation. Personne ne l'annonce, et au-delà d'une certaine longueur de
contexte il est plus gros que le modèle lui-même.

Pour un modèle à attention groupée ordinaire, le cache coûte, par jeton :

```text
2 (K et V)
  × le nombre de couches à ATTENTION PLEINE
  × kv_heads
  × head_dim
  × 2 octets (fp16 ou bf16)
```

Deux pièges vivent dans cette formule.

**Seules les couches à attention pleine comptent.** Un modèle hybride dont les
autres couches sont à attention linéaire ou à espace d'états n'y cache rien.
Multiplier par le nombre total de couches est la façon la plus répandue de se
tromper ici — pour un modèle du tableau, cela gonflerait le chiffre d'un
facteur onze.

**Un modèle à attention latente (MLA) n'a pas le facteur deux.** Son cache est
un seul vecteur latent compressé par couche, plus les dimensions rotatives,
donc :

```text
couches × (kv_lora_rank + qk_rope_head_dim) × 2 octets
```

Appliquer la formule ordinaire à un modèle MLA se trompe deux fois : elle
double le latent et elle ignore les dimensions RoPE qu'il faut aussi cacher.

**Un cache compressé dans le sens de la séquence échappe aux deux formules.**
Une famille ne garde qu'une entrée latente de 512 dimensions pour quatre jetons
dans 21 de ses couches, une pour 128 jetons dans 20 autres, plus une entrée
d'indexeur de 128 dimensions pour quatre jetons ; ses deux premières couches ne
gardent qu'une fenêtre glissante de 128 jetons, un coût fixe. Son cache vaut
donc (21 × 512 / 4 + 20 × 512 / 128 + 21 × 128 / 4) × 2 = 6 880 octets, **6,7
Kio par jeton**, là où une lecture en attention latente ordinaire donne 48,4 —
sept fois trop. La même formule appliquée au grand frère de cette famille donne
9,62 Gio à un million de jetons, le chiffre que publie le projet vLLM pour lui.
La génération suivante de cette famille annonce 890 octets par jeton, avec son
cache principal en FP4.

Ce que cela donne, concrètement : Apertus-8B coûte 2 × 32 × 8 × 128 × 2 = 131
072 octets, exactement **128 Kio par jeton**, donc sa fenêtre native de 65 536
jetons vaut **8 Gio de cache par-dessus les poids**. Un MoE à attention latente
du tableau coûte 78 × 576 × 2 octets, 87,8 Kio par jeton ; un modèle dense de
88 couches coûte **352 Kio par jeton**, quatre fois plus, et sa propre fenêtre
de 262 144 jetons vaut 88 Gio de cache, plus que ses poids en 4 bits.

Le second piège mérite un chiffre. Un mélange d'experts de 119 G du tableau a
trente-deux têtes d'attention. Compté avec la formule ordinaire, il coûterait
576 Kio par jeton, alors que son cache latent vaut 36 × (256 + 64) × 2 octets =
**22,5 Kio**, plus de vingt-cinq fois moins. Un moteur qui stocke les valeurs à
part, comme peut le faire llama.cpp, le porte à 40,5 Kio, encore quatorze fois
moins.

**À un million de jetons, le cache peut dépasser les poids.** Le cas le plus net
du tableau est un modèle de 4,7 milliards de paramètres : 8,7 Gio de poids
contre 30,8 Gio de cache à ses 1 010 000 jetons. Le cache vaut trois fois et
demie le modèle.

### 2.2 Ce sont les paramètres ACTIFS, pas le total, qui décident du débit

Décoder un jeton, c'est lire en mémoire les paramètres qu'il active. Le
plafond est donc arithmétique :

```text
jetons par seconde ≤ bande passante mémoire ÷ octets lus par jeton
```

Sur une machine à 273 Go/s de bande passante, un modèle **dense** de soixante-
dix milliards quantifié en 4 bits lit environ 40 Go par jeton, ce qui le
plafonne à 6,8 jetons par seconde, et 4 à 5 en pratique. Un **mélange
d'experts** de 229 G au total dont seulement 10 G actifs ne lit qu'une fraction
de lui-même, et son plafond avoisine 58 jetons par seconde — un ordre de
grandeur d'écart, et c'est le modèle creux qui est le *plus gros* sur disque.

Donc : **filtrer sur les paramètres actifs, jamais sur le total, et jamais sur
« ça rentre »**. La colonne `Paramètres` du tableau donne les deux dès qu'ils
diffèrent, et c'est le chiffre actif qui prédit la latence.

Les plafonds de ce guide sont théoriques. Une mesure les ancre : un MoE de cent
vingt milliards à 5,1 G actifs a été mesuré à **60,57 jetons par seconde** en
décodage et 1 956 jetons par seconde en préremplissage, soit **61 % de son
propre plafond théorique** de 99,4. Toute estimation de débit ici est le
plafond ramené dans cette bande, et elle est donc dérivée — pas un chiffre
publié.

### 2.3 La longueur de contexte n'est pas une fonction de la taille

C'est l'idée qui surprend, et le tableau la rend visible.

Un modèle **dense de 4,7 G** documente 1 010 000 jetons. Un modèle **dense de
70 G** s'arrête à 65 536. Le petit gagne parce que seules **8 de ses 32
couches** sont à attention pleine, donc son cache croît quatre fois moins
vite ; le gros paie ses 80 couches à chaque jeton. Un autre modèle du tableau
ne garde que **6 couches d'attention sur 52** et paie 6 Kio par jeton, 6,0 Gio
pour ses 1 048 576 jetons.

Ce qui fixe réellement une longueur de contexte, c'est (a) l'encodage
positionnel — la base RoPE, l'interpolation YaRN ou NTK, les couches sans
encodage positionnel du tout — et (b) la disposition de l'attention, qui décide
si le cache croît avec les jetons. Ni l'un ni l'autre ne lit le nombre de
paramètres.

### 2.4 La convention de la colonne « Contexte »

La colonne `Contexte` ne porte aucun mot, dans aucune des deux langues, parce
que le tableau est généré une fois pour les deux. Un contexte décrit comme
« natif » ou « conseillé » s'afficherait en français au lecteur anglophone. La
convention est donc faite de symboles :

| Ce qui est imprimé | Ce que ça veut dire |
|---|---|
| `65 536` | le natif, nu |
| `262 144 → 1,01 M YaRN` | natif, puis ce qu'une extrapolation atteint |
| `262 144 → 1,01 M` | natif, puis une extension dont la carte ne nomme pas la méthode |
| `1 048 576 (config) ⚑ 256 K` | le drapeau marque ce que l'éditeur conseille vraiment |
| `204 800 (config)` | seul le fichier de configuration l'affirme |

La distinction n'est pas cosmétique, et deux faits la justifient.

**Un contexte extrapolé se dégrade bien avant sa limite.** Un banc d'essai
indépendant de contexte long, qui évalue 26 modèles sur huit tranches de 8 K à
1 M, mesure une décroissance relative moyenne de **24,3 %** entre la portée
8K-128K et la portée 8K-1M. Le meilleur modèle perd 8,5 %, le pire 60,5 %, et
sept modèles sur 26 changent de rang quand la portée s'étend — avec des
intervalles de confiance de 1 à 2 points contre des écarts de 5 à 16, ce n'est
pas du bruit.

**Une configuration et une carte peuvent se contredire, et la colonne dit
laquelle elle lit.** Sur une famille de modèles, les fichiers de configuration
fixent 262 144 jetons quand la carte en annonce jusqu'à un million, en
expliquant ce défaut plus bas par la mémoire qu'exige une fenêtre plus longue ;
son successeur livre une version du même modèle avec une configuration à 1 048
576 et une autre à 262 144. Quand un marqueur `(config)` apparaît dans la
colonne, c'est de cette classe de situation qu'il prévient : lire aussi la
carte avant de dimensionner une machine.

Une dernière conséquence, à dire franchement : **un million de jetons est une
capacité, pas une fenêtre de travail**. Le même banc d'essai montre que
supprimer entièrement sa tranche de 1 M économise 54,5 % du budget de jetons
tout en conservant un rho de Spearman de 0,997 contre le classement complet.
Des sources secondaires situent la fenêtre utile en production entre 200 et
400 K, et la capacité effective est couramment citée à 60-70 % de la fenêtre
annoncée.

<!-- [en] -->
## 3. The engines

An engine is the program that loads the weights and serves them over an HTTP
API. Seven are described here, from the easiest to install to the most
specialised.

<!-- PANORAMA:moteurs:en -->
| Name | Licence | Port | API | Formats | Platforms | Apertus minimum |
|---|---|---|---|---|---|---|
| Ollama | MIT | 11434 | /v1 + /api | GGUF + safetensors (MLX) | Linux, macOS, Windows | 0.12.6 |
| llama.cpp | MIT | 8080 | /v1 + /health | GGUF, NVFP4, MXFP4 | CPU, CUDA, Vulkan, Metal, SYCL, ROCm, OpenVINO | b6671 |
| llamafile | Apache-2.0 | 8080 | /v1 + /health | GGUF | Linux, macOS, Windows; CUDA, Metal, ROCm, Vulkan | 0.10.0 |
| mlx-lm (MLX) | MIT | 8080 | /v1 + /health | safetensors MLX INT2-INT8, MXFP4, NVFP4, MXFP8 | Apple Silicon | 0.27.1 |
| LocalAI | MIT | 8080 | /v1 + /api + /readyz | GGUF + safetensors (via backends) | Linux x86_64 + ARM64, macOS ARM64, Windows x86_64 | 3.6.0 |
| vLLM | Apache-2.0 | 8000 | /v1 + /health + /version | safetensors bf16, FP8, NVFP4, int4 | Linux + CUDA (x86_64, ARM64), ROCm; CPU avx512, ARM, Apple | 0.10.2 |
| SGLang | Apache-2.0 | 30000 | /v1 + /health | safetensors bf16, FP8, int4, GGUF | Linux + CUDA (x86_64, ARM64), ROCm; CPU | 0.5.3 |
<!-- /PANORAMA:moteurs:en -->

**The `Formats` column is the decisive one.** It says which weight
repositories are usable at all, and it rules out a model far more often than
available memory does. An engine that eats only GGUF cannot load the official
safetensors; an engine that eats only safetensors cannot load a community GGUF.

### Why there is a minimum version at all: the xIELU activation

Apertus does not use the activation function everything else uses. It uses
**xIELU**, and that single fact dates support for it in every engine. An engine
released before xIELU landed in its sources does not become slow or approximate
on Apertus — it **cannot** run it. It either refuses the file with
`unknown model architecture: apertus`, or loads it and emits noise.

Below the minimum, **the download succeeds and only inference fails**. Check
the version before spending five gigabytes of traffic, not after.

The `Apertus minimum` column applies to the Apertus family only. For any other
model in section 4, the floor is whatever version added that architecture, and
the survey does not record it.

That minimum is for the v1 architecture. **Apertus v1.5 has later floors, for
text only**: llama.cpp from build `b12898`, which converts it under the same
`apertus` architecture name, and the main branch of mlx-lm, in no tag yet. vLLM
and SGLang have no v1.5 model upstream, and the publisher's card points to a
fork image of vLLM instead. No upstream engine serves its image and audio.

Three minimums in the table — Ollama's, LocalAI's and llamafile's — are
**derived from sources, not tested**: Ollama's from a diff of its tags, the two
others from the llama.cpp commit each release pins. None was confirmed by
running Apertus on that version.

### Ollama

Installs from the distribution package where one exists, and from the official
binary otherwise; there is no source package in the two largest Debian-family
distributions, so it is an archive or a third-party repository there. It
registers its own service. Its Linux archives cover x86_64 and ARM64, with a
JetPack 6 build; JetPack 5 is no longer published.

**GGUF, and safetensors through its MLX engine.** GGUF includes MXFP4 and
NVFP4. Its GGUF engine is now upstream `llama-server` itself: Ollama's own
runner and its vendored copy of the library were removed. Since 0.19, a second
engine built on MLX runs safetensors, NVFP4 included, on Apple Silicon.
Archives of that engine are also published for Linux and Windows on x86_64, but
the install script never fetches them, and none exists for Linux on ARM64.

**Minimum 0.12.6**, of 15 October 2025, and that number was established **by a
source diff, not by release notes**: the 0.12.5 tag contains no occurrence of
"apertus" or "xielu", 0.12.6 contains two and three, and it is the vendored
llama.cpp refresh that brings the activation. No release note between 0.12.3
and 0.34.0 mentions Apertus at all — searching the changelog tells you nothing.

*Strengths.* The shortest path: one command, and the
`hf.co/<repository>:<quant>` bridge opens every community GGUF with no catalogue
to maintain. It is also the engine in this list that **announces the most about
itself** — `POST /api/show` reports tools, vision and context length, where vLLM
gives only the context length — and the only one that exposes downloading over
HTTP (`POST /api/pull`), so it can be driven without a shell.

*Weaknesses and traps.* **`ollama pull apertus` returns 404.** Apertus is not
in the official library; the request to add it has been open since 2 September
2025, and the two pull requests beside it — the architecture, and Apertus 1.5
support — are still open, the second as a draft. Apertus's own guide points at a
community repository and warns, in as many words, that the team cannot support
community builds directly — and that repository's chat template is announced as
"intentionally basic", so it is not at parity with the official Jinja template
for tools and multilingual work. There is **no sharing of a model between
machines**: the two upstream issues are still open, and third-party wrappers
replicate whole models only. One last trap: its GGUF blobs for MoE models pack
experts in groups of four, and its own `llama-server` carries a compatibility
patch to read those Ollama-specific files. A stock llama.cpp, without that
patch, is the case to avoid when the two engines share one store. A dense
model such as Apertus is not affected.

**Apertus v1.5 is still out of reach by name.** Since 0.40.21, of 4 December
2026, the `llama-server` it ships is build `b12973`, past the build that added
v1.5 text support: loading an upstream-converted v1.5 text GGUF is therefore
plausible, but unverified. The parser and renderer pull request for v1.5 is a
draft that states it does not make the model runnable yet, so there is no v1.5
chat template on this side.

### llama.cpp

Installs from its upstream script — 235 lines of POSIX shell — which puts the
binary under your own account and a copy in `~/.local/bin`, **without root**,
provided that directory is on your `PATH`. The script downloads from a bucket
on the model hub and, on Linux, probes CUDA, then ROCm, then Vulkan, then the
CPU build, ARM64 included; on FreeBSD it installs the CPU build. Packages exist
in one rolling distribution and in the development and recent releases of the
Debian family.

**GGUF only**, but that now covers `NVFP4` and `MXFP4` alongside `Q2_K`…`Q8_0`
and `BF16`. No FP8 or NVFP4 safetensors.

**Minimum build `b6671`**, of 2 October 2025: `b6670`, from the same day, does
not have it, and the publishing team recommends `b6686` or newer. Below it the
message is `error loading model architecture: unknown model architecture:
apertus`.

**Apertus v1.5 needs build `b12898`**, of 1 December 2026, and for text only:
`b12897` does not have it. Image and audio are not upstream; that pull request
is open. The upstream converter keeps the full 266 752-entry input vocabulary
and records the 131 072-entry output vocabulary separately in the GGUF, under
the same `apertus` architecture name.

*Strengths.* It installs without administrative rights, as llamafile does, and
**a prebuilt CUDA binary for Linux on ARM64 exists**: every build since
`b10969`, of 14 September 2026, ships an Ubuntu CUDA 13.x archive for ARM64 with
its CUDA runtime archive beside it. The binary is unified — `llama serve`,
`llama cli`, `llama bench` — and `--jinja` is now on by default, so the chat
template embedded in the GGUF applies by itself, which is exactly the trap
Apertus sets. It is also the safest 4-bit path for a 70 G model: one `Q4_K_M`
file of 43.7 GB, where `Q6_K` at 57.9 GB arrives in pieces to reassemble.

*Weaknesses and traps.* **A distribution package is frequently older than the
minimum** — one release of a widely used distribution still ships `b5882`, which
predates Apertus support, and the failure arrives *after* five gigabytes have
been downloaded; another distribution's stable release has no package at all.
**xIELU is not on every backend from the minimum build**: CPU and CUDA got it on
2 October 2025, but WebGPU on 5 December 2025, Vulkan on 21 December 2025, Metal
on 14 April 2026, the Intel path on 15 July 2026 and OpenCL at `b12649`, on 23
November 2026 — an Intel or OpenCL target therefore needs far more than `b6671`;
check the build, not the calendar. Its **back-to-back networking is plain TCP,
with no RDMA, and gets slower as machines are added**: 20.4, then 17.2, then
15.2 tokens per second at one, two and four nodes on a large model. And **the
converter moved**: since `b12898` both Apertus model classes, v1 and v1.5, live
in `conversion/apertus.py`, no longer in `conversion/llama.py` and still less in
`convert_hf_to_gguf.py`, which has become a shell — a grep in the wrong file
concludes wrongly that the model is unsupported.

On recent NVIDIA silicon, building with `-DGGML_NATIVE=ON` and a `native` CUDA
architecture fails, and the project's own build file says so; pass the
architecture explicitly with a CUDA 13.x compiler. Its prebuilt builds also
cover OpenVINO, s390x with zDNN, Snapdragon Hexagon and OpenCL on Adreno. Two
version series coexist upstream — the `bNNNNN` builds and a semantic version —
and each semantic release carries a `nightly-tag.txt` naming its build:
`v1.0.0` is `b12359`, `v1.1.0` is `b12774`, `v1.1.1` is `b12977` and `v1.2.0`
is `b13368`. Apertus v1.5 text is therefore in `v1.1.1` and later, but not in
`v1.1.0`. **The hosting platform's "latest release" is not a build**: the
`bNNNNN` builds are flagged as pre-releases, so "latest" points to a semantic
release whose only asset is that text file. The upstream install script is not
affected.

### llamafile

A single executable, downloaded and run under your own account: no Python, no
CUDA toolkit, no administrative rights. A `.llamafile` can carry its GGUF
inside it, or the bare binary takes an external one with `-m`. Apache 2.0, with
its changes to llama.cpp and whisper.cpp under MIT.

**GGUF only**, through the llama.cpp it embeds.

**Minimum 0.10.0**, of 19 March 2026, and that number is **derived, not
tested**: the 0.10.0 notes name two llama.cpp commits, and both contain the
`apertus` architecture and xIELU on CPU and CUDA. The 0.9 line, of 2025,
predates Apertus. On Metal the activation reached llama.cpp on 14 April 2026,
after the commit 0.10.1 bundles: on a Mac, take a later release. With an older
one, that operation may fall back to the processor; this is not tested.

*Strengths.* Nothing to install. It speaks the OpenAI `/v1` routes and the
Anthropic `/v1/messages`, and answers `GET /health` (alias `/v1/health`),
`/props` and, with `--metrics`, `/metrics`. It runs on Linux, macOS, Windows 10
or later on x86_64, and FreeBSD, NetBSD and OpenBSD; x86_64 needs AVX, ARM64
needs ARMv8. The GPU paths are CUDA, Metal, ROCm with its runtime installed
separately, and Vulkan; there is no SYCL path.

*Weaknesses and traps.* **Model support is frozen per release**: a new
architecture in llama.cpp does nothing for it until a llamafile release bundles
it. Read the bundled commit in the release notes, not in the README badge,
which can lag a release. **Windows runs only executables under 4 GB**, so a
large model needs the bare binary plus an external GGUF. The bundled CUDA
library needs compute capability 7.5 or newer and leaves out the IQ
quantization kernels, whose layers then run on the processor. Linux on ARM64
with CUDA is not documented, and the 0.10 series is best-effort on AMD and on
Windows.

### mlx-lm (MLX)

Installs with `pip install mlx-lm`, or from a pinned git commit.

**MLX-quantized safetensors only** — affine INT2 to INT8, and the MXFP4, NVFP4
and MXFP8 modes — produced by `mlx_lm.convert`. This matters for Apertus more
than anywhere else: the publisher officially ships MLX INT3/INT4/INT6 for the
whole Mini family, at 2.2 / 2.6 / 3.4 GB for the 4 B, 1.0 / 1.1 / 1.3 GB for the
1.5 B and 0.3 / 0.3 / 0.4 GB for the 0.5 B.

**Minimum mlx-lm 0.27.1**, of 4 September 2025 — Apertus ran here *one day
after* its public release, because xIELU was already in the model file.

**Apertus v1.5 text is only on the main branch**: its support was merged on 15
December 2026, in a new model package that discards the vision and audio
weights, and no tag carries it — the last published release, 0.32.2, dates from
16 October 2026. Install from git and pin a commit.

*Strengths.* It is Apple's own framework, the one Ollama's second engine is
also built on. Eleven tool-call parsers ship with it and are chosen
automatically, with no flag to pass. **Tensor parallelism is the default
sharing mode** — the one that actually speeds up decoding, unlike pipeline
parallelism — over a Thunderbolt 5 RDMA transport with an announced latency
under 50 µs. Measured on a 16 GB laptop of that platform: Apertus 1.0 8B at
21.5 tokens per second for a 4.7 GB peak, and Apertus v1.1 4B at 32.1 tokens
per second for 2.9 GB.

*Weaknesses and traps.* **Its own documentation states that the server "is not
recommended for production as it only implements basic security checks"**, and
`--allowed-origins` defaults to `*`: never bind it to a public address without
a proxy in front. **The last published tag is older than the features you
want** — the tool parsers, the recent architectures and Apertus v1.5 text
support are only on the main branch — so you install from git and pin a
commit. On main each model is a package, so looking for `models/apertus.py`
there finds nothing although support is intact. Main also ships an
experimental second server, `mlx_lm.server_v2`, speaking the OpenAI and
Anthropic shapes with a `/health` that answers 503 when stalled, under the same
production warning. Tensor parallelism is
**per model**: it requires a `shard()` method in the model file, and the fix
for uneven sharding is not merged, so a number of machines that does not divide
the dimensions silently falls back to pipeline, with no speed gain. And there
is **no MLX build of Apertus 70B** from the community organisation: the only
one in existence is a third-party fine-tune of 39.7 GB, not the publisher's
original — otherwise you convert it yourself, which is straightforward since
xIELU is in place.

MLX now has a CUDA backend on Linux, but the entire served and measured path of
this survey remains the Apple one.

### LocalAI

Installs from a script that puts the binary in a system directory with `sudo`
or under your own account, or from a container image. Binaries exist for Linux
on x86_64 and ARM64, macOS on ARM64 and Windows on x86_64, with Jetson images
for CUDA 12 and CUDA 13. The script **writes no systemd unit for the server**:
it writes one only for `--worker` mode, as a systemd unit on Linux or a launchd
daemon on macOS.

**GGUF through its llama.cpp backend**, and safetensors in bf16, FP8 and NVFP4
when it delegates to its vLLM or SGLang backends, which returned in 4.3.0 for
ARM64 machines on CUDA 13 wheels.

**Minimum 3.6.0**, of 3 October 2025, and that number is **derived, not
tested**: 3.6.0 pins the llama.cpp commit of 2 October 2025, whose sources
contain the `apertus` architecture and xIELU, and 3.5.4 pins an earlier commit
with neither. Backends are separate images downloaded at run time, so the core
version alone does not guarantee the backend version: check the backend
actually pulled.

*Strengths.* One core that speaks both the OpenAI and the Anthropic API shapes,
and that can put either llama.cpp or a real vLLM behind itself depending on
what the model needs. It downloads by URI — `huggingface://`, `hf://`,
`hf.co/`, `oci://`, `ollama://`, `github://`, `http(s)://`, `file` — so any
community GGUF is reachable without a catalogue. And `GET /healthz` and
`GET /readyz` separate "started" from "ready". Since 4.9.0, authentication is
deny-by-default once API keys or database authentication are configured, with
the health routes left public.

*Weaknesses and traps.* **Its gallery contains zero Apertus entries**: the
index on the main branch is 3.7 MB, and it yields no match for "apertus" and
none for "swiss". `local-ai run apertus` therefore fails, and the
`huggingface://` form is mandatory, not a preference. Worse for a step-by-step
installer: **each backend is its own image, pulled only when a model needs
it** — a multi-gigabyte container image, a slow and fallible step that must be
counted on its own and not folded into "start the server". Whether the pull
happens when the model is installed or at its first inference is not
established. One identification
trap: it re-emits the whole of Ollama's native API and literally answers
"Ollama is running" on `/`, so in a probe ladder it must be tested **before**
Ollama; what separates them is `GET /readyz`, where Ollama returns 404.

### vLLM

Installs from a Python wheel or a container image. The CUDA wheels on the
package index cover x86_64 and ARM64. The CPU wheels (x86_64, ARM64, macOS on
ARM64) and the Intel XPU wheel are release assets of the project, not on the
index. Apple GPUs go through a separate plugin.

**safetensors**: bf16/fp16, FP8 W8A8, NVFP4 compressed-tensors, int4 w4a16,
MXFP4, and an FP8 KV cache. No GGUF in practice for these models.

**Minimum 0.10.2**, of 13 September 2025, from the pull request that added
"Apertus and XIELU" — day-zero support, shipped before the model was public.
The `apertus` tool-call parser is upstream too, with its template and its
tests.

*Strengths.* With SGLang, it **consumes the publisher's official weights
directly**. Every GGUF or MLX path depends on a community quantizer, because
the Apertus organisation publishes no GGUF at all. And batching
recovers everything a single stream loses: 20.5 tokens per second at one stream
against 368 at thirty-two on an 8 B in FP8, and 5.79 against 695 aggregated
tokens per second from 1 to 256 streams on a 49 B in NVFP4.

*Weaknesses and traps.* **It announces neither tools nor vision**: `GET
/v1/models` gives the context length as `max_model_len`, and nothing else a
client could use to choose — for the rest you assume or you try. In bf16 the 8
B weighs 16.1 GB and does not fit a 16 GB card: 24 GB is the real floor,
otherwise you want an FP8 build at 9.1 GB, which is itself only fast from
compute capability 8.9 upward. **The x86 CPU path is unusable for a beginner**:
`avx512f` is recommended and `avx2` gives only a limited feature set, prebuilt
wheels for both exist since 0.17.0, an `LD_PRELOAD` has to be found by hand,
and the torch tree weighs several gigabytes — and a virtual machine with the
default CPU model does not even expose `avx512` to the guest, so test the
processor flags before offering vLLM on a target without a GPU. On ARM the CPU
path needs only NEON, with prebuilt wheels since 0.11.2.

> ⚠️ **The optional fused xIELU CUDA kernel is not to be installed.** It lives
> in a repository with **no licence at all** — no `LICENSE` file, the hosting
> platform reports `license: None`, and there is no package on the index. A
> free-software project cannot ship it. The pure-PyTorch fallback is automatic
> and correct; it costs speed and nothing else.

Three more facts about this engine. **Apertus v1.5 is not upstream**: the model
registry of 0.35.0, of 8 December 2026, and of the main branch knows only the
v1 class; the model pull request, open since 31 July 2026, is approved and
labelled ready but missed that release; and the claim to the contrary that
circulates in research summaries is false — what is upstream is the *tool
parser*, not the model. The official path remains the publisher's container
image of a pinned fork, published for amd64 and arm64.

**`--dtype float16` crashes on Apertus 1.0** at the MLP down-projection, with
`expected m1 and m2 to have the same dtype`: the xIELU parameters are created
in bf16 whatever type is requested, and `float32` silently loads them
truncated. The fix was merged on the main branch on 17 December 2026 and is in
no release yet; keep the default type, bf16 for these weights, or a quantized
build.

And on the ARM64 wheel, one quantization extension carries cubins for one
compute capability only; both of the load-time guards pass anyway, so the
failure arrives late, at kernel launch. A compressed-tensors NVFP4 checkpoint
without a transform scheme escapes that hole, its matrix kernels coming from a
library that does carry the right target.

### SGLang

Installs with `pip install sglang`: Python 3.11 or newer, and a CUDA 13 driver
and toolkit, `nvcc` included. CUDA wheels exist for x86_64 and ARM64. Its
documentation also covers ROCm, Intel XPU, Ascend NPU, TPU, Jetson, Apple Metal
and server processors. It listens on 127.0.0.1, port 30000, by default.

**safetensors** in bf16, FP8 and AWQ/GPTQ int4, and GGUF. Its code marks MXFP4
as MoE-only, so it does not apply to a dense model such as Apertus. The code
also lists NVFP4 (`modelopt_fp4`), but two earlier versions refused to serve an
NVFP4 build and 1.0 is not re-tested: the table leaves NVFP4 out until it is.

**Minimum 0.5.3**, of 6 October 2025, whose notes carry the pull request that
added Apertus with its xIELU activation. There is no v1.5 model: the SGLang
block on the Apertus v1.5 card is the hub's generic snippet, not a publisher
recipe.

*Strengths.* Batching and speculative decoding are one flag away: batching
takes it from 20.5 to 368 tokens per second on an 8 B in FP8. Beside the OpenAI
routes (`/v1/chat/completions`, `/v1/completions`, `/v1/models`,
`/v1/responses`) it serves the Anthropic `/v1/messages`, and it exposes
`/health`, `/health_generate`, `/ready` and `/get_model_info`.

*Weaknesses and traps.* **CUDA 13 with its compiler is a hard requirement.**
**1.0 breaks 0.5 command lines**: the options deprecated during the 0.5 series
are gone, a setting it cannot honour now stops startup, and the admin routes
need `--admin-api-key`.

<!-- [fr] -->
## 3. Les moteurs

Un moteur est le programme qui charge les poids et les sert sur une API HTTP.
Sept sont décrits ici, du plus simple à installer au plus spécialisé.

<!-- PANORAMA:moteurs:fr -->
| Nom | Licence | Port | API | Formats | Plateformes | Minimum Apertus |
|---|---|---|---|---|---|---|
| Ollama | MIT | 11434 | /v1 + /api | GGUF + safetensors (MLX) | Linux, macOS, Windows | 0.12.6 |
| llama.cpp | MIT | 8080 | /v1 + /health | GGUF, NVFP4, MXFP4 | CPU, CUDA, Vulkan, Metal, SYCL, ROCm, OpenVINO | b6671 |
| llamafile | Apache-2.0 | 8080 | /v1 + /health | GGUF | Linux, macOS, Windows; CUDA, Metal, ROCm, Vulkan | 0.10.0 |
| mlx-lm (MLX) | MIT | 8080 | /v1 + /health | safetensors MLX INT2-INT8, MXFP4, NVFP4, MXFP8 | Apple Silicon | 0.27.1 |
| LocalAI | MIT | 8080 | /v1 + /api + /readyz | GGUF + safetensors (via backends) | Linux x86_64 + ARM64, macOS ARM64, Windows x86_64 | 3.6.0 |
| vLLM | Apache-2.0 | 8000 | /v1 + /health + /version | safetensors bf16, FP8, NVFP4, int4 | Linux + CUDA (x86_64, ARM64), ROCm; CPU avx512, ARM, Apple | 0.10.2 |
| SGLang | Apache-2.0 | 30000 | /v1 + /health | safetensors bf16, FP8, int4, GGUF | Linux + CUDA (x86_64, ARM64), ROCm; CPU | 0.5.3 |
<!-- /PANORAMA:moteurs:fr -->

**La colonne `Formats` est la décisive.** Elle dit quels dépôts de poids sont
seulement utilisables, et c'est elle qui écarte un modèle bien plus souvent que
la mémoire disponible. Un moteur qui ne mange que du GGUF ne peut pas charger
les safetensors officiels ; un moteur qui ne mange que des safetensors ne peut
pas charger un GGUF communautaire.

### Pourquoi il y a une version minimale : l'activation xIELU

Apertus n'utilise pas la fonction d'activation que tout le reste utilise. Il
utilise **xIELU**, et ce seul fait date le support dans chaque moteur. Un
moteur publié avant l'arrivée de xIELU dans ses sources ne devient pas lent ou
approximatif sur Apertus — il **ne peut pas** le faire tourner. Soit il refuse
le fichier avec `unknown model architecture: apertus`, soit il le charge et
émet du bruit.

En dessous du minimum, **le téléchargement réussit et seule l'inférence
échoue**. Vérifiez la version avant de dépenser cinq gigaoctets de trafic, pas
après.

La colonne `Minimum Apertus` ne vaut que pour la famille Apertus. Pour tout
autre modèle de la section 4, le plancher est la version qui a ajouté cette
architecture-là, et le relevé ne la consigne pas.

Ce minimum vaut pour l'architecture v1. **Apertus v1.5 a des planchers plus
tardifs, pour le texte seul** : llama.cpp depuis la construction `b12898`, qui
le convertit sous le même nom d'architecture `apertus`, et la branche
principale de mlx-lm, dans aucune étiquette encore. vLLM et SGLang n'ont aucun
modèle v1.5 en amont, et la carte de l'éditeur renvoie plutôt vers une image
dérivée de vLLM. Aucun moteur amont ne sert son image ni son audio.

Trois minimums du tableau — ceux d'Ollama, de LocalAI et de llamafile — sont
**dérivés des sources, pas éprouvés** : celui d'Ollama d'un diff de ses
étiquettes, les deux autres du commit llama.cpp qu'épingle chaque publication.
Aucun n'a été confirmé en faisant tourner Apertus sur cette version.

### Ollama

S'installe par le paquet de la distribution là où il existe, et par le binaire
officiel sinon ; il n'y a aucun paquet source dans les deux plus grosses
distributions de la famille Debian, donc c'est une archive ou un dépôt tiers
là-bas. Il pose son propre service. Ses archives Linux couvrent x86_64 et
ARM64, avec une construction JetPack 6 ; JetPack 5 n'est plus publié.

**GGUF, et safetensors par son moteur MLX.** Le GGUF inclut MXFP4 et NVFP4. Son
moteur GGUF est désormais le `llama-server` amont lui-même : l'exécuteur propre
d'Ollama et sa copie embarquée de la bibliothèque ont été retirés. Depuis 0.19,
un second moteur bâti sur MLX fait tourner les safetensors, NVFP4 compris, sur
Apple Silicon. Des archives de ce moteur sont aussi publiées pour Linux et
Windows sur x86_64, mais le script d'installation ne les récupère jamais, et il
n'en existe aucune pour Linux sur ARM64.

**Minimum 0.12.6**, du 15 octobre 2025, et ce numéro a été établi **par un diff
de sources, pas par des notes de version** : la balise 0.12.5 ne contient
aucune occurrence d'« apertus » ni de « xielu », 0.12.6 en contient deux et
trois, et c'est le rafraîchissement de la llama.cpp embarquée qui apporte
l'activation. Aucune note de version entre 0.12.3 et 0.34.0 ne mentionne
Apertus : chercher dans le journal des changements ne dit rien.

*Forces.* Le chemin le plus court : une commande, et le pont
`hf.co/<dépôt>:<quant>` ouvre tous les GGUF communautaires sans catalogue à
tenir. C'est aussi le moteur de cette liste qui **en dit le plus sur lui-même**
— `POST /api/show` rapporte les outils, la vision et la longueur de contexte, là
où vLLM ne donne que la longueur de contexte — et le seul à exposer le
téléchargement en HTTP (`POST /api/pull`), donc à pouvoir être piloté sans
shell.

*Faiblesses et pièges.* **`ollama pull apertus` renvoie 404.** Apertus n'est pas
dans la bibliothèque officielle ; la demande de l'y ajouter est ouverte depuis
le 2 septembre 2025, et les deux demandes de fusion à côté — l'architecture, et
le support d'Apertus 1.5 — sont toujours ouvertes, la seconde à l'état de
brouillon. Le guide
d'Apertus lui-même renvoie vers un dépôt communautaire en avertissant, en
toutes lettres, que l'équipe ne peut pas supporter directement les versions
communautaires — et le gabarit de discussion de ce dépôt est annoncé
« intentionally basic », donc pas à parité avec le Jinja officiel pour les
outils et le multilingue. Il n'y a **aucun partage d'un modèle entre
machines** : les deux tickets amont sont toujours ouverts, et les enrobages
tiers ne répliquent que des modèles entiers. Dernier piège : ses blobs GGUF de
modèles à mélange d'experts empaquettent les experts par groupes de quatre, et
son propre `llama-server` porte un correctif de compatibilité pour lire ces
fichiers propres à Ollama. Une llama.cpp d'origine, sans ce correctif, est le
cas à éviter quand les deux moteurs partagent un magasin. Un modèle dense comme
Apertus n'est pas touché.

**Apertus v1.5 reste hors d'atteinte par son nom.** Depuis 0.40.21, du 4
décembre 2026, le `llama-server` qu'il livre est la construction `b12973`,
postérieure à celle qui a ajouté le texte de v1.5 : charger un GGUF texte v1.5
converti en amont est donc plausible, mais non vérifié. La demande de fusion de
l'analyseur et du rendu pour v1.5 est un brouillon qui énonce ne pas encore
rendre le modèle exécutable, donc il n'existe aucun gabarit de discussion v1.5
de ce côté.

### llama.cpp

S'installe par son script amont — 235 lignes de shell POSIX — qui pose le
binaire sous votre propre compte et une copie dans `~/.local/bin`, **sans
droits d'administration**, à condition que ce répertoire soit dans votre
`PATH`. Le script télécharge depuis un espace de stockage du hub de modèles et,
sous Linux, sonde CUDA, puis ROCm, puis Vulkan, puis la construction
processeur, ARM64 compris ; sous FreeBSD, il pose la construction processeur.
Des paquets existent dans une distribution à publication continue et dans les
versions de développement et récentes de la famille Debian.

**GGUF uniquement**, mais cela couvre désormais `NVFP4` et `MXFP4` à côté de
`Q2_K`…`Q8_0` et de `BF16`. Aucun safetensors FP8 ni NVFP4.

**Minimum construction `b6671`**, du 2 octobre 2025 : `b6670`, du même jour, ne
l'a pas, et l'équipe qui publie le modèle conseille `b6686` ou plus récent. En
dessous, le message est `error loading model architecture: unknown model
architecture: apertus`.

**Apertus v1.5 exige la construction `b12898`**, du 1er décembre 2026, et pour
le texte seul : `b12897` ne l'a pas. L'image et l'audio ne sont pas en amont ;
leur demande de fusion est ouverte. Le convertisseur amont garde le vocabulaire
d'entrée entier de 266 752 entrées et consigne à part, dans le GGUF, le
vocabulaire de sortie de 131 072, sous le même nom d'architecture `apertus`.

*Forces.* Il s'installe sans droits d'administration, comme llamafile, et **un
binaire CUDA préconstruit pour Linux sur ARM64 existe** : chaque construction
depuis `b10969`, du 14 septembre 2026, livre une archive Ubuntu CUDA 13.x pour
ARM64, avec à côté l'archive de son exécutif CUDA. Le binaire est unifié —
`llama serve`, `llama cli`, `llama bench` — et `--jinja` est maintenant actif
par défaut, donc le gabarit de discussion embarqué dans le GGUF s'applique tout
seul, ce qui est exactement le piège que pose Apertus. C'est aussi le chemin 4
bits le plus sûr pour un modèle de 70 G : un seul fichier `Q4_K_M` de 43,7 Go,
là où `Q6_K` à 57,9 Go arrive en morceaux à réassembler.

*Faiblesses et pièges.* **Un paquet de distribution est
fréquemment antérieur au minimum** — une version d'une distribution très
répandue livre encore `b5882`, antérieur au support d'Apertus, et l'échec
arrive *après* cinq gigaoctets téléchargés ; la version stable d'une autre n'a
aucun paquet du tout. **xIELU n'est pas sur toutes les dorsales depuis la
construction minimale** : le processeur et CUDA l'ont eu le 2 octobre 2025,
mais WebGPU le 5 décembre 2025, Vulkan le 21 décembre 2025, Metal le 14 avril
2026, la voie Intel le 15 juillet 2026 et OpenCL à `b12649`, le 23 novembre
2026 — une cible Intel ou OpenCL exige donc bien plus que `b6671` ; vérifiez la
construction, pas le calendrier. Son **dos à dos
réseau est en TCP nu, sans RDMA, et ralentit quand on ajoute des machines** :
20,4, puis 17,2, puis 15,2 jetons par seconde à un, deux et quatre nœuds sur un
gros modèle. Et **le convertisseur a déménagé** : depuis `b12898`, les deux
classes de modèle Apertus, v1 et v1.5, vivent dans `conversion/apertus.py`,
plus dans `conversion/llama.py` et encore moins dans `convert_hf_to_gguf.py`,
devenu une coquille — un grep au mauvais endroit conclut à tort que le modèle
n'est pas pris en charge.

Sur le silicium NVIDIA récent, construire avec `-DGGML_NATIVE=ON` et une
architecture CUDA en `native` échoue, et le fichier de construction du projet
le dit lui-même ; passez l'architecture explicitement, avec un compilateur
CUDA 13.x. Ses constructions préconstruites couvrent aussi OpenVINO, s390x avec
zDNN, Snapdragon Hexagon et OpenCL sur Adreno. Deux séries de versions
coexistent en amont — les constructions `bNNNNN` et un versionnage sémantique —
et chaque publication sémantique porte un `nightly-tag.txt` qui nomme sa
construction : `v1.0.0` est `b12359`, `v1.1.0` est `b12774`, `v1.1.1` est
`b12977` et `v1.2.0` est `b13368`. Le texte d'Apertus v1.5 est donc dans
`v1.1.1` et après, mais pas dans `v1.1.0`. **La « dernière publication » de la
plateforme d'hébergement n'est pas une construction** : les `bNNNNN` y sont
marquées comme préversions, donc « latest » pointe vers une publication
sémantique dont le seul fichier est ce texte. Le script d'installation amont
n'est pas touché.

### llamafile

Un seul exécutable, téléchargé et lancé sous votre propre compte : ni Python,
ni boîte à outils CUDA, ni droits d'administration. Un `.llamafile` peut porter
son GGUF en lui, ou le binaire nu en prend un externe par `-m`. Apache 2.0, ses
modifications de llama.cpp et de whisper.cpp étant sous MIT.

**GGUF uniquement**, par la llama.cpp qu'il embarque.

**Minimum 0.10.0**, du 19 mars 2026, et ce numéro est **dérivé, pas éprouvé** :
les notes de la 0.10.0 nomment deux commits llama.cpp, et les deux contiennent
l'architecture `apertus` et xIELU sur processeur et sur CUDA. La série 0.9, de
2025, est antérieure à Apertus. Sur Metal, l'activation est arrivée dans
llama.cpp le 14 avril 2026, après le commit qu'embarque la 0.10.1 : sur un Mac,
prenez une publication ultérieure. Avec une plus ancienne, cette opération peut
retomber sur le processeur ; ce n'est pas éprouvé.

*Forces.* Rien à installer. Il parle les routes OpenAI `/v1` et le
`/v1/messages` d'Anthropic, et répond à `GET /health` (alias `/v1/health`), à
`/props` et, avec `--metrics`, à `/metrics`. Il tourne sous Linux, macOS,
Windows 10 ou plus récent sur x86_64, et FreeBSD, NetBSD et OpenBSD ; x86_64
exige AVX, ARM64 exige ARMv8. Les voies GPU sont CUDA, Metal, ROCm avec son
exécutif installé à part, et Vulkan ; il n'y a pas de voie SYCL.

*Faiblesses et pièges.* **Le support des modèles est figé à chaque
publication** : une nouvelle architecture dans llama.cpp ne lui apporte rien
tant qu'une publication de llamafile ne l'embarque pas. Lisez le commit
embarqué dans les notes de publication, pas dans le badge du README, qui peut
retarder d'une publication. **Windows n'exécute que les fichiers de moins de 4
Go**, donc un gros modèle demande le binaire nu plus un GGUF externe. La
bibliothèque CUDA livrée exige une capacité de calcul 7.5 ou plus et omet les
noyaux des quantifications IQ, dont les couches tournent alors sur le
processeur. Linux sur ARM64 avec CUDA n'est pas documenté, et la série 0.10
n'est qu'au mieux sur AMD et sur Windows.

### mlx-lm (MLX)

S'installe par `pip install mlx-lm`, ou depuis un commit git épinglé.

**safetensors quantifiés MLX uniquement** — affine de INT2 à INT8, et les modes
MXFP4, NVFP4 et MXFP8 — produits par `mlx_lm.convert`. Cela compte pour Apertus
plus que partout ailleurs : l'éditeur publie officiellement du MLX
INT3/INT4/INT6 pour toute la famille Mini, à 2,2 / 2,6 / 3,4 Go pour le 4 B, 1,0
/ 1,1 / 1,3 Go pour le 1,5 B et 0,3 / 0,3 / 0,4 Go pour le 0,5 B.

**Minimum mlx-lm 0.27.1**, du 4 septembre 2025 — Apertus y a tourné *un jour
après* sa sortie publique, parce que xIELU était déjà dans le fichier du
modèle.

**Le texte d'Apertus v1.5 n'est que sur la branche principale** : son support a
été fusionné le 15 décembre 2026, dans un nouveau paquet de modèle qui écarte
les poids image et audio, et aucune étiquette ne le porte — la dernière
publication, 0.32.2, date du 16 octobre 2026. Installez depuis git et épinglez
un commit.

*Forces.* C'est le cadre d'Apple lui-même, celui sur lequel est aussi bâti le
second moteur d'Ollama. Onze analyseurs d'appels d'outils sont livrés avec et
choisis automatiquement, sans drapeau à passer. **Le parallélisme de tenseurs
est le mode de partage par défaut** — celui qui accélère vraiment le décodage,
contrairement au parallélisme de pipeline — sur un transport RDMA
Thunderbolt 5, à une latence annoncée sous 50 µs. Mesuré sur un portable de
16 Go de cette plateforme : Apertus 1.0 8B à 21,5 jetons par seconde pour un
pic de 4,7 Go, et Apertus v1.1 4B à 32,1 jetons par seconde pour 2,9 Go.

*Faiblesses et pièges.* **Sa propre documentation énonce que le serveur « is
not recommended for production as it only implements basic security checks »**,
et `--allowed-origins` vaut `*` par défaut : ne le liez jamais à une adresse
publique sans mandataire devant. **La dernière étiquette publiée est plus
ancienne que les fonctions que vous voulez** — les analyseurs d'outils, les
architectures récentes et le support texte d'Apertus v1.5 ne sont que sur la
branche principale — donc on installe depuis git et on épingle un commit. Sur
cette branche chaque modèle est un paquet, si bien que chercher
`models/apertus.py` n'y trouve rien alors que le support est intact. Elle livre
aussi un second serveur expérimental, `mlx_lm.server_v2`, qui parle les formes
OpenAI et Anthropic, avec un `/health` qui répond 503 quand il est bloqué, sous
le même avertissement de production. Le parallélisme de tenseurs est **par
modèle** : il exige une méthode `shard()` dans le fichier du modèle, et le
correctif pour un partage inégal n'est pas fusionné, donc un nombre de machines
qui ne divise pas les dimensions retombe silencieusement sur du pipeline, sans
gain de vitesse. Et il n'existe **aucune version MLX d'Apertus 70B** chez
l'organisation communautaire : la seule au monde est un affinage tiers de
39,7 Go, pas l'original de l'éditeur — sinon on convertit soi-même, ce qui est
direct puisque xIELU est en place.

MLX a désormais une dorsale CUDA sous Linux, mais toute la voie servie et
mesurée de ce relevé reste celle d'Apple.

### LocalAI

S'installe par un script qui pose le binaire dans un répertoire système avec
`sudo` ou sous votre propre compte, ou par une image de conteneur. Des binaires
existent pour Linux sur x86_64 et ARM64, macOS sur ARM64 et Windows sur x86_64,
avec des images Jetson pour CUDA 12 et CUDA 13. Le script **n'écrit aucune
unité systemd pour le serveur** : il n'en écrit une que pour le mode
`--worker`, unité systemd sous Linux ou démon launchd sous macOS.

**GGUF par sa dorsale llama.cpp**, et safetensors en bf16, FP8 et NVFP4 quand
il délègue à ses dorsales vLLM ou SGLang, revenues en 4.3.0 pour les machines
ARM64 sur des roues CUDA 13.

**Minimum 3.6.0**, du 3 octobre 2025, et ce numéro est **dérivé, pas éprouvé**
: la 3.6.0 épingle le commit llama.cpp du 2 octobre 2025, dont les sources
contiennent l'architecture `apertus` et xIELU, et la 3.5.4 épingle un commit
antérieur qui n'a ni l'un ni l'autre. Les dorsales sont des images séparées,
téléchargées à l'exécution : la version du cœur ne garantit donc pas à elle
seule celle de la dorsale, et il faut vérifier la dorsale réellement tirée.

*Forces.* Un seul cœur qui parle les formes d'API OpenAI et Anthropic, et qui
peut mettre derrière lui soit llama.cpp, soit un vrai vLLM, selon ce que le
modèle demande. Il télécharge par URI — `huggingface://`, `hf://`, `hf.co/`,
`oci://`, `ollama://`, `github://`, `http(s)://`, `file` — donc n'importe quel
GGUF communautaire est joignable sans catalogue. Et `GET /healthz` et
`GET /readyz` séparent « démarré » de « prêt ». Depuis 4.9.0,
l'authentification refuse par défaut dès que des clés d'API ou une
authentification par base sont configurées, les routes de santé restant
publiques.

*Faiblesses et pièges.* **Sa galerie ne contient aucune entrée Apertus** :
l'index de la branche principale fait 3,7 Mo, et il ne donne aucun résultat pour
« apertus » ni pour « swiss ». `local-ai run apertus` échoue donc, et la forme
`huggingface://` est obligatoire, pas une préférence. Pire pour un installateur
par étapes : **chaque dorsale est sa propre image, tirée seulement quand un
modèle la demande** — une image de conteneur de plusieurs gigaoctets, étape
lente et faillible, à compter à part et non à replier dans « démarrer le serveur
». Que ce tirage ait lieu à l'installation du modèle ou à sa première inférence
n'est pas établi. Un piège d'identification : il réémet en entier l'API native
d'Ollama et répond littéralement « Ollama is running » sur `/`, donc dans une
échelle de sondage il doit être testé **avant** Ollama ; ce qui les sépare est
`GET /readyz`, où Ollama renvoie 404.

### vLLM

S'installe par une roue Python ou une image de conteneur. Les roues CUDA de
l'index de paquets couvrent x86_64 et ARM64. Les roues processeur (x86_64,
ARM64, macOS sur ARM64) et la roue Intel XPU sont des fichiers de publication
du projet, absents de l'index. Les GPU Apple passent par un greffon séparé.

**safetensors** : bf16/fp16, FP8 W8A8, NVFP4 compressed-tensors, int4 w4a16,
MXFP4, et un cache clé-valeur en FP8. Pas de GGUF en pratique pour ces modèles.

**Minimum 0.10.2**, du 13 septembre 2025, par la demande de fusion qui a ajouté
« Apertus and XIELU » — un support au jour zéro, livré avant que le modèle ne
soit public. L'analyseur d'appels d'outils `apertus` est amont lui aussi, avec
son gabarit et ses tests.

*Forces.* Avec SGLang, il **consomme directement les poids officiels de
l'éditeur**. Tout chemin GGUF ou MLX dépend d'un quantificateur communautaire,
puisque l'organisation Apertus ne publie aucun GGUF. Et le lot
récupère tout ce qu'un flux unique perd : 20,5 jetons par seconde à un flux
contre 368 à trente-deux sur un 8 B en FP8, et 5,79 contre 695 jetons par
seconde agrégés de 1 à 256 flux sur un 49 B en NVFP4.

*Faiblesses et pièges.* **Il n'annonce ni ses outils ni la vision** : `GET
/v1/models` donne la longueur de contexte sous `max_model_len`, et rien d'autre
qui permette à un client de choisir — pour le reste, on suppose ou on essaie.
En bf16 le 8 B pèse 16,1 Go et ne tient pas sur une carte de 16 Go : 24 Go est
le vrai plancher, sinon il faut une version FP8 à 9,1 Go, qui n'est elle-même
rapide qu'à partir de la capacité de calcul 8.9. **La voie processeur x86 est
inutilisable pour un débutant** : `avx512f` est recommandé et `avx2` ne donne
qu'un ensemble limité de fonctions, des roues préconstruites existent pour les
deux depuis 0.17.0, un `LD_PRELOAD` est à trouver à la main, et l'arbre torch
pèse plusieurs gigaoctets — et une machine virtuelle au modèle de processeur
par défaut n'expose même pas `avx512` à l'invité, donc testez les drapeaux du
processeur avant d'offrir vLLM sur une cible sans GPU. Sur ARM, la voie
processeur ne demande que NEON, avec des roues préconstruites depuis 0.11.2.

> ⚠️ **Le noyau CUDA xIELU fusionné optionnel n'est pas à installer.** Il vit
> dans un dépôt **sans aucune licence** — pas de fichier `LICENSE`, la
> plateforme d'hébergement annonce `license: None`, et rien sur l'index de
> paquets. Un projet libre ne peut pas le livrer. Le repli en PyTorch pur est
> automatique et correct ; il coûte de la vitesse, rien d'autre.

Trois faits de plus sur ce moteur. **Apertus v1.5 n'est pas amont** : le
registre de modèles de 0.35.0, du 8 décembre 2026, comme celui de la branche
principale, ne connaît que la classe v1 ; la demande de fusion du modèle,
ouverte depuis le 31 juillet 2026, est approuvée et étiquetée prête mais a
manqué cette publication ; et l'affirmation contraire qui circule dans les
résumés de recherche est fausse — ce qui est amont, c'est l'*analyseur
d'outils*, pas le modèle. La voie officielle reste l'image de conteneur d'un
fork épinglé de l'éditeur, publiée pour amd64 et arm64.

**`--dtype float16` plante sur Apertus 1.0** à la projection descendante du
MLP, avec `expected m1 and m2 to have the same dtype` : les paramètres de xIELU
sont créés en bf16 quel que soit le type demandé, et `float32` les charge
tronqués sans rien dire. Le correctif a été fusionné sur la branche principale
le 17 décembre 2026 et n'est encore dans aucune publication ; gardez le type
par défaut, bf16 pour ces poids, ou une version quantifiée.

Et sur la roue ARM64, une extension de quantification ne porte des cubins que
pour une seule capacité de calcul ; les deux gardes du chargement passent quand
même, donc l'échec arrive tard, au lancement du noyau. Un point de contrôle
NVFP4 compressed-tensors sans schéma de transformation échappe à ce trou, ses
noyaux matriciels venant d'une bibliothèque qui porte bien la bonne cible.

### SGLang

S'installe par `pip install sglang` : Python 3.11 ou plus récent, et un pilote
et une boîte à outils CUDA 13, `nvcc` compris. Des roues CUDA existent pour
x86_64 et ARM64. Sa documentation couvre aussi ROCm, Intel XPU, Ascend NPU,
TPU, Jetson, Apple Metal et les processeurs de serveur. Il écoute par défaut
sur 127.0.0.1, port 30000.

**safetensors** en bf16, FP8 et int4 AWQ/GPTQ, et GGUF. Son code marque MXFP4
comme réservé aux mélanges d'experts : il ne s'applique donc pas à un modèle
dense comme Apertus. Le code liste aussi NVFP4 (`modelopt_fp4`), mais deux
versions antérieures ont refusé de servir une version NVFP4 et la 1.0 n'est pas
réessayée : le tableau laisse NVFP4 de côté tant qu'elle ne l'est pas.

**Minimum 0.5.3**, du 6 octobre 2025, dont les notes portent la demande de
fusion qui a ajouté Apertus avec son activation xIELU. Il n'existe aucun modèle
v1.5 : le bloc SGLang de la carte d'Apertus v1.5 est l'extrait générique du
hub, pas une recette de l'éditeur.

*Forces.* Le lot et le décodage spéculatif sont à un drapeau près : le lot le
porte de 20,5 à 368 jetons par seconde sur un 8 B en FP8. À côté des routes
OpenAI (`/v1/chat/completions`, `/v1/completions`, `/v1/models`,
`/v1/responses`), il sert le `/v1/messages` d'Anthropic, et il expose
`/health`, `/health_generate`, `/ready` et `/get_model_info`.

*Faiblesses et pièges.* **CUDA 13 avec son compilateur est une exigence
ferme.** **La 1.0 casse les lignes de commande de la 0.5** : les options
dépréciées pendant la série 0.5 ont disparu, un réglage qu'il ne peut honorer
arrête désormais le démarrage, et les routes d'administration exigent
`--admin-api-key`.

<!-- [en] -->
## 4. The open models

Twenty-nine entries. The order answers the question a reader asks, not a
ranking: Apertus first, because it is this repository's subject; then what
**runs** on a modest machine, from the smallest up by total parameters; then
what **does not fit**, from the least oversized to the most, so that the wall is
visible instead of being guessed at.

<!-- PANORAMA:modeles:en -->
| Name | Publisher | Parameters | Context | Licence | Weights | KV cache/token |
|---|---|---|---|---|---|---|
| Apertus-8B-Instruct-2509 | Swiss AI Initiative (EPFL / ETH / CSCS) | 8.05 G dense | 65 536 | Apache-2.0 + USAGE_POLICY | bf16 16.1 GB · FP8 9.1 GB · NVFP4 6.1 GB | 128.0 KiB (2·32·8·128·2) |
| Apertus-70B-Instruct-2509 | Swiss AI Initiative (EPFL / ETH / CSCS) | 70.6 G dense | 65 536 | Apache-2.0 + USAGE_POLICY | 4 bits 39.9 GB · FP8 72.8 GB · bf16 141.2 GB | 320.0 KiB (2·80·8·128·2) |
| Apertus v1.1 Mini (0.5B, 1.5B, 4B) | Swiss AI Initiative (EPFL / ETH / CSCS) | 0.5 / 1.5 / 4 G dense | 4 096 (x3) | Apache-2.0 + USAGE_POLICY | 4B 7.7 GB · 1.5B 3.0 GB · 0.5B 1.1 GB | 96.0 / 32.0 / 20.0 KiB (4B / 1.5B / 0.5B) |
| Apertus-v1.5-8B | Swiss AI Initiative (EPFL / ETH / CSCS) | 8.90 G dense (multimodal) | 262 144 | Apache-2.0 (gated) | bf16 18.4 GB · FP8 11.4 GB · NVFP4 9.0 GB | 128.0 KiB (2·32·8·128·2) |
| Apertus-v1.5-70B | Swiss AI Initiative (EPFL / ETH / CSCS) | 72.0 G dense (multimodal) | 262 144 | Apache-2.0 (gated) | W4A16 43.0 GB · FP8 76.2 GB · bf16 144.6 GB | 320.0 KiB (2·80·8·128·2) |
| Qwen3.5-4B | Alibaba (Qwen) | 4.66 G dense (multimodal) | 262 144 → 1.01 M YaRN | Apache-2.0 | bf16 9.3 GB (8.7 GiB) | 32.0 KiB (2·8·4·256·2) |
| gpt-oss-20b | OpenAI | 20.9 G · act. 3.6 G (MoE) | 131 072 | Apache-2.0 | MXFP4 13.8 GB · GGUF 12.1 GB | 48.0 KiB (2·24·8·64·2) |
| Qwen3.8-27B | Alibaba (Qwen) | 27.8 G dense (multimodal) | 262 144 → 1 M YaRN | Apache-2.0 | Q4 17.6 GB · NVFP4 21.9 GB · FP8 30.9 GB · bf16 55.6 GB | 64.0 KiB (2·16·4·256·2) calc. |
| Nemotron 3.5 Lightning 30B-A3B | NVIDIA | 31.6 G · act. 3.5 G (MoE) | 1 048 576 | OpenMDW-1.1 | Q4_0 18.9 GB · NVFP4 21.6 GB · Q8_0 33.6 GB · bf16 65.8 GB | 6.0 KiB (2·6·2·128·2) |
| Kimi-Linear-48B-A3B-Instruct | Moonshot AI | 49.1 G · act. ~3 G (MoE) | 1 048 576 | MIT | bf16 98.3 GB · Q8_0 52.2 GB · Q4_K_M 30.1 GB | 7.9 KiB (MLA 7·576·2) |
| Qwen4-35B-A3B | Alibaba (Qwen) | 35 G · act. 3 G (MoE) · 56.8 G | 1 048 576 | Apache-2.0 | Q4_K_M 32.9 GB · NVFP4 46.9 GB · FP8 60.2 GB · bf16 113.6 GB | 20.0 KiB (2·10·2·256·2) |
| Nemotron 3.5 Bolt 74B-A9B (24GB) | NVIDIA | 74.9 G · act. ~9 G (MoE) | 262 144 | OpenMDW-1.1 | 2 bits 24.1 GB · GGUF 22.0 GB · bf16 149.8 GB | 8.0 KiB (2·8·2·128·2) |
| Mistral 5 Nano (NemoChonk-Nano-95B-A7B-Preview) | Mistral AI | 95.2 G · act. 6.7 G (MoE) | 1 048 576 | Mistral 5 Ecosystem Open-Weight License | IQ2_M 37.0 GB · MXFP4 59.9 GB · MXFP4+FP8 63.3 GB | 8.0 KiB (2·8·1·256·2) |
| gpt-oss-120b | OpenAI | 116.8 G · act. 5.1 G (MoE) | 131 072 | Apache-2.0 | MXFP4 65.2 GB · GGUF 63.4 GB | 72.0 KiB (2·36·8·64·2) |
| Mistral-Small-4-119B-2603 | Mistral AI | 119 G · act. 6.5 G (MoE) | 8 192 → 1 048 576 YaRN (config) ⚑ 256 K | Apache-2.0 | IQ4_XS 58.1 GB · NVFP4 70.8 GB · FP8 120.9 GB | 22.5 KiB (MLA 36·320·2) |
| Nemotron 3.5 Super VL 120B-A12B | NVIDIA | 124.5 G · act. ~12 G (MoE) | 1 048 576 | OpenMDW-1.1 | Q4_0 72.1 GB · NVFP4 75.0 GB · Q8_0 128.5 GB · bf16 248.9 GB | 8.0 KiB (2·8·2·128·2) |
| Mistral-Medium-3.5-128B | Mistral AI | 127.7 G dense (Devstral Small 2: 24 G dense) | 262 144 | Modified MIT | Q4_K_M 74.9 GB · FP8 133.6 GB · Devstral Small 2 Q4 15 GB | 352.0 KiB (2·88·8·128·2) |
| Qwen3.8-Flash-Next | Alibaba (Qwen) | 125 G · act. 6 G (MoE) · 180 G | 262 144 → 1 M YaRN | qwen-community-1.0 | IQ4_XS 93.7 GB · NVFP4 132.7 GB · FP8 185.5 GB · bf16 360.0 GB | 24.0 KiB (2·12·2·256·2) |
| MiniMax-M2.7 | MiniMax | 228.7 G · act. 10 G (MoE) | 204 800 (config) | MiniMax M2.7 Non-Commercial License | UD-IQ4_XS 108.4 GB · NVFP4 139.9 GB · FP8 230.1 GB | 248.0 KiB (2·62·8·128·2) |
| DeepSeek-V4-Flash-0731 | DeepSeek | 304.2 G · act. ~13 G (MoE) | 65 536 → 1 M YaRN | MIT | FP4+FP8 166.9 GB · NVFP4 175.6 GB · IQ3_XXS 104.2 GB · IQ2_XXS 90.9 GB | 6.7 KiB ((21·512/4 + 20·512/128 + 21·128/4)·2) |
| GLM-5.3-Flash | Z.ai / Zhipu (zai-org) | 321.3 G · act. 18 G (MoE) | 1 048 576 | MIT | FP8 328.3 GB · NVFP4 204.4 GB · IQ3_XXS 120.4 GB · IQ2_XXS 101.8 GB | 11.0 KiB (MLA 11·512·2) |
| Mistral 5 Flash (NemoChonk-Flash-422B-A24B-Preview) | Mistral AI | 422.1 G · act. 24.1 G (MoE) | 1 048 576 | Mistral 5 Ecosystem Open-Weight License | Q3_K_M 210.6 GB · MXFP4_MOE 233.5 GB · MXFP4+FP8 258.3 GB | 12.0 KiB (2·12·1·256·2) |
| MiniMax-M3.1-Flash | MiniMax | ~428 G · act. ~23 G (MoE) | 1 048 576 | minimax-community | UD-IQ3_XXS 160.0 GB · UD-Q3_K_XL 194.0 GB · NVFP4 250.1 GB | 120.0 KiB (2·60·4·128·2) + 15.0 KiB (60·128·2, inf.) |
| GLM-5.3 | Z.ai / Zhipu (zai-org) | 744 G · act. 40 G (MoE) | 1 048 576 | license:other « glm-5.3 » | IQ1_S 216.7 GB · IQ3_XXS 281.7 GB · IQ4_XS 365.3 GB · FP8 755.6 GB | 87.8 KiB (MLA 78·576·2) |
| DeepSeek-V4.1-Flash-1214 | DeepSeek | 763.2 G · act. 16 G (MoE) | 65 536 → 1 M YaRN | MIT | IQ1_S 233.0 GB · IQ2_XXS 300.5 GB · FP4+FP8 510.3 GB | 0.87 KiB (890 B, FP4) |
| Kimi K2.7-Code | Moonshot AI | 1 000 G · act. 32 G (MoE) | 262 144 | Modified MIT | 595.2 GB (INT4) · UD-IQ1_M 303.9 GB | 68.6 KiB (MLA 61·576·2) |
| Mistral-Large-4-1T-A52B | Mistral AI | ~1 000 G · act. 49 G (MoE) | 512 → 1 048 576 YaRN (config) | Mistral Ecosystem Open-Weight License | IQ1_S 233.0 GB · NVFP4 610.0 GB · Q4_K_M 634.8 GB | 70.9 KiB (MLA 63·576·2, inf.) |
| Qwen3.8-2.4T-A95B | Alibaba (Qwen) | 2 446 G · act. 95 G (MoE) | 262 144 → 1.01 M | qwen3.8-max | UD-Q1_0 397.3 GB · UD-IQ4_XS 1 310.9 GB · FP8 2 496.1 GB | 92.0 KiB (2·23·4·256·2) |
| Kimi K3.1 Pro | Moonshot AI | 2 800 G · act. 104 G (MoE) | 1 048 576 | Kimi K3.1-Pro License (Modified MIT +) | MXFP4 1 561.3 GB · NVFP4 1 605.1 GB · IQ1_S 592.7 GB | 27.0 KiB (MLA 24·576·2) + 3.1 KiB (24·132, inf.) |
<!-- /PANORAMA:modeles:en -->

### 4.1 The Apertus family

Five entries, one publisher, and a clean split between what runs today and what
does not.

**Apertus-8B-Instruct-2509 is the one to pin for this repository.** It is 8 053
338 176 parameters, dense, 32 layers, 65 536 tokens of context, Apache-2.0 and
not gated. It is the only Apertus that is genuinely comfortable: 15.0 GiB in
bf16, its full window on one machine, and **every surveyed engine serves it
unpatched**. In bf16 it does not fit a 16 GB card — 16.1 GB of weights alone —
so the realistic floor is a 24 GB card, or the FP8 build at 9.1 GB, which is
only fast from compute capability 8.9. Its chat template is the trap: unusual
special tokens plus a mandatory developer block, and when it is misapplied the
raw control tokens leak into the visible answers.

Its licence deserves one careful sentence. It is Apache-2.0, but a usage policy
ships beside the licence file, carrying an indemnification obligation and a
recommendation to re-download a fingerprint filter twice a year. "Apache-2.0,
nothing else to read" would be wrong.

**Apertus-70B-Instruct-2509 is a different kind of machine.** Same family, 80
layers, same 65 536-token window, 320 KiB of KV per token — so its full window
costs 20 GiB of cache on top of the weights. A 4-bit quantization fits one
machine with room to spare at 39.9 GB, but being dense it rereads all of it per
token: a 6.8 tokens per second ceiling, 4 to 5 in practice. In bf16 it fits no
single 128 GB machine at all — 131.5 GiB of weights against a usable budget of
about 115 GiB — and fails even at zero context; two machines carry it
comfortably at about 75.8 GiB per node.

Three warnings about its builds, and all three are about community
quantizations. **No quantization of any Apertus is official** — the publisher
ships no FP8 and no quantized checkpoint for either size — so everything usable
on recent hardware is community-made and not validated by the publishing
institutions. One widely-downloaded "dynamic 4-bit" build **weighs 114.4 GB and
not 40**: its dynamic scheme left 52.5 G of parameters in bf16 against only
18.6 GB of 4-bit payload, and the name misleads. And two repositories from the
same author, one labelled NVFP4 and one NVFP4A16, are **the same model to the
byte** at 42.80 GB each: do not download both.

**The Apertus v1.1 Mini family — 0.5 B, 1.5 B, 4 B — is the small-machine
answer, and its context is the wall.** All three declare **4 096 tokens**, and
nothing in their configuration scales that: the 4 B and the 1.5 B use a default
rotary type with no scaling at all. For a coding assistant, 4 096 tokens is
fatal. What you get in exchange is that the whole family, six repositories of
full weights, is resident together in 21.8 GiB, the cache is a non-issue at
96 / 32 / 20 KiB per token, and the ceilings are 35.7, 90 and beyond 150 tokens
per second going down the sizes.

Their quantizations carry a platform trap: **nine of the ten official ones are
MLX builds**, hence Apple-only and useless on an ARM machine with an NVIDIA
GPU; the tenth, the only NVFP4, covers the 1.5-billion model alone. And the
largest Mini has **no NVFP4 build at all**, official or community.

One curiosity that looks like a packaging error and is not: the 0.5 B base
repository (0.9 GB) is *smaller* than its instruction-tuned sibling (1.1 GB).
The instructed one declares tied word embeddings in its configuration but ships
an untied output head, and the 131 072 × 1024 table is the 0.3 GB of
difference. For every other pair in the family, base and instructed are
identical to the byte.

**Apertus v1.5, in both sizes, is gated, and served upstream for text only.**

First, **the repositories are gated**. Approval is automatic on a click, but an
account is required, along with accepting the acceptable-use and privacy
policies and filling in a company field and an institutional email address. An
anonymous fetch of the configuration returns "Access to model … is restricted"
— which is a 401 that nobody expects on a remote machine part-way through an
install. Ungated mirrors exist, and they bypass the policy the official
repository requires.

Second, **the multimodal model still needs a fork**. vLLM's registry knows only
the v1 class: the upstream model pull request has been open since 31 July 2026,
its predecessor was closed without merging, and it missed the 0.35.0 release
although approved, so the official serving path remains a pinned fork shipped
as a container image for amd64 and arm64. The transformers library, on the
other hand, carries the architecture since 5.24.0, of 21 November 2026 — the
model card still says the opposite. The Ollama issue is open.

Third, **text now has upstream paths**. llama.cpp converts and serves v1.5 text
from build `b12898`, under the same `apertus` architecture, and mlx-lm has it
on its main branch since 15 December 2026, in no release yet. Both drop the
image and audio towers, which no upstream engine serves.

**Not every v1.5 GGUF is equal.** The upstream converter keeps the full 266
752-entry input vocabulary and stores the 131 072-entry output vocabulary
separately; the earlier `-text-` GGUFs, made before it existed, truncate the
input vocabulary to 131 072. None of the large community quantizers has
published a GGUF of the official, gated repositories, so converting it yourself
is the normal path — though a v1.5 fine-tune converted upstream by one of them
shows that the pipeline works.

What v1.5 buys: 262 144 tokens instead of 65 536, a full slot at 49.1 GiB for
the 8 B, and Apertus's only multimodal path. For the 70 B, the full 262 144 fits
on one machine only with an fp8 cache, 40 GiB of it. The one community build
that ships calibrated fp8 cache scales adds 40 GiB of weights, leaving about 35
GiB of the 115 GiB budget; the NVFP4 build fits with about 27 GiB to spare and
the FP8 build with 4, on an uncalibrated cache. The irony worth seeing before
committing is that the calibrated build sits on the *least* supported software
path of all. Also note that one of its NVFP4 builds is not uniform: its own
configuration declares a mixed-precision scheme, NVFP4 on the feed-forward
projections and FP8 on attention, which is why it weighs 51.5 GB instead of
about 43. The technical report explains the choice: partners' tests it cites
found that NVFP4 on attention gives NaN logits on the 8 B, attributed to the
quadratic term of xIELU, while FP8 W8A8 is near-lossless.

**The technical report now exists**: arXiv:2610.15542, submitted on 11 October
2026, and every figure in it is self-reported. Code, at pass@1 with thinking
disabled: HumanEval 68.8 and MBPP 51.8 for the 8 B, 70.3 and 61.4 for the 70 B
(section 6.4). Long context: RULER at 256 K gives 50.5 for the 8 B and 45.6 for
the 70 B, HELMET at 128 K gives 23.1 and 42.1 — the full window is reachable,
not equally usable. Thinking is a chat-template flag, not a separate model. The
released 8 B is the output of a final charter-alignment stage; the released 70
B stops one stage earlier, after preference alignment. Pre-training added 4 T
tokens for the 8 B and 2 T for the 70 B. Base checkpoints of both sizes, gated
likewise, have been published since 23 September 2026.

### 4.2 What runs on a modest machine

"Modest" here means three tiers, and the honest way to read them is by the
memory you actually have, not by the parameter count.

**A laptop or a small server — under 24 GB.** The Apertus Minis, the Apertus 8B
in a 4-bit GGUF, and one dense 4.7 G model that is in this catalogue for what
it proves rather than for what it does. That model documents 1 010 000 tokens
at under five billion parameters under Apache-2.0 — the same window as a model
five hundred times its size — because only 8 of its 32 layers are
full-attention. The inversion to look at is that its 8.7 GiB of weights carry
30.8 GiB of cache at that window, three and a half times the model, and
being dense it tops out near 34 tokens per second, with no coding benchmark
published. Keep it for the demonstration.

Also in this tier, the small sibling of a code-specialized family: 14 to 15 GB
in 4-bit for roughly 12 to 14 tokens per second at 0.680 on a self-reported
patch benchmark, under Apache-2.0, with 160 KiB of cache per token. Its
publisher has released no small successor, so it remains the defensible fallback
when you want a small dedicated coding model and a clean licence.

Two more entries sit at the top of this tier. One is a 20.9 G / 3.6 G-active MoE
under plain Apache-2.0, shipped in MXFP4 at 13.8 GB (12.8 GiB): its full 131
072-token window adds 6.0 GiB of cache, 3.0 GiB on an engine that honours its
sliding window, so it holds that whole window on a 24 GB card, and vLLM,
llama.cpp, Ollama and LocalAI all serve it. Its publisher reports 0.607 on a
patch benchmark at maximum reasoning effort; a competitor's harness gives it
0.152 on Terminal-Bench 2.1, against 0.246 for the million-token hybrid of the
next tier. The other is a 74.9 G / ~9 G-active hybrid whose experts are
quantized to 2 bits, so that it ships at 24.1 GB, 22.0 GB as GGUF: its publisher
measures 0.510 on Terminal-Bench 2.1 for that build against 0.539 in bf16, the
only sub-4-bit task score in this guide and a self-reported one (section 6.3).
On a 24 GB card its GGUF leaves under 2 GiB for the cache; on a 128 GB machine
the 124.5 G hybrid of the next tier dominates it.

**A single large machine — roughly 117 GiB usable.** This is where the
catalogue becomes interesting, and where the active-parameter rule does all the
work.

A comfortable Apache-2.0 fit is a 119 G mixture-of-experts with only 6.5 G
active: 65.9 GiB on one machine in NVFP4, about 45 GiB genuinely free after
overhead, and an arithmetic ceiling near 70 tokens per second. Its card
recommends 256 K; its configuration declares 1 048 576 through a factor-128
YaRN from 8 192. Its cache is latent, 22.5 KiB per token, so the recommended
window costs 5.6 GiB and the configuration's million costs 22.5 GiB. The whole
declared window fits in the memory left free, but it is an extrapolation, to be
measured before it is trusted. Its weak points are elsewhere: no usable coding
score, because its cards render their figures as images, and no entry in the
Ollama library, so vLLM or llama.cpp it is.

A newer mixture-of-experts from the same publisher, 95.2 G with 6.7 G active
and shipped as a preview, takes the cache rule further. Of its 72 sub-layers,
only 8 are sparse-attention layers with a single key-value head; 32 are
linear-attention layers with a fixed state. A token therefore costs 8 KiB and a
million tokens 8 GiB, on top of 55.8 GiB for its 59.9 GB MXFP4 build. A third
party measured 36.14 tokens per second decoding and about 1 046 in prefill on
this class of hardware, with 52.6 GiB resident at 262 144 tokens and three
needles out of three retrieved at 253 K. That run used a fork of llama.cpp and
a smaller MXFP4_MOE build without the image projector or the multi-token head.
Its costs are those of a preview. No released engine version loads it:
llama.cpp only on its development branch, and vLLM only through the publisher's
fork, which does not list this silicon. Nothing has been measured beyond 253 K.
Its coding figure, 31.1 on an agentic index, comes from the publisher's card
and is not on the index author's own page. And its licence, a modified MIT,
requires a separate licence for a hosted model service or above 1 billion
dollars of revenue over twelve months. Pin the repository and the revision.

The fastest thing actually verified on this class of hardware is a 116.8 G MoE
with 5.1 G active, shipped natively in MXFP4 at 65.2 GB (60.8 GiB): 1 956 tokens
per second in prefill, 60.57 decoding, Apache-2.0, and its announced window fits
with room to spare. Half of its 36 layers use a 128-token sliding window, so its
full 131 072 tokens cost 9.0 GiB of cache on an engine that ignores the window
and 4.5 GiB on one that honours it, about 70 GiB all told at worst. Its weakness
is that same window: 131 072 tokens is half of what an agent working across a
repository asks for, and its publisher has released no open general-purpose
model since 5 August 2025, only safety classifiers and research releases. Its
publisher reports 0.624 on a patch benchmark at maximum reasoning effort, and a
competitor running another harness measured 0.419: section 6.1 in two numbers.
Superseded as a main agent, excellent as fast local completion and as a tool
caller.

Two hybrid models make long context nearly free in memory. One keeps 6 attention
layers out of 52 and costs 6 KiB per token — 6.0 GiB for its 1 048 576 tokens —
and its publisher validates that million on this class of hardware: 26.1 GiB all
told with NVFP4 weights and a bf16 cache, under a permissive licence. The other
is the first open Qwen4. It keeps 10 full-attention layers out of 40 at 20 KiB
per token, and its 1 048 576 tokens are **native**: its configuration carries no
YaRN entry at all. The whole window costs 20.0 GiB of bf16 cache, 76 GiB all
told with its FP8 weights. Its 20 KiB is a floor: the sparse-attention indexer
keeps a small key cache of its own, which the publisher does not cost. Both come
with a caveat. The first is a modest coder, 0.24 on an independent terminal
benchmark, and on this hardware its NVFP4 weights run through weight-only W4A16
kernels rather than native FP4; it replaces a predecessor of identical geometry,
which the same independent run puts at 0.07 and which has left the table. The
second is called 35B and weighs 56.8 G, because a 20 G n-gram table comes on top
of the experts, and serving it with vLLM needs a build that is not yet released
at this survey; llama.cpp and Ollama already load it.

On a GB10-class machine, the vLLM recipe for that Qwen4 runs the FP8 checkpoint
with `--gpu-memory-utilization 0.75` and an fp8 KV cache, which halves the
cache to 10 GiB at a million tokens. It also needs an R595 or later driver for
the vision encoder. The recipe places 39.7 GB of weights on the GPU and the
20.5 GB n-gram table in host memory. On unified memory both draw from the same
pool, so the totals above still hold. Its reference tokenizer needs
`trust_remote_code`, and its reasoning is preserved across turns by default:
pass `reasoning_content` back, as section 4.3 explains for another model.

The largest Qwen that fits one machine is a 125 G / 6 G-active hybrid: 87.3 GiB
of weights in a 4-bit GGUF, plus 12.0 GiB of fp8 cache at 1 048 576 tokens. A
bf16 cache brings the total to 111.3 GiB, too tight once activations and graphs
are counted, so switch the cache to fp8. It carries **the best independent
terminal score of anything that fits one machine**, 0.861. Its first cost is a
house licence. Unlike its Apache-2.0 siblings, it requires a separate agreement
for any commercial model-serving or AI-assistant business, whatever the revenue;
internal use is exempt. Its second cost is that its million tokens is a YaRN
extrapolation from 262 144, which the 35 G Qwen4 above no longer needs.

A 124.5 G / ~12 G-active hybrid also holds a million tokens on one machine,
natively: its configuration declares 1 048 576 and its publisher validates that
span on this class of hardware. NVFP4 weights of 75.0 GB plus 8.0 GiB of bf16
cache come to 77.8 GiB all told, and it reads text, images and video. Every
coding figure is the publisher's (0.628 on Terminal-Bench 2.1 for the NVFP4
build), and the publisher's own comparison table, in bf16, puts the 125 G hybrid
above at 0.858 against 0.607 on that benchmark. Its recipe for this hardware
asks for a nightly engine image, a single sequence and `--gpu-memory-utilization
0.75`. It replaces the previous generation of the same language geometry,
heavier in NVFP4 at 80.3 GB.

The 125 G Qwen's dense 27 G sibling is worth its own sentence, because it
teaches the rule. It punches far above its size: 0.798 on the independent
terminal benchmark, where its own card reports 0.730. Every one of its
quantizations fits easily. Its attention is hybrid too: only 16 of its 64 layers
are full-attention, so its whole native window costs 16 GiB of cache. And it is
**disqualified on throughput anyway**. Its near-twin was measured at 12.63
tokens per second on one node, below comfortable interactive speed, because
dense means all 27.8 G are read for every token. Its best use is as a quality
reviewer in bf16 while a fast sparse model does the bulk of the work.

One 49 G research model fits comfortably at 98.3 GB in bf16, with about 3 G
active and a ceiling near 90 tokens per second. Only 7 of its 27 layers are
latent attention; the other 20 are linear (KDA) and keep a fixed-size state
instead of a growing cache. Its million-token context is therefore native: the
latent layers carry no positional encoding, so there is no YaRN stretch. That
million costs 7.9 GiB of cache, plus a constant recurrent state of about 40 MiB
per sequence. All its figures are self-reported: 45.7 on LiveCodeBench v6 for
coding, and 94.8 on RULER at a million tokens. llama.cpp loads it, and
community GGUFs bring it down to 30.1 GB in 4-bit. Keep it for what it
demonstrates: linear attention degrades *gracefully*, gaining ranks as the
evaluated span widens.

One 229 G MoE with 10 G active fits one machine **for its weights only**. Its
4-bit build weighs 108.4 GB. The roughly 14 GiB left of the 115 GiB budget buy
about 59 K tokens of a cache that costs 248 KiB per token. That is under a third
of its own 204 800-token window, whose full cost is 48.4 GiB in bf16 and 24.2
GiB in fp8. Two more facts weigh on it. First, its licence is
**non-commercial**: any commercial use needs the publisher's prior written
authorization. The "Modified MIT" label that circulates comes from a community
quantization's card, not from the publisher. Second, the 0.802 SWE-bench
Verified often quoted under its name is its predecessor's self-reported figure.
On the independent terminal benchmark it scores 0.487.

**No model whose publisher names a successor remains in the table, apart from
Apertus 2509, kept on purpose.** Two earlier 35 G Qwen mixtures-of-experts have
left it: the Qwen4 model above has exactly their attention geometry — 40 layers,
10 full, 2 KV heads of 256 — hence the same 20 KiB per token, and their context
arithmetic carries over unchanged, with a native million in place of a YaRN one.
A 123 G dense coding model has left it too, replaced by its publisher's
successor.

That successor, a 128 G *dense* multimodal model, is now the coding line of its
publisher, which names it the successor of all its earlier code-specialized
models: 0.776 on a self-reported patch benchmark against 0.722 for the 123 G
dense model it replaces, built on the same 88-layer frame. It is the perfect
illustration of the rule: it fits on one machine at 74.9 GB in 4-bit, and it is
disqualified anyway by a 3.6 tokens per second arithmetic ceiling. One community
measurement on this class of hardware, with NVFP4 weights and a
speculative-decoding head at a 16 K context, ranges from about 2.8 tokens per
second on mathematics to 9.1 on long code. Its cache is the dearest in the
catalogue, 352 KiB per token: the full 262 144-token window costs 88 GiB in
bf16, more than the weights. After a 4-bit build, the roughly 47 GiB left on one
machine buy about 140 K tokens in bf16; only an fp8 cache holds the full window.
Its licence is a modified MIT that grants no rights above 20 million dollars of
consolidated monthly revenue. GGUF builds made before a fix to its configuration
degrade long context, so check the date of the file. **"It fits" is not a
criterion.**

**Two machines — about 251 GB.** Four models earn this tier, and the first two
now reach a single machine below four bits. One is a 304 G / 13 G-active MoE
under MIT, and it is **the only entry measured across two directly linked
machines of this class**: 52.87 tokens per second decoding. An independent
evaluator measures it at 0.670 on a terminal benchmark where its card says
0.827. Its cache is compressed along the sequence (section 2.1), 6.7 KiB per
token, so its 3-bit build at 97.1 GiB holds the full million-token window on one
machine, 103.8 GiB all told — at a quality nobody has measured. Its other costs
are honest: its time-to-first-token at 131 K was measured at 89.36 s, and its
million tokens is a factor-16 YaRN stretch of a base trained at 64 K, so aim at
128 to 256 K as a working window.

The other is a 321 G / 18 G-active multimodal MoE, also MIT, and it is the
clearest illustration of section 6.1: the same independent evaluator puts it 4.1
points **below** the previous model on one version of the terminal benchmark
(0.629 against 0.670), and twice as high on the next version (0.374 against
0.187). Its configuration gives 11 latent-attention layers out of 45, the other
34 being linear layers with a fixed state, hence 11.0 KiB per token. Its 3-bit
build at 112.1 GiB leaves about 2.9 GiB of the 115 GiB budget, roughly 275 K
tokens of bf16 cache; its 2-bit build at 94.9 GiB holds the full million. One
published single-machine measurement gives 17.72 tokens per second decoding at
concurrency 1, in a 2-bit build with a 65 536-token context. Read section 6.3
before taking either road.

A third, at ~428 G with ~23 G active, is the first checkpoint of its family
whose experts are *trained* in NVFP4 rather than quantized after the fact. The
official build weighs 250.1 GB, which fills two machines and leaves nothing for
the cache. Even its 1-bit build, at 129.4 GB, exceeds one machine. Only
community 3-bit builds leave room on two machines:
- At 160.0 GB, a full million-token window fits in an fp8 cache. That cache
  takes about 72.5 GB at roughly 67.5 KiB per token in fp8 (135 KiB in bf16, of
  which 15 KiB is an index key inferred from the configuration).
- At 194.0 GB, the build fits two machines but not that window.

Both builds are on the unmeasured road of section 6.3. The model is **not
recommended**, for two reasons:
- With 23 G active, it should decode about half as fast as the 10 G sibling
  above.
- Its coding figures do not hold up. It reports 0.381 itself on version 4.0 of
  the terminal benchmark, in a harness of the publisher's choosing, against
  0.253 measured independently on that same version (0.258 on 4.1).

Despite the "Flash" in its name, it is not a small model. It is its predecessor
retrained in NVFP4, with the same 60 layers, 4 KV heads and 128 experts, and the
predecessor's card now names it as successor. Its licence permits commercial use
with a "Built with" notice, and requires written authorization above 20 M USD of
annual revenue.

A fourth, the large sibling of the 95.2 G preview above at 422.1 G with 24.1 G
active, sits in the same place for the same reason. It fits two machines only
through a community GGUF, 233.5 GB against 251 GB; the official 258.3 GB build
and the reference MXFP4 conversion at 255.1 GB both overflow, and the image
projector adds 3.4 GB. Its cache is tiny for its size, 12 KiB per token and 12
GiB for a million tokens, and its agentic coding score of 43 is confirmed by an
independent index. No throughput has been published for it on any class of
hardware. Not recommended either, and a preview: pin the revision.

### 4.3 What does not fit at all

Six entries, and they are in the table on purpose: the wall should be visible,
not guessed at. All six are strong, all six are open, and none of them runs on
two machines — except, for three of them, in 1- or 2-bit builds whose quality
nobody has measured.

A 744 G model with 40 G active needs **365.3 GB in its 4-bit build** against a
251 GB ceiling for two machines, and its 3-bit build at 281.7 GB still
overflows; only a 1-bit build at 216.7 GB and a 2-bit one at 238.6 GB pass, at
a quality nobody has measured. Its card gives 0.882 on a terminal benchmark
inside one coding agent; an independent evaluator measures 0.715 in another
harness, and 0.389 on the benchmark's next version, ahead of the 0731 and 1017
DeepSeek Flash builds (0.187 and 0.318). Its licence is the MIT text plus one
clause: an operator of a hosted model service with more than 10 billion US
dollars of revenue over twelve months must pass the publisher's security review
before commercial use. Its predecessor and its own smaller sibling are plain
MIT — if licence purity matters, pin the older version or take the sibling.

The DeepSeek model of this wall, 763.2 G with 16 G active when decoding and 8 G
in prefill, is **MIT-licensed and does not fit in memory**: its native weights,
with the experts already in FP4, weigh 510.3 GB, and its smallest build, 1-bit
at 233.0 GB, is the one that fits two machines. It also carries the smallest
cache in the catalogue: its publisher states 890 bytes per token, so a million
tokens costs 0.87 GiB. 196 G of its parameters form a conditional-memory table,
and a community quantizer's guide reads that table and part of the experts from
disk, announcing about 92 GB of memory for its 2- and 3-bit builds and 64 GB for
its 1-bit build — with no throughput published for that mode. An independent
evaluator measures it at 0.450 on the newest version of the terminal benchmark,
where its card says 0.611; that card reports Terminal-Bench 4.1, whose scores
compare only with the table's other 4.1 figures. Its family's runnable branch is
the 304 G model of section 4.2.

A code-specialized trillion-parameter model at 595.2 GB is 2.37 times over the
two-machine ceiling, needs five machines for the weights alone, and is
**already in native INT4**. Community GGUFs go lower, but even the 1-bit build
weighs 303.9 GB, still more than two machines hold, and no official checkpoint
exists below INT4. Beyond vLLM and SGLang, its card also lists KTransformers,
which offloads experts to the CPU. Its licence is a near-MIT with a single
display obligation above very large usage thresholds and, notably, no
internal-use restriction at all. Its only independent coding figure is 0.670 on
the terminal benchmark; the 62.0 on the publisher's own code benchmark is
self-reported. And a high-speed variant quoted for its speed **has no published
weights**, so those numbers are not reproducible when self-hosting.

A trillion-parameter multimodal mixture-of-experts with 49 G active, the
largest model its publisher has opened, weighs 634.8 GB in Q4_K_M and 610.0 GB
in its official NVFP4 build. Only a 1-bit build at 233.0 GB would squeeze into
two machines, and no benchmark exists at that level. Its cache shows the latent
rule at scale: of its 72 layers, 9 reuse another layer's cache, so 63 × 576 × 2
bytes = 70.9 KiB per token, inferred from its configuration rather than
measured. Its million tokens is a factor-2048 YaRN from 512 positions, an
unusual recipe not to be read as native. Its 48 on an independent agentic
coding index belongs to version 2.0 of that index; the scores of the two
previews in section 4.2 belong to version 2.1 and do not compare with it. Its
licence, a modified MIT, requires a commercial licence only from operators of a
model-as-a-service.

The first Max-class Qwen with open weights is 2 446 G with 95 G active, and it
stops at the door even in its smallest build. That build is 397.3 GB in 1 bit,
1.6 times two machines; the 4-bit GGUF is 1 310.9 GB, about eleven machines for
the weights alone. Its cache is the instructive part: 23 of its 92 layers are
full-attention, so it costs 92 KiB per token. Its coding figures are
self-reported: 0.866 on the terminal benchmark, run inside a coding agent and
averaged over ten runs. The card heads that column with the name of the hosted
version, so it does not say whether they were measured on the open checkpoint.
The independent 0.888 belongs to that hosted API, which adds vision and a
default million tokens; it is not a figure for the open weights. Its licence
requires a separate agreement for a model-serving or AI-assistant business
above US$50 million of annual revenue, and its thinking mode cannot be
disabled.

Finally, a 2 800 G model with 104 G active weighs 1 561.3 GB across the 96
weight files of its repository. That is 6.22 times two machines, and thirteen
machines for the weights alone. Even with that many machines, about 57 GB would
be read per decoded token, which gives 4.8 tokens per second at 273 GB/s. It is
nonetheless the catalogue's best demonstration of the cache rule at scale. Only
24 of its 93 layers keep a growing cache, so a million tokens costs about 32 GB
of KV, indexer included, for 2 800 billion parameters: the *cache* would fit on
your desk.

It replaces the previous generation, whose card now points to it. The weights
are the same, post-trained further, with gated sparse attention (DSA) in place
of gated latent attention. It ranks fifth, at 0.641, on the independent version
4.1 of the terminal benchmark.

One integration trap from that model is worth knowing even if you never run it,
because it applies to any model of its kind: it always returns a separate
reasoning field that **must be passed back verbatim** in the following turns,
tool calls included. An agent that passes back only the visible content loses
the thread silently — no error, and therefore no diagnosis. The repository's
encoding file has been corrected since publication: download it again before
serving the model.

### Two cross-cutting warnings about identity

**Pin the repository identifier and the revision, not the name.** One publisher
ships eight distinct repositories whose names differ by a version, a date or a
suffix, and the word "Flash" designates a small distilled model at one vendor
and a 300 G+ mixture-of-experts at four others. A configuration pinned by name
will one day resolve to something else.

**Do not trust a leaderboard's "open weights" column.** The one used for this
survey is wrong in at least two places: it marks as closed a model that is
publicly downloadable at 755 GB, and it marks two others as closed although
their publisher ships both. Check that status on the weight repository itself.

<!-- [fr] -->
## 4. Les modèles ouverts

Vingt-neuf entrées. L'ordre répond à la question que pose le lecteur, pas à un
classement : Apertus d'abord, parce que c'est le sujet de ce dépôt ; puis ce qui
**tourne** sur une machine modeste, du plus petit au plus lourd en paramètres
totaux ; puis ce qui **ne tient pas**, du moins gros au plus gros, pour que le
mur se voie au lieu de se deviner.

<!-- PANORAMA:modeles:fr -->
| Nom | Éditeur | Paramètres | Contexte | Licence | Poids | Cache KV/jeton |
|---|---|---|---|---|---|---|
| Apertus-8B-Instruct-2509 | Swiss AI Initiative (EPFL / ETH / CSCS) | 8,05 G dense | 65 536 | Apache-2.0 + USAGE_POLICY | bf16 16,1 Go · FP8 9,1 Go · NVFP4 6,1 Go | 128,0 Kio (2·32·8·128·2) |
| Apertus-70B-Instruct-2509 | Swiss AI Initiative (EPFL / ETH / CSCS) | 70,6 G dense | 65 536 | Apache-2.0 + USAGE_POLICY | 4 bits 39,9 Go · FP8 72,8 Go · bf16 141,2 Go | 320,0 Kio (2·80·8·128·2) |
| Apertus v1.1 Mini (0.5B, 1.5B, 4B) | Swiss AI Initiative (EPFL / ETH / CSCS) | 0,5 / 1,5 / 4 G dense | 4 096 (x3) | Apache-2.0 + USAGE_POLICY | 4B 7,7 Go · 1.5B 3,0 Go · 0.5B 1,1 Go | 96,0 / 32,0 / 20,0 Kio (4B / 1,5B / 0,5B) |
| Apertus-v1.5-8B | Swiss AI Initiative (EPFL / ETH / CSCS) | 8,90 G dense (multimodal) | 262 144 | Apache-2.0 (gated) | bf16 18,4 Go · FP8 11,4 Go · NVFP4 9,0 Go | 128,0 Kio (2·32·8·128·2) |
| Apertus-v1.5-70B | Swiss AI Initiative (EPFL / ETH / CSCS) | 72,0 G dense (multimodal) | 262 144 | Apache-2.0 (gated) | W4A16 43,0 Go · FP8 76,2 Go · bf16 144,6 Go | 320,0 Kio (2·80·8·128·2) |
| Qwen3.5-4B | Alibaba (Qwen) | 4,66 G dense (multimodal) | 262 144 → 1,01 M YaRN | Apache-2.0 | bf16 9,3 Go (8,7 Gio) | 32,0 Kio (2·8·4·256·2) |
| gpt-oss-20b | OpenAI | 20,9 G · act. 3,6 G (MoE) | 131 072 | Apache-2.0 | MXFP4 13,8 Go · GGUF 12,1 Go | 48,0 Kio (2·24·8·64·2) |
| Qwen3.8-27B | Alibaba (Qwen) | 27,8 G dense (multimodal) | 262 144 → 1 M YaRN | Apache-2.0 | Q4 17,6 Go · NVFP4 21,9 Go · FP8 30,9 Go · bf16 55,6 Go | 64,0 Kio (2·16·4·256·2) calc. |
| Nemotron 3.5 Lightning 30B-A3B | NVIDIA | 31,6 G · act. 3,5 G (MoE) | 1 048 576 | OpenMDW-1.1 | Q4_0 18,9 Go · NVFP4 21,6 Go · Q8_0 33,6 Go · bf16 65,8 Go | 6,0 Kio (2·6·2·128·2) |
| Kimi-Linear-48B-A3B-Instruct | Moonshot AI | 49,1 G · act. ~3 G (MoE) | 1 048 576 | MIT | bf16 98,3 Go · Q8_0 52,2 Go · Q4_K_M 30,1 Go | 7,9 Kio (MLA 7·576·2) |
| Qwen4-35B-A3B | Alibaba (Qwen) | 35 G · act. 3 G (MoE) · 56,8 G | 1 048 576 | Apache-2.0 | Q4_K_M 32,9 Go · NVFP4 46,9 Go · FP8 60,2 Go · bf16 113,6 Go | 20,0 Kio (2·10·2·256·2) |
| Nemotron 3.5 Bolt 74B-A9B (24GB) | NVIDIA | 74,9 G · act. ~9 G (MoE) | 262 144 | OpenMDW-1.1 | 2 bits 24,1 Go · GGUF 22,0 Go · bf16 149,8 Go | 8,0 Kio (2·8·2·128·2) |
| Mistral 5 Nano (NemoChonk-Nano-95B-A7B-Preview) | Mistral AI | 95,2 G · act. 6,7 G (MoE) | 1 048 576 | Mistral 5 Ecosystem Open-Weight License | IQ2_M 37,0 Go · MXFP4 59,9 Go · MXFP4+FP8 63,3 Go | 8,0 Kio (2·8·1·256·2) |
| gpt-oss-120b | OpenAI | 116,8 G · act. 5,1 G (MoE) | 131 072 | Apache-2.0 | MXFP4 65,2 Go · GGUF 63,4 Go | 72,0 Kio (2·36·8·64·2) |
| Mistral-Small-4-119B-2603 | Mistral AI | 119 G · act. 6,5 G (MoE) | 8 192 → 1 048 576 YaRN (config) ⚑ 256 K | Apache-2.0 | IQ4_XS 58,1 Go · NVFP4 70,8 Go · FP8 120,9 Go | 22,5 Kio (MLA 36·320·2) |
| Nemotron 3.5 Super VL 120B-A12B | NVIDIA | 124,5 G · act. ~12 G (MoE) | 1 048 576 | OpenMDW-1.1 | Q4_0 72,1 Go · NVFP4 75,0 Go · Q8_0 128,5 Go · bf16 248,9 Go | 8,0 Kio (2·8·2·128·2) |
| Mistral-Medium-3.5-128B | Mistral AI | 127,7 G dense (Devstral Small 2 : 24 G dense) | 262 144 | Modified MIT | Q4_K_M 74,9 Go · FP8 133,6 Go · Devstral Small 2 Q4 15 Go | 352,0 Kio (2·88·8·128·2) |
| Qwen3.8-Flash-Next | Alibaba (Qwen) | 125 G · act. 6 G (MoE) · 180 G | 262 144 → 1 M YaRN | qwen-community-1.0 | IQ4_XS 93,7 Go · NVFP4 132,7 Go · FP8 185,5 Go · bf16 360,0 Go | 24,0 Kio (2·12·2·256·2) |
| MiniMax-M2.7 | MiniMax | 228,7 G · act. 10 G (MoE) | 204 800 (config) | MiniMax M2.7 Non-Commercial License | UD-IQ4_XS 108,4 Go · NVFP4 139,9 Go · FP8 230,1 Go | 248,0 Kio (2·62·8·128·2) |
| DeepSeek-V4-Flash-0731 | DeepSeek | 304,2 G · act. ~13 G (MoE) | 65 536 → 1 M YaRN | MIT | FP4+FP8 166,9 Go · NVFP4 175,6 Go · IQ3_XXS 104,2 Go · IQ2_XXS 90,9 Go | 6,7 Kio ((21·512/4 + 20·512/128 + 21·128/4)·2) |
| GLM-5.3-Flash | Z.ai / Zhipu (zai-org) | 321,3 G · act. 18 G (MoE) | 1 048 576 | MIT | FP8 328,3 Go · NVFP4 204,4 Go · IQ3_XXS 120,4 Go · IQ2_XXS 101,8 Go | 11,0 Kio (MLA 11·512·2) |
| Mistral 5 Flash (NemoChonk-Flash-422B-A24B-Preview) | Mistral AI | 422,1 G · act. 24,1 G (MoE) | 1 048 576 | Mistral 5 Ecosystem Open-Weight License | Q3_K_M 210,6 Go · MXFP4_MOE 233,5 Go · MXFP4+FP8 258,3 Go | 12,0 Kio (2·12·1·256·2) |
| MiniMax-M3.1-Flash | MiniMax | ~428 G · act. ~23 G (MoE) | 1 048 576 | minimax-community | UD-IQ3_XXS 160,0 Go · UD-Q3_K_XL 194,0 Go · NVFP4 250,1 Go | 120,0 Kio (2·60·4·128·2) + 15,0 Kio (60·128·2, inf.) |
| GLM-5.3 | Z.ai / Zhipu (zai-org) | 744 G · act. 40 G (MoE) | 1 048 576 | license:other « glm-5.3 » | IQ1_S 216,7 Go · IQ3_XXS 281,7 Go · IQ4_XS 365,3 Go · FP8 755,6 Go | 87,8 Kio (MLA 78·576·2) |
| DeepSeek-V4.1-Flash-1214 | DeepSeek | 763,2 G · act. 16 G (MoE) | 65 536 → 1 M YaRN | MIT | IQ1_S 233,0 Go · IQ2_XXS 300,5 Go · FP4+FP8 510,3 Go | 0,87 Kio (890 o, FP4) |
| Kimi K2.7-Code | Moonshot AI | 1 000 G · act. 32 G (MoE) | 262 144 | Modified MIT | 595,2 Go (INT4) · UD-IQ1_M 303,9 Go | 68,6 Kio (MLA 61·576·2) |
| Mistral-Large-4-1T-A52B | Mistral AI | ~1 000 G · act. 49 G (MoE) | 512 → 1 048 576 YaRN (config) | Mistral Ecosystem Open-Weight License | IQ1_S 233,0 Go · NVFP4 610,0 Go · Q4_K_M 634,8 Go | 70,9 Kio (MLA 63·576·2, inf.) |
| Qwen3.8-2.4T-A95B | Alibaba (Qwen) | 2 446 G · act. 95 G (MoE) | 262 144 → 1,01 M | qwen3.8-max | UD-Q1_0 397,3 Go · UD-IQ4_XS 1 310,9 Go · FP8 2 496,1 Go | 92,0 Kio (2·23·4·256·2) |
| Kimi K3.1 Pro | Moonshot AI | 2 800 G · act. 104 G (MoE) | 1 048 576 | Kimi K3.1-Pro License (Modified MIT +) | MXFP4 1 561,3 Go · NVFP4 1 605,1 Go · IQ1_S 592,7 Go | 27,0 Kio (MLA 24·576·2) + 3,1 Kio (24·132, inf.) |
<!-- /PANORAMA:modeles:fr -->

### 4.1 La famille Apertus

Cinq entrées, un éditeur, et une séparation nette entre ce qui tourne
aujourd'hui et ce qui ne tourne pas.

**Apertus-8B-Instruct-2509 est celui à épingler pour ce dépôt.** C'est 8 053 338
176 paramètres, dense, 32 couches, 65 536 jetons de contexte, Apache-2.0 et sans
restriction de téléchargement. C'est le seul Apertus vraiment confortable : 15,0
Gio en bf16, sa fenêtre entière sur une machine, et **tous les moteurs du relevé
le servent sans correctif**. En bf16 il ne tient pas sur une carte de 16 Go —
16,1 Go de poids seuls — donc le plancher réaliste est une carte de 24 Go, ou la
version FP8 à 9,1 Go, qui n'est rapide qu'à partir de la capacité de calcul 8.9.
Son gabarit de discussion est le piège : des jetons spéciaux inhabituels plus un
bloc développeur obligatoire, et quand il est mal appliqué les jetons de
contrôle bruts fuient dans les réponses visibles.

Sa licence mérite une phrase soignée. C'est de l'Apache-2.0, mais une politique
d'usage est livrée à côté du fichier de licence, et elle porte une obligation
d'indemnisation et une recommandation de re-télécharger un filtre d'empreintes
deux fois par an. « Apache-2.0, rien d'autre à lire » serait faux.

**Apertus-70B-Instruct-2509 est une autre sorte de machine.** Même famille,
80 couches, même fenêtre de 65 536 jetons, 320 Kio de cache clé-valeur par
jeton — donc sa fenêtre pleine coûte 20 Gio de cache par-dessus les poids. Une
quantification 4 bits tient largement sur une machine à 39,9 Go, mais comme il
est dense il relit tout à chaque jeton : 6,8 jetons par seconde de plafond, 4 à
5 en pratique. En bf16 il ne tient sur aucune machine unique de 128 Go —
131,5 Gio de poids contre un budget utilisable d'environ 115 Gio — et il échoue
même à contexte nul ; deux machines le portent confortablement, à environ
75,8 Gio par nœud.

Trois avertissements sur ses versions, et les trois portent sur des
quantifications communautaires. **Aucune quantification d'aucun Apertus n'est
officielle** — l'éditeur ne livre ni FP8 ni point de contrôle quantifié pour
l'une ou l'autre taille — donc tout ce qui est exploitable sur du matériel
récent est communautaire et non validé par les institutions qui publient. Une
version « 4 bits dynamique » très téléchargée **pèse 114,4 Go et non 40** : son
schéma dynamique a laissé 52,5 G de paramètres en bf16 contre seulement 18,6 Go
de charge utile en 4 bits, et le nom trompe. Et deux dépôts du même auteur,
l'un étiqueté NVFP4 et l'autre NVFP4A16, sont **le même modèle à l'octet près**
à 42,80 Go chacun : ne téléchargez pas les deux.

**La famille Apertus v1.1 Mini — 0,5 B, 1,5 B, 4 B — est la réponse petite
machine, et son contexte est le mur.** Les trois déclarent **4 096 jetons**, et
rien dans leur configuration ne l'étend : le 4 B et le 1,5 B utilisent un type
rotatif par défaut, sans aucun facteur d'échelle. Pour un assistant de code,
4 096 jetons est rédhibitoire. Ce que vous obtenez en échange, c'est que toute
la famille, six dépôts de poids pleins, tient ensemble résidente en 21,8 Gio,
que le cache est un non-sujet à 96 / 32 / 20 Kio par jeton, et que les plafonds
sont de 35,7, 90 puis au-delà de 150 jetons par seconde en descendant les
tailles.

Leurs quantifications portent un piège de plateforme : **neuf des dix
officielles sont des versions MLX**, donc Apple uniquement et mortes sur une
machine ARM à GPU NVIDIA ; la dixième, la seule NVFP4, ne couvre que le modèle
d'un milliard et demi. Et le plus gros Mini n'a **aucune version NVFP4**, ni
officielle ni communautaire.

Une curiosité qui ressemble à une erreur d'empaquetage et n'en est pas : le
dépôt de base du 0,5 B (0,9 Go) est *plus petit* que son jumeau affiné aux
instructions (1,1 Go). L'affiné déclare des embeddings liés dans sa
configuration mais livre une tête de sortie déliée, et la table 131 072 × 1024
fait les 0,3 Go d'écart. Pour toutes les autres paires de la famille, base et
affiné sont identiques à l'octet.

**Apertus v1.5, dans les deux tailles, est restreint, et servi en amont pour le
texte seul.**

D'abord, **les dépôts sont restreints**. L'approbation est automatique au clic,
mais un compte est exigé, ainsi que l'acceptation des politiques d'usage et de
confidentialité et le remplissage d'un champ « société » et d'une adresse de
courriel institutionnelle. Une récupération anonyme de la configuration renvoie
« Access to model … is restricted » — soit un 401 que personne n'attend sur une
machine distante, au milieu d'une installation. Des miroirs sans restriction
existent, et ils contournent la politique que le dépôt officiel exige.

Ensuite, **le modèle multimodal exige encore un fork**. Le registre de vLLM ne
connaît que la classe v1 : la demande de fusion amont du modèle est ouverte
depuis le 31 juillet 2026, sa devancière a été fermée sans fusion, et elle a
manqué la publication 0.35.0 bien qu'approuvée, si bien que la voie de service
officielle reste un fork épinglé livré en image de conteneur pour amd64 et
arm64. La bibliothèque de transformeurs, elle, porte l'architecture depuis
5.24.0, du 21 novembre 2026 — la carte du modèle dit encore le contraire. Le
ticket Ollama est ouvert.

Enfin, **le texte a désormais des voies amont**. llama.cpp convertit et sert le
texte de v1.5 depuis la construction `b12898`, sous la même architecture
`apertus`, et mlx-lm l'a sur sa branche principale depuis le 15 décembre 2026,
dans aucune publication encore. Les deux retirent les tours image et audio,
qu'aucun moteur amont ne sert.

**Tous les GGUF v1.5 ne se valent pas.** Le convertisseur amont garde le
vocabulaire d'entrée entier de 266 752 entrées et range à part le vocabulaire
de sortie de 131 072 ; les GGUF `-text-` antérieurs, faits avant lui, tronquent
le vocabulaire d'entrée à 131 072. Aucun des grands quantificateurs
communautaires n'a publié de GGUF des dépôts officiels, restreints comme ils le
sont, donc convertir soi-même est la voie normale — un affinage de v1.5
converti en amont par l'un d'eux montre toutefois que la chaîne fonctionne.

Ce que v1.5 achète : 262 144 jetons au lieu de 65 536, un créneau plein à 49,1
Gio pour le 8 B, et la seule voie multimodale d'Apertus. Pour le 70 B, les 262
144 pleins ne tiennent sur une machine qu'avec un cache fp8, de 40 Gio. La seule
version communautaire livrée avec des échelles fp8 calibrées pour ce cache y
ajoute 40 Gio de poids, et laisse environ 35 Gio du budget de 115 Gio ; la
version NVFP4 tient avec environ 27 Gio de marge et la version FP8 avec 4, sur
un cache non calibré. L'ironie à voir avant de s'engager est que la version
calibrée est sur le chemin logiciel *le moins* supporté de tous. À noter aussi
qu'une de ses versions NVFP4 n'est pas uniforme : sa propre configuration
déclare un schéma de précision mixte, NVFP4 sur les projections de propagation
avant et FP8 sur l'attention, ce qui explique ses 51,5 Go au lieu d'environ 43.
Le rapport technique explique ce choix : les essais de partenaires qu'il cite
trouvent que le NVFP4 sur l'attention donne des logits NaN sur le 8 B, attribués
au terme quadratique de xIELU, alors que le FP8 W8A8 est quasi sans perte.

**Le rapport technique existe désormais** : arXiv:2610.15542, soumis le 11
octobre 2026, et tous ses chiffres sont auto-déclarés. Code, en pass@1 sans
réflexion : HumanEval 68,8 et MBPP 51,8 pour le 8 B, 70,3 et 61,4 pour le 70 B
(section 6.4). Contexte long : RULER à 256 K donne 50,5 pour le 8 B et 45,6
pour le 70 B, HELMET à 128 K donne 23,1 et 42,1 — la fenêtre pleine est
atteignable, pas également exploitable. La réflexion est un drapeau du gabarit
de discussion, pas un modèle à part. Le 8 B publié est le produit d'une
dernière étape d'alignement sur la charte ; le 70 B publié s'arrête une étape
plus tôt, après l'alignement sur les préférences. Le préentraînement a ajouté 4
T de jetons pour le 8 B et 2 T pour le 70 B. Des points de contrôle de base des
deux tailles, restreints de même, sont publiés depuis le 23 septembre 2026.

### 4.2 Ce qui tourne sur une machine modeste

« Modeste » veut dire ici trois paliers, et la façon honnête de les lire est
par la mémoire dont vous disposez vraiment, pas par le nombre de paramètres.

**Un portable ou un petit serveur — moins de 24 Go.** Les Mini d'Apertus,
l'Apertus 8B en GGUF 4 bits, et un modèle dense de 4,7 G qui est à ce catalogue
pour ce qu'il prouve plutôt que pour ce qu'il fait. Ce modèle documente 1 010
000 jetons à moins de cinq milliards de paramètres sous Apache-2.0 — la même
fenêtre qu'un modèle cinq cents fois plus gros — parce que seules 8 de ses 32
couches sont à attention pleine. L'inversion à regarder, c'est que ses 8,7 Gio
de poids portent 30,8 Gio de cache à cette fenêtre, trois fois et demie
le modèle, et que, étant dense, il plafonne vers 34 jetons par seconde, sans
aucun banc de code publié. Gardez-le pour la démonstration.

Dans ce palier aussi, le petit frère d'une famille spécialisée code : 14 à 15 Go
en 4 bits pour à peu près 12 à 14 jetons par seconde à 0,680 sur un banc de
correctifs auto-déclaré, sous Apache-2.0, avec 160 Kio de cache par jeton. Son
éditeur n'a publié aucun petit successeur, il reste donc le repli défendable
quand on veut un petit modèle de code dédié et une licence propre.

Deux autres entrées occupent le haut de ce palier. L'une est un MoE de 20,9 G à
3,6 G actifs sous Apache-2.0 pur, livré en MXFP4 à 13,8 Go (12,8 Gio) : sa
fenêtre entière de 131 072 jetons ajoute 6,0 Gio de cache, 3,0 Gio avec un
moteur qui gère sa fenêtre glissante, si bien qu'il tient toute cette fenêtre
sur une carte de 24 Go, et vLLM, llama.cpp, Ollama et LocalAI le servent tous.
Son éditeur annonce 0,607 sur un banc de correctifs à l'effort de raisonnement
maximal ; l'échafaudage d'un concurrent lui donne 0,152 sur Terminal-Bench 2.1,
contre 0,246 pour l'hybride au million de jetons du palier suivant. L'autre est
un hybride de 74,9 G à ~9 G actifs dont les experts sont quantifiés en 2 bits,
ce qui le livre à 24,1 Go, 22,0 Go en GGUF : son éditeur mesure 0,510 sur
Terminal-Bench 2.1 pour cette version contre 0,539 en bf16, seul score de tâche
sous 4 bits de ce guide, et auto-déclaré (section 6.3). Sur une carte de 24 Go,
son GGUF laisse moins de 2 Gio au cache ; sur une machine de 128 Go, l'hybride
de 124,5 G du palier suivant le domine.

**Une seule grosse machine — environ 117 Gio utilisables.** C'est là que le
catalogue devient intéressant, et c'est là que la règle des paramètres actifs
fait tout le travail.

Un logement confortable sous Apache-2.0 est un mélange d'experts de 119 G dont
seulement 6,5 G actifs : 65,9 Gio sur une machine en NVFP4, environ 45 Gio
réellement libres après surcoût, et un plafond arithmétique proche de 70 jetons
par seconde. Sa carte conseille 256 K ; sa configuration déclare 1 048 576 par
un YaRN de facteur 128 depuis 8 192. Son cache est latent, 22,5 Kio par jeton :
la fenêtre conseillée coûte 5,6 Gio, et le million de la configuration 22,5
Gio. Toute la fenêtre déclarée tient dans la mémoire restée libre, mais c'est
une extrapolation, à mesurer avant d'y croire. Ses faiblesses sont ailleurs :
aucun score de codage exploitable, puisque ses cartes publient leurs chiffres
en images, et aucune entrée dans la bibliothèque Ollama, donc vLLM ou
llama.cpp.

Un mélange d'experts plus récent du même éditeur, de 95,2 G à 6,7 G actifs et
publié en préversion, pousse la règle du cache plus loin. Sur ses 72
sous-couches, seules 8 sont des couches d'attention creuse à une seule tête
clé-valeur ; 32 sont des couches d'attention linéaire à état fixe. Un jeton
coûte donc 8 Kio et un million de jetons 8 Gio, par-dessus 55,8 Gio pour sa
version MXFP4 de 59,9 Go. Un tiers a mesuré 36,14 jetons par seconde en
décodage et environ 1 046 en préremplissage sur cette classe de matériel, avec
52,6 Gio résidents à 262 144 jetons et trois aiguilles sur trois retrouvées à
253 K. Cette mesure a été faite avec un fork de llama.cpp et une version
MXFP4_MOE plus petite, sans projecteur d'image ni tête multi-jetons. Ses coûts
sont ceux d'une préversion. Aucune version publiée d'un moteur ne la charge :
llama.cpp seulement sur sa branche de développement, et vLLM seulement par le
fork de l'éditeur, qui n'annonce pas ce silicium. Rien n'a été mesuré au-delà
de 253 K. Son chiffre de codage, 31,1 sur un index agentique, vient de la carte
de l'éditeur et ne figure pas sur la page de l'auteur de l'index. Et sa
licence, un MIT modifié, exige une licence séparée pour un service de modèle
hébergé ou au-delà d'un milliard de dollars de revenu sur douze mois. Épinglez
le dépôt et la révision.

La chose la plus rapide réellement vérifiée sur cette classe de matériel est un
MoE de 116,8 G à 5,1 G actifs, livré nativement en MXFP4 à 65,2 Go (60,8 Gio) :
1 956 jetons par seconde en préremplissage, 60,57 en décodage, Apache-2.0, et sa
fenêtre annoncée tient avec de la marge. La moitié de ses 36 couches utilise une
fenêtre glissante de 128 jetons, si bien que ses 131 072 jetons coûtent 9,0 Gio
de cache avec un moteur qui ignore la fenêtre et 4,5 Gio avec un moteur qui la
gère, environ 70 Gio au total au pire. Sa faiblesse est cette même fenêtre : 131
072 jetons, c'est la moitié de ce que demande un agent qui travaille à l'échelle
d'un dépôt, et son éditeur n'a publié aucun modèle généraliste ouvert depuis le
5 août 2025, seulement des classificateurs de sécurité et des travaux de
recherche. Son éditeur annonce 0,624 sur un banc de correctifs à l'effort de
raisonnement maximal, et un concurrent qui le fait tourner dans un autre
échafaudage mesure 0,419 : la section 6.1 en deux chiffres. Périmé comme agent
principal, excellent comme complétion locale rapide et comme appelant d'outils.

Deux modèles hybrides rendent le contexte long presque gratuit en mémoire. L'un
garde 6 couches d'attention sur 52 et coûte 6 Kio par jeton — 6,0 Gio pour ses 1
048 576 jetons — et son éditeur valide ce million sur cette classe de matériel :
26,1 Gio au total avec des poids NVFP4 et un cache bf16, sous une licence
permissive. L'autre est le premier Qwen4 ouvert. Il garde 10 couches à attention
pleine sur 40, à 20 Kio par jeton, et ses 1 048 576 jetons sont **natifs** : sa
configuration ne porte aucune entrée YaRN. La fenêtre entière coûte 20,0 Gio de
cache bf16, 76 Gio au total avec ses poids FP8. Ces 20 Kio sont un plancher :
l'indexeur de l'attention creuse garde un petit cache de clés à lui, que
l'éditeur ne chiffre pas. Les deux ont leur réserve. Le premier est un codeur
modeste, 0,24 sur un banc de terminal indépendant, et sur ce matériel ses poids
NVFP4 passent par des noyaux W4A16 à poids seuls plutôt que par le FP4 natif ;
il remplace un prédécesseur de géométrie identique, que la même mesure
indépendante place à 0,07 et qui a quitté le tableau. Le second s'appelle 35B et
pèse 56,8 G, parce qu'une table n-gram de 20 G s'ajoute aux experts, et le
servir avec vLLM demande une version qui n'est pas encore publiée au moment de
ce relevé ; llama.cpp et Ollama le chargent déjà.

Sur une machine de classe GB10, la recette vLLM de ce Qwen4 sert le point de
contrôle FP8 avec `--gpu-memory-utilization 0.75` et un cache clé-valeur fp8,
ce qui ramène le cache à 10 Gio à un million de jetons. Elle exige aussi un
pilote R595 ou plus récent pour l'encodeur visuel. La recette place 39,7 Go de
poids sur le GPU et la table n-gram de 20,5 Go en mémoire hôte. En mémoire
unifiée, les deux puisent dans la même réserve, donc les totaux ci-dessus
tiennent toujours. Son tokenizer de référence exige `trust_remote_code`, et son
raisonnement est conservé d'un tour à l'autre par défaut : repassez
`reasoning_content`, comme l'explique la section 4.3 pour un autre modèle.

Le plus gros Qwen qui tienne sur une machine est un hybride de 125 G à 6 G
actifs : 87,3 Gio de poids en GGUF 4 bits, plus 12,0 Gio de cache fp8 à 1 048
576 jetons. Un cache bf16 porte le total à 111,3 Gio, trop serré une fois
les activations et les graphes comptés : passez le cache en fp8. Il porte **le
meilleur score de terminal indépendant de tout ce qui tient sur une machine**,
0,861. Son premier coût est une licence maison. Contrairement à ses frères sous
Apache-2.0, elle exige un accord séparé pour toute activité commerciale de
service de modèle ou d'assistant IA, quel que soit le revenu ; l'usage interne
en est exempté. Son second coût : son million de jetons est une extrapolation
YaRN depuis 262 144, dont le Qwen4 de 35 G ci-dessus n'a plus besoin.

Un hybride de 124,5 G à ~12 G actifs tient lui aussi un million de jetons sur
une machine, et nativement : sa configuration déclare 1 048 576 et son éditeur
valide cette portée sur cette classe de matériel. Des poids NVFP4 de 75,0 Go
plus 8,0 Gio de cache bf16 font 77,8 Gio au total, et il lit le texte, l'image
et la vidéo. Tous ses chiffres de codage sont ceux de l'éditeur (0,628 sur
Terminal-Bench 2.1 pour la version NVFP4), et la table comparative de l'éditeur
lui-même, en bf16, place l'hybride de 125 G ci-dessus à 0,858 contre 0,607 sur
ce banc. Sa recette pour ce matériel demande une image nightly du moteur, une
seule séquence et `--gpu-memory-utilization 0.75`. Il remplace la génération
précédente de même géométrie de langage, plus lourde en NVFP4 à 80,3 Go.

Le frère dense de 27 G du Qwen de 125 G mérite sa propre phrase, parce qu'il
enseigne la règle. Il frappe très au-dessus de sa taille : 0,798 sur le banc de
terminal indépendant, là où sa propre carte annonce 0,730. Toutes ses
quantifications tiennent sans effort. Son attention est hybride elle aussi :
seules 16 de ses 64 couches sont à attention pleine, si bien que toute sa
fenêtre native coûte 16 Gio de cache. Et il est **disqualifié sur le débit quand
même**. Son quasi-jumeau a été mesuré à 12,63 jetons par seconde sur un nœud,
sous la vitesse interactive confortable, parce que dense veut dire que les 27,8
G sont lus à chaque jeton. Son meilleur emploi est celui de relecteur de qualité
en bf16 pendant qu'un modèle creux rapide fait le gros du travail.

Un modèle de recherche de 49 G tient confortablement à 98,3 Go en bf16, avec
environ 3 G actifs et un plafond proche de 90 jetons par seconde. Seules 7 de
ses 27 couches sont à attention latente ; les 20 autres sont linéaires (KDA) et
gardent un état de taille fixe au lieu d'un cache qui croît. Son million de
jetons est donc natif : les couches latentes ne portent aucun encodage
positionnel, si bien qu'il n'y a pas d'étirement YaRN. Ce million coûte 7,9 Gio
de cache, plus un état récurrent constant d'environ 40 Mio par séquence. Ses
chiffres sont tous auto-déclarés : 45,7 en LiveCodeBench v6 pour le code, et
94,8 au RULER à un million de jetons. llama.cpp le charge, et des GGUF
communautaires le ramènent à 30,1 Go en 4 bits. Gardez-le pour ce qu'il
démontre : l'attention linéaire se dégrade *gracieusement*, et gagne des rangs
quand la portée évaluée s'étend.

Un MoE de 229 G à 10 G actifs tient sur une machine **pour ses poids
seulement**. Sa version 4 bits pèse 108,4 Go. Les quelque 14 Gio qui restent du
budget de 115 Gio achètent environ 59 K jetons d'un cache qui coûte 248 Kio par
jeton. C'est moins d'un tiers de sa propre fenêtre de 204 800 jetons, dont le
coût plein est de 48,4 Gio en bf16 et de 24,2 Gio en fp8. Deux autres faits
pèsent sur lui. D'abord, sa licence est **non commerciale** : tout usage
commercial exige l'autorisation écrite préalable de l'éditeur. L'étiquette «
Modified MIT » qui circule vient de la carte d'une quantification communautaire,
pas de l'éditeur. Ensuite, le 0,802 de SWE-bench Verified souvent cité sous son
nom est le chiffre auto-déclaré de son prédécesseur. Au banc de terminal
indépendant, il fait 0,487.

**Aucun modèle dont l'éditeur désigne un successeur ne reste au tableau, hormis
Apertus 2509, gardé exprès.** Deux MoE Qwen de 35 G plus anciens l'ont quitté :
le modèle Qwen4 ci-dessus a exactement leur géométrie d'attention — 40 couches,
dont 10 pleines, 2 têtes clé-valeur de 256 — donc les mêmes 20 Kio par jeton, et
leur arithmétique de contexte se reporte telle quelle, avec un million natif à
la place d'un million YaRN. Un modèle de code dense de 123 G l'a quitté aussi,
remplacé par le successeur que désigne son éditeur.

Ce successeur, un modèle *dense* multimodal de 128 G, est désormais la ligne de
code de son éditeur, qui le désigne comme successeur de tous ses modèles de code
antérieurs : 0,776 sur un banc de correctifs auto-déclaré contre 0,722 pour le
modèle dense de 123 G qu'il remplace, bâti sur la même trame de 88 couches.
C'est l'illustration parfaite de la règle : il tient sur une machine à 74,9 Go
en 4 bits, et il est disqualifié quand même par un plafond arithmétique de 3,6
jetons par seconde. Une mesure communautaire sur cette classe de matériel, avec
des poids NVFP4 et une tête de décodage spéculatif à 16 K de contexte, va
d'environ 2,8 jetons par seconde en mathématiques à 9,1 sur du code long. Son
cache est le plus cher du catalogue, 352 Kio par jeton : la fenêtre pleine de
262 144 jetons coûte 88 Gio en bf16, plus que les poids. Après une version 4
bits, les quelque 47 Gio qui restent sur une machine achètent environ 140 K
jetons en bf16 ; seul un cache fp8 tient la fenêtre entière. Sa licence est un
MIT modifié qui n'accorde aucun droit au-delà de 20 millions de dollars de
revenu mensuel consolidé. Les GGUF produits avant une correction de sa
configuration dégradent le long contexte, vérifiez donc la date du fichier. **«
Ça rentre » n'est pas un critère.**

**Deux machines — environ 251 Go.** Quatre modèles méritent ce palier, et les
deux premiers atteignent désormais une seule machine sous quatre bits. L'un est
un MoE de 304 G à 13 G actifs sous MIT, et c'est **la seule entrée mesurée sur
deux machines de cette classe reliées en direct** : 52,87 jetons par seconde en
décodage. Un évaluateur indépendant le mesure à 0,670 sur un banc de terminal où
sa carte annonce 0,827. Son cache est compressé dans le sens de la séquence
(section 2.1), 6,7 Kio par jeton, donc sa version 3 bits à 97,1 Gio tient la
fenêtre entière d'un million de jetons sur une machine, 103,8 Gio au total — à
une qualité que personne n'a mesurée. Ses autres coûts sont honnêtes : son délai
jusqu'au premier jeton à 131 K a été mesuré à 89,36 s, et son million de jetons
est un étirement YaRN de facteur 16 depuis une base entraînée à 64 K — visez 128
à 256 K comme fenêtre de travail.

L'autre est un MoE multimodal de 321 G à 18 G actifs, MIT lui aussi, et c'est
l'illustration la plus nette de la section 6.1 : le même évaluateur indépendant
le place 4,1 points **sous** le précédent sur une version du banc de terminal
(0,629 contre 0,670), et deux fois plus haut sur la version suivante (0,374
contre 0,187). Sa configuration donne 11 couches à attention latente sur 45, les
34 autres étant des couches linéaires à état fixe, d'où 11,0 Kio par jeton. Sa
version 3 bits à 112,1 Gio laisse environ 2,9 Gio du budget de 115 Gio, soit à
peu près 275 K jetons de cache bf16 ; sa version 2 bits à 94,9 Gio tient le
million entier. Une mesure publiée sur une seule machine donne 17,72 jetons par
seconde en décodage à concurrence 1, dans une version 2 bits avec un contexte de
65 536 jetons. Lisez la section 6.3 avant de prendre l'un ou l'autre chemin.

Un troisième, à ~428 G dont ~23 G actifs, est le premier point de contrôle de sa
famille dont les experts sont *entraînés* en NVFP4 plutôt que quantifiés après
coup. La version officielle pèse 250,1 Go : elle remplit deux machines et ne
laisse rien au cache. Même sa version 1 bit, à 129,4 Go, dépasse une machine.
Seules des versions 3 bits communautaires laissent de la place sur deux machines
:
- À 160,0 Go, une fenêtre pleine d'un million de jetons tient dans un cache fp8.
  Ce cache prend environ 72,5 Go à quelque 67,5 Kio par jeton en fp8 (135 Kio en
  bf16, dont 15 Kio de clé d'index inférée de la configuration).
- À 194,0 Go, la version tient sur deux machines, mais pas avec cette fenêtre.

Les deux versions sont sur le chemin non mesuré de la section 6.3. Le modèle
n'est **pas recommandé**, pour deux raisons :
- À 23 G actifs, il devrait décoder environ deux fois moins vite que le frère à
  10 G ci-dessus.
- Ses chiffres de code ne tiennent pas. Il déclare lui-même 0,381 sur la version
  4.0 du banc de terminal, dans un échafaudage choisi par l'éditeur, contre
  0,253 mesuré de façon indépendante sur cette même version (0,258 en 4.1).

Malgré le « Flash » de son nom, ce n'est pas un petit modèle. C'est son
prédécesseur réentraîné en NVFP4, avec les mêmes 60 couches, 4 têtes KV et 128
experts, et la carte du prédécesseur le désigne désormais comme successeur. Sa
licence permet l'usage commercial avec une mention « Built with », et exige une
autorisation écrite au-delà de 20 M USD de revenus annuels.

Un quatrième, le grand frère de la préversion de 95,2 G ci-dessus, à 422,1 G
dont 24,1 G actifs, se range au même endroit pour la même raison. Il ne tient
sur deux machines que par un GGUF communautaire, 233,5 Go contre 251 Go ; la
version officielle de 258,3 Go et la conversion MXFP4 de référence à 255,1 Go
débordent toutes deux, et le projecteur d'image ajoute 3,4 Go. Son cache est
minuscule pour sa taille, 12 Kio par jeton et 12 Gio pour un million de jetons,
et son score de codage agentique de 43 est confirmé par un index indépendant.
Aucun débit n'a été publié pour lui, sur aucune classe de matériel. Pas
recommandé non plus, et c'est une préversion : épinglez la révision.

### 4.3 Ce qui ne tient pas du tout

Six entrées, et elles sont au tableau exprès : le mur doit se voir, pas se
deviner. Les six sont forts, les six sont ouverts, et aucun ne tourne sur deux
machines — sauf, pour trois d'entre eux, en versions 1 ou 2 bits dont personne
n'a mesuré la qualité.

Un modèle de 744 G à 40 G actifs demande **365,3 Go dans sa version 4 bits**
contre un plafond de 251 Go pour deux machines, et sa version 3 bits à 281,7 Go
déborde encore ; seules une version 1 bit à 216,7 Go et une version 2 bits à
238,6 Go y passent, à une qualité que personne n'a mesurée. Sa carte annonce
0,882 sur un banc de terminal dans un agent de code précis ; un évaluateur
indépendant mesure 0,715 dans un autre échafaudage, et 0,389 sur la version
suivante du banc, devant les versions 0731 et 1017 des DeepSeek Flash (0,187 et
0,318). Sa licence est le texte du MIT plus une clause : l'opérateur d'un
service de modèle hébergé dont le chiffre d'affaires dépasse 10 milliards de
dollars américains sur douze mois doit passer la revue de sécurité de l'éditeur
avant tout usage commercial. Son prédécesseur et son propre petit frère sont en
MIT pur — si la pureté de licence compte, épinglez la version antérieure ou
prenez le frère.

Le modèle DeepSeek de ce mur, 763,2 G dont 16 G actifs en décodage et 8 G en
préremplissage, est **sous licence MIT et ne tient pas en mémoire** : ses poids
natifs, aux experts déjà en FP4, pèsent 510,3 Go, et sa plus petite version, 1
bit à 233,0 Go, est celle qui tient sur deux machines. Il porte aussi le plus
petit cache du catalogue : son éditeur annonce 890 octets par jeton, donc un
million de jetons coûte 0,87 Gio. 196 G de ses paramètres forment une table de
mémoire conditionnelle, et le guide d'un quantificateur communautaire lit cette
table et une partie des experts depuis le disque, en annonçant environ 92 Go de
mémoire pour ses versions 2 et 3 bits et 64 Go pour sa version 1 bit — sans
aucun débit publié pour ce mode. Un évaluateur indépendant le mesure à 0,450 sur
la version la plus récente du banc de terminal, là où sa carte annonce 0,611 ;
cette carte rapporte Terminal-Bench 4.1, dont les scores ne se comparent qu'aux
autres chiffres 4.1 du tableau. La branche exécutable de sa famille est le
modèle de 304 G de la section 4.2.

Un modèle spécialisé code de mille milliards de paramètres à 595,2 Go dépasse
de 2,37 fois le plafond de deux machines, exige cinq machines pour les poids
seuls, et il est **déjà en INT4 natif**. Des GGUF communautaires descendent
plus bas, mais même la version 1 bit pèse 303,9 Go, toujours plus que ce que
tiennent deux machines, et aucun point de contrôle officiel n'existe sous
l'INT4. Outre vLLM et SGLang, sa carte cite aussi KTransformers, qui déporte
les experts sur le processeur. Sa licence est un quasi-MIT avec une seule
obligation d'affichage au-delà de seuils d'usage très élevés et, fait notable,
aucune restriction d'usage interne. Son seul chiffre de code indépendant est
0,670 au banc de terminal ; le 62,0 sur le banc de code de l'éditeur est
auto-déclaré. Et une variante à haute vitesse citée pour sa rapidité **n'a
aucun poids publié**, donc ces chiffres ne sont pas reproductibles en
auto-hébergement.

Un mélange d'experts multimodal de mille milliards de paramètres à 49 G actifs,
le plus gros modèle que son éditeur ait ouvert, pèse 634,8 Go en Q4_K_M et
610,0 Go dans sa version NVFP4 officielle. Seule une version 1 bit de 233,0 Go
entrerait sur deux machines, et aucun banc n'existe à ce niveau. Son cache
montre la règle latente à grande échelle : sur ses 72 couches, 9 réutilisent le
cache d'une autre, donc 63 × 576 × 2 octets = 70,9 Kio par jeton, inféré de sa
configuration et non mesuré. Son million de jetons est un YaRN de facteur 2048
depuis 512 positions, une recette inhabituelle à ne pas lire comme du natif.
Son 48 sur un index de codage agentique indépendant appartient à la version 2.0
de cet index ; les scores des deux préversions de la section 4.2 appartiennent
à la version 2.1 et ne s'y comparent pas. Sa licence, un MIT modifié, n'exige
une licence commerciale que des exploitants d'un modèle servi comme service.

Le premier Qwen de classe Max à poids ouverts compte 2 446 G dont 95 G actifs,
et il reste à la porte même dans sa plus petite version. Celle-ci pèse 397,3 Go
en 1 bit, 1,6 fois deux machines ; le GGUF 4 bits pèse 1 310,9 Go, environ onze
machines pour les poids seuls. Son cache est la partie instructive : 23 de ses
92 couches sont à attention pleine, il coûte donc 92 Kio par jeton. Ses
chiffres de codage sont auto-déclarés : 0,866 sur le banc de terminal, mesuré
dans un agent de code en moyenne sur dix passes. La carte titre cette colonne
du nom de la version hébergée, si bien qu'elle ne dit pas s'ils ont été mesurés
sur le point de contrôle ouvert. Le 0,888 indépendant appartient à cette API
hébergée, qui ajoute la vision et un million de jetons par défaut ; ce n'est
pas un chiffre des poids ouverts. Sa licence exige un accord séparé pour une
activité de service de modèle ou d'assistant IA au-delà de 50 millions de
dollars US de revenus annuels, et son mode de réflexion ne se désactive pas.

Enfin, un modèle de 2 800 G à 104 G actifs pèse 1 561,3 Go sur les 96 fichiers
de poids de son dépôt. C'est 6,22 fois deux machines, et treize machines pour
les poids seuls. Même avec autant de machines, environ 57 Go seraient lus par
jeton décodé, soit 4,8 jetons par seconde à 273 Go/s. Il n'en est pas moins la
meilleure démonstration du catalogue sur la règle du cache à grande échelle.
Seules 24 de ses 93 couches gardent un cache qui croît, donc un million de
jetons coûte environ 32 Go de cache, indexeur compris, pour 2 800 milliards de
paramètres : le *cache*, lui, tiendrait sur votre bureau.

Il remplace la génération précédente, dont la carte pointe désormais vers lui.
Les poids sont les mêmes, post-entraînés plus loin, avec une attention creuse à
porte (DSA) à la place de l'attention latente à porte. Il se classe cinquième,
à 0,641, sur la version 4.1 indépendante du banc de terminal.

Un piège d'intégration de ce modèle vaut la peine d'être connu même si vous ne
le lancez jamais, parce qu'il vaut pour tout modèle de ce genre : il renvoie
toujours un champ de raisonnement séparé, qu'il **faut repasser tel quel** dans
les tours suivants, appels d'outils inclus. Un agent qui ne repasse que le
contenu visible perd le fil silencieusement — sans erreur, et donc sans
diagnostic. Le fichier d'encodage de son dépôt a été corrigé depuis la
publication : téléchargez-le de nouveau avant de servir le modèle.

### Deux avertissements transversaux sur l'identité

**Épinglez l'identifiant de dépôt et la révision, pas le nom.** Un éditeur
livre huit dépôts distincts dont les noms ne diffèrent que par une version, une
date ou un suffixe, et le mot « Flash » désigne un petit modèle distillé chez
un fournisseur et un mélange d'experts de plus de 300 G chez quatre autres. Une
configuration épinglée par le nom résoudra un jour vers autre chose.

**Ne croyez pas la colonne « poids ouverts » d'un classement.** Celle qui a
servi à ce relevé est fausse en au moins deux endroits : elle marque comme
fermé un modèle publiquement téléchargeable à 755 Go, et elle en marque deux
autres comme fermés alors que leur éditeur publie les deux. Vérifiez ce statut
sur le dépôt de poids lui-même.

<!-- [en] -->
## 5. Resources — what a class of machine actually holds

### 5.1 Nameplate memory is not usable memory

The number on the box is not the number a model gets.

**On a unified-memory Linux machine, a 128 GB nameplate reports about
117 GiB**, and the survey budgets **115 GiB** once activations, the accelerator
context, fragmentation and the prefill buffer are counted. The difference is
not academic: one model's FP8 build measures **116.1 GiB against 117 usable**,
which leaves not one gigabyte for any of those four, and it must be treated as
**not fitting** even though the arithmetic says it does by a hair.

**On macOS, the system reserves about a quarter of the unified memory.** A
256 GB machine offers roughly 192 GB to a model until `sudo sysctl
iogpu.wired_limit_mb=237568` raises it to about 232 GB. One more constraint on
that platform: its matrix accelerators cover FP16 and INT8 but **not BF16** —
convert to 4-bit or 8-bit, never to bf16.

**On a discrete GPU, the card is the budget and there is no borrowing.** The
Apertus 8B in bf16 is 16.1 GB of weights alone, so it does not fit a 16 GB
card; 24 GB is the real floor, or an FP8 build at 9.1 GB.

### 5.2 What each class holds

| Machine | Usable budget | What it holds |
|---|---|---|
| Laptop, 16 GB unified | ~12 GB | the Apertus Minis, and the Apertus 8B in 4-bit — measured at 21.5 tok/s for a 4.7 GB peak, and 32.1 tok/s for 2.9 GB on the 4 B |
| GPU card, 16 GB | 16 GB | an 8 B in FP8 (9.1 GB), not in bf16 |
| GPU card, 24 GB | 24 GB | an 8 B in bf16, the real floor for full-precision serving; a 20.9 G MXFP4 MoE with its full 131 072-token window |
| One unified machine, 128 GB | ~115-117 GiB | a 65.2 GB MXFP4 MoE with its full window; a 70.8 GB NVFP4 MoE with ~45 GiB free; a 75.0 GB NVFP4 hybrid with a million tokens of bf16 cache; a 93.7 GB build with a million tokens of fp8 cache; a 3-bit 304 G MoE with its full million-token window (103.8 GiB); a 4-bit 70 B with its full window |
| Two linked machines | ~251 GB | a 175.6 GB NVFP4 MoE; a 4-bit build of a 321 G model; 1-bit builds of the 744 G, 763 G and ~1 000 G multimodal models (216.7, 233.0 and 233.0 GB), quality unmeasured; and nothing at 365 GB or above in 4 bits |

Every figure in that table is derived from verified file sizes plus the
measured overheads above. **None of it is a vendor specification.**

### 5.3 Linking two machines aggregates capacity, not bandwidth

This is the part that disappoints people.

Two machines hold twice the weights. They do **not** decode twice as fast, and
under some engines they decode *more slowly*.

What is measured: one MoE decodes at **52.87 tokens per second across two
directly linked machines**, which is about 73 % of what carrying the
single-machine estimate over would predict. The interconnect between them moves
about 10.2 GB/s, and how a large mixture-of-experts with expert parallelism
scales across it is **not measured** at all.

What is measured on the other side: llama.cpp's back-to-back transport is plain
TCP with no RDMA, and it **gets slower as nodes are added** — 20.4, then 17.2,
then 15.2 tokens per second at one, two and four nodes. The opposite was also
observed, 1.8 rising to 12.5 tokens per second going from one ARM box to two —
but there the single node was out of memory, so the second machine was buying
capacity, not speed.

**Nothing in the survey settles the case that actually decides**: the model
fits on one machine, and you add a second. Until someone measures that, treat a
second machine as capacity.

On Apple hardware the sharing story is better in kind: tensor parallelism —
the mode that genuinely speeds decoding, unlike pipeline parallelism — is the
default over a Thunderbolt 5 RDMA transport with an announced latency under
50 µs. It is still per-model, and it silently falls back to pipeline when the
machine count does not divide the model's dimensions.

### 5.4 Disk, and the margin

Disk is the easy half, and the rule is the one a community quantizer states:
**the size of the quantization, plus one to two gigabytes of margin.** A
download writes intermediate files and an engine writes a service file.

One conversion case is much worse than that rule, and the menu warns before
starting: converting a 70 B to a 4-bit Apple build downloads the
full-precision weights first, so it asks for about 175 GB of free space to
produce 41 GB.

### 5.5 Before concluding that a model is slow

The one measurement that anchors every throughput estimate in this guide — 61 %
of the theoretical ceiling — was taken with a specific kernel, driver and CUDA
version. Without the right kernel option, the same model's **load time goes
from 22 s to 104 s**. Before concluding that a model is slow on your machine,
check that the kernel, the driver and the toolkit match the ones the published
measurements used.

<!-- [fr] -->
## 5. Ressources — ce qu'une classe de machine tient vraiment

### 5.1 La mémoire annoncée n'est pas la mémoire utilisable

Le nombre inscrit sur la boîte n'est pas celui qu'obtient un modèle.

**Sur une machine Linux à mémoire unifiée, une plaque de 128 Go rapporte
environ 117 Gio**, et le relevé budgète **115 Gio** une fois comptés les
activations, le contexte de l'accélérateur, la fragmentation et le tampon de
préremplissage. L'écart n'est pas théorique : la version FP8 d'un modèle mesure
**116,1 Gio contre 117 utilisables**, ce qui ne laisse pas un gigaoctet pour
aucun des quatre, et elle est à traiter comme **ne tenant pas**, même si
l'arithmétique dit le contraire d'un cheveu.

**Sur macOS, le système réserve environ un quart de la mémoire unifiée.** Une
machine de 256 Go n'en offre qu'environ 192 Go à un modèle jusqu'à ce que
`sudo sysctl iogpu.wired_limit_mb=237568` la porte à ~232 Go. Une contrainte de
plus sur cette plateforme : ses accélérateurs matriciels couvrent FP16 et INT8
mais **pas BF16** — convertissez en 4 ou 8 bits, jamais en bf16.

**Sur un GPU discret, la carte est le budget et on n'emprunte pas.** L'Apertus
8B en bf16 fait 16,1 Go de poids seuls, donc il ne tient pas sur une carte de
16 Go ; 24 Go est le vrai plancher, ou une version FP8 à 9,1 Go.

### 5.2 Ce que tient chaque classe

| Machine | Budget utilisable | Ce qu'elle tient |
|---|---|---|
| Portable, 16 Go unifiés | ~12 Go | les Mini d'Apertus, et l'Apertus 8B en 4 bits — mesuré à 21,5 jet/s pour un pic de 4,7 Go, et 32,1 jet/s pour 2,9 Go sur le 4 B |
| Carte GPU, 16 Go | 16 Go | un 8 B en FP8 (9,1 Go), pas en bf16 |
| Carte GPU, 24 Go | 24 Go | un 8 B en bf16, le vrai plancher pour servir en pleine précision ; un MoE MXFP4 de 20,9 G avec sa fenêtre entière de 131 072 jetons |
| Une machine unifiée, 128 Go | ~115-117 Gio | un MoE MXFP4 de 65,2 Go avec sa fenêtre entière ; un MoE NVFP4 de 70,8 Go avec ~45 Gio libres ; un hybride NVFP4 de 75,0 Go avec un million de jetons de cache bf16 ; une version de 93,7 Go avec un million de jetons de cache fp8 ; un MoE de 304 G en 3 bits avec sa fenêtre entière d'un million de jetons (103,8 Gio) ; un 70 B en 4 bits avec sa fenêtre pleine |
| Deux machines reliées | ~251 Go | un MoE NVFP4 de 175,6 Go ; une version 4 bits d'un modèle de 321 G ; les versions 1 bit des modèles de 744 G, 763 G et ~1 000 G multimodal (216,7, 233,0 et 233,0 Go), qualité non mesurée ; et rien à 365 Go ou au-dessus en 4 bits |

Tout chiffre de ce tableau est dérivé de tailles de fichiers vérifiées plus les
surcoûts mesurés ci-dessus. **Rien de tout cela n'est une spécification
d'éditeur.**

### 5.3 Relier deux machines agrège la capacité, pas la bande passante

C'est la partie qui déçoit.

Deux machines tiennent deux fois les poids. Elles ne décodent **pas** deux fois
plus vite, et sous certains moteurs elles décodent *moins* vite.

Ce qui est mesuré : un MoE décode à **52,87 jetons par seconde sur deux
machines reliées en direct**, soit environ 73 % de ce que prédirait le report
de l'estimation « une machine ». Le lien entre elles déplace environ 10,2 Go/s,
et la façon dont un gros mélange d'experts à parallélisme d'experts s'y met à
l'échelle n'est **pas mesurée** du tout.

Ce qui est mesuré de l'autre côté : le transport dos à dos de llama.cpp est du
TCP nu, sans RDMA, et il **ralentit quand on ajoute des nœuds** — 20,4, puis
17,2, puis 15,2 jetons par seconde à un, deux et quatre nœuds. L'inverse a
aussi été observé, 1,8 montant à 12,5 jetons par seconde en passant d'un
boîtier ARM à deux — mais là le nœud unique débordait de mémoire, donc la
seconde machine achetait de la capacité, pas de la vitesse.

**Rien dans le relevé ne tranche le cas qui décide vraiment** : le modèle tient
sur une machine, et on en ajoute une seconde. Tant que personne ne l'a mesuré,
traitez une deuxième machine comme de la capacité.

Sur le matériel Apple, le partage est meilleur par nature : le parallélisme de
tenseurs — le mode qui accélère vraiment le décodage, contrairement au
pipeline — est le défaut, sur un transport RDMA Thunderbolt 5 à une latence
annoncée sous 50 µs. Il reste par modèle, et il retombe silencieusement sur du
pipeline quand le nombre de machines ne divise pas les dimensions du modèle.

### 5.4 Le disque, et la marge

Le disque est la moitié facile, et la règle est celle qu'énonce un
quantificateur communautaire : **la taille de la quantification, plus une à
deux marges de gigaoctet.** Un téléchargement écrit des fichiers
intermédiaires, et un moteur écrit un fichier de service.

Un cas de conversion est bien pire que cette règle, et le menu prévient avant
de commencer : convertir un 70 B vers une version 4 bits d'Apple télécharge
d'abord les poids en pleine précision, et demande donc environ 175 Go de place
libre pour en produire 41.

### 5.5 Avant de conclure qu'un modèle est lent

La seule mesure qui ancre toutes les estimations de débit de ce guide — 61 % du
plafond théorique — a été prise avec un noyau, un pilote et une version de CUDA
précis. Sans la bonne option de noyau, le **temps de chargement du même modèle
passe de 22 s à 104 s**. Avant de conclure qu'un modèle est lent sur votre
machine, vérifiez que le noyau, le pilote et la trousse à outils correspondent
à ceux des mesures publiées.

<!-- [en] -->
## 6. Strengths and weaknesses, honestly

### 6.1 A benchmark score is inseparable from its harness

This is the single most important caveat about every coding number in this
guide, and it is not a hedge.

**One publisher measured a 3.6-point spread for one unchanged model across two
harnesses** — 79.7 against 76.1 — and published both. That spread is as large
as the gap that separates the top open models from each other. Nothing about
the model changed; the scaffolding around it did.

The harnesses in play are not comparable either. One publisher measures inside
a specific coding agent at maximum reasoning effort, with six-hour timeouts,
averaged over three runs. Another measures in an unpublished "minimal mode"
harness of its own. A third reports the better of two harnesses. A fourth ran
its own house harness while quoting competitors measured in someone else's —
and a secondary source reports that model three points lower in an independent
harness than its card claims.

**No card figure will be reproduced with different scaffolding.** When this
guide writes "independent", it means a third party ran the model; when it
writes "self-reported", it means the publisher did. The module's `codage` field
carries that word for every model that has one.

**An aggregator's score is not an independent one.** One widely quoted coding
leaderboard republishes the publishers' own figures: its page lists 0 verified
results against 62 self-reported. The catalogue therefore marks its figures
self-reported, as it does a model card's, and keeps "independent" for evaluators
that run the models themselves. For the five models of this guide that one such
evaluator has measured on the same version of the terminal benchmark as their
card, the card stands 13 to 21 points above the independent figure; for the two
that a second evaluator measured, the card is level with it or below it. Either
gap mixes the harness and the evaluation conditions, and neither number says
which part is which. The first evaluator also archives a benchmark version once
the next one ships, so a score is dated by its version as much as by its
harness.

### 6.2 SWE-bench Verified no longer discriminates

It is saturated at 0.950, and the major laboratories have stopped reporting it:
only three entries here still publish it, from **0.607 to 0.776**, all
self-reported. A benchmark that the strongest models have saturated has stopped
carrying information at the top.

The terminal-agency benchmark spreads this table's models from **0.24 to 0.861**
on version 2.1, counting independent measurements only. If you must choose on
one number, choose on that one — and then read section 6.1 again, because that
number has a harness too.

Three versions of that benchmark now sit side by side in the `codage` column and
its prose, 2.1, 4.0 and 4.1, and **their scores do not compare**. Version 4.x is
a different, newer task set, scored on a different scale, and 4.0 and 4.1 differ
from each other as well. Compare two models only on the same version, and read
the version before the number.

### 6.3 Sub-4-bit quality loss is unmeasured, exactly where it matters

Two of the strongest models here fit on **one** machine if you take them below
four bits: one in 3 bits at 104.2 GB with its full million-token window, the
other in 3 bits at 120.4 GB or in 2 bits at 101.8 GB. Both are tempting, and
**no published benchmark replays either model at that level**.

One publisher has measured its own 2-bit build of another model: 0.510 against
0.539 in bf16 on Terminal-Bench 2.1, 0.03 lost. That is one self-reported data
point on one model, and it says nothing about the two builds above.

The reason to be careful is the *shape* of the degradation rather than its
size. Agentic degradation is vicious and invisible: the JSON of tool calls
deforms, long plans lose their coherence — while perplexity barely moves. The
usual quick check will tell you nothing is wrong.

Prefer a 4-bit build on two machines to a 2- or 3-bit build on one, unless you
are prepared to measure the difference yourself.

### 6.4 Apertus is a sovereign multilingual model, not a coding model

This has to be said plainly, with its numbers.

Apertus has two coding tables, and both are **self-reported**. The first is
Table 18 of the 1.0 technical report (arXiv:2509.14233):

| Model | HumanEval Pass@10 | MBPP Pass@1 |
|---|---|---|
| **Apertus-8B** | **67.0** | **36.2** |
| **Apertus-70B** | **73.0** | **47.0** |
| Qwen3-32B | 97.0 | 73.6 |
| Llama-3.3-70B-Instruct | 95.8 | 75.6 |
| Qwen2.5-72B-Instruct | 95.4 | 74.6 |
| gemma-3-27b-it | 89.3 | 72.8 |
| SmolLM3-3B | 89.7 | 52.8 |

Read the last row. **A 3-billion-parameter model beats the 70-billion Apertus
on HumanEval.** The gap to a 32 B coding model is 24 points. And the metric
flatters Apertus twice over: Pass@10 is roughly ten times more forgiving than
the Pass@1 that the models it is compared against report elsewhere.

The second is in the v1.5 report (arXiv:2610.15542, Tables 23 and 24). It
scores both generations at Pass@1 with thinking disabled, under the same
harness:

| Model | HumanEval Pass@1 | MBPP Pass@1 |
|---|---|---|
| Apertus 1.0 8B | 41.4 | 40.2 |
| **Apertus 1.5 8B** | **68.8** | **51.8** |
| Apertus 1.0 70B | 46.6 | 44.8 |
| **Apertus 1.5 70B** | **70.3** | **61.4** |
| Qwen3.5-27B | 96.2 | 80.0 |

The 1.0 rows show what the metric costs: the same 8 B reads 67.0 at Pass@10 and
41.4 at Pass@1. v1.5 gains more than twenty points on HumanEval, and the report
itself says the 70 B "trails the strongest open-weight contemporaries on most
axes": a 27 B model leads it by 26 points.

The only tool-use figure is BFCL v3 in the same report: 48.2 for the released 8
B and 56.0 for the released 70 B. The survey found **no SWE-bench, no
Terminal-Bench and no LiveCodeBench result for any version of Apertus**.

What Apertus has instead is what put it in this repository: Apache-2.0 weights
that download without an account, **open training data**, a published training
recipe with its intermediate checkpoints, coverage of **1 811 languages**, 17 T
pre-training tokens for the family, and compliance work of the kind European
regulation asks for. It is a sovereign, auditable, multilingual model. Take it
for that. For a coding agent, take something else and say so out loud.

### 6.5 This is not a ranking

Two models three points apart on a benchmark are **tied**, because the
scaffolding that calls them weighs as much as what separates them. The columns
of these tables exist to **rule out** what will not fit on a machine, not to
crown a winner.

<!-- [fr] -->
## 6. Forces et faiblesses, honnêtement

### 6.1 Un score de banc d'essai est indissociable de son échafaudage

C'est la réserve la plus importante sur tous les chiffres de codage de ce
guide, et ce n'est pas une précaution de langage.

**Un éditeur a mesuré 3,6 points d'écart pour un même modèle inchangé entre
deux échafaudages** — 79,7 contre 76,1 — et a publié les deux. Cet écart est
aussi grand que celui qui sépare entre eux les meilleurs modèles ouverts. Rien
du modèle n'a changé ; ce qui l'entourait, si.

Les échafaudages en jeu ne sont pas comparables non plus. Un éditeur mesure
dans un agent de code précis, à effort de raisonnement maximal, avec des délais
de six heures, en moyennant sur trois passages. Un autre mesure dans un
échafaudage « mode minimal » de son cru, non publié. Un troisième rapporte le
meilleur de deux échafaudages. Un quatrième a fait tourner son propre
échafaudage maison en citant des concurrents mesurés dans celui d'autrui — et
une source secondaire rapporte ce modèle trois points plus bas dans un
échafaudage indépendant que ce qu'annonce sa carte.

**Aucun chiffre de carte ne sera reproduit avec un échafaudage différent.**
Quand ce guide écrit « indépendant », cela veut dire qu'un tiers a fait tourner
le modèle ; quand il écrit « auto-déclaré », cela veut dire que c'est
l'éditeur. Le champ `codage` du module porte ce mot pour chaque modèle qui en a
un.

**Le score d'un agrégateur n'est pas un score indépendant.** Un classement de
codage très cité republie les chiffres des éditeurs eux-mêmes : sa page affiche
0 résultat vérifié contre 62 auto-déclarés. Le catalogue marque donc ses
chiffres comme auto-déclarés, comme ceux d'une carte de modèle, et réserve «
indépendant » aux évaluateurs qui font tourner les modèles eux-mêmes. Pour les
cinq modèles de ce guide qu'un même évaluateur a mesurés sur la même version du
banc de terminal que leur carte, la carte dépasse le chiffre indépendant de 13 à
21 points ; pour les deux qu'un second évaluateur a mesurés, elle l'égale ou
reste en dessous. L'un et l'autre écart mêlent l'échafaudage et les conditions
d'évaluation, et aucun des deux chiffres ne dit quelle part revient à quoi. Le
premier évaluateur archive aussi une version de banc dès que la suivante paraît
: un score se date par sa version autant que par son échafaudage.

### 6.2 SWE-bench Verified ne discrimine plus

Il est saturé à 0,950, et les grands laboratoires ont cessé de le rapporter :
trois entrées d'ici seulement le publient encore, de **0,607 à 0,776**, toutes
auto-déclarées. Un banc d'essai que les meilleurs modèles ont saturé a cessé de
porter de l'information au sommet.

Le banc d'agence en terminal étale les modèles de ce tableau de **0,24 à 0,861**
sur la version 2.1, en ne comptant que les mesures indépendantes. S'il faut
choisir sur un chiffre, choisissez sur celui-là — puis relisez la section 6.1,
parce que ce chiffre a un échafaudage lui aussi.

Trois versions de ce banc se côtoient désormais dans la colonne `codage` et sa
prose, 2.1, 4.0 et 4.1, et **leurs scores ne se comparent pas**. La version 4.x
est un autre jeu de tâches, plus récent, noté sur une autre échelle, et 4.0 et
4.1 diffèrent aussi entre elles. Ne comparez deux modèles que sur la même
version, et lisez la version avant le chiffre.

### 6.3 La perte de qualité sous 4 bits n'est pas mesurée, exactement là où ça compte

Deux des modèles les plus forts d'ici tiennent sur **une seule** machine si on
les prend sous quatre bits : l'un en 3 bits à 104,2 Go avec sa fenêtre entière
d'un million de jetons, l'autre en 3 bits à 120,4 Go ou en 2 bits à 101,8 Go.
Les deux sont tentants, et **aucun banc publié ne rejoue l'un ou l'autre à ce
niveau**.

Un éditeur a mesuré sa propre version 2 bits d'un autre modèle : 0,510 contre
0,539 en bf16 sur Terminal-Bench 2.1, 0,03 de perdu. C'est un seul point de
mesure auto-déclaré, sur un seul modèle, et il ne dit rien des deux versions
ci-dessus.

La raison d'être prudent est la *forme* de la dégradation plus que sa taille.
La dégradation agentique est vicieuse et invisible : le JSON des appels
d'outils se déforme, les plans longs perdent leur cohérence — pendant que la
perplexité bouge à peine. Le contrôle rapide habituel ne vous dira rien.

Préférez une version 4 bits sur deux machines à une version 2 ou 3 bits sur
une, sauf à être prêt à mesurer l'écart vous-même.

### 6.4 Apertus est un modèle multilingue souverain, pas un modèle de code

Il faut le dire franchement, avec ses chiffres.

Apertus a deux tables de code, et les deux sont **auto-déclarées**. La
première est la table 18 du rapport technique de 1.0 (arXiv:2509.14233) :

| Modèle | HumanEval Pass@10 | MBPP Pass@1 |
|---|---|---|
| **Apertus-8B** | **67,0** | **36,2** |
| **Apertus-70B** | **73,0** | **47,0** |
| Qwen3-32B | 97,0 | 73,6 |
| Llama-3.3-70B-Instruct | 95,8 | 75,6 |
| Qwen2.5-72B-Instruct | 95,4 | 74,6 |
| gemma-3-27b-it | 89,3 | 72,8 |
| SmolLM3-3B | 89,7 | 52,8 |

Lisez la dernière ligne. **Un modèle de trois milliards de paramètres bat
l'Apertus de soixante-dix sur HumanEval.** L'écart avec un modèle de code de
32 B est de 24 points. Et la métrique flatte Apertus deux fois : le Pass@10 est
environ dix fois plus indulgent que le Pass@1 que rapportent ailleurs les
modèles auxquels il est comparé.

La seconde est dans le rapport de v1.5 (arXiv:2610.15542, tables 23 et 24).
Elle note les deux générations en Pass@1 sans réflexion, sous le même
échafaudage :

| Modèle | HumanEval Pass@1 | MBPP Pass@1 |
|---|---|---|
| Apertus 1.0 8B | 41,4 | 40,2 |
| **Apertus 1.5 8B** | **68,8** | **51,8** |
| Apertus 1.0 70B | 46,6 | 44,8 |
| **Apertus 1.5 70B** | **70,3** | **61,4** |
| Qwen3.5-27B | 96,2 | 80,0 |

Les lignes de 1.0 montrent ce que coûte la métrique : le même 8 B lit 67,0 en
Pass@10 et 41,4 en Pass@1. v1.5 gagne plus de vingt points sur HumanEval, et le
rapport lui-même dit que le 70 B « trails the strongest open-weight
contemporaries on most axes » : un modèle de 27 B le devance de 26 points.

Le seul chiffre d'outillage est le BFCL v3 du même rapport : 48,2 pour le 8 B
publié et 56,0 pour le 70 B publié. Le relevé n'a trouvé **ni SWE-bench, ni
Terminal-Bench, ni LiveCodeBench pour aucune version d'Apertus**.

Ce qu'Apertus a à la place, c'est ce qui l'a mis dans ce dépôt : des poids
Apache-2.0 qui se téléchargent sans compte, des **données d'entraînement
ouvertes**, une recette d'entraînement publiée avec ses points de contrôle
intermédiaires, une couverture de **1 811 langues**, 17 T de jetons de
préentraînement pour la famille, et un travail de conformité du genre que
demande la réglementation européenne. C'est un modèle souverain, auditable et
multilingue. Prenez-le pour cela. Pour un agent de code, prenez autre chose et
dites-le tout haut.

### 6.5 Ceci n'est pas un classement

Deux modèles à trois points d'écart sur un banc d'essai sont **à égalité**,
l'échafaudage qui les appelle pesant autant que ce qui les sépare. Les colonnes
de ces tableaux servent à **écarter** ce qui ne tiendra pas sur une machine,
pas à couronner un gagnant.

<!-- [en] -->
## 7. What this survey does not know

This section is the guide's honesty, and it is not to be softened. Everything
below is a hole that was found and left open rather than filled with a guess.

### 7.1 About the engines

- **Three minimums are derived, not tested.** LocalAI's 3.6.0 and llamafile's
  0.10.0 come from the llama.cpp commit each one pins, and Ollama's 0.12.6 from
  a source diff; none was confirmed by running Apertus on that version.
- **mlx-lm's own licence is not recorded.** MIT is established for MLX, the
  compute framework; the serving project is a different repository.
- **llama.cpp's semantic releases map to builds** through the `nightly-tag.txt`
  each carries; the reverse, which semantic version contains a given build, has
  to be read from those files one by one.
- **What llama.cpp does when you add a machine is not settled**, and the two
  measurements do not contradict each other: on four Apple machines over
  Thunderbolt the throughput goes *down* (20.4, 17.2, 15.2 tokens per second
  from one to four nodes) because the transport is plain TCP, but on two ARM
  boxes it goes *up*, from 1.8 to 12.5 — and there the single node was out of
  memory. Nothing establishes the deciding case: the model fits on one machine,
  and a second is added.
- **No upstream engine serves Apertus v1.5's image and audio.** llama.cpp
  serves its text from `b12898` and mlx-lm from its main branch; the vLLM model
  pull request, the llama.cpp multimodal pull request and the Ollama issue are
  all open. Whether Ollama loads an upstream v1.5 text GGUF, now that it ships
  a recent enough llama.cpp, is unverified.
- **Apertus on recent NVIDIA silicon is barely documented.** One open vLLM
  issue reports degenerate output from a 70 B FP8 build on a recent workstation
  GPU after an engine upgrade, which others could not reproduce; the v1.5
  report cites partners running a mixed NVFP4/FP8 70 B on one 96 GB GPU. Every
  throughput figure of that hardware class still comes from other models used
  as a proxy.
- **No official RAM or VRAM figure is published**, by any model card or project
  site. Every hardware value is derived from verified file sizes plus a
  community quantizer's "quantization size plus one to two gigabytes" rule.
- **The gap in one vLLM ARM64 extension was measured statically**, by cubin
  coverage; the runtime failure was not reproduced. And the inspection tool
  cannot settle it: a family cubin and a specific cubin display the same target
  name, so auditing a wheel and concluding "no support, therefore broken" is a
  false negative.
- **Which engine reports download progress is not documented.** The survey
  establishes only that Ollama exposes a pull over HTTP and that LocalAI pulls
  each backend as an image when a model needs it; it describes the output of
  none of them. Verify before promising a progress bar in a menu.
- **One distributed runner stays out of the catalogue for lack of fields.** It
  is established as Apache-2.0, built on MLX, with tensor and pipeline
  parallelism — but also as stalled, with its last substantial commit on 22
  June 2026 and weeks at a time with none, and as running on CPU only under
  Linux, hence unable to use an NVIDIA GPU. Neither its default port nor
  Apertus support is recorded.
- **Three engine behaviours are not re-tested**: whether SGLang 1.0 serves an
  NVFP4 build, whether a stock llama.cpp reads Ollama's MoE GGUF blobs, and how
  llamafile handles xIELU on Metal before the activation reached that backend.

### 7.2 About the models and their figures

- **One model's KV cache is its publisher's figure**, 890 bytes per token with
  the main cache in FP4, and was not recomputed: its encoder-decoder layout and
  its conditional memory fall outside the formulas of section 2.1.
- **One publisher's own cache figure disagrees with its model's
  configuration.** The configuration of the 321 G model gives 11.0 KiB per
  token, plus about 0.7 KiB for its sparse-attention indexer; the publisher's
  page announces a 4.44-fold reduction against a baseline whose stated geometry
  is not that of the model it names. The configuration figure was kept.
- **The index-key share of two models' cache is inferred.** Their
  configurations give the dimensions of the sparse-attention index, but not how
  an engine stores that key. The table marks that share `inf.`; the key/value
  part beside it is computed from published dimensions. The cache of a third,
  whose layers partly share their cache, is inferred the same way.
- **Several caches per token were calculated here** from the verified geometry
  of their configuration, because no source costed them. For the
  sequence-compressed family, the same formula reproduces the figure an engine
  project publishes for the larger sibling, which is what validates it.
- **One model's total parameter count exists in two versions**, 304.2 G from
  the weight index and 284 G from a competitor's comparison table. Both
  circulate; the index figure was kept.
- **One model's weights exist in two costings**, and the practical conclusion
  changes between them: its FP8 build goes from "just at the limit" to "does
  not fit". The table gives the byte sum of the published files, not an
  estimate drawn from the parameter count.
- **The largest model's weights are a byte sum over its weight files only.**
  The 1 561.3 GB figure sums the 96 `.safetensors` files of its repository,
  which also holds code, tokenizer and evaluation files. Its predecessor's size
  was widely misreported: two earlier estimates circulated, and a number
  repeated across several blogs is in fact the size of a *different* model.
  Hardware sizing done on that number would be off by a factor of 2.6.
- **The decimal sizes of four models are arithmetic conversions** from binary
  units: the source gave only the binary figures for them.
- **No coding score is published at all** for three of the twenty-nine entries,
  including the Apertus v1.1 Mini family. For one of them the card's figures
  exist but are rendered as **images** and could not be extracted.
- **Apertus's coding figures are all self-reported.** Those of 1.0 use a
  Pass@10 about ten times more forgiving than the Pass@1 its competitors
  report; the v1.5 report re-scores both generations at Pass@1.
- **Apertus v1.5's report figures are not independently reproduced.** RULER,
  HELMET, BFCL and the code scores come from the publisher, and the NVFP4
  findings of its section 7.4 from partners it cites.
- **Whether the pinned vLLM fork that Apertus v1.5 needs runs on ARM64 with
  CUDA 13 is unverified.** The publisher's image is published for arm64, but
  its CUDA version was not recorded; for text alone, upstream llama.cpp now
  offers a path around the question.
- **The behaviour of xIELU on recent NVIDIA compute capability is unverified**,
  and it conditions the entire Apertus column.
- **The active parameter count of one model is not stated on its card**: its 40
  G come from its predecessor's card, whose geometry its configuration repeats.
  That of another comes from its technical report rather than from its card.
- **One model's widely repeated "Modified MIT" licence is wrong.** Its licence
  is non-commercial, with no revenue threshold below which commercial use is
  free. The label comes from a community quantization's card, not from the
  publisher.
- **One publisher's newest flagship is not in the table.** It is available
  through an API only, its weights are announced for later, and no licence is
  published. It belongs to the next survey if the weights appear.
- **Proprietary models were deliberately excluded** from this survey, which
  covers open weights only.

### 7.3 About context length and benchmarks

- **An announced context length is often an extrapolation, not a trained
  property.** Four models in the table are native at 262 144 and reach a million
  only through extrapolation; one more is a factor-16 YaRN stretch of a base
  trained at 65 536. The extension is applied by the engine at inference, is not
  free in quality, and must be enabled explicitly — the model will not do it by
  itself.
- **Eight entries declare a million tokens with no YaRN entry in their
  configuration.** Three more list a million that their configuration reaches
  through YaRN: factors of 128 and 2048 from short bases for two, and for one
  DeepSeek build a factor 16 from 65 536 whose card says the extension was
  trained. For the remaining two, the survey did not record the configuration's
  positional scaling.
- **A configuration and a card can disagree on the window.** One family sets 262
  144 in its configuration files while its card announces up to a million and
  publishes a long-context score at that span, explaining the lower default by
  memory; its successor ships one build at 1 048 576 and another at 262 144.
  Read both before sizing a machine.
- **Quality collapses before the announced number.** An independent long-context
  benchmark of 26 models over eight spans measures a mean relative decline of
  24.3 % between the 8K-128K span and the 8K-1M span; best case 8.5 %, worst
  case 60.5 %. Seven models out of 26 change rank, with confidence intervals of
  1 to 2 points against gaps of 5 to 16.
- **That same benchmark truncates from the middle** when a model's window is
  shorter than the span being evaluated, so a poor score at the 1 M span may
  reflect a short window rather than real degradation. Read those scores
  alongside each model's declared context.
- **A million tokens is a capacity, not a working window.** Dropping the 1 M
  span entirely saves 54.5 % of the token budget while preserving a Spearman
  correlation of 0.997 against the full ranking, with a maximum rank shift of
  one. Secondary sources put the useful production window at 200 to 400 K, and
  effective capacity is commonly cited at 60 to 70 % of the announced window.
- **Card scores are inseparable from their harness**, and the gap between two
  harnesses can exceed the gap between two models — one publisher's own
  3.6-point spread for an unchanged model is the proof.
- **Sub-4-bit quality loss is measured on a task by no third party for any of
  these models**, including the builds that would change the answer by fitting
  on one machine. The only figures at that level are one publisher's for its own
  2-bit build, 0.03 below bf16 on Terminal-Bench 2.1, and a quantizer's
  divergence measure against full precision for one 1-bit build, which says
  nothing about tool calls.
- **Do not choose on SWE-bench Verified in 2026**: it is saturated at 0.950, the
  major laboratories have stopped reporting it, and the three entries here that
  still publish it, all self-reported, range from 0.607 to 0.776.
- **A leaderboard's "open weights" column is wrong in at least two places.**
  Verify that status on the weight repository, never on a leaderboard's
  checkbox.
- **The search-engine layer of the web is actively misleading on this subject**,
  as section 1 describes. Treat a round-up article as a lead to verify, never as
  data.

<!-- [fr] -->
## 7. Ce que ce relevé ne sait pas

Cette section est l'honnêteté de ce guide, et elle n'est pas à adoucir. Tout ce
qui suit est un trou qui a été trouvé et laissé ouvert, plutôt que rempli par
une supposition.

### 7.1 Sur les moteurs

- **Trois minimums sont dérivés, pas éprouvés.** Le 3.6.0 de LocalAI et le
  0.10.0 de llamafile viennent du commit llama.cpp que chacun épingle, et le
  0.12.6 d'Ollama d'un diff de sources ; aucun n'a été confirmé en faisant
  tourner Apertus sur cette version.
- **La licence propre de mlx-lm n'est pas relevée.** MIT est établi pour MLX,
  le cadre de calcul ; le projet de service est un autre dépôt.
- **Les publications sémantiques de llama.cpp renvoient à une construction**
  par le `nightly-tag.txt` que chacune porte ; l'inverse, quelle version
  sémantique contient une construction donnée, se lit dans ces fichiers un à
  un.
- **Ce que fait llama.cpp quand on ajoute une machine n'est pas tranché**, et
  les deux mesures ne se contredisent pas : sur quatre machines Apple en
  Thunderbolt le débit *descend* (20,4, 17,2, 15,2 jetons par seconde de un à
  quatre nœuds) parce que le transport est du TCP nu, mais sur deux boîtiers
  ARM il *monte*, de 1,8 à 12,5 — et là le nœud unique débordait de mémoire.
  Rien n'établit le cas qui décide : le modèle tient sur une machine, et on en
  ajoute une seconde.
- **Aucun moteur amont ne sert l'image ni l'audio d'Apertus v1.5.** llama.cpp
  en sert le texte depuis `b12898` et mlx-lm depuis sa branche principale ; la
  demande de fusion du modèle chez vLLM, celle du multimodal chez llama.cpp et
  le ticket Ollama sont tous ouverts. Qu'Ollama charge un GGUF texte v1.5
  converti en amont, maintenant qu'il livre une llama.cpp assez récente, n'est
  pas vérifié.
- **Apertus sur le silicium NVIDIA récent est à peine documenté.** Un ticket
  vLLM ouvert rapporte une sortie dégénérée d'une version FP8 du 70 B sur un
  GPU de poste de travail récent après une mise à jour du moteur, que d'autres
  n'ont pas pu reproduire ; le rapport de v1.5 cite des partenaires qui font
  tourner un 70 B mixte NVFP4/FP8 sur un seul GPU de 96 Go. Tous les débits de
  cette classe de matériel viennent encore d'autres modèles servant de proxy.
- **Aucun chiffre officiel de RAM ni de VRAM n'est publié**, par aucune carte
  de modèle ni aucun site de projet. Toute valeur matérielle est dérivée de
  tailles de fichiers vérifiées plus la règle « taille de la quantification
  plus une à deux marges de gigaoctet » d'un quantificateur communautaire.
- **Le trou d'une extension ARM64 de vLLM a été mesuré statiquement**, par
  couverture de cubins ; l'échec à l'exécution n'a pas été reproduit. Et
  l'outil d'inspection ne permet pas de trancher : un cubin de famille et un
  cubin spécifique affichent le même nom de cible, donc auditer une roue et
  conclure « pas de support, donc cassé » est un faux négatif.
- **Quel moteur rend compte de l'avancement d'un téléchargement n'est pas
  documenté.** Le relevé établit seulement qu'Ollama expose un téléchargement
  en HTTP et que LocalAI tire chaque dorsale comme une image quand un modèle la
  demande ; il ne décrit la sortie d'aucun d'eux. À vérifier avant de promettre
  une barre de progression dans un menu.
- **Un exécuteur distribué reste hors catalogue faute de champs.** Il est
  établi sous Apache-2.0, adossé à MLX, avec parallélisme de tenseurs et de
  pipeline — mais aussi à l'arrêt, son dernier commit de fond datant du 22 juin
  2026 avec des semaines entières sans aucun, et ne tournant que sur processeur
  sous Linux, donc incapable d'utiliser un GPU NVIDIA. Ni son port par défaut
  ni le support d'Apertus ne sont relevés.
- **Trois comportements de moteurs ne sont pas réessayés** : si SGLang 1.0 sert
  une version NVFP4, si une llama.cpp d'origine lit les blobs GGUF MoE
  d'Ollama, et comment llamafile traite xIELU sur Metal avant l'arrivée de
  l'activation dans cette dorsale.

### 7.2 Sur les modèles et leurs chiffres

- **Le cache clé-valeur d'un modèle est le chiffre de son éditeur**, 890 octets
  par jeton avec le cache principal en FP4, et n'a pas été recalculé : sa
  disposition encodeur-décodeur et sa mémoire conditionnelle sortent des
  formules de la section 2.1.
- **Le chiffre de cache d'un éditeur contredit la configuration de son
  modèle.** La configuration du modèle de 321 G donne 11,0 Kio par jeton, plus
  environ 0,7 Kio pour son indexeur d'attention creuse ; la page de l'éditeur
  annonce une réduction d'un facteur 4,44 face à une référence dont la
  géométrie décrite n'est pas celle du modèle qu'elle nomme. Le chiffre de la
  configuration a été retenu.
- **La part de clé d'index dans le cache de deux modèles est inférée.** Leurs
  configurations donnent les dimensions de l'index d'attention creuse, mais pas
  la façon dont un moteur stocke cette clé. Le tableau marque cette part `inf.`
  ; la part clé-valeur à côté est calculée à partir de dimensions publiées. Le
  cache d'un troisième, dont les couches partagent en partie leur cache, est
  inféré de la même façon.
- **Plusieurs caches par jeton ont été calculés ici** à partir de la géométrie
  vérifiée de leur configuration, parce qu'aucune source ne les chiffrait. Pour
  la famille à compression dans le sens de la séquence, la même formule
  reproduit le chiffre qu'un projet de moteur publie pour le grand frère, et
  c'est ce qui la valide.
- **Le nombre total de paramètres d'un modèle existe en deux versions**, 304,2
  G selon l'index des poids et 284 G selon la table comparative d'un
  concurrent. Les deux circulent ; le chiffre de l'index a été retenu.
- **Les poids d'un modèle existent en deux chiffrages**, et la conclusion
  pratique change entre les deux : sa version FP8 passe de « juste à la limite
  » à « ne tient pas ». Le tableau donne la somme d'octets des fichiers
  publiés, pas une estimation tirée du nombre de paramètres.
- **Les poids du plus gros modèle sont une somme d'octets sur ses seuls
  fichiers de poids.** Le chiffre de 1 561,3 Go additionne les 96 fichiers
  `.safetensors` de son dépôt, qui contient aussi du code, le tokeniseur et des
  fichiers d'évaluation. La taille de son prédécesseur a été largement mal
  rapportée : deux estimations antérieures ont circulé, et un nombre repris sur
  plusieurs blogs est en réalité la taille d'un *autre* modèle. Un
  dimensionnement matériel fait sur ce nombre se tromperait d'un facteur 2,6.
- **Les tailles décimales de quatre modèles sont des conversions
  arithmétiques** depuis des unités binaires : la source ne donnait que les
  binaires pour ceux-là.
- **Aucun score de codage n'est publié du tout** pour trois des vingt-neuf
  entrées, y compris la famille Apertus v1.1 Mini. Pour l'une d'elles, les
  chiffres de la carte existent mais sont rendus en **images** et n'ont pas pu
  être extraits.
- **Les chiffres de code d'Apertus sont tous auto-déclarés.** Ceux de 1.0
  utilisent un Pass@10 environ dix fois plus indulgent que le Pass@1 que
  rapportent ses concurrents ; le rapport de v1.5 renote les deux générations
  en Pass@1.
- **Les chiffres du rapport de v1.5 ne sont pas reproduits indépendamment.**
  RULER, HELMET, BFCL et les scores de code viennent de l'éditeur, et les
  constats NVFP4 de sa section 7.4 de partenaires qu'il cite.
- **On ignore si le fork vLLM épinglé qu'exige Apertus v1.5 tourne en ARM64
  avec CUDA 13.** L'image de l'éditeur est publiée pour arm64, mais sa version
  de CUDA n'a pas été relevée ; pour le texte seul, la llama.cpp amont offre
  désormais une voie qui contourne la question.
- **Le comportement de xIELU sur la capacité de calcul NVIDIA récente n'est pas
  vérifié**, et il conditionne toute la colonne Apertus.
- **Les paramètres actifs d'un modèle ne sont pas énoncés sur sa carte** : ses
  40 G viennent de la carte de son prédécesseur, dont sa configuration reprend
  la géométrie. Ceux d'un autre viennent de son rapport technique plutôt que de
  sa carte.
- **La licence « Modified MIT » d'un modèle, très reprise, est fausse.** Sa
  licence est non commerciale, sans aucun seuil de revenus sous lequel l'usage
  commercial serait libre. L'étiquette vient de la carte d'une quantification
  communautaire, pas de l'éditeur.
- **Le dernier modèle phare d'un éditeur n'est pas au tableau.** Il n'est
  accessible que par une API, ses poids sont annoncés pour plus tard, et aucune
  licence n'est publiée. Il relève du prochain relevé si les poids paraissent.
- **Les modèles propriétaires ont été volontairement exclus** de ce relevé, qui
  ne porte que sur les poids ouverts.

### 7.3 Sur la longueur de contexte et les bancs d'essai

- **Une longueur de contexte annoncée est souvent une extrapolation, pas une
  propriété entraînée.** Quatre modèles du tableau sont natifs à 262 144 et
  n'atteignent le million que par extrapolation ; un autre est un étirement YaRN
  de facteur 16 depuis une base entraînée à 65 536. L'extension est appliquée
  par le moteur à l'inférence, n'est pas gratuite en qualité, et doit être
  activée explicitement — le modèle ne le fera pas de lui-même.
- **Huit entrées déclarent un million de jetons sans aucune entrée YaRN dans
  leur configuration.** Trois autres affichent un million que leur configuration
  atteint par YaRN : des facteurs de 128 et de 2048 depuis des bases courtes
  pour deux d'entre elles, et pour une version DeepSeek un facteur 16 depuis 65
  536 dont la carte dit l'extension entraînée. Pour les deux dernières, le
  relevé n'a pas consigné la mise à l'échelle positionnelle de la configuration.
- **Une configuration et une carte peuvent se contredire sur la fenêtre.** Une
  famille fixe 262 144 dans ses fichiers de configuration quand sa carte annonce
  jusqu'à un million et publie un score de contexte long à cette portée, en
  expliquant le défaut plus bas par la mémoire ; son successeur livre une
  version à 1 048 576 et une autre à 262 144. Lire les deux avant de
  dimensionner une machine.
- **La qualité s'effondre avant le chiffre annoncé.** Un banc d'essai
  indépendant de contexte long, sur 26 modèles et huit tranches, mesure une
  décroissance relative moyenne de 24,3 % entre la portée 8K-128K et la portée
  8K-1M ; 8,5 % au mieux, 60,5 % au pire. Sept modèles sur 26 changent de rang,
  avec des intervalles de confiance de 1 à 2 points contre des écarts de 5 à 16.
- **Ce même banc tronque par le milieu** quand la fenêtre d'un modèle est plus
  courte que la tranche évaluée, donc un mauvais score en portée 1 M peut
  refléter une fenêtre courte plutôt qu'une vraie dégradation. Lisez ces scores
  avec le contexte déclaré de chaque modèle.
- **Un million de jetons est une capacité, pas une fenêtre de travail.**
  Supprimer entièrement la tranche de 1 M économise 54,5 % du budget de jetons
  tout en conservant un rho de Spearman de 0,997 contre le classement complet,
  avec un déplacement de rang maximal de 1. Des sources secondaires situent la
  fenêtre utile en production entre 200 et 400 K, et la capacité effective est
  couramment citée à 60-70 % de la fenêtre annoncée.
- **Les scores de cartes sont indissociables de leur échafaudage**, et l'écart
  entre deux échafaudages peut dépasser l'écart entre deux modèles — les 3,6
  points d'écart qu'un éditeur publie lui-même pour un modèle inchangé en sont
  la preuve.
- **La perte de qualité sous 4 bits n'est mesurée sur une tâche par aucun tiers
  pour aucun de ces modèles**, y compris pour les versions qui changeraient la
  réponse en tenant sur une seule machine. Les seuls chiffres à ce niveau sont
  ceux d'un éditeur pour sa propre version 2 bits, 0,03 sous le bf16 sur
  Terminal-Bench 2.1, et une mesure de divergence d'un quantificateur face à la
  pleine précision pour une version 1 bit, qui ne dit rien des appels d'outils.
- **Ne choisissez pas sur SWE-bench Verified en 2026** : il est saturé à 0,950,
  les grands laboratoires ont cessé de le rapporter, et les trois entrées d'ici
  qui le publient encore, toutes auto-déclarées, vont de 0,607 à 0,776.
- **La colonne « poids ouverts » d'un classement est fausse en au moins deux
  endroits.** Vérifiez ce statut sur le dépôt de poids, jamais sur la case d'un
  classement.
- **La couche d'optimisation pour moteurs de recherche est activement trompeuse
  sur ce sujet**, comme le décrit la section 1. Traitez un article de synthèse
  comme une piste à vérifier, jamais comme une donnée.