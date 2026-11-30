# Lighthouse sur Node et le Chromium de Debian, jamais Chrome.
# TODO › Execute › Outils externes construit l'image « erplibre/lighthouse:
# <version> » depuis ce dossier ; LIGHTHOUSE_VERSION vient de la fiche
# (script/todo/external_tools_specs/performance.py).
FROM docker.io/library/node:24.22.3-trixie-slim

ARG LIGHTHOUSE_VERSION

# Le Chromium de Debian, et des polices pour que le rendu mesuré ressemble
# à celui d'un poste réel.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates chromium fonts-liberation \
 && rm -rf /var/lib/apt/lists/*

ENV CHROME_PATH=/usr/bin/chromium \
    PUPPETEER_SKIP_DOWNLOAD=true \
    PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium

RUN test -n "$LIGHTHOUSE_VERSION" \
 && npm install -g --no-fund --no-audit "lighthouse@${LIGHTHOUSE_VERSION}" \
 && npm cache clean --force

# Le conteneur tourne sous le compte de l'appelant : HOME pointe sur un
# dossier où tout compte écrit.
ENV HOME=/tmp
WORKDIR /tmp
ENTRYPOINT ["lighthouse"]
