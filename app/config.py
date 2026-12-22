"""Settings from environment variables (and .env for local runs)."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, "").strip() or default


OPENAI_API_KEY = _env("OPENAI_API_KEY")
PINECONE_API_KEY = _env("PINECONE_API_KEY")
TAVILY_API_KEY = _env("TAVILY_API_KEY")

# The architecture names GPT-5 Mini, which OpenAI shut down on 11 Dec 2026.
# gpt-5.4-mini is the default; set OPENAI_MODEL to use another model.
OPENAI_MODEL = _env("OPENAI_MODEL", "gpt-5.4-mini")
EMBEDDING_MODEL = "text-embedding-3-large"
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


def missing_keys() -> list[str]:
    keys = {
        "OPENAI_API_KEY": OPENAI_API_KEY,
        "PINECONE_API_KEY": PINECONE_API_KEY,
        "TAVILY_API_KEY": TAVILY_API_KEY,
    }
    return [name for name, value in keys.items() if not value]
