FROM python:3.12-slim

LABEL org.opencontainers.image.title="Huddle" \
      org.opencontainers.image.description="Self-hosted fantasy football: leagues, live draft, lineups and scoring from real NFL stats" \
      org.opencontainers.image.source="https://github.com/slinky34/huddle"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HUDDLE_DATA=/data \
    PORT=8460

WORKDIR /app
COPY requirements.lock .
RUN pip install -r requirements.lock

COPY run.py .
COPY huddle ./huddle

RUN useradd --uid 1000 --create-home huddle && mkdir /data && chown huddle /data
USER huddle
VOLUME /data
EXPOSE 8460

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8460/healthz', timeout=4)"

CMD ["python", "run.py"]
