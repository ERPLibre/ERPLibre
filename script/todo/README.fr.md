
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