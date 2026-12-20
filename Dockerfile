# One image for every deployment target (Azure Container Apps, Proxmox VM, laptop).
# The backend is chosen by config / environment, never baked in.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 TECHDOC_HOME=/app
WORKDIR /app

RUN useradd --create-home --uid 10001 techdoc
# dependencies first, exactly as locked (every file checked against its SHA-256 hash);
# this layer is cached until requirements.lock changes
COPY requirements.lock ./
RUN pip install --require-hashes -r requirements.lock
COPY pyproject.toml README.md config.yaml ./
COPY src ./src
COPY app ./app
COPY data ./data
RUN pip install --no-deps . && mkdir -p outbox logs && chown -R techdoc /app
USER techdoc

EXPOSE 8501 8765
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health')" || exit 1
CMD ["streamlit", "run", "app/streamlit_app.py", "--server.address=0.0.0.0", "--server.port=8501", "--browser.gatherUsageStats=false"]
