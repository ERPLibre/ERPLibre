# Wapiti en conteneur : l'image que la fiche « wapiti » construit
# (erplibre/wapiti:<version>), à défaut d'image publiée par le projet.
#
# wapiti3 exige Python 3.12 à 3.14 : la base est épinglée sur une version
# exacte de cette plage. WAPITI_VERSION vient de la fiche (« --build-arg ») :
# sans elle, l'exigence « wapiti3== » ne se résout pas et la construction
# échoue. Le moteur lance l'image sous le compte de l'appelant et pose HOME
# sur /tmp : la session et la configuration de Wapiti s'y écrivent, et
# disparaissent avec le conteneur.
FROM docker.io/library/python:3.13.18-slim-trixie
ARG WAPITI_VERSION
RUN pip install --no-cache-dir --disable-pip-version-check \
        "wapiti3==${WAPITI_VERSION}"
ENTRYPOINT ["wapiti"]
