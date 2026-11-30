# GreenIT-Analysis CLI sur Node et le Chromium de Debian.
#
# Le Dockerfile du projet, et l'image communautaire qui en sort, posent le
# navigateur propriétaire de Google depuis son dépôt apt : celui-ci le
# remplace par le paquet « chromium » de Debian, et npm ne télécharge aucun
# navigateur (PUPPETEER_SKIP_DOWNLOAD).
#
# Construit par le menu External tools (mode « local-image ») :
#   podman build -t erplibre/greenit:0.2.0 \
#     --build-arg GREENIT_COMMIT=<commit> -f Dockerfile .
#
# L'outil vit en /greenit et le répertoire de travail est /reports : deux
# dossiers de premier niveau, d'où « ../reports » désigne le montage des
# rapports depuis l'un comme depuis l'autre. L'outil range ses résultats
# intermédiaires sous « <racine de l'outil>/<dossier du rapport>/json » ;
# un rapport passé en « ../reports/<analyse>/<rapport> » les garde donc
# dans le dossier de l'analyse, sur l'hôte.

# --- Construction : git ne sert qu'à tirer le commit épinglé.
FROM docker.io/library/node:24.22.3-trixie-slim AS construction
# Le commit de l'étiquette v0.2.0 ; la fiche le passe en --build-arg.
ARG GREENIT_COMMIT=c4fec990458591d48871d9bd0668d79962d1a9a3
ENV PUPPETEER_SKIP_DOWNLOAD=true \
    PUPPETEER_SKIP_CHROMIUM_DOWNLOAD=true
RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates \
 && rm -rf /var/lib/apt/lists/*
RUN git init -q /greenit \
 && git -C /greenit fetch -q --depth 1 \
      https://github.com/cnumr/GreenIT-Analysis-cli "$GREENIT_COMMIT" \
 && git -C /greenit checkout -q --detach FETCH_HEAD \
 && test "$(git -C /greenit rev-parse HEAD)" = "$GREENIT_COMMIT" \
 && rm -rf /greenit/.git
WORKDIR /greenit
# Le postinstall construit dist/greenItBundle.js ; les dépendances de test
# sont omises.
RUN npm ci --omit=dev --no-fund --no-audit \
 && npm cache clean --force

# --- Exécution.
FROM docker.io/library/node:24.22.3-trixie-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends chromium fonts-freefont-ttf \
 && rm -rf /var/lib/apt/lists/*
ENV CHROME_PATH=/usr/bin/chromium \
    PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium \
    PUPPETEER_SKIP_DOWNLOAD=true \
    PUPPETEER_SKIP_CHROMIUM_DOWNLOAD=true
COPY --from=construction /greenit /greenit
WORKDIR /reports
ENTRYPOINT ["node", "/greenit/greenit"]
