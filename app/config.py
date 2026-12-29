"""Settings from environment variables (and .env for local runs)."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, "").strip() or default


GEMINI_API_KEY = _env("GEMINI_API_KEY")
PINECONE_API_KEY = _env("PINECONE_API_KEY")
TAVILY_API_KEY = _env("TAVILY_API_KEY")

# The architecture names OpenAI (GPT-5 Mini and text-embedding-3-large). Google Gemini replaces it
# because it has a free tier; gemini-embedding-2 also returns 3,072 dimensions.
GEMINI_MODEL = _env("GEMINI_MODEL", "gemini-3.5-flash-lite")
EMBEDDING_MODEL = "gemini-embedding-2"
EMBEDDING_DIMENSIONS = 3072

PINECONE_INDEX = _env("PINECONE_INDEX", "enterprise-incident-response")
PINECONE_NAMESPACE = "runbooks"
PINECONE_CLOUD = _env("PINECONE_CLOUD", "aws")
PINECONE_REGION = _env("PINECONE_REGION", "us-east-1")

CHUNK_SIZE = 1000
CHUNK_OVERLAP = 200
TOP_K = int(_env("TOP_K", "5"))
MAX_QUERY_RETRIES = int(_env("MAX_QUERY_RETRIES", "2"))
MAX_REVISIONS = int(_env("MAX_REVISIONS", "2"))
MAX_UPLOAD_MB = int(_env("MAX_UPLOAD_MB", "10"))

DATA_DIR = Path(_env("DATA_DIR", str(BASE_DIR / "data")))
DATABASE_PATH = DATA_DIR / "incident_response.db"
BACKUP_DIR = Path(_env("BACKUP_DIR", str(DATA_DIR / "backups")))
BACKUP_KEEP = int(_env("BACKUP_KEEP", "14"))

METRICS_TOKEN = _env("METRICS_TOKEN")
SENTRY_DSN = _env("SENTRY_DSN")
ALERT_WEBHOOK_URL = _env("ALERT_WEBHOOK_URL")

TRUST_PROXY_HEADERS = _env("TRUST_PROXY_HEADERS", "false").lower() in ("1", "true", "yes", "on")
TRUSTED_PROXY_IPS = tuple(item.strip() for item in _env("TRUSTED_PROXY_IPS").split(",") if item.strip())
RENDER_EXTERNAL_HOSTNAME = _env("RENDER_EXTERNAL_HOSTNAME")
TRUSTED_HOSTS = tuple(
    item.strip()
    for item in (*_env("TRUSTED_HOSTS").split(","), RENDER_EXTERNAL_HOSTNAME)
    if item.strip()
)


def redact(text: str) -> str:
    """Hide API keys and monitoring secrets, in case an error message repeats one."""
    for key in (GEMINI_API_KEY, PINECONE_API_KEY, TAVILY_API_KEY, METRICS_TOKEN, SENTRY_DSN, ALERT_WEBHOOK_URL):
        if len(key) >= 6:
            text = text.replace(key, "***")
    return text


def missing_keys() -> list[str]:
    keys = {
        "GEMINI_API_KEY": GEMINI_API_KEY,
        "PINECONE_API_KEY": PINECONE_API_KEY,
        "TAVILY_API_KEY": TAVILY_API_KEY,
    }
    return [name for name, value in keys.items() if not value]
