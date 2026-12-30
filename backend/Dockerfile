FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"
WORKDIR /app
# Pango and its libraries, and a font, for WeasyPrint's PDF exports.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir uv==0.13.5
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
ENTRYPOINT ["./entrypoint.sh"]
CMD ["api"]

# The worker adds the local models (CPU builds of torch), FFmpeg, and DejaVu fonts for slides.
FROM base AS worker
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
RUN uv sync --frozen --no-dev --no-install-project --group spans --group video
# Model files come from the models_data volume, filled by models_fetch; inference never downloads.
ENV HF_HOME=/models \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1
COPY . .

# Listed last, so a plain build gives the API image with no ML packages.
FROM base AS api
COPY . .
