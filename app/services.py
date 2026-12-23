"""The only external services the app uses: OpenAI, Pinecone and Tavily."""
import threading
import time
from functools import lru_cache

from openai import OpenAI
from pinecone import Pinecone, ServerlessSpec
from pinecone.errors.exceptions import ConflictError
from pydantic import BaseModel
from tavily import TavilyClient

from app import config


class MissingKeyError(RuntimeError):
    def __init__(self, name: str):
        super().__init__(f"{name} is not set. Add it to .env and restart the server.")
        self.name = name


def _require(value: str, name: str) -> str:
    if not value:
        raise MissingKeyError(name)
    return value


# --- OpenAI -----------------------------------------------------------------

@lru_cache(maxsize=1)
def openai_client() -> OpenAI:
    return OpenAI(api_key=_require(config.OPENAI_API_KEY, "OPENAI_API_KEY"), timeout=90, max_retries=2)


def generate_text(instructions: str, prompt: str) -> str:
    response = openai_client().responses.create(
        model=config.OPENAI_MODEL, instructions=instructions, input=prompt, store=False
    )
    return response.output_text.strip()


def generate_structured(instructions: str, prompt: str, schema: type[BaseModel]):
    response = openai_client().responses.parse(
        model=config.OPENAI_MODEL,
        instructions=instructions,
        input=prompt,
        text_format=schema,
        store=False,
    )
    if response.output_parsed is None:
        raise RuntimeError(f"The model returned no {schema.__name__} result.")
    return response.output_parsed


def embed_texts(texts: list[str]) -> list[list[float]]:
    vectors: list[list[float]] = []
    for start in range(0, len(texts), 100):
        response = openai_client().embeddings.create(
            model=config.EMBEDDING_MODEL, input=texts[start : start + 100]
        )
        vectors.extend(item.embedding for item in response.data)
    return vectors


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


def delete_chunks(ids: list[str]) -> None:
    index = pinecone_index()
    for start in range(0, len(ids), 1000):  # Pinecone allows 1,000 IDs per delete request
        index.delete(ids=ids[start : start + 1000], namespace=config.PINECONE_NAMESPACE)


def search_runbooks(query: str) -> list[dict]:
    result = pinecone_index().query(
        vector=embed_texts([query])[0],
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
            "source": item.get("title") or item.get("url"),
            "chunk": None,
            "text": item.get("content") or "",
            "score": float(item.get("score") or 0),
            "url": item.get("url"),
        }
        for item in response.get("results", [])
    ]
