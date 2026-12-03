<!---------------------------->
<!-- multilingual suffix: en, fr -->
<!-- no suffix: en -->
<!---------------------------->

<!-- [en] -->
# The Stream Deck deck program in ERPLibre

The deck program of ERPLibre Home is a repository of its own,
[erplibre_streamdeck](https://github.com/TechnoLibre/erplibre_streamdeck):
the `erplibre_streamdeck` package and its plugins, the classic controller
`erplibre_controller.py`, the deck lock `deck_lock.py`, the speech-to-text
translator, `requirements.txt` and its tests. It runs without ERPLibre; its
`README.md` says how. This page covers what ERPLibre adds: where the deck
program lives in a checkout, how it arrives and follows new commits, what
ERPLibre runs of it, and how to change it. `CONTRACT.md`, at the root of
the deck repository, states what each side relies on.

## In a checkout

The deck program is a Google Repo project at `script/stream_deck/deck/`,
which ERPLibre's git ignores.
`manifest/git_manifest_erplibre_streamdeck_deck.xml` points at its `main`
branch: a checkout gets the latest deck program at each update.
`script/stream_deck/deck_contract` holds the contract version ERPLibre is
written against, and `test/test_streamdeck_deck_repo.py` fails when the
MAJOR of the checkout's `CONTRACT.md` differs or its MINOR is lower: such
a checkout lacks something ERPLibre uses. ERPLibre's tests that read the
checkout go through `test/streamdeck_deck.py`, and are skipped, naming the
install command, when it is missing.

Google Repo brings it two ways:

- **The manifest update.** `conf/git_manifest_streamdeck.csv` names the
  manifest, in the group `streamdeck`, apart from the extension's
  `erplibre_home`: the base of ERPLibre Home installs without the deck.
  `git_merge_repo_manifest.py` adds it when `script/stream_deck/deck`
  exists, or with `--with_streamdeck`; an Odoo server never gets it. Every
  `script/manifest/update_manifest_*.sh` then syncs it to `main`.
- **The installer**, at the Stream Deck level:

<!-- [fr] -->
# Le programme du deck Stream Deck dans ERPLibre

Le programme du deck d'ERPLibre Home forme un dépôt à part,
[erplibre_streamdeck](https://github.com/TechnoLibre/erplibre_streamdeck) :
le paquet `erplibre_streamdeck` et ses plugins, le contrôleur classique
`erplibre_controller.py`, le verrou du deck `deck_lock.py`, le traducteur
parole-texte, `requirements.txt` et ses tests. Il tourne sans ERPLibre ;
son `README.md` dit comment. Cette page couvre ce qu'ERPLibre ajoute : où
vit le programme du deck dans un checkout, comment il arrive et suit les
nouveaux commits, ce qu'ERPLibre en lance, et comment le modifier.
`CONTRACT.md`, à la racine du dépôt du deck, dit ce que chaque côté attend
de l'autre.

## Dans un checkout

Le programme du deck est un projet Google Repo dans
`script/stream_deck/deck/`, que le git d'ERPLibre ignore.
`manifest/git_manifest_erplibre_streamdeck_deck.xml` pointe sur sa branche
`main` : un checkout reçoit le dernier programme du deck à chaque mise à
jour. `script/stream_deck/deck_contract` porte la version du contrat pour
laquelle ERPLibre est écrit, et `test/test_streamdeck_deck_repo.py` échoue
quand la version MAJEURE du `CONTRACT.md` du checkout diffère ou que sa
MINEURE est plus basse : un tel checkout n'a pas tout ce dont ERPLibre se
sert. Les tests d'ERPLibre qui lisent le checkout passent par
`test/streamdeck_deck.py`, et sont sautés, en nommant la commande
d'installation, quand il manque.

Google Repo l'amène de deux façons :

- **La mise à jour des manifestes.** `conf/git_manifest_streamdeck.csv`
  nomme le manifeste, dans le groupe `streamdeck`, à part du groupe
  `erplibre_home` de l'extension : la base d'ERPLibre Home s'installe sans
  le deck. `git_merge_repo_manifest.py` l'ajoute quand
  `script/stream_deck/deck` existe, ou avec `--with_streamdeck` ; un
  serveur Odoo ne le reçoit jamais. Chaque
  `script/manifest/update_manifest_*.sh` le synchronise alors sur `main`.
- **L'installateur**, au niveau Stream Deck :

<!-- [end] -->
<!-- [common] -->
```
make erplibre_home_streamdeck_install
```

<!-- [end] -->
<!-- [en] -->
  As for the extension (see
  [the extension in ERPLibre](erplibre_home_gnome_extension.md)), it
  takes `repo` from `.venv.erplibre`, so
  `./script/install/install_erplibre.sh` comes first, adds the deck's
  project to `.repo/local_manifests/erplibre_manifest.xml`, removing
  nothing from that file, and runs `repo sync` on that path alone at each
  run, then installs its `requirements.txt` in `.venv.streamdeck`. A base
  install run afterwards keeps the deck in the local manifest. A directory
  there that is not a repo checkout, a plain git clone or a copy, is moved
  aside whole to `script/stream_deck/deck.avant-repo-<date>/`, named in
  the summary, and put back when the sync fails: the directory the service
  runs from is never left missing or empty. On a repo checkout, a failed
  sync leaves the deck program as it is, and the summary says "NOT
  updated". `--uninstall` removes neither the checkout, nor `.repo`, nor
  the local manifest.

## What ERPLibre runs of it

`DECK_PROGRAM` of `streamdeck.conf` picks what the service
`erplibre-home-streamdeck.service` runs, through
`script/install/erplibre_home_deck.sh`: `tiler`, the package
`script/stream_deck/deck/erplibre_streamdeck`, or `controller`,
`script/stream_deck/deck/erplibre_controller.py`, both under
`.venv.streamdeck`. Without the checkout, the service's start check and the
entry point stop on one line naming `make erplibre_home_streamdeck_install`.
The make targets `streamdeck_erplibre`, `streamdeck`, `streamdeck_tiler`,
`streamdeck_translator_*`, `streamdeck_tiler_unittest` (the deck's whole
suite) and `streamdeck_translator_unittest` run a file of the checkout and
stop the same way. TODO › ERPLibre Home reads the deck lock through the
checkout's `deck_lock.py`, lists the plugins of
`erplibre_streamdeck/plugins/`, and says "Deck program: not installed"
without it. The hand-over from the service to a game,
`script/install/erplibre_home_streamdeck_handover.sh`, runs
`python3 -I script/stream_deck/deck/deck_lock.py game <command>`, the
command line of contract 1.1; on a checkout whose contract has another
MAJOR or a lower MINOR than `deck_contract`, it exits 5 before stopping
anything, naming both versions. The GNOME extension looks for the deck
program in `script/stream_deck/deck/` first (its contract 1.5).

## What the deck runs of ERPLibre

Contract 1.2 adds two files of the checkout that the deck program uses.

`script/todo/erplibre_home_doctor.py` is the catalogue of known problems of
ERPLibre Home, with their probes and repairs, shared with TODO › ERPLibre
Home › Diagnosis. Its problem and repair ids are stable: the deck keeps them
in its alert history. The deck runs it with `.venv.erplibre/bin/python`,
from the root of the checkout:

```
.venv.erplibre/bin/python script/todo/erplibre_home_doctor.py
.venv.erplibre/bin/python script/todo/erplibre_home_doctor.py --json
.venv.erplibre/bin/python script/todo/erplibre_home_doctor.py --repair-command <repair_id>
.venv.erplibre/bin/python script/todo/erplibre_home_doctor.py --run-repair <repair_id>
```

Without option, it prints each open problem and its repairs, as TODO does.
`--json` prints the whole catalogue, each problem with `probe_ok` true,
false, or null when it is not probed or only the deck sees it, and its
repairs with their `kind`. `--repair-command` prints the exact command of a
repair of kind `terminal`; `--run-repair` shows it, asks for confirmation,
then runs it with bash from the root, in the terminal the deck opened: a
sudo password is typed there and nowhere else. Both refuse, with exit code
2, an id that is not a `terminal` repair of the catalogue; nothing goes
through pkexec.

`script/todo/system_resources.py` reads the workstation's metrics (CPU,
memory, disks, network, IO, temperatures, graphics card) from `/proc` and
`/sys`, standard library only. The deck's Resources page imports it from
the checkout, and `todo_telemetry` uses it for TODO. Each metric carries its
value and the bounds of its gauge; `fraction()` and `level()` give the
filled share and the colour, green below 60 %, orange below 85 %, red
beyond, unless the metric carries its own `warn` / `crit` thresholds; a
temperature is measured against its critical limit, kept even once the
value has passed it. The FD gauge is the highest share of open file
descriptors against the soft limit among the processes of the current
account, the only ones readable without sudo, read at most every 10
seconds; it turns red from 80 %. Only then does its key take a press,
marked by a white corner like every gauge that opens something: it opens
`todo.py fd-limit <pid>`, TODO's Limit of a process for that process, in
a terminal, by the tooling venv's python. Run by hand under 80 %,
`fd-limit` says there is nothing to change and asks before going on. The two reads that run a command,
`nvidia_metrics()` (nvidia-smi) and `internet_metric()` (nmcli), are meant
for a slow thread of their own.

A card that publishes no VRAM, Intel integrated graphics (i915, xe), gets a
GPU MEM gauge: the memory of the DRM clients of the readable processes, from
`/proc/<pid>/fdinfo`, against the workstation's RAM, re-read at most every 5
seconds. A client held by several descriptors or processes counts once.

The keys of the kinds in `DETAIL_KINDS` (CPU, RAM, temperatures, swap,
graphics card, GPU memory, disks) open a detail page, one gauge per line,
from `Details.read()`: every detected temperature, hottest first; each swap
and each zram device (data stored against its size, plus compressed size,
RAM taken and algorithm), a zram used as swap shown once; every mounted
filesystem; the 24 processes of all accounts taking the most CPU or memory,
the sort switching between the two (CPU per process is the time used since
the previous read, 100 % being one full core, so the first read shows N/A);
the processes using the graphics card with their memory, plus those
nvidia-smi lists when it is present, read through a job. These reads use
`/proc` and `/sys` only. A line press does nothing.

The POWER key shows the power-profiles-daemon profile, ECO, BAL or PERF,
read by `power_profile_metric()` (`powerprofilesctl list`) in the slow
thread; its press opens one key per profile, and a press on one runs
`set_power_profile()` (`powerprofilesctl set`, allowed by polkit for the
active session, without sudo) as a job.

## Changing the deck program

A commit pushed to `main` of erplibre_streamdeck reaches every checkout at
its next update. Run the deck's tests first, in its directory:

<!-- [fr] -->
  Comme pour l'extension (voir
  [l'extension dans ERPLibre](erplibre_home_gnome_extension.fr.md)), il
  prend `repo` dans `.venv.erplibre` : `./script/install/install_erplibre.sh`
  passe donc d'abord. Il ajoute le projet du deck à
  `.repo/local_manifests/erplibre_manifest.xml`, sans rien retirer de ce
  fichier, et lance `repo sync` sur ce seul chemin à chaque exécution,
  puis installe son `requirements.txt` dans `.venv.streamdeck`. Une
  installation de la base lancée ensuite garde le deck dans le manifeste
  local. Un répertoire qui n'est pas un checkout repo, un clone git ou une
  copie, est mis de côté entier dans
  `script/stream_deck/deck.avant-repo-<date>/`, nommé dans le bilan, et
  remis en place quand le sync échoue : le répertoire d'où le service
  lance le programme n'est jamais laissé absent ni vide. Sur un checkout
  repo, un sync en échec laisse le programme du deck tel quel, et le bilan
  dit « NOT updated ». `--uninstall` ne retire ni le checkout, ni `.repo`,
  ni le manifeste local.

## Ce qu'ERPLibre en lance

`DECK_PROGRAM` de `streamdeck.conf` choisit ce que lance le service
`erplibre-home-streamdeck.service`, par
`script/install/erplibre_home_deck.sh` : `tiler`, le paquet
`script/stream_deck/deck/erplibre_streamdeck`, ou `controller`,
`script/stream_deck/deck/erplibre_controller.py`, tous deux sous
`.venv.streamdeck`. Sans le checkout, la vérification de démarrage du
service et le point d'entrée s'arrêtent sur une ligne qui nomme
`make erplibre_home_streamdeck_install`. Les cibles make
`streamdeck_erplibre`, `streamdeck`, `streamdeck_tiler`,
`streamdeck_translator_*`, `streamdeck_tiler_unittest` (toute la suite du
deck) et `streamdeck_translator_unittest` lancent un fichier du checkout et
s'arrêtent de même. TODO › ERPLibre Home lit le verrou du deck par le
`deck_lock.py` du checkout, liste les plugins de
`erplibre_streamdeck/plugins/`, et dit « Programme du deck : pas installé »
sans lui. La passation du service à un jeu,
`script/install/erplibre_home_streamdeck_handover.sh`, lance
`python3 -I script/stream_deck/deck/deck_lock.py game <commande>`, la ligne
de commande du contrat 1.1 ; sur un checkout dont le contrat a une autre
MAJEURE ou une MINEURE plus basse que `deck_contract`, elle sort en 5 avant
d'arrêter quoi que ce soit, en nommant les deux versions. L'extension GNOME
cherche le programme du deck d'abord dans `script/stream_deck/deck/` (son
contrat 1.5).

## Ce que le deck lance d'ERPLibre

Le contrat 1.2 ajoute deux fichiers du checkout dont se sert le programme
du deck.

`script/todo/erplibre_home_doctor.py` est le catalogue des problèmes connus
d'ERPLibre Home, avec leurs sondes et leurs réparations, partagé avec TODO ›
ERPLibre Home › Diagnostic. Ses identifiants de problèmes et de réparations
sont stables : le deck les garde dans son historique d'alertes. Le deck le
lance avec `.venv.erplibre/bin/python`, depuis la racine du checkout :

```
.venv.erplibre/bin/python script/todo/erplibre_home_doctor.py
.venv.erplibre/bin/python script/todo/erplibre_home_doctor.py --json
.venv.erplibre/bin/python script/todo/erplibre_home_doctor.py --repair-command <repair_id>
.venv.erplibre/bin/python script/todo/erplibre_home_doctor.py --run-repair <repair_id>
```

Sans option, il affiche chaque problème ouvert et ses réparations, comme
TODO. `--json` rend tout le catalogue, chaque problème avec `probe_ok` vrai,
faux, ou null quand il n'est pas sondé ou que seul le deck le voit, et ses
réparations avec leur `kind`. `--repair-command` affiche la commande exacte
d'une réparation de kind `terminal` ; `--run-repair` la montre, demande
confirmation, puis la lance par bash depuis la racine, dans le terminal que
le deck a ouvert : un mot de passe sudo se tape là, et nulle part ailleurs.
Les deux refusent, avec le code de sortie 2, un identifiant qui n'est pas
celui d'une réparation `terminal` du catalogue ; rien ne passe par pkexec.

`script/todo/system_resources.py` lit les mesures du poste (processeur,
mémoire, disques, réseau, E/S, températures, carte graphique) dans `/proc`
et `/sys`, bibliothèque standard seulement. La page Resources du deck
l'importe depuis le checkout, et `todo_telemetry` s'en sert pour TODO.
Chaque mesure porte sa valeur et les bornes de sa jauge ; `fraction()` et
`level()` donnent la part remplie et la couleur, vert sous 60 %, orange
sous 85 %, rouge au-delà, sauf si la mesure porte ses propres seuils
`warn` / `crit` ; une température se mesure à sa limite critique, gardée
même quand la valeur l'a dépassée. La jauge FD est la plus haute part de
descripteurs de fichiers ouverts sur la limite soft parmi les processus du
compte courant, les seuls lisibles sans sudo, relue au plus toutes les 10
secondes ; elle passe au rouge dès 80 %. Alors seulement sa touche prend
un appui, marquée d'un coin blanc comme toute jauge qui ouvre quelque
chose : elle ouvre `todo.py fd-limit <pid>`, la Limite d'un processus de
TODO pour ce processus, dans un terminal, par le python du venv
d'outillage. Lancé à la main sous 80 %, `fd-limit` dit qu'il n'y a rien à
changer et demande avant de continuer. Les deux lectures qui lancent une
commande, `nvidia_metrics()` (nvidia-smi) et `internet_metric()` (nmcli),
sont faites pour un fil lent, à part.

Une carte qui ne publie pas de VRAM, le graphique intégré d'Intel (i915,
xe), reçoit une jauge GPU MEM : la mémoire des clients DRM des processus
lisibles, d'après `/proc/<pid>/fdinfo`, sur la RAM du poste, relue au plus
toutes les 5 secondes. Un client tenu par plusieurs descripteurs ou
processus compte une fois.

Les touches des familles de `DETAIL_KINDS` (processeur, RAM, températures,
swap, carte graphique, mémoire graphique, disques) ouvrent une page de
détail, une jauge par ligne, d'après `Details.read()` : toutes les
températures détectées, la plus chaude d'abord ; chaque swap et chaque zram
(données stockées sur sa taille, avec la taille compressée, la RAM prise et
l'algorithme), un zram servant de swap montré une fois ; chaque système de
fichiers monté ; les 24 processus de tous les comptes qui prennent le plus
de processeur ou de mémoire, le tri passant de l'un à l'autre (le
processeur d'un processus est le temps consommé depuis la lecture
précédente, 100 % valant un cœur plein, si bien que la première lecture
montre N/A) ; les processus qui utilisent la carte graphique avec leur
mémoire, plus ceux que liste nvidia-smi quand il est présent, lus par une
tâche. Ces lectures n'utilisent que `/proc` et `/sys`. Un appui sur une
ligne ne fait rien.

La touche POWER montre le profil de power-profiles-daemon, ECO, BAL ou
PERF, lu par `power_profile_metric()` (`powerprofilesctl list`) dans le fil
lent ; son appui ouvre une touche par profil, et l'appui sur l'un lance
`set_power_profile()` (`powerprofilesctl set`, permis par polkit à la
session active, sans sudo) comme tâche.

## Modifier le programme du deck

Un commit poussé sur `main` d'erplibre_streamdeck atteint chaque checkout à
sa prochaine mise à jour. Lancer d'abord les tests du deck, dans son
répertoire :

<!-- [end] -->
<!-- [common] -->
```
cd script/stream_deck/deck
../../../.venv.streamdeck/bin/python -m unittest discover -s tests
git push TechnoLibre HEAD:main
```

<!-- [end] -->
<!-- [en] -->
`make streamdeck_tiler_unittest`, from the ERPLibre root, runs the same
suite. A change the other side can see bumps the contract version in
`CONTRACT.md`, as `CONTRACT.md` says. A MINOR bump needs nothing else;
record it in ERPLibre's `deck_contract` once ERPLibre relies on what it
adds, since a clone below it then fails ERPLibre's tests. A MAJOR bump
breaks the checkouts until ERPLibre follows: push the ERPLibre side, with
`deck_contract` set to the new version, together with it.

`script/stream_deck/deck/` is a Google Repo project of erplibre_streamdeck:
its `.git` links into `.repo/`, and its remote is named after the
manifest's, `TechnoLibre`, over https. Work on a branch that
`repo start <branch> script/stream_deck/deck` starts, commit, and push it
(`git push TechnoLibre <branch>`; for SSH, set
`url.git@github.com:.pushInsteadOf https://github.com/` in git's config).
Each installer run and each manifest update syncs it by repo's own rules:
a branch started by `repo start` keeps its commits, rebased on the new
`main`; a detached HEAD moves to `main`, leaving the commits made on it
(`git reflog` still finds them); a sync repo refuses, uncommitted changes
in the way or a rebase conflict, leaves the checkout as it is, and the
installer says "NOT updated". A running deck program keeps the code it
loaded: restart the service
(`systemctl --user restart erplibre-home-streamdeck.service`).

<!-- [fr] -->
`make streamdeck_tiler_unittest`, depuis la racine d'ERPLibre, lance la
même suite. Un changement que l'autre côté voit fait monter la version du
contrat dans `CONTRACT.md`, comme le dit `CONTRACT.md`. Une version MINEURE
ne demande rien d'autre ; la reporter dans `deck_contract` d'ERPLibre dès
qu'ERPLibre se sert de ce qu'elle ajoute, puisqu'un clone en dessous fait
alors échouer les tests d'ERPLibre. Une version MAJEURE fait casser les
checkouts tant qu'ERPLibre ne suit pas : pousser le côté ERPLibre, avec
`deck_contract` à la nouvelle version, en même temps.

`script/stream_deck/deck/` est un projet Google Repo d'erplibre_streamdeck :
son `.git` est un lien vers `.repo/`, et son remote porte le nom de celui
du manifeste, `TechnoLibre`, en https. Travailler sur une branche que lance
`repo start <branche> script/stream_deck/deck`, commiter, et la pousser
(`git push TechnoLibre <branche>` ; pour SSH, régler
`url.git@github.com:.pushInsteadOf https://github.com/` dans la config de
git). Chaque exécution de l'installateur et chaque mise à jour des
manifestes le synchronise selon les règles de repo : une branche lancée par
`repo start` garde ses commits, rebasés sur le nouveau `main` ; un HEAD
détaché passe sur `main` et laisse les commits faits dessus (`git reflog`
les retrouve) ; un sync que repo refuse, des modifications non commitées en
travers ou un conflit de rebase, laisse le checkout tel quel, et
l'installateur dit « NOT updated ». Un programme du deck en marche garde le
code qu'il a chargé : relancer le service
(`systemctl --user restart erplibre-home-streamdeck.service`).

<!-- [end] -->
