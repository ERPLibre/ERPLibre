
# Découverte

Explorez la solution ERPLibre.

## Installation rapide

### 1. Clonez le projet :

```bash
git clone https://github.com/ERPLibre/ERPLibre.git
```

### 2. Exécutez l'installation localement :

```bash
cd ERPLibre
./script/install/install_dev.sh
./script/install/install_locally_dev.sh
```

### 3. Exécutez ERPLibre

```bash
./run.sh
```

## Ajouter un dépôt

Pour accéder à un nouveau dépôt, ajoutez son `<project>`, et son `<remote>` si l'organisation est nouvelle, à
`./manifest/git_manifest_odoo<version>.xml`, puis :

```bash
git switch -c dev/add_repo master
git add manifest/git_manifest_odoo$(cat .odoo-version).xml
git commit -m "[ADD] manifest: add the <organisation>_<repository> repository"
./script/install/install_locally_dev.sh
./script/poetry/poetry_update.py
```

[Mettez à jour votre dépôt.](./GIT_REPO.md)