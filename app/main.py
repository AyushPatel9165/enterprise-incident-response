"""FastAPI backend: the five APIs from the architecture, plus the web UI."""
import logging
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import config, ingestion, security, services
from app.graph import build_graph, investigate, thread_config
from app.memory import Store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("incident_response")

STATIC_DIR = config.BASE_DIR / "static"
store = Store(config.DATABASE_PATH)
graph = build_graph(store.checkpointer)

app = FastAPI(title="Enterprise Incident Response", version="1.0.0")
app.add_middleware(security.SecurityMiddleware)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(STATIC_DIR / "index.html")


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    thread_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")


def _error_text(error: Exception) -> str:
    return f"{type(error).__name__}: {str(error)[:300]}"


@app.post("/api/chat")
def chat(request: ChatRequest):
    message = request.message.strip()
    if not message:
        raise HTTPException(422, "Message is empty.")
    thread_id = request.thread_id or uuid.uuid4().hex
    started = time.perf_counter()
    try:
        reply = investigate(graph, message, thread_id)
    except services.MissingKeyError as error:
        store.log("chat_failed", thread_id, message, details={"error": str(error)})
        raise HTTPException(503, str(error))
    except services.GeminiLimitError as error:
        store.log("chat_failed", thread_id, message, details={"error": str(error)})
        raise HTTPException(429, str(error))
    except Exception as error:
        logger.exception("Investigation failed")
        store.log("chat_failed", thread_id, message, details={"error": _error_text(error)})
        raise HTTPException(502, f"Investigation failed. {_error_text(error)}")

    details = reply.additional_kwargs
    store.touch_conversation(thread_id, message)
    store.log(
        "chat_query",
        thread_id,
        message,
        sources=[{"title": s["title"], "type": s["type"], "url": s["url"]} for s in details["sources"]],
        details={
            "evidence_source": details["evidence_source"],
            **details["checks"],
            "search_queries": details["search_queries"],
            "actions": details["steps"],
            "model": config.GEMINI_MODEL,
            "duration_ms": round((time.perf_counter() - started) * 1000),
        },
    )
    return {"thread_id": thread_id, "answer": reply.content, **details}


@app.post("/api/upload")
def upload(files: list[UploadFile] = File(...)):
    if len(files) > security.MAX_FILES_PER_UPLOAD:
        raise HTTPException(413, f"Upload at most {security.MAX_FILES_PER_UPLOAD} files at a time.")
    limit = config.MAX_UPLOAD_MB * 1024 * 1024
    results = []
    for file in files:
        name = Path(file.filename or "").name
        try:
            if Path(name).suffix.lower() not in ingestion.SUPPORTED_EXTENSIONS:
                raise ValueError("Unsupported file type. Use PDF, TXT, MD or DOCX.")
            data = file.file.read(limit + 1)
            if len(data) > limit:
                raise ValueError(f"File is larger than {config.MAX_UPLOAD_MB} MB.")
            info = ingestion.ingest_document(name, data, store)
            store.log("document_upload", sources=[{"title": name}], details={"chunks": info["chunks"]})
            results.append({"filename": name, "status": "ingested", "chunks": info["chunks"]})
        except services.MissingKeyError as error:
            store.log("upload_failed", sources=[{"title": name}], details={"error": str(error)})
            raise HTTPException(503, str(error))
        except Exception as error:
            logger.warning("Upload of %s failed: %s", name, error)
            store.log("upload_failed", sources=[{"title": name}], details={"error": _error_text(error)})
            readable = isinstance(error, (ValueError, services.GeminiLimitError))
            message = str(error) if readable else _error_text(error)
            results.append({"filename": name, "status": "failed", "error": message})
    return {"results": results}


@app.get("/api/documents")
def documents():
    return {
        "documents": store.list_documents(),
        "max_upload_mb": config.MAX_UPLOAD_MB,
        "missing_keys": config.missing_keys(),
    }


@app.get("/api/history")
def history(thread_id: str | None = None):
    """All conversations, or one conversation's messages with ?thread_id=..."""
    if thread_id is None:
        return {"conversations": store.list_conversations()}
    if not store.has_conversation(thread_id):
        raise HTTPException(404, "Conversation not found.")
    state = graph.get_state(thread_config(thread_id))
    messages = []
    for message in state.values.get("messages", []):
        item = {"role": "user" if message.type == "human" else "assistant", "content": message.content}
        if message.type == "ai":
            item.update(message.additional_kwargs)
        messages.append(item)
    return {"thread_id": thread_id, "messages": messages}


@app.get("/api/audit")
def audit(limit: int = Query(100, ge=1, le=1000)):
    return {"logs": store.audit_logs(limit)}
