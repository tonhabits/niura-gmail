FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    NIURA_HOME=/data/niura \
    NIURA_HOST=0.0.0.0 \
    NIURA_PORT=8790

WORKDIR /app
COPY niura_gmail /app/niura_gmail
COPY bin /app/bin
COPY README.md CHANGELOG.md LICENSE /app/

RUN useradd --create-home --uid 10001 niura \
    && mkdir -p /data/niura \
    && chown -R niura:niura /data/niura /app \
    && chmod +x /app/bin/niura-gmaild /app/bin/niura-gmail /app/bin/niura-gmail-ctl

USER niura
VOLUME ["/data/niura"]
EXPOSE 8790

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8790/healthz', timeout=2)" || exit 1

ENTRYPOINT ["/app/bin/niura-gmaild"]
