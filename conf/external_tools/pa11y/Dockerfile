# Pa11y (par pa11y-ci) sur Node et le Chromium de Debian.
#
# Aucune image n'est publiée par le projet. Puppeteer télécharge sinon son
# propre navigateur à l'installation : PUPPETEER_SKIP_DOWNLOAD l'en empêche,
# et la configuration que la fiche écrit nomme /usr/bin/chromium.
#
# Construit par le menu External tools (mode « local-image ») :
#   podman build -t erplibre/pa11y:5.0.0 -f Dockerfile .
#
# Les trois paquets vivent dans le projet npm /opt/pa11y, comme le mode
# « npm » sous private/ : pa11y-ci y trouve son rapporteur HTML par la
# résolution ordinaire de Node. Le répertoire de travail est le montage des
# rapports.
FROM docker.io/library/node:24.22.3-trixie-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends chromium fonts-liberation \
 && rm -rf /var/lib/apt/lists/*
ENV CHROME_PATH=/usr/bin/chromium \
    PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium \
    PUPPETEER_SKIP_DOWNLOAD=true \
    PUPPETEER_SKIP_CHROMIUM_DOWNLOAD=true
RUN mkdir -p /opt/pa11y \
 && npm install --prefix /opt/pa11y --no-fund --no-audit --save-exact \
      pa11y-ci@5.0.0 pa11y@10.0.0 pa11y-ci-reporter-html@9.0.0 \
 && npm cache clean --force
WORKDIR /reports
ENTRYPOINT ["/opt/pa11y/node_modules/.bin/pa11y-ci"]
