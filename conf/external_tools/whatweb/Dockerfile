# WhatWeb sur le Ruby de l'image officielle, pour un hôte sans Ruby.
#
# Le projet ne publie aucune image. Celle-ci pose la même étiquette et les
# mêmes gems que le mode « source » de la fiche
# (script/todo/external_tools_specs/generale.py, GEMS_WHATWEB_EPINGLEES) :
# l'étiquette se vérifie contre son commit, et chaque gem s'installe à sa
# version, sans résolution de dépendance.
#
# Construit par le menu External tools (mode « local-image ») :
#   podman build -t erplibre/whatweb:0.6.4 -f Dockerfile .
#
# Le conteneur tourne sous l'uid de l'appelant : le code et les gems sont
# lisibles de tous, et seuls les rapports s'écrivent, dans leur montage.
FROM docker.io/library/ruby:3.4.12-slim-bookworm
ARG WHATWEB_VERSION=0.6.4
ARG WHATWEB_COMMIT=d279d93042d034f3fd29d5a893d44ccc0595d3f8
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates git \
 && git init --quiet /opt/whatweb \
 && git -C /opt/whatweb fetch --quiet --depth 1 \
      https://github.com/urbanadventurer/WhatWeb "v${WHATWEB_VERSION}" \
 && git -C /opt/whatweb checkout --quiet --detach FETCH_HEAD \
 && test "$(git -C /opt/whatweb rev-parse HEAD)" = "${WHATWEB_COMMIT}" \
 && rm -rf /opt/whatweb/.git \
 && apt-get purge -y --auto-remove git \
 && rm -rf /var/lib/apt/lists/*
RUN for gem in public_suffix:6.0.2 addressable:2.9.2 ipaddr:1.3.0 \
      getoptlong:0.2.1 resolv-replace:0.1.1; do \
      gem install --no-document --ignore-dependencies \
        "${gem%%:*}" -v "${gem#*:}" || exit 1; \
    done
WORKDIR /reports
ENTRYPOINT ["/opt/whatweb/whatweb"]
