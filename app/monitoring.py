"""Zero-dependency Prometheus metrics, optional Sentry error reporting, and webhook alerting."""
from collections import defaultdict
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import threading
import time
import traceback
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
import uuid

from app import config

logger = logging.getLogger("incident_response.monitoring")

DURATION_BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0, 60.0)


def _escape_label(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


class MetricsRegistry:
    """Thread-safe in-memory metrics registry exporting Prometheus text format."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.started_at = time.time()
        self._http_requests: dict[tuple[str, str, str], int] = defaultdict(int)
        self._http_errors: dict[str, int] = defaultdict(int)
        self._http_dur_sum = 0.0
        self._http_dur_count = 0
        self._http_dur_buckets: list[int] = [0] * len(DURATION_BUCKETS)
        self._chat_total: dict[str, int] = defaultdict(int)
        self._chat_dur_sum = 0.0
        self._chat_dur_count = 0
        self._uploads_total: dict[str, int] = defaultdict(int)
        self._auth_events: dict[str, int] = defaultdict(int)

    def record_http(self, method: str, path: str, status: int, duration_s: float) -> None:
        with self._lock:
            self._http_requests[(method, path, str(status))] += 1
            if status >= 400:
                self._http_errors[f"{status // 100}xx"] += 1
            self._http_dur_sum += max(0.0, duration_s)
            self._http_dur_count += 1
            for idx, bound in enumerate(DURATION_BUCKETS):
                if duration_s <= bound:
                    self._http_dur_buckets[idx] += 1

    def record_chat(self, evidence_source: str, duration_ms: int) -> None:
        with self._lock:
            self._chat_total[evidence_source or "unknown"] += 1
            self._chat_dur_sum += max(0.0, duration_ms / 1000.0)
            self._chat_dur_count += 1

    def record_upload(self, status: str) -> None:
        with self._lock:
            self._uploads_total[status or "unknown"] += 1

    def record_auth(self, event: str) -> None:
        with self._lock:
            self._auth_events[event] += 1

    def snapshot(self) -> dict:
        with self._lock:
            total_reqs = sum(self._http_requests.values())
            errors_4xx = self._http_errors.get("4xx", 0)
            errors_5xx = self._http_errors.get("5xx", 0)
            avg_ms = round((self._chat_dur_sum / self._chat_dur_count) * 1000, 1) if self._chat_dur_count else 0.0
            avg_http_ms = round((self._http_dur_sum / self._http_dur_count) * 1000, 1) if self._http_dur_count else 0.0
            return {
                "uptime_seconds": round(time.time() - self.started_at, 1),
                "http_requests_total": total_reqs,
                "http_errors_4xx": errors_4xx,
                "http_errors_5xx": errors_5xx,
                "http_avg_duration_ms": avg_http_ms,
                "chat_investigations": dict(self._chat_total),
                "chat_avg_duration_ms": avg_ms,
                "document_uploads": dict(self._uploads_total),
                "auth_events": dict(self._auth_events),
            }

    def render_prometheus(self) -> str:
        with self._lock:
            lines = [
                "# HELP eir_app_up 1 if the Enterprise Incident Response app is running.",
                "# TYPE eir_app_up gauge",
                "eir_app_up 1",
                "# HELP eir_uptime_seconds Process uptime in seconds.",
                "# TYPE eir_uptime_seconds gauge",
                f"eir_uptime_seconds {time.time() - self.started_at:.2f}",
                "# HELP eir_http_requests_total Total HTTP requests handled.",
                "# TYPE eir_http_requests_total counter",
            ]
            for (method, path, status), count in sorted(self._http_requests.items()):
                lines.append(
                    f'eir_http_requests_total{{method="{_escape_label(method)}",'
                    f'path="{_escape_label(path)}",status="{_escape_label(status)}"}} {count}'
                )
            lines.extend([
                "# HELP eir_http_errors_total Total HTTP error responses by class.",
                "# TYPE eir_http_errors_total counter",
            ])
            for cls, count in sorted(self._http_errors.items()):
                lines.append(f'eir_http_errors_total{{status_class="{_escape_label(cls)}"}} {count}')

            lines.extend([
                "# HELP eir_http_request_duration_seconds HTTP request duration histogram.",
                "# TYPE eir_http_request_duration_seconds histogram",
            ])
            for bound, count in zip(DURATION_BUCKETS, self._http_dur_buckets):
                lines.append(f'eir_http_request_duration_seconds_bucket{{le="{bound}"}} {count}')
            lines.append(f'eir_http_request_duration_seconds_bucket{{le="+Inf"}} {self._http_dur_count}')
            lines.append(f"eir_http_request_duration_seconds_sum {self._http_dur_sum:.6f}")
            lines.append(f"eir_http_request_duration_seconds_count {self._http_dur_count}")

            lines.extend([
                "# HELP eir_chat_investigations_total Total Self-RAG investigations completed.",
                "# TYPE eir_chat_investigations_total counter",
            ])
            for src, count in sorted(self._chat_total.items()):
                lines.append(f'eir_chat_investigations_total{{evidence_source="{_escape_label(src)}"}} {count}')
            lines.extend([
                "# HELP eir_chat_duration_seconds Total Self-RAG investigation duration in seconds.",
                "# TYPE eir_chat_duration_seconds summary",
                f"eir_chat_duration_seconds_sum {self._chat_dur_sum:.6f}",
                f"eir_chat_duration_seconds_count {self._chat_dur_count}",
            ])

            lines.extend([
                "# HELP eir_document_uploads_total Total document upload outcomes.",
                "# TYPE eir_document_uploads_total counter",
            ])
            for st, count in sorted(self._uploads_total.items()):
                lines.append(f'eir_document_uploads_total{{status="{_escape_label(st)}"}} {count}')

            lines.extend([
                "# HELP eir_auth_events_total Total authentication events.",
                "# TYPE eir_auth_events_total counter",
            ])
            for ev, count in sorted(self._auth_events.items()):
                lines.append(f'eir_auth_events_total{{event="{_escape_label(ev)}"}} {count}')

        return "\n".join(lines) + "\n"


metrics = MetricsRegistry()

_alert_lock = threading.Lock()
_alert_last_sent: dict[str, float] = {}


def _post_json(url: str, payload: bytes, headers: dict[str, str], timeout: float = 5.0) -> None:
    req = Request(url, data=payload, headers=headers, method="POST")
    with urlopen(req, timeout=timeout):
        pass


def send_alert(
    title: str,
    detail: str,
    *,
    level: str = "error",
    dedupe_key: str | None = None,
    cooldown_seconds: int = 300,
    webhook_url: str | None = None,
    async_send: bool = True,
) -> bool:
    """Send a redacted JSON alert to ALERT_WEBHOOK_URL with per-key cooldown throttling."""
    target = (webhook_url if webhook_url is not None else config.ALERT_WEBHOOK_URL).strip()
    if not target:
        return False
    parsed = urlsplit(target)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        logger.warning("Alert webhook URL rejected: invalid scheme/host")
        return False

    key = dedupe_key or f"{level}:{title}"
    now_ts = time.monotonic()
    with _alert_lock:
        last = _alert_last_sent.get(key, 0.0)
        if last and (now_ts - last) < cooldown_seconds:
            return False
        _alert_last_sent[key] = now_ts

    body = json.dumps({
        "service": "enterprise-incident-response",
        "level": level,
        "title": config.redact(title)[:200],
        "text": config.redact(f"[{level.upper()}] {title}: {detail}")[:1500],
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }).encode("utf-8")
    headers = {"Content-Type": "application/json", "User-Agent": "eir-monitor/1.0"}

    def _deliver() -> None:
        try:
            _post_json(target, body, headers)
        except Exception as err:
            logger.warning("Alert delivery failed: %s", type(err).__name__)

    if async_send:
        threading.Thread(target=_deliver, daemon=True).start()
    else:
        _deliver()
    return True


def _parse_sentry_dsn(dsn: str) -> tuple[str, str] | None:
    try:
        parsed = urlsplit(dsn.strip())
        if parsed.scheme not in ("http", "https") or not parsed.username or not parsed.hostname:
            return None
        project_id = parsed.path.strip("/").split("/")[-1]
        if not project_id.isdigit():
            return None
        netloc = f"{parsed.hostname}:{parsed.port}" if parsed.port else parsed.hostname
        endpoint = f"{parsed.scheme}://{netloc}/api/{project_id}/envelope/"
        return endpoint, parsed.username
    except Exception:
        return None


def send_sentry_event(
    error: BaseException,
    *,
    context: dict | None = None,
    dsn: str | None = None,
    async_send: bool = True,
) -> bool:
    """Send a redacted exception envelope to Sentry if SENTRY_DSN is configured."""
    target_dsn = (dsn if dsn is not None else config.SENTRY_DSN).strip()
    if not target_dsn:
        return False
    parsed = _parse_sentry_dsn(target_dsn)
    if not parsed:
        logger.warning("Sentry DSN rejected: invalid format")
        return False
    endpoint, public_key = parsed

    event_id = uuid.uuid4().hex
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    message = config.redact(str(error))[:1000]
    safe_ctx = {k: config.redact(str(v))[:300] for k, v in (context or {}).items()}
    tb_text = config.redact("".join(traceback.format_exception(type(error), error, error.__traceback__)))[:4000]

    envelope_header = {"event_id": event_id, "sent_at": timestamp, "dsn": target_dsn}
    item_header = {"type": "event"}
    event_payload = {
        "event_id": event_id,
        "timestamp": timestamp,
        "platform": "python",
        "level": "error",
        "logger": "incident_response",
        "exception": {
            "values": [{"type": type(error).__name__, "value": message}],
        },
        "extra": {**safe_ctx, "traceback": tb_text},
    }
    raw = (
        json.dumps(envelope_header)
        + "\n"
        + json.dumps(item_header)
        + "\n"
        + json.dumps(event_payload)
        + "\n"
    ).encode("utf-8")
    headers = {
        "Content-Type": "application/x-sentry-envelope",
        "X-Sentry-Auth": f"Sentry sentry_version=7, sentry_key={public_key}, sentry_client=eir-monitor/1.0",
    }

    def _deliver() -> None:
        try:
            _post_json(endpoint, raw, headers)
        except Exception as err:
            logger.warning("Sentry event delivery failed: %s", type(err).__name__)

    if async_send:
        threading.Thread(target=_deliver, daemon=True).start()
    else:
        _deliver()
    return True


def latest_backup_info(backup_dir: Path | None = None) -> dict | None:
    folder = backup_dir or config.BACKUP_DIR
    if not folder.exists():
        return None
    files = sorted(folder.glob("incident_response_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return None
    newest = files[0]
    st = newest.stat()
    return {
        "filename": newest.name,
        "size_bytes": st.st_size,
        "created_at": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(timespec="seconds"),
        "count": len(files),
    }


def status_snapshot(backup_dir: Path | None = None) -> dict:
    return {
        "metrics": metrics.snapshot(),
        "integrations": {
            "prometheus_endpoint": "/metrics",
            "metrics_token_configured": bool(config.METRICS_TOKEN),
            "sentry_configured": bool(config.SENTRY_DSN),
            "alert_webhook_configured": bool(config.ALERT_WEBHOOK_URL),
        },
        "latest_backup": latest_backup_info(backup_dir),
    }
