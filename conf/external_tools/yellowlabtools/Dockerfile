# Yellow Lab Tools (ligne de commande et serveur web) sur Node et le
# Chromium de Debian, jamais Chrome.
#
# TODO › Execute › Outils externes construit l'image
# « erplibre/yellowlabtools:<version> » depuis ce dossier ; les arguments
# viennent de la fiche (script/todo/external_tools_specs/performance.py).
# Une seule image sert les deux usages : l'ENTRYPOINT lance le lanceur de
# la ligne de commande (ylt-rapport.cjs), et le gabarit compose le remplace
# par le serveur (node bin/server.js).
#
# Node 22 : le Puppeteer 21 que tire le projet ne se charge plus sous un
# Node plus récent. Les binaires d'optimisation d'images sont ceux de
# Debian, et non ceux que leurs paquets npm téléchargeraient.
FROM docker.io/library/node:22.23.5-trixie-slim

ARG YLT_SERVEUR_DEPOT
ARG YLT_SERVEUR_COMMIT

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates chromium fonts-liberation git \
      jpegoptim libjpeg-turbo-progs optipng \
 && rm -rf /var/lib/apt/lists/*

ENV CHROME_PATH=/usr/bin/chromium \
    PUPPETEER_SKIP_DOWNLOAD=true \
    PUPPETEER_SKIP_CHROMIUM_DOWNLOAD=true \
    PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium \
    PHANTOMAS_CHROMIUM_EXECUTABLE=/usr/bin/chromium

# Le serveur au commit épinglé ; il dépend de yellowlabtools, que la ligne
# de commande reprend. Aucun script d'installation ne tourne, sauf celui de
# sharp (sa bibliothèque native) : Puppeteer n'a ainsi rien à télécharger.
WORKDIR /opt/ylt
RUN test -n "$YLT_SERVEUR_DEPOT" && test -n "$YLT_SERVEUR_COMMIT" \
 && git init --quiet . \
 && git remote add origin "$YLT_SERVEUR_DEPOT" \
 && git fetch --depth 1 origin "$YLT_SERVEUR_COMMIT" \
 && git checkout --quiet --detach FETCH_HEAD \
 && rm -rf .git test \
 && npm install --omit=dev --ignore-scripts --no-fund --no-audit \
      --legacy-peer-deps \
 && npm rebuild sharp \
 && for outil in jpegoptim:jpegoptim jpegtran:jpegtran optipng:optipng; do \
      nom="${outil%%:*}"; binaire="${outil##*:}"; \
      mkdir -p "node_modules/${nom}-bin/vendor"; \
      ln -sf "/usr/bin/${binaire}" "node_modules/${nom}-bin/vendor/${binaire}"; \
    done \
 && npm cache clean --force \
 && mkdir -p results tmp \
 && chmod 1777 results tmp

COPY ylt-rapport.cjs /opt/ylt/ylt-rapport.cjs

# Chromium refuse de démarrer en root sans --no-sandbox, et Phantomas ne
# lui transmet aucun drapeau : le lanceur de Debian source chaque fichier
# de /etc/chromium.d/, qui ajoute ici le drapeau quand le compte est root
# (Docker sans privilège, où root est le compte de l'hôte). Sous un autre
# compte, le bac à sable reste actif.
RUN printf '%s\n' \
      'if [ "$(id -u)" = 0 ]; then' \
      '  export CHROMIUM_FLAGS="$CHROMIUM_FLAGS --no-sandbox"' \
      'fi' > /etc/chromium.d/erplibre-root

# Le conteneur tourne sous le compte de l'appelant : HOME et les caches du
# navigateur pointent sur un dossier où tout compte écrit.
ENV HOME=/tmp \
    XDG_CONFIG_HOME=/tmp/.chromium \
    XDG_CACHE_HOME=/tmp/.chromium
EXPOSE 8383
ENTRYPOINT ["node", "/opt/ylt/ylt-rapport.cjs"]
