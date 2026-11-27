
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

