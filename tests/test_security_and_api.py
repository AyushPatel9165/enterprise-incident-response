"""Regression tests for auth, rate limiting, RBAC isolation, HSTS, document delete, and Self-RAG edges.

Run with: python -m unittest discover -s tests -v
No live API keys are required (external AI/vector/search calls are mocked).
"""
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import auth, graph, security, services


class TestSecurityAndAPI(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._env_backup = {
            key: os.environ.get(key)
            for key in (
                "DATA_DIR",
                "BACKUP_DIR",
                "METRICS_TOKEN",
                "SENTRY_DSN",
                "ALERT_WEBHOOK_URL",
                "TRUST_PROXY_HEADERS",
                "TRUSTED_PROXY_IPS",
                "TRUSTED_HOSTS",
                "RENDER_EXTERNAL_HOSTNAME",
            )
        }
        os.environ["DATA_DIR"] = self._tmp.name
        os.environ["BACKUP_DIR"] = str(Path(self._tmp.name) / "backups")
        for key in (
            "METRICS_TOKEN",
            "SENTRY_DSN",
            "ALERT_WEBHOOK_URL",
            "TRUST_PROXY_HEADERS",
            "TRUSTED_PROXY_IPS",
            "TRUSTED_HOSTS",
            "RENDER_EXTERNAL_HOSTNAME",
        ):
            os.environ.pop(key, None)
        security.auth_limiter.reset()

        from app import backup, config, main, monitoring

        importlib.reload(config)
        importlib.reload(security)
        importlib.reload(auth)
        self.monitoring = importlib.reload(monitoring)
        self.backup = importlib.reload(backup)
        self.main = importlib.reload(main)
        self.client = TestClient(self.main.app, base_url="http://localhost", follow_redirects=False)

        self.admin_creds = {"email": "admin@example.com", "password": "Strong!Admin123"}
        r1 = self.client.post("/api/auth/register", json={"name": "Admin User", **self.admin_creds})
        self.assertEqual(r1.status_code, 200)
        self.admin_user = r1.json()["user"]

    def tearDown(self) -> None:
        self.client.close()
        security.auth_limiter.reset()
        for key, value in self._env_backup.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()

    def _register_analyst(self) -> dict:
        self.client.post("/api/auth/logout")
        creds = {"email": "analyst@example.com", "password": "Strong!Analyst123"}
        r = self.client.post(
            "/api/auth/register",
            json={"name": "Analyst User", "requested_role": "admin", **creds},
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["user"]["role"], "analyst")
        return r.json()["user"]

    def test_sec1_sec2_rbac_isolation_for_workflow_evidence_and_incidents(self) -> None:
        # Admin creates incident, conversation, and workflow run.
        inc = self.client.post(
            "/api/incidents",
            json={"title": "Admin Prod Outage", "severity": "Critical", "description": "Internal details"},
        ).json()["incident"]
        self.main.store.touch_conversation("admthread1", "Admin private question", self.admin_user["id"])
        self.main.store.update_incident(inc["id"], thread_id="admthread1")
        self.main.store.record_workflow_run(
            "admthread1",
            self.admin_user["id"],
            "Admin private question",
            "runbooks",
            {"supported": True, "useful": True, "retries": 0, "revisions": 0},
            120,
            ["Read the question", "Final response"],
            [{"type": "runbook", "title": "secret.md", "score": 0.9, "snippet": "sensitive snippet"}],
        )

        # Switch to analyst.
        analyst = self._register_analyst()
        self.assertEqual(self.client.get("/api/history?thread_id=admthread1").status_code, 403)
        self.assertEqual(self.client.get("/api/workflow/runs/admthread1").status_code, 403)
        self.assertEqual(self.client.get("/api/workflow/runs").json()["runs"], [])
        self.assertEqual(self.client.get("/api/evidence").json()["items"], [])
        self.assertEqual(self.client.get("/api/overview").json()["recent_runs"], 0)
        self.assertEqual(self.client.get(f"/api/incidents/{inc['id']}").json()["runs"], [])
        # SEC-4: Analyst cannot PATCH another user's incident.
        self.assertEqual(self.client.patch(f"/api/incidents/{inc['id']}", json={"status": "Resolved"}).status_code, 403)

        # Analyst can see and update their own incident and workflow run.
        own_inc = self.client.post("/api/incidents", json={"title": "Analyst Issue", "severity": "Low"}).json()["incident"]
        self.assertEqual(self.client.patch(f"/api/incidents/{own_inc['id']}", json={"status": "Contained"}).status_code, 200)
        self.main.store.record_workflow_run(
            "anthread1",
            analyst["id"],
            "Analyst question",
            "runbooks",
            {"supported": True, "useful": True, "retries": 0, "revisions": 0},
            50,
            ["Read the question", "Final response"],
            [{"type": "runbook", "title": "ok.md", "score": 0.8, "snippet": "public"}],
        )
        self.assertEqual(len(self.client.get("/api/workflow/runs").json()["runs"]), 1)
        self.assertEqual(self.client.get("/api/workflow/runs/anthread1").status_code, 200)
        self.assertEqual(self.client.get("/api/evidence").json()["total"], 1)

    def test_sec3_auth_rate_limiting(self) -> None:
        self.client.post("/api/auth/logout")
        for _ in range(10):
            r = self.client.post("/api/auth/login", json={"email": self.admin_creds["email"], "password": "Wrong!Password1"})
            self.assertEqual(r.status_code, 401)
        blocked = self.client.post("/api/auth/login", json={"email": self.admin_creds["email"], "password": "Wrong!Password1"})
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("retry-after", {k.lower() for k in blocked.headers})

        security.auth_limiter.reset()
        for _ in range(5):
            r = self.client.post("/api/auth/forgot-password", json={"email": "user@example.com"})
            self.assertEqual(r.status_code, 200)
        blocked_fp = self.client.post("/api/auth/forgot-password", json={"email": "user@example.com"})
        self.assertEqual(blocked_fp.status_code, 429)

    def test_sec5_hsts_on_verified_https_only(self) -> None:
        r_http = self.client.get("/api/health")
        self.assertNotIn("strict-transport-security", {k.lower() for k in r_http.headers})
        with TestClient(self.main.app, base_url="https://localhost") as https_client:
            r_https = https_client.get("/api/health")
            self.assertEqual(r_https.headers.get("strict-transport-security"), security.HSTS_HEADER)
        r_spoof = self.client.get("/api/health", headers={"X-Forwarded-Proto": "https"})
        self.assertNotIn("strict-transport-security", {k.lower() for k in r_spoof.headers})

    def test_admin_delete_document_and_analyst_forbidden(self) -> None:
        self.main.store.save_document("doc123", "old-runbook.md", 512, 2)
        self._register_analyst()
        self.assertEqual(self.client.delete("/api/documents/doc123").status_code, 403)

        # Log back in as admin.
        self.client.post("/api/auth/logout")
        self.assertEqual(self.client.post("/api/auth/login", json=self.admin_creds).status_code, 200)
        with patch.object(services, "chunk_ids", return_value=["doc123#00000", "doc123#00001"]) as mock_ids, \
             patch.object(services, "delete_chunks") as mock_del:
            r = self.client.delete("/api/documents/doc123")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["chunks_removed"], 2)
        mock_ids.assert_called_once_with("doc123")
        mock_del.assert_called_once_with(["doc123#00000", "doc123#00001"])
        self.assertIsNone(self.main.store.get_document("doc123"))
        self.assertEqual(self.client.delete("/api/documents/doc123").status_code, 404)

    def test_self_rag_revision_loop_and_tavily_failure_degradation(self) -> None:
        state = {
            "question": "Internal outage?",
            "standalone_question": "Internal outage?",
            "evidence": [],
            "documents": [],
            "tried_queries": ["Internal outage?"],
            "retries": 2,
            "revisions": 0,
            "answer": "Initial draft",
            "supported": False,
            "useful": False,
            "feedback": "",
            "steps": [],
            "messages": [],
        }
        # Route after support sends unsupported answer to revise while below MAX_REVISIONS.
        self.assertEqual(graph.route_after_support(state), "revise_answer")
        revised = graph.revise_answer(state)
        self.assertEqual(revised["revisions"], 1)
        state["revisions"] = 2
        self.assertEqual(graph.route_after_support(state), "finalize")

        # Tavily failure degrades cleanly without crashing the graph.
        with patch.object(services, "web_search", side_effect=RuntimeError("timeout")):
            out = graph.web_search(state)
        self.assertEqual(out["documents"], [])
        self.assertTrue(any("Tavily web search failed" in s for s in out["steps"]))

    def test_password_reset_token_single_use(self) -> None:
        raw, token_hash = auth.new_token()
        self.main.store.create_password_reset(token_hash, self.admin_user["id"], auth.future_iso(minutes=15))
        r_ok = self.client.post("/api/auth/reset-password", json={"token": raw, "password": "Updated!Password456"})
        self.assertEqual(r_ok.status_code, 200)
        r_reuse = self.client.post("/api/auth/reset-password", json={"token": raw, "password": "Another!Password789"})
        self.assertEqual(r_reuse.status_code, 400)

    def test_incident_delete_rbac(self) -> None:
        inc = self.client.post("/api/incidents", json={"title": "Admin Incident", "severity": "High"}).json()["incident"]
        self._register_analyst()
        self.assertEqual(self.client.delete(f"/api/incidents/{inc['id']}").status_code, 403)

        own = self.client.post("/api/incidents", json={"title": "Analyst Incident", "severity": "Low"}).json()["incident"]
        self.assertEqual(self.client.delete(f"/api/incidents/{own['id']}").status_code, 200)
        self.assertEqual(self.client.delete(f"/api/incidents/{own['id']}").status_code, 404)

        self.client.post("/api/auth/logout")
        self.assertEqual(self.client.post("/api/auth/login", json=self.admin_creds).status_code, 200)
        self.assertEqual(self.client.delete(f"/api/incidents/{inc['id']}").status_code, 200)

    def test_admin_user_management_and_last_admin_guard(self) -> None:
        # Last remaining admin cannot demote themselves.
        self.assertEqual(
            self.client.patch(f"/api/users/{self.admin_user['id']}/role", json={"role": "analyst"}).status_code,
            400,
        )
        analyst = self._register_analyst()
        self.assertEqual(self.client.get("/api/users").status_code, 403)
        self.assertEqual(self.client.patch(f"/api/users/{analyst['id']}/role", json={"role": "admin"}).status_code, 403)
        self.assertEqual(self.client.post(f"/api/users/{analyst['id']}/reset-link").status_code, 403)

        self.client.post("/api/auth/logout")
        self.assertEqual(self.client.post("/api/auth/login", json=self.admin_creds).status_code, 200)
        users = self.client.get("/api/users").json()["users"]
        self.assertEqual(len(users), 2)
        self.assertTrue(all("password_hash" not in u for u in users))

        # Generate one-time reset link for analyst; token must not appear in audit logs.
        rl = self.client.post(f"/api/users/{analyst['id']}/reset-link")
        self.assertEqual(rl.status_code, 200)
        reset_path = rl.json()["reset_path"]
        token = reset_path.split("token=", 1)[1]
        audit_text = str(self.client.get("/api/audit?limit=100").json()["logs"])
        self.assertNotIn(token, audit_text)
        self.assertEqual(self.client.post("/api/auth/reset-password", json={"token": token, "password": "Reset!ByAdmin123"}).status_code, 200)

        # Promote analyst, then demote original admin safely.
        self.assertEqual(self.client.patch(f"/api/users/{analyst['id']}/role", json={"role": "admin"}).status_code, 200)
        self.assertEqual(self.client.patch(f"/api/users/{self.admin_user['id']}/role", json={"role": "analyst"}).status_code, 200)

    def test_audit_filters_and_safe_csv_json_export(self) -> None:
        self.main.store.log("chat_query", "t1", "=CMD|' /C calc'!A0", user_email=self.admin_user["email"], status="success")
        self.main.store.log("login_failed", None, "bad attempt", user_email=self.admin_user["email"], status="failed")

        r_fail = self.client.get("/api/audit", params={"status": "failed", "action": "login_failed"})
        self.assertEqual(r_fail.status_code, 200)
        self.assertTrue(all(row["status"] == "failed" and row["action"] == "login_failed" for row in r_fail.json()["logs"]))

        r_csv = self.client.get("/api/audit/export", params={"format": "csv", "search": "CMD"})
        self.assertEqual(r_csv.status_code, 200)
        self.assertIn("attachment", r_csv.headers.get("content-disposition", ""))
        self.assertIn("'=CMD|", r_csv.text)

        r_json = self.client.get("/api/audit/export", params={"format": "json", "action": "login_failed"})
        self.assertEqual(r_json.status_code, 200)
        self.assertGreaterEqual(r_json.json()["count"], 1)

        # Analyst cannot export admin's audit rows.
        self._register_analyst()
        r_an_csv = self.client.get("/api/audit/export", params={"format": "csv", "search": "CMD"})
        self.assertEqual(r_an_csv.status_code, 200)
        self.assertNotIn("CMD", r_an_csv.text)

    def test_concurrent_incident_creation_unique_ids(self) -> None:
        def _create(idx: int) -> str:
            inc = self.main.store.create_incident(
                title=f"Concurrent outage {idx}",
                severity="High",
                description="load test",
                owner_name=self.admin_user["name"],
                owner_id=self.admin_user["id"],
            )
            return inc["id"]

        with ThreadPoolExecutor(max_workers=10) as pool:
            ids = list(pool.map(_create, range(40)))
        self.assertEqual(len(ids), 40)
        self.assertEqual(len(set(ids)), 40)

    def test_backup_create_verify_restore_and_prune(self) -> None:
        self.client.post("/api/incidents", json={"title": "Backup Test Incident", "severity": "Medium"})
        backup_dir = Path(self._tmp.name) / "backups"
        db_path = Path(self._tmp.name) / "incident_response.db"

        r1 = self.backup.create_backup(db_path, backup_dir, keep=2, verify_restore=True)
        r2 = self.backup.create_backup(db_path, backup_dir, keep=2, verify_restore=True)
        r3 = self.backup.create_backup(db_path, backup_dir, keep=2, verify_restore=True)
        self.assertEqual(r1["integrity"], "ok")
        self.assertTrue(r3["verified_restore"])
        self.assertGreaterEqual(r3["counts"]["incidents"], 1)
        self.assertEqual(r3["pruned"], 1)
        remaining = list(backup_dir.glob("incident_response_*.db"))
        self.assertEqual(len(remaining), 2)
        self.assertTrue(r2["filename"] in {p.name for p in remaining})
        self.assertTrue(r3["filename"] in {p.name for p in remaining})

    def test_metrics_auth_and_prometheus_format(self) -> None:
        # Admin can scrape /metrics.
        r_admin = self.client.get("/metrics")
        self.assertEqual(r_admin.status_code, 200)
        self.assertEqual(r_admin.headers.get("cache-control"), "no-store")
        body = r_admin.text
        self.assertIn("eir_app_up 1", body)
        self.assertIn("eir_http_requests_total", body)
        self.assertIn("eir_http_request_duration_seconds_bucket", body)
        self.assertIn('eir_auth_events_total{event="register"} 1', body)

        # Analyst gets 403.
        self._register_analyst()
        self.assertEqual(self.client.get("/metrics").status_code, 403)

        # Anonymous without token gets 401.
        self.client.post("/api/auth/logout")
        self.assertEqual(self.client.get("/metrics").status_code, 401)

        # Bearer METRICS_TOKEN allows Prometheus scrape and rejects wrong tokens.
        token = "unit-test-metrics-token-123456"
        with patch.object(self.main.config, "METRICS_TOKEN", token):
            r_bad = self.client.get("/metrics", headers={"Authorization": "Bearer wrong-token"})
            self.assertEqual(r_bad.status_code, 401)
            r_tok = self.client.get("/metrics", headers={"Authorization": f"Bearer {token}"})
            self.assertEqual(r_tok.status_code, 200)
            self.assertIn("eir_app_up 1", r_tok.text)

    def test_monitoring_status_rbac_and_no_secret_leak(self) -> None:
        fake_token = "super-secret-metrics-token-xyz"
        fake_dsn = "https://publickey123@sentry.example.invalid/99"
        fake_hook = "https://hooks.example.invalid/services/secret-webhook"
        with patch.object(self.main.config, "METRICS_TOKEN", fake_token), \
             patch.object(self.main.config, "SENTRY_DSN", fake_dsn), \
             patch.object(self.main.config, "ALERT_WEBHOOK_URL", fake_hook):
            r_admin = self.client.get("/api/monitoring/status")
            self.assertEqual(r_admin.status_code, 200)
            data = r_admin.json()
            self.assertTrue(data["integrations"]["metrics_token_configured"])
            self.assertTrue(data["integrations"]["sentry_configured"])
            self.assertTrue(data["integrations"]["alert_webhook_configured"])
            raw_text = json.dumps(data)
            self.assertNotIn(fake_token, raw_text)
            self.assertNotIn(fake_dsn, raw_text)
            self.assertNotIn(fake_hook, raw_text)

            self._register_analyst()
            self.assertEqual(self.client.get("/api/monitoring/status").status_code, 403)

    def test_alert_webhook_and_sentry_envelope_delivery(self) -> None:
        received: list[tuple[str, dict[str, str], str]] = []

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length).decode("utf-8")
                received.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
                self.send_response(200)
                self.end_headers()

            def log_message(self, format, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), _Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            fake_secret = "AIzaSyFakeUnitTestSecret999"
            with patch.object(self.main.config, "GEMINI_API_KEY", fake_secret):
                sent1 = self.monitoring.send_alert(
                    "Disk warning",
                    f"Failure leaked {fake_secret}",
                    level="warning",
                    dedupe_key="unit_disk",
                    cooldown_seconds=60,
                    webhook_url=f"http://127.0.0.1:{port}/alert",
                    async_send=False,
                )
                sent2 = self.monitoring.send_alert(
                    "Disk warning",
                    "Duplicate inside cooldown",
                    level="warning",
                    dedupe_key="unit_disk",
                    cooldown_seconds=60,
                    webhook_url=f"http://127.0.0.1:{port}/alert",
                    async_send=False,
                )
                sentry_ok = self.monitoring.send_sentry_event(
                    RuntimeError(f"boom {fake_secret}"),
                    context={"route": "/api/chat", "key": fake_secret},
                    dsn=f"http://testpub@127.0.0.1:{port}/42",
                    async_send=False,
                )
            self.assertTrue(sent1)
            self.assertFalse(sent2)
            self.assertTrue(sentry_ok)
            self.assertEqual(len(received), 2)

            alert_path, _, alert_body = received[0]
            self.assertEqual(alert_path, "/alert")
            self.assertNotIn(fake_secret, alert_body)
            self.assertIn("***", alert_body)

            sentry_path, sentry_headers, sentry_body = received[1]
            self.assertEqual(sentry_path, "/api/42/envelope/")
            self.assertIn("sentry_key=testpub", sentry_headers.get("x-sentry-auth", ""))
            lines = [ln for ln in sentry_body.splitlines() if ln.strip()]
            self.assertEqual(len(lines), 3)
            self.assertNotIn(fake_secret, lines[2])
            self.assertIn("***", lines[2])
        finally:
            server.shutdown()
            server.server_close()

    def test_render_trusted_proxy_https_and_secure_cookie(self) -> None:
        with patch.object(self.main.config, "TRUST_PROXY_HEADERS", True), \
             patch.object(self.main.config, "TRUSTED_PROXY_IPS", ()), \
             patch.object(self.main.config, "TRUSTED_HOSTS", ("eir-prod.onrender.com",)):
            r_health = self.client.get(
                "/api/health",
                headers={"Host": "eir-prod.onrender.com", "X-Forwarded-Proto": "https"},
            )
            self.assertEqual(r_health.status_code, 200)
            self.assertEqual(r_health.headers.get("strict-transport-security"), security.HSTS_HEADER)

            r_port = self.client.get(
                "/api/health",
                headers={"Host": "eir-prod.onrender.com:443", "X-Forwarded-Proto": "https"},
            )
            self.assertEqual(r_port.status_code, 200)
            self.assertEqual(r_port.headers.get("strict-transport-security"), security.HSTS_HEADER)

            r_login = self.client.post(
                "/api/auth/login",
                json=self.admin_creds,
                headers={
                    "Host": "eir-prod.onrender.com",
                    "Origin": "https://eir-prod.onrender.com",
                    "X-Forwarded-Proto": "https",
                },
            )
            self.assertEqual(r_login.status_code, 200)
            set_cookie = r_login.headers.get("set-cookie", "").lower()
            self.assertIn("httponly", set_cookie)
            self.assertIn("samesite=lax", set_cookie)
            self.assertIn("secure", set_cookie)

            # Default port 443 in Host matches Origin without explicit port.
            r_login_port = self.client.post(
                "/api/auth/login",
                json=self.admin_creds,
                headers={
                    "Host": "eir-prod.onrender.com:443",
                    "Origin": "https://eir-prod.onrender.com",
                    "X-Forwarded-Proto": "https",
                },
            )
            self.assertEqual(r_login_port.status_code, 200)

    def test_proxy_invalid_hosts_and_wildcards_rejected(self) -> None:
        with patch.object(self.main.config, "TRUST_PROXY_HEADERS", True), \
             patch.object(self.main.config, "TRUSTED_PROXY_IPS", ()), \
             patch.object(
                 self.main.config,
                 "TRUSTED_HOSTS",
                 ("*.onrender.com", "*", "https://bad.example.com", "eir-prod.onrender.com"),
             ):
            for bad_host in (
                "evil.com",
                "other-app.onrender.com",
                "bad.example.com",
                "user@eir-prod.onrender.com",
                "eir-prod.onrender.com:notaport",
            ):
                r = self.client.get(
                    "/api/health",
                    headers={"Host": bad_host, "X-Forwarded-Proto": "https"},
                )
                self.assertEqual(r.status_code, 403, f"Expected 403 for Host={bad_host!r}")
                self.assertIn("This address is not allowed", r.json()["detail"])
                self.assertNotIn("strict-transport-security", {k.lower() for k in r.headers})

            r_head_evil = self.client.head(
                "/",
                headers={"Host": "evil.com", "X-Forwarded-Proto": "https"},
            )
            self.assertEqual(r_head_evil.status_code, 403)
            self.assertNotIn("strict-transport-security", {k.lower() for k in r_head_evil.headers})

            r_ok = self.client.get(
                "/api/health",
                headers={"Host": "eir-prod.onrender.com", "X-Forwarded-Proto": "https"},
            )
            self.assertEqual(r_ok.status_code, 200)

    def test_render_external_hostname_env_and_head_health_probes(self) -> None:
        from app import config, main

        os.environ["RENDER_EXTERNAL_HOSTNAME"] = "enterprise-incident-response.onrender.com"
        os.environ["TRUST_PROXY_HEADERS"] = "true"
        importlib.reload(config)
        importlib.reload(security)
        importlib.reload(auth)
        reloaded_main = importlib.reload(main)
        with TestClient(reloaded_main.app, base_url="http://localhost", follow_redirects=False) as rc:
            hdrs = {
                "Host": "enterprise-incident-response.onrender.com",
                "X-Forwarded-Proto": "https",
            }
            r_head_root = rc.head("/", headers=hdrs)
            self.assertEqual(r_head_root.status_code, 200)
            self.assertEqual(r_head_root.content, b"")
            self.assertEqual(r_head_root.headers.get("strict-transport-security"), security.HSTS_HEADER)

            r_head_health = rc.head("/api/health", headers=hdrs)
            self.assertEqual(r_head_health.status_code, 200)
            self.assertEqual(r_head_health.content, b"")
            self.assertEqual(r_head_health.headers.get("strict-transport-security"), security.HSTS_HEADER)

            r_get_root = rc.get("/", headers=hdrs)
            self.assertEqual(r_get_root.status_code, 200)
            self.assertEqual(r_get_root.headers.get("strict-transport-security"), security.HSTS_HEADER)

            # Missing static icon returns 404 (not 403 host rejection).
            r_fav = rc.get("/favicon.ico", headers=hdrs)
            self.assertEqual(r_fav.status_code, 404)

            # Local IP probe (e.g., Render/Docker internal health check) passes without HSTS.
            r_local_head = rc.head("/", headers={"Host": "127.0.0.1:8000"})
            self.assertEqual(r_local_head.status_code, 200)
            self.assertNotIn("strict-transport-security", {k.lower() for k in r_local_head.headers})

            # Unlisted host is still rejected on HEAD /.
            r_bad_head = rc.head("/", headers={"Host": "evil.com", "X-Forwarded-Proto": "https"})
            self.assertEqual(r_bad_head.status_code, 403)

    def test_spoofed_forwarded_headers_and_proxy_ip_allowlist(self) -> None:
        from types import SimpleNamespace
        from starlette.datastructures import Headers

        # 1. TRUST_PROXY_HEADERS=false ignores X-Forwarded-Proto even for an allowlisted host.
        with patch.object(self.main.config, "TRUST_PROXY_HEADERS", False), \
             patch.object(self.main.config, "TRUSTED_HOSTS", ("eir-prod.onrender.com",)):
            r = self.client.get(
                "/api/health",
                headers={"Host": "eir-prod.onrender.com", "X-Forwarded-Proto": "https"},
            )
            self.assertEqual(r.status_code, 200)
            self.assertNotIn("strict-transport-security", {k.lower() for k in r.headers})
            r_login = self.client.post(
                "/api/auth/login",
                json=self.admin_creds,
                headers={
                    "Host": "eir-prod.onrender.com",
                    "Origin": "http://eir-prod.onrender.com",
                    "X-Forwarded-Proto": "https",
                },
            )
            self.assertEqual(r_login.status_code, 200)
            self.assertNotIn("secure", r_login.headers.get("set-cookie", "").lower())

        # 2. Ambiguous or non-https X-Forwarded-Proto is rejected even when TRUST_PROXY_HEADERS=true.
        with patch.object(self.main.config, "TRUST_PROXY_HEADERS", True), \
             patch.object(self.main.config, "TRUSTED_PROXY_IPS", ()), \
             patch.object(self.main.config, "TRUSTED_HOSTS", ("eir-prod.onrender.com",)):
            for xfp in ("http", "https, http", "http, https", "javascript"):
                r = self.client.get(
                    "/api/health",
                    headers={"Host": "eir-prod.onrender.com", "X-Forwarded-Proto": xfp},
                )
                self.assertEqual(r.status_code, 200)
                self.assertNotIn("strict-transport-security", {k.lower() for k in r.headers}, f"xfp={xfp!r}")

        # 3. TRUSTED_PROXY_IPS mismatch ignores forwarded headers; invalid CIDR fails closed.
        with patch.object(self.main.config, "TRUST_PROXY_HEADERS", True), \
             patch.object(self.main.config, "TRUSTED_PROXY_IPS", ("10.0.0.0/8",)), \
             patch.object(self.main.config, "TRUSTED_HOSTS", ("eir-prod.onrender.com",)):
            r_untrusted_peer = self.client.get(
                "/api/health",
                headers={"Host": "eir-prod.onrender.com", "X-Forwarded-Proto": "https"},
            )
            self.assertEqual(r_untrusted_peer.status_code, 200)
            self.assertNotIn("strict-transport-security", {k.lower() for k in r_untrusted_peer.headers})

            hdrs = Headers({"x-forwarded-proto": "https", "x-forwarded-for": "1.1.1.1, 203.0.113.9, 10.2.3.4"})
            self.assertTrue(security.is_verified_https(hdrs, "http", "10.1.2.3"))
            self.assertFalse(security.is_verified_https(hdrs, "http", "203.0.113.9"))

            trusted_req = SimpleNamespace(client=SimpleNamespace(host="10.1.2.3"), headers=hdrs)
            untrusted_req = SimpleNamespace(client=SimpleNamespace(host="203.0.113.9"), headers=hdrs)
            self.assertEqual(security.client_ip(trusted_req), "203.0.113.9")
            self.assertEqual(security.client_ip(untrusted_req), "203.0.113.9")

            spoofed_req = SimpleNamespace(
                client=SimpleNamespace(host="198.51.100.7"),
                headers=Headers({"x-forwarded-for": "1.2.3.4"}),
            )
            self.assertEqual(security.client_ip(spoofed_req), "198.51.100.7")

        with patch.object(self.main.config, "TRUST_PROXY_HEADERS", True), \
             patch.object(self.main.config, "TRUSTED_PROXY_IPS", ("not-a-cidr",)), \
             patch.object(self.main.config, "TRUSTED_HOSTS", ("eir-prod.onrender.com",)):
            r_fail_closed = self.client.get(
                "/api/health",
                headers={"Host": "eir-prod.onrender.com", "X-Forwarded-Proto": "https"},
            )
            self.assertNotIn("strict-transport-security", {k.lower() for k in r_fail_closed.headers})

        # 4. With empty TRUSTED_PROXY_IPS (single managed proxy), right-most XFF hop prevents spoofing.
        with patch.object(self.main.config, "TRUST_PROXY_HEADERS", True), \
             patch.object(self.main.config, "TRUSTED_PROXY_IPS", ()):
            req = SimpleNamespace(
                client=SimpleNamespace(host="10.0.0.1"),
                headers=Headers({"x-forwarded-for": "1.1.1.1, 203.0.113.42"}),
            )
            self.assertEqual(security.client_ip(req), "203.0.113.42")

    def test_csrf_origin_and_scheme_downgrade_blocked(self) -> None:
        with patch.object(self.main.config, "TRUST_PROXY_HEADERS", True), \
             patch.object(self.main.config, "TRUSTED_PROXY_IPS", ()), \
             patch.object(self.main.config, "TRUSTED_HOSTS", ("eir-prod.onrender.com",)):
            for bad_origin in (
                "https://evil.com",
                "https://other.onrender.com",
                "null",
                "http://eir-prod.onrender.com",
                "https://eir-prod.onrender.com:8443",
            ):
                r = self.client.post(
                    "/api/auth/login",
                    json=self.admin_creds,
                    headers={
                        "Host": "eir-prod.onrender.com",
                        "Origin": bad_origin,
                        "X-Forwarded-Proto": "https",
                    },
                )
                self.assertEqual(r.status_code, 403, f"Expected 403 for Origin={bad_origin!r}")
                self.assertIn("other websites", r.json()["detail"])

            r_ok = self.client.post(
                "/api/auth/login",
                json=self.admin_creds,
                headers={
                    "Host": "eir-prod.onrender.com",
                    "Origin": "https://eir-prod.onrender.com",
                    "X-Forwarded-Proto": "https",
                },
            )
            self.assertEqual(r_ok.status_code, 200)

    def test_localhost_http_dev_preserved(self) -> None:
        for host in ("localhost", "127.0.0.1:8000"):
            r = self.client.get("/api/health", headers={"Host": host})
            self.assertEqual(r.status_code, 200)
            self.assertNotIn("strict-transport-security", {k.lower() for k in r.headers})

        r_login = self.client.post(
            "/api/auth/login",
            json=self.admin_creds,
            headers={"Host": "localhost", "Origin": "http://localhost"},
        )
        self.assertEqual(r_login.status_code, 200)
        self.assertNotIn("secure", r_login.headers.get("set-cookie", "").lower())

        r_csrf = self.client.post(
            "/api/auth/login",
            json=self.admin_creds,
            headers={"Host": "localhost", "Origin": "http://evil.com"},
        )
        self.assertEqual(r_csrf.status_code, 403)


if __name__ == "__main__":
    unittest.main()
