
# Tryton

ERPLibre installe et fait tourner [Tryton](https://www.tryton.org/), l'ERP
en Python, à côté d'Odoo. La série prise en charge est la **8.0 LTS**. Tout
est épinglé dans `conf/supported_version_tryton.json` : la version exacte de
`trytond`, l'archive du client web `sao` et sa somme sha256, les versions de
Python et de Node, la liste des modules, et les outils `uv` et `nvm` avec
leur sha256. Ajouter une série plus tard, c'est une entrée de plus sous
`series`.

## Scripts

| Script | Rôle |
|--------|------|
| `install_native.py` | Installe une instance de développement : PostgreSQL, Python par uv, trytond et modules, Node par nvm, sao, données de démonstration, unité systemd utilisateur |
| `run.py` | `start`, `restart`, `stop`, `status`, `logs` d'une instance de développement ; `start` laisse en place un serveur qui répond déjà, `restart` remplace toujours le processus |
| `pin.py` | `show` l'épinglage, `update` trytond et sao à la dernière version de la série, versions retirées écartées (à blanc sans `--apply`) |
| `demo_data.py` | Données de démonstration par proteus, lancé par le Python de l'instance |
| `lib_tryton.py` | Décisions pures : épinglage, systèmes acceptés, configuration rendue |
| `units.py` | Rendu pur de l'unité systemd utilisateur |

## Installer

```bash
python3 script/tryton/install_native.py --instance tryton --yes
python3 script/tryton/run.py start --instance tryton
```

L'installateur ne demande que le `python3` du système : c'est une amorce
légère, sans `make install_os` ni le venv d'ERPLibre. Les systèmes acceptés
sont **Debian 13** et **Ubuntu 24.04 et suivantes**, en amd64 ; tout autre
système est refusé avant toute écriture, avec la raison.

Les étapes, chacune constatée avant d'agir (relancer reprend où une
installation s'est arrêtée, et ne refait rien sur une installation finie) :

1. vérifications : système, systemd, registre des instances, le port libre
   sur `127.0.0.1` (sauf quand l'unité de l'instance le tient), et le
   registre ignoré par git par `/private/tryton/` dans le `.gitignore`
   racine ;
2. paquets apt : `postgresql`, `libpq5`, `curl`, `ca-certificates`,
   `xz-utils` ;
3. rôle et base PostgreSQL `tryton_<instance>` ;
4. `uv`, téléchargé depuis sa publication GitHub et vérifié par sha256 ;
5. le Python de la série par `uv python install`, puis le venv de
   l'instance ;
6. `trytond[postgresql]`, `proteus` et les modules, en roues seulement ;
   chacun remonte au dernier correctif de la série, si bien qu'un
   relèvement de l'épinglage les déplace tous ensemble ;
7. `nvm.sh` vérifié par sha256, puis Node par `nvm install` ;
8. `sao`, archive vérifiée par sha256, puis
   `npm install --production --legacy-peer-deps` ;
9. `trytond.conf`, puis `trytond-admin --all -u <modules>
   --activate-dependencies`, le mot de passe admin lu dans un fichier d'une
   ligne désigné par `TRYTONPASSFILE` et effacé aussitôt ;
10. données de démonstration : une société de démonstration en CAD, le
    plan comptable universel en français, l'exercice de l'année civile
    courante et ses périodes mensuelles, et les taxes TPS 5 % et TVQ
    9,975 %, chacune sur son compte, « TPS à payer » (6.3.12) et « TVQ à
    payer » (6.3.13), sous le compte des impôts courants 6.3.0 du plan
    (`--no-demo` les saute). Les comptes par défaut se choisissent par
    l'identifiant XML de leur modèle : 1.2.1 clients, 2.1.1 fournisseurs,
    4.1.1 produits et 5.1.1 charges des catégories de produits. Une
    relance déplace une taxe restée sur le 6.3.6 partagé et un défaut de
    charges resté sur 2.2.1 « Charges à payer », un passif, et garde tout
    autre choix ;
11. une unité systemd utilisateur, activée, et linger, pour que le serveur
    démarre avec la machine ; un serveur qui tourne redémarre quand ce
    passage a changé ses paquets, sao, sa configuration, le schéma de la
    base ou l'unité.

Modules de base : party, company, country, currency, product, account,
account_invoice, account_product, sale, purchase, stock,
account_invoice_stock, et leurs dépendances.

Options : `--instance`, `--port` (8000), `--series`, `--lang` (`fr` ou
`en`), `--admin-email`, `--no-demo`, `--yes`, `--dry-run`.

L'identifiant admin est `admin`. Son mot de passe vient de
`EL_TRYTON_ADMIN_PASSWORD`, ou est généré ; il reste dans
`~/.local/share/ERPLibre/tryton/<instance>/secrets.env` (0600) avec celui de
la base.

## Où vivent les choses

| Chemin | Contenu |
|--------|---------|
| `~/.local/share/ERPLibre/tryton/<instance>/` | `venv/`, `sao/`, `data/`, `trytond.conf`, `secrets.env`, `trytond.log` |
| `~/.local/share/ERPLibre/tryton/.tools/` | `uv`, `nvm` et Node, archives téléchargées |
| `~/.config/systemd/user/erplibre-tryton-<instance>.service` | l'unité du serveur |
| `private/tryton/instances.json` | le registre des instances, que git doit ignorer |

Le serveur n'écoute que sur `127.0.0.1` et sert sao lui-même, à
`http://127.0.0.1:8000/`.

## Hors ligne

Chaque téléchargement passe en HTTPS par son adresse publique (PyPI,
publications GitHub, `raw.githubusercontent.com`, `downloads.tryton.org`,
`nodejs.org`, le registre npm), et le cache de téléchargement d'ERPLibre le
garde et le resservira réseau coupé. Les archives d'uv, de `nvm.sh` et de sao
se vérifient par leur somme épinglée, trytond, proteus et les modules par leur
version épinglée. Les autres dépendances Python, les paquets npm de sao (sao
ne livre aucun fichier de verrouillage) et le correctif de Node se résolvent
par les index de PyPI, du registre npm et de `nodejs.org` : hors ligne, le
cache rejoue les index qu'il a gardés, et une installation hors ligne demande
donc une installation en ligne préalable par le même cache. L'installateur fait approuver par uv (`UV_SYSTEM_CERTS`) et par
Node (`NODE_EXTRA_CA_CERTS`) le magasin de certificats du système, où un
déploiement dépose l'autorité du cache ; l'audit de npm, qu'aucun cache ne
peut rejouer, est coupé.

## Épinglage

```bash
python3 script/tryton/pin.py show
python3 script/tryton/pin.py update           # shows the change, exit 3
python3 script/tryton/pin.py update --apply   # writes it
```

`update` lit le dernier `trytond` de la série sur PyPI, versions retirées
(« yanked ») écartées, et la dernière `sao` sur `downloads.tryton.org`,
vérifie que proteus et chaque module ont une version dans la série, et
calcule la somme sha256 de la nouvelle archive de sao. `uv` et `nvm` se
changent à la main, version et sha256 ensemble.

Node ne sert qu'au `npm install` de sao : c'est le navigateur qui exécute
sao, et le `package.json` de sao ne fixe aucun `engines`. L'épinglage suit
la ligne de Node en LTS active du [calendrier de
publication](https://github.com/nodejs/Release) : Node 26 depuis le
2026-10-28, Node 24 étant passé en maintenance le 2026-10-20. sao 8.0.14
s'installe avec Node 26 et npm 12 (`npm install --production
--legacy-peer-deps`) : chaque fichier que charge `index.html` est là, et
aucun paquet de production n'a de script d'installation. Passer à une
autre version majeure, c'est la même vérification, puis la valeur `node`
de la série.