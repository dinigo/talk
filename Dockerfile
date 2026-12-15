FROM ghcr.io/astral-sh/uv:0.13.15 AS uv
FROM python:3.13-slim

COPY --from=uv /uv /usr/local/bin/uv
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg libsndfile1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --user-group --uid 10001 talk

WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never \
    UV_SYSTEM_CERTS=true \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    TTS_CONFIG_FILE=/app/config.example.yaml

COPY pyproject.toml uv.lock ./
RUN --mount=type=secret,id=build_ca,target=/etc/ssl/certs/ca-certificates.crt \
    uv sync --locked --no-dev --no-install-project

COPY src/ src/
RUN --mount=type=secret,id=build_ca,target=/etc/ssl/certs/ca-certificates.crt \
    uv sync --locked --no-dev --no-editable \
    && install -d -o talk -g talk output downloads uploads
COPY web/ web/
COPY config.example.yaml ./

USER talk
EXPOSE 8000
CMD ["uvicorn", "src.web.web:app", "--host", "0.0.0.0", "--port", "8000"]
