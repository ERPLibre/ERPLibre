
# Outils d'instance Odoo

| Fichier | Ce qu'il fait |
|---------|---------------|
| `update_module.py` | met à jour des modules installés d'une instance servie par systemd : arrêter, sauvegarder, mettre à jour, relancer, vérifier |
| `log_check.py` | lit le journal d'une instance : traces, erreurs, requêtes SQL refusées, échecs d'envoi de courriel, à revoir (lecture seule) |
| `mail_retry.py` | liste les courriels sortants en échec d'une instance (lecture seule), puis remet en file ceux qu'on choisit par le shell d'Odoo |
| `health_check.py` | vérifie qu'une instance répond et n'expose rien de trop : page de connexion, `/web/health`, TLS, redirection HTTPS, HSTS, gestionnaire de bases, bus, robots.txt, DNS du courriel (lecture seule) |
| `warmup_http.py` | réveille le registre dès que le serveur écoute ; lancé par `run.sh`. `--deep` préchauffe les pages publiques, les paquets d'assets et, avec une clé d'API, les vues |
| `odoo_conf_check.py` | vérifie un fichier de configuration d'Odoo comme Odoo le lit à son prochain démarrage : clés répétées, commentaire après une valeur, types selon la version, limites de mémoire ; conseils de workers et de mémoire (lecture seule) ; `--preload` et `--trim` écrivent `server_wide_modules` et `addons_path` après une copie `.bak` |
| `migration/` | outils de migration, voir [migration/README.fr.md](migration/README.fr.md) |

## update_module.py

```bash
./script/odoo/update_module.py --module my_module_a --dry-run
sudo ./script/odoo/update_module.py --module 'my_module_*' --db demo_db
sudo ./script/odoo/update_module.py --module my_module_a --i18n-overwrite
sudo ./script/odoo/update_module.py --restart-only --warmup-deep
sudo ./script/odoo/update_module.py --update-list
sudo ./script/odoo/update_module.py --remove-missing
sudo ./script/odoo/update_module.py --restart-only --restart-postgresql
sudo ./script/odoo/update_module.py --zip /var/tmp/modules.zip
sudo ./script/odoo/update_module.py --module my_module_a --rollback git
sudo ./script/odoo/update_module.py --module my_module_a --wait-quiet 1800
./script/odoo/update_module.py --check-activity
```

Aussi accessible depuis `make todo` : `TODO › Exécution › Production › Mise
à jour`, qui lance d'abord la simulation et demande avant l'exécution
réelle ; ses entrées 3 à 5 sont la relance seule, la mise à jour de la
liste des applications et le retrait des modules sans code, 6 à 8 la
relance d'Odoo avec PostgreSQL, la mise à jour depuis une archive zip et
la mise à jour avec retour git, 9 la lecture de l'activité du site
(`--check-activity`, lecture seule).

Ce qu'il fait, dans l'ordre :

1. **Détection, rien d'arrêté.** L'unité est `--service`, sinon l'unité
   `erplibre…`/`odoo…` dont `WorkingDirectory` est ce checkout, sinon la
   seule active ; une unité dont l'`ExecStart` ne lance pas Odoo
   (`run.sh`, `odoo-bin`, `odoo_bin.sh`, `odoo`), comme
   `erplibre-backup-<base>.service` de la sauvegarde planifiée, n'est
   jamais candidate. Son compte, son dossier, sa ligne de commande et son
   environnement viennent de `systemctl show`. La configuration Odoo, la
   base (`--db`, sinon le `-d` de l'unité, sinon `db_name`), le port HTTP et
   les modules (motifs développés sur l'`addons_path`, seuls les dossiers
   portant un `__manifest__.py`) en sont déduits. Tout manque refuse avec
   le code 2. La configuration est relue comme Odoo la lira au redémarrage
   (voir `odoo_conf_check.py` plus bas, types de la version d'Odoo du
   `.odoo-version` de l'unité), avant de chercher la base : une clé
   répétée, un commentaire après une valeur typée ou de connexion, une
   valeur qu'optparse refuse ou une limite de mémoire écrite en Mo refusent
   avec le code 2, puisque l'unité arrêtée ne repartirait pas, ou ne
   servirait pas. Avec `--odoo-conf`, le fichier de l'unité, celui de la
   relance, est vérifié aussi. Les avertissements sont listés dans le plan.
   Les modules installés de la base viennent de la lecture de la
   sauvegarde, ou d'une requête en lecture seule avec `--no-backup` : `-u`
   ignore en silence un module que la base n'a pas installé, d'où un ATTN
   pour chacun, et un refus (code 2) quand aucun module demandé ne l'est.
   Un module à l'état `to upgrade` compte comme installé : `-u` le met à
   jour. Un état illisible est dit inconnu et ne retire rien. Un module
   server-wide passé à `-m` (`--load` de l'unité ou `server_wide_modules`,
   hors `base` et `web`, et toujours `erplibre_preload_statics`) que la
   base n'a pas installé refuse aussi (code 2) : Odoo le charge à son
   démarrage, `-u` n'en fait rien, et `--restart-only` prend son code.
2. **Root et verrou.** Root est exigé (sauf `--dry-run`) ; un verrou par
   base, partagé avec l'outil de sauvegarde, code 75 quand une autre mise à
   jour ou une sauvegarde le détient.
3. **Site calme, puis arrêt.** L'état d'avant se lit dans `ActiveState` ;
   sans réponse de systemctl, rien n'est arrêté (code 2). Une unité qui
   tourne ne s'arrête que sur un site calme, jugé par PostgreSQL seul, sous
   le compte de l'unité, sa propre session exclue : aucune session de la
   base dont l'état n'est pas `idle` (une requête en cours, une transaction
   ouverte), et aucune session du rôle de l'instance revenue à `idle` dans
   les 15 dernières secondes (une transaction qui vient de finir, seule
   trace d'une requête HTTP servie par le pool de connexions d'Odoo).
   Aucune requête HTTP n'est faite. `pg_stat_activity` est lu toutes les
   10 s, `--wait-quiet` secondes au plus (600 par défaut, 0 lit une seule
   fois) ; un site encore occupé ensuite est refusé en code 2, rien
   d'arrêté, sauf `--force`, qui continue avec un ATTN. Une activité
   illisible compte comme occupée, jamais comme calme, tout comme une
   session d'un autre rôle dont le rôle ne lit pas l'état : elle peut
   tenir une requête ou une transaction, et elle refuserait de toute façon
   la mise à jour après l'arrêt. L'état de l'unité se relit après
   l'attente : une unité arrêtée entre-temps, ou dont l'état ne se lit
   plus, refuse en code 2, rien d'arrêté ni de relancé. Un Ctrl-C pendant l'attente n'arrête rien (code 130). Après
   `systemctl stop`, l'unité
   doit être `inactive` ou `failed` (pas `deactivating`). Si le port répond
   encore, si un processus Odoo tourne sur la même base hors de l'unité —
   par son `-d`, ou, pour un serveur `odoo-bin` de root ou du compte de
   l'unité, sans `-d` avec une configuration (`-c`) dont `db_name` est
   cette base, ou vide sans un `db_user` qui nomme un autre rôle que celui
   de l'instance (Odoo ne liste que les bases de son rôle) —, ou
   si des sessions PostgreSQL restent connectées à la base dans
   `pg_stat_activity` après 10 s, la mise à jour est refusée, sauf
   `--force`.
4. **Sauvegarde** (sauf `--no-backup`), après l'arrêt pour être cohérente :
   la sauvegarde vérifiée de
   [script/database/odoo_backup.py](../database/README.fr.md), appelée
   alors que la mise à jour tient déjà le verrou de la base. Elle s'écrit
   dans `--backup-dest/<base>/` (par défaut `/var/backups/erplibre`) et se
   note dans `--state-dir` (par défaut `/var/lib/erplibre-backup`). Avant
   tout arrêt, la détection vérifie que le compte de l'unité peut y écrire
   (les dossiers manquants sont créés pour lui), que la base se lit et que
   l'espace disque suffit ; sinon elle refuse avec le code 2. Elle ne copie
   pas hors site et n'applique pas de rétention : la sauvegarde planifiée
   s'en charge.
5. **Mise à jour** : la ligne de commande de l'unité suivie de `-c CONFIG
   -d BASE -u MODULES --stop-after-init --no-http --workers=0
   --max-cron-threads=0 --limit-memory-hard=0 --log-level=info`, puis
   `--i18n-overwrite` quand l'option est donnée (les traductions des
   fichiers `.po` des modules remplacent celles de la base, modifiées
   comprises), sous le compte de l'unité — le `-c` répété garde la mise à jour sur le fichier
   lu par la détection et la sauvegarde (`--odoo-conf` compris). Odoo
   retient la dernière valeur d'une option : la limite de mémoire du
   serveur (2560 Mio par défaut) n'arrête pas une mise à jour lourde en
   cours de route, et son journal garde les lignes INFO. Échec sur un
   code non nul, sur `--timeout`, ou sur un enregistrement `ERROR`/`CRITICAL` dans sa sortie ou dans ce qui
   s'est ajouté au `logfile` configuré. Un enregistrement est la ligne
   d'en-tête et ses lignes de continuation (une trace) ; le rapport groupe
   les traces par leur exception finale, comme `log_check.py`.
   `--ignore-error REGEX`, cherché dans la ligne d'en-tête et dans
   l'exception finale, écarte des enregistrements connus.
6. **Relance**, si l'unité tournait : attente de `active` et du port
   (`--start-wait`), une requête HTTP, puis lecture du journal de l'unité et
   du `logfile` depuis le démarrage.
7. **Après une relance vérifiée**, verrou relâché : avec `--warmup-deep`,
   le préchauffage profond de `warmup_http.py` (pages publiques et paquets
   d'assets ; avec `--warmup-login` et `--warmup-key-file`, les vues en
   lecture seule aussi, la clé lue avant tout arrêt — un fichier illisible
   refuse en code 2 — et envoyée seulement vers la boucle locale, quand
   root ou le compte de l'unité seuls écoutent sur le port), puis la
   vérification de santé de l'instance locale
   (`health_check.py`), puis une seconde lecture du journal de l'unité et
   du `logfile` depuis le même démarrage, après 2 s pour journald : une
   erreur levée au premier rendu d'une vue mise à jour n'apparaît qu'alors.
   Leurs constats s'affichent en ATTN au plus et ne changent jamais le code
   de sortie ; un Ctrl-C n'y arrête que l'étape.
8. **Fin du rapport** : la durée de chaque phase (attente du calme, arrêt,
   sauvegarde, mise à jour, démarrage, première réponse, préchauffage,
   santé), puis le
   temps où le site est resté coupé, de l'arrêt à la première réponse HTTP
   sous 500, puis, après une réussite, le tableau des versions : les
   modules installés lus avant la mise à jour (par la détection, sinon
   juste avant `-u`) et de nouveau après la relance, une ligne par module
   mis à jour, nouvellement installé ou désinstallé, et le nombre de ceux
   qui n'ont pas changé.

**Relance seule.** `--restart-only` (sans `--module`) relance l'unité avec
les garde-fous d'une mise à jour : verrou, site calme, arrêt vérifié,
refus quand un Odoo tient encore la base ou le port hors de l'unité (sauf
`--force`), démarrage vérifié, préchauffage, santé et journal. Ni `-u`, ni
sauvegarde, ni journal de mise à jour ; les sessions PostgreSQL restées
après l'arrêt ne sont pas attendues, elles ne gênent qu'un `-u`. Une unité
arrêtée est démarrée.

**Activité du site.** `--check-activity` (sans `--module`) fait une fois la
lecture de l'étape 3 et sort : ni root ni verrou sous le compte de
l'unité, rien d'arrêté ni d'écrit. Code 0 pour un site calme, 3 pour un
site occupé ou une activité qui ne se lit pas, 2 quand le compte courant
ne peut pas lancer `psql` au nom de l'unité (`sudo` le peut). `--dry-run`
montre aussi une lecture, sans attendre.

**Liste des applications.** `--update-list` (sans `--module`) fait ce que
fait Applications › Mettre à jour la liste des applications, Odoo laissé
en marche : un `odoo shell` construit à partir de l'`ExecStart` de l'unité
— `./odoo_bin.sh shell` derrière `run.sh`, sinon `shell` juste après
`odoo-bin`, les options de l'unité comme `--addons-path` gardées et sa
base retirée, puis `-c CONFIG -d BASE --no-http --workers=0
--max-cron-threads=0` — tourne sous le compte de l'unité et lit un script
sur son entrée standard : `update_list()`, validation, puis les modules
non installés dont le code manque à cet addons_path, et les modules
installés dans ce cas (un ATTN, jamais retirés). Le verrou de la base est
tenu, `--timeout` borne chaque shell, et la sortie du shell va au journal
de la mise à jour. Un `ExecStart` qui ne nomme aucun lanceur, ou un
`odoo_bin.sh` absent, refuse en code 2. `--remove-missing` l'implique :
après une sauvegarde (sauf `--no-backup`) et une question `[o/N]` au
terminal, ou `--yes`, un second shell retire les modules de la première
passe encore `uninstalled` ou `uninstallable` et toujours sans code, avec
leur enregistrement `base.module_<nom>`, puis valide. Sans terminal ni
`--yes`, rien n'est retiré (code 1). `--dry-run` montre le shell, son
script et les étapes prévues sans lancer aucun shell.

**Redémarrage de PostgreSQL.** `--restart-postgresql`, avec une mise à
jour ou `--restart-only` (pas avec la liste des applications, Odoo y reste
en marche), redémarre aussi le serveur PostgreSQL pendant qu'Odoo est
arrêté : après les contrôles de l'arrêt, avant la sauvegarde. L'unité est
`--pg-service`, sinon la seule unité active d'une grappe ou d'une version
(`postgresql@<version>-<grappe>`, `postgresql-<version>`), sinon
`postgresql.service` ; plusieurs grappes actives, ou un `db_host` sur un
autre hôte, refusent en code 2. Chaque base du serveur perd ses sessions :
avant tout arrêt, elles sont lues et listées, puis une question `[o/N]` au
terminal les rappelle (`--yes` la saute). Sans terminal ni `--yes`, une
autre base qui a des sessions, ou des sessions illisibles, refusent en
code 2 ; les seules sessions de l'instance, non, et elles sont relues
juste avant le redémarrage : une autre base connectée entre-temps le
saute (code 1). `--pg-service`, en ligne de commande ou dans le profil,
doit nommer une unité PostgreSQL, jamais celle de l'instance : tout autre
nom refuse en code 2. Après `systemctl restart`, l'outil attend
`pg_isready` (sinon `SELECT 1`), `--start-wait` secondes au plus ; un
redémarrage ou une attente en échec qui laisse l'unité `inactive` ou
`failed` reçoit un `systemctl start` et la même attente. Un échec de
PostgreSQL rend le code 1, sans `-u`, et l'unité Odoo est relancée quand
même.

**Archive zip.** `--zip ARCHIVE` apporte le code, pour les serveurs sans
git. L'archive est inspectée avant tout arrêt : un chemin absolu, `..`,
une barre oblique inverse, un lien symbolique, un fichier spécial, un nom
en double, un fichier à sa racine ou un dossier de la racine qui n'est pas
un module (nom technique et `__manifest__.py`) refusent en code 2. Chaque
dossier de module de l'archive remplace en entier celui du dossier
d'addons : `--addons-dir`, sinon le premier dossier de l'`addons_path` qui
porte déjà un de ses modules ; un module de l'archive présent plus tôt
dans l'`addons_path` refuse (Odoo chargerait ce code-là). L'espace pour
l'extraction et pour la copie est vérifié avant l'arrêt, avec celui de la
sauvegarde et du retour arrière, en somme par système de fichiers. Après la
sauvegarde, une copie tar.gz des dossiers remplacés est écrite à côté
d'elle (`code-<base>-<horodatage>.tar.gz`), puis l'archive est extraite,
toutes deux sous le compte de l'unité. Sans `--module`, les modules de
l'archive sont mis à jour.

**Retour git.** `--rollback git` note HEAD de chaque dépôt git qui porte
un dossier de l'`addons_path` sous le dossier de travail de l'unité (ce
dossier lui-même exclu : il porte les outils). La référence où revenir est
celle de la dernière mise à jour réussie avec `--rollback git`, notée dans
`<state-dir>/<base>/git_heads.json` avec une empreinte des modules de la
base (`ir_module_module`) ; sans elle, ou quand les modules ont changé
depuis (une autre mise à jour, la liste des applications), HEAD lu avant
l'arrêt, et un retour arrière ne restaure alors que la base. Un dépôt
qui doit revenir et dont un fichier suivi est modifié, ou à qui manque le
commit de référence, refuse avant l'arrêt.

**Retour arrière.** Avec `--zip` ou `--rollback git`, quand `-u` échoue
(interruption comprise), ou quand la relance qui suit un `-u` réussi
échoue (l'unité est alors arrêtée de nouveau), la base est restaurée
depuis la sauvegarde vérifiée de cette exécution : chargée dans une copie
`<base>_rollback_<horodatage>` (empreinte, espace et chargement contrôlés
comme par `odoo_backup.py --restore`), qui prend ensuite la place de la
base par renommage, filestore compris. Avant le renommage, la base est
fermée aux connexions et ses sessions sont coupées. Le code n'est remis
qu'ensuite — la copie tar, ou `git checkout --detach` de la référence
dans chaque dépôt qui a bougé, les branches laissées où elles sont :
quand la base ne peut pas être restaurée, le code de la mise à jour
reste, celui qui correspond à la base qu'elle a laissée. La base laissée
par la mise à jour reste sous `<base>_failed_<horodatage>`, fermée aux
connexions (Odoo ne la liste pas, ses crons ne tournent pas), à supprimer
une fois examinée. Ce dont le retour arrière a besoin est vérifié avant
l'arrêt : l'espace de la copie dans le dossier de données de PostgreSQL,
qui doit se lire, et le droit CREATEDB du rôle ; un manque refuse en
code 2. Le code de sortie reste 1. `--no-backup` est refusé avec ces deux
options.

L'unité n'est jamais modifiée : l'outil la lit et lance seulement
`systemctl stop` / `start` (et `restart` de l'unité PostgreSQL avec
`--restart-postgresql`). Quoi qu'il arrive après l'arrêt — échec,
exception, Ctrl-C, SIGTERM —, une unité qui tournait est relancée. Sans
`--zip` ni `--rollback git`, rien n'est restauré : la sauvegarde sert à
une restauration décidée par une personne.

| Code | Sens |
|------|------|
| 0 | réussi (ou simulation) |
| 1 | mise à jour, relance ou liste en échec, service relancé |
| 2 | refusé avant tout arrêt (site encore occupé compris) |
| 3 | `--check-activity` : site occupé, ou activité illisible |
| 75 | une autre mise à jour ou sauvegarde de cette base est en cours |
| 130 | interrompu, service relancé |

Le journal de la mise à jour va dans `--log-dir` (par défaut
`/var/log/erplibre`, avec repli sur le dossier temporaire). Après chaque
exécution réelle, les journaux
`update-<base>-<horodatage>.log` de la base de plus de `--log-keep-days`
jours (180 par défaut, 0 les garde tous) sont retirés de ce dossier ; les
10 plus récents restent toujours, et un lien symbolique n'est jamais
retiré.

**Profil.** Les réglages durables d'une instance viennent de son profil de
production : `--profile FICHIER`, sinon `private/production/<unité>.json`
de ce checkout (l'unité de `--service`, sinon celle qui est détectée).
L'outil lit son groupe `update_module` (`timeout`, `start_wait`,
`ignore_error`, `log_dir`, `log_keep_days`, `warmup_deep`, `verbose`,
`rollback`, `pg_service`, `wait_quiet`), plus `instance.db`,
`backup.dest`, `backup.state_dir`, `warmup.login` et `warmup.api_key_file`
(pour `--warmup-login` et `--warmup-key-file`). Les chemins doivent être absolus, et
un motif `ignore_error` qui trouve n'importe quelle ligne d'erreur ou
n'importe quel titre de trace (`ValueError: …`) est refusé (code 2). La
ligne de commande l'emporte sur chaque valeur, `--profile-unset NOM` en
retire une, `--no-profile` ignore le fichier. Un profil trouvé par l'unité
que ce compte ne peut pas ouvrir est ignoré avec un ATTN ; donné par
`--profile`, ou avec `--profile-required`, il est refusé. Les
modules, l'unité, le compte, la configuration, les gestes
(`--restart-only`, `--update-list`, `--remove-missing`,
`--i18n-overwrite`, `--restart-postgresql`, `--check-activity`),
l'archive et son dossier
(`--zip`, `--addons-dir`), `--force`, `--no-backup`, `--yes` et
`--dry-run` ne s'y lisent jamais : une telle clé est ignorée avec un ATTN.
Un `rollback` du profil est écarté, avec un ATTN, sous `--restart-only`,
`--update-list`, `--remove-missing`, `--check-activity`, `--zip` et
`--no-backup`.
Le plan liste chaque valeur venue du profil, un motif `--ignore-error` par
ligne, avant toute commande simulée.

`--no-profile` rend l'abréviation `--no` ambiguë : argparse la refuse, il
faut écrire `--no-backup` en entier.

Du groupe `warmup` du profil, `--warmup-deep` ne lit que l'identifiant et
la clé d'API : la clé est une référence KeePass que `TODO › Exécution ›
Production` transmet par un fichier 0600, un chemin absolu, ou le
credential `warmup.api_key` de l'unité ; une référence KeePass
inaccessible ici écarte l'identifiant avec elle. Les voies suivent les
workers prefork de l'unité (la moitié, au moins 2), les pages et les
autres réglages du préchauffage gardent leurs défauts, et la vérification
de santé ne lit pas `health_check.timeout`.

## log_check.py

```bash
./script/odoo/log_check.py --since-last
./script/odoo/log_check.py --last 6
./script/odoo/log_check.py --since "2026-03-01 08:00" --until "2026-03-01 12:00"
./script/odoo/log_check.py --by-hour --days 7
./script/odoo/log_check.py --file /var/log/odoo/odoo.log --json
```

**Source.** L'unité est `--service`, sinon détectée comme pour
`update_module.py`. Quand sa configuration pose un `logfile`, Odoo y écrit
et c'est ce fichier qui est lu ; sinon `journalctl -u UNITÉ -o short-iso`,
lu au fil de l'eau avec un délai total `--timeout`. Une unité qui pose
`LogNamespace=` écrit dans le journal de ce namespace, que `journalctl -u`
seul ne voit pas : la propriété est lue par `systemctl show` et passe en
`--namespace=NOM` ; `--namespace NOM` la remplace. `--file` lit un fichier
donné, sans unité. Quand le compte ne peut pas lire la configuration, un
`--logfile` d'ExecStart est lu s'il y en a un, sinon le journal ; une lecture
du journal qui ne rend aucun enregistrement d'Odoo refuse alors (code 2,
conseil sudo) au lieu de dire qu'il n'y a rien à revoir.

**Fenêtre.** `--since-last` reprend après la dernière lecture : le curseur
du journal (`--after-cursor`), ou l'octet d'un fichier qui garde son inode et
n'a pas raccourci (sinon il est relu depuis le début, et le rapport le dit) ;
la première fois, les dernières 24 h. `--last HEURES`, `--since`/`--until`
(heure locale) et `--by-hour --days N` (7 par défaut, ajoute la matrice
heure × jour) ne touchent jamais l'état. Sans option de fenêtre : les
dernières 24 h. Une lecture complète de l'historique que garde le journal
est `--since` avec une date ancienne, par exemple `--since 2000-01-01`,
avec un `--timeout` à sa mesure : les 300 s par défaut arrêtent un journal
de plusieurs jours à des centaines de milliers de lignes par jour, et la
lecture est refusée avec le code 2.

**Durée de lecture.** `--timeout` (300 s) borne toute la lecture. Avec
`--by-hour` et sans `--timeout` tapé, la borne grandit avec les jours lus :
120 s par jour, jamais moins que le défaut ou la valeur du profil ;
`TODO › Exécution › Production` transmet cette borne. Sur un terminal, les
lignes lues et les secondes écoulées s'écrivent sur stderr toutes les
500 000 lignes.

**État.** `--state-dir/<unité>.json` (par défaut
`/var/lib/erplibre-logcheck`), `<unité>+<namespace>.json` pour le journal
d'un namespace, pour que deux journaux ne partagent jamais un curseur ; un
curseur retenu pour un autre namespace ne sert pas. Il est écrit seulement
après une lecture complète et
réussie, par un fichier temporaire puis un renommage ; un état qui est un
lien symbolique n'est ni lu ni remplacé. Quand le dossier n'est pas
inscriptible, le rapport s'affiche quand même et dit « position non
retenue ».

**Rapport.** Un sommaire d'une ligne par catégorie, puis : (1) traces
Python groupées par leur ligne d'exception finale, avec nombre, première
et dernière heure, un exemple (`--full-trace` le montre en entier) et une
indication selon la classe d'exception (accès, enregistrement supprimé,
validation, concurrence, connexion PostgreSQL, mémoire, délai, requête
d'un client, erreur de programmation) ; (2) autres enregistrements
`ERROR`/`CRITICAL` groupés par logger et message normalisé ; (3) requêtes
SQL refusées (`odoo.sql_db: bad query`) par table et raison PostgreSQL ;
(4) échecs d'envoi de courriel classés passagers ou PERMANENTS, avec le
réglage d'Odoo à vérifier, les bases, la paire From / expéditeur
d'enveloppe que cite un serveur qui refuse ; (5) bruit
connu compté à part : cartes source d'assets périmés, conflits de
sérialisation qu'Odoo rejoue, abonnements push à clé VAPID périmée,
`invalid_request` d'OAuth, abonnements push en double, `AccessDenied` du
`web_editor` d'Odoo 18 sur le websocket (Odoo 18 seulement), plus
`--ignore REGEX` (cherché dans la ligne d'en-tête et l'exception finale,
jamais dans les cadres de la trace) ; les avertissements connus
(`dbfilter`, « called ignoring args », CSRF) sont listés dessous ; (6) la
matrice de `--by-hour` ; (7) requêtes hors du protocole HTTP que gevent
(logger `longpolling`) ou werkzeug refusent (« Invalid HTTP method »,
« code 400, message Bad request version »), groupées par adresse source
quels que soient les octets reçus, avec le conseil de ne joindre les ports
d'Odoo que par le proxy inverse (`health_check.py`,
[doc/PRODUCTION.fr.md](../../doc/PRODUCTION.fr.md)) ; (8) refus d'ACL,
journalisés en `INFO`, par base, opération, uid et modèle, jamais à
revoir ; (9) l'état de la base avec `--with-db`. Seuls `ERROR` et
`CRITICAL` sont « à revoir », plus un échec d'envoi PERMANENT journalisé en
`WARNING`. Un groupe dont la dernière occurrence précède le dernier
démarrage de l'unité (`ActiveEnterTimestamp`) porte « fini avant le
dernier démarrage ». `--errors-only` garde ce qui compte au verdict ((1) à
(4), (6), (7)) et (9). Une ligne brute hors du format d'Odoo (sortie de
`traceback.print_exc`, `print` sur stderr) n'a pas d'en-tête : elle
rejoint l'enregistrement précédent et ne compte jamais seule. Toute
adresse de courriel du rapport, en texte comme en JSON, est masquée en
`j***@example.org` sans `--details` : la paire From / expéditeur
d'enveloppe, et les titres et échantillons des traces et des erreurs. Les
heures sont locales. `--json` donne un résumé aux clés anglaises stables
(`protocol`, `known_warnings`, `acl_denied`, `database`, un `hint` et un
`before_restart` par groupe) ; `update_module.py` emploie le même
analyseur.

**Base, sur demande.** `--with-db` lit aussi la base de l'instance
(`--db`, sinon celle de l'unité) par psql sous le compte de l'unité, en
transaction en lecture seule : courriels par état,
`mail.session.batch.size` et serveurs de courriel sortant (hôte, port,
chiffrement, filtre « De », actif). Il faut root ou ce compte. Le nom et
l'identifiant d'un serveur, et le filtre « De » en clair, demandent
`--details`, qui ne vient jamais d'un profil. Odoo ne choisit un serveur
sortant que parmi les actifs : sans aucun actif, il envoie avec les
options `smtp_*` de son fichier de configuration, et le rapport le dit. Le
journal ne le prouve pas : l'échec qu'Odoo journalise cite
`SMTP server 'None'` même quand un serveur enregistré a servi. Une base illisible ne change
ni le verdict ni le code de sortie : le rapport dit pourquoi.

**Profil.** Le groupe `log_check` d'un profil de production
(`private/production/<unité>.json`, ou `--profile FICHIER`) donne les
valeurs par défaut de `--namespace`, `--days`, `--ignore`, `--state-dir`
(chemin absolu), `--full-trace`, `--top`, `--timeout`, `--verbose` et
`--with-db`, et de `--db` par la base de l'instance. Le
profil lu est celui de l'unité nommée par `--service` ou de l'unité
détectée ; `--file` ne lit aucun profil d'unité et écarte le `namespace`
d'un profil explicite. La ligne de commande gagne toujours : un `--ignore`
tapé remplace les motifs du profil au lieu de s'y ajouter. `--no-profile`
ignore le profil, `--profile-unset top` en retire une valeur. La fenêtre,
`--file`, `--until`, `--json`, `--errors-only` et `--details` ne viennent
jamais d'un profil. Le rapport
texte nomme le profil et liste chaque valeur reprise, marquée « (profil) » ;
`--json` ajoute une clé `profile` (`path`, `values`, `ignored`) et écrit les
avertissements sur stderr.

Il n'écrit rien d'autre que son fichier d'état et ne lit aucune base sans
`--with-db`. Root n'est pas exigé quand le compte est membre de `systemd-journal` (ou `adm`) ;
sinon journalctl ne montre que les messages du compte, ce qui est détecté et
signalé en code 2 avec le conseil de passer par sudo.

| Code | Sens |
|------|------|
| 0 | rien à revoir |
| 1 | quelque chose à revoir |
| 2 | lecture impossible (droits, unité, fichier, options) |
| 130 | interrompu |

## mail_retry.py

```bash
./script/odoo/mail_retry.py --dry-run
sudo ./script/odoo/mail_retry.py
sudo ./script/odoo/mail_retry.py --resend oldest 10 --yes
sudo ./script/odoo/mail_retry.py --resend ids 7404,7405 --yes --json
sudo ./script/odoo/mail_retry.py --resend all --yes --interval 30
./script/odoo/mail_retry.py --list --all-databases --sent 20
```

**Liste, en lecture seule.** Une requête `psql` sous le compte de l'unité,
les paramètres de connexion de sa configuration Odoo passés par
l'environnement et une transaction en lecture seule forcée par
`PGOPTIONS` : les `mail.mail` à l'état `exception` créés dans les `--days`
derniers jours (30), du plus ancien au plus récent, avec date, sujet,
destinataires masqués par défaut (`j***@example.org`, un nom affiché réduit
à son initiale ; `--details` montre tout) et la cause de l'échec, passagère
ou PERMANENTE, dont les adresses sont masquées de même, au texte comme en
`--json`. Puis les totaux par sujet, cause et jour, et les
avertissements : une cause PERMANENTE échoue de nouveau tant que le réglage
nommé n'est pas corrigé. Un refus par la limite de messages par session du
serveur SMTP (452 4.4.5, puis 503 Multiple MAIL) donne le plus grand groupe
de destinataires de ces courriels (« au moins N » quand une liste de
destinataires est coupée à 300 caractères) et la valeur de
`mail.session.batch.size` : une session porte jusqu'à autant de courriels
(1000 sans le paramètre) et un message par destinataire de chacun, donc le
serveur en compte la somme. Baisser `mail.session.batch.size` pour que,
multiplié par le plus grand groupe, il reste sous la limite, ou relever la
limite du serveur quand le groupe d'un seul courriel la dépasse ; un renvoi
fait avant échoue de nouveau et peut envoyer deux fois aux premiers
destinataires. Plus de 10 courriels choisis pour le renvoi avec
`mail.session.batch.size` absent ou au-dessus de 20 risquent la même limite
(toute la liste quand aucun renvoi n'est possible ; après le choix au menu).

La liste montre aussi les serveurs de courriel sortant (hôte, port,
chiffrement, filtre « De », inactif ; nom et compte seulement avec
`--details`, jamais le mot de passe) et avertit quand aucun n'est actif :
Odoo envoie alors par les options `smtp_*` de son fichier de configuration.
Chaque adresse de destinataire est contrôlée hors ligne
(`script/lib_ops/email_check.py`) : une syntaxe cassée, ou un domaine à une
ou deux lettres d'un grand fournisseur de boîtes aux lettres, fait passer la
cause à « adresse invalide » avec la correction proposée, masquée comme
l'adresse (`c***@gmial.com` → `c***@gmail.com`), et le document lié
(`event.registration #42`) où corriger l'adresse dans Odoo. Une liste de
destinataires coupée à 300 caractères n'accuse jamais sa dernière adresse.
`--sent N` ajoute les N derniers courriels envoyés encore en base (les
courriels supprimés une fois envoyés, `auto_delete`, n'y figurent jamais) ;
sujets seulement avec `--details`. `--all-databases` ajoute, en lecture
seule, les courriels en échec et en file de chaque base du serveur qui a
une table `mail_mail`, et fonctionne quand aucune base n'est trouvée pour
l'instance ; il ne renvoie jamais rien.

**Renvoi, par l'ORM.** `--resend all | oldest N | ids LISTE` avec `--yes`
(sans terminal, rien n'est renvoyé sans lui) ; sur un terminal sans
`--resend`, un menu : `[a]` tous, `[o]` les plus anciens, `[i]` des ids,
`[c]` un par un (id, date, destinataires masqués et cause, `o/N/q`), `[n]`
aucun (par défaut). `[c]` demande un dernier accord avant tout renvoi ;
Ctrl-C ou la fin de l'entrée y annulent tout le choix. Le menu n'est offert que si le shell se construit et
que son programme existe ; sinon la liste dit pourquoi. `--list` ne fait
que lister. Le shell d'Odoo de
l'unité, construit à partir de son `ExecStart` comme le construit
`update_module.py --update-list` (ses options, `--addons-path` compris,
gardées), tourne sous son compte dans son dossier de travail, avec un court script sur son entrée standard : il relit les
courriels encore en `exception`, appelle `action_retry()` quand la méthode
existe, sinon `write({'state': 'outgoing'})`, valide, et rend son bilan en
JSON. L'action planifiée « Mail: Email Queue Manager » envoie ensuite la
file à son prochain passage, toutes les heures par défaut en Odoo 18 ; le
rapport dit comment la lancer à la main. `--send-now` appelle
`process_email_queue(ids=…)` sur les courriels remis en file, dans le même
shell. `--interval S` (0 à 3600) envoie les courriels un par un :
`mark_outgoing()` sans validation, puis `send(auto_commit=True)`, qui ouvre
sa propre session SMTP et valide chaque courriel, puis S secondes avant le
suivant ; l'action planifiée ne les voit jamais en file, et l'espacement ne
dépend pas de sa période. Le shell termine sa transaction avant chaque
attente et relit le courriel suivant après elle : un courriel renvoyé
depuis Odoo entre-temps est ignoré. `--send-now` avec un `--interval`
supérieur à 0 est refusé. Avec l'un ou l'autre, chaque courriel est rapporté
envoyé, traité puis supprimé par Odoo (`auto_delete`), de nouveau en échec,
ou encore en file, et le délai du shell grandit de l'intervalle plus 60 s
par courriel. Aucune écriture SQL n'est jamais faite. `--dry-run` montre la
sélection, la commande et le script exacts. Au-delà de `--timeout`, tout le
groupe de processus du shell est arrêté ; une validation a pu précéder
l'arrêt, l'outil dit donc que l'issue est inconnue et qu'il faut relister.

**Trace.** Chaque renvoi lancé est noté par `logger -t erplibre-mail-retry`
(qui, compte, unité, base, mode, méthode, ids et issue de chaque courriel,
code de sortie ; jamais d'adresse, de sujet ni de corps), sinon dans
`/var/lib/erplibre-mail-retry/resend.log` ; quand ni l'un ni l'autre ne
s'écrit, un ATTN le dit.

**Profil.** `--days`, `--timeout`, `--interval`, `--verbose` et la base peuvent venir du
profil JSON de l'instance, `private/production/<service>.json` (groupe
`mail_retry`, base dans `instance.db`), ou de `--profile FICHIER` ; la ligne
de commande gagne toujours, `--profile-unset days` retire une valeur et
`--no-profile` ignore le fichier. `--details`, `--resend`, `--yes`,
`--list`, `--send-now`, `--sent`, `--all-databases`, `--dry-run` et
`--json` n'y sont jamais lus : une clé du profil
qui en nomme un est ignorée avec un ATTN. Avec `--resend`, le `days` du
profil est écarté : un renvoi choisit dans la liste de la fenêtre par
défaut ou d'un `--days` tapé sur la ligne de commande. Avec `--send-now`,
l'`interval` du profil est écarté. La sortie texte liste chaque
valeur tirée du profil (`--days 14 (profile)`) avant toute commande ;
`--json` ajoute une clé `"profile"` (chemin, valeurs brutes, clés ignorées)
et écrit les avertissements sur stderr.

```json
{"version": 1, "service": "odoo-exemple.service",
 "instance": {"db": "exemple_db"}, "mail_retry": {"days": 14}}
```

Root n'est nécessaire que pour devenir le compte de l'unité. Un compte
d'opérateur qu'une règle sudoers `NOPASSWD` laisse lancer des commandes
sous ce compte convient aussi (`sudo -n -u COMPTE --`, jamais de mot de
passe demandé) : le shell passe par lui, et psql seulement quand la
configuration ne porte pas de mot de passe de base, qui se verrait sinon
sur la ligne de commande. La règle est sondée sans terminal, comme tourne
le shell : un ticket sudo en cache ne suffit pas. Le dossier de travail de
l'unité doit être accessible à ce compte d'opérateur, sinon le renvoi
demande root.

| Code | Sens |
|------|------|
| 0 | aucun courriel en échec, ou tous les courriels choisis remis en file (ou envoyés) |
| 1 | des échecs listés et non renvoyés, une partie de la sélection ignorée, ou un courriel de nouveau en échec |
| 2 | refusé ou impossible (détection, droits, psql, shell sans réponse) |
| 130 | interrompu |

### Odoo 12 à 18

| Point | Variation |
|-------|-----------|
| Ligne de journal | `date heure,ms pid NIVEAU base logger: message`, suivie de `perf_info` depuis 13 ; base `?` hors requête ; heure de l'en-tête en UTC |
| `mail.mail.failure_type` | présent en 18 ; non vérifié de 12 à 17 ; lu sans branchement (`to_jsonb(m)->>'failure_type'`), le texte décide quand il manque |
| `mail.mail.action_retry()` | vérifié en 18 seulement ; repli `write({'state': 'outgoing'})` |
| `process_email_queue(ids=…)`, `send(auto_commit=True)`, `mark_outgoing()` | vérifiés en 18 seulement (l'action de la file y tourne toutes les heures par défaut) ; `mark_outgoing` se replie sur `write` |
| Filtre « De » (`from_filter`) | 15+ ; nommé dans le conseil sur l'expéditeur à partir de 15 |
| Domaines d'alias (expéditeur par défaut, catchall) | 17+ ; paramètres système `mail.default.from` et `mail.catchall.domain` jusqu'à 16 |
| `mail.session.batch.size` | présent en 18 ; non vérifié de 12 à 14 |

## health_check.py

```bash
./script/odoo/health_check.py --url https://odoo.example.org
./script/odoo/health_check.py --url odoo.example.org --mail-domain example.org --dkim-selector s1
./script/odoo/health_check.py --local --json
./script/odoo/health_check.py --local --assets
```

Il vérifie une instance Odoo, servie par systemd ou publiée à une URL. Ce
n'est pas le **Bilan de santé** (Healthcheck) de TODO, entrée propre du
menu principal (`TODO › Bilan de santé`), qui vérifie le checkout ERPLibre — dépôts, venvs, hooks —
et ne touche à aucune instance. Dans `make todo` : `TODO › Exécution ›
Production › Santé et préchauffage`, dont l'entrée [8] ajoute `--assets` à
la vérification de cette instance.

`--url` (répétable ; un hôte nu veut dire `https://hote`) sonde à travers
le proxy inverse ; `--local` (avec `--service`, sinon l'unité détectée)
sonde l'adresse que donne la configuration de l'unité, avec `?db=` quand la
base est connue. Sans root, une configuration trouvée mais illisible
(fichier refusé, ou caché par un dossier que ce compte ne traverse pas)
n'arrête plus `--local` quand l'ExecStart de l'unité nomme le port : il
vient du `--http-port`, la base de `-d`, et `odoo_conf`, `list_db`,
`mail_session_limit` et `addons_path` rendent un SKIP qui nomme le
fichier. Sans port dans l'ExecStart (8069 pourrait être une autre
instance), sous root, ou avec `--strict-config` (ce que passe le menu
TODO, qui propose alors sudo), elle refuse toujours (code 2). Une URL qui
porte un identifiant (`compte:mdp@`) ou un
autre schéma que http(s) est refusée. Lecture seule : des GET, et un appel
JSON-RPC sans authentification à `/web/webclient/version_info` pour la
version. Aucun cookie, aucun en-tête `Authorization`, aucun proxy de
l'environnement, corps lus jusqu'à 1 Mio, `--timeout` (10 s) sur chaque
requête, connexion TLS et recherche DNS. Avec `--url`, `--connect-to
HOTE[:PORT]` ouvre chaque connexion vers le nom de l'URL à cette adresse
(le proxy inverse local, quand le serveur ne joint pas son propre nom
public : pas de DNS interne, NAT sans retour en épingle) ; l'en-tête Host,
le SNI de TLS et la vérification du certificat gardent le nom de l'URL.
`PORT` remplace le port de l'URL ; `http://hote/`, sondé pour la
redirection, garde le port 80. C'est le champ `connect_to` du profil,
retenu seulement avec une URL.

| Vérification | OK | ATTN | FAIL | SKIP |
|--------------|----|------|------|------|
| `http_login` | 200 en moins de 5 s | lente, redirection vers le sélecteur de bases, vers HTTP clair ou un autre hôte | aucune réponse, 5xx, autre statut | |
| `web_health` | 200 `pass` | réponse inattendue | aucune réponse, 5xx, `fail` | 404 (route absente) |
| `tls_certificate` | 21 jours ou plus | moins de 21 jours | moins de 7 jours, expiré, refusé (nom, chaîne, autosigné) | URL http, `--local` |
| `http_redirect` | `http://hote/` redirige vers https sur le même hôte | autre hôte, port 80 fermé, autre statut | servi en clair | URL http, `--local` |
| `hsts` | `max-age` ≥ 1 jour | absent, plus court | | pas de 200 sur `/web/login`, URL http, `--local` |
| `frame_headers` | X-Frame-Options ou `frame-ancestors` de CSP sur le 200 de `/web/login` | ni l'un ni l'autre : Odoo les envoie, le proxy les retire | | pas de 200 sur `/web/login`, `--local` |
| `oauth_redirect` (`--url`, quand `/web/login` porte un lien `auth_oauth`) | chaque `redirect_uri` sur le schéma, l'hôte et le port de l'URL qui a servi la page (après une redirection de http vers https sur le même hôte) | | un autre : `proxy_mode` ou `X-Forwarded-Host`/`-Proto` manquent derrière le proxy | |
| `db_manager`, `db_selector` | bloqué (401/403/404/3xx), page « disabled » (`list_db = False`) | indéterminé (5xx) ; exposé en `--local` ; sélecteur qui liste les bases | gestionnaire joignable, ou mot de passe maître absent, en `--url` | |
| `list_db` (`--local`) | `False` | absent ou vrai | | |
| `odoo_conf` (`--local`) | lu sans erreur | un avertissement (commentaire après une valeur texte, limite douce au-dessus de la dure, ancien nom) | Odoo refuse le fichier à son prochain démarrage, ou ne peut pas servir avec lui | |
| `websocket` (`--url`) | relayé (400/426) | 404, aucune réponse | 502/503/504 | `--local` |
| `robots` (`--url`) | servi, ou `Disallow: /` sans ligne `Sitemap:` (pas de site public) | `Disallow: /` avec une ligne `Sitemap:` (l'URL employée n'est pas le domaine du site) | | 404 |
| `mail_spf` | un enregistrement fini par `-all`/`~all` | autre fin | aucun, plusieurs, `+all` | ni dig ni host, recherche en échec |
| `mail_dmarc` | présent (politique affichée) | absent | | ni dig ni host, recherche en échec |
| `mail_dkim` (`--dkim-selector`) | clé trouvée | | absente, clé vide | ni dig ni host, recherche en échec |
| `mail_mx` | MX listés par préférence | aucun, ou MX nul (RFC 7505) : réponses et rebonds perdus | | ni dig ni host, recherche en échec |
| `mail_session_limit` (`--local`, `--mail-days`, 7, 0 désactive) | aucun courriel refusé par la limite par session du serveur SMTP | | des refus : nombre, plus grand groupe de destinataires (`≥N` quand coupé), `mail.session.batch.size` | base inconnue, PostgreSQL illisible (ni root, ni le compte de l'unité, ni `sudo -n`) |
| `addons_path` (`--local`, quand l'unité ou sa configuration en déclare un) | chaque dossier porte un module installé, `base`, `web` ou un module server-wide | des dossiers sans aucun module installé (nombre, modules ; conseil `odoo_conf_check.py --trim`, et `--preload` dès Odoo 16 sans `erplibre_preload_statics`, ou l'ExecStart de l'unité quand elle passe `--addons-path` ou `--load`) ; un module installé dans aucun dossier | | une base de l'instance illisible |
| `certbot_renewal` (`--local`) | `certbot.timer` ou `snap.certbot.renew.timer` actif (`systemctl is-active`), ou `/etc/cron.d/certbot` quand il s'exécute (la ligne du paquet Debian se saute sous systemd) | certbot installé (binaire, ou `/etc/letsencrypt/renewal`) sans aucun des trois | | certbot absent |
| `assets` (`--assets`) | chaque paquet cité par `/web/login` (10 au plus, redirections suivies sur le même hôte) répond 200 | | l'un ne répond pas 200 : page blanche | pas de 200 sur `/web/login`, aucun paquet cité, sélecteur de bases |

Le certificat n'est jugé que par `tls_certificate` : les autres requêtes
HTTPS ne le vérifient pas, pour qu'un certificat refusé donne un seul FAIL
et que les autres vérifications répondent encore. Une `--url` en HTTP clair
ajoute un ATTN `https`. Le DNS passe par `dig` ou `host` (la bibliothèque standard ne cherche ni MX
ni TXT), domaine et sélecteur validés d'abord (pas de `-` en tête) ; une recherche en échec est
un SKIP, jamais « enregistrement absent ». dig rend 0 pour toute réponse,
SERVFAIL et REFUSED compris : le statut de l'en-tête de sa réponse
tranche, et seuls NOERROR et NXDOMAIN sont définitifs. Aucun service web
tiers n'est contacté.

Un déploiement par défaut obtient un FAIL sur `db_manager` par `--url` :
Odoo garde `list_db = True` quand la configuration ne le pose pas, et les
gabarits nginx ne bloquent pas `/web/database`. Poser `list_db = False`, ou
refuser `/web/database` dans nginx.

Le conseil de `hsts` renvoie à `script/nginx/template_nginx_ssl_odoo_18.0.txt`,
le gabarit nginx du dépôt pour Odoo 18, dont les blocs `location` envoient
l'en-tête.

Clés de `--json` (anglais, stables) : `tool`, `odoo_version`, `targets`
(`kind`, `url`, `odoo_version`), `checks` (`id`, `target`, `status`,
`message`, `hint`, `data`), `summary` (`ok`, `attn`, `fail`, `skip`),
`exit_code`.

`mail_session_limit` lit les courriels en échec par la requête en lecture
seule de `mail_retry.py`, sous le compte de l'unité ; il n'affiche jamais
d'adresse.

**Profil.** Le groupe `health_check` d'un profil de production donne
`--url` (une liste), `--mail-domain`, `--dkim-selector`, `--mail-days`,
`--assets`, `--timeout`, `--verbose` et `--connect-to`. Avec `--local`, le profil lu est celui de l'unité que nomme
`--service`, ou de l'unité détectée ; sans `--local`, seul `--profile
FICHIER` en apporte un, dont les URL sont sondées sans nommer de service.
Un `dkim_selector` sans `mail_domain` effectif est écarté avec un ATTN. La
ligne de commande gagne toujours : une `--url` tapée remplace toute la
liste du profil. `--no-profile` ignore le profil, `--profile-unset url` en
retire une valeur. `--local`, `--service`, `--strict-config` et `--json` ne viennent jamais
d'un profil. Le rapport texte nomme le profil et liste chaque valeur qu'il
en a prise, marquée « (profil) », avant la première sonde ; `--json` ajoute
une clé `profile` (`path`, `values`, `ignored`) et écrit les
avertissements sur stderr.

| Code | Sens |
|------|------|
| 0 | aucun FAIL (les ATTN sont listés) |
| 1 | au moins un FAIL |
| 2 | vérification impossible (usage, détection, configuration introuvable, ou illisible et non contournée) |
| 130 | interrompu |

## odoo_conf_check.py

```bash
./script/odoo/odoo_conf_check.py
./script/odoo/odoo_conf_check.py --file /etc/odoo/odoo.conf --odoo-version 16
./script/odoo/odoo_conf_check.py --service odoo-exemple --json
./script/odoo/odoo_conf_check.py --trim --dry-run
sudo ./script/odoo/odoo_conf_check.py --preload --trim
```

Odoo n'a pas de commande qui vérifie seulement son fichier de
configuration : une erreur se voit au démarrage, c'est-à-dire après un
`systemctl stop`. Cet outil lit le fichier de `--file`, sinon celui que lit
l'unité systemd (`--service`, sinon l'unité détectée, comme la trouve
`update_module.py`), avec les règles d'Odoo lui-même, et ne change rien
sans `--preload` ni `--trim`. Dans `make todo` : `TODO › Exécution ›
Production › Santé et préchauffage › Valider odoo.conf`.

| Niveau | Constat |
|--------|---------|
| erreur | clé ou section donnée deux fois, ligne hors de toute section ou sans `=` (`configparser` strict refuse tout le fichier) ; une option typée (`workers`, ports, `limit_*`…) ou à choix (`log_level`, `db_sslmode`) dont optparse refuse la valeur, commentaire après elle compris (`workers = 4 # quatre` garde `# quatre` dans la valeur) ; un commentaire après une valeur de connexion ou d'écoute (`db_host`, `db_user`, `db_name`, `db_replica_host`, `http_interface`), passée telle quelle à PostgreSQL ou au socket ; une limite de mémoire sous 100000 (des octets, voulus en Mo) |
| avertissement | aucune section `[options]` (Odoo démarre avec ses valeurs par défaut) ; commentaire après une autre valeur texte ; `limit_memory_soft` au-dessus de `limit_memory_hard` ; `limit_memory_soft` sous 1024 Mo avec des workers (16 et suivantes) ; `longpolling_port` dès la 17 (ignoré, le bus écoute sur `gevent_port`) ; un ancien nom (`xmlrpc_port`) et son nouveau nom posés tous les deux à des valeurs différentes ; trop de workers pour les processeurs, ou pour la mémoire |
| info | ancien nom (`xmlrpc_port`, lu comme `http_port`) ; limites `gevent` non posées (18) ; `workers = 0` ; `limit_memory_soft`/`limit_memory_hard` conseillés |

Seule une ligne qui COMMENCE par `#` ou `;` est un commentaire.
`True`/`true` et `False`/`false` sont des booléens ; toute autre valeur
d'une option typée passe par optparse (`0x10` et `-1` passent, `08` et
`2048MB` non). La valeur d'une clé qui ressemble à un secret
(`admin_passwd`, `db_password`, `sentry_dsn`…) n'est jamais citée, ni le
compte et le mot de passe d'une adresse (`schéma://compte:mot@hôte`),
quelle que soit la clé.

Les types suivent la version d'Odoo : `--odoo-version`, sinon le
`.odoo-version` du dossier de l'unité (ou du dossier du fichier avec
`--file`), sinon un chemin `odooNN.0` de la ligne de commande de l'unité ;
inconnue, seuls les types communs aux versions 12 à 18 sont vérifiés. Les
conseils de workers et de mémoire suivent le guide de déploiement d'Odoo —
au plus (2 × CPU) + 1 workers, 150 Mo par worker léger et 1 Gio par lourd
— avec les processeurs et la mémoire de `--cpus` et `--memory-mb`, sinon
de ce poste (les limites d'un cgroup ne sont pas lues). Les limites
conseillées gardent 15 % de la mémoire pour le reste du poste et une marge
de 10 %, et ne mettent jamais `limit_memory_soft` sous 1050 Mo.

La même validation tourne dans `update_module.py` avant tout arrêt (une
erreur refuse, code 2) et dans `health_check.py --local` (résultat
`odoo_conf`).

**Écrire `server_wide_modules` et l'`addons_path`.** Dès Odoo 16, chaque
worker bâtit la liste des dossiers `static/` de l'`addons_path` au premier
fichier statique qu'il sert. `--preload` ajoute `erplibre_preload_statics`
(d'`ERPLibre_erplibre_addons`) à `server_wide_modules`, `base` et `web`
gardés en tête : le processus maître bâtit la liste une seule fois, avant
le démarrage des workers. Il refuse avant Odoo 16, quand le module n'est
dans aucun dossier de l'`addons_path`, et quand l'unité passe `--load`.
`--trim` retire de l'`addons_path` les dossiers qui ne portent aucun
module installé, lus en lecture seule dans les bases de l'unité (sa base,
sinon, avec un `dbfilter` ou sans base seule, chaque base d'Odoo du
serveur) ; un module à mettre à jour, à désinstaller ou à installer compte
comme installé, puisqu'Odoo en charge le code. Un dossier absent et ceux de
`base`, de `web`, d'un module server-wide ou du module de préchargement
sont toujours gardés. Il refuse avec `--file`, quand les modules installés
ne se lisent pas, quand un module installé n'est dans aucun dossier, et
quand l'unité passe `--addons-path`. Les deux veulent un fichier sans
erreur, en UTF-8 strict. Les changements sont listés d'abord ; au
terminal, une question décide (`--yes` la saute), `--dry-run` n'écrit
jamais, et sans terminal rien n'est écrit sans `--yes`. Un fichier en lien
symbolique s'écrit à sa cible. Le fichier est copié en
`FICHIER.bak-AAAAMMJJ-HHMMSS` (mêmes droits, un nom neuf qui ne suit
jamais un lien) avant que le nouveau texte le remplace d'un coup,
propriétaire et droits gardés ; seules les lignes de ces clés changent
(clés indentées comprises), toute autre clé doit garder sa valeur, et un
fichier modifié depuis sa lecture n'est pas écrasé. Odoo le lit à son prochain démarrage (`update_module.py
--restart-only`). Dans `make todo` : `TODO › Exécution › Production › Santé
et préchauffage › Précharger les dossiers statiques` et `› Réduire
l'addons_path` (simulation, confirmation, puis l'outil sous sudo, qui
redemande).

**Profil.** Le groupe `odoo_conf` donne `--cpus`, `--memory-mb` et
`--verbose`. `--file`, `--service`, `--odoo-version`, `--json`,
`--dry-run`, `--preload`, `--trim` et `--yes` ne viennent jamais d'un
profil. Avec `--file`, l'unité n'est pas devinée : seul `--profile`
apporte un profil.

Clés de `--json` (anglais, stables) : `tool`, `service`, `path`,
`odoo_version`, `findings` (`level`, `line`, `key`, `code`, `message`),
`summary` (`error`, `warning`, `info`), `host` (`cpus`, `memory_mb`),
avec `--preload` ou `--trim` `changes` (analyse `addons_path`,
`removed_paths`, `server_wide_before`, `server_wide_after`, `changed`,
`written`, `backup`), `exit_code`.

| Code | Sens |
|------|------|
| 0 | aucune erreur (les avertissements sont listés) ; avec `--preload` ou `--trim`, écrit, déjà à jour, ou laissé tel quel faute d'accord |
| 1 | au moins une erreur : Odoo refuse le fichier à son prochain démarrage, ou ne peut pas servir avec lui ; rien n'est écrit |
| 2 | vérification ou écriture impossible (usage, détection, fichier ou base illisible, fichier non inscriptible : lancer avec sudo) |
| 3 | écriture refusée pour une raison que sudo ne change pas (version d'Odoo, `--load` ou `--addons-path` de l'unité, `addons_path`, fichier modifié ou pas en UTF-8) ; rien n'est écrit |
| 130 | interrompu |

## warmup_http.py --deep

```bash
./script/odoo/warmup_http.py --deep --local
./script/odoo/warmup_http.py --deep --url https://odoo.example.org -d BASE --max-pages 50
./script/odoo/warmup_http.py --deep --local --login admin --api-key-file ~/.odoo_key --models res.partner,sale.order
./script/odoo/warmup_http.py --deep --url https://odoo.example.org --connect-to 127.0.0.1 --workers 8 --page /shop --verbose
```

Sans `--deep`, rien ne change : une ligne, muet avec `--quiet`, toujours le
code 0, options inconnues transmises à Odoo ; un `--deep` placé après `--`
appartient à Odoo. Chaque sonde du mode par défaut, une par worker
prefork, demande aussi `/web/static/img/favicon.ico` dès qu'Odoo répond :
dès Odoo 16, un worker bâtit à son premier fichier statique la liste des
dossiers `static/` de tout l'addons_path, ce qui prend des secondes avec un
addons_path chargé. Quand Odoo charge le module server-wide
`erplibre_preload_statics` (`--load` de la ligne de commande, sinon
`server_wide_modules`), le processus maître l'a déjà bâtie pour chaque
worker : un seul fichier statique est demandé après les sondes, comme
contrôle ; `--deep` donne sa durée, avec un ATTN dès 2 s (le module n'a
pas listé les dossiers : voir le journal d'Odoo à son démarrage). Avec
`--deep` : attente de la première réponse de
chaque worker (`--timeout`, 120 s ; 502, 503 et 504, les réponses d'un
proxy inverse tant qu'Odoo démarre, veulent dire « pas encore prêt », 500
reste une réponse), avec la même requête statique vers le port d'Odoo
seulement, jamais vers `--url`, qu'un cache peut servir. Les workers
viennent de `--workers`, sinon de l'unité (`--local`) ou de la
configuration (adresse du mode par défaut) ; ils sont inconnus derrière
`--url`. Puis travail par `--repeat` voies — par défaut la moitié des
workers, au moins 2, au plus les workers et 16, une seule en mode threadé
ou inconnu ; la bannière affiche `×N` —, chacune avec ses cookies et sa
propre session ouverte sur
`/web/login?db=BASE` : deux requêtes d'une même session ne partent jamais
en même temps (Odoo 16+ tire le visiteur anonyme de l'IP, de l'User-Agent
et de la session, et des requêtes simultanées d'une même session
upserteraient la même ligne `website_visitor`, journalisé en ERROR).
`/web/login`, `/`, chaque `--page CHEMIN` (répétable) et au plus
`--max-pages` (20) pages HTML de `/sitemap.xml` (un index est suivi d'un
cran ; seul le chemin de chaque `<loc>` est gardé, la requête part vers la
cible). Puis les variantes de langue que ces pages annoncent (`<link
rel="alternate" hreflang>`, sans `x-default` ni la page elle-même),
relatives ou sur l'hôte de la cible ou du lien canonique de la page, au
plus `--max-pages` de plus : le sitemap d'Odoo ne liste que la langue par
défaut. Puis chaque paquet d'assets que ces pages citent
(`/web/assets/…`, et `/web/content/…assets_…` des versions anciennes), et
dès Odoo 17 (version lue par `/web/webclient/version_info`) les paquets du
client web `web.assets_web.min.js` et `.min.css` par
`/web/assets/pxwrmup/<fichier>`, un identifiant qu'aucun paquet
enregistré ne porte (`any` servirait un paquet périmé par une mise à jour
de module) : la route publique construit le paquet courant et y redirige ; jusqu'à Odoo 16, ces routes ne servent qu'un paquet déjà
construit, ce que fait une session web, et le bilan le dit. Chaque page
ou paquet est demandé une fois seul par la première voie — ce premier
rendu compile les gabarits ou construit le paquet —, puis une fois par
chacune des autres voies, à la fois. Une réponse 5xx est redemandée,
jusqu'à 4 requêtes à 1 s d'intervalle, la dernière faisant foi (un worker
qui bâtit son cache de gabarits peut rater son premier rendu) ; jamais un
4xx ni une absence de réponse. Ce qui échoue encore à la première requête
n'est pas répété par les autres voies. `--verbose` écrit une ligne par
requête (code, durée, chemin) et le bilan nomme la requête la plus lente,
les variantes de langue, les paquets du client web et les nouveaux essais.
`--connect-to HOTE[:PORT]`, avec `--url` seulement, ouvre les connexions
à cette adresse, Host, SNI et certificat gardant le nom de l'URL, comme
dans `health_check.py`. Avec `--login` et
`--api-key-file` : `common.login` par `/jsonrpc` avec la clé d'API (Odoo
n'accepte une clé que hors d'une connexion interactive), puis
`execute_kw` d'une liste fermée de méthodes de lecture, chacune une fois
par voie, à la fois : `res.users.context_get`, `ir.ui.menu.load_menus` et, pour chaque modèle de
`--models` (`res.partner`), `get_views` (16+) ou `load_views` (15 et avant).
Le fichier de la clé est lu sans suivre de lien ; un fichier lisible par
d'autres comptes reçoit un avertissement. La clé ne part qu'en https, ou
en http vers la boucle locale (`--local`, l'adresse du mode par défaut) :
`--login` avec une URL `http://` sur un autre hôte est refusé (code 2). La
cible est `--url`, `--local` (unité détectée) ou l'adresse du mode par
défaut. Un `<loc>` du sitemap qui n'est ni une URL absolue ni un chemin
commençant par `/` est ignoré : seul son chemin part, vers la cible.

**Profil** (`--deep` seulement). Le groupe `warmup` d'un profil de
production (`private/production/<unité>.json`, ou `--profile FICHIER`)
donne les valeurs par défaut de `--timeout`, `--max-pages`, `--repeat`,
`--login`, `--api-key-file` (chemin absolu ; une référence KeePass
`{"kdbx": …}` n'est jamais lue par l'outil), `--models` (virgules, comme
sur la ligne de commande), `--strict`, `--page` (une liste) et
`--verbose` ; la base vient de `instance.db`. `--workers` (lu dans
l'unité) et `--connect-to` (il va avec `--url`, demandée à chaque fois)
n'en viennent jamais.
Le profil de l'unité n'est lu qu'avec `--local` : celle que nomme
`--service`, ou l'unité détectée, devinée une seule fois pour le profil
et pour la cible. Avec un `--profile` explicite et `--local`, l'unité est
le `service` du profil ; `--url` et l'adresse du mode par défaut ne lisent
aucun profil d'unité. `--login` et `--api-key-file` vont ensemble : l'un
sans l'autre est écarté, comme `--login` quand la clé d'API est une
référence KeePass. La cible (`--url`, `--local`), `--service` et les options
du mode par défaut (`-c`, `--log`, `--quiet`, arguments d'Odoo) ne
viennent jamais d'un profil. La ligne de commande gagne toujours,
`--profile-unset repeat` retire une valeur, `--no-profile` ignore le
fichier. Une ligne `🔧 profile: <chemin> (<n>)` vient d'abord, puis
chaque valeur retenue, marquée « (profil) », et un `[ATTN]` par valeur
écartée. **Le mode par défaut (celui de `run.sh`) ne lit jamais de
profil** : il reste muet et rend toujours 0, même à côté d'un profil
invalide.

Une requête échoue sur une absence de réponse ou un code ≥ 500, et sur une
erreur JSON-RPC ; un 4xx est compté à part (« non public »). Aucune
requête, la sonde du mode par défaut comprise, ne passe par le proxy de
l'environnement (`http_proxy`).

| Code | Sens |
|------|------|
| 0 | fait, échecs compris |
| 1 | avec `--strict`, au moins un échec |
| 2 | option invalide, fichier de clé illisible, pas de base avec `--login`, profil invalide |
| 130 | interrompu |

### Odoo 12 à 18 (santé, préchauffage)

| Point | Variation |
|-------|-----------|
| `/web/health` | 18 : présent, `db_server_status=1` vérifie PostgreSQL ; 16 et 17 : présent (non vérifié) ; 12 à 15 : absent, SKIP |
| Chemin du bus derrière le proxy | `/websocket` dès 16 (vérifié en 18) ; `/longpolling/poll` jusqu'à 15 ; une version inconnue essaie les deux |
| URL du client web | `/odoo` en 18, `/web` y redirige ; `/web` jusqu'à 17 |
| Chargement des vues par RPC | `get_views` dès 16, `load_views` jusqu'à 15 ; type de vue liste `list` en 18, `tree` avant |
| Clé d'API avec `common.login` | 14+ (hors connexion interactive seulement) ; aucune en 12 et 13 |
| `/robots.txt` | sans website, 18 : `Disallow: /` et des lignes `Allow:`, 404 jusqu'à 17 (non vérifié) ; avec website : une ligne `Sitemap:`, et `Disallow: /` quand l'URL n'est pas le domaine du site (vérifié en 18) |
| Gestionnaire de bases avec `list_db = False` | 18 : 200 avec la page « disabled » (le corps est lu, pas seulement le statut) ; non vérifié de 12 à 17, un 403 est traité aussi |
| En-têtes de cadre de `/web/login` | 18 : `X-Frame-Options: SAMEORIGIN` et `frame-ancestors 'self'` de CSP (vérifié en 18) ; les versions antérieures envoient `X-Frame-Options` (non vérifié) |
| Lien `auth_oauth` sur `/web/login` | `redirect_uri` bâti sur l'URL racine de la requête reçue, `proxy_mode` décidant si les `X-Forwarded-*` comptent (vérifié en 18) |
| Gabarits nginx d'ERPLibre | pas de HSTS de 12 à 15 ; HSTS dans `location /` dès 16 ; aucun ne bloque `/web/database` |
| Options typées d'`odoo.conf` (`odoo_conf_check.py`) | communes de 12 à 18 : `http_port`, `db_port`, `smtp_port`, `workers`, `max_cron_threads`, `limit_memory_soft`/`hard`, `limit_time_*`, `limit_request`, `db_maxconn` ; `longpolling_port` de 12 à 16, ignoré dès 17 ; `gevent_port` dès 16 ; `osv_memory_age_limit` jusqu'à 17 ; `transient_age_limit` dès 14 ; les limites de mémoire `gevent`, `db_replica_port`, `db_maxconn_gevent` et `limit_time_worker_cron` en 18 |
| Dossiers statiques (`erplibre_preload_statics`, `--preload`, requête de contrôle du préchauffage) | 16 à 18 : `Application.statics` est bâti paresseusement par chaque worker, le module le bâtit dans le processus maître (vérifié en 18) ; 12 à 15 : pas de liste paresseuse, le module ne fait rien et `--preload` refuse |