
TODO est un robot assistant pour utiliser ERPLibre
Exécutez-le avec `./script/todo/todo.py` ou `make todo`.

Pour un nouveau projet, copiez todo_example.json vers private/todo/todo_override.json | private/todo/todo_override_private.json et modifiez-le.

Le paquet `mail/` est le client courriel accessible depuis
`Assistant > Courriel` : plusieurs comptes IMAP/SMTP, un cache local, et un
TUI Textual. Voir [../../doc/EMAIL.fr.md](../../doc/EMAIL.fr.md).

## Journal de session

Chaque lancement écrit un journal sous `~/.local/state/erplibre/todo/`
(`$XDG_STATE_HOME/erplibre/todo/` s'il est défini) ; TODO en affiche le
chemin à l'entrée et à la sortie. Il garde ce qu'affiche TODO — menus,
verdicts, rapports — sans les codes de couleur, un menu réaffiché écrit une
seule fois et un affichage plein terminal laissé de côté ; les messages des
loggers, y compris le DEBUG des scripts du dépôt, que la console ne montre
pas ; et, pour chaque commande que TODO lance, la commande, sa sortie et son
code de retour, ou seulement la commande et son code quand elle a besoin du
terminal, sa sortie restant alors à l'écran. Ce qu'on tape aux invites n'y
est pas écrit, mais une ligne que TODO réaffiche avec une réponse l'est. Tout
y passe, messages des loggers et traceback d'un plantage compris, par le
caviardage de l'écran : options et variables de secret, lignes de
configuration comme `admin_passwd = …`, identifiants dans une URL, jetons
GitHub et GitLab, clés JSON, `odoo-bin -w`, `sshpass -p`, `curl -u` et clés
privées. Le caviardage est un dernier rempart, pas une garantie : un secret
imprimé sous une forme inconnue reste, d'où un fichier privé (0600, dans un
dossier 0700). Les 30 journaux les plus récents restent ;
`ERPLIBRE_TODO_LOG=0` le coupe.

## Où vit le code

`todo.py` porte les menus et les aides générales. Tout ce qui tourne autour
d'un même sujet vit dans son fichier, et l'ensemble est assemblé par des
mixins sur la classe `TODO` — un fichier, un sujet, son en-tête dit sa
frontière.

| Fichier | Ce qu'il porte |
|---------|----------------|
| `todo.py` | les menus, la configuration, les aides générales |
| `qemu_menu.py` | le menu QEMU/KVM, le catalogue d'images, les statistiques |
| `qemu_deploy.py` | décider puis exécuter un déploiement |
| `qemu_install.py` | les recettes exécutées DANS une VM |
| `qemu_manage.py` | cycle de vie, disques, matériel, nettoyage, adresses |
| `qemu_access.py` | SSH, tunnels, consoles, émulateur Android |
| `proxmox_menu.py` | la même chose, sur un hôte Proxmox VE DISTANT |
| `erplibre_target.py`, `erplibre_target_menu.py` | Exécution › Déployer › [1] : poser un ERPLibre sur un chemin libre d'ici ou d'un hôte de `~/.ssh/config`, la sonde qui refuse un chemin occupé, et l'exécuteur qui atteint une cible |
| `system_menu.py` | le menu Système, rangé en sections : vue d'ensemble, disque, mémoire, ressources des processus, incidents et journaux |
| `system_fd.py`, `system_fd_menu.py` | les descripteurs ouverts par processus, la surveillance, `prlimit` et la limite par défaut de la session |
| `system_journal.py`, `system_journal_menu.py` | les requêtes `journalctl`, le regroupement, les recherches prêtes, la persistance du journal |
| `system_crash.py`, `system_crash_menu.py` | les plantages enregistrés par systemd-coredump, les descripteurs au plantage, `coredumpctl info` et `debug` |
| `system_io.py`, `system_io_menu.py` | la pression d'IO, les débits des disques et des processus, les outils externes (iotop, pidstat, iostat, btop) |
| `system_aide.py` | l'aide-mémoire des commandes, une table pure rangée par thème |
| `system_watch.py`, `system_watch_copie.py`, `system_watch_service.py`, `system_watch_menu.py` | la surveillance en arrière-plan : un passage et ses notifications, la copie autonome qui le lance, les unités utilisateur et leurs plans d'installation, l'entrée [14] du menu Système |
| `system_plan_menu.py`, `system_conf.py`, `system_rapport.py`, `system_sudo.py` | le protocole commun de confirmation, la priorité des configurations systemd, les rapports sauvés dans `private/diagnostic/`, le flux sudo des programmes qui lisent en root |
| `mobile_adb.py`, `mobile_menu.py` | le menu Mobile : les appareils Android par adb, adb par Wi-Fi configuré par le câble ou appairé sans câble, les journaux du téléphone filtrés sur le Stream Deck ou l'application ERPLibre Home, copiés dans `private/mobile/` |
| `mobile_call_probe.py` | les dépôts de l'application qui portent la sonde d'appel, ou qui lisent `CALL_VOICE`, lus dans `git worktree list --porcelain`, les commandes qui construisent l'APK du banc avec la sonde ou aux appels vocaux allumés, et l'épreuve qui vérifie qu'un lancement du banc est ignoré |
| `mobile_app_top.py` | le classement RAM et CPU des applications d'un téléphone, lu dans `dumpsys meminfo` et `top` (ou `dumpsys cpuinfo`), l'entrée [18] du menu Mobile |
| `mobile_app_ports.py` | les ports réseau d'un téléphone et l'application qui tient chacun, lus par `ss`, sinon `netstat`, sinon `/proc/net`, l'uid rapproché de son paquet par `list packages -U`, l'export d'un relevé aux adresses publiques masquées et la comparaison de deux relevés, l'entrée [19] du menu Mobile |
| `mobile_media_push.py` | la musique et les vidéos envoyées de l'ordinateur dans un dossier d'album d'un téléphone : chaque fichier reconnu à ses premiers octets (la table de `MediaSniff` de l'application), les noms nettoyés et gardés uniques sans casse, l'espace libre lu par `df`, chaque ligne `adb shell` citée, l'entrée [37] du menu Mobile |
| `mobile_bench.py` | le cœur pur du banc d'essai : noms, ports, URL, la conf Odoo et le `server.yml` de ntfy, `state.json` et `bench.env`, le choix de l'adresse LAN, la lecture du résumé de run.py |
| `mobile_bench_server.py` | les bases PostgreSQL du banc, l'export du module, Odoo, les deux mandataires, ntfy, STUN et le pair web en processus avec pidfiles et vérifications de santé |
| `mobile_bench_stun.py` | le répondeur STUN du banc : Binding seul (RFC 5389), en UDP |
| `mobile_bench_callpeer.py` | le pair web d'appel : le vrai client web d'Odoo 18 dans un Chromium sans écran par pair, piloté par un serveur de contrôle sur la boucle locale |
| `mobile_emulator.py` | les émulateurs Android du poste : SDK et outils, AVD lus dans leurs `.ini`, émulateurs en marche et leur processus, démarrage et arrêt, mode et moteur de rendu, vérifications de l'environnement, images système, création, suppression et effacement des données d'un AVD, l'application sur un émulateur prêt (ABI de l'APK, lancement, capture d'écran, page WebView du Play Store), les instantanés et la simulation du réseau et de la batterie par la console de l'émulateur, les entrées [21] à [35] du menu Mobile |
| `mobile_bench_phone.py` | le banc sur un appareil : variante d'APK, envoi de l'autorité, prérequis du push, plancher WebView, émulateurs, passages des scénarios et leurs journaux |
| `mobile_bench_control.py`, `mobile_bench_tui.py` | la façade `Bench` et l'écran Textual qui la pilote, l'entrée [20] du menu Mobile |
| `ntfy_mobile.py` | les accès ntfy et le lien de configuration du push du clavardage |

Les deux formulaires de déploiement — libvirt ici, Proxmox ailleurs — posent
les mêmes questions : ils partagent donc un socle au lieu d'en garder chacun
une copie.

| Fichier | Ce qu'il porte |
|---------|----------------|
| `deploy_form_lib.py` | la logique pure (tailles, plan, totaux, spec), le CSS commun, la fabrique des rangées de ressources, la vue de progression |
| `deploy_form_plan.py` | les gestes du plan : surcharges, verrous, exemplaires, renommage, valeurs libres |
| `qemu_deploy_form.py` | ce que QEMU/KVM ajoute : bureaux, outils, branches, profils d'installation |
| `proxmox_deploy_form.py` | ce que Proxmox ajoute : hôte, stockage, pont, VMID, adresse |

Un formulaire hérite de `PlanMixin` et fournit trois crochets : les
préréglages de chaque ressource, le nom auquel une VM retombe, et ce qu'un
verrou fige. `test_todo_deploy_form_lib.py` échoue si un formulaire redit un
geste que le socle porte déjà — c'est ce qui empêche l'architecture de
retomber en deux copies.

## Compilation de la sonde d'appel

`TODO › Exécution › Mobile › [7] Mobile - Compiler la sonde d'appel (banc)`
demande d'abord quel banc compiler : `[1]`, défaut d'Entrée, la sonde
d'appel de la phase 0, décrite ci-dessous ; `[2]`, la vraie application
aux appels vocaux allumés, à la fin de cette section. La compilation de la
sonde construit l'APK du banc avec la sonde d'appel de la phase 0 de
l'application : `compile_and_run.sh --bench --call-probe`, sans dépôt du
manifeste ni racine du workspace, whisper.cpp compris. Elle ne propose que
les dépôts de l'application qui portent la sonde, `src/call_probe/` et
`android/app/src/callspike/` tous deux présents : le principal,
`mobile/erplibre_home_mobile`, que prend Entrée, puis les autres worktrees
git de l'application, chacun avec sa branche. Elle demande ensuite
l'appareil comme la compilation ordinaire. La sonde reste éteinte dans
l'APK tant que `Options › À propos & maintenance › Sonde d'appel (banc)`
ne l'allume pas, en mode développeur, au prochain démarrage de
l'application.

Après l'appareil vient l'action : `[1]`, défaut d'Entrée, compile et
installe ; `[2]` vérifie, sans rien compiler, qu'un lancement du banc est
ignoré. Elle annonce d'abord qu'elle ferme l'application, puis l'arrête
(`adb shell am force-stop <paquet>`), ce qui coupe un appel en cours : le
lancement part toujours d'un démarrage à froid, et un arrêt qui échoue ne
lance rien. Elle vide ensuite le journal du téléphone, lance `am start -n
<paquet>/.MainActivity --es spike_join <canal>` (canal 4 sur Entrée, la
conversation directe du banc), puis lit `logcat -d` pendant 10 s au plus.
Quand le journal ne se vide pas, seules comptent les lignes datées après
l'heure du téléphone lue avant le lancement. `join_ignored` avec sa
raison, `not_debuggable` ou `probe_off`, est la réponse attendue ; une
ligne de la page comme `boot_join`, ou un `activity_create` sans
`join_ignored`, dit que le lancement rejoint l'appel, une compilation
débogable avec la sonde allumée. Rien de vu : un APK sans la sonde ou une
application qui n'a pas démarré.

Le banc `[2]` construit la vraie application aux appels vocaux allumés,
l'APK que mesure `long_test/mobile_bench_calls_spike.py --measure m5 --app
call` : `CALL_VOICE=1 compile_and_run.sh --bench`, sans dépôt du manifeste
ni racine du workspace. Il ne propose que les dépôts de l'application dont
`vite.config.ts` lit `CALL_VOICE`, le principal d'abord, puis demande un
appareil prêt ; il ne pose pas de question d'action et, après une
compilation réussie, donne la commande de m5 sur cet appareil. Une
compilation de banc, jamais une version publiée : sous `CALL_VOICE=1`,
`compile_and_run.sh` refuse de compiler sans `--bench` et fait la
compilation web en mode développement (`npm run build:dev`), qui garde les
lignes `[call]` de la page que lit m5.

## Tests uiautomator

La section Tests uiautomator de `TODO › Exécution › Mobile` lance les
scénarios de `test-uiautomator/run.py`, dans le dépôt de l'application
mobile, sur le téléphone qu'elle choisit ; un scénario qui écrit, sur un
serveur, sur le téléphone ou sur une carte, dit ce qu'il écrit et ne part
que sur un oui. `[13] Lancer tous les scénarios` lance `run.py` sans nom
de scénario, ce qui les lance tous sauf les semi-automatiques. Avant de
demander, il dit ce que chacun de ceux qui écrivent sur le téléphone y
laisse : `nfc_ui` crée un modèle de carte NFC, puis le supprime ;
`qr_generate` ajoute des lignes « QR généré » à l'historique NFC,
gardées ; `note_share` crée une note, ouvre le choix de partage d'Android
sans rien partager, puis supprime la note ; `maps` change la source de
carte active, remise à la fin, télécharge une zone hors ligne
d'OpenFreeMap, puis la supprime, et enregistre deux traces GPS dans des
notes, puis supprime ces notes. Chaque lancement, banc d'essai compris, passe la langue du TODO
à `run.py` par `UIA_LANG` (`fr` ou `en`) : sa sortie est dans cette seule
langue, quoi que dise le fichier de configuration.

`[14] Tests semi-automatiques (carte NFC)` liste les scénarios
semi-automatiques, `nfc_card` et `nfc_read_actions`, et lance celui dont
le numéro est tapé ; Entrée ne lance rien. `nfc_read_actions` écrit sur
la carte un réseau Wi-Fi au mot de passe inventé, la lit, la partage en
texte sans son mot de passe et en fait un QR code ; la lecture reste dans
l'historique NFC avec une ligne « QR généré ». Les deux demandent une
personne tenant une carte NFC de test. La commande le dit d'abord : la carte
reste loin du téléphone jusqu'à ce que le terminal dise de la tenir, car
une carte près du téléphone fait proposer par Android un choix d'app ; le
scénario attend d'abord la touche Entrée, lue sur le terminal même du
TODO, puis chaque étape attend la carte au dos du téléphone 60 s au plus ;
la carte est réécrite, jamais verrouillée ni effacée ; une note est créée
sur le téléphone, puis supprimée. Il ne part que sur un oui. Le scénario
n'agit que si
`UIA_NFC_CARD` se lit allumé (`1`, `true`, `yes` ou `oui`) ; sinon, la
commande propose de l'allumer pour ce lancement seulement, par
l'environnement de `run.py` (`UIA_NFC_CARD=1`), et le fichier de
configuration n'est jamais écrit. `[15] Configurer les tests` montre la
clé sans la demander : pour la garder allumée, écrire `UIA_NFC_CARD=1`
à la main dans le fichier. `run.py nfc_card --serial <série>`
tourne dans le terminal, ses invites affichées au fil de l'eau, et son
code de sortie reçoit la même ligne que les autres scénarios.

## Classement RAM et CPU des applis du téléphone

`TODO › Exécution › Mobile › [18] Mobile - Classement RAM et CPU des applis
du téléphone` prend le seul appareil prêt, ou le demande par son numéro,
puis affiche deux tableaux des 15 applications les plus lourdes, chaque
processus replié sur son paquet (`com.example.app:remote` compte pour
`com.example.app`). Le tableau de la RAM, en Mo, lit la section « Total
PSS by process » de `adb shell dumpsys meminfo`, sinon « Total RSS by
process », les deux formes d'Android comprises (`123,456K:` et
`123456 kB:`), suivi de la RAM totale et utilisée du téléphone. Le
tableau du CPU est une itération de `top -b -n 1 -o
PID,USER,%CPU,%MEM,RES,NAME`, un instantané où 100 % vaut un cœur entier ;
quand top refuse ces options, `dumpsys cpuinfo` prend le relais, la
moyenne de la dernière fenêtre de mesure d'Android. top passe d'abord,
pour que le parcours de meminfo ne paraisse pas dans l'instantané du CPU ;
ce parcours, où Android relève le PSS de chaque processus, est la part
coûteuse d'une lecture, et la dernière ligne donne la durée de chacune.
Entrée relit, 0 revient.

## Ports réseau des applis

`TODO › Exécution › Mobile › [19] Mobile - Ports réseau des applis (adb)`
prend le seul appareil prêt, ou le demande par son numéro, puis liste ses
sockets à l'écoute, les exposés d'abord, et ses connexions établies :
protocole, adresse et port locaux, adresse distante d'une connexion,
l'uid et l'application qui le tient. La liste vient de `ss -tuanpe`,
sinon du `netstat -tuanWep` de toybox, sinon de `/proc/net/tcp`, `tcp6`,
`udp` et `udp6` lus par `cat` ; la ligne sous les tableaux nomme la
source. L'uid mène à son paquet par `cmd package list packages -U`, sinon
`pm list packages -U` : un appId sous 10000 est un uid du système
(`root`, `system`, `shell`…), un uid d'application qu'aucun paquet ne
porte reste inconnu. Un uid du système porte son nom : celui que `ps`
donne sur le téléphone, sinon la liste `AID_*` du
`android_filesystem_config.h` d'AOSP à `android-15.0.0_r1` (`mdnsr`,
`network_stack`, `mediacodec`…). Un socket à l'écoute lié à toutes les adresses
(`0.0.0.0`, `::`, `*`) ou à l'une des adresses du téléphone est exposé
(une adresse de lien local seulement sur un lien partagé, voir plus bas) :
les autres machines de ce réseau peuvent tenter de s'y connecter ; un
socket lié à la boucle locale (`127.0.0.1`, `::1`) n'est joignable que
depuis le téléphone, par toute application qui a le droit d'utiliser le
réseau. Les ports connus portent leur nom (5555 adb par TCP, 5353 mDNS,
443 HTTPS, 8069 Odoo…). Des avis suivent : adb par TCP à l'écoute sur
5555, et un processus root ou system qui expose un socket à l'écoute, ce
que déconseillent les bonnes pratiques de sécurité réseau d'Android.

Les interfaces réseau du téléphone viennent d'abord, celle du réseau par
défaut d'Android en tête : une ligne par interface qui porte une adresse
ou une route par défaut, son genre (Wi-Fi, mobile, VPN, partage de
connexion, Ethernet), les passerelles de ses routes par défaut, ses
serveurs DNS et ses adresses, celles de lien local seulement quand elle
n'en a pas d'autre. Les adresses viennent de `ip -o addr`, les routes par
défaut de toutes les tables de routage, car Android donne à chaque réseau
sa propre table et laisse la principale vide ; `dumpsys connectivity`
ajoute le transport de chaque réseau qu'Android connaît, ses serveurs DNS
et le réseau par défaut. `lo` et le `dummy0` d'Android ne portent aucun
trafic et sont écartés. Un socket à l'écoute lié à une adresse nomme dans
son exposition l'interface qui la porte : `réseau : une adresse · Wi-Fi
(wlan0)`, `lien local · données mobiles (rmnet_data0)` ; un socket lié à
toutes les adresses reste `réseau : toutes les adresses`. Une adresse de
lien local (`fe80::/10`, `169.254.0.0/16`) ne se joint que depuis son
propre lien : elle compte comme exposée sur le Wi-Fi (Wi-Fi Direct et
Wi-Fi Aware compris), le partage de connexion ou l'Ethernet, où d'autres
appareils partagent le lien, pas sur les données mobiles, dont l'autre
bout est l'équipement de l'opérateur, ni sur un VPN. L'avis contre les
processus root et system les laisse de côté ; une ligne à part nomme les
sockets du système sur l'adresse de lien local des données mobiles, les
appels VoLTE/IMS de l'opérateur le plus probablement. Une adresse de lien
local qu'aucune interface lue ne porte se lit `lien local · interface
inconnue`, ne compte pas comme exposée, et une ligne à part nomme ses
ports, son lien pouvant être partagé.

Puis un tableau par appli, les plus exposées d'abord : une ligne
par paquet (les paquets d'un uid partagé ensemble), par uid du système ou
par uid inconnu, avec ses uid, ses ports à l'écoute, ceux exposés, ses
connexions établies et ses hôtes distants distincts. Les sockets dans un
état que le téléphone ne nomme pas (`UNKNOWN` de netstat, un code hors des
états TCP du noyau dans `/proc/net`) restent hors des tableaux des
ports : le tableau par appli les compte par propriétaire dans une colonne
`État sans nom`, montrée seulement quand il y en a, et une ligne en donne
le total sous les tableaux. Entrée relit, `u`, offert seulement quand il y en a, les
liste à partir du même relevé, une ligne par protocole, adresse locale,
état brut, uid et appli, les ports en plages ; 0 revient.

Le trafic de chaque appli suit le tableau par appli : les octets reçus et
envoyés depuis le démarrage du téléphone, en Wi-Fi et sur le réseau
mobile, puis sur les autres réseaux (Ethernet, Bluetooth…) quand il y en
a, avec à côté le nombre de sockets de l'appli dans les tableaux, les plus
gros d'abord. Ils viennent de la section `UID stats` de `dumpsys netstats
--uid`, qui écrit le type de réseau en nom ou en nombre selon la version
d'Android ; Android met ce décompte à jour par intervalles, pas en direct.
Deux lignes ne sont à aucune appli : `applis désinstallées` et `partage de
connexion`. Le tableau garde ses dix premières lignes ; `t`, offert
seulement quand il est coupé, le montre en entier à partir du même
relevé.

Chaque connexion établie nomme le réseau de son hôte distant : `boucle
locale`, `réseau local` (un réseau d'une des interfaces du téléphone, une
plage privée, une adresse de lien local ou de multidiffusion) ou
`Internet`, et une ligne sous les tableaux compte les hôtes distants
distincts de chacun. Les hôtes distants gardent leur adresse, sans nom :
TODO ne fait aucune requête DNS, et Android tient son cache DNS dans le
service `dnsresolver`, qui n'en livre aucune entrée à un shell adb.

Les processus viennent de `ps -A -o UID,PID,USER,NAME` : une ligne sous
les tableaux compte les uid du système et inconnus qui en font tourner et
leurs processus, et `p` les liste à partir du même relevé, les uid qui
tiennent des sockets d'abord. Chaque bloc donne les uid, le propriétaire,
le nombre de processus et de sockets, puis les noms des processus, `×n`
pour un nom qui tourne n fois, et le nombre de fils du noyau. Sous un uid
du système, plusieurs démons peuvent tenir un socket : la liste dit
lesquels tournent, quand ni `ss` ni `netstat` ne nomment le processus. Les
processus d'un paquet n'y figurent pas, son nom dit déjà à qui ils sont.

La dernière ligne donne la durée de lecture des ports, de la liste des
paquets, du trafic, des interfaces et des processus ; chaque commande adb
a son délai, et un délai dépassé vaut un refus : le trafic, les
interfaces ou les processus ne sont alors pas lus, et l'écran le dit sans
s'arrêter. Sans `dumpsys connectivity`,
la colonne DNS porte `?`.

Entrée relit le téléphone et compare le nouveau relevé au précédent
depuis l'ouverture de l'entrée : une première colonne `+` marque les
ports à l'écoute et les connexions apparus, et une ligne sous les
tableaux compte les nouveaux ports et connexions, les ports fermés et
les connexions parties, puis nomme les ports fermés et les connexions
parties, dix de chaque au plus, avec l'appli que leur donnait le relevé
précédent. Un socket reste le même d'un relevé à l'autre quand son
protocole, son adresse et son port locaux, son uid et, pour une
connexion, son hôte et son port distants concordent ; le nom du
processus ne compte pas, `ss` ne le donnant que pour certains sockets.
Deux relevés de sources différentes ne se comparent pas, chaque source
écrivant les sockets à sa façon, et un relevé qui n'a rien donné ne
remplace pas le précédent.

`e` exporte le relevé affiché, sans relire le téléphone, dans deux
fichiers : un `.txt` avec l'écran, le tableau du trafic entier, les
sockets dans un état sans nom et les processus, et un `.json` avec les
mêmes données sous des clés anglaises, pour un script. Le chemin se
demande sans extension ; Entrée écrit sous `cache/mobile_ports/ports_<date>`
à la racine du dépôt, que git ignore, et les deux chemins s'impriment.
Aucun des deux fichiers ne porte le numéro de série. Les adresses
publiques, celles hors de la boucle locale, des plages privées, du lien
local et de la multidiffusion, sont masquées sauf réponse `n` : chacune
devient `public-1`, `public-2`…, la même adresse gardant la même
étiquette, si bien que les hôtes distincts restent distincts et que
chaque hôte distant garde le réseau où il a été lu. Le `.json` ne nomme
que les paquets des uid que montre le relevé, pas toutes les applis
installées. Un fichier qui existe déjà ne se remplace que sur `o` ; les
fichiers s'écrivent en 0600, un dossier créé pour eux en 0700.

## Banc d'essai mobile

`TODO › Exécution › Mobile › [20] Banc d'essai mobile (TUI)` ouvre un
écran Textual dans son propre processus. Il fait tourner sur cet ordinateur
une pile de serveurs jetable pour les scénarios uiautomator de
l'application mobile, que le téléphone joint par le Wi-Fi ; un passage ne
demande aucune confirmation, et un état cassé se répare par une remise à
zéro.

- **Ce qu'il démarre** : Odoo 18.0 sur la base `mobile_bench`, copiée du
  gabarit `mobile_bench_tpl` (`mail`, `project`, `crm`,
  `erplibre_mobile_chat`, sans données de démonstration, utilisateurs
  `bench_phone`, `bench_peer` et `bench_emu`, le groupe « Bench chat », le
  canal « Bench channel » et deux conversations directes) ; deux
  mandataires inverses devant lui, http et https ; ntfy lancé depuis son
  binaire, jamais le service système ; un répondeur STUN, seule rangée
  `mail.ice.server` de la base ; le pair web d'appel.
  `erplibre_mobile_chat` est exporté de `ERPLibre/18.0_mobile_chat` par
  `git archive` ; ce dépôt n'est récupéré que sur demande, jamais extrait ni
  remis à zéro. Seuls ces deux noms de base peuvent être supprimés ou remis
  à zéro.
- **Ports** : Odoo `18069` sur la boucle locale seulement ; http `18080`,
  https `18443`, ntfy http `18090` et https `18453`, STUN UDP `3478`, sur
  l'adresse LAN seulement, jamais `0.0.0.0`. Sans IPv4 LAN, le banc refuse
  de démarrer. Le schéma par défaut est https ; http envoie les mots de
  passe en clair sur le réseau local.
- **Le pair web d'appel** : un Chromium sans écran par pair (`a`, `b`…),
  chacun connecté sous un utilisateur du banc et faisant tourner le vrai
  client web d'Odoo sur `http://127.0.0.1:18069` ; son micro est une
  tonalité de 440 Hz, et les noms d'hôte mDNS sont coupés pour qu'un
  téléphone joigne ses candidats d'hôte. Son serveur de contrôle n'écoute
  que `127.0.0.1`, au port écrit dans `cache/mobile_bench/callpeer/port`,
  et chaque commande exige `Authorization: Bearer <BENCH_CALLPEER_TOKEN>`
  de `bench.env` : `POST /peer/<nom>/<commande>` avec ses arguments en
  JSON (`login`, `open`, `call`, `accept`, `decline`, `hangup`, `mute`,
  `state`, `stats`, `capture`, `mail_data`). Les mots de passe et le jeton
  lui arrivent par son environnement, jamais par sa ligne de commande. Il
  passe par Selenium seulement quand `chromedriver` est dans le PATH, sinon
  directement par le protocole DevTools ; Selenium Manager ne part jamais.
  Un pair qui ne démarre pas laisse le banc dégradé.
- **Essai de fumée des appels** : `long_test/mobile_bench_calls_smoke.py
  --root <checkout> [--capture <dossier>]`, sur un banc démarré dont la
  base porte `bench_emu` (`r` reconstruit une base plus ancienne) : deux
  pairs web, `bench_peer` et `bench_emu`, appellent, décrochent, échangent
  de l'audio, coupent le micro, raccrochent, puis sonnent et refusent dans
  une conversation directe. `--capture` écrit les dix-sept fichiers de
  référence du protocole d'appel, le SDP raccourci et les adresses IP
  remplacées par des adresses de documentation. Code 0 réussite, 1 échec,
  2 refus.
- **Fichiers** : les secrets dans `private/mobile_bench/` (0700, ignoré par
  git, fichiers secrets en 0600), les données de travail dans
  `cache/mobile_bench/`. Les scénarios lisent
  `private/mobile_bench/uiautomator.env` ; `private/mobile/uiautomator.env`
  n'est jamais écrit.
- **L'autorité, installée une fois** : le certificat https vient d'une
  autorité à part, « ERPLibre mobile bench test CA ». La touche `i` envoie
  `ca.crt` dans le dossier Download du téléphone et affiche les étapes :
  Paramètres › Sécurité › Chiffrement et identifiants › Installer un
  certificat › Certificat CA (Android exige un verrouillage d'écran). Seul
  le certificat quitte l'ordinateur, jamais sa clé. L'APK du banc (`b`,
  `compile_and_run.sh --bench`) fait confiance aux autorités de
  l'utilisateur ; la compilation normale, non.
- **Retirer l'autorité** : une autorité de l'utilisateur peut signer
  n'importe quel nom ; quand le banc ne sert plus, supprimer « ERPLibre
  mobile bench test CA » dans Paramètres › Sécurité › Identifiants de
  l'utilisateur.
- **Jamais de désinstallation** : l'APK passe par `adb install -r`
  seulement, qui garde les données de l'application. Une application signée
  par une autre clé répond `INSTALL_FAILED_UPDATE_INCOMPATIBLE` ; le banc
  s'arrête alors sur son message, et ne désinstalle ni n'efface jamais les
  données de l'application. Il ne modifie ni ne supprime jamais une
  application déjà ajoutée dans l'app.

Onglets `1` à `5` : Serveur (créer, remettre à zéro, supprimer,
démarrer/arrêter, schéma, certificat, module, utilisateurs), Téléphone
(Wi-Fi, appairage, APK, `bench_setup`, prérequis du push, autorité), Tests
(cible, scénarios, résultats), Émulateurs, Journal. En quittant, l'écran
demande s'il faut arrêter les serveurs ou les laisser tourner.

Une ligne de suivi, sous l'en-tête, suit l'action en cours, une seule à la
fois : un indicateur qui tourne, son nom, le temps écoulé, son étape et sa
dernière ligne de sortie. La compilation de l'APK montre l'étape de
`compile_and_run.sh` (bundle web, synchronisation Capacitor, Gradle avec sa
tâche en cours, `adb install -r`) ; la sortie de Gradle passe par un tube,
il n'affiche donc aucun pourcentage et la tâche en cours est le seul
avancement montré. Un run de scénarios montre le scénario et la
vérification en cours avec ses comptes d'OK et d'échecs. À la fin, la ligne
garde ✅, ❌ avec sa raison, ou ⏹ jusqu'à l'action suivante. Une autre
touche d'action est refusée pendant ce temps ; `Échap` annule la
compilation de l'APK ou un run de scénarios (son groupe de processus est
arrêté), les autres actions vont à leur terme, et quitter pendant une
action demande s'il faut l'attendre. L'annulation est liée à l'action pour
laquelle on l'a demandée et n'atteint jamais la suivante ; ⏹ ne s'affiche
que quand le banc confirme avoir arrêté quelque chose, sinon l'action finit
sur son issue réelle.

Pendant un run de scénarios, le tableau des résultats de l'onglet Tests
gagne une ligne dès qu'une vérification commence (⏳ et son temps écoulé),
qui devient ✅, ❌ ou ⏭ avec sa durée et son détail quand son statut
arrive ; une vérification encore ouverte à la fin du run devient ⏹ annulé
si le banc a confirmé l'annulation, ⚠ interrompue sinon (échéance,
plantage, sortie prématurée). Le résumé final de run.py n'ajoute aucune
ligne. Chaque run
(`Entrée` sur Tests, `a` pour `bench_setup`) garde son propre journal,
`cache/mobile_bench/runs/<AAAAmmjj-HHMMSS>-<scénarios>.log`, les scénarios
joints par `+` (dossier en 0700, fichier en 0600) : la ligne de commande de run.py,
chaque ligne de sortie à son arrivée avec les secrets du banc masqués, puis
un résumé (chaque vérification avec son statut et son détail, totaux,
durée, signification de la sortie, captures). Les 50 plus récents restent.
L'onglet Tests montre le chemin du dernier, `g` l'ouvre, et la fin de la
ligne de suivi le nomme ; au lancement de l'écran, le dernier est le
journal le plus récent de ce dossier.

## Émulateurs

`TODO › Exécution › Mobile › [21] État des émulateurs` lit, sans rien
démarrer ni arrêter, une ligne par AVD du dossier des AVD
(`$ANDROID_AVD_HOME`, sinon `~/.android/avd`) : API, ABI, Play Store, profil
d'appareil, taille sur le disque ; ceux qui tournent viennent d'abord, avec
leur numéro de série adb, leur état (démarre ou prêt), leur PID, leur durée,
leur mémoire, leur version de WebView et leur taille d'écran. Suit une
ligne de Rendu graphique par AVD : pour un émulateur en marche, le mode
de rendu avec lequel il a démarré, lu dans sa ligne de commande
(`/proc/<pid>/cmdline` : `-gpu host` est matériel, `swiftshader*` ou
`swangle*` logiciel, sans `-gpu` auto, toute autre valeur montrée telle
quelle), puis le moteur de rendu qu'emploie réellement un émulateur prêt,
lu dans la ligne `GLES:` de `dumpsys SurfaceFlinger`
(`GPU auto → logiciel (SwiftShader)`, `GPU matériel → <GPU de l'hôte>`,
`?` quand il ne se lit pas, `–` pendant qu'il démarre) ; pour un AVD
arrêté, le mode retenu pour son prochain démarrage, sinon auto
(`GPU auto, au prochain démarrage`). Suivent les vérifications de
l'environnement — `/dev/kvm`, le SDK, `emulator`, `sdkmanager`,
`avdmanager`, adb, le GPU de l'ordinateur (un nœud de rendu
`/dev/dri/renderD*`), l'espace libre sous le SDK —, chaque échec avec le
geste qui le corrige.

`[22] Démarrer un émulateur` choisit un AVD arrêté, demande avec fenêtre ou
sans, un démarrage à froid ou rapide et le mode de rendu : auto (sans
`-gpu`, le `hw.gpu.mode` de l'AVD décide), matériel (`-gpu host`, le GPU de
l'ordinateur par son pilote OpenGL, avec fenêtre seulement, par XWayland
avec `QT_QPA_PLATFORM=xcb` dans une session Wayland, donc proposé là
seulement quand `DISPLAY` est posé) ou logiciel
(`-gpu swiftshader_indirect`) ; Entrée garde le dernier choix de l'AVD,
sinon auto. Il le lance détaché, son journal dans
`private/mobile/emulators/<avd>.log` ; une ligne de progression suit le
démarrage, et Ctrl+C rend la main au menu pendant qu'il continue de
démarrer. `[23] Arrêter un émulateur` l'arrête par sa console
(`adb emu kill`), attend son processus, puis envoie SIGTERM à ce seul PID
une fois que `ps` montre qu'il porte encore cet AVD. `[24] Redémarrer un
émulateur` l'arrête et le relance avec les options de son dernier
démarrage, mode de rendu compris, ou les demande ; un mode matériel
retenu qui ne peut pas servir (sans fenêtre, ou Wayland sans XWayland)
cède la place à auto, ce qu'il dit. `[25] Arrêter tous les émulateurs`
demande d'abord.

`[26] Créer un émulateur` n'impose aucun profil d'appareil : il copie le
téléphone de référence, le seul prêt en USB, sinon le seul en Wi-Fi adb ;
un émulateur ne l'est jamais. Avec plusieurs téléphones ou aucun, il liste
les téléphones joignables (modèle, numéro de série réduit à ses 4 derniers
caractères, lien) et les profils d'avdmanager, sans défaut, et Entrée seule
ne crée rien. Un numéro Wi-Fi se réduit sur son nom mDNS avant `._adb`, ou
sur son hôte en gardant son `:port` entier. Un profil d'avdmanager tapé,
seul choix quand aucun téléphone n'est joignable, sert tel quel, sans
copie d'écran. Le téléphone n'est que lu (`getprop`, `wm size`,
`wm density`, la valeur forcée avant la physique) : son modèle donne le
profil d'avdmanager (`Pixel 9 Pro` → `pixel_9_pro`) quand avdmanager le
liste, sinon le profil générique de téléphone le plus proche
(`medium_phone`, `small_phone`) est pris et `config.ini` reçoit l'écran du
téléphone (`hw.lcd.width`, `hw.lcd.height`, `hw.lcd.density`). La
référence, son écran, sa densité, son API et le profil s'affichent, puis se
confirment (Oui par défaut). Il choisit ensuite une image système
installée, celle de l'API du téléphone proposée sur Entrée, et demande le
nom (`ERPLibre_API_<n>`, `_play` pour le Play Store), la navigation à
partir de l'API 29 (trois boutons ou gestes), la mémoire vive et la
partition de données, chacun avec un défaut sur Entrée ; `avdmanager create
avd` tourne sans le terminal, puis `config.ini` reçoit la mémoire, la
partition de données et `hw.mainKeys=no`. La navigation se pose par
`cmd overlay` au premier démarrage prêt lancé par le menu.
`[27] Télécharger une image système` montre l'identifiant du paquet, sa
taille d'après le cache de sdkmanager et l'espace libre, demande, puis
laisse `sdkmanager` au terminal, qui demande une licence pas encore
acceptée. `[28] Supprimer un émulateur`
(`avdmanager delete avd`) et `[29] Effacer les données d'un émulateur`
(`emulator -wipe-data`) ne prennent qu'un AVD arrêté, et seulement une fois
son nom retapé ; l'effacement le lance avec son mode de rendu retenu, avec
le même repli sur auto. Seuls les numéros de série `emulator-<port>` reçoivent une
commande. Un téléphone ne reçoit les commandes de lecture qui le décrivent
(`getprop`, `wm size`, `wm density`) que lorsqu'il est la référence d'une
création.

La section Application sur un émulateur vise un émulateur prêt, le seul
pris d'office. `[30] Installer l'application sur un émulateur` installe
l'APK de débogage
(`mobile/erplibre_home_mobile/android/app/build/outputs/apk/debug/app-debug.apk`)
par `adb install -r` seul, qui garde les données de l'application, une
fois qu'il porte les bibliothèques natives de l'ABI de l'émulateur
(`lib/x86_64/`), ce que donne une compilation `ALL_ABIS=1` ; sinon il dit
comment en compiler un et propose la compilation. Une application signée
par une autre clé n'est jamais désinstallée. `[31] Lancer l'application
sur un émulateur` lance `am start -n ca.erplibre.home/.MainActivity`.
`[32] Capture d'écran d'un émulateur` enregistre
`private/mobile/screenshots/<avd>-<horodatage>.png` (dossier 0700, fichier
0600) et affiche son chemin. `[33] WebView d'un émulateur` montre la
version de WebView face au minimum de l'application ; sur une image avec
Play Store, il ouvre sur l'émulateur la page WebView du Play Store, qui
demande une fois de se connecter à un compte Google ; sans Play Store,
l'image ne peut pas mettre sa WebView à jour, et une image
`google_apis_playstore` est l'issue.

La section Instantanés et simulation vise elle aussi un émulateur prêt.
`[34] Instantanés d'un émulateur` liste les instantanés de sa console
(`adb emu avd snapshot list`) et celui chargé dans la session, puis en
enregistre un (`avd snapshot save`) sous un nom de lettres, chiffres, `_`
et `-`, en charge un (`avd snapshot load`) après un oui, et n'en remplace
ou n'en supprime un (`avd snapshot delete`) qu'une fois son nom retapé.
`[35] Simuler réseau et batterie sur un émulateur` montre mode avion,
Wi-Fi, données mobiles, débit, latence, niveau de batterie et chargeur,
puis allume ou coupe le Wi-Fi et les données (`svc wifi`, `svc data`),
active ou désactive le mode avion (`cmd connectivity airplane-mode`), pose
un profil gsm, edge, umts, lte ou full (`network speed`, `network
delay`), un niveau de batterie (`power capacity`), branche ou débranche le
chargeur (`power ac`, `power status`), ou remet tout à la normale ; l'état
est montré de nouveau après chaque action. Débit, latence et batterie
tiennent jusqu'à l'arrêt de l'émulateur ; réseau et mode avion sont des
réglages d'Android, qui restent.

## Envoyer musique et vidéos dans un album

`TODO › Exécution › Mobile › [37] Mobile - Envoyer musique et vidéos dans
un album (adb)` prend le seul appareil prêt, ou le demande par son numéro,
puis ouvre un navigateur de l'ordinateur pour choisir les fichiers ou
dossiers à envoyer, un dossier donnant les fichiers de son premier niveau.
Il part du dossier personnel, ou de celui du dernier choix de la séance,
et atténue les fichiers sans extension de média. Chaque fichier est reconnu à ses 512 premiers octets, avec la
table de `MediaSniff` de l'application (MP3, FLAC, WAV, AMR, Ogg Opus,
Vorbis ou FLAC, la famille MP4, Matroska et WebM, MPEG-TS, AAC) : une page
ou un document renommé `.mp3` est écarté, comme un fichier dont les octets
contredisent l'extension et un fichier de plus de 4 Gio, le plus grand
qu'une carte FAT32 porte. Un nom sans extension de média reçoit celle que
donnent ses octets. Un envoi compte au plus 500 fichiers. Un second
navigateur parcourt ensuite les dossiers du téléphone par adb, à partir de
`/sdcard/Music` : il ne monte pas plus haut que le stockage partagé
`/sdcard` (aussi `/storage/emulated/0`) et les cartes `/storage/XXXX-XXXX`,
listés au-dessus d'eux, et compte les fichiers d'un dossier sans les
lister. `s` choisit le dossier affiché comme album, jamais le haut d'un
volume ; `n` y nomme un nouvel album, dont le nom est refusé, jamais
changé, s'il dépasse 240 octets, commence par un point ou porte
`" * / : < > ? \ |` ; `r` relit le dossier. Chaque dossier se lit une
fois par `ls`, et un dossier illisible, ou un appareil disparu, affiche
une ligne dans la liste. Un nouvel album dont le nom, sans casse, est celui d'un dossier existant rejoint ce
dossier, puisque FAT et le stockage partagé du téléphone comparent les
noms sans casse, et ne se crée qu'après la confirmation de l'envoi.
L'espace libre que lit `df` doit couvrir les fichiers et 512 Mio de plus,
sinon rien ne part.

| Touche | Fichiers de l'ordinateur | Dossiers du téléphone |
|--------|--------------------------|-----------------------|
| ↑ ↓, Page préc./suiv. | déplacer | déplacer |
| Entrée | ouvrir un dossier, marquer un fichier, valider sur la ligne « ✓ » | ouvrir un dossier, choisir sur la ligne « ✓ » |
| Espace | marquer ou démarquer un fichier ou un dossier | |
| ← ou Retour arrière | dossier parent | dossier parent, puis les volumes |
| `s` | valider les entrées marquées | choisir le dossier affiché |
| `n` | | nommer un nouvel album ici |
| `r` | | relire le dossier |
| `t` | taper les chemins plutôt | taper le dossier plutôt |
| `q` ou Échap | annuler | annuler |

`t`, un terminal sans urwid, ou une entrée qui n'est pas un terminal
ramènent les questions : des chemins tapés ou glissés dans le terminal,
puis le dossier des albums (`/sdcard/Music` sur Entrée, ou un autre
dossier sous `/sdcard/` ou `/storage/`) et un album par son numéro, ou `n`
pour un nouveau.

Après une confirmation, chaque fichier part par `adb push`, sa
progression affichée. `adb push` écrase sans rien dire un fichier du même
nom : les noms du dossier se lisent donc d'abord sur le téléphone, et un
nom déjà présent, comparé sans casse, garde les deux fichiers, le nouveau
recevant « (2) », « (3) »… Chaque fichier envoyé est annoncé au scanner de
médias d'Android. Ctrl+C pendant un envoi retire du téléphone ce fichier
partiel et s'arrête, les fichiers déjà envoyés restant ; un envoi en échec
est retiré aussi, et le fichier suivant part. Un nouvel album resté vide
est retiré. L'entrée ne lit pas les dossiers de la bibliothèque de
l'application : Médias › Rebalayer y liste l'album quand son dossier se
trouve dans l'un d'eux, ou avec « Tous les médias du téléphone » activé.