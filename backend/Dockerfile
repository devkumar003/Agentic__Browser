# Build from the repository root:  docker build -f backend/Dockerfile -t agentic-browser .
FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    DATA_DIR=/data \
    PORT=8000

RUN pip install --no-cache-dir uv
WORKDIR /app

# dependencies first (cached unless pyproject/uv.lock change)
COPY backend/pyproject.toml backend/uv.lock backend/.python-version ./
RUN uv sync --frozen --no-dev
ENV PATH="/app/.venv/bin:$PATH"

# Chromium + the system libraries it needs
RUN playwright install --with-deps chromium

COPY backend/ ./

# run as an unprivileged user; /data holds history, screenshots and saved logins
RUN useradd --create-home app && mkdir -p /data && chown -R app /data && chmod -R a+rX /ms-playwright
USER app
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request,os;urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/health')"
CMD ["python", "main.py"]
