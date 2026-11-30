# GNU Wget 1.x de Debian, pour « wget --spider » en conteneur : aucune
# image officielle n'existe, et le wget de busybox ou d'Alpine n'a pas de
# parcours récursif en araignée.
FROM docker.io/library/debian:trixie-20261123-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends wget ca-certificates \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /tmp
ENTRYPOINT ["wget"]
