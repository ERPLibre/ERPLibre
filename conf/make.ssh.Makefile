#######
# SSH #
#######

# Connection variables (override on command line or via environment)
SSH_HOST ?=
SSH_USER ?= erplibre
SSH_PORT ?= 22
SSH_KEY  ?=
SSH_PATH ?= ~/erplibre_deploy_2

# Target to run remotely via ssh_make
SSH_TARGET ?= run

# Build SSH/rsync options from variables
_SSH_KEY_OPT = $(if $(SSH_KEY),-i $(SSH_KEY),)
_SSH_CMD     = ssh -p $(SSH_PORT) -o StrictHostKeyChecking=accept-new $(_SSH_KEY_OPT)
_RSYNC_SSH   = ssh -p $(SSH_PORT) -o StrictHostKeyChecking=accept-new $(_SSH_KEY_OPT)

define _require_host
	@test -n "$(SSH_HOST)" || \
		(echo "Error: SSH_HOST is required. Usage: make $@ SSH_HOST=hostname [SSH_USER=erplibre] [SSH_PORT=22] [SSH_KEY=~/.ssh/id_rsa]" && exit 1)
endef

# Test SSH connectivity
.PHONY: ssh_check
ssh_check:
	$(call _require_host)
	$(_SSH_CMD) $(SSH_USER)@$(SSH_HOST) "echo 'SSH connection to $(SSH_HOST) OK && uname -a'"

# Sync project files to remote (excludes venvs, addons, odoo sources, git)
.PHONY: ssh_push
ssh_push:
	$(call _require_host)
	rsync -avz --delete \
		--exclude='.venv.*/' \
		--exclude='addons/' \
		--exclude='odoo12.0/' \
		--exclude='odoo13.0/' \
		--exclude='odoo14.0/' \
		--exclude='odoo15.0/' \
		--exclude='odoo16.0/' \
		--exclude='odoo17.0/' \
		--exclude='odoo18.0/' \
		--exclude='.git/' \
		--exclude='private/' \
		--exclude='*.pyc' \
		--exclude='__pycache__/' \
		-e "$(_RSYNC_SSH)" \
		./ $(SSH_USER)@$(SSH_HOST):$(SSH_PATH)/

# Install ERPLibre on remote server (Odoo 18 default)
.PHONY: ssh_install
ssh_install:
	$(call _require_host)
	$(_SSH_CMD) $(SSH_USER)@$(SSH_HOST) "cd $(SSH_PATH) && make install_odoo_18"

# Start Odoo on remote server
.PHONY: ssh_run
ssh_run:
	$(call _require_host)
	$(_SSH_CMD) $(SSH_USER)@$(SSH_HOST) "cd $(SSH_PATH) && make run"

# Stop Odoo on remote server (via systemd if available, else kill process)
.PHONY: ssh_stop
ssh_stop:
	$(call _require_host)
	$(_SSH_CMD) $(SSH_USER)@$(SSH_HOST) \
		"systemctl --user stop erplibre 2>/dev/null || \
		 sudo systemctl stop erplibre 2>/dev/null || \
		 cd $(SSH_PATH) && make process_kill_odoo"

# Restart Odoo on remote server
.PHONY: ssh_restart
ssh_restart:
	$(call _require_host)
	$(_SSH_CMD) $(SSH_USER)@$(SSH_HOST) \
		"systemctl --user restart erplibre 2>/dev/null || \
		 sudo systemctl restart erplibre 2>/dev/null || \
		 (cd $(SSH_PATH) && make process_kill_odoo && make run)"

# Show service status on remote server
.PHONY: ssh_status
ssh_status:
	$(call _require_host)
	$(_SSH_CMD) $(SSH_USER)@$(SSH_HOST) \
		"systemctl --user status erplibre 2>/dev/null || \
		 sudo systemctl status erplibre 2>/dev/null || \
		 ps aux | grep odoo | grep -v grep"

# Stream logs from remote server
.PHONY: ssh_logs
ssh_logs:
	$(call _require_host)
	$(_SSH_CMD) $(SSH_USER)@$(SSH_HOST) \
		"journalctl --user -u erplibre -f 2>/dev/null || \
		 sudo journalctl -u erplibre -f"

# Execute any make target on remote server (e.g.: make ssh_make SSH_HOST=host SSH_TARGET=db_create_db_test)
.PHONY: ssh_make
ssh_make:
	$(call _require_host)
	@test -n "$(SSH_TARGET)" || \
		(echo "Error: SSH_TARGET is required. Usage: make ssh_make SSH_HOST=hostname SSH_TARGET=make_target" && exit 1)
	$(_SSH_CMD) $(SSH_USER)@$(SSH_HOST) "cd $(SSH_PATH) && make $(SSH_TARGET)"

# Install systemd service on remote server
.PHONY: ssh_install_systemd
ssh_install_systemd:
	$(call _require_host)
	$(_SSH_CMD) $(SSH_USER)@$(SSH_HOST) \
		"cd $(SSH_PATH) && python3 script/systemd/install_daemon.py \
		--user $(SSH_USER) \
		--home-erplibre $(SSH_PATH) \
		--port 8069"

# Configure nginx + SSL on remote server (requires SSH_DOMAIN)
SSH_DOMAIN    ?=
SSH_ADMIN_EMAIL ?=
.PHONY: ssh_install_nginx
ssh_install_nginx:
	$(call _require_host)
	@test -n "$(SSH_DOMAIN)" || \
		(echo "Error: SSH_DOMAIN is required. Usage: make ssh_install_nginx SSH_HOST=hostname SSH_DOMAIN=example.com [SSH_ADMIN_EMAIL=admin@example.com]" && exit 1)
	$(_SSH_CMD) $(SSH_USER)@$(SSH_HOST) \
		"cd $(SSH_PATH) && sudo python3 script/nginx/deploy_nginx_and_certbot.py \
		--generate_nginx \
		--run_certbot \
		--domain $(SSH_DOMAIN) \
		$(if $(SSH_ADMIN_EMAIL),--admin_email $(SSH_ADMIN_EMAIL),)"

##########################################
# Déploiement automatique (deploy_local) #
##########################################
# Le moteur script/deploy_local tourne sur CE poste et agit sur l'hôte SSH
# (SshRunner) : rien n'est installé sur l'hôte pour le piloter. Le jeton
# Cloudflare et le mot de passe maître passent par l'environnement
# (EL_DEPLOY_CF_TOKEN, EL_DEPLOY_ADMIN_PASSWD), jamais par la ligne de commande.
#   make ssh_deploy_local_workspaces SSH_HOST=hote
#   make ssh_deploy_local_plan  SSH_HOST=hote SSH_DEPLOY_CONFIG=cfg.json
#   make ssh_deploy_local_apply SSH_HOST=hote SSH_DEPLOY_CONFIG=cfg.json
#   make ssh_deploy_local SSH_HOST=hote DEPLOY_LOCAL_ARGS="service status '~/erplibre_1'"
#   make ssh_deploy_local_firewall SSH_HOST=hote SSH_FIREWALL_ACTION=apply
#   make ssh_deploy_local_fail2ban SSH_HOST=hote SSH_FAIL2BAN_ACTION=apply \
#        SSH_SECURITY_ARGS="--ignore-ip 203.0.113.0/24"
#   make ssh_deploy_local_unban SSH_HOST=hote SSH_UNBAN_IP=198.51.100.7
#   make deploy_local_firewall DEPLOY_LOCAL_SECURITY_ACTION=plan
# Un alias de ~/.ssh/config (SSH_CONFIG=1) prend utilisateur, port et clé de
# son bloc Host ; SSH_USER/SSH_PORT ne passent que donnés explicitement :
#   make ssh_deploy_local_probe SSH_HOST=hote-demo SSH_CONFIG=1 \
#        DEPLOY_LOCAL_DOMAIN=erp.example.test
#   make ssh_deploy_local_check_external SSH_HOST=hote-demo SSH_CONFIG=1 \
#        DEPLOY_LOCAL_DOMAIN=erp.example.test
#   make ssh_deploy_local_workspaces SSH_HOST=hote-demo SSH_CONFIG=1 \
#        DEPLOY_LOCAL_ROOT='~/git/erplibre*'
#   make deploy_local_probe DEPLOY_LOCAL_PROBE_ARGS="--branch 18.0 --json"
# « ~ » se cite dans DEPLOY_LOCAL_ARGS : nu, le shell de make le remplace par
# le HOME de CE poste, et le moteur ne peut plus prendre celui de l'hôte SSH.
SSH_DEPLOY_CONFIG ?=
SSH_DEPLOY_KIND   ?= deploy
SSH_SUDO_MODE     ?=
DEPLOY_LOCAL_ARGS ?= workspaces
DEPLOY_LOCAL_ROOT ?=
DEPLOY_LOCAL_ODOO ?=
SSH_CONFIG ?=
DEPLOY_LOCAL_PROBE_ARGS ?=
DEPLOY_LOCAL_DOMAIN ?=
DEPLOY_LOCAL_DEPTH ?=
# Pare-feu et fail2ban : action (plan|apply|status|remove|rollback pour le
# pare-feu, plan|apply|status|unban|remove pour fail2ban) et options du moteur
SSH_FIREWALL_ACTION ?= plan
SSH_FAIL2BAN_ACTION ?= status
SSH_SECURITY_ARGS   ?=
SSH_UNBAN_IP        ?=
SSH_UNBAN_JAIL      ?=
DEPLOY_LOCAL_SECURITY_ACTION ?= status
DEPLOY_LOCAL_SECURITY_ARGS   ?=

_DEPLOY_LOCAL     = ./.venv.erplibre/bin/python -m script.deploy_local
# Avec SSH_CONFIG, les défauts de SSH_USER/SSH_PORT (origine « file ») se
# taisent : ils masqueraient l'utilisateur et le port du bloc Host.
_DEPLOY_LOCAL_SSH = --ssh-host $(SSH_HOST) \
	$(if $(SSH_CONFIG),--ssh-config \
	  $(if $(filter command line environment,$(origin SSH_USER)),--ssh-user $(SSH_USER),) \
	  $(if $(filter command line environment,$(origin SSH_PORT)),--ssh-port $(SSH_PORT),), \
	  --ssh-user $(SSH_USER) --ssh-port $(SSH_PORT)) \
	$(if $(SSH_KEY),--ssh-key $(SSH_KEY),) \
	$(if $(SSH_SUDO_MODE),--sudo-mode $(SSH_SUDO_MODE),)
# Motifs passés tels quels : « ~ » et « * » se développent sur l'HÔTE
# cible, pas dans le shell de la recette.
_DEPLOY_LOCAL_ROOTS = $(foreach r,$(DEPLOY_LOCAL_ROOT),--root '$(r)') \
	$(if $(DEPLOY_LOCAL_DEPTH),--depth $(DEPLOY_LOCAL_DEPTH),)
_DEPLOY_LOCAL_DOMAINS = $(foreach d,$(DEPLOY_LOCAL_DOMAIN),--domain '$(d)')

define _require_deploy_config
	@test -n "$(SSH_DEPLOY_CONFIG)" || \
		(echo "Error: SSH_DEPLOY_CONFIG is required. Usage: make $@ SSH_HOST=hostname SSH_DEPLOY_CONFIG=config.json [SSH_DEPLOY_KIND=deploy]" && exit 1)
endef

define _require_unban_ip
	@test -n "$(SSH_UNBAN_IP)" || \
		(echo "Error: SSH_UNBAN_IP is required. Usage: make $@ SSH_HOST=hostname SSH_UNBAN_IP=address [SSH_UNBAN_JAIL=jail]" && exit 1)
endef

# Workspaces ERPLibre découverts sur l'hôte SSH (ports, workers, nginx, certificat, état)
.PHONY: ssh_deploy_local_workspaces
ssh_deploy_local_workspaces:
	$(call _require_host)
	$(_DEPLOY_LOCAL) $(_DEPLOY_LOCAL_SSH) workspaces $(_DEPLOY_LOCAL_ROOTS)

# Plan d'une configuration JSON sur l'hôte SSH, sans rien exécuter
.PHONY: ssh_deploy_local_plan
ssh_deploy_local_plan:
	$(call _require_host)
	$(call _require_deploy_config)
	$(_DEPLOY_LOCAL) $(_DEPLOY_LOCAL_SSH) plan $(SSH_DEPLOY_KIND) \
		--config $(SSH_DEPLOY_CONFIG) $(_DEPLOY_LOCAL_ROOTS)

# Applique une configuration JSON sur l'hôte SSH (plan affiché, puis confirmation)
.PHONY: ssh_deploy_local_apply
ssh_deploy_local_apply:
	$(call _require_host)
	$(call _require_deploy_config)
	$(_DEPLOY_LOCAL) $(_DEPLOY_LOCAL_SSH) apply $(SSH_DEPLOY_KIND) \
		--config $(SSH_DEPLOY_CONFIG) $(_DEPLOY_LOCAL_ROOTS)

# N'importe quelle commande du moteur contre l'hôte SSH (DEPLOY_LOCAL_ARGS)
.PHONY: ssh_deploy_local
ssh_deploy_local:
	$(call _require_host)
	$(_DEPLOY_LOCAL) $(_DEPLOY_LOCAL_SSH) $(DEPLOY_LOCAL_ARGS)

# Pare-feu de l'hôte SSH : plan, application (garde-fou SSH armé), état,
# retrait des règles ERPLibre ou remise en état immédiate
.PHONY: ssh_deploy_local_firewall
ssh_deploy_local_firewall:
	$(call _require_host)
	$(_DEPLOY_LOCAL) $(_DEPLOY_LOCAL_SSH) firewall $(SSH_FIREWALL_ACTION) \
		$(_DEPLOY_LOCAL_ROOTS) $(SSH_SECURITY_ARGS)

# fail2ban de l'hôte SSH : plan, application, état des prisons, retrait
.PHONY: ssh_deploy_local_fail2ban
ssh_deploy_local_fail2ban:
	$(call _require_host)
	$(_DEPLOY_LOCAL) $(_DEPLOY_LOCAL_SSH) fail2ban $(SSH_FAIL2BAN_ACTION) \
		$(_DEPLOY_LOCAL_ROOTS) $(SSH_SECURITY_ARGS)

# Débannit une adresse sur l'hôte SSH, dans une prison ou dans toutes
.PHONY: ssh_deploy_local_unban
ssh_deploy_local_unban:
	$(call _require_host)
	$(call _require_unban_ip)
	$(_DEPLOY_LOCAL) $(_DEPLOY_LOCAL_SSH) fail2ban unban $(SSH_UNBAN_IP) \
		$(if $(SSH_UNBAN_JAIL),--jail $(SSH_UNBAN_JAIL),)

# Sondes de l'hôte SSH avant un déploiement (architecture, outils, disque,
# sécurité, branche git, DNS et Cloudflare), sans rien modifier
.PHONY: ssh_deploy_local_probe
ssh_deploy_local_probe:
	$(call _require_host)
	$(_DEPLOY_LOCAL) $(_DEPLOY_LOCAL_SSH) probe $(DEPLOY_LOCAL_PROBE_ARGS) \
		$(_DEPLOY_LOCAL_ROOTS) $(_DEPLOY_LOCAL_DOMAINS)

# Accès externe de l'hôte SSH, vu de CE poste : HTTPS des domaines, ports
# Odoo fermés, SSH joignable (--workspace dans DEPLOY_LOCAL_PROBE_ARGS)
.PHONY: ssh_deploy_local_check_external
ssh_deploy_local_check_external:
	$(call _require_host)
	$(_DEPLOY_LOCAL) $(_DEPLOY_LOCAL_SSH) check-external \
		$(_DEPLOY_LOCAL_DOMAINS) $(DEPLOY_LOCAL_PROBE_ARGS)

# Le moteur du checkout DISTANT ($(SSH_PATH)), lancé par le python3 de l'hôte.
# Avec SSH_CONFIG, l'alias garde l'utilisateur et le port de son bloc Host,
# comme _DEPLOY_LOCAL_SSH : seuls SSH_USER/SSH_PORT donnés explicitement
# passent.
_SSH_EXPLICIT = $(filter command line environment,$(origin $(1)))
_SSH_REMOTE = $(if $(SSH_CONFIG), \
	ssh -o StrictHostKeyChecking=accept-new $(_SSH_KEY_OPT) \
	  $(if $(call _SSH_EXPLICIT,SSH_PORT),-p $(SSH_PORT),) \
	  -t $(if $(call _SSH_EXPLICIT,SSH_USER),$(SSH_USER)@,)$(SSH_HOST), \
	$(_SSH_CMD) -t $(SSH_USER)@$(SSH_HOST))
.PHONY: ssh_deploy_local_remote
ssh_deploy_local_remote:
	$(call _require_host)
	$(_SSH_REMOTE) \
		"cd $(SSH_PATH) && python3 -m script.deploy_local $(DEPLOY_LOCAL_ARGS)"

# Workspaces ERPLibre de cette machine
.PHONY: deploy_local_workspaces
deploy_local_workspaces:
	$(_DEPLOY_LOCAL) workspaces $(_DEPLOY_LOCAL_ROOTS)

# Pare-feu de cette machine (DEPLOY_LOCAL_SECURITY_ACTION, défaut : état)
.PHONY: deploy_local_firewall
deploy_local_firewall:
	$(_DEPLOY_LOCAL) firewall $(DEPLOY_LOCAL_SECURITY_ACTION) \
		$(_DEPLOY_LOCAL_ROOTS) $(DEPLOY_LOCAL_SECURITY_ARGS)

# fail2ban de cette machine (DEPLOY_LOCAL_SECURITY_ACTION, défaut : état)
.PHONY: deploy_local_fail2ban
deploy_local_fail2ban:
	$(_DEPLOY_LOCAL) fail2ban $(DEPLOY_LOCAL_SECURITY_ACTION) \
		$(_DEPLOY_LOCAL_ROOTS) $(DEPLOY_LOCAL_SECURITY_ARGS)

# Sondes de cette machine avant un déploiement, sans rien modifier
.PHONY: deploy_local_probe
deploy_local_probe:
	$(_DEPLOY_LOCAL) probe $(DEPLOY_LOCAL_PROBE_ARGS) $(_DEPLOY_LOCAL_ROOTS) \
		$(_DEPLOY_LOCAL_DOMAINS)

# Accès externe de cette machine : HTTPS, ports Odoo fermés, SSH joignable
.PHONY: deploy_local_check_external
deploy_local_check_external:
	$(_DEPLOY_LOCAL) check-external $(_DEPLOY_LOCAL_DOMAINS) \
		$(DEPLOY_LOCAL_PROBE_ARGS)

# Étiquettes de l'image ERPLibre publiées sur Docker Hub (réseau requis)
.PHONY: deploy_local_tags
deploy_local_tags:
	$(_DEPLOY_LOCAL) tags $(if $(DEPLOY_LOCAL_ODOO),--odoo $(DEPLOY_LOCAL_ODOO),)
