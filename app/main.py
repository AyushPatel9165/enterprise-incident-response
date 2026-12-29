"""FastAPI backend for Enterprise Incident Response — Complete Platform (all 15 screens)."""
import csv
import hmac
import io
import logging
import time
import unicodedata
import uuid
from pathlib import Path
from typing import Literal
from urllib.parse import quote

import anyio
from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import auth, config, ingestion, monitoring, security, services
from app.graph import build_graph, investigate, thread_config
from app.memory import AUDIT_RETENTION_DAYS, KeyedLocks, Store


class _HideKeys(logging.Formatter):
    """Log lines and tracebacks can carry a service's error message: keep the keys out of them."""

    def format(self, record: logging.LogRecord) -> str:
        return config.redact(super().format(record))


_log_handler = logging.StreamHandler()
_log_handler.setFormatter(_HideKeys("%(asctime)s %(levelname)s %(name)s: %(message)s"))
logging.basicConfig(level=logging.INFO, handlers=[_log_handler])
logger = logging.getLogger("incident_response")

STATIC_DIR = config.BASE_DIR / "static"
store = Store(config.DATABASE_PATH)
graph = build_graph(store.checkpointer)

SLOW_REQUESTS = anyio.CapacityLimiter(16)
one_question_at_a_time = KeyedLocks()

app = FastAPI(title="Enterprise Incident Response", version="2.0.0")
app.add_middleware(security.SecurityMiddleware)


@app.middleware("http")
async def observe_requests(request: Request, call_next):
    started = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    except Exception as exc:
        logger.exception("Unhandled request error")
        safe_path = request.scope.get("route").path if request.scope.get("route") else "unmatched"
        monitoring.send_sentry_event(exc, context={"method": request.method, "path": safe_path})
        monitoring.send_alert(
            "Unhandled HTTP 500",
            f"{request.method} {safe_path}: {type(exc).__name__}",
            level="critical",
            dedupe_key=f"http500:{request.method}:{safe_path}",
        )
        headers = dict(security.SECURITY_HEADERS)
        if request.url.path.startswith("/api/") or request.url.path == "/metrics":
            headers["Cache-Control"] = "no-store"
        return JSONResponse({"detail": "Internal server error."}, status_code=500, headers=headers)
    finally:
        duration_s = time.perf_counter() - started
        route = request.scope.get("route")
        route_path = route.path if route is not None else "unmatched"
        monitoring.metrics.record_http(request.method, route_path, status, duration_s)


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

_last_verified: dict[str, dict] = {}


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, error: RequestValidationError):
    detail = [{key: item[key] for key in ("type", "loc", "msg") if key in item} for item in error.errors()]
    return JSONResponse({"detail": detail}, status_code=422)


def _error_text(error: Exception) -> str:
    return f"{type(error).__name__}: {config.redact(str(error))[:300]}"


def _current_user_optional(request: Request) -> dict | None:
    raw = request.cookies.get(auth.SESSION_COOKIE)
    if not raw:
        return None
    token_hash = auth.hash_token(raw)
    user = store.get_session_user(token_hash)
    if not user:
        return None
    if auth.is_expired(user["expires_at"]):
        store.delete_session(token_hash)
        return None
    return {k: user[k] for k in ("id", "name", "email", "role", "created_at")}


def require_user(request: Request) -> dict:
    user = _current_user_optional(request)
    if not user:
        raise HTTPException(401, "Sign in required.")
    return user


def require_admin(user: dict = Depends(require_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(403, "Admin role required.")
    return user


def _set_session(response: Response, request: Request, user_id: str) -> None:
    raw, token_hash = auth.new_token()
    expires = auth.future_iso(days=auth.SESSION_TTL_DAYS)
    store.create_session(token_hash, user_id, expires)
    response.set_cookie(
        key=auth.SESSION_COOKIE,
        value=raw,
        httponly=True,
        samesite="lax",
        secure=auth.is_https(request),
        max_age=auth.SESSION_TTL_DAYS * 86400,
        path="/",
    )


def _public_page(filename: str):
    return FileResponse(STATIC_DIR / filename)


def _protected_page(request: Request, filename: str):
    if not _current_user_optional(request):
        return RedirectResponse(f"/login?next={quote(request.url.path, safe='/')}", status_code=302)
    return FileResponse(STATIC_DIR / filename)


# --- Public & workspace HTML routes (all 15 screens) ------------------------

@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
def page_landing():
    return _public_page("index.html")


@app.get("/login", include_in_schema=False)
def page_login():
    return _public_page("login.html")


@app.get("/register", include_in_schema=False)
def page_register():
    return _public_page("register.html")


@app.get("/forgot-password", include_in_schema=False)
def page_forgot_password():
    return _public_page("forgot-password.html")


@app.get("/reset-password", include_in_schema=False)
def page_reset_password():
    return _public_page("reset-password.html")


@app.get("/overview", include_in_schema=False)
def page_overview(request: Request):
    return _protected_page(request, "overview.html")


@app.get("/command-center", include_in_schema=False)
def page_command_center(request: Request):
    return _protected_page(request, "command-center.html")


@app.get("/copilot", include_in_schema=False)
def page_copilot(request: Request):
    return _protected_page(request, "copilot.html")


@app.get("/documents", include_in_schema=False)
def page_documents(request: Request):
    return _protected_page(request, "documents.html")


@app.get("/knowledge-base", include_in_schema=False)
def page_knowledge_base(request: Request):
    return _protected_page(request, "knowledge-base.html")


@app.get("/evidence", include_in_schema=False)
def page_evidence(request: Request):
    return _protected_page(request, "evidence.html")


@app.get("/workflow", include_in_schema=False)
def page_workflow(request: Request):
    return _protected_page(request, "workflow.html")


@app.get("/audit", include_in_schema=False)
def page_audit(request: Request):
    return _protected_page(request, "audit.html")


@app.get("/integrations", include_in_schema=False)
def page_integrations(request: Request):
    return _protected_page(request, "integrations.html")


@app.get("/settings", include_in_schema=False)
def page_settings(request: Request):
    return _protected_page(request, "settings.html")


# --- Public health & Auth APIs ----------------------------------------------

@app.api_route("/api/health", methods=["GET", "HEAD"])
def health():
    return {"status": "ok", "model": config.GEMINI_MODEL, "embedding_model": config.EMBEDDING_MODEL}


@app.get("/metrics")
def prometheus_metrics(request: Request):
    auth_header = request.headers.get("authorization", "")
    if config.METRICS_TOKEN and auth_header.startswith("Bearer "):
        supplied = auth_header[7:].strip()
        if hmac.compare_digest(supplied, config.METRICS_TOKEN):
            return Response(
                content=monitoring.metrics.render_prometheus(),
                media_type="text/plain; version=0.0.4; charset=utf-8",
                headers={"Cache-Control": "no-store"},
            )
        raise HTTPException(401, "Invalid metrics token.")
    user = require_user(request)
    if user["role"] != "admin":
        raise HTTPException(403, "Admin role required.")
    return Response(
        content=monitoring.metrics.render_prometheus(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/monitoring/status")
def monitoring_status(user: dict = Depends(require_admin)):
    return monitoring.status_snapshot(config.BACKUP_DIR)


class RegisterRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)
    requested_role: Literal["analyst", "admin"] = "analyst"


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)


class ForgotPasswordRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=10, max_length=256)
    password: str = Field(min_length=1, max_length=256)


@app.get("/api/auth/me")
def auth_me(request: Request):
    user = _current_user_optional(request)
    return {"authenticated": user is not None, "user": user, "has_users": store.count_users() > 0}


def _check_rate_limit(key: str, max_calls: int, window_seconds: int) -> None:
    retry_after = security.auth_limiter.check(key, max_calls, window_seconds)
    if retry_after:
        raise HTTPException(
            429,
            "Too many attempts. Please wait and try again.",
            headers={"Retry-After": str(retry_after)},
        )


@app.post("/api/auth/register")
def auth_register(body: RegisterRequest, request: Request, response: Response):
    _check_rate_limit(f"register:{security.client_ip(request)}", 10, 900)
    email = auth.normalize_email(body.email)
    name = " ".join(body.name.split())
    if not name:
        raise HTTPException(422, "Full name is required.")
    if not auth.valid_email(email):
        raise HTTPException(422, "Enter a valid email address.")
    issues = auth.password_issues(body.password)
    if issues:
        raise HTTPException(422, f"Password must include: {', '.join(issues)}.")
    if store.get_user_by_email(email):
        raise HTTPException(409, "An account with that email already exists.")

    is_first = store.count_users() == 0
    role = "admin" if is_first else "analyst"
    note = ""
    if not is_first and body.requested_role == "admin":
        note = "Account created as Analyst. An admin can promote it via python -m app.manage set-role."

    user = store.create_user(name, email, auth.hash_password(body.password), role)
    _set_session(response, request, user["id"])
    monitoring.metrics.record_auth("register")
    store.log("user_register", details={"role": role, "first_user": is_first}, user_email=email, status="success")
    return {"user": user, "note": note}


@app.post("/api/auth/login")
def auth_login(body: LoginRequest, request: Request, response: Response):
    ip = security.client_ip(request)
    email = auth.normalize_email(body.email)
    _check_rate_limit(f"login-ip:{ip}", 20, 300)
    _check_rate_limit(f"login:{ip}:{email}", 10, 300)
    user = store.get_user_by_email(email)
    if not user or not auth.verify_password(body.password, user["password_hash"]):
        monitoring.metrics.record_auth("login_failed")
        store.log("login_failed", user_email=email if auth.valid_email(email) else None, status="failed")
        raise HTTPException(401, "Invalid email or password.")
    _set_session(response, request, user["id"])
    safe_user = {k: user[k] for k in ("id", "name", "email", "role", "created_at")}
    monitoring.metrics.record_auth("login_ok")
    store.log("user_login", user_email=email, status="success")
    return {"user": safe_user}


@app.post("/api/auth/logout")
def auth_logout(request: Request, response: Response):
    raw = request.cookies.get(auth.SESSION_COOKIE)
    user = _current_user_optional(request)
    if raw:
        store.delete_session(auth.hash_token(raw))
    response.delete_cookie(key=auth.SESSION_COOKIE, path="/")
    if user:
        monitoring.metrics.record_auth("logout")
        store.log("user_logout", user_email=user["email"], status="success")
    return {"ok": True}


@app.post("/api/auth/forgot-password")
def auth_forgot_password(body: ForgotPasswordRequest, request: Request):
    ip = security.client_ip(request)
    email = auth.normalize_email(body.email)
    _check_rate_limit(f"forgot-ip:{ip}", 10, 900)
    _check_rate_limit(f"forgot-email:{email}", 5, 900)
    user = store.get_user_by_email(email) if auth.valid_email(email) else None
    if user:
        _, token_hash = auth.new_token()
        store.create_password_reset(token_hash, user["id"], auth.future_iso(minutes=auth.RESET_TTL_MINUTES))
        store.log("password_reset_requested", user_email=email, status="success")
    return {
        "ok": True,
        "message": (
            "If an account exists for that email, a reset request was recorded. "
            "SMTP email delivery is not configured on this server; an administrator can generate a "
            "one-time reset link locally using: python -m app.manage reset-link <email>"
        ),
    }


@app.post("/api/auth/reset-password")
def auth_reset_password(body: ResetPasswordRequest, request: Request):
    _check_rate_limit(f"reset-ip:{security.client_ip(request)}", 10, 900)
    issues = auth.password_issues(body.password)
    if issues:
        raise HTTPException(422, f"Password must include: {', '.join(issues)}.")
    token_hash = auth.hash_token(body.token.strip())
    record = store.get_password_reset(token_hash)
    if not record or record.get("used_at") or auth.is_expired(record["expires_at"]):
        raise HTTPException(400, "Reset token is invalid or expired.")
    store.update_user_password(record["user_id"], auth.hash_password(body.password))
    store.mark_password_reset_used(token_hash)
    store.delete_user_sessions(record["user_id"])
    user = store.get_user_by_id(record["user_id"])
    monitoring.metrics.record_auth("reset_ok")
    store.log("password_reset_completed", user_email=user["email"] if user else None, status="success")
    return {"ok": True, "message": "Password updated. Sign in with your new password."}


# --- Core RAG & Platform APIs (session required) ----------------------------

class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    thread_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    incident_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")


@app.post("/api/chat")
async def chat(request: ChatRequest, user: dict = Depends(require_user)):
    return await anyio.to_thread.run_sync(_investigate, request, user, limiter=SLOW_REQUESTS)


def _investigate(request: ChatRequest, user: dict) -> dict:
    message = request.message.strip()
    if not message:
        raise HTTPException(422, "Message is empty.")
    thread_id = request.thread_id or uuid.uuid4().hex
    started = time.perf_counter()
    try:
        with one_question_at_a_time(thread_id):
            reply = investigate(graph, message, thread_id)
    except services.MissingKeyError as error:
        store.log("chat_failed", thread_id, message, details={"error": str(error)}, user_email=user["email"], status="failed")
        raise HTTPException(503, str(error))
    except services.GeminiLimitError as error:
        store.log("chat_failed", thread_id, message, details={"error": str(error)}, user_email=user["email"], status="failed")
        raise HTTPException(429, str(error))
    except Exception as error:
        logger.exception("Investigation failed")
        monitoring.metrics.record_chat("error", round((time.perf_counter() - started) * 1000))
        monitoring.send_sentry_event(error, context={"route": "/api/chat", "thread_id": thread_id})
        monitoring.send_alert(
            "Chat investigation failed",
            _error_text(error),
            level="error",
            dedupe_key="chat_failed",
        )
        store.log("chat_failed", thread_id, message, details={"error": _error_text(error)}, user_email=user["email"], status="failed")
        raise HTTPException(502, f"Investigation failed. {_error_text(error)}")

    duration_ms = round((time.perf_counter() - started) * 1000)
    details = reply.additional_kwargs
    monitoring.metrics.record_chat(details["evidence_source"], duration_ms)
    store.touch_conversation(thread_id, message, user["id"])
    if request.incident_id and store.get_incident(request.incident_id):
        store.update_incident(request.incident_id, thread_id=thread_id)
    store.record_workflow_run(
        thread_id=thread_id,
        user_id=user["id"],
        question=message,
        evidence_source=details["evidence_source"],
        checks=details["checks"],
        duration_ms=duration_ms,
        steps=details["steps"],
        sources=details["sources"],
    )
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
            "duration_ms": duration_ms,
        },
        user_email=user["email"],
        status="success",
    )
    return {"thread_id": thread_id, "answer": reply.content, "duration_ms": duration_ms, **details}


def _file_name(sent: str) -> str:
    name = Path(services.fix_unicode(sent).replace("\\", "/")).name
    return "".join(character for character in name if unicodedata.category(character) != "Cc")


@app.post("/api/upload")
async def upload(files: list[UploadFile] = File(...), user: dict = Depends(require_user)):
    return await anyio.to_thread.run_sync(_ingest, files, user, limiter=SLOW_REQUESTS)


def _ingest(files: list[UploadFile], user: dict) -> dict:
    if len(files) > security.MAX_FILES_PER_UPLOAD:
        raise HTTPException(413, f"Upload at most {security.MAX_FILES_PER_UPLOAD} files at a time.")
    limit = config.MAX_UPLOAD_MB * 1024 * 1024
    results = []
    for file in files:
        name = _file_name(file.filename or "")
        try:
            if Path(name).suffix.lower() not in ingestion.SUPPORTED_EXTENSIONS:
                raise ValueError("Unsupported file type. Use PDF, TXT, MD or DOCX.")
            data = file.file.read(limit + 1)
            if len(data) > limit:
                raise ValueError(f"File is larger than {config.MAX_UPLOAD_MB} MB.")
            info = ingestion.ingest_document(name, data, store)
            monitoring.metrics.record_upload("ingested")
            store.log(
                "document_upload",
                sources=[{"title": name}],
                details={"chunks": info["chunks"]},
                user_email=user["email"],
                status="success",
            )
            results.append({"filename": name, "status": "ingested", "chunks": info["chunks"]})
        except services.MissingKeyError as error:
            monitoring.metrics.record_upload("failed")
            store.log("upload_failed", sources=[{"title": name}], details={"error": str(error)}, user_email=user["email"], status="failed")
            raise HTTPException(503, str(error))
        except Exception as error:
            monitoring.metrics.record_upload("failed")
            logger.warning("Upload of %s failed: %s", name, error)
            store.log("upload_failed", sources=[{"title": name}], details={"error": _error_text(error)}, user_email=user["email"], status="failed")
            readable = isinstance(error, (ValueError, services.GeminiLimitError))
            message = config.redact(str(error)) if readable else _error_text(error)
            results.append({"filename": name, "status": "failed", "error": message})
    return {"results": results}


@app.get("/api/documents")
def documents(user: dict = Depends(require_user)):
    return {
        "documents": store.list_documents(),
        "namespace": config.PINECONE_NAMESPACE,
        "embedding_model": config.EMBEDDING_MODEL,
        "max_upload_mb": config.MAX_UPLOAD_MB,
        "missing_keys": config.missing_keys(),
    }


@app.delete("/api/documents/{doc_id}")
async def delete_document(doc_id: str, user: dict = Depends(require_admin)):
    def _delete():
        doc = store.get_document(doc_id)
        if not doc:
            raise HTTPException(404, "Document not found.")
        try:
            ids = services.chunk_ids(doc_id)
            if ids:
                services.delete_chunks(ids)
        except services.MissingKeyError as error:
            raise HTTPException(503, str(error))
        except Exception as error:
            store.log(
                "document_delete_failed",
                sources=[{"title": doc["filename"]}],
                details={"doc_id": doc_id, "error": _error_text(error)},
                user_email=user["email"],
                status="failed",
            )
            raise HTTPException(502, f"Could not remove document vectors. {_error_text(error)}")
        store.delete_document(doc_id)
        store.log(
            "document_deleted",
            sources=[{"title": doc["filename"]}],
            details={"doc_id": doc_id, "chunks_removed": len(ids)},
            user_email=user["email"],
            status="success",
        )
        return {"ok": True, "doc_id": doc_id, "filename": doc["filename"], "chunks_removed": len(ids)}

    return await anyio.to_thread.run_sync(_delete, limiter=SLOW_REQUESTS)


@app.get("/api/history")
def history(thread_id: str | None = None, user: dict = Depends(require_user)):
    is_admin = user["role"] == "admin"
    if thread_id is None:
        return {"conversations": store.list_conversations(user_id=user["id"], is_admin=is_admin)}
    convo = store.get_conversation(thread_id)
    if not convo:
        raise HTTPException(404, "Conversation not found.")
    if not is_admin and convo.get("user_id") not in (None, user["id"]):
        raise HTTPException(403, "Not allowed to view this conversation.")
    state = graph.get_state(thread_config(thread_id))
    messages = []
    for message in state.values.get("messages", []):
        item = {"role": "user" if message.type == "human" else "assistant", "content": message.content}
        if message.type == "ai":
            item.update(message.additional_kwargs)
        messages.append(item)
    return {"thread_id": thread_id, "messages": messages}


def _csv_cell(value) -> str:
    text = config.redact(str(value if value is not None else ""))
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


@app.get("/api/audit")
def audit(
    limit: int = Query(100, ge=1, le=1000),
    action: str | None = Query(default=None, max_length=64),
    status: Literal["all", "success", "failed"] = "all",
    search: str | None = Query(default=None, max_length=200),
    user: dict = Depends(require_user),
):
    logs = store.audit_logs(
        limit,
        user_email=user["email"],
        is_admin=user["role"] == "admin",
        action=action,
        status=status,
        search=search,
    )
    return {"logs": logs, "retention_days": AUDIT_RETENTION_DAYS}


@app.get("/api/audit/export")
def audit_export(
    format: Literal["csv", "json"] = "csv",
    limit: int = Query(500, ge=1, le=1000),
    action: str | None = Query(default=None, max_length=64),
    status: Literal["all", "success", "failed"] = "all",
    search: str | None = Query(default=None, max_length=200),
    user: dict = Depends(require_user),
):
    logs = store.audit_logs(
        limit,
        user_email=user["email"],
        is_admin=user["role"] == "admin",
        action=action,
        status=status,
        search=search,
    )
    if format == "json":
        return JSONResponse(
            {"logs": logs, "count": len(logs)},
            headers={"Content-Disposition": 'attachment; filename="audit-logs.json"'},
        )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["timestamp", "action", "user_email", "thread_id", "query", "status", "details"])
    for row in logs:
        writer.writerow([
            _csv_cell(row.get("timestamp")),
            _csv_cell(row.get("action")),
            _csv_cell(row.get("user_email")),
            _csv_cell(row.get("thread_id")),
            _csv_cell(row.get("query")),
            _csv_cell(row.get("status")),
            _csv_cell(row.get("details")),
        ])
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="audit-logs.csv"'},
    )


# --- Overview, Incidents, Knowledge Base, Evidence, Workflow, Integrations, Settings ---

def _integrations_summary() -> list[dict]:
    missing = set(config.missing_keys())
    return [
        {
            "id": "gemini",
            "name": "Google Gemini",
            "description": f"{config.GEMINI_MODEL} & {config.EMBEDDING_MODEL} (3,072d) · Env: GEMINI_API_KEY",
            "configured": "GEMINI_API_KEY" not in missing,
            "verified": _last_verified.get("gemini"),
        },
        {
            "id": "pinecone",
            "name": "Pinecone Vector DB",
            "description": f"Index: {config.PINECONE_INDEX} · Namespace: {config.PINECONE_NAMESPACE} · Env: PINECONE_API_KEY",
            "configured": "PINECONE_API_KEY" not in missing,
            "verified": _last_verified.get("pinecone"),
        },
        {
            "id": "tavily",
            "name": "Tavily Web Search",
            "description": "External threat intelligence fallback · Env: TAVILY_API_KEY",
            "configured": "TAVILY_API_KEY" not in missing,
            "verified": _last_verified.get("tavily"),
        },
        {
            "id": "langgraph",
            "name": "LangGraph Self-RAG",
            "description": "Stateful Self-RAG orchestrator with IsSUP & IsUSE verification",
            "configured": True,
            "verified": {"ok": True, "detail": "Workflow graph compiled", "checked_at": None},
        },
        {
            "id": "fastapi",
            "name": "FastAPI Backend",
            "description": "REST API server · /api/health",
            "configured": True,
            "verified": {"ok": True, "detail": "Running", "checked_at": None},
        },
        {
            "id": "sqlite",
            "name": "SQLite & Docker",
            "description": f"Persistent checkpoints, incidents & audit logs (WAL mode, {AUDIT_RETENTION_DAYS}d retention)",
            "configured": True,
            "verified": {"ok": True, "detail": "Connected", "checked_at": None},
        },
    ]


@app.get("/api/overview")
def overview(user: dict = Depends(require_user)):
    incidents = store.list_incidents(limit=500)
    docs = store.list_documents()
    runs = store.list_workflow_runs(limit=20, user_id=user["id"], is_admin=user["role"] == "admin")
    active = sum(1 for item in incidents if item["status"] != "Resolved")
    resolved = sum(1 for item in incidents if item["status"] == "Resolved")
    return {
        "total_incidents": len(incidents),
        "active_incidents": active,
        "resolved_incidents": resolved,
        "indexed_documents": len(docs),
        "total_chunks": sum(doc["chunks"] for doc in docs),
        "recent_incidents": incidents[:6],
        "recent_runs": len(runs),
        "missing_keys": config.missing_keys(),
        "integrations": _integrations_summary(),
    }


class IncidentCreateRequest(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    severity: Literal["Critical", "High", "Medium", "Low"] = "High"
    description: str = Field(default="", max_length=4000)


class IncidentUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=200)
    severity: Literal["Critical", "High", "Medium", "Low"] | None = None
    status: Literal["Triage", "Investigating", "Contained", "Resolved"] | None = None
    description: str | None = Field(default=None, max_length=4000)
    thread_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")


@app.get("/api/incidents")
def list_incidents(severity: str | None = None, search: str | None = None, user: dict = Depends(require_user)):
    items = store.list_incidents(severity=severity, search=search)
    return {"incidents": items}


@app.post("/api/incidents")
def create_incident(body: IncidentCreateRequest, user: dict = Depends(require_user)):
    incident = store.create_incident(
        title=body.title.strip(),
        severity=body.severity,
        description=body.description.strip(),
        owner_name=user["name"],
        owner_id=user["id"],
    )
    store.log("incident_created", query=incident["title"], details={"incident_id": incident["id"], "severity": incident["severity"]}, user_email=user["email"])
    return {"incident": incident}


@app.get("/api/incidents/{incident_id}")
def get_incident(incident_id: str, user: dict = Depends(require_user)):
    incident = store.get_incident(incident_id)
    if not incident:
        raise HTTPException(404, "Incident not found.")
    runs = (
        store.list_workflow_runs(
            limit=10,
            thread_id=incident["thread_id"],
            user_id=user["id"],
            is_admin=user["role"] == "admin",
        )
        if incident.get("thread_id")
        else []
    )
    return {"incident": incident, "runs": runs}


@app.patch("/api/incidents/{incident_id}")
def update_incident(incident_id: str, body: IncidentUpdateRequest, user: dict = Depends(require_user)):
    existing = store.get_incident(incident_id)
    if not existing:
        raise HTTPException(404, "Incident not found.")
    if user["role"] != "admin" and existing.get("owner_id") not in (None, user["id"]):
        raise HTTPException(403, "Only the incident owner or an admin can update this incident.")
    updated = store.update_incident(
        incident_id,
        title=body.title.strip() if body.title else None,
        severity=body.severity,
        status=body.status,
        description=body.description.strip() if body.description is not None else None,
        thread_id=body.thread_id,
    )
    store.log("incident_updated", thread_id=updated.get("thread_id"), details={"incident_id": incident_id, "status": updated["status"]}, user_email=user["email"])
    return {"incident": updated}


@app.delete("/api/incidents/{incident_id}")
def delete_incident(incident_id: str, user: dict = Depends(require_user)):
    existing = store.get_incident(incident_id)
    if not existing:
        raise HTTPException(404, "Incident not found.")
    if user["role"] != "admin" and existing.get("owner_id") not in (None, user["id"]):
        raise HTTPException(403, "Only the incident owner or an admin can delete this incident.")
    store.delete_incident(incident_id)
    store.log("incident_deleted", query=existing["title"], details={"incident_id": incident_id}, user_email=user["email"])
    return {"ok": True, "id": incident_id}


class KBSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)


@app.post("/api/kb/search")
async def kb_search(body: KBSearchRequest, user: dict = Depends(require_user)):
    def _search():
        try:
            hits = services.search_runbooks(body.query.strip())
        except services.MissingKeyError as error:
            raise HTTPException(503, str(error))
        except services.GeminiLimitError as error:
            raise HTTPException(429, str(error))
        except Exception as error:
            raise HTTPException(502, f"Knowledge base search failed. {_error_text(error)}")
        store.log("kb_search", query=body.query.strip(), details={"results": len(hits)}, user_email=user["email"])
        return {
            "query": body.query.strip(),
            "namespace": config.PINECONE_NAMESPACE,
            "model": config.EMBEDDING_MODEL,
            "top_k": config.TOP_K,
            "results": hits,
        }

    return await anyio.to_thread.run_sync(_search, limiter=SLOW_REQUESTS)


@app.get("/api/evidence")
def evidence_explorer(filter: Literal["all", "runbooks", "web"] = "all", user: dict = Depends(require_user)):
    runs = store.list_workflow_runs(limit=100, user_id=user["id"], is_admin=user["role"] == "admin")
    items = []
    for run in runs:
        for source in run["sources"]:
            kind = source.get("type", "runbook")
            if filter == "runbooks" and kind != "runbook":
                continue
            if filter == "web" and kind != "web":
                continue
            items.append({
                "thread_id": run["thread_id"],
                "question": run["question"],
                "created_at": run["created_at"],
                "type": kind,
                "title": source.get("title", ""),
                "url": source.get("url"),
                "chunk": source.get("chunk"),
                "score": source.get("score", 0),
                "snippet": source.get("snippet", ""),
                "supported": run["supported"],
                "useful": run["useful"],
            })
    return {"items": items, "total": len(items)}


@app.get("/api/workflow/runs")
def workflow_runs(limit: int = Query(30, ge=1, le=200), user: dict = Depends(require_user)):
    return {
        "runs": store.list_workflow_runs(limit=limit, user_id=user["id"], is_admin=user["role"] == "admin"),
        "model": config.GEMINI_MODEL,
    }


@app.get("/api/workflow/runs/{thread_id}")
def workflow_run_detail(thread_id: str, user: dict = Depends(require_user)):
    is_admin = user["role"] == "admin"
    if not is_admin:
        convo = store.get_conversation(thread_id)
        if convo and convo.get("user_id") not in (None, user["id"]):
            raise HTTPException(403, "Not allowed to view this workflow run.")
        existing = store.list_workflow_runs(limit=1, thread_id=thread_id, is_admin=True)
        if existing and existing[0].get("user_id") not in (None, user["id"]):
            raise HTTPException(403, "Not allowed to view this workflow run.")
    runs = store.list_workflow_runs(limit=20, thread_id=thread_id, user_id=user["id"], is_admin=is_admin)
    if not runs:
        raise HTTPException(404, "No workflow runs found for this thread.")
    return {"thread_id": thread_id, "runs": runs, "model": config.GEMINI_MODEL}


@app.get("/api/integrations")
def integrations(user: dict = Depends(require_user)):
    return {"integrations": _integrations_summary()}


@app.post("/api/integrations/verify")
async def verify_integrations(user: dict = Depends(require_admin)):
    def _verify():
        from app import check_keys
        checked_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        checks = {
            "gemini": (config.GEMINI_API_KEY, check_keys.check_gemini),
            "pinecone": (config.PINECONE_API_KEY, check_keys.check_pinecone),
            "tavily": (config.TAVILY_API_KEY, check_keys.check_tavily),
        }
        for name, (key, fn) in checks.items():
            if not key:
                _last_verified[name] = {"ok": False, "detail": "API key not set in environment", "checked_at": checked_at}
                continue
            try:
                _last_verified[name] = {"ok": True, "detail": fn(), "checked_at": checked_at}
            except Exception as error:
                _last_verified[name] = {"ok": False, "detail": _error_text(error), "checked_at": checked_at}
        store.log("integrations_verified", details={k: v["ok"] for k, v in _last_verified.items()}, user_email=user["email"])
        return {"integrations": _integrations_summary()}

    return await anyio.to_thread.run_sync(_verify, limiter=SLOW_REQUESTS)


class SettingsUpdateRequest(BaseModel):
    show_verification_badges: bool


@app.get("/api/settings")
def get_settings(user: dict = Depends(require_user)):
    return {
        "user": user,
        "settings": store.get_user_settings(user["id"]),
        "policy": {
            "audit_retention_days": AUDIT_RETENTION_DAYS,
            "model": config.GEMINI_MODEL,
            "embedding_model": config.EMBEDDING_MODEL,
            "pinecone_namespace": config.PINECONE_NAMESPACE,
            "env_keys_configured": {
                "GEMINI_API_KEY": bool(config.GEMINI_API_KEY),
                "PINECONE_API_KEY": bool(config.PINECONE_API_KEY),
                "TAVILY_API_KEY": bool(config.TAVILY_API_KEY),
            },
        },
    }


@app.patch("/api/settings")
def update_settings(body: SettingsUpdateRequest, user: dict = Depends(require_user)):
    updated = store.save_user_settings(user["id"], body.show_verification_badges)
    store.log("settings_updated", details={"show_verification_badges": updated["show_verification_badges"]}, user_email=user["email"])
    return {"settings": updated}


# --- Admin User Management APIs ---------------------------------------------

class UserRoleUpdateRequest(BaseModel):
    role: Literal["admin", "analyst"]


@app.get("/api/users")
def list_users(user: dict = Depends(require_admin)):
    return {"users": store.list_users()}


@app.patch("/api/users/{user_id}/role")
def update_user_role(user_id: str, body: UserRoleUpdateRequest, admin: dict = Depends(require_admin)):
    target = store.get_user_by_id(user_id)
    if not target:
        raise HTTPException(404, "User not found.")
    if target["role"] == "admin" and body.role != "admin" and store.count_admins() <= 1:
        raise HTTPException(400, "Cannot demote the last remaining admin account.")
    store.set_user_role(user_id, body.role)
    store.log(
        "user_role_updated",
        details={"target_email": target["email"], "role": body.role},
        user_email=admin["email"],
        status="success",
    )
    return {"user": store.get_user_by_id(user_id)}


@app.post("/api/users/{user_id}/reset-link")
def create_user_reset_link(user_id: str, admin: dict = Depends(require_admin)):
    target = store.get_user_by_id(user_id)
    if not target:
        raise HTTPException(404, "User not found.")
    raw, token_hash = auth.new_token()
    expires_at = auth.future_iso(minutes=auth.RESET_TTL_MINUTES)
    store.create_password_reset(token_hash, user_id, expires_at)
    store.log(
        "password_reset_link_created",
        details={"target_email": target["email"], "ttl_minutes": auth.RESET_TTL_MINUTES},
        user_email=admin["email"],
        status="success",
    )
    return {
        "email": target["email"],
        "reset_path": f"/reset-password?token={raw}",
        "expires_at": expires_at,
        "ttl_minutes": auth.RESET_TTL_MINUTES,
    }
