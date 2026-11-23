# Multi-stage container build for KisanAI Crop Solution
FROM python:3.10-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/*

# Install python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application source code
COPY . .

# Ensure static runtime directories exist
RUN mkdir -p static/uploads static/audio

EXPOSE 8000

# Production gunicorn invocation
CMD exec gunicorn --bind 0.0.0.0:$PORT --workers 3 --threads 2 --timeout 60 app:app
