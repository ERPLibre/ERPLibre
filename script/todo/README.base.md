<!---------------------------->
<!-- multilingual suffix: en, fr -->
<!-- no suffix: en -->
<!---------------------------->

<!-- [en] -->
TODO is an assistant robot to use ERPLibre
Execute it with `./script/todo/todo.py` or `make todo`.

For a new project, copy todo_example.json to private/todo/todo_override.json | private/todo/todo_override_private.json and edit it.

The `mail/` package is the mail client reachable from `Assistant > Mail`:
several IMAP/SMTP accounts, a local cache, and a Textual TUI. See
[../../doc/EMAIL.md](../../doc/EMAIL.md).

## Session log

Each run writes a log under `~/.local/state/erplibre/todo/`
(`$XDG_STATE_HOME/erplibre/todo/` when set); TODO prints its path on entry
and on exit. It keeps what TODO prints — menus, verdicts, reports — with the
colour codes removed, a menu shown again written once, and a full-screen
display left out; the loggers' messages, the DEBUG ones of the repository's
own scripts included, which the console does not show; and, for every command
TODO runs, the command, its output and its exit code, or only the command and
its exit code when the command needs the terminal, its output then staying on
screen. What is typed at a prompt is not recorded, though a line TODO prints
back with an answer in it is. Everything in it, log messages and crash
traceback included, goes through the masking the screen uses: secret options
and variables, configuration lines such as `admin_passwd = …`,
credentials in a URL, GitHub and GitLab tokens, JSON keys, `odoo-bin -w`,
`sshpass -p`, `curl -u` and private keys. Masking is a last line of defence,
not a guarantee: a secret printed in an unknown form stays, so the file is
private (0600, in a 0700 directory). The 30 most recent logs are kept;
`ERPLIBRE_TODO_LOG=0` turns it off.

## Where the code lives

`todo.py` carries the menus and the general helpers. Everything around a
single subject sits in its own file, and the whole thing is assembled by
mixins on the `TODO` class — one file, one subject, its header states its
boundary.

| File | What it owns |
|------|--------------|
| `todo.py` | the menus, the configuration, the general helpers |
| `qemu_menu.py` | the QEMU/KVM menu, the image catalogue, the statistics |
| `qemu_deploy.py` | deciding then running a deployment |
| `qemu_install.py` | the recipes run inside a VM |
| `qemu_manage.py` | lifecycle, disks, hardware, cleanup, addresses |
| `qemu_access.py` | SSH, tunnels, consoles, Android emulator |
| `proxmox_menu.py` | the same, on a REMOTE Proxmox VE host |
| `system_menu.py` | the System menu, grouped in sections: overview, disk, memory, process resources, incidents and logs |
| `system_fd.py`, `system_fd_menu.py` | open file descriptors per process, watching, `prlimit` and the session default limit |
| `system_journal.py`, `system_journal_menu.py` | `journalctl` queries, grouping, ready searches, journal persistence |
| `system_crash.py`, `system_crash_menu.py` | coredumps recorded by systemd-coredump, descriptors at the crash, `coredumpctl info` and `debug` |
| `system_io.py`, `system_io_menu.py` | IO pressure, disk and per-process throughput, the external tools (iotop, pidstat, iostat, btop) |
| `system_aide.py` | the command cheat sheet, a pure table by theme |
| `system_watch.py`, `system_watch_copie.py`, `system_watch_service.py`, `system_watch_menu.py` | the background watch: one pass and its notifications, the standalone copy it runs from, the user units and install plans, the System menu entry [14] |
| `system_plan_menu.py`, `system_conf.py`, `system_rapport.py`, `system_sudo.py` | the shared confirm-and-run protocol, the systemd configuration precedence, reports saved under `private/diagnostic/`, the sudo flow of the programs that read as root |
| `mobile_adb.py`, `mobile_menu.py` | the Mobile menu: Android devices over adb, adb over Wi-Fi set up through the cable or paired without one, phone logs filtered on the Stream Deck or the ERPLibre Home app, copied under `private/mobile/` |
| `ops_menu.py` | the Production menu: updating the modules of an instance run by systemd on this host, through `script/odoo/update_module.py` |
| `ops_menu.py` | the Production menu for an instance run by systemd on this host: update its modules (`script/odoo/update_module.py`), back it up, check, test-restore or restore its backups (`script/database/odoo_backup.py`), install its scheduled backup (`script/systemd/install_backup_timer.py`) |
| `ops_menu.py` | the Production menu for an instance run by systemd on this host: update its modules (`script/odoo/update_module.py`), back it up, check, test-restore or restore its backups (`script/database/odoo_backup.py`), install its scheduled backup (`script/systemd/install_backup_timer.py`), read its Odoo journal (`script/odoo/log_check.py`), list and resend its failed outgoing mails (`script/odoo/mail_retry.py`) |
| `ops_menu.py` | the Production menu for an instance run by systemd on this host: update its modules (`script/odoo/update_module.py`), back it up, check, test-restore or restore its backups (`script/database/odoo_backup.py`), install its scheduled backup (`script/systemd/install_backup_timer.py`), read its Odoo journal (`script/odoo/log_check.py`), list and resend its failed outgoing mails (`script/odoo/mail_retry.py`), check its health or a public URL (`script/odoo/health_check.py`), warm up its cache (`script/odoo/warmup_http.py --deep`) |
| `proxmox_menu.py` | the same, on a REMOTE Proxmox VE host, plus its read-only performance audit (`script/proxmox/host_perf_audit.py`, sent over ssh) |
| `ops_menu.py` | the Production menu for an instance run by systemd on this host: update its modules (`script/odoo/update_module.py`), back it up, check, test-restore or restore its backups (`script/database/odoo_backup.py`), list its orphan tables, export one then drop it (`script/database/orphan_tables.py`), install its scheduled backup (`script/systemd/install_backup_timer.py`), read its Odoo journal (`script/odoo/log_check.py`), list and resend its failed outgoing mails (`script/odoo/mail_retry.py`), check its health or a public URL (`script/odoo/health_check.py`), warm up its cache or a public URL (`script/odoo/warmup_http.py --deep`), install its warm-up after each start (`script/systemd/install_warmup_unit.py`), schedule its health check or that of this Proxmox VE host (`script/systemd/install_health_timer.py`), audit the performance of this host, read-only (`script/proxmox/host_perf_audit.py`). The root names the instance and its profile, then opens one submenu per subject; every command carries `--service` when the tool targets a unit and `--profile <absolute path>` |
| `ops_settings.py` | the settings of the Production menu: the instance (remembered per checkout), the profile `private/production/<unit>.json` and the host profiles, the line-by-line editor, saving (check by this checkout's tools, retention preview, reinstall offer), KeePass secrets and their temporary 0600 file in a tmpfs, the command built from the profile, and `_ask_ui`, the "form or questions" choice shared with the QEMU deployment and the migration |
| `ops_settings_form.py` | the Textual form of the profile, drawn from the catalogue of the tools' options, with no secret input |

The two deployment forms — libvirt here, Proxmox over there — ask the same
questions, so they share a foundation rather than each holding a copy:

| File | What it owns |
|------|--------------|
| `deploy_form_lib.py` | pure logic (sizes, plan, totals, spec), the shared CSS, the resource-row factory, the progress view |
| `deploy_form_plan.py` | the plan's gestures: overrides, locks, copies, renaming, free values |
| `qemu_deploy_form.py` | what QEMU/KVM adds: desktops, tools, branches, install profiles |
| `proxmox_deploy_form.py` | what Proxmox adds: host, storage, bridge, VMID, address |

A form inherits `PlanMixin` and provides three hooks: which presets each
resource offers, the name a VM would fall back to, and what a lock freezes.
`test_todo_deploy_form_lib.py` fails if a form redefines a gesture the
foundation already carries — that is what keeps the architecture from drifting
back into two copies.

## Production menu

`TODO › Execute › Production` opens on a header that names the instance
and its profile, then eight entries at most per screen:

```text
[1] Choose the instance          the systemd unit, remembered per checkout
── Operate ──
[2] Update                       update modules, simulate only
[3] Backups                      now, status / test restore, restore /
                                 orphan tables: list, export then drop
[4] Journal and mail             Odoo journal / failed outgoing mail
[5] Health and warm-up           this instance, public URLs, deep warm-up
[6] Host audit                   audit of this machine, its settings, JSON report
── Configure ──
[7] systemd timers               status and credentials, install or update, remove
[8] Settings                     edit, show, check, KeePass secrets, delete /
                                 host audit settings
```

`Production settings interface` in `TODO › Configuration` ([7], under the
Production section) chooses how the settings are edited: ask each time,
the Textual form, or line-by-line questions. Profile format and rules:
[../../doc/PRODUCTION.md](../../doc/PRODUCTION.md).


<!-- [fr] -->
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
| `system_menu.py` | le menu Système, rangé en sections : vue d'ensemble, disque, mémoire, ressources des processus, incidents et journaux |
| `system_fd.py`, `system_fd_menu.py` | les descripteurs ouverts par processus, la surveillance, `prlimit` et la limite par défaut de la session |
| `system_journal.py`, `system_journal_menu.py` | les requêtes `journalctl`, le regroupement, les recherches prêtes, la persistance du journal |
| `system_crash.py`, `system_crash_menu.py` | les plantages enregistrés par systemd-coredump, les descripteurs au plantage, `coredumpctl info` et `debug` |
| `system_io.py`, `system_io_menu.py` | la pression d'IO, les débits des disques et des processus, les outils externes (iotop, pidstat, iostat, btop) |
| `system_aide.py` | l'aide-mémoire des commandes, une table pure rangée par thème |
| `system_watch.py`, `system_watch_copie.py`, `system_watch_service.py`, `system_watch_menu.py` | la surveillance en arrière-plan : un passage et ses notifications, la copie autonome qui le lance, les unités utilisateur et leurs plans d'installation, l'entrée [14] du menu Système |
| `system_plan_menu.py`, `system_conf.py`, `system_rapport.py`, `system_sudo.py` | le protocole commun de confirmation, la priorité des configurations systemd, les rapports sauvés dans `private/diagnostic/`, le flux sudo des programmes qui lisent en root |
| `mobile_adb.py`, `mobile_menu.py` | le menu Mobile : les appareils Android par adb, adb par Wi-Fi configuré par le câble ou appairé sans câble, les journaux du téléphone filtrés sur le Stream Deck ou l'application ERPLibre Home, copiés dans `private/mobile/` |
| `ops_menu.py` | le menu Production : mettre à jour les modules d'une instance servie par systemd sur ce poste, par `script/odoo/update_module.py` |
| `ops_menu.py` | le menu Production d'une instance servie par systemd sur ce poste : mettre à jour ses modules (`script/odoo/update_module.py`), la sauvegarder, vérifier, essayer ou restaurer ses sauvegardes (`script/database/odoo_backup.py`), installer sa sauvegarde planifiée (`script/systemd/install_backup_timer.py`) |
| `ops_menu.py` | le menu Production d'une instance servie par systemd sur ce poste : mettre à jour ses modules (`script/odoo/update_module.py`), la sauvegarder, vérifier, essayer ou restaurer ses sauvegardes (`script/database/odoo_backup.py`), installer sa sauvegarde planifiée (`script/systemd/install_backup_timer.py`), lire son journal Odoo (`script/odoo/log_check.py`), lister et renvoyer ses courriels sortants en échec (`script/odoo/mail_retry.py`) |
| `ops_menu.py` | le menu Production d'une instance servie par systemd sur ce poste : mettre à jour ses modules (`script/odoo/update_module.py`), la sauvegarder, vérifier, essayer ou restaurer ses sauvegardes (`script/database/odoo_backup.py`), installer sa sauvegarde planifiée (`script/systemd/install_backup_timer.py`), lire son journal Odoo (`script/odoo/log_check.py`), lister et renvoyer ses courriels sortants en échec (`script/odoo/mail_retry.py`), vérifier sa santé ou celle d'une URL publique (`script/odoo/health_check.py`), préchauffer son cache (`script/odoo/warmup_http.py --deep`) |
| `proxmox_menu.py` | la même chose, sur un hôte Proxmox VE DISTANT, plus son audit de performance en lecture seule (`script/proxmox/host_perf_audit.py`, envoyé par ssh) |
| `ops_menu.py` | le menu Production d'une instance servie par systemd sur ce poste : mettre à jour ses modules (`script/odoo/update_module.py`), la sauvegarder, vérifier, essayer ou restaurer ses sauvegardes (`script/database/odoo_backup.py`), lister ses tables orphelines, en exporter une puis la supprimer (`script/database/orphan_tables.py`), installer sa sauvegarde planifiée (`script/systemd/install_backup_timer.py`), lire son journal Odoo (`script/odoo/log_check.py`), lister et renvoyer ses courriels sortants en échec (`script/odoo/mail_retry.py`), vérifier sa santé ou celle d'une URL publique (`script/odoo/health_check.py`), préchauffer son cache ou une URL publique (`script/odoo/warmup_http.py --deep`), installer son préchauffage après chaque démarrage (`script/systemd/install_warmup_unit.py`), planifier sa santé ou celle de cet hôte Proxmox VE (`script/systemd/install_health_timer.py`), auditer la performance de ce poste, en lecture seule (`script/proxmox/host_perf_audit.py`). La racine nomme l'instance et son profil, puis ouvre un sous-menu par thème ; chaque commande porte `--service` quand l'outil vise une unité et `--profile <chemin absolu>` |
| `ops_settings.py` | les réglages du menu Production : l'instance (mémorisée par checkout), le profil `private/production/<unité>.json` et les profils d'hôte, l'éditeur ligne par ligne, l'enregistrement (vérification par les outils de ce checkout, aperçu de rétention, proposition de réinstallation), les secrets KeePass et leur fichier 0600 temporaire dans un tmpfs, la commande construite depuis le profil, et `_ask_ui`, le choix « formulaire ou questions » partagé avec le déploiement QEMU et la migration |
| `ops_settings_form.py` | le formulaire Textual du profil, tiré du catalogue des options des outils, sans aucune saisie de secret |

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

## Menu Production

`TODO › Exécution › Production` s'ouvre sur un en-tête qui nomme l'instance
et son profil, puis huit entrées au plus par écran :

```text
[1] Choisir l'instance           l'unité systemd, mémorisée par checkout
── Exploiter ──
[2] Mise à jour                  mettre à jour des modules, simuler seulement
[3] Sauvegardes                  maintenant, état / essai, restauration /
                                 tables orphelines : liste, export puis
                                 suppression
[4] Journal et courriels         journal d'Odoo / courriels sortants en échec
[5] Santé et préchauffage        cette instance, URL publiques, préchauffage
[6] Audit de l'hôte              audit de ce poste, ses réglages, rapport JSON
── Configurer ──
[7] Minuteries systemd           état et credentials, installer ou mettre à
                                 jour, retirer
[8] Réglages                     modifier, afficher, vérifier, secrets
                                 KeePass, supprimer / réglages de l'audit
```

`Interface des réglages de production` dans `TODO › Configuration` ([7],
sous la section Production) choisit comment les réglages s'éditent :
demander à chaque fois, le formulaire Textual, ou les questions ligne par
ligne. Format et règles du profil :
[../../doc/PRODUCTION.fr.md](../../doc/PRODUCTION.fr.md).
