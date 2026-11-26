
# git-repo

Ce guide explique le fonctionnement de git-repo. Les scripts dans ERPLibre utilisent git-repo automatiquement.

[git-repo de Google](https://code.google.com/archive/p/git-repo) est utilisé pour gérer tous les dépôts git sous
licence [Apache-2.0](https://www.apache.org/licenses/LICENSE-2.0.html).

## Configurer repo

```bash
curl https://storage.googleapis.com/git-repo-downloads/repo > .venv.erplibre/bin/repo
```

## prod

```bash
.venv.erplibre/bin/repo init -u https://github.com/ERPLibre/ERPLibre -b master
.venv.erplibre/bin/repo sync -c -j $(nproc --all)
```

## dev

```bash
./script/manifest/update_manifest_dev.sh
```

## dev local

[Guide pour configurer git localement](https://railsware.com/blog/taming-the-git-daemon-to-quickly-share-git-repository/).

Le script sert ce checkout par `git daemon`, fusionne les manifestes, et passe une branche à `repo init -b`, jamais
un commit nu : `repo init` refuse un commit sur un espace de travail neuf.

```bash
./script/manifest/update_manifest_local_dev.sh
```

# Créer un Manifest

Un [Manifest](https://gerrit.googlesource.com/git-repo/+/master/docs/manifest-format.md) est un fichier XML géré par
git-repo pour générer un dépôt.

## Les fichiers sources et le manifeste local

Les manifestes à modifier sont les fichiers de `manifest/` : `git_manifest_odoo18.0.xml` pour les projets d'une version
d'Odoo, `git_manifest_extra_odoo18.0.xml` pour ses modules extra, `git_manifest_mobile_home.xml` pour l'application
mobile. git-repo n'en lit aucun. Chaque reconfiguration les fusionne dans `.repo/local_manifests/erplibre_manifest.xml`,
le seul manifeste que git-repo lit :

```bash
make repo_configure_all
```

Ce fichier est réécrit à chaque reconfiguration : ne jamais le modifier, une modification faite là se perd à la
suivante. Modifier le fichier source. Quand deux fichiers sources définissent le même projet, le dernier dans l'ordre
de fusion l'emporte.

Pour ne fusionner que des fichiers choisis, `--input` prend une liste séparée par `;`, dans l'ordre de fusion :

```bash
.venv.erplibre/bin/python script/git/git_merge_repo_manifest.py --input "./manifest/git_manifest_odoo18.0.xml;./manifest/git_manifest_odoo18.0_dev.xml" --output /tmp/erplibre_manifest.xml
```

## Créer une nouvelle version de prod

Cela fige les dépôts de la version d'Odoo active, du dev vers la prod : chaque projet reçoit le commit de son clone
dans son fichier source, à côté de sa branche. [Geler les versions](#geler-les-versions) dit ce qui est écrit et ce qui est écarté.

```bash
make repo_freeze
git add manifest/
git commit -m "[UPD] manifest: freeze the versions of v#.#.#"
```

## Créer une version dev

Il n'y a rien à générer : les fichiers sources portent les branches, et une reconfiguration sans `FREEZE=1` les suit.

## Commandes utiles

### Rechercher tous les dépôts avec un nom de branche spécifique

```bash
.venv.erplibre/bin/repo forall -pc "git branch -a|grep BRANCH"
```

### Rechercher les branches manquantes dans tous les dépôts

```bash
.venv.erplibre/bin/repo forall -pc 'git branch -a|(grep /BRANCH$||echo "no match")|grep "no match"'
```

### Rechercher les fichiers modifiés dans tous les dépôts

```bash
.venv.erplibre/bin/repo forall -pc "git status -s"
```

### Tout nettoyer

Avant de nettoyer, vérifiez les fichiers modifiés dans tous les dépôts.

```bash
.venv.erplibre/bin/repo forall -pc "git status -s"
```

Vérifiez les branches modifiées, et poussez les changements si nécessaire.

```bash
./script/git/git_show_code_diff_repo_manifest.py
```

Peut-être que certaines versions divergent de votre manifest. Nettoyez simplement tout et relancez votre installation.

```bash
./script/git/clean_repo_manifest.sh
```

## Mise à jour ou mise à niveau

Deux gestes que le mot « mise à jour » recouvrait. TODO › Exécution › Répertoire git › Repo
les sépare.

Une **mise à jour** déplace chaque projet sur la pointe de la branche que son
manifeste lui donne. Elle ne pose aucune question, ne peut pas entrer en
conflit, et se lance tous les matins.

Une **mise à niveau** va chercher l'amont dont un fork DESCEND — un autre
dépôt, chez une autre organisation — et rejoue les commits que le fork porte
en propre. Elle peut entrer en conflit et réécrit un historique, donc elle se
constate avant de s'appliquer.

**Tirer** est la mise à jour d'un checkout déployé qui porte des commits ou des
modifications à lui : chaque dépôt intègre sa cible par les gestes de
`git pull` (avance rapide, rebase ou fusion), après une branche de sauvegarde,
et seulement ce que son essai à sec a montré. Entrée 3 de TODO › Exécution › Répertoire git ›
Repo, et le module Odoo `erplibre_info_git_fetch`.

Chaque commande git que ces outils envoient, lectures comprises, s'affiche
avant de partir, en `$ git -C <chemin> …` avec le chemin relatif à la racine
ERPLibre : la commande à recopier depuis la racine. Les lignes vont sur la
sortie d'erreur, si bien que le JSON de `script/git/repo_state.py` sur la
sortie standard reste intact. Elles s'affichent quand la sortie d'erreur est
un terminal, comme dans TODO ; `ERPLIBRE_GIT_ECHO=1` les force,
`ERPLIBRE_GIT_ECHO=0` les coupe. Une URL perd son utilisateur et son jeton
avant d'être affichée.

### Tirer les dépôts

Deux modes. **manifeste** (par défaut) tire la racine ERPLibre sur sa branche
suivie, régénère `.repo/local_manifests/erplibre_manifest.xml` par
`git_merge_repo_manifest.py` — gelé quand le manifeste local l'est déjà — puis
chaque clone intègre la cible de sa nouvelle entrée, HEAD détachée comprise. Un
clone détaché sans commit à lui — aucun qui manque à une référence de suivi —
passe sur sa cible par `checkout --detach`, comme `repo sync` (`bascule`),
quelle que soit la stratégie ; quand le manifeste mène un clone porteur de
commits locaux sur une autre ligne amont, le rebase ne rejoue que ces commits.
**branches** tire chaque clone sur la branche qu'il suit (`@{u}`), ou sur le
remote et la branche que lui donne son entrée du manifeste ; une HEAD détachée
est sautée. La racine est un dépôt comme les autres dans les deux modes.

La stratégie vaut `rebase` (par défaut), `ff` (avance rapide seulement : un
dépôt divergé reste tel quel) ou `merge`. Un dépôt en retard sur sa cible
avance rapidement quelle que soit la stratégie.

L'essai à sec ne fait que récupérer : aucune branche locale, aucune HEAD, aucun
arbre de travail ne bouge. Pour chaque dépôt, il montre la cible, les commits
entrants, ses commits à lui, si ses fichiers suivis sont modifiés (ils seront
mis de côté, puis réappliqués), s'il est superficiel, les fichiers locaux
ignorés que la cible se met à suivre (git les écraserait sans rien dire : le
tirage les copie d'abord dans sa passe, et les remet quand le dépôt revient à
son départ), puis le manifeste régénéré, les dépôts nouveaux et retirés, et les
fichiers de dépendances Python qui changent. Un tag du manifeste se récupère
sous `refs/repo_pull/tags/` : un tag local du même nom ne bouge jamais.

Le tirage refait l'essai à sec et n'écrit rien si un dépôt, sa cible ou son
HEAD a changé depuis celui qui a été montré. Avant de déplacer HEAD, il y pose
la branche `<branche>_avant_pull_<AAAAMMJJTHHMM>` — une référence seulement. Un
rebase ou une fusion en conflit est abandonné et le dépôt revient sur son
commit de départ, stash réappliqué (`conflit_annule`) ; les autres continuent.
Un `stash pop` en conflit laisse l'arbre sur le commit tiré et garde le stash,
avec la commande qui le réapplique (`stash_garde`). Un arbre encore modifié
après un `stash push` qui n'a rien gardé — un sous-module passé sur un autre
commit — est refusé ; le contenu modifié dans un sous-module ne compte pas comme
une modification. Rien n'est poussé. La passe s'inscrit sous
`tasks/git_repo_pull/<horodatage>/`, après chaque dépôt.

`--budget SECONDES` borne une passe : au-delà, aucun dépôt, aucun palier
d'approfondissement, aucun clonage ni aucune installation ne commence plus
(`saute_delai`), et la passe répond quand même. `erplibre_info_git_fetch` lui
donne un budget sous le délai de son appel. Un appel tué malgré tout emporte son
groupe de processus entier, et les sauvegardes de sa passe se relisent par leur
horodatage ; le redémarrage attend alors un nouvel essai à sec.

Un clone superficiel se récupère par `--shallow-since`, jamais `--depth`, qui
raccourcirait l'historique de HEAD. La borne est la plus ancienne frontière de
l'historique de HEAD moins une heure. Une frontière qu'une récupération pose
dans l'historique de HEAD (un commit daté avant son parent) est retirée, et une
frontière nouvelle de la cible plus récente que la borne — la fusion d'une
vieille branche, qui cache HEAD — est repoussée par `--deepen=1`, quatre fois au
plus : une telle avance rapide en reste une. Quand aucune base commune sûre
n'apparaît, l'essai à sec le dit et le tirage n'approfondit ce clone que sur
demande (réseau) : `--deepen` par paliers doublés, jusqu'à 1600 commits.

Un dépôt du manifeste régénéré qui n'est pas encore cloné ne se clone que sur
demande, par un `repo sync` restreint à son chemin : un simple `git clone`
casserait le `repo sync` suivant. Il est refusé quand `.repo/project.list`
nomme un projet que le manifeste abandonne, car `repo sync` effacerait son
arbre. Un projet retiré du manifeste reste sur le disque, intact.

Quand `poetry.lock` ou le `pyproject.toml` du couple actif change, le tirage
propose `poetry install --no-root` dans l'environnement virtuel d'Odoo ; il se
lance aussi plus tard, ou se saute avant un redémarrage. Un lien
`pyproject.toml` ou `poetry.lock` redirigé est un nouveau couple Python/Odoo :
il demande `make install`.

Chaque sauvegarde se restaure (le dépôt y revient ; son arbre ne doit porter
aucune modification suivie, être sur la même branche, ou détaché comme il
l'était, et sur le commit où la passe l'a laissé : un commit fait après le
tirage n'est jamais ôté, `head_deplacee`) ou se supprime, restaurée ou non.
Restaurer la racine remet aussi le manifeste local que la passe avait remplacé.

#### Tirer sans le menu

`script/git/repo_pull.py` écrit un objet JSON, pour un appelant qui montre
l'essai à sec et recueille le consentement, tel `erplibre_info_git_fetch`.
`--dry-run` liste dans `attendus` les épingles `<chemin>=<sha cible>:<sha HEAD>`
des dépôts qu'il tirerait ; `--apply` les reprend par `--expect`, et `--confirm`
doit valoir la version d'Odoo active (code de sortie 2 sinon). Un plan qui a
changé n'écrit rien (code de sortie 4). Les clones superficiels demandent
`--approve-deepen` et les épingles d'`attendus_superficiel`, les nouveaux dépôts
`--approve-clone` et un `--expect-clone` par chemin de `plan_nouveaux` ;
`--approve-deps` lance `poetry install` à la fin. `--path` restreint la passe à
un dépôt (`.` est la racine), `--pass` donne son horodatage et `--budget` son
délai. Le code de sortie 5 dit qu'une autre passe tient le verrou du checkout.

```bash
.venv.erplibre/bin/python script/git/repo_pull.py --dry-run --pretty
.venv.erplibre/bin/python script/git/repo_pull.py --dry-run --mode branche --strategy ff
.venv.erplibre/bin/python script/git/repo_pull.py --apply --confirm 18.0 --expect odoo18.0/addons/OCA_web=TARGET_SHA:HEAD_SHA
.venv.erplibre/bin/python script/git/repo_pull.py --list-backups
.venv.erplibre/bin/python script/git/repo_pull.py --restore-backup odoo18.0/addons/OCA_web=18.0_avant_pull_20260101T0800 --confirm 18.0
.venv.erplibre/bin/python script/git/repo_pull.py --delete-backup odoo18.0/addons/OCA_web=18.0_avant_pull_20260101T0800 --confirm 18.0
.venv.erplibre/bin/python script/git/repo_pull.py --install-deps --confirm 18.0 --pass 20260101T0800
```

### D'où descend un fork

git-repo ne connaît que le remote qui sert à CLONER, et pour un fork c'est
celui du fork. Trois attributs portent ce qu'il ne sait pas exprimer :

```xml
<project name="web.git" path="odoo18.0/addons/OCA_web"
         remote="ERPLibre_origin_OCA" revision="18.0_dev"
         fork-upstream-remote="OCA" fork-upstream="18.0" />
```

`fork-upstream-remote` nomme le `<remote>` amont, dont le `fetch` donne l'URL.
`fork-upstream-name` ne paraît que sur un fork RENOMMÉ, où le nom du dépôt
amont diffère. `fork-upstream` nomme la branche amont ; son ABSENCE, alors que
le remote est déclaré, dit que l'amont ne porte rien pour cette version
d'Odoo — ce qui n'est pas la même chose qu'un amont inconnu.

L'amont vit dans le clone sous un remote qui porte le nom de
`fork-upstream-remote` — `OCA` ci-dessus, à `https://github.com/OCA/web.git` —
si bien que sa branche se lit `OCA/18.0`, dans tig, dans `git log` et dans le
reflog du rebase, et que sur un clone complet un simple `git fetch OCA` la rafraîchit à la main. La
passe à sec pose ce remote quand il manque, récupère la branche amont dans sa
branche de suivi `refs/remotes/OCA/18.0`, puis prédit la fusion en mémoire.
Rien d'autre ne s'écrit : aucune branche locale n'est créée ni déplacée, HEAD
et l'arbre de travail ne bougent pas.

```bash
PYTHONPATH=. ./.venv.erplibre/bin/python script/git/repo_upgrade.py --diagnostic
PYTHONPATH=. ./.venv.erplibre/bin/python script/git/repo_upgrade.py --upstream
PYTHONPATH=. ./.venv.erplibre/bin/python script/git/repo_upgrade.py --add-remotes
```

Quand le gel a écrit la base amont d'un fork (`fork-upstream-freeze-revision`, voir
[Geler la base amont](#geler-la-base-amont)), la passe à sec compte aussi les commits amont depuis le gel, ou signale
en rouge un amont réécrit depuis : la base gelée n'est plus dans son historique.

`État des forks et de leurs amonts` (TODO › Exécution › Répertoire git › Repo) liste ensuite, numérotés à partir de 1, les forks
qui portent à la fois un commit gelé et une base amont gelée : `<base>..<gel>` et `+N à nous`, les commits du fork
entre les deux, lus dans le clone sans réseau. Un fork non cloné, dont le clone n'a pas l'un des deux commits, ou
dont l'historique superficiel ne relie plus la base au commit gelé, affiche son motif à la place ; rien n'est
récupéré. `N` ouvre cette plage dans tig — `git log --oneline --graph` sans
tig — et `a` les ouvre l'une après l'autre, en s'arrêtant sur un tig qui ne sort pas par `q`.

### Ajouter les remotes amont

`Ajouter les remotes amont`, l'entrée 4 de TODO › Exécution › Répertoire git › Repo, ou
`--add-remotes`, ne fait que cela, sur chaque fork, sans diagnostic : poser le
remote amont nommé, puis récupérer sa branche. L'entrée du menu passe chaque
version d'Odoo du checkout, chaque arbre `odoo<V>/` qui a un manifeste, en
ordre croissant et non la seule active ; en ligne de commande,
`--add-remotes --all-versions` fait de même, et `--version` seul en choisit une.
Le remote est posé avec
`--no-tags`, et chaque fetch le passe aussi : les tags de l'amont ne se mêlent
jamais à ceux du clone. Il est posé avec `-t <branche>` : sa refspec ne suit
que la branche amont déclarée, si bien que `git fetch OCA` amène `OCA/18.0` et
non chaque branche de l'amont. Un remote de ce nom déjà là à la même URL, lue
brute dans la configuration git sans réécriture `insteadOf`, sert tel quel,
avec sa propre refspec ; l'écriture https et l'écriture ssh d'un même dépôt,
`https://github.com/OCA/web.git` et `git@github.com:OCA/web.git`, comptent pour
la même URL, si bien que `make repo_use_all_ssh` ne fait pas du remote une
collision. Un remote qui vise un autre dépôt n'est jamais touché : le rapport montre l'URL en place
et la commande qui la corrige, `git -C <chemin> remote set-url <remote> <url>`,
et la passe à sec rend ce fork non comparable.

Un clone superficiel — le fork du cœur d'Odoo, cloné avec `clone-depth` —
reçoit le remote mais aucun fetch : y récupérer l'amont complet rapatrierait
tout son historique. Le remote est marqué `skipFetchAll`, si bien que
`git fetch --all`, et la récupération des commits manquants de la comparaison
des gels, le laissent de côté. Le rapport donne la commande qui le récupère à
la profondeur du manifeste, `git -C <chemin> fetch --depth=<clone-depth>
<remote> <branche>` : sur ce clone, c'est le seul fetch du remote qui le garde
superficiel, et un simple `git fetch OCA` rapatrierait tout l'historique de la
branche. La passe à sec, elle, ne pose ni remote ni fetch sur un clone
superficiel. Un fork dont l'amont est deviné, sans `fork-upstream-remote`, ou
qui n'a pas de branche `fork-upstream`, ne reçoit rien et figure parmi les
forks sautés avec son motif ; un amont deviné reste récupéré par l'URL dans la
passe à sec, dans `FETCH_HEAD` seulement.

Sans historique, un clone superficiel n'a pas de base de fusion avec son amont,
et le diagnostic le laisse hors de la mise à niveau. La passe à sec et
l'application proposent alors de l'approfondir, après le rapport, avec non
comme réponse par défaut : la branche que suit le fork d'abord, en entier,
`git fetch --unshallow <remote> <branche>`, puis sa branche amont complète, un
clone après l'autre. Ni branche locale ni arbre de travail ne bougent. Le
diagnostic tourne ensuite de nouveau, et le fork se rebase comme tout clone
complet. Un clone qui n'a pas pu être complété affiche les mêmes commandes, à
lancer à la main.

Un remote posé dans le clone ne fait pas partie de l'état de git-repo : un
`repo sync --force-sync` qui réécrit le répertoire git le perd, et la passe à
sec suivante ou `Ajouter les remotes amont` le repose. Le gel ne compte pas les
branches de suivi de ce remote comme la preuve que le fork porte un commit.

### Appliquer la mise à niveau

`Appliquer la mise à niveau` (TODO › Exécution › Répertoire git › Repo) demande une confirmation (`o/N`), puis
traite chaque fork que la passe à sec marque à rebaser, en conflit, absorbé par l'amont ou en retard sur l'amont. Rien
n'est poussé. Chaque fork reçoit une branche datée `<branche>_maj_<AAAAMMJJ>`, créée sur HEAD, où :

- un fork qui porte des commits en propre les rejoue sur la branche amont de son remote nommé : `rebase OCA/18.0`
  (`FETCH_HEAD` pour un amont récupéré par l'URL), où git écarte de lui-même nos
  commits que l'amont a déjà repris. Seulement quand l'amont a été réécrit depuis le gel — la base gelée n'est plus
  dans son historique —, que le commit gelé est dans l'historique de HEAD et la base sous le commit gelé, seuls les
  commits posés depuis la base se rejouent : `rebase --onto OCA/18.0 <base>`, pour que l'ancien amont ne se rejoue
  pas comme nôtre. Une base que le fork a dépassée rejouerait comme nôtres les commits amont entre elle et HEAD : elle
  revient au rebase ordinaire. Le mode retenu et sa raison s'inscrivent dans la passe ;
- un fork sans commit propre, en retard sur l'amont, avance en fast-forward : `merge --ff-only OCA/18.0`.

Deux refus précèdent toute écriture : un arbre de travail dont des fichiers suivis sont modifiés, sur lequel git
refuserait le rebase, et une branche du fork dont la pointe connue du clone n'est pas un ancêtre de HEAD — le distant
porte des commits que HEAD n'a pas, et publier le résultat les perdrait. Un rebase que git refuse de commencer est
rapporté comme tel, et non comme un conflit, de même qu'un fast-forward refusé. L'un comme l'autre peut laisser l'arbre
à moitié écrit — un checkout interrompu par un lien symbolique qu'un système de fichiers distant comme sshfs refuse, ou
par un dossier sans droit d'écriture — : le dépôt est donc remis où la passe l'a pris, par `checkout -f` vers sa branche
ou son commit de départ, les fichiers de l'amont apparus hors suivi depuis sont effacés et la branche datée est
supprimée. Si ce retour échoue, la branche datée reste et le rapport affiche la commande à lancer à la main. Chaque passe s'enregistre sous `tasks/git_repo_upgrade/`, qui n'est pas
versionné.

#### File des conflits

Un rebase arrêté sur un conflit est laissé en l'état : c'est là que la résolution se fait. La file des conflits liste
les dépôts dont un rebase est en cours, lus dans les clones eux-mêmes : un rebase terminé à la main sort de la file.
Sur chacun : ouvrir un shell, montrer le diff en conflit, garder le nôtre, prendre l'amont, continuer le rebase, sauter
le commit, abandonner le rebase, ou revenir à l'état géré par repo. « Garder le nôtre » garde la version du fork, bien
que git la nomme `theirs` pendant un rebase. Un geste qui termine le rebase inscrit son issue dans la passe, que la
publication lit. Un rebase terminé hors du menu se relit en entrant dans la file, le rapport ou la publication : un
dépôt dont la branche datée contient l'amont de la passe compte comme rebasé, où que soit HEAD, puisque c'est cette
branche que la publication pousse ; un dépôt détaché sur son commit de départ comme revenu à repo ; tout autre est
listé et laissé tel quel.

#### Publier les forks mis à niveau

`Publier les forks mis à niveau` pousse les branches datées de la dernière passe, rebasées ou avancées, sur la branche
de leur fork. Une liste de numéros, ou `all`, les choisit ; chaque dépôt montre son remote, la branche datée et la
branche du fork, l'ancienne et la nouvelle pointe, et si le push est forcé, et rien ne part sans confirmation.

Chaque push porte `--force-with-lease` sur la pointe distante inscrite dans la passe, vide quand la branche n'existait
pas au distant : un fast-forward n'est pas forcé, un historique réécrit l'est. Un distant qui a bougé depuis la passe
refuse la publication : une pointe suivie qui a quitté celle inscrite l'arrête avant tout envoi, de même, avant un
push forcé, la pointe que le distant annonce par `git ls-remote`, et git refuse le push si le distant lui-même a bougé ;
la passe est à refaire. Avant un push forcé, l'ancienne pointe distante, et le commit
gelé quand il en fait partie, doivent rester atteignables par un tag ou une autre branche que porte le remote du fork,
lus par `git ls-remote` au moment de publier : une référence locale ou un suivi périmé ne dit pas ce que le distant
garde. Sinon le menu demande un tag ou une branche, au nom proposé et modifiable —
`ERPLibre/v<version>_odoo<version d'Odoo>`, suffixé de `_<AAAAMMJJ>` quand il est pris, ou
`<branche>_avant_maj_<AAAAMMJJ>` — et le pousse AVANT le push forcé. Une branche ne fait que se créer, jamais se
déplacer sur une branche existante. Une fois le push accepté, le clone est détaché sur le commit poussé, comme git-repo
l'attend, et la branche datée reste.

Le manifeste porte encore les anciens commits gelés : le menu propose de geler de nouveau sur-le-champ. Committer
ensuite `manifest/` :

```bash
make repo_freeze UPSTREAM=1
git add manifest/
git commit -m "[UPD] manifest: freeze the forks rebased on upstream"
```

### Forker un dépôt pour une organisation

`Forker un dépôt pour une organisation` (TODO › Exécution › Répertoire git) liste les projets GitHub des manifestes
de la version active, filtrés par une partie de leur chemin ou de leur nom. Choisissez-en un et nommez l'organisation,
ou votre propre compte, qui reçoit le fork. Trois questions suivent, chacune avec son défaut :

- Pour un projet qui est déjà un fork, l'amont que garde le nouveau fork : celui d'origine (défaut), et le remote
  devient `<Organisation>_origin_OCA` avec des attributs `fork-upstream-*` inchangés ; ou le fork actuel, et le remote
  devient `<Organisation>_origin_ERPLibre`, `fork-upstream-remote` nomme l'ancien remote, `fork-upstream` sa branche
  et `fork-upstream-freeze-revision` son commit gelé. Un projet qui n'est pas un fork prend son ancienne source pour
  amont.
- Les branches à copier : la branche active seulement (défaut), créée dans le fork sur le commit gelé, ou toutes les
  branches de la source.
- Une fois le fork fait, si le manifeste le prend, et dans quelles versions : l'active par défaut, les autres par leur
  numéro. `revision` et `freeze-revision` ne changent pas : le fork porte les mêmes commits.

Le jeton GitHub est `EL_GITHUB_TOKEN`, exporté dans le shell qui ouvre TODO, ou celui que l'assistant du jeton range dans le coffre KeePass d'ERPLibre ; `env_var.sh` est lu en dernier, mais il est versionné et emporterait le jeton dans un commit. Un dépôt du même nom déjà dans
l'organisation est repris s'il appartient au même réseau de forks, et refusé sinon. Committez `manifest/`, puis
synchronisez les dépôts pour que le clone suive le fork.

### Geler les versions

Chaque `<project>` d'un fichier source garde sa BRANCHE dans `revision`. Le gel écrit le commit de son clone à côté,
dans `freeze-revision` :

```xml
<project name="web.git" path="odoo18.0/addons/OCA_web"
         remote="ERPLibre_origin_OCA" revision="18.0_dev"
         freeze-revision="0123456789abcdef0123456789abcdef01234567" />
```

UN seul fichier porte donc les deux lectures. Laquelle s'applique est un argument de l'installation ou de la
reconfiguration, conservé nulle part : le même checkout suit les commits ou les branches selon la façon dont il est
reconfiguré.

#### Écrire le gel

Le gel écrit dans les trois fichiers de la version d'Odoo active (`.odoo-version`), pour 18.0
`manifest/git_manifest_odoo18.0.xml`, `manifest/git_manifest_odoo18.0_dev.xml` et
`manifest/git_manifest_extra_odoo18.0.xml`, puis dans le manifeste privé de cette version,
`private/manifest/git_manifest_private_odoo18.0.xml`, s'il existe, et ne touche aucun clone. Chaque projet est gelé
dans le fichier qui le déclare : un dépôt du manifeste privé n'atteint jamais `manifest/`, et l'inverse. Les autres
fichiers fusionnés et les fragments communs `git_manifest_erplibre*.xml` sont lus mais jamais écrits. Les versions
listées dans `.repo/installed_odoo_version.txt`, celles d'un checkout multi-version comme en demande une migration,
voient aussi leur gel appliqué par la fusion : `--all-versions`, ou `make repo_freeze ALL_VERSIONS=1`, écrit aussi les
mêmes fichiers de chacune, si bien que le checkout est épinglé en entier ; chaque version a ses propres chemins
(`odoo<V>/…`). Sans lui, seule la version active s'écrit ; dans TODO, Geler les versions le demande, Non par défaut,
seulement quand d'autres versions sont installées, et la ligne du gel du menu Repo nomme alors les versions qu'elle
compte. `--dry-run` montre ce qui changerait, `--source` n'écrit
qu'une partie de ces fichiers, ceux de la version active ou d'une version installée, et se répète ; un fichier hors
d'eux est refusé, puisque la reconfiguration ignorerait son gel :

```bash
.venv.erplibre/bin/python script/git/git_freeze_manifest.py --dry-run
make repo_freeze
git add manifest/
git commit -m "[UPD] manifest: freeze the versions of v#.#.#"
```

Ne sont pas gelés, et sont listés :

- un projet qui n'est pas cloné, laissé tel quel ;
- un projet qu'un autre fichier fusionné définit aussi : la fusion garde l'une des définitions selon l'ordre des
  fichiers, et le gel n'en écrit qu'une ;
- un clone dont aucune branche distante ne contient le commit, puisqu'une installation neuve ne pourrait pas aller le
  chercher : le pousser d'abord.

Un clone aux modifications non commitées est gelé sur son commit, avec un avertissement : ses modifications ne font pas
partie du gel. La commande sort avec 1 quand rien n'a été gelé. Un gel écrit dans le manifeste privé se commite avec
`private/`, que seul un dépôt privé porte.

#### Geler la base amont

Le commit gelé d'un fork ne dit pas sur quel commit amont il repose. `--upstream`, ou `make repo_freeze UPSTREAM=1`,
l'écrit aussi à côté des attributs du fork, dans `fork-upstream-freeze-revision` : la base de fusion du commit gelé et
de la branche amont.

```xml
<project name="web.git" path="odoo18.0/addons/OCA_web"
         remote="ERPLibre_origin_OCA" revision="18.0_dev"
         freeze-revision="0123456789abcdef0123456789abcdef01234567"
         fork-upstream-remote="OCA" fork-upstream="18.0"
         fork-upstream-freeze-revision="fedcba9876543210fedcba9876543210fedcba98" />
```

```bash
.venv.erplibre/bin/python script/git/git_freeze_manifest.py --dry-run --upstream
make repo_freeze UPSTREAM=1
```

C'est la seule partie du gel qui passe par le réseau, elle se demande donc : dans TODO, le gel demande d'abord s'il
gèle aussi la base amont, Non par défaut, et la réponse vaut pour la passe à sec comme pour l'écriture. Seul un fork
dont l'amont est DÉCLARÉ est interrogé, `fork-upstream-remote` nommant un `<remote>` des fichiers fusionnés et
`fork-upstream` sa branche : une URL devinée à partir du nom du remote pourrait viser un autre dépôt. La branche amont
est récupérée dans `FETCH_HEAD`, quatre forks à la fois, et la base se calcule aussitôt. Ce fetch range des objets
dans le clone ; il ne déplace ni branche ni référence et ne touche pas l'arbre de travail.

Un clone superficiel s'approfondit jusqu'à ce qu'une base apparaisse : le côté fork le long de sa branche, depuis l'URL
de son remote, puis l'amont à la même profondeur, en doublant de 50 à 1600 commits. Seul de l'historique s'ajoute. Une
base n'est retenue que si aucune frontière du clone superficiel n'est joignable depuis le commit gelé ou l'amont sans
passer par elle : derrière une frontière peut se trouver une meilleure base, alors qu'un commit commun plus ancien reste
joignable par le second parent d'une fusion.

Pour chaque fork, le rapport donne le commit gelé, sa base, les commits du fork depuis cette base et son retard sur
l'amont ; ce retard s'affiche, il ne s'écrit jamais. Un fork sans base est listé avec son motif, et son commit est
gelé quand même :

- `upstream not declared` : l'amont n'est pas déclaré ;
- `no upstream branch` : l'amont ne porte rien pour cette version d'Odoo ;
- `upstream unreachable`, ou `fork unreachable` quand un clone superficiel a besoin du remote du fork pour
  s'approfondir ;
- `shallow: no base within 1600` : aucune base sûre dans les 1600 commits ;
- `no merge base` : les historiques n'ont aucun commit en commun ;
- `ambiguous merge base` : plusieurs bases de fusion, et aucune à choisir.

La base ne vaut que pour le commit gelé à côté d'elle : un gel qui change `freeze-revision` sans calculer de base la
retire, et un gel sans `--upstream` ne la garde que tant que le commit ne change pas. `make repo_unfreeze` retire les
deux attributs. Comme `freeze-revision`, elle n'atteint jamais git-repo : la fusion la consomme, et la retire des
fichiers que le gel n'écrit pas. L'en-tête de TODO › Exécution › Répertoire git › Repo compte les forks qui ont une base amont, lue
dans les fichiers sans réseau.

#### Geler les branches

`--branches`, ou `make repo_freeze BRANCHES=1`, écrit aussi dans `revision` la branche de chaque clone, quand elle
diffère de celle du manifeste : un clone que la mise à jour des forks laisse sur sa branche datée
`<branche>_maj_<AAAAMMJJ>` fait suivre cette branche à la reconfiguration, tandis que `freeze-revision` épingle son
commit. Une tête détachée ne change rien, et une `revision` qui est déjà un commit n'est jamais remplacée par une
branche.

Seule une branche que le remote du projet porte, sa branche de suivi contenant le commit gelé, s'écrit ; les autres
sont listées, et leur projet garde sa branche : `branch not on the remote`, `branch ahead of the remote`,
`branch diverged from the remote`. Le script ne pousse rien. Dans TODO, le gel demande après la base amont s'il gèle
aussi les branches, Non par défaut ; avant la passe à sec, il liste les branches absentes de leur remote ou en avance
sur lui et propose de les pousser, toutes, une à une ou aucune, aucune par défaut. Chaque push porte la branche locale
sur la branche homonyme, jamais de force : une branche divergente reste listée. `make repo_unfreeze` garde `revision`.

Une `revision` datée revient à sa branche de base, avec ou sans `--branches`, dès que la branche de base du remote
contient le commit gelé : c'est l'état que laisse la publication d'une passe, la copie datée poussée sur la branche du
fork et le clone détaché dessus. La mise à jour des forks travaille toujours sur la branche de base : une passe nomme
`<branche>_maj_<AAAAMMJJ>` et publie sur `<branche>`, jamais sur une copie datée, et le nettoyage des branches
fusionnées ne propose jamais la branche que suit le manifeste.

#### Pousser les dépôts vers un remote

TODO › Exécution › Répertoire git › Repo › Pousser les dépôts vers un remote, ou `make repo_push_remote REMOTE=<nom>`,
pousse chaque dépôt cloné de la version d'Odoo active vers un remote des clones, huit à la fois, jamais de force : un
distant qui porte des commits que le clone n'a pas refuse la mise à jour, et le refus est rapporté. Le remote est l'un
de ceux que les clones portent déjà, ou un remote neuf posé à partir de l'URL de base d'une forge (`URL=`) : chaque
clone reçoit `<base>/<propriétaire>/<dépôt>.git`, le propriétaire étant le dernier segment de l'URL `fetch` du remote
de son manifeste, si bien que la forge reçoit la même arborescence que l'hôte d'origine. Un remote neuf ne peut pas
prendre le nom d'un remote du manifeste, dont git-repo réécrit l'URL à chaque synchronisation ; il ne récupère pas les
étiquettes et `skipFetchAll` l'écarte de `git fetch --all`. Un clone où ce nom vise déjà un autre dépôt le garde et
est laissé de côté.

Le contenu se demande, le plus léger par défaut : `manifest`, le commit extrait sur la branche que suit le manifeste,
sans suffixe daté ; ou `all` (`MODE=all`), chaque branche locale, chaque branche de suivi du remote du manifeste et
chaque étiquette. Un clone superficiel se pousse tel quel, sauf si tout son historique est récupéré d'abord, ce que
TODO demande et que `UNSHALLOW=1` réclame : beaucoup de serveurs refusent un historique tronqué. `DRY_RUN=1` montre les
refspecs et ne pousse rien.

Quand le gel propose de pousser les branches qu'il ne peut écrire, il les pousse de la même façon, en parallèle, et
peut viser un autre remote des clones ; le gel n'écrit toujours une branche que si le remote du manifeste la porte.

TODO demande d'abord s'il pousse aussi le dépôt ERPLibre, celui qui porte `manifest/`, Oui par défaut : sa branche
extraite part sous le même nom vers `<base>/<propriétaire>/<dépôt>.git`, le propriétaire et le nom lus dans son URL
`origin`, pour qu'une installation neuve puisse partir de la forge.

Au lieu d'une URL, `qemu` crée la forge dans une VM QEMU locale (Ubuntu 24.04, 4 vCPU, 4 Go, 60 Go ; de 15 à 40
minutes, `sudo` pour créer la VM). Une fois cloud-init terminé, qui fait approuver le cache de téléchargement de l'hôte,
la VM reçoit le code de ce checkout par un bundle git, `.venv.erplibre` seul, sans Odoo, puis Forgejo en push-to-create, inscriptions fermées, dépôts privés par défaut et push de clone superficiel
accepté. Le compte administrateur ne doit pas porter le nom d'un propriétaire des dépôts, casse mise à part. Son mot de
passe, tiré au hasard et passé par l'entrée standard, et le jeton créé avec lui se rangent dans le coffre KeePass
(`Forgejo admin <hôte:port>`, `Forgejo token <hôte:port>`) ; sans coffre, le mot de passe s'affiche une fois. Votre clé
publique SSH est ajoutée à ce compte, et la clé d'hôte de la forge remplace toute ancienne clé de la même adresse dans
`~/.ssh/known_hosts`. L'URL web et le jeton de la forge restent connus de la session : la préparation de la forge ne
demande ni jeton ni accord pour le HTTP en clair, qui ne traverse que le pont libvirt de la machine. Une étape échouée
laisse la VM en place avec son journal, `~/.erplibre/forge/<vm>.log`.

#### Synchroniser depuis une forge : une surcouche de manifeste privée

Après un push vers un remote de forge, TODO propose, Non par défaut, d'écrire
`private/manifest/git_manifest_forge_<remote>.xml` ; TODO › Repo › Synchroniser depuis une forge l'écrit ou la retire
à tout moment. La surcouche ne porte que des éléments `<remote>` : chaque remote du manifeste des dépôts poussés garde
son nom et prend `<base>/<propriétaire>/` pour `fetch`. Le fichier est inscrit en dernier dans
`private/default_git_manifest.csv`, et la fusion donne le dernier mot au dernier fichier qui définit un remote : les
projets, révisions et gels ne changent pas, et l'adresse de la forge reste hors de `manifest/` ; la base amont du gel
(`UPSTREAM=1`) ignore la surcouche, la forge ne portant pas les amonts des forks. Un remote est redirigé en entier :
les projets des manifestes fusionnés qu'il sert sans être sur la forge, ceux des fragments communs à toutes les
versions par exemple, sont listés, et le choix porte alors sur `partial` (par défaut : seuls les remotes dont chaque
projet est sur la forge), `all` ou `cancel`. Depuis le menu, un clone compte comme présent sur la forge quand son remote
vise `<base>/<propriétaire>/<dépôt>.git` et que `git ls-remote` y trouve la branche de son manifeste. Elle prend effet
à la reconfiguration suivante, que TODO propose dans le mode actuel du checkout, Non par défaut ; retirer le fichier
puis reconfigurer ramène les URL d'origine. Le nom du remote doit convenir à un nom de fichier : lettres, chiffres,
`.`, `-`, `_`.

#### Ouvrir des pull requests sur une forge

TODO › Repo › Ouvrir des pull requests sur une forge prend un remote de forge des clones et chaque clone dont la
branche extraite n'est pas celle de son manifeste. Après une seule confirmation, chaque branche se pousse sous son nom,
en parallèle et jamais de force, puis une pull request va d'elle vers la branche du manifeste dans le même dépôt de la
forge, titrée du sujet de son dernier commit. Un clone est écarté quand la branche du manifeste manque sur la forge, ou
qu'elle porte déjà le commit de la branche. Une pull request ouverte pour la même paire est reprise, jamais doublée.

Quand le checkout ERPLibre porte le même remote, TODO offre aussi, Oui par défaut, une pull request pour ERPLibre
lui-même, de sa branche extraite vers une base demandée : la branche par défaut du dépôt de la forge quand elle
diffère de la branche extraite, sinon `develop`, ou `master` quand la branche extraite est `develop`. Le dépôt
ERPLibre doit déjà être sur la forge. Une base absente de la forge s'offre au push, Non par défaut, depuis la branche
locale ou sa branche de suivi `origin`, jamais forcé. Actions s'active ensuite sur ce dépôt (voir CI sur la forge plus
bas), avant l'ouverture de la pull request ; une forge qui ne rapporte pas Actions sur le dépôt est signalée. Une
forge qui refuse d'activer Actions (réservé aux administrateurs du dépôt), ou le laisse éteint, donne un
avertissement, et la pull request s'ouvre quand même.

#### Suivre les pull requests d'une forge

TODO › Repo › Suivre les pull requests d'une forge prend un remote de forge des clones et lit, par l'API, le dépôt de
la forge de chaque clone qui le porte, plus le dépôt ERPLibre quand il porte le même remote. Une pull request concerne
un clone quand sa tête est l'une de ses branches locales, venue du même dépôt de la forge et non d'un fork homonyme, ou
quand sa base est la branche du manifeste du clone. Toutes les ouvertes sont lues ; parmi les fermées, les cinq
modifiées le plus récemment. Chaque ligne donne l'état (ouverte, brouillon, fusionnée, fermée), le nombre de
commentaires (💬, le champ `comments` de la pull request), puis, pour une ouverte, la revue — le dernier avis décisif
de chaque relecteur : une demande de changements l'emporte sur les approbations — et la CI, le statut combiné du
commit de tête, que Forgejo Actions renseigne. Une fusionnée dit si son commit de fusion est déjà dans la branche
locale de sa base. Les titres et les URL viennent de la forge : leurs caractères de contrôle s'affichent en `?`. Un
dépôt absent de la forge est signalé et les autres continuent.

Le travail fusionné qui manque aux branches locales est ensuite proposé, une ligne par dépôt et par base, par
numéros, `all`, ou Entrée pour aucun. Le rapatriement tourne sous le verrou des passes de tirage, ERPLibre d'abord,
puis les clones en parallèle. Le fetch ne déplace que la ref de suivi `<remote>/<base>`. Une branche locale absente
est créée, sans configuration de suivi, si bien que `repo sync` et `repo prune` l'ignorent ; une branche existante
n'avance qu'en fast-forward : extraite, sur un arbre sans modification suivie ; sinon git refuse un non-fast-forward
et une branche extraite dans un autre worktree. Une branche locale en avance, divergée, ou qu'un clone superficiel ne
permet pas de comparer reste telle quelle et est signalée, comme un clone au milieu d'un rebase ou d'une fusion.
Aucune branche extraite ne change hors d'un fast-forward, aucune branche n'est supprimée, rien n'est poussé et rien
ne s'écrit sur la forge. Un commit fusionné qui manque à la branche de suivi du remote du manifeste est signalé : la
synchronisation suivante ramènerait la pointe de l'amont ; le pousser (Pousser les dépôts vers un remote, mode `all`)
ou synchroniser par une surcouche de ce remote.

Quand le checkout a un gel, le gel des projets déjà gelés avance ensuite vers le commit rapatrié, vers l'avant
seulement : le commit fusionné doit descendre du commit gelé, et le projet doit être déclaré avec un `path` et
fusionné dans sa branche du manifeste. Le commit doit aussi être publié à l'URL du manifeste — un commit présent sur
la forge seulement casserait toute installation sans la surcouche privée, puisque `manifest/` est versionné ; la
commande pour le pousser est affichée sinon. TODO montre chaque fichier et chaque projet, puis écrit après une
confirmation, Non par défaut. Changer le gel retire `fork-upstream-freeze-revision`, et les fichiers des autres
versions d'Odoo qui portent le même gel avancent aussi. Le jeton n'a pas besoin de la portée `issue` : tout se lit
par les routes des pull requests et du dépôt.

#### Préparer une forge Forgejo

Un remote neuf posé à partir de l'URL d'une forge propose, avant le push, de vérifier la forge par son API (Forgejo,
`/api/v1`) et de créer les organisations manquantes, privées : le push-to-create ne crée jamais le propriétaire d'un
dépôt, chaque organisation doit donc exister avant le premier push. Les noms se comparent sans égard à la casse, comme
le fait Forgejo, et un nom que Forgejo refuse (lettres, chiffres, `-`, `_`, `.`, 40 caractères au plus) est signalé,
pas envoyé. Les dépôts se créent par l'API seulement sur demande, privés et vides : une forge réglée en push-to-create
les crée au premier push. Ce qui existe déjà est repris, jamais modifié. Un propriétaire qui est le compte du jeton
reçoit ses dépôts sur ce compte ; un autre compte utilisateur est signalé et laissé de côté.

L'API se trouve à l'URL web de la forge, demandée quand le remote est une URL SSH. Le jeton d'accès, avec les portées
`write:organization`, `write:repository` et `write:user`, vient de `EL_FORGEJO_TOKEN`, puis du coffre KeePass
d'ERPLibre, une entrée par forge (hôte et port) dans le groupe `ERPLibre Forgejo`. Sinon TODO propose trois façons, la
première par défaut : le coller sans écho ; le créer par l'API avec l'identifiant et le mot de passe du compte, qui demande en HTTP clair vers un autre hôte sa propre confirmation, Non par défaut ; ou le
créer sur l'hôte de la forge par SSH avec la CLI d'administration de Forgejo, aux chemins de l'installateur du dépôt et
avec `sudo` sans mot de passe (`sudo -n -u git /usr/local/bin/forgejo admin user generate-access-token … --raw`). Il
peut ensuite être rangé dans le coffre ; sans coffre configuré, TODO propose d'en créer un, par le même parcours que
les secrets VPN : un chemin, un mot de passe maître saisi deux fois, un fichier en mode 0600, et `kdbx.path` écrit dans
la configuration privée, que git ne suit pas. Un jeton refusé peut se ressaisir, et le nouveau remplace l'entrée
rangée. Il ne circule que dans
l'en-tête `Authorization`, jamais dans une URL ni dans `env_var.sh`, que le dépôt suit, et un message d'erreur qui le
porterait le masque. Le client ignore `~/.netrc`, qui remplacerait sinon le jeton par un mot de passe, et ne suit
aucune redirection, qui changerait une création en lecture. HTTP en clair vers un autre hôte que cette machine demande
confirmation, Non par défaut. Sans menu, `make forge_prepare URL=<URL web>` fait de même (`CREATE_REPOS=1`,
`DRY_RUN=1`), et refuse HTTP en clair sauf avec `--allow-http`.

#### Suivre les origines : miroirs sur la forge

TODO › Repo › Suivre les origines : miroirs sur la forge donne à chaque dépôt `<propriétaire>/<dépôt>` de la forge un
miroir natif Forgejo `<propriétaire>-mirror/<dépôt>` : une organisation privée par propriétaire, le nom du dépôt
inchangé. Un miroir est en lecture seule, il n'accepte ni push ni pull request, d'où un espace de noms à part ; une
organisation de miroirs dont le nom recouvre celui d'un propriétaire connu, sans égard à la casse, est écartée, comme
un propriétaire dont le nom finit déjà par `-mirror`. La forge rafraîchit chaque miroir à l'intervalle choisi à la
création (`1h` par défaut, `10m` au moins, le `[mirror] MIN_INTERVAL` de Forgejo). L'origine est le remote du
manifeste du projet, le fork sur GitHub, et non l'amont de ce fork ; ERPLibre lui-même se suit sur les branches
saisies, par défaut `develop` et `master` quand elles existent sous `refs/remotes/origin`, jamais une branche qui
porte une pull request ouverte sur la forge. Seule une origine lisible anonymement en https se suit : une origine
privée est signalée et écartée, et aucun jeton GitHub n'entre jamais dans la forge. Noms, collisions et configuration
se vérifient avant le premier appel à l'API ; un dépôt existant n'est jamais modifié, et celui qui n'est pas un miroir
compte comme un échec. Un dépôt qui n'est pas le miroir de l'origine du manifeste ne se suit pas, et la paire que
l'hôte porterait déjà pour son dépôt de travail se retire.

Un minuteur systemd sur l'hôte de la forge (`erplibre-forge-sync.timer`, toutes les heures, `Persistent`) avance
ensuite chaque branche de travail jusqu'à la pointe de son miroir, en fast-forward seulement. Il lit les dépôts nus de
la forge sur le disque et pousse du miroir vers le dépôt de travail par la forge, en HTTP local : les hooks tournent
et la base de chaque pull request se met à jour. Le push n'est jamais forcé : git refuse, côté client, une pointe qui
n'est pas un ancêtre de celle du miroir. Un dépôt de travail absent du disque ne reçoit rien, puisque la forge crée
les dépôts au push.

| État | Sens |
|---|---|
| `a_jour` | la branche de travail est la pointe du miroir |
| `avance` | avancée en fast-forward jusqu'à la pointe du miroir |
| `creee` | branche créée depuis le miroir (branches d'ERPLibre seulement) |
| `en_avance` | la branche de travail est en avance sur l'origine : du travail fusionné pas encore publié |
| `divergent` | les deux ont bougé ; laissée telle quelle, avec la date où c'est vu la première fois |
| `absente`, `absente_miroir` | la branche manque au dépôt de travail, ou au miroir |
| `depot_absent` | le dépôt de travail manque sur la forge |
| `refuse`, `erreur` | la forge ou git a refusé le push ; la passe échoue |

Une pull request fusionnée sur la forge met sa base `en_avance` ; dès que l'origine bouge aussi, elle devient
`divergent`. Cela se résout dans un clone : fusionner ou rebaser l'origine, puis pousser, ou publier le changement
en amont pour que l'origine le rattrape. L'entrée montre aussi la dernière passe (`s`) ou en lance une (`n`).

Sur l'hôte de la forge, la configuration vit dans `/etc/erplibre-forge-sync/config.json`, l'URL de la forge, la
racine des dépôts et le compte dans `/etc/erplibre-forge-sync/environment`, et l'état de la dernière passe dans
`/var/lib/erplibre-forge-sync/etat.json`. Le jeton, de portée `write:repository`, se crée sur l'hôte par la CLI
d'administration de Forgejo, se range dans `/etc/erplibre-forge-sync/token` (root, 0600) et n'atteint le service que
par `LoadCredential=` de systemd ; il ne quitte jamais l'hôte et ne s'affiche jamais. TODO envoie la configuration par
l'entrée standard, et rien de secret.

```bash
sudo systemctl start erplibre-forge-sync.service     # une passe maintenant
journalctl -u erplibre-forge-sync                    # son journal
sudo systemctl disable --now erplibre-forge-sync.timer
FORGE_SYNC_ACCOUNT=<compte> FORGE_SYNC_NEW_TOKEN=1 bash ~/.erplibre-forge-sync/install_forge_sync.sh
```

La dernière ligne remplace le jeton ; un ancien reste valide tant qu'il n'est pas révoqué dans l'interface web
(Paramètres › Applications). Il faut une forge posée par `install_forgejo.sh` et `sudo` sans mot de passe sur son
hôte. L'installateur refuse un `[repository] ROOT` sous `/home`, `/root` ou `/run/user` : l'unité pose
`ProtectHome=true`, et chaque dépôt rangé là se lirait `depot_absent`.

#### CI sur la forge : Forgejo Actions avec un runner hôte

Créer une VM de forge (`qemu` comme URL du remote) offre aussi, Oui par défaut, un runner de CI : `forgejo-runner` en
mode HÔTE, posé par `script/forgejo/install_forgejo_runner.sh` sous le compte système `forgejo-runner`, avec
l'étiquette `erplibre-host`. Pas de Docker : les jobs tournent directement dans la VM, qui reste petite et n'a besoin
ni d'images ni de registre. Un runner qui ne s'installe pas laisse une forge utilisable, et le journal dit pourquoi. La
somme de contrôle du binaire du runner est obligatoire, et le secret d'enregistrement partagé n'apparaît dans aucune
ligne de commande.

Les jobs appellent des outils de l'hôte directement, sans conteneur : `make`, `psql`, `openssl` et `git`.
L'installateur ajoute ceux qui manquent avec le gestionnaire de paquets qu'il trouve (`apt-get`, `dnf`, `zypper` ou
`pacman` ; `postgresql-client` sous Debian et Ubuntu, `postgresql` ailleurs) et n'en appelle aucun quand tous sont là :
le rejouer ne change rien. `FORGEJO_RUNNER_PACKAGES` remplace cette liste (noms de paquets séparés par des espaces) ;
vide, aucun paquet ne s'installe. Un hôte sans gestionnaire de paquets connu arrête l'installateur, sauf si cette
variable est vide. Sans ces outils, ce sont les tests qui les appellent qui échouent, pas l'installation. Les tests qui
committent posent leur propre identité git : le compte `forgejo-runner` n'a besoin d'aucune identité globale.

Actions s'active dans `app.ini`, clé par clé, jamais en réécrivant le fichier, et les dépôts créés ensuite n'ont pas
l'unité Actions (`[repository] DEFAULT_REPO_UNITS` sans `repo.actions`). Seul le dépôt ERPLibre lance des jobs : son
unité Actions s'active quand TODO ouvre sa pull request. Les dépôts d'addons, qui peuvent porter des
`.github/workflows` que Forgejo lirait, et les miroirs en lecture seule ne créent jamais de run. Une pull request
ouverte avant l'activation d'Actions reçoit sa CI à son prochain push.

Le workflow, `.forgejo/workflows/unit_test.yml`, lance `script/test/run_unit_test.sh` sur chaque pull request (`opened`,
`synchronize`, `reopened`), et sur aucun push. Un push sur la tête d'une pull request ouverte est un `synchronize`, y
compris une avance en fast-forward du minuteur des miroirs, et lance la CI sur du code venu de l'origine : l'entrée des
miroirs ne suit donc ni la branche extraite ni une branche qui porte une pull request ouverte. Cela se vérifie quand
l'entrée tourne : une pull request ouverte plus tard depuis une branche suivie reçoit un run à chaque avance du
minuteur. Le job rapatrie la tête de la pull request et sa base dans un dépôt nu persistant, le jeton du job ne passant
à git que par `GIT_CONFIG_*`, puis extrait la tête sur une branche de son nom, avec `origin` sur l'URL de la forge sans
jeton. `script/forgejo/ci_venv.sh` lie `.venv.erplibre` à un venv persistant sous
`/var/lib/forgejo-runner/cache/venv/<version de python>-<clé>`, la clé étant une empreinte de
`conf/python-erplibre-version` et de `requirement/erplibre_require-ments.txt` : il ne se rebâtit que quand l'un d'eux
change, et les `EL_CI_VENV_KEEP` venvs les plus récents se gardent (3 par défaut). La création de la forge bâtit ce venv
d'avance : la première pull request ne l'attend pas. Le runner prend un job à la fois : l'installateur refuse une
`FORGEJO_RUNNER_CAPACITY` autre que 1, car l'élagage retirerait un venv qu'un job concurrent utilise encore.

Le modèle de confiance du mode hôte : le code d'une pull request tourne sous `forgejo-runner`, sans conteneur. Il peut
lire le jeton du runner et altérer les caches du venv et de git pour les jobs suivants. `ProtectHome` lui cache le
checkout et les clés SSH de l'opérateur, `NoNewPrivileges` le tient loin de tout setuid, et le compte n'est ni dans
`sudo` ni dans le groupe de Forgejo. C'est acceptable sur une forge privée et jetable, inscriptions fermées, dont les
seuls auteurs de pull requests sont ses opérateurs ; n'ouvrez pas une telle forge à des contributeurs extérieurs.

Sur un autre Forgejo sans runner de cette étiquette, les jobs restent en attente ; GitHub ignore `.forgejo/`. L'état de
la CI d'une pull request se lit dans TODO › Repo › Suivre les pull requests d'une forge. Pour réinstaller ou mettre à
niveau le runner, dans la VM :

```bash
cd ~/git/erplibre && ./script/forgejo/install_forgejo_runner.sh
sudo systemctl status forgejo-runner
sudo journalctl -u forgejo-runner -f
```

Une forge créée avant ce runner garde Actions sur ses dépôts existants : `DEFAULT_REPO_UNITS` ne vaut que pour les
dépôts créés ensuite.

#### Installer ou reconfigurer sur les commits

```bash
make repo_configure_all FREEZE=1
# same, from the script
./script/manifest/update_manifest_local_dev.sh --freeze
```

`.repo/local_manifests/erplibre_manifest.xml` porte alors le commit dans `revision`, et la branche dans `upstream` et
`dest-branch` : `repo sync -c` va chercher le commit, et une branche ouverte par `repo start` suit la branche plutôt
que le commit. `freeze-revision` n'atteint jamais ce fichier, git-repo ne le connaît pas. Un projet sans
`freeze-revision`, ajouté après le gel ou écarté par lui, suit sa branche, et la reconfiguration le liste sous un
WARNING ; un fichier qui ne gèle aucun de ses projets, comme une version installée jamais gelée, tient en une seule
ligne de WARNING plutôt qu'une par projet. Les projets des fichiers que le gel n'écrit pas sont seulement comptés. Un `freeze-revision` trouvé dans
l'un de ces fichiers est ignoré et listé sous un WARNING : `make repo_unfreeze` le retire.

Dans TODO, `Installation` demande l'environnement une fois la version d'Odoo choisie, avant les modules extra :
`Développement` suit les branches, `Production` installe sur les commits gelés de cette version. Il affiche combien de
projets sont gelés, et se rabat sur le développement, en le disant, quand aucun manifeste de cette version ne porte de
gel.

Dans TODO › Répertoire git › Repo, Synchroniser, Reconfigurer et Passer en production, comme Passer en production du
bilan de santé, lisent d'abord les clones et ne lancent rien quand `repo sync` abandonnerait des commits locaux : une
HEAD détachée hors de sa cible dont aucune référence ne tient le commit et que l'URL du manifeste ne publie pas, ou une
branche qui suit un amont et que git-repo réinitialiserait — ses commits locaux antérieurs au plus ancien dont le
committer est l'utilisateur (`git var GIT_COMMITTER_IDENT`), tous quand aucun ne l'est, sauf si une autre référence les tient. Chacun de ces dépôts est
listé avec la commande qui garde ses commits, `git -C <chemin> switch -c <branche>`.

#### Suivre de nouveau les branches

Une reconfiguration sans l'argument suit les branches, que les fichiers portent un gel ou non : le gel reste écrit,
prêt pour le prochain `FREEZE=1`. `make repo_unfreeze` le retire de tous les fichiers sources, manifeste privé de
chaque version d'Odoo compris :

```bash
# follow the branches, the freeze stays written
make repo_configure_all
# remove the freeze from every source file, then commit
make repo_unfreeze
```

#### Comparer deux gels

Un côté de la comparaison est une révision d'ERPLibre (`HEAD`, un tag, un commit), `worktree` pour les fichiers de
`manifest/` sur le disque, ou `clones` pour le commit où se trouve chaque clone. Sans argument, le gel committé est
comparé aux clones : ce qui a bougé depuis le dernier gel. Le rapport dit aussi sur quel commit se trouve ERPLibre, si
`manifest/` porte un gel pas encore committé — un `freeze-revision` ou un `fork-upstream-freeze-revision` qui diffère de
HEAD, la base seule suffisant —, et quels clones ont des modifications non commitées.

```bash
make repo_freeze_diff                                # HEAD -> clones
make repo_freeze_diff TO=worktree                    # what the last freeze wrote
make repo_freeze_diff ARGS=--previous                # previous freeze -> last freeze
make repo_freeze_diff FROM=v1.8.0 TO=HEAD ARGS="--log --group-by module"
.venv.erplibre/bin/python script/git/git_freeze_diff.py --list   # commits that changed a freeze
```

Un tableau compact liste chaque projet changé : ancien et nouveau commit, commits gagnés et perdus (`rollback` quand
le nouveau commit ne fait que reculer), fichiers et lignes changés. Une ligne au-dessus donne les totaux de tous les
projets changés : commits gagnés et perdus, fichiers, lignes ajoutées et retirées, et combien de projets un commit
absent ou un clone superficiel laisse de côté. En dessous, le diffstat de chaque projet s'affiche
en entier quand le total est court, et se borne à 10 fichiers au-delà de 60 fichiers changés ; `--stat-count N`
tranche, 0 montre tout. Les lignes changées sont ensuite regroupées par type de fichier, module Odoo ou dossier
(`--group-by`), par projet et pour l'ensemble. `--log` ajoute le `git log --oneline` de chaque projet, `--tig N` ouvre
l'historique du projet N dans tig, ou de chacun à la suite sans N.

Les commits se comparent dans le clone local, sans réseau. Un commit absent du clone se liste avec son SHA complet ;
`--fetch` va chercher ces commits sur chaque distant du clone, en parallèle, avant de compter. Dans un clone
superficiel, deux commits sans ancêtre commun connu ne se comptent pas (`? shallow`) : l'historique coupé montrerait
une divergence qui n'existe pas. `--previous` et `--list` retiennent les commits qui posent au moins un projet sur un
nouveau commit ; un commit qui ne fait que dégeler, ou que modifier une autre partie d'une ligne gelée, n'est pas un
gel.

La colonne `vs branch` place les deux commits sur la branche que nomme le manifeste : `18.0 -12->tip` veut dire que
l'ancien commit était à 12 commits de la pointe de `18.0`, et que le nouveau en est la pointe ; `+2 off` compte les
commits qui ne sont pas sur cette branche. En dessous, chaque projet nomme les refs du clone qui pointent sur chaque
commit ou le contiennent (branches, branches distantes, tags, `m/` de git-repo), les branches et tags d'ERPLibre dont
`manifest/` gèle ce même commit, et la date du dernier fetch du clone : les branches distantes sont aussi fraîches que
ce fetch, et un clone sans fetch depuis plus de 7 jours est listé. `--fetch` rafraîchit les branches et les tags de
chaque clone changé et va chercher les commits qui lui manquent, en parallèle. `--graph N` ouvre le graphe décoré des
deux commits et de la pointe de leur branche, depuis leur ancêtre commun.

Entre deux gels, un fork dont `fork-upstream-freeze-revision` a changé porte `upstream <ancienne> -> <nouvelle> +N -M`
dans ses notes : les commits amont de la nouvelle base absents de l'ancienne, puis l'inverse, `-` tenant lieu d'un
côté sans base. Les compteurs sont omis quand une base manque au clone, ou quand un clone superficiel ne connaît pas
leur ancêtre commun. La base peut changer sous un commit gelé qui ne change pas : ces projets sont listés sous
`Upstream base changed, same frozen commit`. Le côté `clones` n'a pas de base, et ne montre aucune ligne de ce genre.

Un côté peut être n'importe quelle branche ou tag d'ERPLibre : `--list-refs` liste ceux qui portent un gel. `--matrix`
montre, projet par projet, le commit gelé dans plusieurs côtés à la fois, par défaut ces branches et tags, `worktree`
et `clones` ; seulement les projets où ils diffèrent, `=` tenant lieu du commit de la colonne de gauche :

```bash
.venv.erplibre/bin/python script/git/git_freeze_diff.py --list-refs
make repo_freeze_diff ARGS="--matrix v1.8.0,origin/master,clones"
make repo_freeze_diff ARGS="--graph 1"
```

Dans TODO › Exécution › Répertoire git › Repo, l'entrée 15 propose les comparaisons courantes, le choix de deux révisions parmi les commits de
gel et les branches et tags d'ERPLibre, et la matrice. Sur le rapport : un numéro ouvre tig sur ce projet, `a` sur
chacun à la suite, `b N` le graphe avec les branches, `l` le journal, `d` et `s N` les diffstats, `g` le regroupement
suivant, `f` le rafraîchissement, `w` la commande qui ouvre un ancien commit dans un worktree git à côté du clone, sans
le déplacer.

#### Lire l'état du code en JSON

`script/git/repo_state.py` écrit sur sa sortie standard un objet JSON, versionné par son champ `schema` (1), destiné à
un programme plutôt qu'à une personne, tel un module Odoo qui le stocke en base. Il ne fait que lire — ni
fetch, ni checkout, ni index écrit — et chaque appel à git passe `-c safe.directory=*`, `GIT_TERMINAL_PROMPT=0`,
`GIT_OPTIONAL_LOCKS=0` et un délai (`--timeout`, 30 s par défaut), si bien que le compte d'un service Odoo peut le
lancer sur des clones dont il n'est pas propriétaire.

`snapshot`, la commande par défaut, donne la version et le commit d'ERPLibre, la version d'Odoo, le mode (`branches`
ou `frozen`, lu dans le manifeste local comme le fait l'en-tête du menu), et pour chaque dépôt du manifeste local :
son HEAD, le commit que demande sa `revision`, `freeze-revision`, l'amont d'un fork, les modules Odoo qu'il porte
avec la version de leur `__manifest__.py` (lu par `ast.literal_eval`, jamais importé), et un état : `conforme` (HEAD
est le commit demandé), `en_avance` (HEAD en descend), `decale` (tout autre cas), `absent` (non cloné),
`hors_manifeste` (un clone sous `odoo<V>/` que le manifeste ne nomme pas), `erreur`, et avec `--dirty`, qui lance en
plus `git status` dans chaque clone, `sale` : un fichier suivi modifié, ou un fichier non suivi qu'aucun `.gitignore`
ne couvre, tel un module copié dans le clone ; les fichiers ignorés (`.pyc`, `__pycache__`) ne comptent pas.
Cet état ne compare HEAD qu'au manifeste local, qui suit une branche hors d'un checkout gelé ; `freeze` compare HEAD
au `freeze-revision` qu'applique la fusion — celui des fichiers de la version d'Odoo active, des versions installées et des fragments communs
listés dans `conf/` — et donne `ahead`, `behind` et un alignement : `conforme`, `en_avance` (le gel est à refaire),
`en_retard` (le clone est à avancer), `decale`, `introuvable` (le commit gelé n'est pas dans le clone),
`indetermine` (un clone tronqué où les deux côtés semblent porter des commits) ou `erreur`.
`fingerprint` hache tout sauf la date : deux instantanés du même état la partagent. Environ 250 dépôts prennent une seconde ou deux sans `--dirty`.

`between` liste les commits entre deux révisions d'un clone, bornés par `--max` (200), et dit quand la liste est
coupée ou quand l'ancien commit est inconnu du clone ; `--paths` ajoute les modules dont un fichier diffère entre les
deux commits (`changed_modules`) et les fichiers modifiés, bornés par `--max-paths` (1000). `cross-version` compare un
dépôt au même chemin sous les autres arbres `odoo<V>/` du checkout : présence et version de chaque module, nos commits
du fork de l'autre version qui n'ont pas d'équivalent ici, appariés par `git patch-id --stable` sur le dossier du
module puis par sujet, l'historique récent de chaque module des deux côtés, et le diffstat des modules que les deux
côtés portent ; `--full` ajoute le diff entier, borné par `--max-bytes`. Nos commits partent de la plus récente de
deux bases amont : la base de fusion avec la branche de suivi amont, ou `fork-upstream-freeze-revision` quand il
descend de cette base de fusion, puisque seul le diagnostic de mise à niveau avance la branche de suivi. La sortie
reste bornée sur un dépôt aussi grand que le cœur d'Odoo : le diffstat compte tous les fichiers mais n'en liste que
`--max-paths` (100) par module et `--max-paths-total` (1000) en tout, et sans `--module` seuls `--history-modules`
(100) modules reçoivent un historique, ceux qui diffèrent d'abord. Un dépôt en échec se signale dans son entrée, jamais par une trace. Codes de sortie : 0 terminé,
1 erreur interne, 2 usage, 3 cible introuvable.

```bash
.venv.erplibre/bin/python script/git/repo_state.py --pretty
.venv.erplibre/bin/python script/git/repo_state.py snapshot --dirty --repo odoo18.0/addons/OCA_web
.venv.erplibre/bin/python script/git/repo_state.py between odoo18.0/addons/OCA_web OLD_SHA NEW_SHA --max 50
.venv.erplibre/bin/python script/git/repo_state.py cross-version odoo18.0/addons/OCA_web --module web_responsive --full
```

#### Appliquer une passe de mise à niveau sans le menu

`script/git/repo_apply.py --apply --confirm <version d'Odoo> --expect <chemin>...` applique une passe pour un appelant
qui a déjà montré l'essai à sec et recueilli le consentement, tel le module Odoo `erplibre_info_git_fetch` ; il écrit du JSON.
Il refait le diagnostic et refuse de rien écrire (code de sortie 4) si les forks sans conflit prédit (`a_rebaser`,
`en_retard`) ne sont pas exactement les chemins `--expect`. `--expect <chemin>=<sha amont>:<sha HEAD>` épingle en
plus l'état que l'essai à sec a montré, tiré des `cible_sha` et `head` de son diagnostic : un fork épinglé dont
l'amont ou le HEAD a bougé depuis refuse la passe de la même façon, listé sous `derives`, si bien que le rebase ne
se pose jamais sur des commits que personne n'a vus. `--confirm` doit valoir la version d'Odoo active
(code de sortie 2 sinon). Les forks dont un conflit est prédit (`en_conflit`, `absorbe`) sont
laissés au menu et listés sous `laisses`. Un fork qui bute malgré tout voit son rebase abandonné et revient sur son
commit de départ, état `conflit_annule` : aucun arbre ne reste en conflit. La passe s'inscrit sous
`tasks/git_repo_upgrade/` comme une passe du menu, et rien n'est poussé.

```bash
.venv.erplibre/bin/python script/git/repo_apply.py --apply --confirm 18.0 --expect odoo18.0/addons/OCA_web
.venv.erplibre/bin/python script/git/repo_apply.py --apply --confirm 18.0 --expect odoo18.0/addons/OCA_web=UPSTREAM_SHA:HEAD_SHA
```