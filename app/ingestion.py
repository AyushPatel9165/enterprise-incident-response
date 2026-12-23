"""Ingestion pipeline: load document -> chunk (1,000 / 200) -> embed -> Pinecone."""
import codecs
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

from app import config, extract, services
from app.memory import KeyedLocks, Store, now

logger = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = (".pdf", ".txt", ".md", ".docx")
_one_reader = threading.Lock()  # a 1 GB Droplet has room for one extract.MAX_READ_MEMORY, not two
_one_upload_per_document = KeyedLocks()  # two uploads of one file must not delete each other's chunks


def decode_text(data: bytes) -> str:
    # Windows PowerShell and Notepad's "Unicode" option save UTF-16 with a byte-order mark.
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", errors="replace")
    return data.decode("utf-8-sig", errors="replace")


def _read_in_child(extension: str, data: bytes) -> dict:
    """Run app.extract, so a crafted file cannot crash or freeze the app."""
    try:
        with _one_reader:
            child = subprocess.run(
                [sys.executable, "-m", "app.extract", extension],
                input=data,
                capture_output=True,
                cwd=config.BASE_DIR,
                # The reader handles untrusted files and needs no API key.
                env={name: value for name, value in os.environ.items() if not name.endswith("_API_KEY")},
                timeout=extract.MAX_READ_SECONDS,
            )
    except subprocess.TimeoutExpired:
        return {"error": "too big"}
    try:
        return json.loads(child.stdout)
    except ValueError:  # it ran out of memory or was stopped before it could answer
        logger.warning("Reading a file failed (exit %s): %s", child.returncode, child.stderr[-500:])
        return {"error": "too big"}


def extract_text(filename: str, data: bytes) -> str:
    extension = Path(filename).suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise ValueError("Unsupported file type. Use PDF, TXT, MD or DOCX.")
    if extension in (".txt", ".md"):
        text = decode_text(data)
        result = {"text": text} if len(text) <= extract.MAX_TEXT_CHARS else {"error": "too big"}
    else:
        result = _read_in_child(extension, data)
    if "text" in result:
        return result["text"]
    kind = extension[1:].upper()
    if result["error"] == "password":
        raise ValueError("This PDF needs a password to open. Upload a copy without the password.")
    if result["error"] == "too big":
        raise ValueError(f"This {kind} file is too big to read. Split it into smaller documents.")
    raise ValueError(f"Could not read this {kind} file. It may be damaged, password-protected or too big ({result['error']}).")


def clean_text(text: str) -> str:
    text = services.fix_unicode(text)  # some PDFs map letters to broken characters
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def split_text(text: str, size: int = config.CHUNK_SIZE, overlap: int = config.CHUNK_OVERLAP) -> list[str]:
    """Split into overlapping chunks, preferring paragraph, line, sentence or word breaks."""
    chunks = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            window = text[start:end]
            for separator in ("\n\n", "\n", ". ", " "):
                cut = window.rfind(separator, size // 2)
                if cut != -1:
                    end = start + cut + len(separator)
                    break
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(text):
            break
        next_start = max(end - overlap, start + 1)
        boundary = re.compile(r"\s").search(text, next_start, end)  # don't start mid-word
        start = boundary.end() if boundary else next_start
    return chunks


def ingest_document(filename: str, data: bytes, store: Store) -> dict:
    text = clean_text(extract_text(filename, data))
    if not text:
        raise ValueError("No readable text found (scanned or image-only files are not supported).")

    chunks = split_text(text)
    doc_id = hashlib.sha256(filename.lower().encode()).hexdigest()[:20]
    with _one_upload_per_document(doc_id):
        _store_chunks(filename, doc_id, chunks, len(data), store)
    return {"filename": filename, "chunks": len(chunks)}


def _store_chunks(filename: str, doc_id: str, chunks: list[str], size_bytes: int, store: Store) -> None:
    embeddings = services.embed_documents(filename, chunks)
    uploaded_at = now()
    records = [
        {
            "id": f"{doc_id}#{number:05d}",
            "values": embedding,
            "metadata": {
                "source": filename,
                "doc_id": doc_id,
                "chunk": number,
                "text": chunk,
                "uploaded_at": uploaded_at,
            },
        }
        for number, (chunk, embedding) in enumerate(zip(chunks, embeddings, strict=True))
    ]
    services.upsert_chunks(records)

    # Re-uploading a file replaces it: remove chunks the new version no longer has. Pinecone's own list also
    # covers uploads this database does not know about (another computer, or data/ was deleted).
    old = set(services.chunk_ids(doc_id))
    previous = store.get_document(doc_id)
    if previous:  # that list can lag a few seconds behind a very recent upload
        old.update(f"{doc_id}#{number:05d}" for number in range(previous["chunks"]))
    services.delete_chunks(sorted(old - {record["id"] for record in records}))

    store.save_document(doc_id, filename, size_bytes, len(chunks))
