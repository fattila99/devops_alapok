# KépMűhely futtatási image.
#
# A build a futásidejű függőségeket telepíti, majd nem root felhasználóval
# (UID 10001) indítja a szolgáltatást. Az írható hely csak a /data kötet és a
# /tmp; a gyökérfájlrendszer read-only (a Compose/Kubernetes állítja be).
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    KEPMUHELY_DATA_DIR=/data \
    HOST=0.0.0.0 \
    PORT=8080

WORKDIR /app

COPY requirements.txt ./
# A base image csomagjai elavultak lehetnek (Trivy HIGH/CRITICAL leletek), ezért
# a build a legfrissebb biztonsági javításokra frissít, majd telepíti a Python
# függőségeket és létrehozza a nem root felhasználót.
RUN apt-get update \
    && apt-get -y upgrade \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip install --no-cache-dir --upgrade "pip>=25.3" "setuptools>=78.1.1" \
    && pip install --no-cache-dir --only-binary=:all: -r requirements.txt \
    && groupadd --system --gid 10001 kepmuhely \
    && useradd --system --uid 10001 --gid 10001 --home-dir /app --no-create-home kepmuhely \
    && mkdir -p /data \
    && chown 10001:10001 /data

COPY app ./app

ARG BUILD_VERSION=1.0.0
ARG BUILD_REVISION=local
ENV KEPMUHELY_VERSION=${BUILD_VERSION} \
    KEPMUHELY_REVISION=${BUILD_REVISION}

LABEL org.opencontainers.image.title="kepmuhely" \
      org.opencontainers.image.description="Képfeltöltés, WebP-feldolgozás és letöltés" \
      org.opencontainers.image.version="${BUILD_VERSION}" \
      org.opencontainers.image.revision="${BUILD_REVISION}" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.source="https://github.com/fattila99/devops_alapok"

USER 10001:10001
VOLUME ["/data"]
EXPOSE 8080

HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=2)"]

CMD ["python", "-m", "app.server"]
