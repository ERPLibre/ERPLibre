
# long_test — des tests qui créent de vraies machines

Ce ne sont pas des tests unitaires. Ils créent des machines virtuelles, y
installent des systèmes, et durent des heures. Ils vivent ici et **non** dans
`test/`, que le lanceur unitaire balaie : `./script/test/run_unit_test.sh`
doit rester lançable en quelques secondes, sur n'importe quelle machine, y
compris sans virtualisation.

Les deux descentes se lancent depuis le menu — `TODO › Execute › Test ›
Tests longs`. Les deux confrontations se lancent **directement** : le menu
ne les porte pas, et l'une d'elles coupe le réseau de cette machine.

## lima_confront.py — le backend que personne n'a jamais lancé

Le backend Lima a été écrit sans machine pour l'éprouver. Ses tests unitaires
tiennent ce qu'il COMPOSE et ce qu'il ANALYSE, pas ce que « limactl » en fait.
Il se déclare donc non éprouvé, et ce script est ce qui lèvera la mention —
pas une relecture.

Quatre questions dont aucune ne se déduit du code : sous quelle FORME
l'inventaire répond, s'il porte de quoi PROUVER une identité, si une suite de
commandes traverse vraiment le canal d'exec, et si la configuration rendue
démarre.

Il rend 20 — dépendance absente — là où « limactl » n'est pas installé.

```
./long_test/lima_confront.py              # les quatre questions
./long_test/lima_confront.py --dry-run    # ce qui serait fait, rien de fait
./long_test/lima_confront.py --detruire   # retirer l'instance d'essai
```

## egress_confront.py — la chaîne forward que personne n'a jamais tentée

Les règles de sortie sont éprouvées sur ce qu'elles COMPOSENT, et le vrai
`nft` accepte le fichier rendu. Rien de cela ne dit que la chaîne FORWARD
attrape ce qu'un conteneur émet : un verrou accroché à la sortie de l'hôte
laisse passer le trafic d'un conteneur, et les règles affichent complet
pendant que la donnée sort par la fenêtre.

Trois questions : une destination NOMMÉE est-elle joignable depuis un
conteneur, une destination HORS LISTE est-elle refusée, et ce refus survit-il
au redémarrage du moteur de conteneurs — qui écrit ses propres règles à son
démarrage.

**Le terrain est une instance Lima jetable**, et c'est le défaut. Le jeu de
règles se charge en `policy drop` sur output et forward dans les tables de la
machine qui l'accueille : sur l'hôte, une session ssh tombe avec le reste, y
compris celle qui lit la sortie. L'instance porte donc tout, l'hôte ne risque
rien, et `--detruire` la retire.

`--terrain hote` garde l'ancienne voie, pour une machine dont on a décidé
qu'elle est jetable. Elle demande un `OUI` tapé avant de charger, et **ce
refus arrête l'épreuve** : sans règles, les sondes mesurent une machine
ordinaire et rendent deux fois « passe », ce qui se lit comme une
confrontation concluante. `--dry-run` rend le fichier et ne charge rien.

**Ce qui la rendait non concluante était l'épreuve, pas la chaîne.** Elle
visait deux adresses de documentation, et ni l'une ni l'autre ne répond : les
deux sondes rendaient le même délai épuisé. Deux écouteurs RÉPONDENT
maintenant, à un adressage près identiques, sur un réseau séparé de celui du
sondeur pour que le trafic traverse forward. Le verdict est alors une
DIFFÉRENCE, qui se lit sans interprétation.

Les sorties, et le vocabulaire est clos : `0` l'épreuve est allée au bout,
`20` l'outillage manque et rien n'a été tenté, `30` quelque chose l'a arrêtée
avant qu'elle mesure — un refus de charger, des témoins qui ne répondent pas.
Confondre `0` et `30` ferait lire « concluant » sur une épreuve qui n'a rien
confronté.

```
./long_test/egress_confront.py                  # dans une instance Lima
./long_test/egress_confront.py --terrain hote   # ICI, et ça coupe la sortie
./long_test/egress_confront.py --dry-run        # ce qui serait fait
./long_test/egress_confront.py --detruire       # retirer le terrain
```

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

Une course réelle a besoin de `sudo` du début à la fin : chaque VM est
créée par `sudo deploy_qemu.py`, et détruite par `sudo -n virsh`. Soit
`virsh` et `deploy_qemu.py` sont permis sans mot de passe, soit une session
sudo reste ouverte toute la course. Une seule VM vit à la fois : quand une
VM survit à son défaire, même après `sudo -v`, la course s'arrête, marque
les systèmes restants `FAILED(previous-vm-still-up)` et rend 1 ;
`--detruire` la défait. `--garder` laisse chaque VM tourner, 4 Gio chacune :
l'associer à `--only`.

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
./long_test/mobile_sync.py --garder            # garder bases et serveurs
./long_test/mobile_sync.py --detruire          # supprimer gabarits et cache
```

Elle vérifie d'abord le dépôt mobile — absent, sans `node_modules`, Node
antérieur à 22, ou kit de test d'une autre API — et dit quoi faire. Le premier
passage construit un gabarit par version (quelques minutes) ; les suivants le
copient, et la suite entière prend une trentaine de secondes. Un rapport sans
test, ou sans test pour une version, échoue : un chemin mal résolu ne doit pas
passer pour une course verte.

`--appareil` joue quatre écrans sur le téléphone, contre les mêmes serveurs :
le sélecteur de cibles, le bandeau d'une date changée sur le serveur, la saisie
pendant un pull, et la note datée créée depuis le calendrier. Ils tournent
dans une app à part, `ca.erplibre.home.synctest`, construite par `-PsyncTest`
depuis un paquet de développement et effacée à chaque version ; l'app de
l'utilisateur n'est jamais touchée. Le téléphone doit être déverrouillé, le
débogage USB autorisé. Un échec garde une capture d'écran dans le répertoire
de la course, `cache/mobile_sync/runs/`.

Une course gardée par `--garder` est arrêtée et balayée par la course
suivante, ou par `--detruire`. Codes de sortie : 0 tout vert, 1 des tests
échouent, 2 un prérequis manque, 3 l'infrastructure a échoué.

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

## setops_banc.py — le moteur tient-il sur une grappe jetable ?

Le moteur Set-OPS se pilote depuis le menu de TODO, et ses gestes y sont gardés.
Rien ne dit qu'ils tiennent contre une vraie grappe, du gabarit doré au rasage.

**Le terrain se désigne, il ne se devine pas.** `deep_proxmox.py` sert au
développement ; le cas réel est une grappe qu'on possède. Le banc prend un
terrain en argument, pour que la même épreuve serve à la répétition puis au cas
réel — et il ne touche à aucun labo : il pose SON pont et SON utilisateur d'API,
et n'en modifie aucun.

**Un seul étage suffit**, et c'est le moins profond : un Proxmox imbriqué est un
Proxmox, et chaque étage de plus tourne 15 à 30 fois plus lentement. Le banc
éprouve le moteur, pas l'imbrication.

**Deux dépôts, pas un.** Le moteur joint sa grappe par la voûte d'un UNDERLAY,
chez l'hébergeur, et refuse sans le lien qui le désigne : un banc à un seul
dépôt ne peut donc pas matérialiser de VM. Le banc pose une paire de dossiers
frères, `SITE-…` pour la fabric et `OPS-…` pour le plan, et monte les deux par
les liens que le moteur lit PAR LEUR CHEMIN — son playbook ne regarde ni
`SETOPS_UNDERLAY` ni `SETOPS_INSTANCE`. Il refuse si l'un des deux noms est déjà
pris, lien brisé compris : ce lien est celui d'un exploitant, et le remplacer
dirigerait son geste suivant vers l'écosystème du banc, dont le rasage détruit
tout ce que l'inventaire nomme. Il pose aussi une clé de voûte par dépôt, et les
défait EN DERNIER : une clé ouvre la voûte qui porte le jeton, et c'est le jeton
qui joint la grappe.

**Le plan s'active chirurgicalement.** Le modèle livré déclare tous ses serveurs
`planifie`, et l'inventaire ne range parmi les actifs que ce qui porte
exactement `actif` : un plan recopié sans la bascule produit un inventaire sans
aucun hôte actif, et la matérialisation comme le rasage sortent alors à zéro
sans avoir rien fait — ce qui se lit comme une réussite. Le banc bascule un
attribut d'une ligne et rend le reste du fichier tel quel, commentaires
compris.

**Deux passes, et elles ne prouvent pas la même chose.** La première porte le
jeton par l'ENVIRONNEMENT, ce que le playbook du moteur accepte en repli : elle
valide la GRAPPE. La seconde le chiffre dans la voûte de l'écosystème de banc et
rejoue la boucle par les portes de TODO : elle valide LE CHEMIN DE TODO, dont
l'exécuteur ne transmet exprès aucun `PROXMOX_*`.

Codes de sortie, et le vocabulaire est clos : `0` l'épreuve est allée au bout,
`20` l'outillage manque et rien n'a été tenté, `30` quelque chose l'a arrêtée
avant qu'elle mesure, `40` la boucle est allée au bout — bâtie, déployée,
rasée — mais la recette d'acceptation du moteur, qui clôt sa reconstruction,
n'a pas tenu. La recette en échec est nommée ; un échec qui précède la marque
`=== ETAPE valider` du moteur est celui de la construction, et reste `30`.

**Un refus porte la CAUSE, et non la pile.** Quand un geste du moteur échoue,
chaque niveau de `make` empile son erreur par-dessus ; garder la fin de sa
sortie rend cette pile — « Error 2 » trois fois — et ne dit rien de la tâche qui
a échoué, coupant la cause en deux quand elle dépasse à peine la fenêtre.
Ansible imprime la sienne sur une ligne `fatal:`, et c'est elle que le banc
garde, coupée par la tête puisque le message d'un tel objet vient tôt. Là où il
n'y a pas de telle ligne — le refus d'un script — la queue est le bon repli, et
c'est elle qui est gardée.

**Chaque étape laisse sa sortie, verte ou rouge.** Une étape verte ne dit rien
d'elle-même, et ce qu'elle a fait n'existe qu'au moment où elle le fait : garder
la sortie du seul échec oblige à rejouer une boucle d'une heure pour répondre à
« qu'a-t-elle posé, au juste ». Le banc dépose donc un fichier par passe et par
cible sous `~/.erplibre/longtest/journal/`, écrasé à chaque lancement — le
nombre de fichiers suit le plan, jamais le nombre de séances, et un journal qui
s'accumule finit par n'être plus lu. Il dit où AVANT de partir, pas après,
puisque la boucle dure une heure. Le fichier est en `0600` dans un dossier en
`0700`, et le mode est RÉIMPOSÉ à chaque écriture, parce que le mode protège ce
que le banc n'a pas su nommer : il ne connaît que les secrets QU'IL a posés, et
une liste de valeurs à retirer est par construction incomplète. Le jeton qu'il
connaît est retiré aussi — les deux défenses se cumulent, elles ne se
remplacent pas. Un journal perdu ne perd pas le lancement : on le dit, et
l'étape continue.

**Ce qui est posé aujourd'hui, ce sont les DÉCISIONS, et elles sont toutes
gardées** — préalables dits avant toute création, terrain, pont libre, forme du
jeton, ordre de la défaite, empreinte. Les verbes qui créent exigent une grappe
pour être prouvés : un lancement réel refuse en le disant, plutôt que d'exécuter
du code que rien n'a vérifié.

Le menu des épreuves longues le propose aussi, et la confirmation vient du
même endroit que pour les autres : le plan ne demande rien, puisqu'il ne crée
rien, et une invite qu'on apprend à confirmer sans lire ne protège plus rien le
jour où elle compte. Le terrain s'y NOMME — le banc déduit le dernier étage posé
par le labo, ce qui sert à la répétition, là où une grappe qu'on possède se
désigne.

```
./long_test/setops_banc.py --dry-run          # le plan, rien de créé
./long_test/setops_banc.py --detruire         # défaire ce qui a été posé
./long_test/setops_banc.py --terrain <alias>  # une grappe qu'on possède
./long_test/setops_banc.py --passe env        # jeton par l'environnement
./long_test/setops_banc.py --batir-gabarit     # bâtir le gabarit s'il manque
./long_test/setops_banc.py --planifier 02:30   # chaque nuit, minuteur
./long_test/setops_banc.py --rapport           # le rapport du dernier lancement
./long_test/setops_banc.py --deplanifier       # retirer le lancement de nuit
./long_test/setops_banc.py --garder-la-flotte  # la dernière passe laisse sa flotte debout
./long_test/setops_banc.py --erplibre ssh      # ajouter l'hôte ERPLibre (P14)
```

**Le secret du jeton ne traverse que la mémoire.** La grappe ne l'affiche qu'une
fois, à sa création, et jamais plus. Il ne va qu'à deux endroits — l'environnement
d'un geste, ou l'outil qui le chiffre, atteint par l'entrée standard — et nulle
part ailleurs : écrit en clair puis chiffré, il resterait dans les blocs libérés
et dans toute sauvegarde prise entre les deux gestes. Ce que le banc affiche ou
journalise est expurgé d'abord, et la ligne de commande ne le porte jamais — une
ligne de commande se lit dans la table des processus, par n'importe quel compte.

**Les secrets du locataire se forgent, ils ne se demandent pas.** Le modèle de
base du moteur n'en déclare aucun, et chacun de ses rôles assertionne le sien
non vide : le déploiement s'arrête sur le nom d'un secret sans dire qui aurait
dû le poser. Le banc les forge et les scelle dans la voûte du LOCATAIRE, qui
n'est pas celle de l'hébergeur — la seconde porte le jeton et l'emporte là où
les deux sont lues, la première porte ce qu'exigent ses rôles et ne sort pas de
son dépôt. Une FORME se forge, pas une longueur : l'assertion ne mesure qu'une
longueur, si bien qu'une chaîne au hasard là où un rôle présente une clé ssh la
passe et échoue trois rôles plus loin, sur un message qui parle du format de la
clé et jamais de sa source. Une forme que le banc ne sait pas forger le fait
refuser EN LA NOMMANT, plutôt que sceller au hasard.

**Un pont conscient des VLAN sépare, il ne route pas.** Les hôtes du locataire
démarrent avec une carte étiquetée dans un domaine de diffusion où aucune adresse
ne répond : leur passerelle reste muette, ils ne joignent que leurs voisines de
la même étiquette, et la panne ressemble à un pare-feu. Le banc pose donc une
interface ROUTÉE par zone, et il ne calcule pas lesquelles — le moteur dérive
l'étiquette et la passerelle de chaque zone du seul index du plan, et le banc les
LIT dans l'inventaire généré. Une seconde dérivation écrite dans le banc
divergerait de la sienne le jour où sa règle change, et le banc routerait alors
des domaines où personne n'habite. Un hôte à qui manque l'une des trois valeurs
fait refuser toute la lecture : router une zone sur deux laisse la moitié de la
flotte injoignable, et rien dans l'inventaire ne dit laquelle.

**La strophe du pont est jugée avant toute création, parce qu'elle seule dit
ce qu'un redémarrage ramène.** La pose rejoue `ifup` ou son repli à chaque
lancement, et le pont monte pour CETTE exécution ; mais elle n'écrit jamais
par-dessus une strophe déjà déclarée. Une strophe à qui manque l'adresse,
l'adresse matérielle fixe ou le filtrage des VLAN survit donc à tous les
lancements, et refait tomber le pont au redémarrage suivant du terrain. Une
strophe pas encore déclarée passe : la pose l'écrira. Une fois posé, le pont
doit aussi PORTER son adresse et son adresse matérielle, pas seulement être
debout et filtrant — `ifup` peut rendre 0 en le laissant sans adresse, et le
repli avale l'échec d'un `ip addr add`.

**Le gabarit doré est exigé après la pose, et le banc ne le bâtit que sur
demande et sur absence.** La
procédure du moteur l'installe depuis l'ISO exprès : `genericcloud` est livrée
configurée pour le chipset PCI hérité, et la convertir après coup ne change pas
un réglage — elle remplace le matériel virtuel sous un système qui croit
connaître le sien. Les noms d'interfaces prédictibles dérivent du chemin PCI,
donc la machine perd son réseau ; les chemins de disques bougent ; et chacune des
pannes qui suivent ressemble à autre chose qu'à sa cause. Une machine naît `q35`
ou ne le sera jamais proprement. Le banc MESURE donc : une VM du nom déclaré
est-elle là, est-elle convertie en modèle, et porte-t-elle le matériel que la
procédure exige — la vérification même que la procédure appelle « le dernier
moment où la correction est gratuite ». Une clé absente compte comme non
conforme, la configuration n'imprimant que ce qui diffère du défaut et les
défauts étant justement ce que la procédure refuse. Chaque refus nomme la
procédure : un gabarit présent mais faux ne se répare pas par le banc, il se
réinstalle.

Avec `--batir-gabarit`, un gabarit ABSENT se bâtit sans écran :
debian-installer amorcé directement par son noyau et son initrd, ses réponses
glissées DANS l'initrd, et la VM naît `q35` avec OVMF. Cloud-Init lui donne
ensuite le compte et la clé dont chaque clone hérite — le moteur n'en pose
aucun au clonage. Avant le nettoyage du moteur, le banc constate ce que la
procédure fait vérifier avant la remise — une racine ext4 seule, aucun
échange, un amorçage EFI, les paquets par lesquels le moteur prend le relais —
et, avant la conversion, le matériel virtuel. Il ne joue ni `preparer-modele`
ni `verifier-modele` du moteur : le premier exige un serveur d'artefacts et un
résolveur que le plan du site du banc ne déclare pas, et le second juge ce que
le premier a posé. Une fabrication manquée retire son ébauche, une VM du nom
du gabarit qui n'est pas un modèle faisant refuser chaque lancement suivant ;
le nom est vérifié d'abord, et un modèle n'est jamais retiré. Ce qui a été
bâti est ensuite mesuré par le même lecteur qu'un gabarit bâti par
l'exploitant, jamais sur la parole de la fabrication.

Il est exigé APRÈS la pose du site, et non parmi les préalables, parce que le
gabarit est un artefact DU site : la préparation que le moteur lui applique
réclame un serveur d'artefacts et un résolveur que le plan du SITE déclare, et
le site n'existe qu'une fois posé. L'exiger avant refuserait au premier tour ce
que ce tour est seul à rendre possible. L'état est RELU sur la grappe à ce
moment-là, jamais repris d'une mesure d'avant-pose — entre les deux,
l'exploitant a pu le bâtir. Un refus y laisse la pose en place, que `--detruire`
reprend, et rend « non concluante » plutôt que « rien n'a été tenté » : c'est la
boucle qui n'a pas joué.

Le placement du locataire — le fichier que le clonage lit pour savoir OÙ il se
pose — nomme le VMID du gabarit, et s'écrit donc au même moment. Un VMID pris
ailleurs, le premier LIBRE de la plage par exemple, est libre PRÉCISÉMENT parce
que le gabarit occupe celui d'avant ; le moteur refuse alors sur « aucun nœud ne
détient le gabarit », et rien ne dit que le numéro venait de là.

**Le terrain se joint par un compte ordinaire, et cela décide de tout.** Les
outils d'un hyperviseur vivent dans `/usr/sbin`, que le PATH d'une session ssh
non interactive ne porte pas, et son démon de grappe ne parle qu'à root. Jouée
sans élévation, une commande ne dit pas « refusé » : elle dit « commande
introuvable », ou se plaint de son canal de communication — un diagnostic qui
envoie chercher un démon en panne là où il n'y a qu'un compte sans droits. Le
banc mesure une fois si la session est déjà root et si `sudo` répond SANS mot de
passe : une session sans terminal ne peut pas en taper un, et un sudo interactif
n'échoue pas, il ATTEND jusqu'à la borne. Chaque commande porte ensuite cette
décision, et l'exécuteur refuse de rien jouer sans elle.

**La boucle est celle du moteur, pas une recomposition de ses morceaux.**
`reconstruire` enchaîne les flux, la création de la flotte, l'attente,
l'amorçage du socle puis le déploiement par couches. L'ordre y compte : sans les
flux D'ABORD, le dossier des règles dérivées est vide et le socle pose un
pare-feu en refus par défaut SANS AUCUNE RÈGLE — la flotte monte, ssh répond
depuis l'administration, et tout le reste est mur, une panne qui ne se voit ni à
la création ni dans un code de retour. Le banc appelle donc la cible et lit son
verdict ; il ne réordonne pas les étapes, ce qui est la façon de laisser tomber
celle-là le jour où le moteur en ajoute une.

**La recette d'acceptation est rejouée après une première sauvegarde.**
`reconstruire` se clôt sur la recette d'acceptation du moteur, qui restaure un
instantané de chaque hôte sauvegardé — et une flotte qui vient de naître n'en a
aucun, son minuteur ne passant que la nuit. Le banc AJOUTE donc deux cibles du
moteur après elle, sans rien retirer : `sauvegarder-maintenant`, puis
`valider`. La recette rejouée juge la même flotte plus complètement ; quand elle
tient, elle remplace l'échec de recette d'avant, qui reste affiché. Pour qu'elle
ait de quoi juger, le banc ajoute une cible de sauvegarde (`backup-01`, l'hôte
que `client_backup` vise) et la moitié publique de la clé de sauvegarde qu'il
forge, et donne à son compte d'amorçage le nom de la boîte où la recette du
courriel écrit — le seul compte de personne que le moteur crée. La restauration
d'une incarnation précédente reste coupée : la flotte du banc naît toujours
neuve. Le rapport que la cible de sauvegarde envoie à la supervision l'est
aussi, le banc n'en posant pas : la recette rejouée restaure elle-même un
instantané, ce qui est plus fort que relire des métadonnées. Enfin, le banc
active le TLS de la remise interne du côté de l'émetteur, comme le pose un
locataire dans ses `group_vars` : le magasin l'exige sur son port LMTP, le
modèle livré ne le pose pas, et sans lui aucun message n'atteint une boîte.

**Le banc expose une identité fédérée, pour que la recette HTTPS juge quelque
chose.** Le modèle livré n'expose aucune application : la recette lit les hôtes
virtuels que sert l'edge, n'en trouve aucun sous le domaine interne, et passe
sur une liste vide. Le banc ajoute donc Keycloak, le service que toute
application exposée suppose, exposé lui-même par l'edge sous le domaine
interne, fédéré à l'annuaire que le modèle porte déjà, et placé dans la zone de
l'annuaire. Sa base PostgreSQL vit sur le même hôte, déclarée comme le rôle la
résout, et le serveur de bases accepte le supernet du locataire — le réseau par
défaut du rôle ne le contient pas. Sur le même hôte, le banc expose une forge
Forgejo déclarée cliente OIDC de l'identité : en SQLite, le contrat de
dépendances du moteur ne lui demande que l'edge, que le modèle porte déjà. La
taille de l'hôte est plafonnée à deux cœurs et 4 Gio : le moteur somme les
cœurs des rôles d'un hôte, et les cinq qu'il dériverait dépassent tout un
terrain imbriqué. Les validateurs du plan du moteur, et sa preuve que chaque
adresse de retour OIDC vise un nom exposé, jugent ce que le banc écrit. Enfin,
tout hôte qui détient un état porte `client_backup`, l'annuaire compris : le
moteur le prouve du plan, et la recette rejouée restaure chacun — pour
l'annuaire, elle vérifie aussi que le LDIF restauré se rejoue. Une recette
verte ne suffit pas : le moteur répond « sans objet » ou « à confirmer » quand
il ne peut pas conclure, ce qui est juste chez un exploitant, pas sur une
flotte que le banc vient de faire naître avec tout ce que ces contrôles
demandent. Le banc exige donc « OK » des verdicts HTTPS, d'identité, des
clients OIDC et du compte de l'annuaire — ceux que la recette du moteur sait
rendre —, et un verdict absent compte comme une recette non tenue.

**Le banc ajoute l'observabilité, pour que la recette des métriques juge
chaque cible.** Prometheus, Loki et Grafana partagent un hôte, plafonné à deux
cœurs et 3 Gio : Prometheus n'accepte que la boucle locale, d'où le Grafana
co-localisé le lit. Leur présence active l'exportateur de métriques et l'agent
de journaux sur chaque hôte, et Grafana est exposé par l'edge comme second
client OIDC de l'identité — le fichier des clients dérive désormais du
registre, un par application exposée dont le rôle nomme un client OIDC.
Prometheus relève l'exportateur d'un rôle dès que son groupe est au plan,
alors que le rôle ne le pose que si son secret existe : le banc scelle ce
secret, sans quoi la cible reste éteinte. Le banc exige « OK » de chaque
verdict que la recette du moteur déclare. Enfin, la flotte parle TLS de bout
en bout comme celle d'un locataire réel : la base, les métriques et les
journaux basculent par paires, les deux bouts d'un lien ensemble — un bout
seul parle en clair à l'autre, qui attend une poignée de main.

**Le banc ajoute la supervision, pour que les rapports de santé soient jugés
aussi.** Icinga, sa console web et la passerelle d'identité devant la console
partagent l'hôte de l'observabilité : la console écoute sur le port de
l'identité, et seul Icinga ajoute le dépôt de paquets qu'elle exige. Leur
présence active le rapport de santé sur chaque hôte et rend au dépôt de
sauvegarde le rapport à la supervision. Chaque secret que lisent les rôles du
plan est scellé — un secret absent fait rarement échouer son rôle, il fait
échouer la première connexion. Pour tenir sur un terrain imbriqué, tout hôte
qui ne déclare pas sa mémoire est ramené au plancher du moteur : il dérive une
marge de 20 % au-dessus de la somme des rôles d'un hôte, et sur un terrain qui
porte toute la flotte, ces marges s'additionnent. Et rien n'est repris : le
plancher de ballon de chaque hôte (`memoire_min`) vaut sa mémoire. Un tel
terrain passe le seuil où Proxmox reprend la mémoire de ses invités ; ses pages
géantes ne lui en rendent presque rien, et l'invité garde une fraction de la
sienne.

**Chaque passe prouve la reprise après sinistre.** Une fois la recette
rejouée tenue, le banc sauvegarde, rase chaque hôte sauf la cible des
sauvegardes, et reconstruit avec la restauration active. La cible des
sauvegardes est gardée parce que son dépôt EST la donnée : rasée puis
redéployée la première, elle répondrait « aucun dépôt », que le moteur lit
comme une première vie, et tout reviendrait vide sans échec. Le moteur juge,
le banc exige : chaque jeu doit dire `restaure`, chaque témoin IDENTIQUE ou
CONFORME, et la racine de l'autorité de certification garder son empreinte —
« sans objet » n'est pas une reprise. La restauration revient à faux quoi
qu'il arrive, et la recette est rejouée sur la flotte restaurée.

**Le banc tourne sans qu'on le regarde.** Un lancement réel refuse pendant
qu'une autre épreuve longue tourne : deux lancements poseraient le même pont
et raseraient la même flotte. Chaque lancement dépose `banc-rapport.txt` à
côté des journaux de ses étapes — ses bornes horaires, son code, chaque
verdict de chaque passe, et la fin de sa sortie, qui porte la cause —, si bien
qu'un lancement de nuit se relit le matin par `--rapport`. `--planifier HH:MM`
pose un minuteur systemd de session qui lance le banc chaque nuit avec
`--batir-gabarit`, sur le terrain figé à la planification ; de session, parce
que le banc tourne avec les clés et les voûtes de l'exploitant. Sans
`loginctl enable-linger`, il ne tourne que pendant une session ouverte, et ce
choix reste à l'exploitant.

**La flotte vit derrière le terrain, donc le banc tend le saut à ssh.** Ses
adresses sont celles du réseau interne que le banc a posé, et la station n'y
route pas : l'attente qui interroge la flotte jouerait sa borne entière puis la
déclarerait injoignable, alors qu'elle répond et que le terrain la joint. Le
saut se pose dans `ANSIBLE_SSH_ARGS`, AJOUTÉ aux `ssh_args` que la configuration
du moteur déclare — lus chez lui, jamais recopiés ici, parce que poser le seul
saut perdrait sa restriction aux clés et qu'un hôte qui demanderait un mot de
passe tiendrait la borne au lieu d'échouer tout de suite.

L'amorçage dérive SES hôtes du plan — l'autorité de certification d'abord, puis
ce qui s'enrôle auprès d'elle — et le banc lit cette liste au lieu d'en écrire
une. Deux hôtes du modèle livré sont donc activés, et le reste de la flotte
demeure planifié : `reconstruire` ne crée que les VM des hôtes ACTIFS.

**Le banc déclare le résolveur d'amorçage, parce que le modèle n'en déclare
aucun.** La capture du gabarit VIDE `/etc/resolv.conf` ; le socle l'écrit au
déploiement depuis l'intrant `dns_amorcage`, avant le premier `apt`. Sans cet
intrant la tâche est sautée, et le cache apt échoue ensuite sans un mot sur le
nom qu'il n'a pas résolu. Le banc lit l'adresse par laquelle le terrain
lui-même résout — LA BOUCLE EXCLUE, l'adresse d'un résolveur local renvoyant la
flotte vers elle-même — et la déclare dans un fichier de group_vars qui est le
sien, numéroté après celui du modèle pour ajouter au lieu de réécrire.

Le plan annonce ce que chaque étape coûte, et **dit quand une durée n'est
qu'annoncée** : ~30 s pour le pont, ~10 s pour le jeton, ~25 min pour le gabarit
doré quand il est bâti (~5 s pour le mesurer sinon), puis par passe ~5 s pour chacun des deux gestes d'inventaire — les deux
chronométrés — et, encore à relever, ~45 min pour la reconstruction et ~2 min
pour le rasage. Un plan qui donnerait les deux du même ton promettrait un temps
que personne n'a chronométré.

## Partir d'un hôte qu'on possède déjà

Les trois scripts acceptent `--hote`. Créer une VM de tête pour héberger un
hyperviseur qu'on a sous la main coûte cinq minutes *et* un étage
d'imbrication — donc de la lenteur, puisque c'est justement elle qu'on mesure.

```
./long_test/deep_proxmox.py --hote root@203.0.113.5      # un Proxmox existant
./long_test/deep_qemu.py --hote erplibre@203.0.113.7     # un hôte libvirt existant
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