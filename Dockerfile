FROM python:3.11-slim

WORKDIR /app

# FFmpeg with libopus is used only when WordPress cannot queue a voice preview; curl serves healthchecks.
RUN apt-get update && apt-get install -y --no-install-recommends curl ffmpeg gosu && rm -rf /var/lib/apt/lists/*

COPY bot/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY bot ./bot
COPY .env.example .env.example
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod 0755 /usr/local/bin/docker-entrypoint.sh

ENV PYTHONUNBUFFERED=1
ENV PORT=8000
ENV AHANGBAN_DB_PATH=/data/ahangban.db

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --retries=3 CMD curl -fsS "http://127.0.0.1:${PORT:-8000}/health" || exit 1

RUN groupadd --system --gid 10001 ahangban \
    && useradd --system --uid 10001 --gid 10001 --home-dir /nonexistent --shell /usr/sbin/nologin ahangban \
    && mkdir -p /data \
    && chown 10001:10001 /data

# The entrypoint repairs ownership of an existing root-owned named volume, then drops privileges.
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["python", "-m", "bot.main"]
