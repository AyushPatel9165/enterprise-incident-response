# Testing Guide — Enterprise Incident Response

Run this guide **after everything is built**. It tests every box and flow in the architecture diagram using your real API keys.

> **Important note to tell Sir:** The original brief and diagram name OpenAI (`GPT-5 Mini` and `text-embedding-3-large`). This project uses **Google Gemini** (`gemini-3.5-flash-lite` and `gemini-embedding-2`, 3,072 dimensions) because Gemini has a free tier and OpenAI retired GPT-5 Mini on 11 December 2026. The Self-RAG workflow and 3,072-dimension embeddings are identical.

## 1. Prerequisites
- Python 3.13+ (or Docker)
- Free API keys saved in `.env` (copy from `.env.example`, **no quotes, no spaces**, never commit `.env`):
  - `GEMINI_API_KEY` ([Google AI Studio](https://aistudio.google.com/apikey))
  - `PINECONE_API_KEY` (Starter plan; **do not** create the index manually in the console)
  - `TAVILY_API_KEY` (free 1,000 searches/month)
- Do **not** upload real company secrets or confidential runbooks on a Gemini free-tier key.

## 2. Check the three API keys
```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
# add GEMINI_API_KEY, PINECONE_API_KEY, TAVILY_API_KEY to .env
python -m app.check_keys
```
**Expected:** all 3 lines say `OK`:
- `OK    GEMINI_API_KEY: gemini-3.5-flash-lite and gemini-embedding-2 answered`
- `OK    PINECONE_API_KEY: connected; index 'enterprise-incident-response' ...`
- `OK    TAVILY_API_KEY: search answered`

## 3. Automated end-to-end test (`app.live_test`)
```bash
python -m app.live_test
```
- Takes ~5 minutes and ~50 of Gemini's daily free-tier requests (500/day).
- Uploads `sample_docs/` (auto-creates the Pinecone index on first use), tests PDF & DOCX extraction, runs one question for each Self-RAG path, verifies memory/history/audit/security, and writes `live_test_report.txt` (without keys).
- **Expected:** `0 FAIL`. Any `REVIEW` item means the app worked, but the AI judged a step slightly differently — read that line and verify the answer manually.

## 4. Manual UI walkthrough (every architecture flow)
Start the app:
```bash
uvicorn app.main:app
```
Open `http://localhost:8000` (on Windows keep `WEB_CONCURRENCY=1`).

### A. Document ingestion (PDF, TXT, MD, DOCX)
1. Upload the 3 files in `sample_docs/` (`runbook-api-gateway-502.md`, `sop-kubernetes-crashloopbackoff.md`, `postmortem-db-connection-pool.md`).
2. Confirm all 3 show `ingested` with chunk counts and appear in **Knowledge base** (also check `GET /api/documents`).
3. Upload one `.txt`, one `.pdf`, and one `.docx` (include text in header, footer, footnote, comment, and a table) — confirm they ingest cleanly.
4. Re-upload the same file — confirm it replaces cleanly without duplicate stale chunks.
5. Try an unsupported file (e.g. `.exe` / `.png`) — confirm a clear error message appears and the app stays healthy.

### B. Users & Self-RAG paths
Use the **Incident Command Center** UI and open **Evidence** after each answer:

| Test | Question | What to check |
|---|---|---|
| **SRE / DevOps (runbook match)** | "Our API gateway is returning 502 errors after a deployment. What are the likely causes and how do I troubleshoot?" | Evidence = **Private runbooks**, cites `runbook-api-gateway-502.md` with clickable `[1]`, `IsSUP ✓`, `IsUSE ✓`, structured headings (`## Triage`, etc.) |
| **Follow-up (conversation memory)** | "How do I verify it is fixed?" (same chat) | First step rewrites follow-up using the 502/gateway context; cites the same runbook |
| **Platform / IT (SOP lookup)** | "What is the procedure when a Kubernetes pod is stuck in CrashLoopBackOff?" | Cites `sop-kubernetes-crashloopbackoff.md`, `IsSUP ✓`, `IsUSE ✓` |
| **Incident Commander (triage/escalation)** | "Checkout is failing because database connections are exhausted. How should we triage, and when should we escalate?" | Cites `postmortem-db-connection-pool.md`, mentions SEV-1 / escalation |
| **Query rewrite + Tavily fallback** | "Kafka consumer lag keeps growing. How do I troubleshoot it?" | Steps show query rewrites (`retries >= 1`), then `Tavily web search`, Evidence = **Web search (Tavily)** with clickable URLs, answer warns it is from public web search |
| **No private KB needed** | "hello" | Steps show `Decide retrieval: private KB not needed`; no Pinecone/Tavily search; `IsSUP` and `IsUSE` still run |
| **Unknown system (no guessing)** | "What is the restart procedure for our internal Zorblax-9000 billing daemon?" | Does **not** use an unrelated runbook; clearly says no reliable evidence was found and asks for runbook/error details |

Click any inline `[1]` badge — confirm the **Evidence** panel highlights and expands the matching passage.

### C. History & Audit APIs
1. Click **+ New incident**, start a second chat, then reload the page.
2. Confirm both conversations appear in **Conversation History**, and clicking the first reloads messages, sources, checks, and steps.
3. Verify the API endpoints directly:
   - `GET /api/documents`
   - `GET /api/history` and `GET /api/history?thread_id=<id>`
   - `GET /api/audit?limit=50` — confirms queries, sources, actions (`chat_query`, `document_upload`), `model`, `duration_ms`, and **no API keys** in logs.
   - `GET /docs` — interactive FastAPI docs load.

### D. Security spot check
- Cross-site upload should return HTTP `403`:
  ```bash
  curl -i -X POST http://localhost:8000/api/upload -H "Origin: https://evil.example" -F "files=@sample_docs/runbook-api-gateway-502.md"
  ```
- Oversized request / DNS-rebinding host should be refused (`403` / `413`).
- Search `live_test_report.txt` and server logs to confirm none of your API keys appear.

## 5. Docker verification
```bash
docker run -d --name eir --restart unless-stopped --env-file .env \
  --security-opt no-new-privileges --cap-drop ALL --log-opt max-size=10m --log-opt max-file=3 \
  -p 8000:8000 -v eir-data:/srv/data ghcr.io/ayushpatel9165/enterprise-incident-response
docker inspect --format '{{.State.Health.Status}}' eir   # wait ~20s -> healthy
docker run --rm --env-file .env ghcr.io/ayushpatel9165/enterprise-incident-response python -m app.check_keys
docker rm -f eir
```

## 6. DigitalOcean deploy verification (when ready)
1. Configure a DigitalOcean Cloud Firewall: allow only your IP/VPN on port `80` (or `443` for HTTPS; keep `80` open for Let's Encrypt issuance/renewal) and keep **port 22 (SSH)** open so the Droplet Console works.
2. Deploy:
   - HTTP: `./deploy.sh DROPLET_IP`
   - HTTPS (IP cert, auto-renewed every 12h): `./deploy.sh DROPLET_IP https`
   - HTTPS (domain): `./deploy.sh DROPLET_IP your-domain.com`
3. Open the URL, upload `sample_docs/`, run one chat query, restart the container (`docker restart eir`), and confirm conversation history and documents persist from the `eir-data` volume.
4. Re-run `./deploy.sh ...` once and confirm the existing `.env` on the Droplet is preserved.
