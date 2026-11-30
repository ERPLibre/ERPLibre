# pa11y-dashboard sur Node et le Chromium de Debian.
#
# Le projet ne publie aucune image ; son Dockerfile.example laisse Puppeteer
# télécharger son propre navigateur. Celui-ci pose le paquet « chromium » de
# Debian et npm ne télécharge aucun navigateur (PUPPETEER_SKIP_DOWNLOAD).
#
# Construit par le moteur à chaque déploiement, avant « up » (la fiche
# porte Service.image_locale) :
#   podman build -t erplibre/pa11y_dashboard:5.2.1 -f Dockerfile .
#
# Le tableau de bord écoute sur 4000 ; son service web d'API reste sur
# 127.0.0.1:3000, DANS le conteneur, et n'est jamais publié. NODE_ENV nomme
# un fichier config/production.json que le clone n'a pas : la configuration
# vient donc entière des variables d'environnement.

# --- Construction : git ne sert qu'à tirer l'étiquette épinglée.
FROM docker.io/library/node:24.22.3-trixie-slim AS construction
# L'étiquette 5.2.1 et son commit, vérifié après le clone : une étiquette
# déplacée dans le dépôt arrête la construction.
ARG PA11Y_DASHBOARD_ETIQUETTE=5.2.1
ARG PA11Y_DASHBOARD_COMMIT=198745e017558b9ef6a8fa1d42419da0fe7d9c90
ENV PUPPETEER_SKIP_DOWNLOAD=true \
    PUPPETEER_SKIP_CHROMIUM_DOWNLOAD=true
RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates \
 && rm -rf /var/lib/apt/lists/*
RUN git clone -q --depth 1 --branch "$PA11Y_DASHBOARD_ETIQUETTE" \
      https://github.com/pa11y/pa11y-dashboard.git /app \
 && test "$(git -C /app rev-parse HEAD)" = "$PA11Y_DASHBOARD_COMMIT" \
 && rm -rf /app/.git
WORKDIR /app
# package-lock.json fixe tout l'arbre ; les dépendances de test sont omises.
RUN npm ci --omit=dev --no-fund --no-audit \
 && npm cache clean --force

# --- Exécution, sous le compte « node » de l'image.
FROM docker.io/library/node:24.22.3-trixie-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends chromium fonts-liberation \
 && rm -rf /var/lib/apt/lists/*
# Chromium garde son bac à sable : le processus tourne sous « node », non
# root. CHROMIUM_FLAGS (séparées par des virgules) n'est ici qu'un défaut ;
# le gabarit compose le remplace par PA11Y_DASHBOARD_CHROMIUM_FLAGS du .env,
# seul endroit où « --no-sandbox » s'ajoute, sur un moteur qui refuse à
# Chromium les espaces de noms de son bac à sable.
ENV CHROME_PATH=/usr/bin/chromium \
    PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium \
    PUPPETEER_SKIP_DOWNLOAD=true \
    PUPPETEER_SKIP_CHROMIUM_DOWNLOAD=true \
    CHROMIUM_EXECUTABLE=/usr/bin/chromium \
    CHROMIUM_FLAGS=--disable-dev-shm-usage \
    NODE_ENV=production \
    PORT=4000 \
    NOINDEX=true \
    WEBSERVICE_HOST=127.0.0.1 \
    WEBSERVICE_PORT=3000
COPY --from=construction /app /app
WORKDIR /app
USER node
EXPOSE 4000
CMD ["node", "index.js"]
