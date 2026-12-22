
# QEMU/KVM — Déploiement de VM Linux

`deploy_qemu.py` déploie une VM Linux (libvirt/KVM) à partir d'une image
cloud officielle, via `qemu-img` + `cloud-init` + `virt-install`. Choisissez
la distribution avec `--distro` (`ubuntu` par défaut, puis `debian`,
`fedora`, `almalinux`, `rocky`, `opensuse`, `arch`, `nixos` et `proxmox`) et
la version avec `--version` ; `--list-images` affiche tout le catalogue avec
les specs minimales. Il :

1. **Télécharge lui-même l'image cloud** (mise en cache, sans double
   téléchargement).
2. La convertit en un disque de travail qcow2 dédié et le redimensionne.
3. Génère `user-data` / `meta-data` et construit le `seed.iso` (cloud-init).
4. Lance `virt-install` en important le disque + le seed en CD-ROM.
5. Attend le bail DHCP et affiche la commande SSH.

## Prérequis

- Un hôte disposant de KVM (bare-metal ou virtualisation imbriquée activée).
- Les droits `sudo` (le déploiement écrit dans `/var/lib/libvirt/images` et
  pilote libvirt).

## Installation

Le script **installe automatiquement les composants manquants** : au premier
lancement, il détecte votre gestionnaire de paquets (apt / dnf / pacman /
zypper / brew), liste les composants absents (les outils clients, **ainsi que
le démon libvirt et l'émulateur QEMU système**), demande confirmation, les
installe avec `sudo`, puis active et démarre `libvirtd`. Utilisez `-y` pour
accepter automatiquement ou `--no-install-deps` pour désactiver ce
comportement.

Pour tout installer manuellement sur Ubuntu/Debian (pile KVM complète
recommandée) :

```bash
sudo apt install qemu-utils virtinst libvirt-clients cloud-image-utils \
    libvirt-daemon-system qemu-system-x86
sudo systemctl enable --now libvirtd
sudo usermod -aG libvirt,kvm "$USER"   # re-login / reconnectez-vous
```

`libvirt-daemon-system` fournit le démon `libvirtd` (et le socket
`/var/run/libvirt/libvirt-sock`) et `qemu-system-x86` l'émulateur — sans eux
`virt-install` échoue avec *« Failed to connect socket to
'/var/run/libvirt/libvirt-sock' »*. Le script les installe et les démarre pour
vous ; cette commande manuelle n'est utile que si vous préférez préparer
l'hôte vous-même ou utiliser `--no-install-deps`.

## Utilisation

Forme la plus simple — l'image est téléchargée automatiquement (chemin déduit
de `--version`, mis en cache dans `/var/lib/libvirt/images/iso`) :

```bash
sudo ./script/qemu/deploy_qemu.py --name test-vm --version 24.04 \
    --ssh-key ~/.ssh/id_ed25519.pub
```

Télécharger (et vérifier) une image sans créer de VM :

```bash
sudo ./script/qemu/deploy_qemu.py --download-only --version 24.04 --verify
```

Déployer avec un mot de passe interactif au lieu d'une clé SSH :

```bash
sudo ./script/qemu/deploy_qemu.py --name test-vm --version 24.04 --ask-password
```

VM plus grande (8 Go RAM, 8 vCPU, disque 120 Go), en écrasant un disque
existant :

```bash
sudo ./script/qemu/deploy_qemu.py --name test-vm --version 24.04 \
    --memory 8192 --vcpus 8 --disk-size 120G --ask-password --force
```

Prévisualiser ce qui serait fait, sans rien exécuter (sans sudo, sans
téléchargement) :

```bash
./script/qemu/deploy_qemu.py --name test-vm --version 24.04 --dry-run
```

Déploiement non interactif (accepte automatiquement l'installation des
dépendances) :

```bash
sudo ./script/qemu/deploy_qemu.py --name test-vm --version 24.04 \
    --ssh-key ~/.ssh/id_ed25519.pub -y
```

Catalogue, par architecture (`deploy_qemu.py` fait autorité) :

| Distro | Versions | amd64 | arm64 | s390x |
|---|---|:-:|:-:|:-:|
| ubuntu | `24.04` (défaut), `25.10`, `26.04` | ✔ | ✔ | ✔ |
| debian | `12` (défaut), `13` | ✔ | ✔ | ✔ (debian-installer) |
| fedora | `44` (défaut), `45` | ✔ | ✔ | ✔ |
| almalinux | `9` (défaut), `10` | ✔ | ✔ | ✔ |
| rocky | `9`, `10` (défaut) | ✔ | ✔ | ✔ |
| opensuse | `16.0` (défaut), `tumbleweed` | ✔ | ✔ | ✔ |
| arch | `latest` | ✔ | — | — |
| proxmox | `9` | ✔ | ✔ | — |

Fedora publie s390x sur une arborescence à part (`fedora-secondary`) :
ses versions s390x sont donc tenues à la main dans `ARCH_ONLY_VERSIONS`.

Debian publie deux variantes d'image cloud. `genericcloud` porte un noyau
compilé sans aucun pilote d'affichage et sans USB : une VM graphique
(`--desktop`) ou qui reçoit un périphérique USB (`--usb-hostdev`,
`--spice-usbredir`) télécharge donc `generic`, dont le noyau pilote l'écran
virtuel et le bus USB. Debian 13 ne
publie que `generic` ; Debian 12 garde `genericcloud` pour les serveurs.
Chaque variante a son propre fichier en cache.

`opensuse` recouvre deux produits distincts, pas deux versions du même. Leap
`16.0` est numérotée et stable (base SLE) : c'est le défaut. `tumbleweed` est
la rolling, gardée comme banc d'essai des ruptures à venir — sa dérive
d'instantanés est réelle, et elle impose un `zypper dup` complet avant toute
installation.

Les deux livrent un qpdf au-dessus du seuil de pikepdf : la compilation de
qpdf, une demi-heure, ne s'y déclenche jamais — ce qui compte sous émulation
s390x.

`proxmox`, c'est Proxmox VE, et il mérite un mot : il ne publie **aucune image
cloud** — son ISO est un installateur qui formate le disque. Le déploiement
fait donc ce que l'amont documente lui-même pour tous les autres cas,
*Proxmox VE sur Debian* : il télécharge l'image cloud **Debian trixie** (le
même fichier, si bien qu'un déploiement Debian 13 et un Proxmox se partagent un
seul téléchargement) et les paquets `pve` en font un hyperviseur — noyau
Proxmox, interface web sur `:8006`.

Le numéro de version est celui de Proxmox, pas de Debian : PVE 9 = trixie.
arm64 est officiel depuis PVE 9 (le Release `trixie` de l'amont annonce
`amd64 arm64`, et l'index arm64 sert bien `proxmox-ve`). s390x est absent et le
restera par cette voie : le dépôt n'a aucun index `binary-s390x` — le catalogue
le dit avant le déploiement plutôt que d'échouer au premier `apt`.

Une VM Proxmox est un hyperviseur DANS une VM : ses propres invités demandent
la virtualisation imbriquée à tous les étages. L'installation se fait par le
profil « Hyperviseur Proxmox VE (sans Odoo) » du menu de déploiement, ou à la
main dans la VM :

```bash
sudo ./script/proxmox/install_proxmox.sh --dry-run   # dit ce qu'il ferait
sudo ./script/proxmox/install_proxmox.sh             # puis : sudo reboot
```

Trois pièges de l'image cloud, tous rencontrés sur une VM réelle et traités par
le script : cloud-init tient encore le verrou d'`apt` au premier démarrage ;
`grub-pc`, tiré par les paquets `pve`, demande sur quel disque s'installer et
bloque toute la transaction sans préréponse ; et le chemin de secours UEFI
(`\EFI\BOOT\`) reçoit les binaires GRUB de Proxmox mais pas le `grub.cfg`
qui dit où trouver la configuration — sans quoi la VM s'arrête sur l'invite
`grub>`, sans menu ni noyau.

Fournissez un chemin d'image en argument positionnel pour surcharger
l'emplacement de téléchargement automatique.

Les Ubuntu `20.04` et `22.04` sont **abandonnées sur toutes les
architectures** : pikepdf réclame qpdf 12.2, dont la compilation exige C++20,
et focal livre GCC 9 — elle ne publie même pas de `g++-10` pour s390x. Python
3.8, node 10, cargo 0.67 et OpenSSL 1.1.1 avaient chacun leur contournement ;
leur accumulation, non.

## Après le déploiement

```bash
virsh list --all
virsh console test-vm                    # Ctrl+] to quit / pour quitter
virsh domifaddr test-vm --source lease   # find the IP / trouver l'IP
ssh erplibre@<IP>
```

L'utilisateur par défaut est `erplibre` (modifiable avec `--user`).

## Via le menu TODO

Le script est intégré à l'assistant interactif. Lancez `make todo` (ou
`./script/todo/todo.py`), puis allez dans **Execute → Deploy → QEMU/KVM -
Deploy an Ubuntu VM (libvirt)**. De là, vous pouvez déployer une VM,
prévisualiser un dry-run, télécharger une image, lister les VM et afficher
l'IP d'une VM — le menu demande les paramètres et construit la commande pour
vous.

L'étape du bureau se termine en cherchant le binaire du bureau, `gnome-shell`
ou `cinnamon` : un groupe de paquets peut dire avoir réussi sans l'apporter,
et l'étape échoue alors sur une ligne qui nomme le binaire absent, avant le
gestionnaire d'affichage et l'accès distant. Sur AlmaLinux, Rocky Linux,
CentOS Stream et RHEL, l'étape active EPEL et CRB avant toute installation,
le groupe Cinnamon et xrdp venant d'EPEL ; un xrdp qui ne s'installe toujours
pas ne coûte que l'accès distant, le bureau reste.

Quand une VM est graphique, le menu propose en plus une **liste à cocher
d'outils de développement** : PyCharm Community (posé depuis l'archive
officielle JetBrains dans `/opt/pycharm`, son lanceur ouvrant le dépôt
ERPLibre — la ligne Community, car le build unifié 2025.3 s'arrête sur un
écran de licence et n'ouvre jamais de projet),
Android Studio (`/opt/android-studio`, commande `studio` ou
`android-studio` ; x86_64 seulement — Google ne publie aucune archive Linux
aarch64) et un jeu
d'extensions GNOME suggérées.

Les extensions empaquetées par la distribution sont installées sans être
activées — leur UUID n'est pas connu de façon fiable, et le gestionnaire
d'extensions est là pour choisir. Trois extensions nommées par leur UUID sont,
elles, installées **et activées**, directement depuis extensions.gnome.org :
**gTile**, **Freon** et **Tracker**. L'archive est prise pour la version de
GNOME Shell qui tourne vraiment dans la VM — le même point d'entrée sert gTile
v59 en GNOME 46 et v62 en GNOME 48, si bien qu'une URL figée poserait une
version faite pour une autre release. Une archive mal appariée n'est de toute
façon jamais chargée par GNOME : il compare `metadata.json` à sa propre
version et affiche l'extension comme obsolète plutôt que de casser la session.

Les outils sont posés **avant** le clone et l'installation d'ERPLibre, et
l'ordre compte : PyCharm écrit le `.idea/` du dépôt à la première ouverture du
projet, et l'installation qui suit y lance `pycharm_configuration.py`
(`update_env_version.pycharm_update()`, qui se tait tant qu'il n'y a pas de
`.idea`). Cette première ouverture est automatisée : PyCharm est lancé une fois sous
Xvfb — un serveur d'affichage virtuel DANS la VM invitée, si bien que l'hôte
qui orchestre n'a besoin d'aucune bibliothèque graphique — avec les fenêtres
de confiance, de confidentialité et de partage de données répondues d'avance.
Mesuré sur une VM Ubuntu 26.04 à 16 Go : le `.idea/` est écrit en 195 s, et
l'installation y ajoute ensuite ses exclusions dans le `.iml`. Sans Xvfb, ou
si l'IDE n'y arrive pas en cinq minutes, le journal le dit et l'installation
continue.

Un quatrième ne demande aucun bureau : **ERPLibre mobile (compilation)**. Il
ajoute le dépôt mobile au manifeste — additif, donc il cohabite avec une
installation Odoo 18 —, lance l'`install-android.sh` du dépôt lui-même (JDK 17,
outils en ligne de commande, licences SDK acceptées, NDK, whisper.cpp et
sentencepiece), puis compile : `npm ci`, `vite build`, `cap sync`,
`gradlew assembleDebug`, et enfin `npm test`. **Une compilation en échec fait
échouer la VM** : le code de sortie remonte au tableau de bord, et le journal
NOMME la cause probable au lieu de laisser 40 Mo de journal Gradle à relire :
disque plein, plateforme SDK absente, JDK et Gradle incompatibles, licences non
acceptées, démon Gradle tué par le noyau (avec la RAM, le swap et le compte de
l'oom-killer, parce qu'une cause « mémoire » se prouve au lieu de s'affirmer),
ou trop de fichiers d'assets pour un APK. Le détail va dans
`~/erplibre-mobile-build.log`, dans la VM, pour que le journal d'installation
reste lisible.

Cette dernière cause est corrigée, et non contournée. L'application embarque les
dépôts du manifeste pour en parcourir le code hors ligne, et un APK est un ZIP
borné à 65535 entrées — un fichier par source en réclamait 123 678, et la
compilation s'arrêtait là. Ces fichiers y entrent désormais en **packs** :
des tranches de 4 Mo, plus un `index.json` par dépôt qui dit dans quelle tranche
se trouve un fichier, à quel offset et sur quelle longueur. La lecture demande
un intervalle d'octets, et retombe sur la tranche entière quand le serveur du
WebView ignore `Range` — 4 Mo au pire, et c'est pour cela que les tranches sont
bornées. Les images matricielles restent dehors : des captures d'écran
d'addons, dans un navigateur qui montre du texte.

Les images sont empaquetées aussi, et un fichier empaqueté n'a pas d'URL propre :
le lecteur fait un blob de ses octets. Les catalogues gettext, en revanche, sont
écartés — 41 594 fichiers `.po`/`.pot` pour 857 Mo, soit 72 % du poids, d'un
contenu que Weblate maintient et que personne ne lit sur un téléphone.
`BUNDLE_KEEP_PO=1` les ramène, `BUNDLE_SKIP_IMG=1` retire les images.

Mesuré sur une VM : 139 dépôts, 80 841 fichiers en 233 tranches, un APK de
354 Mo à **2 844 entrées**, et 20 fichiers relus depuis les packs identiques
octet pour octet à leur source. L'APK ne suit pas la charge — le texte se
compresse, le PNG non : le code seul fait 331 Mo d'assets pour environ 130 Mo
d'APK. L'installation vérifie le transfert avec
`script/mobile/check_bundle_transfer.py`, qui s'exécute aussi seul, et un
transfert manqué fait échouer la VM — une application qui ne porte pas le code
qu'elle est censée montrer n'est pas l'application demandée.

Il est borné aux distributions apt, parce que cet installateur amont commence
par `sudo apt install openjdk-17-jdk`. Il n'exige PAS Android Studio — une
simple VM serveur produit l'APK — et quand Android Studio est aussi coché, les
deux partagent un seul SDK via `ANDROID_HOME`. Sans Android, la même
application tourne dans un navigateur : `npm start`.

Un cinquième, **Émulateur Android (Pixel)**, crée un AVD. Conduisez-le depuis
le menu QEMU, *Émulateur Android (démarrage, tunnel, scrcpy)* : il démarre
l'émulateur sans fenêtre, puis donne le tunnel adb et la commande scrcpy.
Préférez cette voie à une fenêtre par X11 — scrcpy reçoit du H.264 encodé PAR
l'appareil, là où `ssh -X` fait traverser chaque image en pixels bruts, en
rendu logiciel. Si vous voulez la fenêtre, le chemin doit être ABSOLU, car
`ssh hôte 'commande'` ne lit ni `~/.profile` ni `~/.bashrc` :
`ssh -XC erplibre@<ip> '$HOME/android/emulator/emulator -avd erplibre -no-audio'`.

Il ne demande aucun bureau dans la VM, mais il exige KVM dans l'invitée, donc
la virtualisation imbriquée sur l'hôte ; le journal le dit quand `/dev/kvm`
manque. Le modèle n'est pas figé : on demande au SDK ses profils et le Pixel le
plus récent au plus petit écran gagne (ni Pro, ni XL, ni pliant, ni tablette).
Le rendu est « swangle » dans le `config.ini` de l'AVD — « auto » ouvrirait un
écran noir, et « swiftshader_indirect » n'existe plus, l'émulateur répondant
`Selected GPU option ... is not valid`.

Un sixième, **Forgejo**, installe une forge git auto-hébergée — le logiciel
derrière Codeberg — depuis le binaire statique officiel du projet, et la laisse
en service sur le port 3000, avec git par SSH sur 2222. Comme la compilation
mobile, elle n'a besoin d'aucun bureau ; contrairement à elle, aucune famille de
paquets n'est exclue : le binaire est statique, donc le même fichier sert apt,
dnf, pacman et zypper. C'est ce qui la rend portable sur les plateformes
ERPLibre sans une branche par distribution. Les architectures suivent l'amont,
qui publie amd64, arm64 et arm-6 — la case se grise sur s390x plutôt que de
poser un binaire qui ne s'exécutera pas.

Le travail vit dans `script/forgejo/install_forgejo.sh`, appelable seul sur une
machine existante : `./script/forgejo/install_forgejo.sh`. Il vérifie la somme
de contrôle publiée, écrit lui-même les quatre secrets pour que le service n'ait
jamais à réécrire sa propre configuration, et garde ses données en SQLite pour
ne pas disputer PostgreSQL à Odoo sur la même VM. Le rejouer est sans risque et
bon marché — 1,5 s mesuré, tout étant en place : il saute un binaire déjà à la
bonne version, ne réécrit jamais un `app.ini` existant et ne recrée pas
l'administrateur. `FORGEJO_VERSION`, `FORGEJO_HTTP_PORT`, `FORGEJO_ADMIN_USER`
et quelques autres le règlent ; `--help` les énumère.

Un septième, **Outils d'assistance IA**, pré-configure le shell où l'on
travaille : tig, htop et vim, rtk et son hook global, starship, un agent —
Claude Code ou opencode —, les réglages git, les hooks du dépôt et les
commandes Claude. Rien là-dedans ne fait échouer la VM : chaque pose est
bornée dans le temps et privée d'entrée standard, car un « curl | sh » qui
pose une question pendrait un déploiement sans terminal pour lui répondre.

Un huitième, **nix + nixos-anywhere**, est l'inverse de NixOS choisi dans le
catalogue : il laisse une VM ordinaire capable d'INSTALLER NixOS sur une
autre machine joignable en SSH. L'installateur officiel multi-utilisateur,
les flakes activés, et `nixos-anywhere` dans le profil de l'utilisateur.
L'option est grisée sur NixOS, où nix est déjà le système, et hors
amd64/arm64.

Chaque outil est filtré VM par VM — architecture, saveur de bureau et famille
de paquets — et sa place disque s'ajoute au plan avant que rien ne soit créé.

### Compte de la VM

Un seul compte sert tout le déploiement : chaque VM qu'il crée reçoit le même
utilisateur et le même mot de passe. Les défauts sont `erplibre` /
`erplibre`, un mot de passe public, qui convient à une VM de développement
jetable et à rien d'autre.

La section **Compte de la VM** du formulaire (QEMU/KVM comme Proxmox) porte :

- l'utilisateur — en minuscules, `^[a-z_][a-z0-9_-]{0,31}$`, et pas un nom
  que porte déjà un compte ou un groupe des images (`root`, `ubuntu`, `gdm`,
  `git`, `sudo`, `wheel`…) ;
- le mot de passe, masqué, avec trois boutons : **Générer** (16 caractères,
  sans `0 O 1 l I`, une lettre en tête), **Copier** (dans le presse-papier,
  par OSC 52) et **Afficher/Masquer** ;
- **Garder le mot de passe dans la VM**, décoché par défaut.

Les invites en ligne de QEMU/KVM demandent la même chose : Entrée garde
`erplibre`, `g` génère un mot de passe et l'affiche une fois, toute autre
réponse le fait taper deux fois sans écho. La voie en ligne de Proxmox ne
demande rien et prend les défauts.

Le mot de passe en clair n'est gardé nulle part. La VM reçoit son empreinte
SHA-512 crypt (`--password-hash`) ; la spec, `session.json`, l'historique du
formulaire, les journaux et l'aperçu n'en portent rien. Un bureau GNOME a
besoin du clair pour sa connexion RDP : l'hôte l'envoie par l'entrée standard
de ssh dans un fichier lisible par root seul, GNOME Remote Desktop le lit, et
le fichier est supprimé une fois la connexion RDP vérifiée. Une installation
qui s'arrête avant laisse le fichier pour sa relance. Une VM serveur ne le
reçoit jamais. Avec **Garder le mot de passe dans la VM**, le fichier reste,
et le formulaire dit comment le lire :

```bash
sudo cat /etc/erplibre/vm-password
```

Une VM créée auparavant garde le compte de sa création. Le menu le retrouve
dans le `session.json` du suivi d'installation, puis dans `~/.ssh/config`, et
retombe sur `erplibre`. Une VM recréée d'après sa spec gardée retrouve le
même compte grâce à l'empreinte conservée. Une fois todo relancé, le clair
n'existe plus : la recréation d'un bureau GNOME le redemande, et ne l'accepte
que s'il correspond à l'empreinte. S'en passer recrée la VM sans RDP.

GNOME Remote Desktop 47 et suivants lisent le mot de passe sur leur entrée
standard. `grdctl` 46 ne le prend qu'en argument, et `pkexec`, par lequel
passe `grdctl --system`, journalise cette ligne de commande dans la VM.

### ERP et version

Les formulaires de déploiement QEMU/KVM et Proxmox VE demandent quoi
installer en deux listes : **ERP** — Odoo, Dolibarr, ERPNext, Tryton ou
Aucun —, puis **Version**. Les versions d'Odoo sont lues dans
`conf/supported_version_erplibre.json`, la plus récente d'abord, les
dépréciées marquées, celle marquée `default` (18.0) présélectionnée, suivies
de *Toutes les versions*. Dolibarr offre sa seule version épinglée, celle de
`conf/supported_version_dolibarr.json`, ERPNext une version par série de
`conf/supported_version_erpnext.json` (16), et Tryton une version par série de
`conf/supported_version_tryton.json` (8.0 LTS). *Aucun* remplace la liste des
versions par les profils qui n'installent aucun ERP : ERPLibre seul,
ERPLibre mobile, ERPLibre Home, ERPLibre Déploiement et l'hyperviseur
Proxmox VE. Un système qui impose son profil, comme Proxmox VE, l'impose
toujours.

Le choix commun est le défaut de chaque VM, et chaque rangée du plan peut
prendre son propre ERP et sa propre version. Les invites en ligne posent les
deux mêmes questions, et une question à une seule réponse n'est pas posée ;
une réponse vide garde le choix étoilé, Odoo 18 par défaut.

La spec porte le choix à côté de la commande d'installation : `app`,
`version` et `options` dans le bloc `install`, `app`, `app_version` et
`app_options` sur une VM qui a sa propre commande (la `version` d'une VM est
celle de son système). La commande se déduit de l'ERP et de sa version, et
reste dans `cmd` et `install_cmd`, que le déploiement exécute. Une spec sans
ces clés se juge sur sa commande : elle se rejoue comme avant.

Un ERP peut déclarer des applications optionnelles. ERPNext en déclare
trois — HRMS, CRM et Payments —, montrées sous la version en cases, toutes
décochées, tant que le choix commun ou une rangée installe ERPNext. Une case
vaut pour toutes les VM ERPNext du plan, choix commun comme rangées ; la
commande passe les cochées à l'installateur, et `options` les porte sous la
forme `{"hrms": false, "crm": true, …}`. L'invite en ligne pose une question
par application, *non* par défaut. La commande seule dit encore l'ERP, sa
version et ses applications : c'est ainsi qu'une spec et l'historique du
formulaire les rejouent.

### Profil Dolibarr

L'ERP **Dolibarr**, profil **Dolibarr (développement, MariaDB)**, met Dolibarr
dans la VM à la place d'Odoo. La VM clone ERPLibre dans `~/git/erplibre`, lance
`script/dolibarr/install_native.py --mode dev` sur MariaDB, puis démarre
l'instance par `script/dolibarr/run.py start` : ni Odoo, ni `erplibre.service`,
ni redémarrage. L'instance n'écoute que sur la boucle locale de la VM, sur le
port 8080. Le mot de passe admin est généré dans la VM et y reste, dans
`~/.local/share/ERPLibre/dolibarr/dolibarr/secrets.env`.

Le profil n'installe que le développement : la production ne s'y applique
pas. NixOS et un système Proxmox VE sont refusés avant que rien ne soit
créé, raison donnée (NixOS déclare plutôt `services.dolibarr`), de même
qu'un déploiement hors ligne : la source de Dolibarr n'est pas dans le cache
de téléchargement.

Le suivi d'installation interroge une telle VM par SSH, jamais sur le port
8069. `w` ouvre l'instance par un tunnel SSH du port local 18080 vers le
8080 de la VM, et n'ouvre aucune page quand ce port local est pris. Les
actions de la VM montrent l'identifiant et le mot de passe admin, lus dans la
VM, et relancent l'instance par `run.py restart`, qui l'arrête, attend la
sortie de ses démons et la redémarre ; la restauration d'une base Odoo et
la mise à jour des dépendances Python d'Odoo sont refusées avec un
message.

**Tester une VM**, dans les menus QEMU/KVM et Proxmox VE, ouvre la page
qu'ouvre `w`, d'après ce que le suivi a noté pour la VM : le port et le
tunnel de son ERP, son accès web ; une VM que le suivi n'a jamais notée
s'ouvre sur 8069. Derrière un hôte Proxmox, le tunnel passe par cet hôte.

### Profil Tryton

L'ERP **Tryton**, profil **Tryton 8.0 (PostgreSQL)**, met
Tryton dans la VM à la place d'Odoo. La VM clone ERPLibre dans
`~/git/erplibre` et lance `script/tryton/install_native.py` par le
`python3` du système, sans `make install_os` : l'installateur apporte
PostgreSQL, uv et son Python, le serveur et ses modules, nvm et Node pour le
client web sao, aux versions épinglées par
`conf/supported_version_tryton.json`, puis charge la société de
démonstration. `script/tryton/run.py start` démarre ensuite le serveur, dans
une unité systemd `--user` que linger relance au démarrage : ni Odoo, ni
`erplibre.service`, ni redémarrage. Le serveur n'écoute que sur la boucle
locale de la VM, sur le port 8000. Le mot de passe admin est généré dans la
VM et y reste, dans `~/.local/share/ERPLibre/tryton/tryton/secrets.env`.

Seules Debian 13 et Ubuntu 24.04 et suivantes, sur amd64, sont acceptées ; tout
autre système, Debian 12 et Ubuntu 22.04 compris, est refusé avant que rien ne
soit créé, nommé avec sa version. Un déploiement hors ligne est accepté :
chaque téléchargement de l'installateur est un GET HTTPS que le cache de
téléchargement garde et rejoue. Le pré-vol hors ligne nomme les archives
épinglées (sao, uv, `nvm.sh`, la roue de `trytond`) que le cache n'a jamais
servies : une première VM Tryton déployée en ligne le remplit.

Avec **Production** cochée, la VM clone ERPLibre dans `/opt/erplibre` et
lance `install_native.py --mode prod` : un compte système `tryton_tryton`,
le code dans `/opt/erplibre-tryton/tryton`, les données dans
`/var/lib/erplibre-tryton/tryton`, `trytond.conf` dans
`/etc/erplibre-tryton/tryton`, et trois unités du système activées au
démarrage après PostgreSQL : gunicorn, qui sert trytond et sao,
`trytond-cron` et `trytond-worker` (voir `script/tryton/README.fr.md`). Les
quatre accès web d'Odoo s'appliquent, HTTPS autosigné par défaut ; *Direct*
nomme le port 8000. Avec un mode nginx, gunicorn écoute sur `127.0.0.1` et
trytond croit un niveau de `X-Forwarded-*` (`[web] num_proxies = 1`) ; avec
*Direct*, il écoute sur toutes les interfaces et n'en croit aucun, avec des
workers `gthread` qu'un client muet avant ses premiers octets ne tient pas
(voir `script/tryton/README.fr.md`). Une entrée du suivi écrite quand Tryton
ne s'installait qu'en développement, sous un choix commun de production, se
lit toujours en développement : la commande que la VM a lancée tranche, et la
recréer, en QEMU/KVM comme sous Proxmox VE, la rejoue en développement.


Le suivi d'installation interroge une telle VM par SSH, sur la boucle locale
de la VM. `w` ouvre sao par un tunnel SSH du port local 18000 vers le 8000
de la VM. Les actions de la VM montrent l'identifiant et le mot de passe
admin, lus dans la VM, et relancent l'instance par `run.py restart`, qui
remplace le processus même quand le serveur répond déjà ; la restauration
d'une base Odoo, la mise à jour des dépendances Python d'Odoo et la mise à
jour git, dont `install_git_repo.sh` demande le venv d'ERPLibre, sont
refusées avec un message.

Une VM Tryton reçoit au moins 2048 Mo de RAM : le formulaire, les invites
et le déploiement relèvent une VM plus petite et le disent. Elle n'a pas le
venv d'ERPLibre : les outils de compilation mobile et d'émulateur Android,
qui en ont besoin, sont écartés de cette VM seule ; le récapitulatif, le
formulaire et le journal de la VM le disent, et les autres VM du parc les
reçoivent. Le pré-vol hors ligne ne nomme pas les dépôts d'addons Odoo sans
miroir pour un parc qui n'installe pas Odoo, et juge les archives Tryton de
la série que chaque VM installe.

### Profil ERPNext

L'ERP **ERPNext**, profil **ERPNext 16 (MariaDB)**, met un bench Frappe de
développement dans la VM à la place d'Odoo. La VM clone ERPLibre dans
`~/git/erplibre` et lance `script/erpnext/install_native.py` avec le
`python3` du système, sans `make install_os` : l'installateur apporte
MariaDB et redis, uv et Python 3.14, nvm et Node 24, yarn et frappe-bench,
puis frappe, erpnext et les applications optionnelles cochées, chacun
épinglé par étiquette et commit dans `conf/supported_version_erpnext.json`
(voir `script/erpnext/README.md`). Il crée le site, termine l'assistant de
configuration et charge les données de démonstration. `bench start` tourne
dans une unité systemd `--user` que linger relance au démarrage : ni Odoo,
ni `erplibre.service`, ni redémarrage. Le serveur de développement écoute
sur toutes les interfaces de la VM, au port 8000, avec le débogueur
interactif de Werkzeug, protégé par un PIN ; socketio écoute aussi sur
toutes les interfaces, au port 9000. Une telle VM a donc sa place sur un
réseau privé ou derrière un NAT. Le mot de passe d'`Administrator` est
généré dans la VM et y reste, dans
`~/.local/share/ERPLibre/erpnext/erpnext/secrets.env`.

Seuls Debian 13 et Ubuntu 24.04 et suivantes, en amd64, sont acceptés ; tout
autre système, Debian 12, Ubuntu 22.04 et arm64 compris, est refusé avant
que rien ne soit créé, avec son nom. Le profil n'installe encore que le
développement : la case Production se grise, raison donnée. Un déploiement
hors ligne est accepté : chaque téléchargement est un GET HTTPS que le cache
de téléchargement garde, chaque clone passe par son miroir git. Le pré-vol
hors ligne nomme les archives épinglées (uv, `nvm.sh`, la roue de
frappe-bench, yarn, les dépendances yarn prises sur codeload.github.com) que
le cache n'a jamais servies, et les dépôts de frappe, d'erpnext, des
applications cochées et de leurs dépendances git qui n'ont pas encore de
miroir : une première VM ERPNext déployée en ligne remplit les deux.

Le suivi d'installation interroge une telle VM par SSH, sur la boucle locale de
la VM. `w` ouvre le site par un tunnel SSH du port local 18800 vers le 8000 de
la VM ; un navigateur texte n'a besoin de rien d'autre. Sous `bench start`, la
page de Frappe joint son serveur socketio au port 9000 du nom d'hôte de la page
: le tunnel mène donc aussi le port local 9000 au 9000 de la VM, et les mises à
jour en temps réel passent dans un navigateur qui exécute JavaScript ; quand le
port local 9000 est pris, le suivi ouvre la page sans lui et le dit. À
`http://<adresse de la VM>:8000`, le bureau n'a pas de temps réel : socketio
nomme le site d'après l'hôte de la page et le refuse. Le guide de connexion
donne le tunnel des deux ports pour un navigateur graphique de l'hôte. Les
actions de la VM montrent le mot de passe d'`Administrator`, lu dans la VM, et
relancent l'instance par `run.py restart` ; la restauration d'une base Odoo, la
mise à jour des dépendances Python d'Odoo et la mise à jour git sont refusées
avec un message.

Une VM ERPNext reçoit au moins 4096 Mo de RAM, le plancher que frappe_docker
demande pour son environnement de développement ; l'installateur avertit
encore sous 6144 Mo. Son disque reçoit 10 Go en plus de la marge de 5 Go
d'ERPLibre, une estimation à mesurer. Elle n'a pas le virtualenv d'ERPLibre :
la compilation mobile et l'émulateur Android sont écartés de cette VM, comme
pour Tryton.

### Accès web de la production

Quand **Production** est cochée, une VM Odoo reçoit aussi un choix **Accès
web** ; les invites en ligne le posent après l'environnement. Odoo écoute
toujours sur 8069, quel que soit le mode, et le suivi l'y sonde encore.

- **HTTPS auto-signé** (défaut) : nginx devant Odoo, avec un certificat
  généré par openssl dans la VM, dans `/etc/ssl/erplibre` (clé en mode
  0600, CN le nom d'hôte de la VM, son adresse en subjectAltName). Le
  navigateur avertit sur le certificat. Le port 80 redirige vers https
  tout nom d'hôte, l'adresse de la VM comprise.
- **HTTP (TLS terminé ailleurs)** : nginx sur le port 80, pour un
  mandataire ou un répartiteur qui tient le certificat. Le
  `X-Forwarded-Proto` qu'il envoie atteint Odoo, `$scheme` à défaut, de
  même que le port de l'en-tête `Host`, celui d'un tunnel compris.
- **Let's Encrypt** : nginx, puis `certbot --nginx` pour le domaine, avec le
  courriel d'administration ; les deux champs sont vérifiés avant F5. Le
  domaine doit désigner la VM, port 80 joignable depuis Internet. Un
  domaine désigne une seule VM : plusieurs VM prennent chacune le leur, et
  un même domaine sur deux VM est refusé.
- **Direct :8069, sans nginx** : rien n'est posé devant Odoo, et le
  navigateur le joint sur le port 8069.

Le choix commun est le défaut de chaque VM, et chaque rangée du plan peut
prendre son propre accès web, avec son propre domaine et son propre
courriel Let's Encrypt ; une rangée sans domaine ou sans courriel propre
prend ceux du choix commun. Changer le choix commun y ramène les rangées
non figées. Les invites en ligne posent un seul choix pour toutes les VM :
avec des VM NixOS seulement, Direct est pris sans question ; avec quelques
VM NixOS, Direct est le défaut et un mode nginx est refusé sur-le-champ.

Le site est écrit par `script/nginx/deploy_nginx_and_certbot.py` et ses
gabarits, pour la version d'Odoo de la VM, dans `sites-available` sur Debian
et Ubuntu, dans `conf.d` ailleurs. La VM exécute la copie de l'hôte du
script et des gabarits, envoyée avec la commande d'installation, et non
celle de son clone : la branche clonée peut ne pas porter les options que
l'installation passe. `proxy_mode = True` est posé dans `config.conf`, et
`--proxy-mode` dans un complément systemd de `erplibre.service` : un
`config.conf` régénéré par `make install_odoo_<version>` garde le mode
proxy. SELinux reçoit `httpd_can_network_connect`, et firewalld ouvre http
et https quand il est là. Un paquet qui ne s'installe pas arrête
l'installation en le nommant. NixOS est refusé pour les trois modes nginx :
son `/etc` est en lecture seule. Dolibarr reste en développement seulement
et n'a pas de choix.

Pour Tryton, le même script écrit le site avec `--erp tryton`, depuis les
gabarits de Tryton : tous les chemins vont à gunicorn sur le port 8000,
sans websocket ni longpolling, et la sonde après le rechargement demande
`/`. `config.conf`, `proxy_mode` et le complément de `erplibre.service`
sont à Odoo seul : le réglage de mandataire de Tryton est écrit par son
installateur.

La spec porte `access`, et `domain` et `email` pour Let's Encrypt, dans le
bloc `install` ; une VM qui a le sien porte `access`, `access_domain` et
`access_email`, vides quand elle suit le bloc. Une spec de production sans
`access` se rejoue en Direct. `w` dans le suivi ouvre `https://<ip>/`,
`http://<ip>/` ou `https://<domaine>/` ; derrière un hôte Proxmox, le
tunnel va vers 443 (local 18443) ou 80 (local 18480) au lieu de 8069. Le
guide de connexion donne la même URL.

## Principales options

- `--distro` — `ubuntu` (défaut), `debian`, `fedora`, `almalinux`,
  `rocky`, `opensuse`, `arch`, `nixos` ou `proxmox`. NixOS est la seule
  image qu'aucune distribution ne publie : elle est rebâtie par un tiers,
  donc la version est épinglée, sa somme sha256 vérifiée à chaque
  téléchargement, et l'origine dite avant que rien ne soit créé.
- `--version` — version de la distro (défaut : celle par défaut de la distro).
- `--list-images` — affiche toutes les distros/versions et leurs specs.
- `--image-dir` — répertoire de cache des images (défaut
  `/var/lib/libvirt/images/iso`).
- `--download-only` — télécharge l'image puis quitte (sans VM).
- `--name` — nom de la VM (requis pour le déploiement).
- `--memory`, `--vcpus`, `--disk-size` — dimensionnement de la VM. Omis,
  `--memory` et `--disk-size` prennent le **minimum requis par la version**
  choisie (valeurs libosinfo, voir `--list-images` : Ubuntu 24.04+ →
  3072 Mo/20G, Debian → 1024 Mo/10G, Fedora → 2048 Mo/15G) ; `--vcpus`
  vaut 2 par défaut.
- `--ssh-key`, `--ask-password`, `--password-hash` — authentification.
- `-y` / `--assume-yes` — accepte automatiquement l'installation des
  dépendances.
- `--no-install-deps` — n'installe jamais les dépendances automatiquement.
- `--dry-run` — affiche les commandes sans rien exécuter.
- `--force` — écrase le disque de travail qcow2 existant.
- `--gpu` — accélération 3D par le GPU de l'hôte : `auto` (défaut, activée si
  l'hôte a un nœud de rendu), `on` (forcer), `off` (rendu logiciel).
- `--gpu-node` — quel nœud de rendu utiliser, sur un hôte à plusieurs cartes.
- `--lang` — langue du guide affiché à la connexion SSH, `fr` (défaut) ou
  `en`. Le menu TODO passe la sienne.
- `--erplibre-dir` — où ERPLibre sera installé dans la VM
  (`~/git/erplibre`, ou `/opt/erplibre` en production). Ajoute la section
  ERPLibre au guide de connexion ; omis, cette section est laissée de côté.
- `--erplibre-make` — la cible make qui a installé la VM
  (ex. `install_odoo_18`), reprise dans le guide pour la mettre à jour.
- `--app` — `odoo` (défaut), `dolibarr`, `erpnext` ou `tryton` :
  l'application installée dans la VM, dont le bloc remplace celui d'ERPLibre
  dans le guide de connexion.
- `--web-access`, `--web-domain` — l'accès web de production de la VM
  (`direct` par défaut, `selfsigned`, `http`, `letsencrypt`) et son domaine
  Let's Encrypt : le guide de connexion donne l'URL de nginx au lieu de
  :8069.
- `--no-git-identity` — ne recopie pas les `user.name`, `user.email` et
  `core.editor` de l'hôte dans le `~/.gitconfig` de la VM.

Lancez `./script/qemu/deploy_qemu.py --help` pour la liste complète.

## Guide de connexion (`/etc/motd` ou `profile.d`)

Chaque VM accueille celui qui s'y connecte en SSH avec les commandes de **sa**
distribution — `apt`, `dnf`, `zypper` ou `pacman` — et celles d'ERPLibre :
éditer le serveur, le redémarrer, mettre à jour des modules, mettre à jour
Odoo, inspecter l'instance, ouvrir le menu TODO. Il est écrit par cloud-init,
donc présent dès le premier démarrage : avant l'installation d'ERPLibre, et
encore là si elle échoue — le moment où l'on se connecte justement à la main.

Sur une VM du profil Dolibarr (`--app dolibarr`), un bloc Dolibarr prend la
place des commandes ERPLibre : l'état de l'instance, comment la relancer
après un redémarrage, la commande qui lit le mot de passe admin dans
`secrets.env` — jamais le mot de passe lui-même — et l'adresse où elle
écoute. Une VM du profil Tryton (`--app tryton`) reçoit un bloc Tryton du
même genre : `run.py status`, `start` et `logs`, la commande qui lit son
`secrets.env`, et son adresse sur le port 8000. En production
(`--erplibre-dir /opt/erplibre`), le bloc donne `run.py status` et
`restart`, le journal et l'état des trois unités, la commande qui lit
`trytond.conf`, et l'URL de l'accès web. Une VM du profil ERPNext (`--app
erpnext`) reçoit `run.py status`, `restart` et `logs`, la commande qui lit
son `secrets.env`, son adresse sur le port 8000, et le tunnel `ssh -L` des
ports 8000 et 9000 pour un navigateur graphique.

`--dry-run` affiche le guide généré avec le reste du user-data. Il ne
s'affiche PAS pour un `ssh hôte 'commande'` : les journaux d'installation
restent nets.

Une VM à bureau (`--desktop`), hors NixOS, ne reçoit PAS `/etc/motd` : `pam_motd` figure
dans la pile PAM générique de connexion, donc GDM afficherait le guide comme
message PAM et retarderait l'ouverture de la session graphique en proportion
de sa longueur (des dizaines de secondes). Le même texte est écrit dans
`/etc/erplibre-login-guide`, et `/etc/profile.d/erplibre-login-guide.sh`
l'affiche dans les shells de connexion interactifs d'une session SSH (un
shell de connexion imbriqué qui garde `SSH_CONNECTION`, comme `bash -l`,
l'affiche de nouveau) ; terminaux du bureau, `ssh hôte 'commande'`, `scp` et `sftp`
restent silencieux. Une VM serveur garde `/etc/motd`, NixOS aussi, bureau
compris : son sshd lit `/etc/motd`, il n'a pas de `pam_motd` et son
`/etc/profile` ne source pas `profile.d`.

L'identité git de l'hôte voyage avec lui, dans le `~/.gitconfig` de la VM :
un commit fait dans la VM porte alors votre nom plutôt que
`erplibre@<nom-de-vm>`. L'éditeur suit le même chemin — `core.editor`, la
ligne `config.conf` du guide et le paquet installé dans la VM viennent d'une
seule table, de sorte que le guide ne nomme jamais une commande absente.

## Gestion des VM

Lister, arrêter et supprimer les VM (le disque qcow2 sous
`/var/lib/libvirt/images` est conservé tant que vous ne le supprimez pas) :

```bash
sudo virsh list --all          # toutes les VM et leur état / all VMs and state
sudo virsh shutdown <nom-vm>   # arrêt propre ACPI / graceful shutdown
sudo virsh destroy <nom-vm>    # arrêt forcé / force off (pull the plug)
sudo virsh undefine <nom-vm>   # supprime la définition / remove definition
sudo virsh domifaddr <nom-vm>  # adresse IP de la VM / VM IP address
```

`destroy` ne fait qu'éteindre la VM (disque conservé) ; `undefine` supprime sa
définition. Pour recréer proprement une VM du même nom, faites `destroy` +
`undefine` d'abord, ou redéployez avec `--force`.

## Le sous-réseau des VM

Toute VM déployée ici vit dans le réseau libvirt « default », qui sert un /24 —
`192.168.122.0/24` à l'installation. Les VM y prennent une adresse par DHCP et
en sortent par le `.1`, porté par le pont. Déplacer ce /24 sous une VM allumée
lui laisse un bail qui ne mène nulle part ; abattre le réseau détache son tap
du pont, et libvirt ne l'y remet pas de lui-même.

`network_qemu.py` lit cet état, et remet le sous-réseau sous les VM :

```bash
# Ce que sert le réseau, son pont, ses VM, leurs baux — ne modifie rien
./script/qemu/network_qemu.py --status

# Remettre le sous-réseau : arrêter les VM attachées, redéfinir, relancer
./script/qemu/network_qemu.py --recreate
./script/qemu/network_qemu.py --recreate --prefix 192.168.140
./script/qemu/network_qemu.py --recreate --force-off   # VM sourdes à l'ACPI
```

Le préfixe par défaut est celui de libvirt, `192.168.122` : c'est celui que
supposent les entrées de `.ssh/config` et les notes prises avant. Un préfixe
qui recouvre ce que l'hôte route déjà est refusé — un pont qui prend l'adresse
de la passerelle de l'hôte, c'est ainsi qu'une machine perd son réseau. Une VM
qui n'obéit pas au shutdown annule la redéfinition plutôt que d'y perdre son
pont.

Les deux sont aussi au menu **TODO › Execute › Deploy › QEMU/KVM**, section
**Réseau**.

## Périphériques USB : passage et redirection SPICE (Stream Deck)

Un périphérique USB atteint une VM par l'une de deux voies, selon **l'endroit
où il est branché**. Les Stream Deck (Elgato, vendeur `0fd9`) sont toujours
listés en tête et marqués, parce qu'ERPLibre Home les pilote dans l'invité.

| Périphérique branché sur… | Voie | Ce qu'elle exige |
|---|---|---|
| l'**hôte libvirt** (ce poste, ou l'hyperviseur derrière un ProxyJump) | passage `<hostdev>`, attaché par `virsh` | un contrôleur USB dans la VM ; rien côté visionneuse |
| le **poste** qui ouvre `virt-viewer` | redirection USB SPICE (`usbredir`) | un affichage SPICE placé **avant** le VNC, des emplacements de redirection `spicevmc`, une session de visionneuse ouverte |

Prenez le passage quand le deck est sur la machine qui fait tourner la VM : il
tient sans visionneuse, peut revenir à chaque démarrage et suivre un
rebranchement. Prenez la redirection SPICE quand le deck est sur votre bureau
et la VM ailleurs : le deck suit la fenêtre de la visionneuse et revient au
poste à sa fermeture.

Un périphérique USB de l'hôte ne sert qu'**un** domaine en marche à la fois :
libvirt refuse de démarrer une seconde VM qui le tient, et
`startupPolicy='optional'` ne couvre pas un périphérique déjà pris.

### Le menu TODO

**TODO › Execute › Deploy › QEMU/KVM**, section **USB**, entrée
**Périphériques USB (Stream Deck, passage, SPICE)** :

- *Périphérique sur l'hôte libvirt* — lister les périphériques USB de cette
  machine (concentrateurs exclus) ; attacher un périphérique à une VM ; le
  détacher ; voir les périphériques USB d'une VM (chaque vue, contrôleurs
  USB, ordre des affichages, emplacements de redirection).
- *Périphérique sur ce poste (SPICE)* — ouvrir `virt-viewer` avec la
  redirection USB ; activer la redirection USB SPICE sur une VM ; la
  désactiver.
- *Rebranchement* — rattachement auto au rebranchement (règle udev,
  correspondance) ; redémarrer un périphérique USB d'une VM (détacher,
  rattacher).

La VM se choisit parmi les domaines libvirt locaux, puis les hôtes de
`~/.ssh/config` : un hôte distant est joint par son `ProxyJump` en
`qemu+ssh://<saut>/system`, et la liste des périphériques vient alors de
**cet** hyperviseur. Un hôte sans `ProxyJump` est refusé. Chaque plan est
montré — étapes sautées avec leur raison, puis les commandes — et ne s'exécute
qu'après confirmation. `sudo` ne précède `virsh` que pour un `qemu:///system`
local que le groupe `libvirt` n'ouvre pas, jamais pour `qemu+ssh`.

**La persistance se choisit à chaque attachement** :

- **live et config** — maintenant et à chaque démarrage ;
- **live seulement** — jusqu'à l'arrêt de la VM ;
- **config seulement** — à partir du prochain démarrage.

Une vue qui tient déjà le périphérique est sautée : attacher deux fois ne
change rien. La vue live est sautée quand la VM est éteinte. Une VM sans
contrôleur USB, ou au modèle `none`, est refusée. Le XML porte
`startupPolicy='optional'` : la VM démarre même deck débranché.

Deux périphériques identiques branchés rendent `VID:PID` ambigu pour
libvirt : le périphérique est alors épinglé par `BUS.DEV`, une adresse qui
change au rebranchement.

### Le CLI `script/qemu/usb_qemu.py`

Les mêmes plans, sans question — ce qui demande un accord passe par `--yes`.
Codes de sortie : `0` fait ou rien à faire, `1` échec, `2` usage, `3` accord
requis.

```bash
# Périphériques de l'hôte, decks en tête (marqués *) ; --json pour un script
./script/qemu/usb_qemu.py list
./script/qemu/usb_qemu.py list --uri qemu+ssh://<saut>/system

# Attacher : --live, --config ou les deux ; aucune n'est implicite
./script/qemu/usb_qemu.py attach <nom-vm> 0fd9:0080 --live --config
./script/qemu/usb_qemu.py attach <nom-vm> 3.5 --live    # BUS.DEV
./script/qemu/usb_qemu.py attach <nom-vm> 0fd9:0080 --live \
    --uri qemu+ssh://<saut>/system

# Détacher ; --yes relance ensuite le service deck de l'hôte
./script/qemu/usb_qemu.py detach <nom-vm> 0fd9:0080 --live --config --yes

# Options communes : --dry-run (commandes et XML, rien ne change), --no-sudo
```

Le sélecteur est `VID:PID` (préfixes `0x` admis) ou `BUS.DEV` tel que `list`
l'affiche. Un nom sysfs comme `3-5` est refusé : son second nombre est un
port, pas un numéro de périphérique. Un `VID:PID` non branché est admis pour
un détachement, et pour un attachement `--config` seul. Sur une URI distante,
`list` lit l'hyperviseur par `virsh nodedev-list`, pas le sysfs local.

### À l'installation

Le formulaire de déploiement porte la case **Attacher les Stream Deck branchés
(passage USB + SPICE)**, et les invites posent la même question ; les deux
n'apparaissent que si une VM choisie a un bureau. La cocher ajoute deux
options à `deploy_qemu.py` :

```bash
./script/qemu/deploy_qemu.py --name <nom-vm> --desktop \
    --usb-hostdev 0fd9:0080 --spice-usbredir --dry-run
```

- `--usb-hostdev VID:PID|BUS.DEV` (répétable) passe un périphérique de l'hôte
  avec `startupPolicy=optional`. Absent de l'hôte, il est ignoré avec un
  avertissement et la VM est créée quand même ; des périphériques identiques
  sont chacun épinglés par `bus.dev`.
- `--spice-usbredir` ajoute un affichage SPICE **avant** le VNC, avec ses
  emplacements de redirection : `virt-viewer` ouvre le premier affichage, et
  offre donc son menu *USB device selection*. L'affichage VNC reste pour les
  tunnels SSH et le diagnostic de console. VM graphique x86_64 seulement :
  une VM sans affichage, ou d'une autre architecture, est refusée avant tout
  téléchargement. `--usb-hostdev` est refusé sur s390x, qui n'a pas de bus
  USB.

Quand plusieurs VM se déploient d'un coup, les decks vont à la **première** VM
graphique seulement — les autres reçoivent quand même SPICE. Une VM recréée
ne retrouve les decks que si elle les avait à sa création. Avec l'outil
`erplibre_home_streamdeck`, l'installation dans l'invité reçoit toujours
`--stream-deck --autostart` : le service deck y démarre quelle que soit la
voie qui amène le deck.

### Redirection SPICE sur une VM existante

L'entrée *Activer la redirection USB SPICE sur une VM* lit la définition
enregistrée et n'ajoute que ce qui manque : un affichage SPICE déplacé ou
ajouté avant le VNC, un contrôleur `qemu-xhci`, deux emplacements `spicevmc`,
le canal de l'agent SPICE et — si vous l'acceptez — un filtre qui ne redirige
que le vendeur `0fd9`. Un changement d'affichage vaut au démarrage suivant :
une VM en marche n'est arrêtée qu'avec votre accord, redéfinie, puis
relancée. *Ouvrir virt-viewer avec la redirection USB* lance ensuite
`virt-viewer` avec le filtre de redirection automatique de `0fd9` : un deck
branché sur le poste suit la fenêtre ; les autres périphériques se choisissent
à la main dans **File › USB device selection**.

*Désactiver la redirection USB SPICE d'une VM* retire les emplacements de
redirection `spicevmc` et le filtre de vendeurs, de la même façon : au
démarrage suivant, avec votre accord pour arrêter une VM en marche.
L'affichage SPICE, le contrôleur USB et le canal de l'agent restent — ils
servent aussi l'écran et le presse-papiers —, comme tout périphérique passé
directement par un `<hostdev>`.

### Redémarrer un périphérique

Sans rattachement auto, un périphérique rebranché reste hors de la VM : son
`<hostdev>` live garde l'ancienne adresse, ou est marqué manquant.
*Redémarrer un périphérique USB d'une VM* le répare à la main, sur une VM en
marche : il détache ce `<hostdev>` par l'adresse que la VM porte, puis attache
le périphérique tel qu'il est branché maintenant — par `VID:PID` seul, épinglé
par sa nouvelle adresse seulement quand deux périphériques identiques sont
branchés. Seule la vue live change ; la définition enregistrée désigne déjà le
périphérique au prochain démarrage. Rien n'est détaché quand le périphérique
n'est pas branché sur l'hôte, ou quand la VM n'a pas de contrôleur USB pour le
reprendre. Pour un deck, le service deck de l'hôte est d'abord arrêté, avec
votre accord : il prendrait le deck entre les deux étapes.

### Rattachement automatique au rebranchement

Un rebranchement donne au périphérique un nouveau numéro, et QEMU perd le
sien. Sur l'hôte libvirt, une règle udev lance une unité systemd root qui lit
la correspondance *périphérique → VM* et rattache le périphérique **en live**
à sa VM en marche. Elle ne touche jamais la définition enregistrée — la
persistance a été choisie à l'attachement.

Au **débranchement**, libvirt garde le `<hostdev>` live à son adresse morte
et l'invité garde un périphérique fantôme. La même règle lance une seconde
unité qui le détache aussitôt en live : seulement un `<hostdev>` dont le
`VID:PID` est dans la correspondance et dont l'adresse est exactement celle
du périphérique parti, jamais un deck identique encore branché. L'événement
de retrait n'a plus les attributs sysfs : la règle lit les variables du noyau
`PRODUCT`, `BUSNUM` et `DEVNUM`, et l'instance de l'unité est `VID-BUS-DEV`
(`0fd9-003-002`). Les deux unités partagent un verrou : un débranchement suivi
d'un rebranchement rapide les fait passer l'une après l'autre.

| Fichier | Rôle |
|---|---|
| `/etc/udev/rules.d/85-erplibre-usb-passthrough.rules` | deux lignes par vendeur de la correspondance (deck toujours) : ajout et retrait |
| `/etc/systemd/system/erplibre-usb-reattach@.service` | rebranchement, `Type=oneshot`, tourne en root |
| `/etc/systemd/system/erplibre-usb-detach@.service` | débranchement, `Type=oneshot`, tourne en root |
| `/usr/local/libexec/erplibre-usb/` | une **copie** de `usb_qemu.py`, `qemu_usb.py` et `streamdeck_models.py` : les unités root n'exécutent jamais un fichier du checkout |
| `/etc/erplibre/usb-passthrough.json` | la correspondance, conservée au retrait sauf `--purge` |

Le retrait n'ôte que les répertoires que l'installation a créés : un
`/usr/local/libexec` qui existait avant reste.

Retirer la **dernière entrée d'un deck** de la correspondance, ou retirer le
rattachement alors qu'un deck y figure, rend le deck à l'hôte. Quand le
service deck d'ERPLibre Home y est installé et arrêté, la commande demande
d'abord une décision : `--yes` le relance, `--no-restart` le laisse arrêté, et
sans l'un ni l'autre elle ne change rien et sort en code 3. Le menu TODO pose
la question.

```bash
# Sur l'hôte libvirt (se relance sous sudo au besoin)
./script/qemu/usb_qemu.py install-autoreattach [--vendor VID]...
./script/qemu/usb_qemu.py mapping add <nom-vm> 0fd9:0080 [--serial SÉRIE]
./script/qemu/usb_qemu.py mapping list
./script/qemu/usb_qemu.py mapping remove 0fd9:0080 --domain <nom-vm> [--serial SÉRIE] [--yes|--no-restart]
./script/qemu/usb_qemu.py remove-autoreattach [--purge] [--yes|--no-restart]

journalctl -u 'erplibre-usb-reattach@*' -u 'erplibre-usb-detach@*'   # une ligne par décision
```

Le numéro de série ne compte que pour deux decks identiques destinés à deux
VM : une entrée dont la série correspond l'emporte sur une entrée sans. Au
retrait, sans `--serial`, toutes les entrées de ce modèle pour la VM partent,
et `--serial ""` ne retire que l'entrée sans série. Installer deux fois ne
change rien.

Pour un **hyperviseur distant**, *Rebranchement* installe depuis le menu : il
copie `usb_qemu.py` et `qemu_usb.py` dans un répertoire temporaire là-bas,
lance `ssh -t <saut> 'sudo python3 -I -B <tmp>/usb_qemu.py install-autoreattach'`,
puis efface le répertoire. Les correspondances passent ensuite par la copie
installée, `/usr/local/libexec/erplibre-usb/usb_qemu.py`, qui doit être
présente.

### Proxmox VE

Une attribution USB Proxmox (`qm set <vmid> -usbN host=…`) est **toujours
persistante** : elle est écrite dans la configuration de la VM et suit un
rebranchement par `VID:PID` sans règle udev. Il n'y a là ni choix live/config
ni voie SPICE. Le menu USB QEMU refuse un hyperviseur Proxmox et renvoie à
**TODO › Execute › Deploy › Proxmox VE**, entrée **Périphériques USB (Stream
Deck)**, décrite dans [`script/proxmox/README.fr.md`](../proxmox/README.fr.md).
La case du déploiement y existe aussi, et lit les decks du nœud à la création
de la VM.

### Le service deck de l'hôte lui-même

Un hôte qui fait tourner ERPLibre Home avec le Stream Deck tient le deck par
son unité utilisateur `erplibre-home-streamdeck.service` ; QEMU comme
spice-gtk le lui retirent. Avant un attachement live d'un deck, ou une
redirection depuis ce poste, l'outil **demande** : *non* annule, *oui* arrête
le service une fois la confirmation finale donnée ; un attachement config
seul, ou à une VM arrêtée, ne demande rien. Si l'attachement échoue ensuite,
l'outil propose de relancer le service. Un déploiement qui passe les decks à
une nouvelle VM pose la même question avant le démarrage de la VM : *non* crée
la VM sans le passage. Détacher un deck en live propose de le relancer. Le CLI s'arrête en code `3` au lieu de demander, et
`--yes` donne l'accord ; avec `--config` seul, il n'affiche qu'une note. Ce
service redémarre aussi de lui-même au rebranchement du deck : sur un hôte qui
associe un deck à une VM, coupez son démarrage automatique (**TODO › Execute ›
ERPLibre Home**, réglages du deck).

### Vérifier sur du vrai matériel

Avec un vrai Stream Deck :

1. `./script/qemu/usb_qemu.py list` sur l'hôte libvirt montre le deck en
   tête, marqué `*`.
2. Attachez-le, puis
   `sudo virsh dumpxml <nom-vm> | grep -A6 hostdev` montre le périphérique.
3. Dans l'invité, `cat /sys/bus/usb/devices/*/idVendor` liste `0fd9`, et
   `./script/install/erplibre_home_deck.sh --check`, lancé depuis le
   checkout ERPLibre de l'invité, rend 0 une fois une session graphique
   ouverte.
4. Les **boutons du deck s'affichent** depuis l'ERPLibre Home de l'invité.
5. Démarrez la VM deck débranché : elle démarre quand même.
6. Avec le rattachement auto : débranchez le deck sur l'hôte ; le journal
   de `erplibre-usb-detach@*` montre le détachement, et l'invité voit le
   deck partir. Rebranchez-le ; le journal de `erplibre-usb-reattach@*`
   montre le rattachement, et les boutons reviennent.
7. SPICE : ouvrez `virt-viewer` depuis le menu. Il ouvre l'affichage SPICE,
   pas le VNC ; **File › USB device selection** liste les périphériques du
   poste, et le deck y est coché.
8. Détachement : le deck revient à l'hôte, et la relance du service deck de
   l'hôte est proposée.

## Accès SSH depuis une autre machine (ProxyJump)

Avec le réseau NAT par défaut, la VM n'est joignable que **depuis l'hôte
KVM**. Pour l'atteindre depuis une autre machine **sans toucher au réseau**,
utilisez l'hôte comme rebond (il joint déjà la VM). Récupérez l'IP de la VM
avec `sudo virsh domifaddr <nom-vm>`, puis depuis l'autre machine :

```bash
# Rebond SSH vers la VM / jump through the KVM host
ssh -J user@<ip-hote> erplibre@<ip-vm>

# Tunnel d'un service, ex. Odoo 8069 / tunnel a service, then http://localhost:8069
ssh -L 8069:<ip-vm>:8069 user@<ip-hote>
```

Pour le rendre permanent, ajoutez ceci à `~/.ssh/config` sur l'autre machine
(ensuite `ssh myvm` suffit) :

```text
Host myvm
    HostName <ip-vm>            # ex. 192.168.122.50 (reseau NAT)
    User erplibre
    ProxyJump user@<ip-hote>    # IP LAN de l'hote KVM
```

Ça marche en Wi-Fi et sans arrêter la VM — l'option la plus simple pour un
accès personnel. Préférez un pont (ci-dessous) si la VM doit être un serveur
à part entière exposé sur le LAN.

## Accélération 3D (GPU de l'hôte)

Une VM graphique sans accélération rend tout par le processeur — le bureau
comme l'émulateur Android qui tourne dedans. Le déploiement prend donc le GPU
de l'hôte **par défaut** (`--gpu auto`) : si l'hôte expose un nœud de rendu,
la VM reçoit un virtio-GPU avec `accel3d` et un affichage `egl-headless` qui
porte le contexte OpenGL **à côté** de la console VNC — il n'ouvre aucun port
et ne remplace rien. Pas de nœud de rendu, pas de 3D, et le déploiement dit
pourquoi au lieu de retomber en silence.

```bash
ls /dev/dri/renderD*             # le GPU utilisable par QEMU — vide : pas de 3D
sudo virsh dumpxml <nom-vm> | grep -A2 -E "accel3d|egl-headless"
```

Une VM déjà installée se règle depuis le menu TODO **pendant qu'elle est
éteinte** : libvirt ne lit ces réglages qu'au démarrage de QEMU. `QEMU/KVM ›
Liste des VM › [2] Changer l'état`, puis acceptez *Régler le matériel avant de
démarrer*, ou prenez `[3] Régler le matériel seulement`. En formulaire si
Textual est présent, en invites sinon, il règle :

- **vCPU, RAM, démarrage automatique** — le dimensionnement ordinaire.
- **Mode CPU** — `host-passthrough` (celui du parc) donne les instructions du
  processeur hôte telles quelles : c'est lui qui rend la virtualisation
  imbriquée possible *dans* la VM. `host-model` décrit un modèle équivalent,
  migrable vers une autre machine.
- **Écrans** — le `heads` du virtio-gpu, qui devient `max_outputs` sur la
  ligne QEMU. La `vram` n'est délibérément *pas* proposée : sur un virtio-gpu,
  libvirt l'écrit dans le XML et QEMU ne la reçoit jamais (à vérifier avec
  `virsh domxml-to-native` : seul `max_outputs` y apparaît). Seul qxl la
  consomme.
- **Réseau** — les réseaux libvirt et les ponts de l'hôte, ces derniers pour
  poser la VM sur le LAN (voir la section du pont plus bas). Le basculement
  garde l'adresse MAC et l'emplacement PCI : l'invité retrouve *sa* carte,
  donc son nom d'interface et son bail DHCP.

Deux choses à savoir :

- Un hôte qui est **lui-même une VM** n'a aucun nœud de rendu, sauf si un GPU
  lui a été transmis. Imbriqué sans passthrough, la 3D est hors d'atteinte :
  l'émulateur Android tourne alors sur SwiftShader, et aucune option n'y
  change rien.
- Quand la VM a la 3D, l'émulateur peut être essayé en `-gpu host` plutôt
  qu'en `-gpu swangle`, son défaut : `EL_EMULATOR_GPU=host ./todo.sh`. Ça
  reste un essai manuel — un émulateur dont le contexte GL échoue reste pendu
  au lieu de retomber, d'où `swangle` par défaut.

## QEMU dans QEMU (imbriqué) & exposer la VM via un pont

Si l'hôte KVM est **lui-même une VM** (QEMU dans QEMU), le déploiement ne
fonctionne que si la **virtualisation imbriquée** est activée sur l'hôte
physique et que la VM intermédiaire utilise le mode CPU `host-passthrough`.
Vérifiez depuis l'hôte KVM (la première commande doit être non vide) :

```bash
grep -E -o '(vmx|svm)' /proc/cpuinfo | sort -u   # extensions visibles / visible
# Sur l'hote PHYSIQUE / on the PHYSICAL host:
cat /sys/module/kvm_intel/parameters/nested      # Intel -> Y/1
cat /sys/module/kvm_amd/parameters/nested        # AMD   -> Y/1
```

Pour activer l'imbrication sur l'hôte physique (Intel montré ; `kvm_amd` sur
AMD), puis recréer la VM intermédiaire en `host-passthrough` :

```bash
echo "options kvm_intel nested=1" | sudo tee /etc/modprobe.d/kvm-nested.conf
sudo modprobe -r kvm_intel && sudo modprobe kvm_intel   # ou / or reboot
```

Sur **s390x et arm64**, le paramètre vit sur le module `kvm` lui-même, et non
sur `kvm_intel` / `kvm_amd` — et `/sys/module/kvm/parameters/nested` n'existe
même pas sur x86. Lire le mauvais fichier renvoie un `0` rassurant qui ne
commande rien :

```bash
echo "options kvm nested=1" | sudo tee /etc/modprobe.d/kvm-nested.conf
sudo modprobe -r kvm && sudo modprobe kvm               # ou / or reboot
```

`nested` sur une machine signifie « j'autorise MES invités à faire tourner des
VM ». Pour accélérer une VM créée sur l'hôte H, le réglage appartient à
l'hyperviseur **au-dessus** de H, pas à H. La commande qui tranche, sur H :

```bash
ls -l /dev/kvm     # absent -> pas d'imbrication, tout sera émulé
```

Mesuré sur un hôte s390x lui-même invité KVM sans imbrication : `/dev/kvm`
absent, `virsh dumpxml` affichant `<domain type='qemu'>`, et un démarrage de
7 min 30 au lieu de bien moins d'une minute. `systemd-detect-virt` dans la VM
ne prouve **pas** l'accélération — sur s390x, QEMU fabrique la réponse STSI et
annonce `kvm` même en TCG. Seul `<domain type=…>` sur l'hôte fait foi.

Si l'imbrication est indisponible, QEMU tourne quand même en émulation
logicielle (TCG) — ça marche mais c'est lent.

### Pont pour l'accès externe

Une VM en NAT est isolée ; une VM **pontée** obtient une IP directement sur le
LAN, joignable par n'importe quelle machine. Sur l'hôte KVM, créez un pont
`br0` sur la carte physique (**filaire uniquement** — le Wi-Fi ne se ponte
pas). netplan (Ubuntu serveur) — remplacez `enp3s0` par votre interface :

```yaml
# /etc/netplan/01-br0.yaml
network:
  version: 2
  renderer: networkd
  ethernets:
    enp3s0: {dhcp4: no, dhcp6: no}
  bridges:
    br0:
      interfaces: [enp3s0]
      dhcp4: yes
      parameters: {stp: false, forward-delay: 0}
```

Appliquez avec filet de sécurité (annulation auto en cas de coupure) et
vérifiez — ou via NetworkManager (Ubuntu bureau) :

```bash
# netplan
sudo netplan try && sudo netplan apply
ip addr show br0        # br0 porte l'IP du LAN / br0 holds the LAN IP

# NetworkManager (alternative)
nmcli con add type bridge ifname br0 con-name br0
nmcli con add type ethernet ifname enp3s0 master br0 con-name br0-port
nmcli con modify br0 ipv4.method auto
nmcli con down "Wired connection 1" ; nmcli con up br0
```

Rattachez ensuite la VM au pont — **soit à la création** :

```bash
sudo ./script/qemu/deploy_qemu.py --name <nom-vm> --version 24.04 \
    --ssh-key ~/.ssh/id_ed25519.pub --network bridge=br0,model=virtio -y --force
```

**soit par édition d'une VM déjà créée** : arrêtez-la, remplacez son bloc
`<interface>` (`type='network'` / `<source network='default'/>` →
`type='bridge'` / `<source bridge='br0'/>`), puis redémarrez-la :

```bash
sudo virsh shutdown <nom-vm>
sudo virsh edit <nom-vm>        # mettre l'interface en bridge=br0
sudo virsh start <nom-vm>
sudo virsh domifaddr <nom-vm>   # nouvelle IP LAN / new LAN IP
```

La VM obtient maintenant une IP LAN de votre routeur, joignable par les autres
machines. Depuis Internet, il faut en plus une redirection de port sur votre
routeur (ou un VPN) ; en configuration imbriquée, l'hôte externe doit aussi
rediriger/exposer la VM intermédiaire.