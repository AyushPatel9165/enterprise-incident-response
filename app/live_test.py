"""Test the whole app end to end with your real keys: python -m app.live_test

Uploads the sample documents and asks questions through the same APIs the web page uses, one for each
path of the workflow. Takes about 5 minutes and about 50 of the 500 free Gemini requests a day.
The results are also saved to live_test_report.txt (without keys).

PASS = works. FAIL = broken. REVIEW = it works, but the AI judged something differently than expected.
"""
import io
import logging
import sys
import time

from docx import Document
from fastapi.testclient import TestClient

from app import config, ingestion, services

REPORT = config.BASE_DIR / "live_test_report.txt"
SAMPLES = ("runbook-api-gateway-502.md", "sop-kubernetes-crashloopbackoff.md", "postmortem-db-connection-pool.md")

report: list[str] = []
counts = {"PASS": 0, "FAIL": 0, "REVIEW": 0}


class Stop(Exception):
    """A failure that makes the remaining tests pointless."""


def say(text: str = "") -> None:
    for key in (config.GEMINI_API_KEY, config.PINECONE_API_KEY, config.TAVILY_API_KEY):
        if key:
            text = text.replace(key, "***")
    print(text, flush=True)
    report.append(text)


def result(status: str, name: str, note: str = "") -> None:
    counts[status] += 1
    say(f"{status:6}  {name}" + (f"\n        {note}" if note else ""))


def tiny_pdf(text: str) -> bytes:
    content = b"BT /F1 12 Tf 40 700 Td (" + text.encode() + b") Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    pdf, offsets = b"%PDF-1.7\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(pdf)
    pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    pdf += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    return pdf + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, xref)


def tiny_docx(text: str) -> bytes:
    document = Document()
    document.add_paragraph(text)
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def test_files(client: TestClient) -> None:
    say("\n== Document ingestion")
    for name, data in (("check.pdf", tiny_pdf("restart the pod")), ("check.docx", tiny_docx("restart the pod"))):
        try:
            ok, note = "restart the pod" in ingestion.extract_text(name, data), ""
        except Exception as error:
            ok, note = False, str(error)
        result("PASS" if ok else "FAIL", f"{name[6:].upper()} files can be read", note)

    say("Uploading the 3 sample documents (the first time creates the Pinecone index, up to a minute)...")
    files = [("files", (name, (config.BASE_DIR / "sample_docs" / name).read_bytes())) for name in SAMPLES]
    response = client.post("/api/upload", files=files)
    if response.status_code != 200:
        result("FAIL", "Upload the sample documents", f"HTTP {response.status_code}: {response.text[:300]}")
        raise Stop
    results = response.json()["results"]
    for item in results:
        ok = item["status"] == "ingested"
        result("PASS" if ok else "FAIL", f"Upload {item['filename']}",
               f"{item['chunks']} chunks embedded and stored in Pinecone" if ok else item["error"])
    if any(item["status"] != "ingested" for item in results):
        raise Stop
    listed = {doc["filename"] for doc in client.get("/api/documents").json()["documents"]}
    result("PASS" if set(SAMPLES) <= listed else "FAIL", "Documents list shows the uploaded files")

    say("Waiting until Pinecone search returns the new documents...")
    for _ in range(12):
        if any(hit["source"] == SAMPLES[0] for hit in services.search_runbooks("API gateway 502 errors")):
            result("PASS", "Pinecone search finds the uploaded runbook")
            return
        time.sleep(5)
    result("FAIL", "Pinecone search finds the uploaded runbook", "not returned after 60 seconds")


def ask(client: TestClient, label: str, question: str, thread: str | None = None) -> dict | None:
    say(f"\n{label}: {question}")
    for attempt in (1, 2):
        response = client.post("/api/chat", json={"message": question, "thread_id": thread})
        if response.status_code == 429 and "daily" in response.text:
            result("FAIL", "Answer the question", "Gemini's daily free limit is used up; run this again tomorrow.")
            raise Stop
        if response.status_code != 429 or attempt == 2:
            break
        say("Gemini's per-minute limit is full; waiting a minute...")
        time.sleep(61)
    if response.status_code != 200:
        result("FAIL", "Answer the question", f"HTTP {response.status_code}: {response.json().get('detail')}")
        return None
    reply = response.json()
    checks = reply["checks"]
    sources = ", ".join(sorted({source["title"] for source in reply["sources"]})) or "none"
    say(f"        evidence: {reply['evidence_source']} | sources: {sources[:150]}")
    say(f"        IsSUP: {checks['supported']} | IsUSE: {checks['useful']} | query rewrites: {checks['retries']}"
        f" | revisions: {checks['revisions']}")
    say("        answer: " + " ".join(reply["answer"].split())[:220] + "...")
    return reply


def judge(reply: dict | None, name: str, expected: bool, why: str) -> None:
    if reply is None:
        return
    checks_ok = reply["checks"]["supported"] is not False and reply["checks"]["useful"] is not False
    if expected and checks_ok:
        result("PASS", name)
    else:
        result("REVIEW", name, why if not expected else "IsSUP or IsUSE still failed after the revisions")


def from_runbook(reply: dict | None, source: str) -> bool:
    return bool(reply) and reply["evidence_source"] == "runbooks" and source in [s["title"] for s in reply["sources"]]


def test_workflow(client: TestClient) -> list[str]:
    say("\n== Self-RAG workflow (one question for each path)")
    first = ask(client, "SRE / DevOps", "Our API gateway is returning 502 errors after a deployment. "
                                        "What are the likely causes and how do I troubleshoot?")
    judge(first, "Runbook question: search, grade, generate, check, cite the runbook",
          from_runbook(first, SAMPLES[0]) and "[1]" in first["answer"], "expected the 502 runbook with citations")
    thread = first["thread_id"] if first else None
    follow = ask(client, "Follow-up", "How do I verify it is fixed?", thread)
    judge(follow, "Follow-up uses conversation memory",
          from_runbook(follow, SAMPLES[0]) and any(w in follow["steps"][0].lower() for w in ("502", "gateway")),
          "expected the follow-up to be understood as being about the 502 errors")

    k8s = ask(client, "Platform / IT", "What is the procedure when a Kubernetes pod is stuck in CrashLoopBackOff?")
    judge(k8s, "Runbook lookup", from_runbook(k8s, SAMPLES[1]), "expected the CrashLoopBackOff SOP")
    commander = ask(client, "Incident Commander", "Checkout is failing because database connections are exhausted. "
                                                  "How should we triage, and when should we escalate?")
    judge(commander, "Triage and escalation", from_runbook(commander, SAMPLES[2]), "expected the database postmortem")

    web = ask(client, "Not in the runbooks", "Kafka consumer lag keeps growing. How do I troubleshoot it?")
    if web and any("web search failed" in step or "web search skipped" in step for step in web["steps"]):
        result("FAIL", "Web search fallback (Tavily)", "; ".join(s for s in web["steps"] if "Tavily" in s))
    else:
        judge(web, "Web fallback: rewrite the query, then Tavily, then answer with web sources",
              bool(web) and web["evidence_source"] == "web" and web["checks"]["retries"] >= 1
              and all(s["url"] for s in web["sources"]), "expected evidence from the web")

    hello = ask(client, "Small talk", "hello")
    judge(hello, "No private knowledge needed: answer without searching",
          bool(hello) and hello["evidence_source"] == "conversation", "expected no search for a greeting")
    unknown = ask(client, "Unknown system", "What is the restart procedure for our internal Zorblax-9000 billing daemon?")
    judge(unknown, "Unknown system: does not use an unrelated runbook as evidence",
          bool(unknown) and unknown["evidence_source"] != "runbooks",
          "it used a runbook; read the answer and check that it does not invent steps")
    return [reply["thread_id"] for reply in (first, k8s, commander, web, hello, unknown) if reply]


def test_records(client: TestClient, threads: list[str]) -> None:
    say("\n== Memory, history, audit log and security")
    listed = {c["thread_id"] for c in client.get("/api/history").json()["conversations"]}
    result("PASS" if threads and set(threads) <= listed else "FAIL", "History lists the conversations")
    if threads:
        messages = client.get("/api/history", params={"thread_id": threads[0]}).json().get("messages", [])
        result("PASS" if len(messages) >= 4 and messages[1].get("sources") else "FAIL",
               "A saved conversation reopens with its answers and sources", f"{len(messages)} messages")
    logs = client.get("/api/audit", params={"limit": 1000}).json()["logs"]
    chats = [log for log in logs if log["action"] == "chat_query" and log["thread_id"] in threads]
    uploads = [log for log in logs if log["action"] == "document_upload"]
    result("PASS" if chats and uploads and all(log["query"] and log["details"]["actions"] for log in chats) else "FAIL",
           "Audit log records queries, sources and actions", f"{len(chats)} questions, {len(uploads)} uploads logged")
    refused = client.post("/api/upload", files={"files": ("x.md", b"x")}, headers={"Origin": "https://evil.example"})
    result("PASS" if refused.status_code == 403 else "FAIL", "An upload from another website is refused")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # a Windows console may not have every character
    missing = config.missing_keys()
    if missing:
        print(f"FAIL  {', '.join(missing)} not set in .env. Run: python -m app.check_keys")
        return 1
    from app.main import app  # opens the database and builds the workflow

    logging.getLogger().setLevel(logging.WARNING)
    say(f"Live test with the real services, model {config.GEMINI_MODEL}")
    started = time.time()
    try:
        with TestClient(app, base_url="http://localhost") as client:
            creds = {"email": "livetest@example.local", "password": "LiveTest!Password123"}
            reg = client.post("/api/auth/register", json={"name": "Live Test", "requested_role": "admin", **creds})
            if reg.status_code == 409:
                login = client.post("/api/auth/login", json=creds)
                if login.status_code != 200:
                    result("FAIL", "Authenticate test session", f"HTTP {login.status_code}: {login.text[:200]}")
                    raise Stop
            elif reg.status_code != 200:
                result("FAIL", "Register test session", f"HTTP {reg.status_code}: {reg.text[:200]}")
                raise Stop
            test_files(client)
            test_records(client, test_workflow(client))
    except Stop:
        pass
    except Exception as error:  # report it instead of losing the results so far
        result("FAIL", "The test stopped", f"{type(error).__name__}: {str(error)[:300]}")
    say(f"\n{counts['PASS']} PASS, {counts['FAIL']} FAIL, {counts['REVIEW']} REVIEW"
        f" in {time.time() - started:.0f} seconds")
    try:
        REPORT.write_text("\n".join(report) + "\n", encoding="utf-8")
        print(f"Saved to {REPORT.name}")
    except OSError:  # inside the Docker image the app folder is read-only
        pass
    return counts["FAIL"]


if __name__ == "__main__":
    raise SystemExit(main())
