###########
# INSTALL #
###########

.PHONY: install
install:install_os install_dev

# L'installation du menu TODO, sans aucune question. Les réponses viennent de
# l'environnement ou de la ligne de commande de make, qui les exporte :
#   make install_non_interactive EL_INSTALL_TARGET=18.0 FREEZE=0 \
#     EL_WITH_EXTRA=0 EL_INSTALL_SYSTEM=1
# Une réponse manquante arrête tout avant le début, en nommant sa variable.
# Voir script/todo/install_non_interactif.py.
#
# L'environnement (développement ou production) se donne par FREEZE, comme
# pour les autres cibles, ou par EL_FREEZE sur la ligne de commande de make.
# Le EL_FREEZE que ce Makefile exporte sinon toujours, à 0 par défaut, n'est
# pas une réponse : il est retiré, et seul un FREEZE donné devient --env.
# Une valeur autre que 0 ou 1 est refusée par todo.py.
.PHONY: install_non_interactive
install_non_interactive:
	$(if $(filter command line,$(origin EL_FREEZE)),,env -u EL_FREEZE) \
		EL_NON_INTERACTIVE=1 ./todo.sh install --non-interactive \
		$(if $(FREEZE),--env $(if $(filter 0,$(FREEZE)),dev,$(if $(filter 1,$(FREEZE)),prod,FREEZE=$(FREEZE))))

.PHONY: install_dev
install_dev:
	#	./script/version/update_env_version.py
	#	./script/install/install_locally_dev.sh
	./script/version/update_env_version.py --install_dev

.PHONY: install_erplibre
install_erplibre:
	./script/install/install_erplibre.sh

.PHONY: install_odoo_20
install_odoo_20:
	./script/version/update_env_version.py --erplibre_version odoo20.0_python3.14.7 --install_dev

.PHONY: switch_odoo_20
switch_odoo_20:
	./script/version/update_env_version.py --erplibre_version odoo20.0_python3.14.7 --switch
	./script/make.sh config_gen_all

.PHONY: switch_odoo_20_update
switch_odoo_20_update:
	./script/version/update_env_version.py --erplibre_version odoo20.0_python3.14.7 --switch --switch_update
	./script/make.sh config_gen_all

.PHONY: install_odoo_19
install_odoo_19:
	./script/version/update_env_version.py --erplibre_version odoo19.0_python3.12.10 --install_dev

.PHONY: switch_odoo_19
switch_odoo_19:
	./script/version/update_env_version.py --erplibre_version odoo19.0_python3.12.10 --switch
	./script/make.sh config_gen_all

.PHONY: switch_odoo_19_update
switch_odoo_19_update:
	./script/version/update_env_version.py --erplibre_version odoo19.0_python3.12.10 --switch --switch_update
	./script/make.sh config_gen_all

.PHONY: install_odoo_18
install_odoo_18:
	./script/version/update_env_version.py --erplibre_version odoo18.0_python3.12.16 --install_dev

.PHONY: switch_odoo_18
switch_odoo_18:
	./script/version/update_env_version.py --erplibre_version odoo18.0_python3.12.16 --switch
	./script/make.sh config_gen_all

.PHONY: switch_odoo_18_update
switch_odoo_18_update:
	./script/version/update_env_version.py --erplibre_version odoo18.0_python3.12.16 --switch --switch_update
	./script/make.sh config_gen_all

.PHONY: install_odoo_17
install_odoo_17:
	./script/version/update_env_version.py --erplibre_version odoo17.0_python3.10.18 --install_dev

.PHONY: switch_odoo_17
switch_odoo_17:
	./script/version/update_env_version.py --erplibre_version odoo17.0_python3.10.18 --switch
	./script/make.sh config_gen_all

.PHONY: switch_odoo_17_update
switch_odoo_17_update:
	./script/version/update_env_version.py --erplibre_version odoo17.0_python3.10.18 --switch --switch_update
	./script/make.sh config_gen_all

.PHONY: install_odoo_16
install_odoo_16:
	./script/version/update_env_version.py --erplibre_version odoo16.0_python3.10.18 --install_dev

.PHONY: switch_odoo_16
switch_odoo_16:
	./script/version/update_env_version.py --erplibre_version odoo16.0_python3.10.18 --switch
	./script/make.sh config_gen_all

.PHONY: switch_odoo_16_update
switch_odoo_16_update:
	./script/version/update_env_version.py --erplibre_version odoo16.0_python3.10.18 --switch --switch_update
	./script/make.sh config_gen_all

.PHONY: install_odoo_15
install_odoo_15:
	./script/version/update_env_version.py --erplibre_version odoo15.0_python3.8.20 --install_dev

.PHONY: switch_odoo_15
switch_odoo_15:
	./script/version/update_env_version.py --erplibre_version odoo15.0_python3.8.20 --switch
	./script/make.sh config_gen_all

.PHONY: switch_odoo_15_update
switch_odoo_15_update:
	./script/version/update_env_version.py --erplibre_version odoo15.0_python3.8.20 --switch --switch_update
	./script/make.sh config_gen_all

.PHONY: install_odoo_14
install_odoo_14:
	./script/version/update_env_version.py --erplibre_version odoo14.0_python3.8.20 --install_dev

.PHONY: switch_odoo_14
switch_odoo_14:
	./script/version/update_env_version.py --erplibre_version odoo14.0_python3.8.20 --switch
	./script/make.sh config_gen_all

.PHONY: switch_odoo_14_update
switch_odoo_14_update:
	./script/version/update_env_version.py --erplibre_version odoo14.0_python3.8.20 --switch --switch_update
	./script/make.sh config_gen_all

.PHONY: install_odoo_13
install_odoo_13:
	./script/version/update_env_version.py --erplibre_version odoo13.0_python3.7.17 --install_dev

.PHONY: switch_odoo_13
switch_odoo_13:
	./script/version/update_env_version.py --erplibre_version odoo13.0_python3.7.17 --switch
	./script/make.sh config_gen_all

.PHONY: switch_odoo_13_update
switch_odoo_13_update:
	./script/version/update_env_version.py --erplibre_version odoo13.0_python3.7.17 --switch --switch_update
	./script/make.sh config_gen_all

.PHONY: install_odoo_12
install_odoo_12:
	./script/version/update_env_version.py --erplibre_version odoo12.0_python3.7.17 --install_dev

.PHONY: switch_odoo_12
switch_odoo_12:
	./script/version/update_env_version.py --erplibre_version odoo12.0_python3.7.17 --switch
	./script/make.sh config_gen_all

.PHONY: switch_odoo_12_update
switch_odoo_12_update:
	./script/version/update_env_version.py --erplibre_version odoo12.0_python3.7.17 --switch --switch_update
	./script/make.sh config_gen_all

.PHONY: install_odoo_11
install_odoo_11:
	./script/version/update_env_version.py --erplibre_version odoo11.0_python3.7.17 --install_dev

.PHONY: switch_odoo_11
switch_odoo_11:
	./script/version/update_env_version.py --erplibre_version odoo11.0_python3.7.17 --switch
	./script/make.sh config_gen_all

.PHONY: switch_odoo_11_update
switch_odoo_11_update:
	./script/version/update_env_version.py --erplibre_version odoo11.0_python3.7.17 --switch --switch_update
	./script/make.sh config_gen_all

.PHONY: install_odoo_10
install_odoo_10:
	./script/version/update_env_version.py --erplibre_version odoo10.0_python2.7.18 --install_dev

.PHONY: install_odoo_9
install_odoo_9:
	./script/version/update_env_version.py --erplibre_version odoo9.0_python2.7.18 --install_dev

.PHONY: install_odoo_8
install_odoo_8:
	./script/version/update_env_version.py --erplibre_version odoo8.0_python2.7.18 --install_dev

.PHONY: switch_odoo_10
switch_odoo_10:
	./script/version/update_env_version.py --erplibre_version odoo10.0_python2.7.18 --switch
	./script/make.sh config_gen_all

.PHONY: switch_odoo_9
switch_odoo_9:
	./script/version/update_env_version.py --erplibre_version odoo9.0_python2.7.18 --switch
	./script/make.sh config_gen_all

.PHONY: switch_odoo_8
switch_odoo_8:
	./script/version/update_env_version.py --erplibre_version odoo8.0_python2.7.18 --switch
	./script/make.sh config_gen_all

.PHONY: switch_odoo_10_update
switch_odoo_10_update:
	./script/version/update_env_version.py --erplibre_version odoo10.0_python2.7.18 --switch --switch_update
	./script/make.sh config_gen_all

.PHONY: switch_odoo_9_update
switch_odoo_9_update:
	./script/version/update_env_version.py --erplibre_version odoo9.0_python2.7.18 --switch --switch_update
	./script/make.sh config_gen_all

.PHONY: switch_odoo_8_update
switch_odoo_8_update:
	./script/version/update_env_version.py --erplibre_version odoo8.0_python2.7.18 --switch --switch_update
	./script/make.sh config_gen_all

####################
# INSTALL WITH EXTRA (CybroOdoo)
####################

.PHONY: install_odoo_18_with_extra
install_odoo_18_with_extra:
	./script/version/update_env_version.py --erplibre_version odoo18.0_python3.12.16 --install_dev --with_extra

.PHONY: install_odoo_17_with_extra
install_odoo_17_with_extra:
	./script/version/update_env_version.py --erplibre_version odoo17.0_python3.10.18 --install_dev --with_extra

.PHONY: install_odoo_16_with_extra
install_odoo_16_with_extra:
	./script/version/update_env_version.py --erplibre_version odoo16.0_python3.10.18 --install_dev --with_extra

.PHONY: install_odoo_15_with_extra
install_odoo_15_with_extra:
	./script/version/update_env_version.py --erplibre_version odoo15.0_python3.8.20 --install_dev --with_extra

.PHONY: install_odoo_14_with_extra
install_odoo_14_with_extra:
	./script/version/update_env_version.py --erplibre_version odoo14.0_python3.8.20 --install_dev --with_extra

.PHONY: install_odoo_13_with_extra
install_odoo_13_with_extra:
	./script/version/update_env_version.py --erplibre_version odoo13.0_python3.7.17 --install_dev --with_extra

.PHONY: install_odoo_12_with_extra
install_odoo_12_with_extra:
	./script/version/update_env_version.py --erplibre_version odoo12.0_python3.7.17 --install_dev --with_extra

# Each install_odoo_N rewrites .odoo-version: the final switch leaves the
# checkout, its service and its database images on the catalogue default
# ("default" in conf/supported_version_erplibre.json).
.PHONY: install_odoo_all_version
install_odoo_all_version:
	./script/make.sh install_odoo_20
	./script/make.sh install_odoo_19
	./script/make.sh install_odoo_18
	./script/make.sh install_odoo_17
	./script/make.sh install_odoo_16
	./script/make.sh install_odoo_15
	./script/make.sh install_odoo_14
	./script/make.sh install_odoo_13
	./script/make.sh install_odoo_12
	./script/make.sh install_odoo_11
	./script/make.sh install_odoo_10
	./script/make.sh install_odoo_9
	./script/make.sh install_odoo_8
	./script/make.sh switch_odoo_18

.PHONY: install_odoo_all_version_dev
install_odoo_all_version_dev:
	echo "Open Pycharm, close it before install Odoo and reopen at the end"
	pycharm .
	./script/make.sh install_odoo_all_version

#.PHONY: install_update_odoo
#install_update_odoo:
#	./script/version/update_env_version.py --install_dev --update_addons

.PHONY: install_show_version
install_show_version:
	./script/version/update_env_version.py -l

# Install this for the first time of dev environment
.PHONY: install_os
install_os:
	#./script/install/install_dev.sh
	./script/version/update_env_version.py --install

# Browser for Odoo browser tests (tours, hoot), outside install_os on purpose
.PHONY: install_browser_test
install_browser_test:
	./script/install/install_browser_test.sh

.PHONY: install_production
install_production:
	./script/install/install_dev.sh
	./script/install/install_production.sh

.PHONY: install_docker_debian
install_docker_debian:
	./script/install/install_debian_10_prod_docker.sh

.PHONY: install_docker_ubuntu
install_docker_ubuntu:
	./script/install/install_ubuntu_docker.sh

#############
# UNINSTALL #
#############

# remove an Odoo version: its odoo<V>/ tree, venv, git-repo projects, its
# entries in the installed list and the state, then compact the object stores
# it shared. V takes several versions, V="12.0 13.0", so that a shared store
# is compacted once. DRY=1 shows the plan only. The active version is refused.
.PHONY: odoo_version_remove
odoo_version_remove:
	$(if $(V),,$(error V is required, e.g. make odoo_version_remove V=16.0))
	./.venv.erplibre/bin/python ./script/version/odoo_version_remove.py $(foreach v,$(V),--version $(v)) $(if $(filter 1,$(DRY)),--dry-run,)

.PHONY: odoo_version_remove_odoo_18
odoo_version_remove_odoo_18:
	$(MAKE) odoo_version_remove V=18.0

.PHONY: odoo_version_remove_odoo_17
odoo_version_remove_odoo_17:
	$(MAKE) odoo_version_remove V=17.0

.PHONY: odoo_version_remove_odoo_16
odoo_version_remove_odoo_16:
	$(MAKE) odoo_version_remove V=16.0

.PHONY: odoo_version_remove_odoo_15
odoo_version_remove_odoo_15:
	$(MAKE) odoo_version_remove V=15.0

.PHONY: odoo_version_remove_odoo_14
odoo_version_remove_odoo_14:
	$(MAKE) odoo_version_remove V=14.0

.PHONY: odoo_version_remove_odoo_13
odoo_version_remove_odoo_13:
	$(MAKE) odoo_version_remove V=13.0

.PHONY: odoo_version_remove_odoo_12
odoo_version_remove_odoo_12:
	$(MAKE) odoo_version_remove V=12.0

# every Odoo version, the active one included: an install clones again
.PHONY: odoo_version_remove_all
odoo_version_remove_all:
	./.venv.erplibre/bin/python ./script/version/odoo_version_remove.py --all $(if $(filter 1,$(DRY)),--dry-run,)

# one catalogue per po/*.po: a language added to po/ needs no edit here
extension_i18n_compile: erplibre_home_extension_present
	@for po in script/gnome-extension/erplibre_home/po/*.po; do \
		[ -e "$$po" ] || continue; \
		lang=$$(basename "$$po" .po); \
		mkdir -p script/gnome-extension/erplibre_home/locale/$$lang/LC_MESSAGES; \
		msgfmt -o script/gnome-extension/erplibre_home/locale/$$lang/LC_MESSAGES/erplibre-home.mo \
		       "$$po" || exit 1; \
	done

.PHONY: extension_i18n_compile
