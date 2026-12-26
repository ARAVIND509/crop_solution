# Production container image for KisanAI Crop Solution v4.0
# Standardized on Python 3.13.5 to match the verified ML artifact & CI environment.
FROM python:3.13.5-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000 \
    RATE_LIMIT_PER_MINUTE=60

WORKDIR /app

# Install runtime dependencies only (libgomp1 required for scikit-learn/OpenMP)
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --shell /bin/bash appuser

# Install exact pinned Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application source code & prebuilt versioned model artifact/metadata
COPY --chown=appuser:appuser . .

# Ensure audio cache dir exists and is writable by non-root user
# (User image uploads use private OS temp dir and are deleted immediately after screening)
RUN mkdir -p static/audio && chown -R appuser:appuser static/audio /app/models

# Fail fast if versioned ML artifact or precomputed metadata is missing/corrupt (never train at request time)
RUN python train.py --verify

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os, urllib.request; port = os.environ.get('PORT', '8000'); urllib.request.urlopen(f'http://127.0.0.1:{port}/health/live', timeout=3)" || exit 1

# Production Gunicorn invocation (--preload loads the ML artifact once before fork)
CMD exec gunicorn --bind 0.0.0.0:$PORT --workers 2 --threads 4 --preload --timeout 60 app:app
