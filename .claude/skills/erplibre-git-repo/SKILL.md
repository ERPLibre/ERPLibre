---
name: erplibre-git-repo
description: >-
  Dépôts Google Repo d'ERPLibre : lire le mode du checkout (gelé ou
  branches), configurer et synchroniser les dépôts (repo_configure_all
  FREEZE=1, repo sync), geler ou dégeler le manifeste, comparer deux gels,
  tirer les dépôts (repo_pull, essai à sec), ajouter, forker ou retirer un
  dépôt d'un manifeste (manifest_repo.py), lire l'état du code
  (repo_state.py), mettre à jour un checkout installé. À charger avant
  toute commande repo, manifeste, gel ou freeze-revision.
---

# Dépôts, manifestes et gel

Les dépôts d'addons ne sont pas des sous-modules : Google Repo les clone
d'après les manifestes `manifest/git_manifest_*odoo<V>*.xml` et, pour un
client, `private/manifest/git_manifest_private_odoo<V>.xml`
(erplibre-private-project). La fusion de ces fichiers donne le manifeste
local, `.repo/local_manifests/erplibre_manifest.xml`.

## Règles d'agent

- **Lire le mode d'abord** (gelé ou branches) : une commande prévue pour
  l'autre mode fait basculer le checkout sans prévenir.
  ```bash
  .venv.erplibre/bin/python -c "import sys; sys.path.insert(0, '.'); from script.git import repo_state; print(repo_state.mode_du_checkout('.'))"
  ```
  `('frozen', …)` : chaque dépôt est épinglé sur son `freeze-revision`.
  `('branches', …)` : chaque dépôt suit sa branche.
- `make repo_configure_all` SANS `FREEZE=1` régénère le manifeste local sans
  le gel, puis `repo sync` : il **dégèle** un checkout gelé.
- `repo sync` remet chaque clone sur la révision du manifeste local : une
  HEAD détachée qui porte des commits non publiés les perd de vue. Lire
  d'abord l'état ; seul TODO › Execute › Git repository › Repo vérifie,
  avant `repo sync`, qu'aucun commit local ne se perd, et refuse sinon.
- **Interdit sans l'accord explicite de l'utilisateur** : `make
  repo_clear_all` et `./script/git/clean_repo_manifest.sh`. Ils font un
  `rm -rf` des arbres `odoo<V>/` (Odoo 8 et 9 compris), d'`image_db/` et de `script/OCA*` : les
  dépôts privés, `odoo<V>/addons/addons`, les commits non poussés et les
  sauvegardes partent avec.
- Jamais de `git clone` à la main sous `odoo<V>/addons/` : `repo sync`
  refuse ensuite ce clone (« unsupported checkout state »). Passer par
  `script/git/manifest_repo.py add <URL>`, qui ajoute un dépôt GitHub à un
  manifeste, ou par `add-local <chemin>`, qui déclare un clone déjà présent
  (section « Ajouter, forker, retirer »).
- `manifest/` est public ; `private/manifest/` ne se committe que sur un
  dépôt privé.

## Lire l'état (lecture seule)

```bash
.venv.erplibre/bin/python script/git/repo_state.py snapshot --dirty --pretty   # HEAD, branche, écart au gel, fichiers modifiés
.venv.erplibre/bin/python script/git/repo_state.py between --help
make repo_show_status                                                          # git status -s de chaque dépôt
make repo_pull_dry_run                                                         # ce qu'un tirage déplacerait
make repo_freeze_diff FROM=<révision> TO=<révision>                            # deux gels comparés
```

## Configurer et synchroniser

```bash
make repo_configure_all FREEZE=1   # checkout gelé : manifeste local régénéré gelé, puis repo sync
make repo_configure_all            # checkout « branches » seulement
make repo_sync                     # repo sync -c sur le manifeste local tel quel
make config_gen_all                # config.conf d'après le manifeste local
```

## Geler

Ces cibles réécrivent `manifest/` et `private/manifest/`, qui sont suivis.

```bash
make repo_freeze [UPSTREAM=1] [BRANCHES=1] [ALL_VERSIONS=1]   # HEAD de chaque clone -> freeze-revision
.venv.erplibre/bin/python script/git/git_freeze_manifest.py --dry-run          # voir avant d'écrire
make repo_unfreeze                                            # retire les freeze-revision
.venv.erplibre/bin/python script/git/manifest_repo.py refreeze <chemin> [--commit SHA]   # un seul dépôt
```

`UPSTREAM=1` écrit aussi `fork-upstream-freeze-revision`, le commit amont
dont part chaque fork gelé, et récupère pour cela chaque amont par le
réseau. `BRANCHES=1` écrit aussi en `revision` la branche de chaque clone,
quand son remote la porte avec le commit gelé ; rien n'est poussé.
`ALL_VERSIONS=1` gèle aussi les versions d'Odoo de
`.repo/installed_odoo_version.txt`, et pas seulement la version active.

Un gel n'accepte qu'un HEAD publié : un commit que personne d'autre ne peut
rapatrier casse l'installation suivante.

## Tirer

`make repo_pull` est interactif. Sans menu, l'essai à sec (JSON) liste dans
`attendus`, pour chaque dépôt à tirer, le `<chemin>=<sha cible>:<sha HEAD>`
que `--apply` attend dans `--expect` :

```bash
.venv.erplibre/bin/python script/git/repo_pull.py --dry-run --pretty
.venv.erplibre/bin/python script/git/repo_pull.py --apply --mode manifeste --confirm $(cat .odoo-version) --expect <chemin>=<sha cible>:<sha HEAD>
```

## Ajouter, forker, retirer

```bash
.venv.erplibre/bin/python script/git/manifest_repo.py add <URL> --version 18.0 [--private]
.venv.erplibre/bin/python script/git/manifest_repo.py add-local odoo18.0/addons/<Org>_<dépôt> [--private] [--set-aside]
.venv.erplibre/bin/python script/git/manifest_repo.py fork <chemin> --organisation <Org>
.venv.erplibre/bin/python script/git/manifest_repo.py branch <chemin> <branche> [--push origin]
.venv.erplibre/bin/python script/git/manifest_repo.py remove <chemin>          # --apply : synchronise et supprime un clone propre
.venv.erplibre/bin/python script/git/manifest_repo.py fork-sync [<chemin>...]   # met chaque fork à jour sur GitHub depuis son amont ; jeton EL_GITHUB_TOKEN
```

`<chemin>` est le `path` du projet ou sa fin (`OCA_server-tools`). Les
commandes qui cherchent un projet lisent le manifeste privé après les
manifestes publics. Liste complète : `manifest_repo.py --help`.

## Mettre à jour un checkout installé

Pour un humain : TODO › Install, lancé quand une version d'Odoo est déjà
installée, propose la mise à jour ; elle conserve le mode du checkout (gelé
ou branches) et propose de mettre de côté un clone fait à la main. Sans TODO :

```bash
git pull --rebase=merges
make repo_pull_dry_run
make repo_configure_all FREEZE=1   # ou sans FREEZE=1 si le mode est « branches »
make config_gen_all
```

## Documentation

- `doc/GIT_REPO.md` : manifestes, gel, tirage, mise à niveau des forks.
- `doc/UPDATE.md` : mise à jour d'un checkout.
- `doc/DEVELOPMENT.md`, section « Add repo » : `manifest_repo.py` en détail.
