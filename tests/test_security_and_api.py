"""Regression tests for auth, rate limiting, RBAC isolation, HSTS, document delete, and Self-RAG edges.

Run with: python -m unittest discover -s tests -v
No live API keys are required (external AI/vector/search calls are mocked).
"""
import importlib
import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import auth, graph, security, services


class TestSecurityAndAPI(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_data_dir = os.environ.get("DATA_DIR")
        os.environ["DATA_DIR"] = self._tmp.name
        security.auth_limiter.reset()

        from app import config, main

        importlib.reload(config)
        self.main = importlib.reload(main)
        self.client = TestClient(self.main.app, base_url="http://localhost", follow_redirects=False)

        self.admin_creds = {"email": "admin@example.com", "password": "Strong!Admin123"}
        r1 = self.client.post("/api/auth/register", json={"name": "Admin User", **self.admin_creds})
        self.assertEqual(r1.status_code, 200)
        self.admin_user = r1.json()["user"]

    def tearDown(self) -> None:
        self.client.close()
        security.auth_limiter.reset()
        if self._old_data_dir is None:
            os.environ.pop("DATA_DIR", None)
        else:
            os.environ["DATA_DIR"] = self._old_data_dir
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


if __name__ == "__main__":
    unittest.main()
