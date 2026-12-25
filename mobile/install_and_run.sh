#!/usr/bin/env bash

# La compilation ne part que sur une installation réussie : elle reposerait
# sinon les questions d'une installation qui vient d'échouer.
./mobile/install_mobile_dev.sh || exit 1
./mobile/compile_and_run.sh
