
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

## 3. Les moteurs

Un moteur est le programme qui charge les poids et les sert sur une API HTTP.
Sept sont décrits ici, du plus simple à installer au plus spécialisé.

| Nom | Licence | Port | API | Formats | Plateformes | Minimum Apertus |
|---|---|---|---|---|---|---|
| Ollama | MIT | 11434 | /v1 + /api | GGUF + safetensors (MLX) | Linux, macOS, Windows | 0.12.6 |
| llama.cpp | MIT | 8080 | /v1 + /health | GGUF, NVFP4, MXFP4 | CPU, CUDA, Vulkan, Metal, SYCL, ROCm, OpenVINO | b6671 |
| llamafile | Apache-2.0 | 8080 | /v1 + /health | GGUF | Linux, macOS, Windows; CUDA, Metal, ROCm, Vulkan | 0.10.0 |
| mlx-lm (MLX) | MIT | 8080 | /v1 + /health | safetensors MLX INT2-INT8, MXFP4, NVFP4, MXFP8 | Apple Silicon | 0.27.1 |
| LocalAI | MIT | 8080 | /v1 + /api + /readyz | GGUF + safetensors (via backends) | Linux x86_64 + ARM64, macOS ARM64, Windows x86_64 | 3.6.0 |
| vLLM | Apache-2.0 | 8000 | /v1 + /health + /version | safetensors bf16, FP8, NVFP4, int4 | Linux + CUDA (x86_64, ARM64), ROCm; CPU avx512, ARM, Apple | 0.10.2 |
| SGLang | Apache-2.0 | 30000 | /v1 + /health | safetensors bf16, FP8, int4, GGUF | Linux + CUDA (x86_64, ARM64), ROCm; CPU | 0.5.3 |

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

## 4. Les modèles ouverts

Vingt-neuf entrées. L'ordre répond à la question que pose le lecteur, pas à un
classement : Apertus d'abord, parce que c'est le sujet de ce dépôt ; puis ce qui
**tourne** sur une machine modeste, du plus petit au plus lourd en paramètres
totaux ; puis ce qui **ne tient pas**, du moins gros au plus gros, pour que le
mur se voie au lieu de se deviner.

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