FROM python:3.12-slim

LABEL org.opencontainers.image.title="PlexMailer" \
      org.opencontainers.image.description="Email newsletters and notifications for Plex and its companion apps" \
      org.opencontainers.image.source="https://github.com/tmh20447/plexmailer" \
      org.opencontainers.image.licenses="MIT"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CONFIG_DIR=/config \
    TZ=UTC

WORKDIR /opt/plexmailer
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app

VOLUME /config
EXPOSE 8484

HEALTHCHECK --interval=60s --timeout=10s --start-period=20s \
  CMD python -c "import httpx; httpx.get('http://localhost:8484/health', timeout=5).raise_for_status()" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8484"]
