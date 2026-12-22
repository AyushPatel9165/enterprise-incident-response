"""Ingestion pipeline: load document -> chunk (1,000 / 200) -> embed -> Pinecone."""
import hashlib
import re
from io import BytesIO
from pathlib import Path

from docx import Document as DocxDocument
from docx.table import Table
from pypdf import PdfReader

from app import config, services
from app.memory import Store, now

SUPPORTED_EXTENSIONS = (".pdf", ".txt", ".md", ".docx")


def extract_text(filename: str, data: bytes) -> str:
    extension = Path(filename).suffix.lower()
    if extension in (".txt", ".md"):
        return data.decode("utf-8-sig", errors="replace")
    if extension == ".pdf":
        return "\n\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(data)).pages)
    if extension == ".docx":
        lines = []
        for block in DocxDocument(BytesIO(data)).iter_inner_content():
            if isinstance(block, Table):
                lines.extend(" | ".join(cell.text.strip() for cell in row.cells) for row in block.rows)
            else:
                lines.append(block.text)
        return "\n".join(lines)
    raise ValueError("Unsupported file type. Use PDF, TXT, MD or DOCX.")


def clean_text(text: str) -> str:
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
    embeddings = services.embed_texts(chunks)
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

    # Re-uploading a file replaces it: remove chunks the new version no longer has.
    previous = store.get_document(doc_id)
    if previous and previous["chunks"] > len(chunks):
        services.delete_chunks([f"{doc_id}#{n:05d}" for n in range(len(chunks), previous["chunks"])])

    store.save_document(doc_id, filename, len(data), len(chunks))
    return {"filename": filename, "chunks": len(chunks)}
