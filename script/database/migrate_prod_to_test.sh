#!/usr/bin/env bash
# Turn a restored production database into a development copy: the second
# step of TODO › Database › Restore from backup, update_prod_to_dev.sh, which installs
# then uninstalls user_test, disable_mail_server, disable_payment_provider,
# and disable_auto_backup when auto_backup is installed.
# The first step restores with Odoo's neutralization (Odoo >= 16):
#   ./script/database/db_restore.py -d DATABASE --image /path/backup.zip --neutralize --ignore_cache
# or, both steps at once: make db_restore_prod_client BACKUP=/path/backup.zip
if [ $# -ne 1 ]; then
    echo "Usage: $0 DATABASE"
    exit 1
fi

exec ./script/addons/update_prod_to_dev.sh "$1"
