# Le pilote crt.sh (crtsh.py, bibliothèque standard) sur le Python
# officiel, avec le client PostgreSQL de Debian pour le repli sur la base
# publique de crt.sh.
#
# TODO › Execute › Outils externes construit l'image
# « erplibre/crtsh:<version> » depuis ce dossier ; la version est celle de
# crtsh.py (VERSION), les arguments viennent de la fiche
# (script/todo/external_tools_specs/renseignement.py).
FROM docker.io/library/python:3.13.18-slim-trixie
RUN apt-get update \
 && apt-get install -y --no-install-recommends postgresql-client \
    ca-certificates \
 && rm -rf /var/lib/apt/lists/*
COPY crtsh.py /opt/crtsh/crtsh.py
WORKDIR /tmp
ENTRYPOINT ["python3", "-I", "/opt/crtsh/crtsh.py"]
