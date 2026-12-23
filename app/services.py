"""The only external services the app uses: Google Gemini, Pinecone and Tavily."""
import logging
import threading
import time
from functools import lru_cache

from google import genai
from google.genai import errors, types
from pinecone import Pinecone, ServerlessSpec
from pinecone.errors.exceptions import ConflictError
from pydantic import BaseModel
from tavily import TavilyClient

from app import config

logger = logging.getLogger(__name__)


class MissingKeyError(RuntimeError):
    def __init__(self, name: str):
        super().__init__(f"{name} is not set. Add it to .env and restart the server.")
        self.name = name


class GeminiError(RuntimeError):
    """Gemini could not answer; the message is Google's own explanation."""


class GeminiLimitError(GeminiError):
    """Gemini's usage limit is reached and a short wait did not clear it."""


def _require(value: str, name: str) -> str:
    if not value:
        raise MissingKeyError(name)
    return value


def fix_unicode(text: str) -> str:
    """Join surrogate pairs and replace lone ones, which cannot be sent or saved as UTF-8."""
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


# --- Gemini -----------------------------------------------------------------

_client_lock = threading.Lock()


@lru_cache(maxsize=1)
def _connect_gemini() -> genai.Client:
    # The SDK retries server errors. Rate limits (429) are handled by _gemini, which waits as long
    # as Google asks: the SDK's own back-off is too short for a per-minute limit.
    retry = types.HttpRetryOptions(attempts=3, http_status_codes=[408, 500, 502, 503, 504])
    return genai.Client(
        api_key=_require(config.GEMINI_API_KEY, "GEMINI_API_KEY"),
        http_options=types.HttpOptions(timeout=90_000, retry_options=retry),  # milliseconds
    )


def gemini_client() -> genai.Client:
    # Only one client may ever be built: a spare one closes its connection when it is discarded,
    # which breaks the request that is using it.
    with _client_lock:
        return _connect_gemini()


def _quota(error: errors.APIError) -> tuple[float, bool]:
    """From a 429 response: seconds Google asks us to wait, and whether a daily limit is used up."""
    wait, daily = 60.0, False
    body = error.details if isinstance(error.details, dict) else {}
    for detail in body.get("error", {}).get("details", []):
        if "retryDelay" in detail:
            wait = float(detail["retryDelay"].rstrip("s"))
        daily = daily or any("PerDay" in v.get("quotaId", "") for v in detail.get("violations", []))
    return wait, daily


def _gemini(request):
    """Run one Gemini request, waiting out the free tier's per-minute limit."""
    for attempt in range(1, 5):
        try:
            return request()
        except errors.APIError as error:
            if error.code != 429:
                raise GeminiError(f"{error.code} {error.message}") from error
            wait, daily = _quota(error)
            logger.warning("Gemini limit reached: %s", error.message)  # names the quota and its size
            if daily:
                raise GeminiLimitError(
                    "Gemini's free daily limit is used up. It resets at midnight US Pacific time "
                    "(early afternoon in India)."
                ) from error
            if attempt == 4 or wait > 65:
                raise GeminiLimitError("Gemini's free limit is still full. Wait a minute and try again.") from error
            logger.warning("Waiting %.0f s for the Gemini limit to clear", wait)
            time.sleep(wait + 1)


def _generate(instructions: str, prompt: str, **settings) -> types.GenerateContentResponse:
    options = types.GenerateContentConfig(
        system_instruction=instructions,
        store=False,  # keep requests out of Google's API logs
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),  # no tools are used
        **settings,
    )
    return _gemini(
        lambda: gemini_client().models.generate_content(model=config.GEMINI_MODEL, contents=prompt, config=options)
    )


def generate_text(instructions: str, prompt: str) -> str:
    return fix_unicode(_generate(instructions, prompt).text or "").strip()


def generate_structured(instructions: str, prompt: str, schema: type[BaseModel]):
    response = _generate(instructions, prompt, response_mime_type="application/json", response_schema=schema)
    if response.parsed is None:
        raise GeminiError(f"The model returned no {schema.__name__} result.")
    return response.parsed


def _batches(texts: list[str], max_texts: int = 100, max_chars: int = 20_000):
    """Keep each request within 100 texts and well under the free 30,000 tokens a minute."""
    batch, size = [], 0
    for text in texts:
        if batch and (len(batch) == max_texts or size + len(text) > max_chars):
            yield batch
            batch, size = [], 0
        batch.append(text)
        size += len(text)
    if batch:
        yield batch


def _embed(texts: list[str]) -> list[list[float]]:
    options = types.EmbedContentConfig(output_dimensionality=config.EMBEDDING_DIMENSIONS)
    vectors: list[list[float]] = []
    for batch in _batches(texts):
        # One Content per text: given plain strings, gemini-embedding-2 returns one combined vector.
        contents = [types.Content(parts=[types.Part(text=text)]) for text in batch]
        response = _gemini(
            lambda: gemini_client().models.embed_content(
                model=config.EMBEDDING_MODEL, contents=contents, config=options
            )
        )
        if len(response.embeddings) != len(batch):
            raise GeminiError(f"Expected {len(batch)} embeddings, got {len(response.embeddings)}.")
        vectors.extend(item.values for item in response.embeddings)
    return vectors


# gemini-embedding-2 takes the retrieval task as a text prefix.
def embed_documents(title: str, texts: list[str]) -> list[list[float]]:
    return _embed([f"title: {title} | text: {text}" for text in texts])


def embed_query(query: str) -> list[float]:
    return _embed([f"task: question answering | query: {query}"])[0]


# --- Pinecone ---------------------------------------------------------------

_index_lock = threading.Lock()


@lru_cache(maxsize=1)
def _connect_index():
    client = Pinecone(api_key=_require(config.PINECONE_API_KEY, "PINECONE_API_KEY"))
    if not client.has_index(config.PINECONE_INDEX):
        try:
            client.create_index(
                name=config.PINECONE_INDEX,
                dimension=config.EMBEDDING_DIMENSIONS,
                metric="cosine",
                spec=ServerlessSpec(cloud=config.PINECONE_CLOUD, region=config.PINECONE_REGION),
            )
        except ConflictError:  # another process created it first
            pass
    for _ in range(60):  # a new index, maybe still being created by another process, takes a moment
        if client.describe_index(config.PINECONE_INDEX).status.ready:
            break
        time.sleep(1)
    return client.index(name=config.PINECONE_INDEX)


def pinecone_index():
    with _index_lock:  # requests arriving together must not all try to create the index
        return _connect_index()


def upsert_chunks(records: list[dict]) -> None:
    index = pinecone_index()
    # Pinecone allows 2 MB per upsert request. One 3,072-d record is about 67 KB as JSON.
    for start in range(0, len(records), 16):
        index.upsert(vectors=records[start : start + 16], namespace=config.PINECONE_NAMESPACE)


def chunk_ids(doc_id: str) -> list[str]:
    """IDs of all the chunks Pinecone holds for one document."""
    pages = pinecone_index().list(prefix=f"{doc_id}#", namespace=config.PINECONE_NAMESPACE)
    return [item.id for page in pages for item in page.vectors]


def delete_chunks(ids: list[str]) -> None:
    index = pinecone_index()
    for start in range(0, len(ids), 1000):  # Pinecone allows 1,000 IDs per delete request
        index.delete(ids=ids[start : start + 1000], namespace=config.PINECONE_NAMESPACE)


def search_runbooks(query: str) -> list[dict]:
    result = pinecone_index().query(
        vector=embed_query(query),
        top_k=config.TOP_K,
        namespace=config.PINECONE_NAMESPACE,
        include_metadata=True,
    )
    documents = []
    for match in result.matches:
        metadata = dict(match.metadata or {})
        documents.append(
            {
                "source": metadata.get("source", match.id),
                "chunk": int(metadata.get("chunk", 0)),
                "text": metadata.get("text", ""),
                "score": float(match.score or 0),
                "url": None,
            }
        )
    return documents


# --- Tavily -----------------------------------------------------------------

def web_search(query: str) -> list[dict]:
    client = TavilyClient(api_key=_require(config.TAVILY_API_KEY, "TAVILY_API_KEY"))
    # Tavily rejects queries longer than 400 characters.
    response = client.search(query=query[:400], max_results=config.TOP_K, search_depth="basic")
    return [
        {
            "source": fix_unicode(item.get("title") or item.get("url") or ""),
            "chunk": None,
            "text": fix_unicode(item.get("content") or ""),  # scraped pages can hold broken characters
            "score": float(item.get("score") or 0),
            "url": fix_unicode(item["url"]) if item.get("url") else None,
        }
        for item in response.get("results", [])
    ]
