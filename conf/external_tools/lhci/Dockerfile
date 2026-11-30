# La ligne de commande de Lighthouse CI (lhci) sur Node et le Chromium de
# Debian, jamais Chrome : l'image publiée lhci-client pose Google Chrome.
# TODO › Execute › Outils externes construit l'image « erplibre/lhci:
# <version> » depuis ce dossier ; LHCI_VERSION vient de la fiche
# (script/todo/external_tools_specs/performance.py).
FROM docker.io/library/node:24.22.3-trixie-slim

ARG LHCI_VERSION

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates chromium fonts-liberation \
 && rm -rf /var/lib/apt/lists/*

ENV CHROME_PATH=/usr/bin/chromium \
    PUPPETEER_SKIP_DOWNLOAD=true \
    PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium

RUN test -n "$LHCI_VERSION" \
 && npm install -g --no-fund --no-audit "@lhci/cli@${LHCI_VERSION}" \
 && npm cache clean --force

# lhci collect écrit ses mesures dans ./.lighthouseci : le répertoire de
# travail est un dossier où tout compte écrit, effacé avec le conteneur.
# Le rapport, lui, sort par --upload.outputDir ou vers le serveur.
RUN mkdir -m 1777 /tmp/lhci
ENV HOME=/tmp
WORKDIR /tmp/lhci
ENTRYPOINT ["lhci"]
