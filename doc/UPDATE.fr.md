
# Mettre à jour ERPLibre

## Mettre à jour un checkout installé

TODO › Installation, une fois une version d'Odoo installée, ouvre le menu de mise à jour : « Resynchroniser les dépôts
avec les manifestes » garde le mode du checkout, gelé ou sur les branches, et met de côté un dépôt cloné à la main à un
chemin des manifestes, qui ferait échouer `repo sync`. Sans TODO, lisez d'abord le mode, puis reconfigurez dans ce même
mode : `make repo_configure_all` sans `FREEZE=1` dégèle un checkout gelé.

```bash
git pull --rebase=merges
.venv.erplibre/bin/python -c "import sys; sys.path.insert(0, '.'); from script.git import repo_state; print(repo_state.mode_du_checkout('.'))"
make repo_pull_dry_run                 # what a pull of the repositories would move, without moving anything
make repo_configure_all FREEZE=1       # mode 'frozen'; 'branches': make repo_configure_all
make config_gen_all
```

N'utilisez jamais `./script/git/clean_repo_manifest.sh` ni `make repo_clear_all` pour mettre à jour : ils font un
`rm -rf` de chaque arbre `odoo<V>/` (Odoo 8 et 9 compris), d'`image_db/`, de `script/OCA*` et de la documentation clonée. Avec eux partent
`odoo<V>/addons/addons`, les dépôts d'un manifeste privé, chaque commit non poussé et chaque sauvegarde déposée dans
`image_db/`.

## Mettre à jour les forks depuis leur amont

1. Mettre à jour tous les dépôts distants avec ssh/git

```bash
./script/git/git_change_remote_https_to_git.py
```

2. Rebasez chaque fork sur sa branche amont, déclarée par `fork-upstream-remote` et `fork-upstream` dans
   `./manifest/git_manifest_odoo<version>.xml`, puis faites un push forcé sur les dépôts nécessaires et gérez les
   conflits de rebase. Un fork qui n'a besoin que de fusionner son amont dans sa branche se met à jour sur GitHub par
   `.venv.erplibre/bin/python script/git/manifest_repo.py fork-sync [CHEMIN...]` (`EL_GITHUB_TOKEN`).

3. Testez un clone en dev, consultez le fichier [DEVELOPMENT.md](./DEVELOPMENT.md)