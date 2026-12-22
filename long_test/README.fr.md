
# long_test — des tests qui créent de vraies machines

Ce ne sont pas des tests unitaires. Ils créent des machines virtuelles, y
installent des systèmes, et durent des heures. Ils vivent ici et **non** dans
`test/`, que le lanceur unitaire balaie : `./script/test/run_unit_test.sh`
doit rester lançable en quelques secondes, sur n'importe quelle machine, y
compris sans virtualisation.

Ils se lancent depuis le menu — `TODO › Execute › Test › Tests longs` — ou
directement.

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

Le clone vient du dépôt **publié**, sur la branche demandée (`develop` par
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
   que journald écrive), l'extension reste ACTIVE, et une seconde exécution
   ne change rien, unité et réglages compris ;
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

## qemu_web_access.py — l'accès web de production tient-il de bout en bout ?

Deux VM Ubuntu 24.04, Odoo 18.0, case Production cochée : l'une en
**HTTPS auto-signé**, l'autre en **HTTP (TLS terminé ailleurs)**, en
parallèle quand l'hôte les tient ensemble (RAM, disque, un cœur par vCPU),
l'une après l'autre sinon. Let's Encrypt exige un domaine public : il n'est
éprouvé que par ses refus — domaine ou courriel manquant ou invalide, un
domaine sur deux VM —, qui passent par `_qemu_run_spec` sans rien créer.

Chaque VM prend le chemin du menu : la spec a la forme qu'écrivent la CLI
et le formulaire, la création est la ligne de `_qemu_deploy_parts_for` sous
`sudo -n`, et l'installation est la commande de
`_qemu_erplibre_remote_cmd`, envoyée en un argument ssh. Seule
l'orchestration est au test.

**Ce qui est éprouvé est le code de l'hôte.** L'invité clone `--branche`
depuis le dépôt public : la branche courante quand origin la porte,
`develop` sinon, et le plan nomme le commit publié. La commande générée et
le kit nginx qu'elle porte viennent de ce checkout, poussé ou non ;
`run.sh`, `generate_config.sh` et le Makefile viennent de la branche
publiée.

Le verdict est ce que nginx et Odoo répondent, vu de l'hôte. Auto-signé :
`https://<ip>/web/login` rend 200, `http://<ip>/` redirige vers https, le
certificat servi porte le nom d'hôte en CN et l'adresse en
subjectAltName, la clé est 0600 et à root, `config.conf` porte
`proxy_mode`, l'unité et le processus Odoo portent `--proxy-mode`, Odoo
répond toujours sur :8069, et `/websocket` mène au port qu'implique
`config.conf` et répond 101 à une poignée de main : tout autre statut, un
400 ou un 426 compris, est un échec. HTTP : `http://<ip>/web/login` rend 200, et le
`X-Forwarded-Proto` d'un proxy TLS d'amont atteint Odoo.

Le mode proxy se prouve par `web.base.url` d'une base sonde : Odoo l'écrit
à chaque connexion d'un administrateur, d'après l'URL qu'il croit servir.
Remise à une valeur fausse avant chaque connexion (une remise qui ne
répond pas `UPDATE 1` fait échouer le contrôle), elle vaut ensuite
`https://<ip>` derrière le certificat, `http://<ip>` en HTTP sans en-tête,
et `https://<ip>:18480` avec `X-Forwarded-Proto: https` et un Host à port.
Les redirections ne prouvent rien ici : Odoo 18 les rend relatives.

La VM auto-signée passe ensuite la ligne de mise à jour de son guide de
connexion (`git pull && make install_odoo_18` dans `/opt/erplibre`), puis
`script/generate_config.sh`, qui réécrit `config.conf` sans `proxy_mode` ;
après un redémarrage du service, le processus garde `--proxy-mode` et
`web.base.url` revient en https.

```
./long_test/qemu_web_access.py                        # deux VM
./long_test/qemu_web_access.py --dry-run              # le plan, rien de créé
./long_test/qemu_web_access.py --modes http           # une VM
./long_test/qemu_web_access.py --mise-a-jour config   # sans le make, config seule
./long_test/qemu_web_access.py --garder               # garder les VM
./long_test/qemu_web_access.py --detruire             # défaire la dernière course
```

Il demande `sudo` sans mot de passe pour toute la course (les VM avancent
dans des fils, sans terminal), `/dev/kvm`, `openssl`, `virsh` et une clé
ssh. Une VM en échec reste debout pour être inspectée, et la course dit
comment la `--detruire` ; une course réussie retire ses VM, sauf
`--garder`. Chaque VM a son journal, chaque commande avec sa réponse, dans
le dossier de la course.

## install_tryton.py — une VM Tryton s'installe-t-elle, et tient-elle, en développement et en production ?

Trois VM amd64, profil Tryton 8.0 : Debian 13 et Ubuntu 24.04 en
développement (case Production décochée), et Ubuntu 24.04 en production
avec l'accès web « HTTPS auto-signé ». Elles tournent en parallèle quand
l'hôte les tient toutes (RAM, disque, un cœur par vCPU), l'une après
l'autre sinon. Les systèmes que
Tryton refuse — Fedora, Arch, NixOS, Debian 12, Ubuntu 22.04, Debian 13
en arm64 — ne sont éprouvés que par leurs refus : chacun passe par
`_qemu_run_spec`, qui doit s'arrêter sur la raison du `distro_refusal` du
descripteur sans rien créer ; Debian 13 et Ubuntu 24.04 doivent être
reçues.

Chaque VM prend le chemin du menu : la création est la ligne de
`_qemu_deploy_parts_for` sous `sudo -n`, avec `--app tryton` et le clone de
développement `~/git/erplibre` (en production : `/opt/erplibre` et
`--web-access selfsigned`), et l'installation est la commande de
`_qemu_erplibre_remote_cmd`, envoyée en un argument ssh ; en production,
elle porte la commande de production du descripteur (`--mode prod --web
proxy`) puis nginx. Les sondes sont celles du suivi : `guest_probe_argv`
dans l'invité, la page qu'ouvre `web_target` — le tunnel de
`guest_tunnel_argv` depuis le port local 18000 en développement,
`https://<adresse>/` en production —, `restart_cmd_for` et la
`credentials_cmd` du descripteur.

**Ce qui s'exécute dans la VM vient de la branche publiée.** L'invité
clone `--branche` depuis le dépôt public — la branche courante quand origin
la porte, `develop` sinon — : `install_native.py`, `run.py` et
`demo_data.py` sont donc ceux du commit publié ; le plan le nomme, et
avertit quand le HEAD local ou `script/tryton/` en diffèrent. Seules la
commande générée, le kit nginx qu'elle embarque et les sondes viennent de
ce checkout.

Le verdict, par VM : l'installation rend 0 ; la sonde du descripteur
répond ; la page de sao passe par la voie du suivi (200 et la signature de
sao) ; JSON-RPC `common.db.list` nomme la base de l'instance et
`common.db.login` d'`admin` y réussit, avec le mot de passe lu par
`credentials_cmd`, jamais affiché ni écrit au journal ou au rapport ; la
société est en CAD, les taxes de `demo_data.TAXES` existent à leur taux
(5 % et 9,975 %), chacune sur son propre compte (`demo-taxes-comptes` :
6.3.12 et 6.3.13) et sur deux comptes distincts
(`demo-taxes-comptes-distincts`), le compte de charges par défaut des
catégories est 5.1.1, un compte de charges du compte de résultat
(`demo-compte-charges` : le plan donne aussi le type « Dépenses » à 2.2.1,
un passif), un exercice couvre la date du jour.

En développement, l'unité systemd utilisateur est activée et active, et
linger est posé. En production, les trois unités du système sont
activées et actives (contrôles `trytond-*`, `trytond-cron-*`,
`trytond-worker-*`) : `erplibre-tryton-tryton.service` (gunicorn),
`…-cron.service` et `…-worker.service` ; `https://<adresse>/` sert sao, `http://<adresse>/` y redirige en
301, gunicorn ne répond pas sur l'adresse de la VM, le certificat servi
porte le nom d'hôte en CN et le nom et l'adresse en subjectAltName, et sa
clé est en 0600 et à root.

Les outils d'exploitation tournent ensuite dans l'invité, depuis son
clone : `backup.py create` écrit une archive (`sauvegarde`), `backup.py
restore --force` la remet sur l'instance (`restauration`), puis la sonde,
sao et la connexion doivent répondre comme avant, et `doctor.py` rendre 0
(`bilan-doctor`). Ils viennent du commit publié comme le reste : le plan
avertit quand il ne les porte pas.

La relance du suivi doit laisser le serveur répondre, et
`restart-relance-vraiment` compare le PID principal du serveur avant et
après : il échoue quand la commande de relance laisse le même processus ;
en production, `restart-relance-cron-worker` exige de même de cron et du
worker. La commande est `run.py restart` (`systemctl --user restart` en
développement, `sudo systemctl restart` des trois unités en production),
qui remplace les processus même quand le serveur répond déjà. Un
redémarrage de l'invité doit ramener la sonde, les unités et la connexion
(en HTTPS en production).

Le tunnel de développement prend le port local 18000, celui du suivi : une
VM de développement à la fois, et la course refuse de partir quand quelque
chose y écoute déjà. La VM de production n'ouvre aucun tunnel : une
course d'`ubuntu2404-prod` seule n'a pas besoin de ce port.

```
./long_test/install_tryton.py                         # trois VM
./long_test/install_tryton.py --dry-run               # le plan, rien de créé
./long_test/install_tryton.py --cibles debian13-dev   # une VM
./long_test/install_tryton.py --cibles ubuntu2404-prod  # la production seule
./long_test/install_tryton.py --sequentiel            # une VM après l'autre
./long_test/install_tryton.py --garder                # garder les VM
./long_test/install_tryton.py --detruire              # défaire la dernière course
```

Il demande `sudo` sans mot de passe pour toute la course, `/dev/kvm`,
`virsh` et une clé ssh. Une VM en échec reste debout pour être inspectée,
et la course dit comment la `--detruire` ; une course réussie retire ses
VM, sauf `--garder`. Chaque VM a son journal dans le dossier de la course.

## install_erpnext.py — une VM ERPNext s'installe-t-elle, et tient-elle, en développement et en production ?

Trois VM amd64, profil ERPNext 16 : Debian 13 en développement sans
application optionnelle, Ubuntu 24.04 en développement avec hrms, crm et
payments cochées, et Ubuntu 24.04 en production avec l'accès web « HTTPS
auto-signé ». Chaque VM reçoit le `min_ram_mb` du descripteur (4096 Mo),
si bien que `raise_app_ram` n'a rien à relever, et le menu ajoute à ses
20 Go de disque la marge d'ERPLibre et les 15 Go du descripteur. Elles
tournent en parallèle quand l'hôte les tient toutes (RAM, disque, un cœur
par vCPU), l'une après l'autre sinon. Les systèmes qu'ERPNext refuse —
Fedora, Arch, NixOS, Debian 12, Ubuntu 22.04, Debian 13 en arm64 — ne sont
éprouvés que par leurs refus, par `_qemu_run_spec`, sans rien créer ;
Debian 13 et Ubuntu 24.04 doivent être reçues.

Chaque VM prend le chemin du menu, celui d'`install_tryton.py` : les deux
partagent `long_test/lib_erp_vm.py` (spec, ligne de création, commande
d'installation, nom des VM, disposition sur l'hôte, refus des systèmes,
prérequis, défaire, la course elle-même), et ce test reprend la machinerie
de VM de Tryton : la ligne de création de
`_qemu_deploy_parts_for` avec `--app erpnext`, la commande d'installation
de `_qemu_erplibre_remote_cmd` (en production `--mode prod --web proxy`
puis nginx), les applications cochées portées par la commande du
descripteur (`--apps hrms,crm,payments`). Les sondes sont celles du
suivi : la sonde de l'invité, la page qu'ouvre `web_target` — le tunnel
depuis le port local 18800 en développement, `https://<adresse>/` en
production —, `restart_cmd_for` et la `credentials_cmd` du descripteur. Ce
qui s'exécute dans la VM vient de la branche publiée ; le plan nomme son
commit et avertit quand le HEAD local ou `script/erpnext/` en diffèrent.

Le verdict, par VM : l'installation rend 0 ; la sonde du descripteur
répond ; le serveur socketio répond à la poignée de main Engine.IO dans
l'invité ; par la voie du suivi, `frappe.ping` rend `pong`, `/assets` sert
une image de frappe, et `/api/method/login` d'`Administrator` réussit avec
le mot de passe lu par `credentials_cmd`, jamais affiché ni écrit au
journal ou au rapport. Sous cette session, l'API REST lit les réglages du
système (Canada, langue fr, CAD), la société de démonstration (CAD,
Canada), un exercice qui couvre la date du jour, le modèle de taxes de
vente de `demo_data` — TPS 5 % et TVQ 9,975 %, chacune sur son propre
compte de taxe (`demo-taxes-comptes`) et sur deux comptes distincts
(`demo-taxes-comptes-distincts`) — et les applications installées sur le
site : frappe, erpnext et exactement celles cochées (`apps-installees`).
socketio, là où le bureau le joint — le port local 9000, que le tunnel du
suivi mène, en développement ; `/socket.io` de nginx en production —
accepte la poignée de main Engine.IO (`socketio-poignee`), puis la
connexion à l'espace du site sous la session d'Administrator
(`socketio-espace`).

En développement, l'unité systemd utilisateur est activée et active, et
linger est posé. En production, les sept unités du système (gunicorn,
socketio, deux ouvriers, le planificateur, deux redis) sont activées et
actives ; `http://<adresse>/` redirige en 301 vers `https://<adresse>/`,
ni gunicorn (8000) ni socketio (9000) ne répondent sur l'adresse de la VM,
le certificat servi porte le nom d'hôte en CN et le nom et l'adresse en
subjectAltName, sa clé est en 0600 et à root.

Les outils d'exploitation tournent ensuite dans l'invité, depuis son
clone : `backup.py create` écrit une archive (`sauvegarde`), `backup.py
restore --force` la remet sur l'instance (`restauration` : sauvegarde de
sûreté, `bench restore`, `bench migrate`, mot de passe d'Administrator
reposé), puis la sonde, la page et la connexion doivent répondre comme
avant, et `doctor.py` rendre 0 (`bilan-doctor`). Ils viennent du commit
publié comme le reste : le plan avertit quand il ne les porte pas.

La relance du suivi (`run.py restart`) doit laisser le site répondre et
remplacer le processus principal de chaque unité
(`restart-relance-vraiment`, et `restart-relance-autres-unites` en
production). Un redémarrage de l'invité doit ramener la sonde, les unités
et la connexion. La mémoire et le disque occupés après l'installation et
après le redémarrage vont au rapport (`ressources`) : les premières
mesures de ce qu'une VM ERPNext demande.

```
./long_test/install_erpnext.py                         # trois VM
./long_test/install_erpnext.py --dry-run               # le plan, rien de créé
./long_test/install_erpnext.py --cibles debian13-dev   # une VM
./long_test/install_erpnext.py --cibles ubuntu2404-prod  # la production seule
./long_test/install_erpnext.py --sequentiel            # une VM après l'autre
./long_test/install_erpnext.py --garder                # garder les VM
./long_test/install_erpnext.py --detruire              # défaire la dernière course
```

Il demande `sudo` sans mot de passe pour toute la course, `/dev/kvm`,
`virsh` et une clé ssh ; une VM de développement demande les ports locaux
18800 et 9000 libres (la page et socketio). La relance attend l'arrêt de
l'unité la plus lente, le `TimeoutStopSec` de l'ouvrier long, puis le ping.
Une VM en échec reste debout pour être inspectée ; une course
réussie retire ses VM, sauf `--garder`. Chaque VM a son journal dans le
dossier de la course.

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