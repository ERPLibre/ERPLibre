
# Update ERPLibre

## Update an installed checkout

TODO › Install, once an Odoo version is installed, opens the update menu: « Resynchronize the repositories with the
manifests » keeps the mode of the checkout, frozen or following branches, and sets aside a repository cloned by hand at
a path of the manifests, which would make `repo sync` fail. Without TODO, read the mode first, then reconfigure in that
same mode: `make repo_configure_all` without `FREEZE=1` unfreezes a frozen checkout.

```bash
git pull --rebase=merges
.venv.erplibre/bin/python -c "import sys; sys.path.insert(0, '.'); from script.git import repo_state; print(repo_state.mode_du_checkout('.'))"
make repo_pull_dry_run                 # what a pull of the repositories would move, without moving anything
make repo_configure_all FREEZE=1       # mode 'frozen'; 'branches': make repo_configure_all
make config_gen_all
```

Never run `./script/git/clean_repo_manifest.sh` nor `make repo_clear_all` to update: they `rm -rf` every `odoo<V>/`
tree (Odoo 8 and 9 included), `image_db/`, `script/OCA*` and the cloned documentation. With them go `odoo<V>/addons/addons`, the repositories of
a private manifest, every commit not pushed and every backup dropped in `image_db/`.

## Update the forks from their upstream

1. Update all remote with ssh/git

```bash
./script/git/git_change_remote_https_to_git.py
```

2. Rebase each fork on its upstream branch, declared by `fork-upstream-remote` and `fork-upstream` in
   `./manifest/git_manifest_odoo<version>.xml`, then force push the needed repos and manage rebase conflicts. A fork
   that only needs the upstream merged into its branch is updated on GitHub by
   `.venv.erplibre/bin/python script/git/manifest_repo.py fork-sync [PATH...]` (`EL_GITHUB_TOKEN`).

3. Test a clone with dev, check file [DEVELOPMENT.md](./DEVELOPMENT.md)
