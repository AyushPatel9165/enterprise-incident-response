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
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
