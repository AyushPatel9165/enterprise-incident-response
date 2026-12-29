FROM python:3.13-slim

# The UVICORN_ settings apply to every way of starting the server here (HTTP or HTTPS): refuse huge
# request headers, which the default parser holds in memory without limit, and do not name the server.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UVICORN_HTTP=h11 \
    UVICORN_H11_MAX_INCOMPLETE_EVENT_SIZE=65536 \
    UVICORN_SERVER_HEADER=false

WORKDIR /srv

COPY requirements.txt .
# pip is not needed to run the app, and it bundles old copies of libraries with known vulnerabilities.
RUN pip install --no-cache-dir -r requirements.txt \
    && pip uninstall --yes pip

COPY app ./app
COPY static ./static
COPY sample_docs ./sample_docs

# Run as a non-root user; SQLite memory and audit log live in /srv/data (mount a volume).
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /srv/data \
    && chown appuser:appuser /srv/data
USER appuser

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import ssl, urllib.request; args = open('/proc/1/cmdline', 'rb').read().decode(errors='ignore').split('\\0'); port = next((args[i + 1] if a == '--port' and i + 1 < len(args) else a.split('=', 1)[1] for i, a in enumerate(args) if a == '--port' or a.startswith('--port=')), '8000'); https = any(a == '--ssl-certfile' or a.startswith('--ssl-certfile=') for a in args); ctx = ssl._create_unverified_context() if https else None; r = urllib.request.urlopen(f'http{\"s\" if https else \"\"}://127.0.0.1:{port}/', timeout=5, context=ctx); assert r.status == 200"]
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port \"${PORT:-8000}\""]
