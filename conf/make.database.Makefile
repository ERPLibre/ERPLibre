############
# DATABASE #
############

.PHONY: db_list
db_list:
	./odoo_bin.sh db list

.PHONY: db_list_incompatible_database
db_list_incompatible_database:
	./odoo_bin.sh db list-incompatible

.PHONY: db_version
db_version:
	./odoo_bin.sh db version

.PHONY: db_drop_db_test
db_drop_db_test:
	./odoo_bin.sh db drop --if-exists test

.PHONY: db_drop_db_test2
db_drop_db_test2:
	./odoo_bin.sh db drop --if-exists test2

.PHONY: db_drop_db_test3
db_drop_db_test3:
	./odoo_bin.sh db drop --if-exists test3

.PHONY: db_drop_all
db_drop_all:
	./script/database/db_drop_all.py

.PHONY: db_drop_test
db_drop_test:
	./script/database/db_drop_all.py --test_only

.PHONY: db_clean_cache
db_clean_cache:
	./script/database/db_restore.py --clean_cache

.PHONY: db_restore_erplibre_base_db_test
db_restore_erplibre_base_db_test:
	./script/database/db_restore.py --database test

.PHONY: db_erplibre_base_db_test_update_all
db_erplibre_base_db_test_update_all:
	./script/addons/update_addons_all.sh test

.PHONY: db_restore_erplibre_base_db_test_module_test
db_restore_erplibre_base_db_test_module_test:
	./script/database/db_restore.py --database test
	./script/addons/install_addons.sh test test

# restore a production backup as a development copy, the chain of
# TODO › Execute › Database › Restore from backup (.zip):
# db_restore.py --neutralize (Odoo >= 16) --ignore_cache, then
# update_prod_to_dev.sh. BACKUP is a path to the .zip, kept outside the
# checkout (image_db/ is a clone of a public repository); a path never gets
# a _cache_ copy; realpath in the shell keeps a path with spaces whole, where
# make's abspath splits it. REPLACES the database $(DB)_neutralize
# (DB=prod_client).
#   make db_restore_prod_client BACKUP=~/backups/client.zip [DB=client]
.PHONY: db_restore_prod_client
db_restore_prod_client: DB ?= prod_client
db_restore_prod_client:
	@test -n "$(BACKUP)" || { echo "BACKUP=/path/to/backup.zip is required"; exit 2; }
	@test -f "$(BACKUP)" || { echo "No such file: $(BACKUP)"; exit 2; }
	./script/database/db_restore.py --database $(DB)_neutralize --image "$$(realpath "$(BACKUP)")" --ignore_cache $$(./.venv.erplibre/bin/python -c "from script.database.db_duplicate import supporte_neutralisation as s; print('--neutralize' if s() else '')")
	./script/addons/update_prod_to_dev.sh $(DB)_neutralize

.PHONY: db_restore_erplibre_base_db_test_image_test
db_restore_erplibre_base_db_test_image_test:
	./script/database/db_restore.py --database test --image test

.PHONY: db_restore_erplibre_website_db_test
db_restore_erplibre_website_db_test:
	./script/database/db_restore.py --database test --image erplibre_website

.PHONY: db_restore_erplibre_website_chat_crm_db_test
db_restore_erplibre_website_chat_crm_db_test:
	./script/database/db_restore.py --database test --image erplibre_website_chat_crm

.PHONY: db_restore_erplibre_ecommerce_base_db_test
db_restore_erplibre_ecommerce_base_db_test:
	./script/database/db_restore.py --database test --image erplibre_ecommerce_base
