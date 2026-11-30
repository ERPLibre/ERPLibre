# axe-core CLI sur Node, avec le Chromium et le chromedriver de Debian.
#
# Aucune image n'est publiée par le projet. Le paquet npm « chromedriver »
# télécharge sinon, à l'installation, un pilote d'une autre version que le
# navigateur : CHROMEDRIVER_SKIP_DOWNLOAD l'en empêche, et la fiche passe
# --chrome-path et --chromedriver-path, les deux de Debian, de la même
# version.
#
# Construit par le menu External tools (mode « local-image ») :
#   podman build -t erplibre/axe_core:4.14.1 -f Dockerfile .
#
# L'outil vit dans le projet npm /opt/axe, comme le mode « npm » sous
# private/ ; le répertoire de travail est le montage des rapports.
FROM docker.io/library/node:24.22.3-trixie-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      chromium chromium-driver fonts-liberation \
 && rm -rf /var/lib/apt/lists/*
# CHROME_TEST_PATH et CHROMEDRIVER_TEST_PATH vides : axe lit sinon ces deux
# variables dans ~/.browser-driver-manager/.env, et une valeur venue de là
# changerait le navigateur ou le pilote sans le dire.
ENV CHROME_PATH=/usr/bin/chromium \
    PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium \
    PUPPETEER_SKIP_DOWNLOAD=true \
    CHROMEDRIVER_SKIP_DOWNLOAD=true \
    CHROME_TEST_PATH= \
    CHROMEDRIVER_TEST_PATH=
RUN mkdir -p /opt/axe \
 && npm install --prefix /opt/axe --no-fund --no-audit --save-exact \
      @axe-core/cli@4.14.1 \
 && npm cache clean --force
WORKDIR /reports
ENTRYPOINT ["/opt/axe/node_modules/.bin/axe"]
