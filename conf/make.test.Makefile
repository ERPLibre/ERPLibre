########
# TEST #
########

# TODO load specific test file : ./run.sh -d test_file --log-level=test --test-enable --stop-after-init --test-file ./.venv.erplibre/test.py

###########################
# Tests unitaires python  #
###########################
# Ni base de données, ni Odoo, ni VM : ils lisent le code et exécutent les
# fragments de shell que todo.py génère, « sudo », « pgrep » et « pkill »
# bouchonnés. Les fichiers tournent en parallèle, un par cœur (UNIT_JOBS pour
# en changer), là où « make test » demande une base et plusieurs minutes —
# d'où une cible à part, faite pour être lancée souvent.
#
# DÉPENDANCE : les tests du transfert mobile lisent
# mobile/erplibre_home_mobile. Le lanceur l'annonce présent ou absent avant de
# commencer, et les tests concernés se déclarent ignorés plutôt que de passer
# en silence — un test vert sans son dépôt ne prouve rien.
#
# « test_todo.py » n'en fait PAS partie : il demande une base de données. Son
# nom sans souligné le laisse hors du motif, et c'est voulu.
.PHONY: test_unit
test_unit:
	./script/test/run_unit_test.sh

# Un seul fichier, pour la boucle d'écriture :
#   make test_unit_file F=test/test_qemu_forgejo.py
.PHONY: test_unit_file
test_unit_file:
	./script/test/run_unit_test.sh $(F)

# Les seuls tests qu'un changement non commité peut toucher — ou depuis une
# référence : make test_unit_changed REF=master
.PHONY: test_unit_changed
test_unit_changed:
	./script/test/run_unit_test.sh --changed=$(or $(REF),HEAD)

# Les seuls fichiers en échec au passage précédent.
.PHONY: test_unit_failed
test_unit_failed:
	./script/test/run_unit_test.sh --failed

# La synchro de l'app mobile contre des Odoo 16, 17 et 18 jetables, et le
# téléphone branché avec APPAREIL=1 : voir long_test/README.md.
#   make test_mobile_sync APPAREIL=1
.PHONY: test_mobile_sync
test_mobile_sync:
	./long_test/mobile_sync.py $(if $(APPAREIL),--appareil)

# La suite unitaire sous couverture (jeu « erplibre » de
# script/test/couverture.py) : données, JSON et historique sous
# ~/.cache/erplibre/couverture/erplibre/.
.PHONY: test_unit_coverage
test_unit_coverage:
	./script/test/run_unit_test.sh --coverage

# Ouvre un rapport HTML de couverture dans le navigateur.
#   make open_test_coverage JEU=erplibre   suite unitaire (test_unit_coverage)
#   make open_test_coverage JEU=odoo       scénarios (test_full_fast_coverage)
# Avec JEU, script/test/couverture.py produit le rapport à partir des
# données du jeu : sans données, la cible échoue et rien ne s'ouvre. Le
# chemin du rapport s'affiche toujours, et un navigateur absent ne fait pas
# échouer la cible, comme sans JEU. Sans JEU : htmlcov/, qu'écrivent les
# cibles test_addons_code_generator*.
.PHONY: open_test_coverage
open_test_coverage:
ifdef JEU
	index="$$(./.venv.erplibre/bin/python ./script/test/couverture.py html --jeu $(JEU))" || exit 1; echo "$$index"; $(BROWSER) "$$index" || true
else
	-$(BROWSER) htmlcov/index.html
endif

.PHONY: test
test:
	./script/make.sh clean
	-rm ${LOG_FILE}
	./script/make.sh test_base |& tee -a ${LOG_FILE}
	./script/test/check_result_test.sh ${LOG_FILE}

.PHONY: test_full
test_full:
	./script/make.sh clean
	-rm ${LOG_FILE}
	./script/make.sh test_base |& tee -a ${LOG_FILE}
	./script/make.sh test_extra |& tee -a ${LOG_FILE}
	#./script/make.sh doc |& tee -a ${LOG_FILE}
	./script/test/check_result_test.sh ${LOG_FILE}

# The Odoo suite does not need the GNOME extension: its suites run first
# when the extension is there, and test_gnome_extension_skipped announces
# them skipped otherwise. metadata.json is the witness that
# erplibre_home_extension_present reads too.
ERPLIBRE_HOME_EXT_CLONED := $(wildcard script/gnome-extension/erplibre_home/metadata.json)

# Scénarios du générateur de code : un processus et une session par
# scénario, phases tirées de « sequence », bases du passage supprimées et
# dépôts du générateur contrôlés à la fin (script/test/run_odoo_scenarios.py).
# La base « test » est RECRÉÉE d'abord : elle amorce le cache que les
# scénarios clonent. Le journal va dans ${LOG_FILE}.
.PHONY: test_full_fast
test_full_fast: $(if $(ERPLIBRE_HOME_EXT_CLONED),test_gnome_extension,test_gnome_extension_skipped)
	./script/make.sh clean
	# Need to create a BD to create cache _cache_erplibre_base
	./script/database/db_restore.py --database test
	./script/test/run_odoo_scenarios.sh

# Bacs à sable et bases gardés, chemins imprimés.
.PHONY: test_full_fast_debug
test_full_fast_debug:
	./script/make.sh clean
	# Need to create a BD to create cache _cache_erplibre_base
	./script/database/db_restore.py --database test
	./script/test/run_odoo_scenarios.sh --keep_cache

# Couverture du générateur (jeu « odoo » de script/test/couverture.py,
# conf/coverage.odoo.cfg), mesurée par le coverage du venv Odoo.
.PHONY: test_full_fast_coverage
test_full_fast_coverage:
	./script/make.sh clean
	# Need to create a BD to create cache _cache_erplibre_base
	./script/database/db_restore.py --database test
	./script/test/run_odoo_scenarios.sh --coverage
	./.venv.erplibre/bin/python ./script/test/couverture.py texte --jeu odoo
	./.venv.erplibre/bin/python ./script/test/couverture.py html --jeu odoo

# Un seul scénario, par son nom exact dans config_testcase.odoo<V>.json :
#   make test_odoo_scenario S=code_generator_data_test
# La base « test » n'est pas recréée : db_restore restaure l'image quand le
# cache manque.
.PHONY: test_odoo_scenario
test_odoo_scenario:
	./script/test/run_odoo_scenarios.sh --scenario=$(S)

.PHONY: test_cg_demo
test_cg_demo:
	./script/make.sh clean
	# Need to create a BD to create cache _cache_erplibre_base
	./script/database/db_restore.py --database test
	./.venv.erplibre/bin/coverage erase
	./script/addons/coverage_install_addons_dev.sh test code_generator_demo
	./.venv.erplibre/bin/coverage combine -a
	./.venv.erplibre/bin/coverage report -m --include="./odoo$(ODOO_VERSION)/addons/TechnoLibre_odoo-code-generator/*"
	./.venv.erplibre/bin/coverage html --include="./odoo$(ODOO_VERSION)/addons/TechnoLibre_odoo-code-generator/*"
	./.venv.erplibre/bin/coverage json --include="./odoo$(ODOO_VERSION)/addons/TechnoLibre_odoo-code-generator/*"

.PHONY: test_base
test_base:
	./script/make.sh test_format
	./script/make.sh test_code_generator_hello_world
	./script/make.sh test_installation_demo
	./script/make.sh test_code_generator_generation
	./script/make.sh test_code_generator_generation_template

.PHONY: test_extra
test_extra:
	./script/make.sh test_code_generator_migrator_demo_mariadb_sql_example_1
	./script/make.sh test_code_generator_template_demo_mariadb_sql_example_1
	./script/make.sh test_code_generator_demo_mariadb_sql_example_1

.PHONY: test_format
test_format:
	./.venv.erplibre/bin/python ./script/maintenance/format_addon.py --check ./odoo$(ODOO_VERSION)/addons/TechnoLibre_odoo-code-generator/ ./odoo$(ODOO_VERSION)/addons/TechnoLibre_odoo-code-generator-template/

.PHONY: test_installation_demo
test_installation_demo:
	./script/code_generator/check_git_change_code_generator.sh ./odoo$(ODOO_VERSION)/addons/TechnoLibre_odoo-code-generator-template
	./script/database/db_restore.py --database test_demo
	./script/addons/install_addons.sh test_demo demo_helpdesk_data,demo_internal,demo_internal_inherit,demo_mariadb_sql_example_1,demo_portal,demo_website_data,demo_website_leaflet,demo_website_snippet
	./script/addons/install_addons_theme.sh test_demo theme_website_demo_code_generator

###############
# Test addons #
###############
.PHONY: test_addons_sale
test_addons_sale:
	./.venv.erplibre/bin/coverage erase
	./odoo_bin.sh db drop --if-exists test_addons_sale
	./test.sh -d test_addons_sale --db-filter test_addons_sale -i sale
	./.venv.erplibre/bin/coverage combine -a
	./.venv.erplibre/bin/coverage report -m
	./.venv.erplibre/bin/coverage html
	./.venv.erplibre/bin/coverage json

.PHONY: test_addons_helpdesk
test_addons_helpdesk:
	./.venv.erplibre/bin/coverage erase
	./odoo_bin.sh db drop --if-exists test_addons_helpdesk
	./test.sh -d test_addons_helpdesk --db-filter test_addons_helpdesk -i helpdesk_mgmt
	./.venv.erplibre/bin/coverage combine -a
	./.venv.erplibre/bin/coverage report -m
	./.venv.erplibre/bin/coverage html
	./.venv.erplibre/bin/coverage json

.PHONY: test_addons_project_sale_link_specific_file
test_addons_project_sale_link_specific_file:
	./odoo_bin.sh db drop --if-exists test_addons_project_sale_link
	./script/addons/install_addons_dev.sh test_addons_project_sale_link project_sale_link
	./test.sh -d test_addons_project_sale_link --db-filter test_addons_project_sale_link -i project_sale_link --test-file=odoo18.0/addons/OCA_project/project_sale_link/tests/test_project_sale_link.py

# The extension is a separate repository, synced by Google Repo at
# script/gnome-extension/erplibre_home/: its own suites, run from here.
# The Python suite reads /dev/null: a forgotten input() fails on EOFError
# instead of waiting for input nobody gives.
test_gnome_extension: erplibre_home_extension_present
	@echo "→ schema strict dry-run"
	glib-compile-schemas --strict --dry-run \
	    script/gnome-extension/erplibre_home/schemas/
	@echo "→ node --test for pure logic"
	node --test script/gnome-extension/erplibre_home/test/unit/*.test.js
	@echo "→ python3 -m unittest for the tools"
	python3 -m unittest discover \
	    -s script/gnome-extension/erplibre_home/test/python < /dev/null

.PHONY: test_gnome_extension

.PHONY: test_gnome_extension_skipped
test_gnome_extension_skipped:
	@echo "→ skip test_gnome_extension: script/gnome-extension/erplibre_home/ is not installed (make erplibre_home_install_extension)"
