
# long_test — des tests qui créent de vraies machines

Ce ne sont pas des tests unitaires. Ils créent des machines virtuelles, y
installent des systèmes, et durent des heures. Ils vivent ici et **non** dans
`test/`, que le lanceur unitaire balaie : `./script/test/run_unit_test.sh`
doit rester lançable en quelques secondes, sur n'importe quelle machine, y
compris sans virtualisation.

Ils se lancent depuis le menu — `TODO › Execute › Test › Tests longs` — ou
directement.

Pour le cache de téléchargement, ERPLibre Home et l'infrastructure
d'appel, la question du menu sur les systèmes ou les courses finit par une
entrée qui ouvre un écran de sélection : tout coché, le plan ou la vraie
course, `--garder` dès qu'un seul élément est coché pour une vraie course,
`--extras` pour ERPLibre Home quand son système est coché et, pour
l'infrastructure d'appel, combien de courses à la fois avec le total estimé
récrit à chaque changement. Il passe un sous-ensemble en une seule liste
(`--only`, `--distro` ou `--courses`) ; Échap revient à la question, et sans
Textual ou sans terminal le menu le dit et repose la question.

Les VM reçoivent `~/.ssh/id_ed25519.pub`, sinon `~/.ssh/id_rsa.pub`. Sur un
hôte qui n'a ni l'une ni l'autre, la première course réelle crée une clé qui
leur est propre, `~/.erplibre/longtest/ssh/id_ed25519`, sans phrase de passe,
dans un dossier 0700, puis la réutilise : elle n'ouvre que les VM jetables et
ne touche pas l'identité ssh de l'utilisateur. Un `--dry-run` nomme cette clé
et ne la crée jamais.

## deep_proxmox.py — jusqu'à quel étage un Proxmox dans un Proxmox tient-il ?

La profondeur d'imbrication praticable ne se déduit pas, elle se mesure — et
une mesure n'est pas une mesure.

Un examen à la main d'UNE VM du quatrième étage a trouvé un invité **36 fois
plus lent que le temps réel** (583 secondes d'horloge pour 16 secondes de
temps invité, chaque ligne d'ACPI prenant une seconde), puis un noyau gelé :
même RIP à trois relevés deux minutes d'écart, et **pas un octet écrit** sur
le disque.

Lancer ce script a **réfuté la conclusion qu'on en avait tirée**. Sa propre VM
du quatrième étage — 2 vCPU là où celle de la main en avait 12 — a démarré,
s'est installée, et a écrit des gigaoctets. Ce qui ressemblait à un plafond
d'imbrication était un plafond de *parallélisme* sous imbrication. C'est
précisément ce que l'algorithme borne, et c'est ainsi qu'il a cessé d'être une
supposition.

D'où le script : un chiffre obtenu une fois, sur une machine, dans une chaîne,
est une anecdote.

```
./long_test/deep_proxmox.py                        # trois étages, ~30 minutes
./long_test/deep_proxmox.py --dry-run              # le plan, rien de créé
./long_test/deep_proxmox.py --depth 5              # en demander plus, sciemment
./long_test/deep_proxmox.py --detruire             # défaire
```

### Quelle profondeur vaut la peine d'être demandée

La profondeur est le seul réglage, et **trois** est le défaut parce que trois
marche. Mesuré sur une machine à 28 cœurs, une descente complète par ligne :

| étage | amorçage (ssh) | installation | total |
|------:|---------------:|-------------:|------:|
| 1 | 0 s | 200 s | 280 s |
| 2 | 37 s | 344 s | 495 s |
| 3 | 93 s | 777 s | 1 064 s |
| 4 | **15 608 s** | **26 306 s** | n'a pas abouti |

Trois étages coûtent une demi-heure. Le **quatrième** a coûté 4 h 20
d'amorçage et 7 h 18 d'installation sur la même machine — tout y est 15 à 30
fois plus lent, pas une seule étape. Et cela tombe précisément là où les
fabricants s'arrêtent : le quatrième étage est le *troisième* hyperviseur
imbriqué, et AMD en documente deux.

Un invité plus large aggrave brutalement : au quatrième étage, un vCPU de plus
a multiplié l'amorçage par 9,4 (1 664 s à deux vCPU, 15 608 s à trois), et à
huit vCPU l'invité a lu 32 Mio en 106 minutes, pointeur d'instruction
immobile. Aux étages 2 et 3, ce même vCPU ne coûte rien.

Donc : trois par défaut, cinq pour savoir, dix seulement pour voir le mur.

La descente est **uniforme**. Chaque étage, le premier compris, passe par les
mêmes six étapes : créer, attendre le ssh, installer Proxmox, redémarrer et
vérifier le noyau, remettre pmxcfs debout, contrôler le stockage. Seule la
création diffère — libvirt en local, `qm` ensuite.

Il envoie **notre** `install_proxmox.sh` par scp au lieu de laisser la VM
cloner le dépôt : c'est notre code qu'on veut éprouver, et le dépôt distant
est souvent en retard sur le checkout — un correctif absent du distant a fait
« revenir » le même défaut sur trois VM de suite.

### L'algorithme de ressources — dimensionné depuis le bas

La première version cédait à l'enfant ce que le parent pouvait céder, et une
descente réelle a montré ce que cela coûte. L'étage 4 se retrouvait avec 44 Go
de mémoire et 2 vCPU **sur un hôte qui en avait 2** — cent pour cent de
surengagement, à chaque étage, avec l'hyperviseur lui-même à servir par-dessus.
Son installation dépassait deux heures et demie contre treize minutes pour
l'étage 3, et l'extrapolation de ce rapport donnait cinq ANS pour le dixième.

Le sens est donc inversé pour la **mémoire et le disque**. Le plus profond
reçoit ce qu'un Proxmox de test demande vraiment — 4 Go de mémoire, 25 Go de
disque — et chaque parent au-dessus ajoute son propre surcoût, rien d'autre :
2 Gio et 10 Go. Une descente à dix étages demande ainsi 22 Go et 115 Go à son
premier étage, là où la cession de haut en bas voulait 50 Go de mémoire pour la
même profondeur. Le processeur, lui, suit une autre règle — voir plus bas.

Trois budgets peuvent borner la profondeur, et `script/proxmox/nesting.py`
nomme celui qui a manqué :

* **la mémoire** — chaque étage doit faire tourner ses propres démons
  (`pve-cluster`, `pvestatd`, `pvedaemon`, `pveproxy`) *et* héberger son
  enfant ;
* **le disque** — le disque de l'enfant vit *dans* celui du parent, qui doit
  aussi contenir son propre système ;
* **le processeur** — il ne croît *pas* avec la profondeur. Tout étage
  imbriqué garde une largeur fixe et étroite ; seul le premier compte sur les
  cœurs physiques. Ou la machine peut porter ce premier étage, ou elle ne peut
  rien.

Cette troisième règle est mesurée, et il a fallu deux descentes pour la poser
juste. Un invité imbriqué au **quatrième** étage gèle en tout début de
démarrage dès qu'il est large : douze vCPU la première fois, huit la seconde —
même pointeur d'instruction à trois relevés espacés de cinq minutes, 32 Mio lus
et plus un octet pendant 106 minutes. Deux vCPU démarrent.

Le premier gel avait été imputé au **surengagement** : cette VM à douze vCPU
tournait sur un hôte qui en avait deux. La seconde mesure l'a réfuté — huit
vCPU sur un parent qui en avait **neuf**, charge 1,47, aucun surengagement, et
le même gel. C'est le nombre de vCPU de l'invité imbriqué, et non son rapport à
celui de son hôte.

Au troisième étage, 9 vCPU démarrent en 117 s. Le seuil est entre le troisième
et le quatrième étage : aucun étage imbriqué n'est donc rendu large. Une version
précédente de cet algorithme donnait un vCPU de plus à chaque parent, ce qui
rendait l'étage 4 large de huit — exactement le cas gelé. La règle rendait large
ce qui doit rester étroit.

D'où trois largeurs fixes : `VCPU_METAL` pour l'étage 1 (sur le métal, aucun
risque de gel — onze vCPU y ont démarré en 42 s), `VCPU_IMBRIQUE` pour le plus
profond, et `VCPU_INTERMEDIAIRE` entre les deux, juste assez large pour héberger
son enfant sans être aussi étroit que lui. Ce nombre du milieu est une
**hypothèse** : deux démarre au quatrième étage, huit gèle, et rien n'est mesuré
entre les deux. C'est la descente qui tranche.

La mémoire n'est pas le levier. Sur cette même VM examinée à la main, la faire
passer de 9 Go à 2 Go n'a rien déplacé : elle s'arrêtait après avoir lu les
mêmes 32 Mio, c'est-à-dire simplement la taille des fichiers d'amorçage.

Le plan est affiché **avant** que quoi que ce soit ne soit créé, et le script
ne promet jamais une profondeur qu'il sait irréalisable — mieux vaut annoncer
six étages et en réussir six que d'en promettre dix et mourir au septième sans
savoir pourquoi.

## deep_qemu.py — jusqu'à quel étage une QEMU dans une QEMU tient-elle ?

La même descente, une autre pile — et c'est le couple qui compte. Le
ralentissement du quatrième étage vient du **processeur** : de ce que coûte une
sortie de VM sous pagination imbriquée. Le *coût* par étage, lui, vient de ce
qu'on installe. Un nœud Proxmox pose un noyau, corosync, ceph et une interface
web ; un hôte libvirt pose `libvirtd` et `qemu-kvm`. Mesurées ensemble, les
deux séparent ce qui tient au matériel de ce qui tient à la pile — deux choses
que la seule mesure Proxmox confond.

### Ce que ce test doit prouver avant de mesurer quoi que ce soit

`deploy_qemu.py` ne passe jamais `--cpu host-passthrough`, et quand
`/dev/kvm` manque il n'échoue **pas** : il pose `--virt-type qemu`, avertit sur
une ligne, et crée une VM entièrement **émulée**. Sept minutes et demie de
démarrage, et aucun code de retour ne le dit.

Sans garde, ce script mesurerait de la TCG empilée en croyant mesurer de
l'imbrication — et rendrait un chiffre plus flatteur qui ne veut rien dire.
Chaque étage doit donc prouver, et non supposer :

* `/dev/kvm` est lisible ;
* `/sys/module/kvm_amd|kvm_intel/parameters/nested` vaut `Y` ;
* le domaine de l'enfant est `<domain type='kvm'>`, vérifié juste après sa
  création.

**Ce qui n'a pas été lu vaut NON.** Un fichier `/sys/module` absent, c'est un
module non chargé, pas un problème de permission. Un étage qui échoue à cela
arrête la descente au lieu de la prolonger dans le vide.

## qemu_cache.py — le cache de téléchargement sert-il vraiment la seconde VM ?

Deux machines sœurs, la même distribution, les mêmes paquets. La première
remplit le cache, la seconde doit être servie par lui.

**« Zéro octet d'amont » est la manchette, pas le critère.** Arch est une
publication continue : entre les deux déploiements, un miroir peut publier une
version neuve, que la seconde VM tire légitimement — le cache ne sert jamais
un index tant que l'amont répond, donc elle la voit. Un critère fondé sur le
seul volume déclarerait le cache en panne alors qu'il fonctionne.

Le critère est donc : **aucune URL demandée par les DEUX VM n'est retirée de
l'amont une seconde fois.** Ce que la seconde découvre seule est compté,
montré, et n'échoue pas.

« --hors-ligne » ajoute la contre-épreuve, qui fait la valeur de ces heures :
elle coupe l'amont du SEUL service du cache — par son compte système, non par
une règle générale qui emporterait la session ssh depuis laquelle le test se
lance — et déploie une troisième VM, qui doit se bâtir sur l'index stocké.

```
./long_test/qemu_cache.py                 # deux VM
./long_test/qemu_cache.py --dry-run       # le plan, rien de créé
./long_test/qemu_cache.py --hors-ligne    # + la troisième VM, amont coupé
./long_test/qemu_cache.py --detruire      # défaire
```

Le menu des tests longs demande d'abord le système : Entrée lance chaque
système que le test mesure avec `--distro tous`, une campagne après
l'autre, et un numéro lance celui-là avec `--distro <système>`.

Il exige le cache installé et actif — « TODO › Déploiement › Cache QEMU » — et
refuse de rien créer avant d'avoir dit lequel des préalables manque. Parmi
eux : les règles doivent viser le sous-réseau que libvirt sert vraiment, qui
n'est pas toujours 192.168.122.0/24.

Ce qui gouverne la durée est le téléchargement de la PREMIÈRE VM, le reste
n'étant que démarrage et installation : quelques minutes sur une machine à
KVM imbriqué et miroir proche, bien davantage sur une liaison lente. La
seconde VM ne télécharge rien — c'est précisément ce qu'on mesure.

Une limite que la contre-épreuve met au jour : amont coupé, les SIGNATURES
des bases de dépôt manquent au cache, le miroir y répondant 404, et le cache
rend donc son 504 nommé. pacman les traite comme optionnelles et poursuit.
Une distribution qui les exigerait s'arrêterait là.
## install_nixos.py — ERPLibre s'installe-t-il sur NixOS ?

Pas une profondeur : une machine, une question binaire. Les deux autres
mesurent jusqu'où l'imbrication tient ; celui-ci demande si le chemin que le
menu emprunte aboutit sur un système **déclaratif**, où rien ne s'installe
commande par commande.

Il envoie la commande distante du menu, `_qemu_erplibre_remote_cmd`, prise
telle quelle. Un test qui installerait par ses propres soins prouverait *son*
chemin, pas celui du produit — et c'est justement là que se cachaient les
pannes : un amorçage sans branche nix, un Makefile qui présumait `/bin/bash`,
des chemins de compilation lus d'une session plus vieille que le module
qu'elle venait d'appliquer.

Le bloc part en **une** session ssh, comme le déploiement le fait. C'est la
condition qui expose la panne du premier passage : la session est ouverte
avant que `make install_os` n'applique le module, donc avant que `pam_env` ne
pose `CPATH`, et les paquets sans roue amont s'y arrêtaient. Rejouer
l'installation dans une session neuve réussit et donne raison à tort.

Le verdict est l'**état de la machine**, pas un code de retour :
`nixos-rebuild switch` rend 4 sur un système pourtant activé, et chaque bloc
d'outil du menu rend 0 par construction. On contrôle donc ce que fabrique
`envfs` (`/bin/bash`, `/usr/bin/env`, `/usr/bin/python3.x`), le venv, les
quatre modules sans roue qui doivent se compiler — psycopg2, python-ldap,
pycups, mysqlclient —, l'absence des manuels HTML, et Odoo qui répond.

```
./long_test/install_nixos.py                 # crée la VM, installe, juge
./long_test/install_nixos.py --dry-run       # le plan et les commandes
./long_test/install_nixos.py --hote nixos-1  # sur une machine qu'on a déjà
./long_test/install_nixos.py --detruire      # défaire ce qui a été posé
```

`--hote` attend une machine qui porte **déjà** NixOS : le script y installe
ERPLibre, il n'y installe pas le système.

Le clone vient du dépôt **publié**, sur la branche demandée (`master` par
défaut). C'est voulu : le test mesure ce qu'un utilisateur reçoit, pas ce
qu'un checkout local contient. À dire avant de lancer : un correctif encore
sur une branche non fusionnée n'est *pas* dans la VM, et le test échouera sur
ce que ce correctif répare.

## apertus_install.py — Apertus s'installe-t-il vraiment, et répond-il ?

Les tests unitaires vérifient que les étapes sortent dans le bon ordre et que
leurs commandes se parsent. Ils ne lancent rien. Or ce qui casse une
installation n'est pas la syntaxe d'une commande : c'est un gestionnaire de
paquets qui n'a pas le moteur, un service qui ne démarre pas, un dépôt de
quantification déplacé, un gabarit de chat qui laisse fuir ses jetons spéciaux
dans les réponses. Cela se mesure en installant.

Ce script ne crée **aucune machine**. Il installe sur la machine locale, ou
sur n'importe quelle destination ssh donnée par `--hote`. La création de VM a
ses propres tests, et mêler les deux confondrait l'échec d'un hyperviseur avec
celui d'un installateur.

Le modèle par défaut est le **Mini 0,5 B distillé**, le plus petit
téléchargement réel de la famille — le but est d'exercer le chemin, pas
d'éprouver le lien réseau. `--modele 8b-q4` demande le vrai, sciemment.

```
./long_test/apertus_install.py                     # ici, Ollama, Mini 0.5B
./long_test/apertus_install.py --dry-run           # le plan, rien de lancé
./long_test/apertus_install.py --hote <alias-ssh>  # ailleurs
./long_test/apertus_install.py --moteur llamacpp   # un autre moteur
./long_test/apertus_install.py --detruire          # défaire ce que la course a posé
```

Il finit en posant au modèle une question à réponse unique et en lisant ce
qui revient. Deux échecs s'y distinguent : un moteur qui écoute mais ne répond
rien, et un moteur qui répond avec `<|assistant_start|>` encore dans le texte
— le second veut dire que le gabarit de chat n'est pas appliqué, ce qu'aucun
code de retour ne signale. Avec `--hote`, la sonde passe par un tunnel ssh sur
un port local libre, avec `ExitOnForwardFailure=yes` : un moteur qui écoute
sur cette machine ne peut jamais répondre à la place du distant, et un tunnel
qui meurt fait échouer la course au lieu de sonder.

Une exécution interrompue se relance telle quelle : chaque étape porte un test
de complétion, donc ce qui est déjà fait se saute au lieu d'être refait. Chaque
étape a un délai (30 min, une heure pour le moteur, six pour le modèle) ; le
dépasser est l'échec de l'étape. Un Ctrl-C arrête aussi l'étape en cours, que
le rapport note comme commencée.

Une course réelle écrit `~/.erplibre/longtest/apertus-<horodatage>.json` avant
sa première commande, puis après chaque étape : le moteur, son service, son
activation au démarrage et le modèle étaient-ils déjà là, ou la course les
a-t-elle posés. `--detruire` lit tous les rapports pas encore défaits — une
reprise en laisse plusieurs — et les fond en un seul plan : ce qu'il défera, ce
qu'il garde et pourquoi. Il demande `OUI` tapé une fois, puis ne défait que ce
que les courses ont posé — le modèle sous Ollama, le service, l'activation au
démarrage.
Le moteur reste toujours : il peut servir d'autres modèles. Sans rapport, rien
n'est touché.

## install_erplibre_home.py — ERPLibre Home tourne-t-il sur chaque distribution ?

Une VM par version de distribution, l'une après l'autre : Ubuntu 24.04, 25.10
et 26.04, Debian 13, Fedora 44 et 45, AlmaLinux 10, Rocky Linux 10, openSUSE
Leap 16.0, et les deux roulantes, Arch Linux et openSUSE Tumbleweed. Les
systèmes que GNOME 45 à 51 n'atteint pas — Debian 12, les reconstructions
EL9 — et ceux sans chemin de bureau GNOME — NixOS, Proxmox — sont listés
`UNSUPPORTED` et n'ont pas de VM.

Chaque VM reçoit le bureau GNOME par la commande distante du menu, puis le
code de **ce checkout**, envoyé en `git bundle` de `HEAD` : la VM ne joint
jamais GitHub pour lui. Un fichier suivi et modifié fait refuser la course,
puisqu'il ne serait pas dans la VM. Puis `install_erplibre.sh` pose
`.venv.erplibre`, dont l'installateur prend `repo`, sans interaction et avec
`EL_INSTALL_MISE=1` : sans terminal ni compilateur C sur l'image, mise
apporte un Python précompilé (un échec arrête la VM à `erplibre-venv`),
`install_erplibre_home.sh` installe la base d'ERPLibre Home, GDM ouvre la
session de l'utilisateur tout seul, et la VM redémarre.

Le verdict est ce que GNOME Shell répond, pas un code de retour :
`GetExtensionInfo` doit rendre l'état `1` et une `error` vide. Figurer dans
`enabled-extensions` ne suffit pas — une extension qui lève dans `enable()` y
reste listée, en ERREUR. Les `ListPaths` et `ListDevices` de l'extension
doivent répondre aussi. ACTIVE ne prouve pas non plus la barre du haut :
l'extension attrape l'exception du constructeur d'un indicateur et continue,
alors le contrôle `extension-indicators` lit le journal utilisateur : il
exige la ligne `[ERPLibreHome] enabled` qui clôt `enable()`, si bien qu'un
journal non lu échoue aussi, et il échoue sur toute ligne
`[ERPLibreHome] mount <id> failed`.
Toute lecture du journal utilisateur (ce contrôle, `reinstall-indicators`,
`service-condition`, le diagnostic d'échec) retombe sur
`sudo -n journalctl _UID=$(id -u)` quand `journalctl --user` n'imprime rien :
avec un stockage journald volatil (images cloud EL 10), les entrées de
l'utilisateur ne vivent que dans le journal système, que `--user` ne lit pas
hors des groupes `systemd-journal` ou `wheel`. Deux lectures vides échouent
toujours.

C'est la première de cinq étapes, menées dans l'ordre sur la même VM :

1. **base** : les contrôles ci-dessus, puis ni la règle udev ni
   `.venv.streamdeck` n'existent, et une seconde installation de la base ne
   change rien ;
2. **stream-deck** : `--stream-deck --deck-program=tiler --autostart`
   écrit la règle udev, le venv importe ce qu'importent les programmes du
   deck, l'unité du service du deck lance le point d'entrée de ce checkout
   et est activée, `systemctl --user start` la saute faute de deck dans
   une VM (inactive, `Result=exec-condition`, ou `success` selon la version
   de systemd, `ExecMainStartTimestampMonotonic=0`, et la ligne « no Stream
   Deck plugged in » du point d'entrée dans le journal de l'unité écrit
   depuis ce démarrage, si bien qu'un saut antérieur à l'ouverture de
   session ne compte pas ; la lecture est reprise quelques fois, le temps
   que journald écrive), l'extension reste ACTIVE, la détection propre au
   programme du deck, `erplibre_streamdeck.dbus.available()` lancée par
   `.venv.streamdeck` sur le bus de la session, trouve `TileWindow` dans
   l'introspection de l'extension (`deck-detects-extension`), et une
   seconde exécution ne change rien, unité et réglages compris ;
3. **partial-uninstall** : `--uninstall --stream-deck` retire la règle,
   le venv, l'unité, son lien `graphical-session.target.wants` et ses
   réglages, `systemctl --user is-enabled` répond `not-found`, et
   l'extension reste liée, activée et ACTIVE ;
4. **uninstall** : `--uninstall` ne laisse ni lien, ni UUID dans
   `enabled-extensions`, ni règle, ni venv, ni unité, ni réglages.
   L'étape 3 a déjà retiré le service du deck : celle-ci vérifie seulement
   qu'une désinstallation complète le laisse parti ; aucune étape ne lance
   `--uninstall` sur un système qui porte encore l'unité ;
5. **reinstall** : la base de nouveau, puis un redémarrage : l'extension
   revient ACTIVE avec chaque indicateur monté, sans la règle ni le venv.

Une commande d'étape qui échoue, ou le premier contrôle tombé, nomme le
verdict (`FAILED(install-stream-deck)`, `FAILED(reinstall-no-udev)`…) :
chaque nom est unique, il dit donc quelle étape s'est arrêtée.

L'ouverture de session automatique n'appartient qu'à la VM. Ce test écrit
les clés d'autologin du gestionnaire de connexion (`AutomaticLogin` de GDM,
`DISPLAYMANAGER_AUTOLOGIN` d'openSUSE) dans chaque VM qu'il crée ;
`install_erplibre_home.sh` et ce qu'il source ne les écrivent jamais,
puisqu'il tourne sur le poste même de l'utilisateur, où une ouverture
automatique ouvre la session sans mot de passe. Un test unitaire,
`test/test_install_erplibre_home.py::LAutologin`, tient cette règle.

Les VM n'ont pas d'USB. L'étape 2 prouve que la règle udev est écrite et
porte `uaccess` et `0fd9`, pas que `uaccess` donne à l'utilisateur de la
session l'accès à un deck branché : aucun deck, réel ou émulé, n'atteint
les VM de ce test, si bien que cet accès reste non prouvé ici.
`usb_passthrough.py`, plus bas, passe un deck émulé à une VM à lui, sans
l'installation d'ERPLibre Home.

```
./long_test/install_erplibre_home.py                 # toute la matrice
./long_test/install_erplibre_home.py --only ubuntu:24.04,fedora:44
./long_test/install_erplibre_home.py --extras        # --with-extras sur 24.04
./long_test/install_erplibre_home.py --dry-run       # le plan, rien de créé
./long_test/install_erplibre_home.py --garder        # garder les VM
./long_test/install_erplibre_home.py --detruire      # défaire la dernière course
```

Une course réelle n'a pas besoin de `sudo`, à condition que le groupe
`libvirt` soit ACTIF dans la session (`virsh -c qemu:///system list` répond
sans sudo ; après `usermod -aG libvirt`, rouvrir une session) et que les
pools `default` et `iso` soient actifs. Chaque VM est créée par
`deploy_qemu.py`, qui écrit le disque, le seed et le cache d'images par
l'API des volumes de libvirt, et détruite par
`virsh --connect qemu:///system`. Seule une commande qui exige vraiment
root demande sudo, pour elle seule : un paquet ou un service manquant, ou
l'exception nftables d'une VM `--cache-bypass`. Sans la socket, chaque
`virsh` passe par sudo. Une seule VM vit à la fois : quand
une VM survit à son défaire, même après `sudo -v` quand sudo est requis, la
course s'arrête, marque les systèmes restants
`FAILED(previous-vm-still-up)` et rend 1 ; `--detruire` la défait. `--garder` laisse chaque VM tourner, 4 Gio chacune :
l'associer à `--only`. Le menu des tests longs demande d'abord le système :
Entrée les garde tous, un numéro lance celui-là avec `--only`, et seule une
vraie course d'un seul système propose `--garder`.

Le rapport porte une ligne par système, avec la version de GNOME attendue et
celle mesurée : c'est d'après ces lignes que la matrice du script se
corrige. Sur Arch et Tumbleweed, `UNSUPPORTED` veut dire que GNOME a dépassé
51, et c'est le signal attendu pour mettre `metadata.json` à jour. Le
journal de chaque système — sortie de l'installateur, journal utilisateur,
`gnome-extensions info` — est un `.log` dans le sous-dossier de la course.
Il prouve chaque contrôle : une ligne `── contrôle <nom> : réussi` ou
`ÉCHEC` par commande et par contrôle, suivie de chaque commande lancée, et,
sur un échec, de la réponse brute de cette commande.

## usb_passthrough.py — un deck rejoint-il une VM, et en revient-il, sans deck ?

Aucun Stream Deck n'est requis. Un gadget configfs lié à l'UDC de
`dummy_hcd` en tient lieu : `0fd9:0080`, « Stream Deck MK.2 », une série
inventée, une fonction HID de 64 octets. Le noyau de l'hôte l'énumère
comme un deck branché, `usbhid` le prend, et vider le fichier `UDC` du
gadget est l'événement udev d'un câble qu'on tire, avec un nouveau numéro
de périphérique à chaque rebranchement.

Six étapes, chacune avec son verdict, lancent ce que le dépôt lance —
`usb_qemu.py`, `qemu_usb.py`, `deploy_qemu.py`, `erplibre_home_status.py` —
et non une copie de leur logique :

1. **emulated-deck** : modules chargés, gadget lié, `host_usb_devices()`
   et `usb_qemu.py list` le mettent en tête ;
2. **libvirt-mechanics** : sur un domaine jetable sans système ni disque,
   `attach --live`, `--config` et les deux, chacun deux fois, puis
   `detach` ; le `info usb` de QEMU doit s'accorder au XML live, et
   `usbhid` de l'hôte reprend le deck ;
3. **spice** : `spice_usbredir_xml` sur un domaine VNC arrêté, défini puis
   démarré : SPICE en tête, deux emplacements `spicevmc`, le filtre de
   vendeur, et un second plan qui ne change rien ;
4. **auto-reattach** : `install-autoreattach`, `mapping add`, un
   débranchement — le `<hostdev>` d'adresse morte part par l'unité de
   débranchement, lue dans son journal —, un rebranchement, rattaché au
   nouveau numéro, puis `remove-autoreattach` ne laisse rien,
   `/usr/local/libexec` tel qu'il était ;
5. **guest** : une vraie Debian 13 (l'image `generic` : le noyau cloud n'a
   pas l'USB) déployée avec `--usb-hostdev 0fd9:0080` ; le deck est dans son
   sysfs, le `plugged_decks()` de l'hôte, copié dedans, l'y voit, et il
   part puis revient avec un débranchement et un rebranchement ;
6. **host-status** : `erplibre_home_status` dit le deck passé à cette VM.

Une étape qui échoue arrête celles qui en dépendent (`spice` ne dépend de
rien ; `host-status` dépend de `guest`), et le verdict nomme le premier
contrôle tombé : `FAILED(unplug-detached)`. Le nettoyage passe quand même,
et il a lui aussi son verdict.

```
./long_test/usb_passthrough.py                 # les six étapes
./long_test/usb_passthrough.py --sans-invite   # étapes 1 à 4, des secondes
./long_test/usb_passthrough.py --dry-run       # le plan et les commandes
./long_test/usb_passthrough.py --garder        # garder domaines, gadget, règle
./long_test/usb_passthrough.py --detruire      # défaire la dernière course
```

Il demande `sudo` sans mot de passe, `/dev/kvm`, un hôte x86_64 et les
modules `dummy_hcd`, `libcomposite` et `usb_f_hid`. Le rapport nomme, avant
de les créer, le gadget, les modules qu'il charge (ceux déjà chargés ne lui
appartiennent pas), le rattachement automatique qu'il pose et chaque
domaine avec son UUID : `--detruire` défait exactement cela. La course
refuse de partir quand l'hôte porte déjà ce qu'elle retirerait ou ce qui
fausserait le verdict : un rattachement automatique posé, une
correspondance non vide, un deck réel, l'UDC de `dummy_hcd` pris par un
autre gadget, un service deck qui tourne.

## qemu_memory.py — la RAM d'une VM allumée bouge-t-elle, par le ballon puis par virtio-mem ?

Une vraie Debian 13 (l'image `generic`, noyau standard) est déployée par
`deploy_qemu.py` avec un ballon et un périphérique virtio-mem : 2 Gio au
démarrage, 3 Gio de RAM de démarrage (le plafond du ballon), 6 Gio
atteignables VM allumée. Chaque étape passe par ce que le menu lance —
`live_memory_state`, `live_memory_plan`, `hw_plan`, `build_want` dans
`qemu_hardware.py` — et non par une copie de leur logique ; seule la
confirmation est sautée :

1. **deploy** : la VM est créée, nommée au rapport avec son UUID, et
   répond en ssh ;
2. **xml** : `maxMemory` 6 Gio à un emplacement, une cellule NUMA de
   3 Gio, le virtio-mem de 3 Gio (bloc 2 Mio, rien de demandé), le ballon
   virtio ;
3. **guest** : le pilote `virtio_mem` de l'invité tient le périphérique,
   et `auto_online_blocks` met en ligne la mémoire ajoutée ;
4. **stats** : la période de collecte du ballon, armée, publie les
   compteurs de l'invité ; `MemTotal` fixe la réserve du noyau ;
5. **plug** : 2 → 5 Gio, le ballon dégonflé d'abord, puis 2 Gio
   branchés ; `<current>` est suivi jusqu'à la taille demandée, la
   définition la garde, et le `MemTotal` de l'invité suit ;
6. **unplug-partial** : 5 → 4 Gio ;
7. **unplug-full** : 4 → 3 Gio, un bloc restant toléré ;
8. **balloon** : 3 → 2 Gio, par le ballon seul ;
9. **refusals** : 7 Gio (au-dessus du périphérique), 256 Mio (sous la
   mémoire occupée de l'invité), puis 2 Gio quand 1 Gio est branché (4 Gio
   en tout) — chacun refusé avec sa raison, comparée dans la langue de
   TODO ;
10. **reboot** : `virsh reboot` garde la taille demandée, et l'invité la
    rebranche ;
11. **form** : la VM éteinte, le formulaire matériel relève le plafond à
    8 Gio, retire le périphérique (`maxMemory` et la cellule restent), puis
    le repose à 4 Gio ; la VM redémarre et branche 1 Gio ;
12. **plat** : la VM éteinte et aplatie (ni cellule NUMA, ni `maxMemory`,
    ni périphérique), les invites en console du formulaire matériel
    demandent **RAM à chaud (virtio-mem)**, la RAM laissée vide ; la
    réponse pose la cellule, `maxMemory` et le périphérique en trois appels
    `virt-xml`, et la VM démarre et branche 1 Gio.

Une étape qui échoue arrête celles qui en dépendent (les étapes à chaud
se suivent ; `form` et `plat` ne demandent que `xml` et `stats`), et le verdict nomme
le premier contrôle tombé : `FAILED(plug-current)`. La période de collecte
du ballon est réarmée après chaque démarrage et chaque redémarrage :
libvirt ne la pose qu'à chaud. Le nettoyage passe quand même, et il a lui
aussi son verdict.

```
./long_test/qemu_memory.py               # les douze étapes
./long_test/qemu_memory.py --dry-run     # le plan et les commandes
./long_test/qemu_memory.py --garder      # garder la VM après la course
./long_test/qemu_memory.py --detruire    # défaire la dernière course
```

Il demande `sudo` sans mot de passe, `/dev/kvm`, un hôte x86_64, `virt-xml`
joignable avec le `PATH` du système, un `virsh` qui connaît
`update-memory-device`, une clé ssh publique, et assez de `MemAvailable`
sur l'hôte pour le plus haut branchement, la marge du plan, et 1 Gio pour
l'hôte lui-même. Le rapport nomme la VM avant de la créer, puis son
UUID : `--detruire` ne détruit ce domaine que s'il porte encore cet UUID,
et retire son entrée `~/.ssh/config`.

## pve_memory.py — la RAM d'une VM Proxmox allumée monte-t-elle, modules branchés et vus ?

Il emprunte un nœud Proxmox VE EXISTANT (`--hote`, `--jump`) et y déploie
une Debian 13 avec les commandes mêmes du menu de déploiement, case
**Mémoire à chaud** cochée : 2 Gio au départ. Chaque geste passe par le
code du menu — `_pve_vm_commands`, `_pve_balloon_live`,
`_pve_memory_check` — et ses questions reçoivent des réponses choisies
d'après le texte de l'invite : une invite que le test ne connaît pas fait
tomber l'étape, et un menu qui a changé se voit.

1. **node** : le nœud joint (sudo déduit), `pveversion`, son nom, un
   stockage d'images qui accepte les extraits cloud-init (le plus libre, ou
   `--stockage`), un pont, la mémoire libre ; le VMID au rapport ;
2. **deploy** : `qm create` porte `--numa 1` et `--hotplug …,memory`, et la
   VM tourne avec cette configuration en vigueur ;
3. **guest** : l'agent invité répond ; `MemTotal` fixe la réserve du noyau ;
4. **raise** : 2 → 3 Gio par le menu, avec le ballon ; la config, rien en
   attente, et le `MemTotal` de l'invité, qui prouve les modules mis en
   ligne et pas seulement branchés ;
5. **revert** : 512 Mio envoyés à la main, que Proxmox refuse (sous 1 Gio)
   et laisse en attente ; le menu propose l'annulation et la valeur en
   attente disparaît ;
6. **noballoon** : la VM arrêtée, `--balloon 0`, relancée ; le menu dit
   qu'il n'y a pas de ballon, demande quand même la taille, et 4 Gio
   passent par les seuls modules.

```
./long_test/pve_memory.py --hote ALIAS                 # les six étapes
./long_test/pve_memory.py --hote ALIAS --dry-run       # le plan, rien lancé
./long_test/pve_memory.py --hote ALIAS --creer-pont    # un nœud sans pont
./long_test/pve_memory.py --hote ALIAS --garder        # garder la VM
./long_test/pve_memory.py --detruire                   # défaire la dernière course
```

Un nœud sans pont est refusé, sauf avec `--creer-pont` : il reçoit alors le
pont interne que propose le menu de déploiement (sans port physique, NAT
par l'uplink). Le rapport nomme le nœud, le VMID et le nom de la VM avant
la première commande qui la crée ; `--detruire` relit le nœud dans le seul
rapport et ne détruit ce VMID que s'il porte encore ce nom, avec son extrait
cloud-init. L'image téléchargée et un pont créé par `--creer-pont` restent
sur le nœud, comme son infrastructure.

## mobile_sync.py — l'app mobile se synchronise-t-elle avec Odoo 16, 17 et 18 ?

Pas de VM ici : des bases et des serveurs Odoo jetables, et le téléphone
quand il est branché. Le code de synchro de l'app (`mobile/erplibre_home_mobile`,
par son kit de test versionné `src/testing/syncTestKit.ts`) tourne sous Vitest
contre de vrais serveurs : tâches, conflits, opportunités, factures, activités,
messages, dates proposées, deux sociétés, fichiers, réseau coupé ou réponse
perdue, enregistrements supprimés, une note sur trois serveurs. Chaque scénario
vérifie le résultat dans Odoo, et un proxy entre l'app et chaque serveur trace
ce qui passe sur le fil.

```
./long_test/mobile_sync.py                     # 16, 17 et 18
./long_test/mobile_sync.py --versions 18       # une seule version
./long_test/mobile_sync.py --filtre conflit    # les tests dont le nom correspond
./long_test/mobile_sync.py --dry-run           # le plan, rien de créé
./long_test/mobile_sync.py --appareil          # aussi sur le téléphone branché
./long_test/mobile_sync.py --appareil --toucher-volet  # téléphone de test vide seulement
./long_test/mobile_sync.py --appareil --batterie-reelle  # téléphone de test vide seulement
./long_test/mobile_sync.py --garder            # garder bases et serveurs
./long_test/mobile_sync.py --detruire          # supprimer gabarits et cache
```

Elle vérifie d'abord le dépôt mobile — absent, sans `node_modules`, Node
antérieur à 22, ou kit de test d'une autre API — et dit quoi faire. Le premier
passage construit un gabarit par version (quelques minutes) ; les suivants le
copient, et la suite entière prend une trentaine de secondes. Un rapport sans
test, ou sans test pour une version, échoue : un chemin mal résolu ne doit pas
passer pour une course verte.

Le clavardage n'est testé que sur la 18, où Discuss et le bus websocket
existent. Le gabarit de la 18 ajoute ce dont ces scénarios ont besoin : le
module `erplibre_mobile_chat` des addons d'ERPLibre, un second utilisateur,
`chat_user`, et un canal de groupe « ms chat » où lui et l'utilisateur de
l'app se parlent, sans message non lu pour chat_user au départ. `chat.test.ts`
couvre le chargement et ses compteurs, un envoi qui arrive une fois chez
chat_user, une réponse perdue avec le module et avec le seul marqueur, la file
hors ligne qui garde son ordre, la pagination de l'historique et la marque de
lecture vue sur le serveur. `chatRealtime.test.ts` couvre le bus qui livre un
message et la frappe de chat_user, les compteurs de la première connexion, et
un socket coupé qui livre à la reconnexion. `chatManage.test.ts` couvre la
gestion des conversations contre le vrai serveur, chaque résultat relu sur
lui : un message direct créé une fois et réutilisé, un groupe créé hors ligne
puis l'app relancée, la réponse de la création perdue (un seul groupe, ses
messages une fois et dans l'ordre, avec le dédoublonnage par uuid du module
et sans lui, par empreinte), les groupes d'accès d'un nouveau canal, une
adhésion, une invitation, le renommage et la description, un départ avec un
message encore en file, un message direct masqué qui réapparaît quand l'autre
utilisateur écrit, une sourdine et la sourdine globale (celle mise en file
au-delà de sa fin la lève), et un retrait par l'administrateur annoncé sur le
bus du retiré, qu'un non-administrateur se voit refuser. Le scénario d'un
groupe que chat_user crée et remplit tourne sous `mc_user`, l'utilisateur à
deux sociétés, qu'aucune conversation d'un autre fichier n'implique : tout
`/mail/data` de son proxy est le sien et les messages suivants doivent
arriver par le bus sans rechargement. Chaque gabarit, ceux de la 16, de la
17 et de la 18 pareillement, crée d'avance les réglages de chaque
utilisateur interne (deux premières requêtes simultanées les créeraient
toutes deux et buteraient sur l'unicité de `res.users.settings`), et le
module de celui de la 18 est le 1.4, qui dédoublonne les créations et les
téléversements, garde les modifications, cherche dans les canaux dont on est
membre, pose un favori au lieu de le basculer et dédoublonne les envois sur
tout enregistrement. `--appareil` ajoute l'écran
« clavardage » et un groupe créé depuis le téléphone. Pour ne lancer que
ceux-là :

```
./long_test/mobile_sync.py --versions 18 --filtre chat
./long_test/mobile_sync.py --versions 18 --filtre chat --appareil
```

`chatAttachments.test.ts` couvre les fichiers d'un message contre le vrai
serveur, chaque cas relu sur lui. Là où il dit « sur les deux routes », il
tourne une fois sur la route du module et une fois en l'ignorant, sur celle
d'Odoo. Une réponse de téléversement perdue laisse une seule pièce jointe
dans un seul message (la route du module rend la première pour le même
`client_uuid`, celle d'Odoo est cherchée et réutilisée, y compris une photo
qu'elle a stockée redimensionnée à une autre taille) ; une réponse d'envoi
perdue avec deux fichiers poste un message qui les porte tous deux ; un
fichier vocal arrive en `audio/mpeg` avec ses métadonnées vocales ; et une
session expirée répond 404 une fois, puis le téléversement passe. La route du
module garde l'original d'une photo (même somme de contrôle que le fichier
source) là où celle d'Odoo le réduit à 1920 px. Une limite abaissée avant que
l'app la lise refuse le fichier à la mise en place, et abaissée après la mise
en file le refuse par le 413 du serveur : le texte est posté sans lui et
l'utilisateur en est averti une fois. Sur un réseau mobile rien ne part avant
le retour du Wi-Fi. L'image d'un interlocuteur coûte une requête d'aperçu de
512 px au plus et télécharge son original seulement à l'ouverture, et un
historique de 20 pièces jointes ne fait aucune requête de fichier. Les cas qui
abaissent la limite de téléversement du serveur bornent chaque requête du
serveur partagé : ils vivent dans des fichiers `*.serial.test.ts`, lancés dans
une seconde passe, un fichier à la fois, après la passe parallèle ; les deux
rapports donnent un seul bilan. `--appareil` ajoute l'écran « pièces jointes
du clavardage » : un fichier envoyé depuis la zone de saisie arrive une fois
sur le serveur avec sa somme de contrôle d'origine, les boutons de pièce
jointe et de micro sont au-dessus de la barre de navigation, un vrai appui
enregistre un message vocal qui arrive en MP3, la photo d'un interlocuteur
montre son aperçu et s'ouvre dans la visionneuse, et son message vocal se lit.
La caméra et les sélecteurs du système sont des écrans du fabricant et restent
hors de l'exécution. L'exécution sur appareil relève aussi la `lastUpdateTime` de
l'app de l'utilisateur avant et après, et échoue si elle a changé ou ne se lit
pas. Les contrôles du banc (les versions d'API du kit et du crochet d'appareil,
la liste des scénarios) se lancent avec les tests unitaires de la plateforme ;
le paquet `test` de la bibliothèque standard masque `test/`, d'où la
découverte :

```
.venv.erplibre/bin/python -m unittest discover -s test -p test_mobile_sync_harness.py
```

`chatActions.test.ts` couvre les actions sur un message contre le vrai serveur,
chaque résultat relu sur lui. Une réaction dont la réponse est perdue laisse
une ligne après la reprise ; une réaction ajoutée puis retirée hors ligne
n'envoie aucune requête ; et la réaction et la modification de chat_user
arrivent à l'app par le bus sans rechargement. Là où il dit « sur les deux
routes », la modification tourne une fois sur la route gardée du module et une
fois en l'ignorant, sur celle d'Odoo : la modification d'un message à deux
fichiers change le texte et garde les deux fichiers ; une modification dont la
réponse est perdue, son corps ouvert par une mention qu'Odoo stocke enveloppée,
compte comme faite à sa reprise, et une correction faite entre-temps la suit
sans avis ; une modification tardive, faite après que chat_user a modifié ou
supprimé le message dans le navigateur, est refusée, le texte de l'app gardé
pour « Reprendre » et le corps du serveur intact ; une suppression vide le
corps et retire les fichiers, masquée dans l'app et pour chat_user ; une
réponse garde son parent sur le serveur, une réponse dont chat_user supprime le
parent entre-temps est postée dessus et citée comme supprimée, et une réponse à
un message d'une autre conversation est postée comme un message simple.
`chatWriting.test.ts` couvre ce que l'app écrit : la mention de chat_user dans
un canal lui donne une notification (seul un partenaire qui a un courriel et
des notifications par boîte de réception est averti d'une mention de canal, le
fichier lui donne donc les deux le temps de sa course), `@everyone` met chaque
membre dans `partner_ids`, `#canal` est stocké comme le lien de canal d'Odoo,
et un corps qui commence par une mention est stocké dans un `<span>`.
L'aller-retour prend chaque cas des références du composeur, l'envoie, et fait
réenregistrer par le navigateur de chat_user : le corps reste stocké tel qu'il
était, au span « modifié » près.

Les références sont produites par le formateur d'Odoo lui-même, non écrites à
la main. `long_test/mobile_sync_composer.py` ouvre une session sur un Odoo 18
dans un Chromium sans écran, charge Discuss, fait tourner
`prettifyMessageContent` de `@mail/utils/common/format` sur chaque cas de
`composer-cases.json` (avec les mentions que retient `getMentionsFromText`) et
écrit `composer-golden.json` à côté, dans `src/__tests__/fixtures/` du dépôt
mobile. Il refuse un serveur qui n'est pas un Odoo 18 ; la fonction tourne dans
la page, tout Odoo 18 donne donc les mêmes corps.

```
./long_test/mobile_sync_composer.py http://127.0.0.1:8069 admin admin --base ma_base
./long_test/mobile_sync.py --versions 18 --filtre chat
```

Le scénario « actions du clavardage » de `--appareil` tourne sur la 18, sur le
téléphone : un appui long de 700 ms ouvre le menu du message et le clic qui le
termine ne choisit rien, la sélection native du texte d'une bulle cède la place
au menu, un appui sur une suggestion garde le clavier ouvert avec le champ de
saisie visible, une citation défile jusqu'à son original, la marque
« (modifié) » suit le texte, et la zone de saisie reste à 16 px au plus
au-dessus de la barre de navigation dans chaque scénario du clavardage, clavier
ouvert ou non.

`chatFinding.test.ts` couvre la recherche contre le vrai serveur, sous
l'utilisateur de l'app. Là où il est dit « le module et le module ignoré »,
la recherche passe par la route du module et par le repli `search_read`. Une
recherche serveur ne voit que les canaux dont l'utilisateur est membre, jamais
un canal public non rejoint ni la conversation privée de chat_user avec un
tiers, et ne marque rien lu ; un terme qui contient `&` ou `%` trouve les mêmes
messages par le module, par le repli et par la recherche du téléphone ; ouvrir
un résultat plus ancien que l'historique chargé ne charge les pages plus
anciennes que par `around` et ne marque rien lu ; une épingle à réponse
perdue laisse `pinned_at` posé et une seule notice d'épingle ; l'épingle de
chat_user arrive dans la liste des épinglés ; un favori à réponse perdue n'est
posé qu'une fois après la reprise, avec le module et sans lui ; et un favori
posé dans le navigateur de l'utilisateur depuis le chargement, puis posé sur le
téléphone, reste posé.

`chatInbox.test.ts` couvre la boîte de réception contre le vrai serveur, sous
`inbox_user`, un utilisateur que le gabarit crée pour cela : interne,
utilisateur de projet, avec `notification_type` écrit explicitement à `inbox`
(le groupe seul laisse un nouvel utilisateur sur le courriel), membre de
« ms chat », et avec une adresse courriel, car une mention de canal ne notifie
qu'un partenaire qui en a une. Ses tests s'exécutent dans l'ordre. Une mention,
un commentaire sur une tâche suivie et une assignation remplissent les trois
genres d'élément ; une recherche serveur du mot mentionné laisse la mention non
lue ; un élément marqué lu est `is_read` sur le serveur ; « tout marquer lu »
touché hors ligne pendant que chat_user mentionne de nouveau laisse la mention
plus récente non lue ; une réponse en note avec une photo est une seule note
qui porte la photo et n'envoie aucun courriel, une réponse en message est un
seul commentaire et un courriel à l'abonné notifié par courriel (compté en
`mail.mail`), et une réponse dont la réponse du téléversement, puis celle de
l'envoi, sont perdues poste un seul message avec une seule pièce jointe, avec
le module et sans lui ; deux commentaires et une mention arrivent dans la boîte
ouverte par le bus, sans lire de page de conversation ; et un utilisateur
notifié par courriel apprend pourquoi sa boîte est vide, passe à la boîte, et le
serveur lit `inbox`. L'abonné notifié par courriel est un utilisateur que le
fichier crée, car un autre fichier change la préférence de chat_user pour toute
sa course.

Le SMTP des serveurs d'essai pointe sur un port local fermé de la machine.
Odoo envoie les courriels de notification juste après la validation, et l'hôte
peut faire tourner un serveur de courrier : sans cela, un courriel d'essai
quitterait la machine, et un courriel envoyé est supprimé, donc aucun
`mail.mail` à compter. Avec cela, le courriel reste dans `mail.mail` à l'état
`exception`, compté et jamais livré.

Le scénario « recherche et boîte du clavardage » de `--appareil` tourne sur la
18, sur le téléphone : un message est envoyé, modifié et supprimé, puis l'index
de recherche passe une fois le contrôle d'intégrité de SQLite (ou le téléphone
utilise le repli LIKE) ; une recherche depuis la liste ouvre la conversation au
résultat, en surbrillance ; un appui long puis Épingler, confirmé dans la
boîte de dialogue native, pose `pinned_at` sur le serveur ; Favori le met en
favori ; la boîte d'un utilisateur notifié par courriel montre l'explication, le
bouton écrit `inbox`, une mention de chat_user apparaît et « Marquer comme lu »
la lit ; une réponse sur une tâche avec une photo l'envoie ; dans un groupe, la
seconde bulle d'une suite de messages d'un même auteur ne montre ni nom ni
avatar, alors que la première montre le nom et l'avatar de l'auteur (un contrôle
de l'auteur sur les bulles affichées) ; et un vieux résultat, suivi de plus de
messages non lus que le fil n'en rend d'abord, ouvre la conversation sur lui
sans que le dernier message vu de l'utilisateur ne bouge sur le serveur.

`--appareil` joue ses écrans sur le téléphone, contre les mêmes serveurs :
le sélecteur de cibles, le bandeau d'une date changée sur le serveur, la saisie
pendant un pull, la note datée créée depuis le calendrier et, sur la 18
seulement, le clavardage (la tuile ouvre la liste en 2 s au plus, et la zone
de saisie de « ms chat » en 2 s aussi, trois messages qui y sont tapés de
suite arrivent chacun une fois sur le serveur, le clavier restant ouvert d'un
envoi à l'autre, la réponse de chat_user
s'affiche par le websocket natif) et un groupe créé depuis le téléphone avec
chat_user, qui existe une fois sur le serveur sous son nom, dont la fiche
nomme chat_user parmi les membres et où les messages passent dans les deux
sens. Ils tournent
dans une app à part, `ca.erplibre.home.synctest`, construite par `-PsyncTest`
depuis un paquet de développement et effacée à chaque version ; l'app de
l'utilisateur n'est jamais touchée. Le téléphone doit être déverrouillé, le
débogage USB autorisé. Un échec garde une capture d'écran dans le répertoire
de la course, `cache/mobile_sync/runs/`.

Une course gardée par `--garder` est arrêtée et balayée par la course
suivante, ou par `--detruire`. Codes de sortie : 0 tout vert, 1 des tests
échouent, 2 un prérequis manque, 3 l'infrastructure a échoué.

### Les tests du push du clavardage — notifications app fermée

La course démarre son propre `ntfy serve`, sur `127.0.0.1` et un port libre,
avec un `server.yml`, un fichier d'accès et un cache temporaires sous le
répertoire de la course ; elle ne touche jamais au ntfy de la machine (chaque
appel `ntfy` porte `--config`, placé avant la sous-commande pour `user` et
`token`). L'accès du téléphone se crée comme ce menu le crée :
`TODO › Déployer › Infrastructure d'appel › Préparer ntfy pour ERPLibre mobile`,
anonyme en écriture seule sur `up*`, un utilisateur en lecture seule sur son
préfixe, un jeton. Le ntfy s'arrête avec la course (gardé avec les serveurs par
`--garder`).

`--filtre push` joue les tests dont le nom correspond : les quatre formes de
push déchiffrées depuis le cache de ntfy, une conversation en sourdine qui n'est
pas poussée, un jeton qui ne lit que son préfixe, le désenregistrement quand un
compte est retiré, le passage à un nouveau sujet quand un nouveau lien arrive
et, seul dans un fichier en série, les clés VAPID retirées au sort, que le
chargement suivant guérit.

Deux autres fichiers jouent le deuxième lot des notifications.
`chatPushModule.test.ts` joue le module 1.5 : un appareil marqué par
`/erplibre_mobile_chat/push/device` reçoit l'identifiant du message et le type
de canal, un appareil non marqué reçoit la charge propre d'Odoo, une lecture
dans le navigateur ou la publication de l'auteur envoie un push « lu » aux
seuls appareils de l'app, une lecture de la boîte de réception envoie
`inbox_done` avec l'enregistrement, et un appareil marqué silencieux n'entend
rien tant qu'un navigateur est en ligne. `chatPushActions.test.ts` joue ce que
l'app fait d'une action que le téléphone lui a confiée : une réponse est
publiée une fois, ou pas du tout quand Odoo la détient déjà, une lecture
marque la conversation lue avec les accusés de lecture désactivés, une sourdine
dure l'heure qui reste, et la réponse d'une réponse montre le message dans le
cache.

`chatPushPrefs.test.ts` joue le troisième lot, le module 1.6 sur l'Odoo de la
course : le réglage général des canaux fixé dans l'app arrive à Odoo
(« mentions » enregistré false), le réglage général et celui d'un canal changés
dans le navigateur arrivent à l'app par le bus, un canal mis à mentions dans
l'app ne pousse pas une publication simple alors qu'un groupe ignore ce
réglage, le mode du navigateur fixé dans l'app marque l'appareil (mode et
charge v 2), un appel de la route sous sa forme 1.5 marque silencieux et garde
la charge v 1, et la charge v 2 dit si le destinataire est mentionné (une
mention, `@everyone`) et si un de ses navigateurs est actif : un navigateur
dont la dernière présence a plus de 65 s ne l'est pas, même son websocket
encore ouvert. Le navigateur du test envoie l'`update_presence` du bus,
l'événement que le client web d'Odoo 18 envoie à la connexion et, sous le
correctif client du module 1.6, toutes les 60 s.

Avec `--appareil`, le scénario des notifications tourne sur le téléphone, sur
Odoo 18, contre ce ntfy renvoyé au téléphone par `adb reverse` : au niveau 1
l'app est connectée et montre une notification permanente ; un message d'un
autre utilisateur sonne en quelques secondes sous l'étiquette de sa
conversation, son texte en clair et, pour l'écran verrouillé, seulement
« Nouveau message — <serveur> » ou aucune version d'écran verrouillé, selon le
réglage d'Android ; le processus tué (`am crash`, car SELinux refuse
`run-as kill` sur Android 11), le service revient et le message suivant
s'empile dans la même notification ; l'ouvrir comme le fait un toucher ouvre
la conversation et l'efface ; au
premier plan rien ne s'affiche ; avec « Jamais affiché » le texte n'est pas dans
la notification ; le ntfy retiré, le sommaire direct d'Odoo dit « 2 nouveaux
messages » et rien n'est marqué lu sur le serveur. Le scénario ne verrouille
jamais le téléphone : la forme de l'écran verrouillé se lit dans
`dumpsys notification --noredact`. Il remet en état ce qu'il change : le
réglage `stay_on_while_plugged_in`, l'entrée d'optimisation de la batterie de
l'app de test et les ports `adb reverse`.

Un second scénario d'appareil, « actions du clavardage, app tuée », tourne avec
le module sur l'Odoo de la course : l'app tuée, un message s'affiche avec trois
boutons ; « Répondre » publie une fois et le push de lecture de l'auteur efface
la notification ; « Marquer lu » lit la conversation
jusqu'au message ; « 👍 » réagit et la notification reste, « Muet 1 h » prenant
sa place pour une sourdine d'une heure ; une lecture dans le navigateur efface
la notification ; avec « Jamais affiché » la notification dit seulement
« Nouveau message », avec les mêmes boutons ; la copie de session du téléphone
cassée, la réponse est confiée à l'app, qui la publie une fois quand on ouvre
la notification de reprise ; un appareil que le module ne connaît pas reçoit la
charge d'Odoo sans identifiant de message et « Muet 1 h » en troisième bouton.

Un troisième scénario d'appareil, « préférences du clavardage, app fermée »,
tourne avec le module 1.6, l'app à l'arrière-plan au niveau 1 et son appareil
marqué « wait » en charge v 2. Il vérifie que « Rien de ce serveur »
n'affiche aucun message ; que « Mentions et messages directs » masque une
publication simple d'un canal que l'app a mis à « Tous les messages » et
affiche une mention et un message de groupe ; que, la boîte de réception
désactivée, un commentaire d'enregistrement ne s'affiche pas, sauf celui qui
mentionne l'utilisateur une fois l'option des mentions d'enregistrement
cochée ; qu'avec « Attendre 10 s » et un navigateur de l'utilisateur ouvert,
un message lu dans le navigateur en moins de 5 s ne s'affiche jamais et un
message non lu s'affiche entre 9 et 15 s ; qu'avec « Sonner tout de suite »,
le navigateur toujours ouvert, un message s'affiche en 3 s ; que, revenu à
« Attendre 10 s », une fois le navigateur fermé et muet depuis plus de 65 s,
un message s'affiche en 3 s ; que pendant les heures calmes la
notification s'affiche sans alerter, et alerte hors de la fenêtre
(`GROUP_ALERT_ALL`). Le navigateur ouvert est imité par ce qu'envoie le
correctif client du module 1.6 : une présence à l'ouverture, puis une toutes
les 60 s depuis un fil tant qu'il reste ouvert, par la route HTTP du bus, qui
mène au même code serveur que l'événement du websocket du client web. Il
monte ensuite par la porte de test : 12 % sur batterie donne le niveau 3,
raison `below_two`, la notification permanente retirée, la tâche de montée
jamais en boucle ni planifiée (le téléphone reste sur l'USB) et la ligne
« En ce moment » dans les options, capturée ; branché, le niveau 1 et le
service revenu ; l'économiseur à 80 %, le niveau 3, raison `saver`.

La batterie et l'alimentation sont simulées par défaut : la porte reçoit une
diffusion de sorte `power` (`plugged`, `saver`, `pct`, ou `clear`) et écrit un
état d'alimentation que seule la construction `-PsyncTest` lit à la place de
celui d'Android ; le scénario l'efface à son début et à sa fin, car une course
tuée le laisserait sinon. Rien ne change la batterie ni l'alimentation du
téléphone entier. `--batterie-reelle` ajoute l'étape réelle, sur un téléphone
de test vide seulement : elle refuse de démarrer quand l'app personnelle de
l'utilisateur est installée, relève `low_power` et le délai d'extinction de
l'écran, allonge ce délai (débranché, l'USB ne garde plus le téléphone
éveillé), puis `dumpsys battery unplug` et le niveau 12 (niveau 3,
`below_two`, la tâche de montée en attente) et l'économiseur à 80 % (niveau 3,
`saver`). Elle rend, réussite ou échec et dans cet ordre, le mode d'économie
et `low_power` aux valeurs relevées, la batterie (`dumpsys battery reset`) et
le délai ; rebranché, le service permanent doit revenir par la tâche de
montée, qui n'est plus planifiée ensuite. Les valeurs relevées sont écrites
dans `cache/mobile_sync/batterie_notee.json` avant que rien ne soit touché :
une course tuée avant sa remise laisse le fichier, et la course
`--batterie-reelle` suivante le rend d'abord, puis l'efface, ou s'arrête
quand une remise échoue. `--detruire` garde le fichier et le nomme, à blanc
aussi ; une course sans `--batterie-reelle` le laisse et affiche une ligne
qui le nomme. Chaque remise joue même quand une autre échoue ;
celle qui échoue est affichée avec la commande à relancer à la main et compte
pour un échec de plus.

Par défaut, ces trois scénarios ne touchent jamais au volet des notifications :
ils peuvent tourner sur un téléphone qui porte aussi les apps de son
utilisateur. Les boutons d'une notification se lisent dans
`dumpsys notification --noredact` (« Répondre », « Marquer lu », puis « 👍 » ou
« Muet 1 h »), et chaque action est envoyée à l'app de test par sa porte de
test : un récepteur que seule la construction `-PsyncTest` contient, joignable
seulement avec la permission `DUMP`, que le shell adb tient et qu'une app n'a
que si elle l'a reçue par `adb shell pm grant`. La porte retrouve la notification de l'app de test par son étiquette et
envoie la PendingIntent même qu'enverrait un doigt (le texte de la réponse en
résultat de son RemoteInput, l'intention de contenu pour une ouverture) : les
récepteurs de l'app et le serveur voient une vraie action ; ce qui n'est pas
exercé, c'est le geste lui-même, SystemUI qui dessine et reçoit le toucher, ni
l'authentification de l'écran verrouillé qui conditionne les boutons
(`setAuthenticationRequired`). Une ouverture passe par
`contentIntent.send()`, qui s'appuie sur les règles de démarrage en
arrière-plan d'Android 11 ; Android 14+ exige l'accord de l'expéditeur, à
revoir pour un autre téléphone de test.

`--toucher-volet` remet le doigt, sur un téléphone de test vide seulement :
boutons, champ de réponse et envoi sont touchés dans le volet par `input tap`
et la réponse tapée par `input text`. Sur Android 11, chaque nœud d'un relevé
du volet appartient à SystemUI : le paquet ne dit rien de l'app, et la ligne se
lie à l'app de test par le nom d'app de son en-tête (ou de celui de son
groupe), « ERPLibre (test) », avec la ligne qu'elle doit afficher — le jeton
unique de la course dans la plupart des étapes ; une seule ligne doit porter
les deux, sinon rien n'est touché. Un toucher attend deux relevés de l'écran de
suite, le second pris juste avant lui, qui s'accordent sur la ligne et le
nœud ; une publication après le second relevé peut encore déplacer une ligne,
d'où ce mode réservé à un téléphone dont le volet ne porte rien d'autre.

## call_infra.py — coturn et ntfy s'installent-ils, se vérifient-ils et se désinstallent-ils sur de vraies machines ?

Une VM par course — un système, un scénario et, pour les conteneurs, un
moteur —, nommée d'après elle : `long-call-infra-debian-dev` (Debian 13),
`long-call-infra-arch-prod` (Arch, l'image du jour),
`long-call-infra-debian-conteneur-docker`, toutes créées par
`deploy_qemu.py` avec les drapeaux du cache de téléchargement. Chaque étape
du produit est celle du menu `Déployer › Infrastructure d'appel`, sans ses
questions : les réponses sont écrites dans le script, et la sonde, le plan,
le script d'installation, le pare-feu, l'état de l'hôte, la vérification et
la désinstallation viennent tous de `script/todo/call_infra.py`. Chaque
étape du produit part dans sa propre session ssh, comme le menu lance
chaque script par un appel à part.

Debian couvre l'adoption et le pare-feu :

1. ufw est installé, `22/tcp` autorisé, puis ufw activé ;
2. ntfy est d'abord posé à l'ancienne, `install_ntfy.sh` lancé seul (une
   configuration sans la marque de l'outil), et un compte de téléphone est
   ajouté par `access_script` ;
3. l'outil installe les deux services en mode développement, avec un
   certificat d'une autorité locale (`local_cert`) pour l'adresse de la VM,
   et ajoute ses règles de pare-feu : ntfy est ADOPTÉ ;
4. la vérification, depuis cette machine : `turn-udp`, `turn-tcp`,
   `turn-tls` (allocations réelles), `ntfy-health` (vérifié contre
   l'autorité locale), `firewall` et les deux services doivent être verts,
   et le compte du téléphone est toujours listé ;
5. une seconde installation aux mêmes réponses ne change rien ;
6. un secret REST est ajouté à la base de coturn par `turnadmin -s`, puis
   une allocation REST et une sous le compte de contrôle sont tentées : le
   résultat est rapporté `melange-ok` ou `melange-refuse`, en information,
   jamais en échec ;
7. la désinstallation, données comprises : plus d'unité coturn, plus de
   `/etc/erplibre-call`, plus de règle ufw `erplibre-call`, le `server.yml`
   adopté remis tel qu'il était, ntfy toujours actif avec son compte de
   téléphone, et les ports de l'outil fermés vus d'ici ; une seconde
   désinstallation ne trouve rien à faire.

Arch couvre le chemin http sans pare-feu : la préparation pacman du menu,
les deux services en http, la vérification (`turn-udp`, `turn-tcp`,
`ntfy-health`), la désinstallation et ses ports, puis une seconde
désinstallation.

C'est le scénario de développement (`--scenario dev`). Le scénario de
production (`--scenario prod`) tourne sur chaque système, sur une VM neuve
du même nom :

1. la VM, ssh et cloud-init (Arch : la préparation pacman ; Debian : ufw
   activé après `ufw allow 22/tcp`) ;
2. une autorité inventée (`local_cert`) émet un certificat pour
   `ntfy.call.exemple.test`, `turn.call.exemple.test` et l'adresse de la
   VM, puis un second, d'un autre numéro de série ;
3. l'outil installe les deux services en production avec le premier
   certificat comme certificat fourni, derrière un nginx qu'il installe
   (Arch : sa ligne include adoptée dans `nginx.conf`), et ajoute ses
   règles de pare-feu ;
4. la vérification depuis cette machine avec l'autorité : `turn-udp`,
   `turn-tcp`, `turn-tls` (nom `turn.call.exemple.test`),
   `private-denied`, `ntfy-health` par nginx sur 443 (nom
   `ntfy.call.exemple.test`), `cert-expiry`, `cert-issuer`, `firewall`
   (Debian) et les deux services doivent être verts ;
5. le crochet de déploiement du produit lancé à la main avec
   `RENEWED_LINEAGE`, le second certificat posé en fausse lignée dans
   `/etc/letsencrypt/live/erplibre-call/`. Aucune autorité ACME ne joint
   une VM sous un nom inventé : l'installation garde donc un certificat
   fourni, sous lequel le crochet laisse coturn tranquille et recharge
   nginx. Le test inscrit ensuite coturn sous Let's Encrypt dans l'état,
   la fiche qu'écrit une installation Let's Encrypt : le crochet copie la
   lignée et coturn sert le nouveau numéro de série avec le même
   `MainPID` (SIGUSR2, sans redémarrage). Le premier certificat revient
   par le même chemin, puis l'état est remis et la fausse lignée retirée.
   nginx sert toujours le certificat fourni : son site lit ce fichier, pas
   la lignée. Chaque numéro de série est lu des deux certificats ;
6. la vérification de nouveau, puis une seconde installation aux mêmes
   réponses ne change rien ;
7. la désinstallation, données comprises : plus de site, de lien ni de
   ligne include de nginx, plus de crochet, plus de `/etc/erplibre-call`,
   nginx purgé (l'outil l'avait installé), plus d'unité coturn, les ports
   fermés vus d'ici ; une seconde désinstallation ne trouve rien à faire.

Le scénario des serveurs Odoo (`--scenario odoo`) tourne sur Debian
seulement. Il branche trois bases d'un Odoo 18 de cette machine sur un même
coturn par les briques de `Ajouter un serveur Odoo` et `Retirer un serveur
Odoo`, chaque base jointe par son API web. Les bases
`call_infra_odoo_<course>_a`, `_b` et `_c` sont des copies du gabarit Odoo
18 de `mobile_sync_odoo.py`, dont le chemin d'addons porte `erplibre_turn` ;
chacune a son serveur sur des ports libres de 127.0.0.1. Chaque allocation
part de cette machine vers la VM, sous les identifiants qu'Odoo remet à un
utilisateur (`join_call_ice`) ou à un invité entré par un lien d'invitation
(`join_call_ice_guest`) :

1. la VM, ssh, cloud-init et ufw, puis le harnais : gabarit, trois bases,
   trois serveurs. Chaque base entre au rapport avant d'exister ;
2. coturn et ntfy en mode développement avec un certificat fourni pour
   l'adresse de la VM. L'adresse exemptée de ntfy est celle de cette
   machine telle que la VM la voit : la proposition du menu, l'adresse de
   boucle locale d'un Odoo du harnais, tombe et l'adresse est tapée ;
3. A, le module installable mais refusé : un compte fixe, trois lignes
   `mail.ice.server`, coturn en `lt-cred-mech` ; les deux URL `turn:`
   s'allouent. A retiré : lignes parties, adresse exemptée retirée, et les
   identifiants remis avant reçoivent un 401 ;
4. B, le module installé par l'outil : coturn bascule en `use-auth-secret`
   et redémarre une fois (son `MainPID` change) ; un utilisateur et un
   invité allouent tous deux `turn:` et `turns:` ;
5. C, le module installé, sur le même coturn : aucun redémarrage (même
   `MainPID`), B et C allouent tous deux ; puis la vérification du menu,
   ses lignes `turn-*` sous le secret de contrôle et `odoo-1`, `odoo-2`
   sous le secret de chaque Odoo ;
6. B ajouté de nouveau : un secret neuf, B alloue sous ses identifiants
   neufs, et ceux remis avant la rotation allouent encore (la grâce de
   l'ancien secret), sans redémarrage ;
7. C retiré : B alloue toujours, les identifiants de C reçoivent un 401 et
   son secret a quitté la base de coturn, l'adresse exemptée que B partage
   reste ;
8. A sans le module de nouveau : refusé pour le mode, l'hôte inchangé ;
9. B retiré (le module reste installé), la désinstallation, données
   comprises ; les serveurs du harnais arrêtés et leurs bases supprimées
   avec leur filestore, même après un échec. `--detruire` supprime les
   bases `call_infra_odoo_*` qu'une course tuée a laissées dans son
   rapport, puis détruit les VM ; quand plus aucun rapport ne nomme de VM,
   il supprime les bases seules, après la même confirmation « OUI ».

Le scénario des conteneurs (`--scenario conteneur`) tourne sur Debian
seulement, une course par moteur, chacune sur une VM neuve : `docker`,
`podman` (Podman en root) et `podman-rootless` (Podman sous le compte
`erplibre-call`), les trois par défaut, un seul avec `--moteur
docker|podman|podman-rootless`. Chaque course suit le chemin du menu avec
la méthode « conteneurs » :

1. la VM, ssh, cloud-init et ufw ; aucun moteur sur l'hôte, le menu propose
   donc les paquets de la distribution (`engine_offer`), et le test
   accepte ; l'installation les consigne dans l'état (`@@ENGINE_PACKAGE`) ;
2. coturn et ntfy en mode développement dans leurs conteneurs, avec un
   certificat fourni pour l'adresse de la VM, puis la vérification depuis
   cette machine : de vraies allocations TURN en udp, tcp et TLS, la santé
   de ntfy, et les deux conteneurs en marche sous l'uid que l'état
   consigne. La base de coturn et celle des comptes de ntfy appartiennent
   au compte de l'état, jamais à un uid subordonné d'un espace de noms ;
3. Docker seulement : le rejeu du secret REST du scénario de
   développement, coturn 4.18 encore en comptes fixes, en information ;
4. un premier serveur Odoo inventé (seulement le côté coturn de « Ajouter
   un serveur Odoo », par `odoo_add_script`) fait basculer coturn en mode
   secret : le conteneur est recréé une fois, et une allocation REST sous
   le secret de ce serveur aboutit. Un second ne recrée rien : la date de
   démarrage du conteneur reste la même. Sous le premier secret, le relais
   vers une adresse privée est accordé, comme le développement le veut ;
5. le crochet de déploiement lancé à la main sur une fausse lignée, comme
   en production : il envoie SIGUSR2 à `erplibre-call-coturn`, le
   conteneur garde son PID, et coturn sert le nouveau certificat ;
6. la VM redémarre : les deux conteneurs tournent de nouveau, relancés par
   `docker.service`, par `podman-restart.service`, ou pour Podman sans
   root par le `podman-restart.service` du compte et sa session
   permanente (linger) ;
7. une seconde installation ne change rien ; le conteneur de ntfy arrêté
   à la main, une troisième passe par `up -d` sur les conteneurs déjà là
   et ntfy tourne de nouveau ; la désinstallation, données et ajouts de
   l'outil compris, ne laisse ni conteneur, ni image, ni volume,
   ni fichier compose, ni compte, ni paquet du moteur, et les ports sont
   fermés vus d'ici ;
8. la course `podman` installe ensuite coturn seul en production sur la
   même VM, avec un certificat fourni et TURN sur TLS en 443 : 443 est tenu
   par `turnserver` sous un uid non root ; la vérification de production
   (relais refusé vers une adresse privée compris), puis la
   désinstallation.

Le scénario de la migration (`--scenario migration`) tourne sur Debian
seulement : coturn et ntfy par paquets en mode développement, une base d'un
Odoo 18 de cette machine branchée avec `erplibre_turn` (son nom finit par
`_a`, son identifiant de course est le sien, `--detruire` la supprime comme
les autres) et un compte de téléphone. L'hôte passe ensuite aux conteneurs
sous Podman en root : aucun serveur Odoo n'est à rebrancher, les lignes
`turn_secret` sont identiques, la vérification est verte, l'Odoo relaie
toujours par sa propre liste ICE, et le téléphone est toujours listé par la
CLI du conteneur. Retour aux paquets : fait quand l'hôte n'a pas de binaire
ntfy plus ancien que l'image, sinon refusé comme prévu
(`call_infra_ntfy_downgrade`), et l'Odoo relaie toujours. L'Odoo est
retiré, puis la désinstallation ; la base est supprimée même après un
échec.

Docker Hub limite les tirages anonymes. Une image refusée par cette limite
(`@@PULL_FAILED <service> rate-limit`) arrête la course sous le verdict
`limite-registre`, affiché « limite du registre, réessayer plus tard » : ce
n'est ni un vert ni un échec, et le test sort par 2 quand rien d'autre n'a
échoué.

```
./long_test/call_infra.py                  # Debian, puis Arch, chaque scénario
./long_test/call_infra.py --distro arch    # un seul système
./long_test/call_infra.py --scenario prod  # un seul scénario
./long_test/call_infra.py --scenario odoo  # les serveurs Odoo, Debian
./long_test/call_infra.py --scenario conteneur --moteur podman-rootless
./long_test/call_infra.py --scenario migration   # paquets ↔ conteneurs
./long_test/call_infra.py --courses debian:dev,arch:prod   # une liste
./long_test/call_infra.py --courses debian:conteneur,arch:dev --paralleles 2
./long_test/call_infra.py --paralleles 3   # les neuf courses, trois à la fois
./long_test/call_infra.py --dry-run        # le plan, rien de créé
./long_test/call_infra.py --garder --distro debian --scenario dev  # la garder
./long_test/call_infra.py --detruire       # défaire la dernière course
```

`--courses` nomme une liste de courses, `système:scénario[:moteur]`
séparés par des virgules ; `tous` vaut pour chaque valeur d'un champ, et
un moteur omis vaut les trois moteurs, comme `--moteur`. Une course nommée
deux fois ne tourne qu'une fois. Elle remplace `--distro`, `--scenario` et
`--moteur`, qui fonctionnent toujours. Un seul rapport couvre toutes les
courses du lancement.

Les courses se suivent par défaut. `--paralleles N` en mène jusqu'à N à la
fois, les plus longues d'abord, dans ce seul processus : il tient le
verrou des tests longs (un autre test long en cours fait refuser le
lancement), et chaque VM de chaque course entre au même rapport. N est
ramené aux VM que l'hôte peut porter (2 Gio de RAM et 6 Go de disque écrit
chacune, les marges comptées une fois) ; des vCPU plus nombreux que les
cœurs ne font qu'avertir, chaque course ralentissant alors. Chaque VM écrit
son entrée de `~/.ssh/config` sous un verrou, le gabarit Odoo 18 et les
serveurs Odoo locaux des courses `odoo` et `migration` se préparent un
harnais à la fois, et chaque serveur prend un dossier nommé d'après sa
base. Ctrl-C met fin au lancement : une course menée dans le fil principal
s'arrête avec lui, les courses menées en parallèle sont abandonnées là où
elles en sont, et les serveurs Odoo locaux, lancés dans leur propre
session, continuent de tourner. `--detruire` défait les VM et les bases
Odoo déjà au rapport et arrête ces serveurs ; une VM en cours de création
à cet instant peut rester hors du rapport.

Plusieurs courses à la fois partagent une même autorisation sudo : chaque
course lance son propre `deploy_qemu.py`, qui peut passer par sudo, et
plusieurs invites de mot de passe sur un même terminal se mélangeraient.
Avant le départ de la première course, hors root et quand sudo existe,
`sudo -n true` vérifie si le jeton est déjà valide ; sinon `sudo -v`
demande le mot de passe une fois, en disant pourquoi. Un refus (mauvais
mot de passe, Ctrl-C, pas de terminal) n'arrête pas le lancement : les
courses se suivent alors, chaque invite seule. Pendant qu'elles tournent,
un fil en arrière-plan renouvelle le jeton toutes les 60 s par
`sudo -n -v`, sans rien dire s'il échoue. Le plan (`--dry-run`) ne demande
rien.

Le plan (`--dry-run`) et le menu des tests longs annoncent la durée totale
estimée : chaque course prend la première place libre, dans l'ordre de
lancement. La durée d'une course est la `duree_s` du dernier rapport où
elle a réussi, sinon l'ordre de grandeur de `DUREES_SCENARIO` dans le
script (dev 25 min, prod 35, odoo 50, conteneur 40, migration 55) ; la
sortie dit combien de durées viennent de chaque source.

Une VM qu'un rapport précédent nomme encore (gardée par `--garder`, ou
laissée par une course interrompue) fait refuser le lancement suivant
jusqu'au `--detruire`. `--garder` garde la VM d'UNE course : il est refusé
avec plusieurs. Le menu des tests longs demande d'abord les courses :
Entrée les garde toutes, un numéro lance celle-là avec son `--distro`, son
`--scenario` et, pour une course en conteneurs, son `--moteur`, et
l'entrée qui les suit prend plusieurs numéros et les passe en `--courses`. Pour
plusieurs courses, il affiche le total estimé pour une à quatre à la fois
et demande combien, 1 par défaut, passé en `--paralleles`. Seul le
lancement réel d'une seule course propose `--garder`.

Le journal de chaque course est un `<scénario>-<système>.log` dans le
sous-dossier de la course, `conteneur-<moteur>-debian.log` pour une course
des conteneurs ; les secrets qu'impriment les scripts (le mot de passe
administrateur de ntfy, la clé du compte de contrôle, le jeton ntfy du
téléphone) y sont masqués. Avec plusieurs courses à la fois, chaque ligne
de l'écran et du journal du lancement porte l'étiquette de sa course. Le rapport donne un verdict par système et par scénario, `OK`,
`ECHEC(<première étape en échec>)` ou `limite-registre`, avec chaque étape,
sa durée (`duree_s`), les lignes de la vérification et, pour le crochet,
les numéros de série attendus et servis.

## mobile_bench_smoke.py — le banc d'essai mobile tient-il, de la base à la connexion ?

Le cycle de vie de l'Odoo du banc, sur de vraies bases PostgreSQL et un
vrai Odoo 18, sans téléphone ni adb : exporter `erplibre_mobile_chat` de
`ERPLibre/18.0_mobile_chat`, construire le gabarit `mobile_bench_tpl`
quand il manque ou est périmé, en copier `mobile_bench`, démarrer Odoo,
s'y connecter par JSON-RPC en `bench_peer`, remettre la base à zéro, s'y
connecter de nouveau, puis supprimer les deux bases — même après un échec.
Il affiche la durée de chaque étape.

Il lui faut un checkout qui porte `odoo18.0/` (un worktree git n'en a pas),
nommé par `--root` ; le code exécuté reste celui du checkout qui porte le
script. Il refuse de partir quand `mobile_bench` existe déjà ou que quelque
chose écoute le port de l'Odoo du banc.

```
.venv.erplibre/bin/python long_test/mobile_bench_smoke.py --root <checkout>
```

## Partir d'un hôte qu'on possède déjà

Les trois scripts acceptent `--hote`. Créer une VM de tête pour héberger un
hyperviseur qu'on a sous la main coûte cinq minutes *et* un étage
d'imbrication — donc de la lenteur, puisque c'est justement elle qu'on mesure.

```
./long_test/deep_proxmox.py --hote root@10.0.0.5      # un Proxmox existant
./long_test/deep_qemu.py --hote erplibre@10.0.0.7     # un hôte libvirt existant
```

Trois choses en découlent, et elles ne sont pas décoratives :

* le plan se dimensionne sur la **racine**, lue par ssh — le dimensionner sur
  la machine locale quand les étages vivent ailleurs annoncerait des étages qui
  ne tiennent pas ;
* les délais comptent la profondeur **absolue** : un enfant de niveau 1 posé
  dans une racine déjà au troisième étage est en réalité au quatrième ;
* la racine n'est **jamais** un étage atteint, et **jamais** détruite. Un hôte
  emprunté n'a pas d'UUID libvirt local, donc `--detruire` refuse de se rabattre
  sur son nom — `virsh undefine --remove-all-storage` efface un disque pour de
  bon.

Le menu propose l'hôte déjà retenu sans le rechercher, et défait chaque pile
séparément : elles partagent le dossier des rapports, mais chacune ne connaît
que les siens.