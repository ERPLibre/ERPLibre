# Scrapy épinglé sur le Python officiel : aucune image officielle n'existe.
# Les roues seules (--only-binary) : rien ne se compile à la construction.
FROM docker.io/library/python:3.13.18-slim-trixie
RUN pip install --no-cache-dir --disable-pip-version-check \
    --only-binary=:all: scrapy==2.20.0
WORKDIR /tmp
ENTRYPOINT ["scrapy"]
