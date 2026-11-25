# bash, où qu'il soit. « /bin/bash » n'existe pas sur NixOS, où le shell
# vit dans le store : make s'y arrêtait sur « /bin/bash: No such file or
# directory » avant d'exécuter la moindre recette, y compris celle qui
# installe de quoi le créer. Le repli garde le chemin des plateformes qui
# l'ont, et l'affectation reste immédiate — SHELL est lu à chaque recette.
SHELL := $(shell command -v bash 2>/dev/null || echo /bin/bash)
ERPLIBRE_VERSION := $(strip \
	$(if $(wildcard .erplibre-version),$(shell cat .erplibre-version),) \
)
ODOO_VERSION := $(strip \
	$(if $(wildcard .odoo-version),$(shell cat .odoo-version),) \
)
LOG_FILE := ./.venv.$(ERPLIBRE_VERSION)/make_test.log
#############
#  General  #
#############
# ALL
.PHONY: all
all: todo

###############
#  Detect OS  #
###############
# https://stackoverflow.com/questions/714100/os-detecting-makefile
DETECTED_OS := $(shell uname -s)
############################
#  Detect browser command  #
############################
#BROWSER := ls
ifeq ($(DETECTED_OS),Darwin)
	BROWSER := open
else
	ifeq ($(DETECTED_OS),Linux)
		BROWSER := xdg-open
	else
		ifeq ($(OS),Windows_NT)
			BROWSER := start
		else
			BROWSER := ls
		endif
	endif
endif

# Include all Makefile
-include ./conf/make.code_generator.Makefile
-include ./conf/make.robotlibre.Makefile
-include ./conf/make.erplibre.Makefile
-include ./conf/make.database.Makefile
-include ./conf/make.docker.Makefile
-include ./conf/make.documentation.Makefile
-include ./conf/make.image_db.Makefile
-include ./conf/make.installation.Makefile
-include ./conf/make.installation.poetry.Makefile
-include ./conf/make.test.Makefile
-include ./conf/make.ssh.Makefile
-include ./conf/make.todo.Makefile
-include ./conf/make.streamdeck.Makefile

# Include private Makefile
-include ./private/make.private.Makefile

# Example for update
.PHONY: custom_run_example
custom_run_example:
	./run.sh -d example_prod

.PHONY: custom_update_example
custom_update_example:
	./script/database/db_restore.py --database example_prod --image image_name_to_restore
	./script/addons/update_addons_all.sh example_prod
	./script/addons/update_prod_to_dev.sh example_prod

#########
#  RUN  #
#########
.PHONY: run
run:
	echo http://localhost:8069
	echo http://localhost:8069/web/database/manager
	./run.sh

.PHONY: run_test
run_test:
	echo http://localhost:8069
	./run.sh --database test

.PHONY: run_prod_client
run_prod_client:
	echo http://localhost:8069
	./run.sh --database prod_client

############
#  VERSION #
############
.PHONY: version
version:
	./script/version/update_env_version.py

###################
#  Environnement  #
###################
.PHONY: pyenv_update
pyenv_update:
	~/.pyenv/bin/pyenv update

# mise pose un CPython PRECOMPILE la ou pyenv le compile : quelques secondes
# contre une a trois minutes, et aucun paquet -dev requis. Jamais pose sans
# accord : « curl | sh » engage. L'installation le propose devant un
# terminal, juste avant que pyenv ne compile, avec non par defaut ; cette
# cible le pose sur demande. Une fois mise present, EL_PYTHON_PROVIDER=auto
# s'en sert tout seul.
#
# Pas de binaire s390x publie a ce jour : sur cette architecture, la cible
# le dit et n'installe rien.
# uv installe les paquets Python nettement plus vite que pip, et met en cache
# les roues qu'il CONSTRUIT — ce qui compte la ou rien n'a de roue publiee.
# Contrairement a mise, uv publie une roue s390x : un « pip install uv » dans
# le venv d'outils suffit, sans « curl | sh ». Reste EXPLICITE quand meme,
# comme install_mise : EL_PIP_PROVIDER=auto s'en sert des qu'il est la.
#
# Attention a l'attente : « poetry install », qui domine le temps
# d'installation, n'est PAS accelere — uv ne lit pas poetry.lock.
.PHONY: install_uv
install_uv:
	@if command -v uv >/dev/null 2>&1; then \
		echo "uv deja present : $$(uv --version)"; \
	else \
		echo "Installation de uv dans le venv d outils"; \
		./$$(cat conf/python-erplibre-venv | xargs)/bin/pip install uv; \
		echo "uv : ./$$(cat conf/python-erplibre-venv | xargs)/bin/uv"; \
		echo "Ajoutez ce repertoire au PATH, ou installez uv globalement."; \
	fi

# La pose elle-meme vit dans lib_python_provider.sh, que l'installation
# appelle aussi quand elle propose mise avant de compiler : une seule facon
# de poser mise. 2 = aucun binaire pour cette plateforme (s390x), ce qui
# n'est pas une erreur : on reste sur pyenv.
.PHONY: install_mise
install_mise:
	@bash -c '. ./script/install/lib_python_provider.sh; el_mise_poser; rc=$$?; \
		if [ $$rc -eq 0 ]; then rm -f "$${EL_MISE_REFUS}"; el_mise_proposer_permanent; \
		elif [ $$rc -ne 2 ]; then exit 1; fi'

.PHONY: db_create_db_test
db_create_db_test:
	./script/make.sh db_drop_db_test
	./odoo_bin.sh db create test

.PHONY: db_clone_test_to_test2
db_clone_test_to_test2:
	./odoo_bin.sh db drop --if-exists test2
	./odoo_bin.sh db duplicate test test2

.PHONY: db_test_export
db_test_export:
	./script/database/db_restore.py --database test_website_export
	./script/addons/install_addons_dev.sh test_website_export demo_website_data

#########
#  tag  #
#########
.PHONY: tag_push_all
tag_push_all:
	./script/git/tag_push_all.py

##############
#  terminal  #
##############
.PHONY: open_terminal
open_terminal:
	./script/open_terminal_code_generator.sh

##############
#  selenium  #
##############
.PHONY: open_selenium
open_selenium:
	./.venv.erplibre/bin/python ./script/selenium/web_login.py

############
#  format  #
############
.PHONY: format
format:
	./script/maintenance/format_file_to_commit.py

.PHONY: format_all
format_all:
	parallel ::: "./script/make.sh format_code_generator" "./script/make.sh format_code_generator_template" "./script/make.sh format_script" "./script/make.sh format_test" "./script/make.sh format_erplibre_addons" "./script/make.sh format_supported_addons"

# Les dépôts d'addons sont nommés, jamais leur chemin : il dépend du manifeste,
# et chaque version d'Odoo n'en rapatrie qu'une partie. Voir format_addons.sh.
.PHONY: format_code_generator
format_code_generator:
	./script/maintenance/format_addons.sh --xml TechnoLibre_odoo-code-generator

.PHONY: format_erplibre_addons
format_erplibre_addons:
	./script/maintenance/format_addons.sh --xml ERPLibre_erplibre_addons
	./script/maintenance/format_addons.sh ERPLibre_erplibre_theme_addons

.PHONY: format_supported_addons
format_supported_addons:
	./script/maintenance/format_addons.sh MathBenTech_erplibre-family-management \
		MathBenTech_odoo-business-spending-management-quebec-canada

.PHONY: format_code_generator_template
format_code_generator_template:
	./script/maintenance/format_addons.sh TechnoLibre_odoo-code-generator-template

# L'outillage passe par ruff, réglé une fois dans .ruff.toml, qui écarte les
# dépôts rapatriés sous script/. Les addons gardent black : voir
# script/maintenance/format_python.sh.
.PHONY: format_script
format_script:
	.venv.erplibre/bin/ruff check --select I --fix ./script/
	.venv.erplibre/bin/ruff format ./script/

# Les tests suivent la norme de l'outillage : ils tournent dans le même venv,
# et rien ne les formatait — seul « make format » les touchait, et seulement
# s'ils étaient modifiés.
.PHONY: format_test
format_test:
	.venv.erplibre/bin/ruff check --select I --fix ./test/ ./long_test/
	.venv.erplibre/bin/ruff format ./test/ ./long_test/

.PHONY: format_script_isort_only
format_script_isort_only:
	.venv.erplibre/bin/ruff check --select I --fix ./script/

#########
#  log  #
#########
.PHONY: log_show_test
log_show_test:
	vim ${LOG_FILE}

###########
#  clean  #
###########
.PHONY: clean_code_generator_template
clean_code_generator_template:
	./script/git/repo_revert_git_diff_date_from_code_generator.py

.PHONY: clean_test
clean_test:
	cd addons/OCA_server-tools; git stash; git clean -fd

##############
#  Git repo  #
##############
# clear all repo DANGER
.PHONY: repo_clear_all
repo_clear_all:
	./script/git/clean_repo_manifest.sh

# FREEZE=1: repos are checked out on their freeze-revision SHA instead of
# following their branch. repo_configure_all passes --freeze; the install
# targets reach the manifest scripts through the exported EL_FREEZE, which is
# set to 0 otherwise: a value left in the calling shell never freezes a target
# that was not given FREEZE=1.
ifeq ($(FREEZE),1)
export EL_FREEZE := 1
else
export EL_FREEZE := 0
endif

# configure all repo (FREEZE=1: on the frozen SHAs)
.PHONY: repo_configure_all
repo_configure_all:
	./script/manifest/update_manifest_local_dev.sh $(if $(filter 1,$(FREEZE)),--freeze,)

# bring every repo back to the revision of the local manifest, without
# regenerating it (TODO › Execute › Git repository › Repo › Synchronize)
.PHONY: repo_sync
repo_sync:
	.venv.erplibre/bin/repo sync -c -j$$(nproc)

# pull every repo: dry run, questions (mode, strategy, deepen, clone), then
# the pass pinned to the dry run (TODO › Execute › Git repository › Repo › Pull)
.PHONY: repo_pull
repo_pull:
	.venv.erplibre/bin/python -c "from script.todo.todo import TODO; TODO()._git_repo_tirer()"

# what a pull would do, without question nor move: fetch only
.PHONY: repo_pull_dry_run
repo_pull_dry_run:
	.venv.erplibre/bin/python script/git/repo_pull.py --dry-run --mode manifeste

# write the SHA of every cloned repo of the active Odoo version into the
# file that declares it (manifest/git_manifest_odoo<V>.xml, _dev, extra, or
# private/manifest/git_manifest_private_odoo<V>.xml) as freeze-revision
# (UPSTREAM=1: also fork-upstream-freeze-revision, the upstream commit each
# frozen fork is based on; fetches every declared upstream over the network)
# (BRANCHES=1: also write as revision the branch each clone is on, when its
# remote carries it with the frozen commit; pushes nothing)
# (ALL_VERSIONS=1: also the Odoo versions of .repo/installed_odoo_version.txt,
# whose freeze the merge applies too)
.PHONY: repo_freeze
repo_freeze:
	./.venv.erplibre/bin/python ./script/git/git_freeze_manifest.py $(if $(filter 1,$(UPSTREAM)),--upstream,) $(if $(filter 1,$(BRANCHES)),--branches,) $(if $(filter 1,$(ALL_VERSIONS)),--all-versions,)

# push the cloned repos of the active Odoo version to REMOTE, in parallel and
# never forced (URL=<forge base>: first add REMOTE as <URL>/<owner>/<repo> to
# every clone; MODE=all: every branch and tag, default the manifest branch;
# UNSHALLOW=1: fetch the full history of shallow clones; DRY_RUN=1)
.PHONY: repo_push_remote
repo_push_remote:
	./.venv.erplibre/bin/python ./script/git/push_remote.py --remote $(REMOTE) $(if $(URL),--url $(URL),) $(if $(MODE),--mode $(MODE),) $(if $(filter 1,$(UNSHALLOW)),--unshallow,) $(if $(filter 1,$(DRY_RUN)),--dry-run,)

# prepare a Forgejo forge (URL=<web URL>, token in EL_FORGEJO_TOKEN) for the
# repos of the active Odoo version: create each missing organisation, private
# (CREATE_REPOS=1: also each missing repository; DRY_RUN=1)
.PHONY: forge_prepare
forge_prepare:
	./.venv.erplibre/bin/python ./script/git/forgejo_client.py --url $(URL) $(if $(filter 1,$(CREATE_REPOS)),--create-repos,) $(if $(filter 1,$(DRY_RUN)),--dry-run,)

# remove freeze-revision from manifest/ and private/manifest/, repos follow
# their branch again
.PHONY: repo_unfreeze
repo_unfreeze:
	./.venv.erplibre/bin/python ./script/git/git_freeze_manifest.py --unfreeze

# compare two freezes; FROM and TO: an ERPLibre revision, worktree or clones
# (default HEAD -> clones); ARGS: more options, see --help
.PHONY: repo_freeze_diff
repo_freeze_diff:
	./.venv.erplibre/bin/python ./script/git/git_freeze_diff.py $(if $(FROM),--from $(FROM),) $(if $(TO),--to $(TO),) $(ARGS)

# configure only group code_generator
.PHONY: repo_configure_group_code_generator
repo_configure_group_code_generator:
	./script/manifest/update_manifest_local_dev_code_generator.sh

# Show git status for all repo
.PHONY: repo_show_status
repo_show_status:
	.venv.erplibre/bin/repo forall -pc "git status -s"

# Show git stash for all repo
.PHONY: repo_do_stash
repo_do_stash:
	.venv.erplibre/bin/repo forall -pc "git stash"

# Show divergence between actual repository and production manifest
.PHONY: repo_diff_manifest_production
repo_diff_manifest_production:
	./script/git/git_show_code_diff_repo_manifest.py

# Show git diff for all repo from last tag version release
.PHONY: repo_diff_from_last_version
repo_diff_from_last_version:
	./script/git/repo_diff_last_version.sh

# Show git diff statistique for all repo from last tag version release
.PHONY: repo_diff_stat_from_last_version
repo_diff_stat_from_last_version:
	./script/git/repo_diff_stat_last_version.sh

# change all repo to ssh on all remote
.PHONY: repo_use_all_ssh
repo_use_all_ssh:
	./script/git/git_change_remote_https_to_git.py

# change all repo to https on all remote
.PHONY: repo_use_all_https
repo_use_all_https:
	./script/git/git_change_remote_https_to_git.py --git_to_https

###################
#  Configuration  #
###################
# generate new config.conf
.PHONY: config_install
config_install:
	./script/generate_config.sh

.PHONY: config_update
config_update:
	# Need http to configure the file config.conf, or will disable it
	# --save et non -s : Odoo 20 a retiré la forme courte, et toutes les
	# versions depuis la 10 acceptent la longue.
	./run.sh -c config.conf --save --stop-after-init

.PHONY: config_update_over_proxy
config_update_over_proxy:
	./run.sh -c config.conf --save --stop-after-init --max-cron-threads 2 --workers 2 --xmlrpc-interface 127.0.0.1 --proxy-mode

.PHONY: config_update_dev
config_update_dev:
	./run.sh -c config.conf --save --stop-after-init --max-cron-threads 4 --workers 4

.PHONY: config_update_dev_mono
config_update_dev_mono:
	./run.sh -c config.conf --save --stop-after-init --workers 0

.PHONY: config_clear
config_clear:
	rm -f ./config.conf

# generate config all repo
.PHONY: config_gen_all
config_gen_all:
	echo "config_gen_all"
	./.venv.erplibre/bin/python ./script/git/git_repo_update_group.py
	./script/generate_config.sh

# generate config repo image_db
.PHONY: config_gen_image_db
config_gen_image_db:
	./.venv.erplibre/bin/python ./script/git/git_repo_update_group.py --group base,image_db
	./script/generate_config.sh

.PHONY: config_gen_migration
config_gen_migration:
	./.venv.erplibre/bin/python ./script/git/git_repo_update_group.py --group base,addons,migration
	./script/generate_config.sh

##########
#  I18n  #
##########

# i18n generation demo_portal
.PHONY: i18n_generate_demo_portal
i18n_generate_demo_portal:
	./odoo_bin.sh i18n --database code_generator --module demo_portal --addons_path ./odoo$(ODOO_VERSION)/addons/TechnoLibre_odoo-code-generator

###########
#  Clean  #
###########

.PHONY: clean
clean:
	find . \( -name '__pycache__' -type d -prune -o -name '*.pyc' -o -name '*.pyo' \) -exec rm -rf {} +

###############
#  Statistic  #
###############
.PHONY: stat_module_evolution_per_year
stat_module_evolution_per_year:
	./script/statistic/show_evolution_module.py --before_date "2016-01-01" --more_year $$(( $$(date +%Y) + 1 - 2016 ))

.PHONY: stat_module_evolution_per_year_OCA
stat_module_evolution_per_year_OCA:
	./script/statistic/show_evolution_module.py --filter "/OCA/" --before_date "2016-01-01" --more_year $$(( $$(date +%Y) + 1 - 2016 ))

# Cache
.PHONY: clear_cache
clear_cache:
	rm -rf cache artifacts .coverage coverage.json

#######
# IDE #
#######
.PHONY: pycharm_open
pycharm_open:
	~/.local/share/JetBrains/Toolbox/scripts/pycharm .

.PHONY: pycharm_configure
pycharm_configure:
# Le venv du dépôt, et non le python système : le script importe xmltodict, qui
# vit dans .venv.erplibre. Appelé directement, il s'arrête sur
# « ModuleNotFoundError: No module named 'xmltodict' » — et c'est cette cible
# que le message d'échec de l'installation recommande. update_env_version.
# pycharm_update() l'appelle déjà ainsi : une seule autorité.
	./.venv.erplibre/bin/python ./script/ide/pycharm_configuration.py --init
