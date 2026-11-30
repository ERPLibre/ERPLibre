# La ligne de commande httrack de Debian, sans WebHTTrack : aucune image
# officielle n'existe.
FROM docker.io/library/debian:trixie-20261123-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends httrack ca-certificates \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /tmp
ENTRYPOINT ["httrack"]
