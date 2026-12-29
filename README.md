# Enterprise Incident Response

An AI-powered incident investigation copilot that helps engineering teams diagnose cloud outages and recommend evidence-grounded troubleshooting steps. It executes a **LangGraph Self-RAG** workflow over your private runbooks, SOPs, and postmortems indexed in **Pinecone**, falls back to **Tavily** web search when internal documentation is insufficient, verifies answer grounding (**IsSUP**) and usefulness (**IsUSE**), and persists conversations and audit trails in **SQLite**.

[![Python](https://img.shields.io/badge/Python-3.13%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.168-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![LangGraph](https://img.shields.io/badge/LangGraph-1.3-1C3C3C)](https://langchain-ai.github.io/langgraph/)
[![Google Gemini](https://img.shields.io/badge/Google%20Gemini-gemini--3.5--flash--lite-4285F4?logo=google&logoColor=white)](https://ai.google.dev/gemini-api/docs)
[![Pinecone](https://img.shields.io/badge/Pinecone-Vector%20DB-000000)](https://docs.pinecone.io/)
[![Tavily](https://img.shields.io/badge/Tavily-Web%20Search-FF6B2C)](https://docs.tavily.com/)
[![Docker](https://img.shields.io/badge/Docker-GHCR-2496ED?logo=docker&logoColor=white)](https://github.com/AyushPatel9165/enterprise-incident-response/pkgs/container/enterprise-incident-response)
[![GitHub Actions](https://img.shields.io/github/actions/workflow/status/AyushPatel9165/enterprise-incident-response/docker.yml?branch=main&label=CI%20%2F%20Docker)](https://github.com/AyushPatel9165/enterprise-incident-response/actions/workflows/docker.yml)

---

## Table of Contents

- [Project Overview](#project-overview)
- [Application Screenshots](#application-screenshots)
- [System Architecture](#system-architecture)
- [Self-RAG Workflow](#self-rag-workflow)
- [Technology Stack](#technology-stack)
- [Features](#features)
- [Project Structure](#project-structure)
- [Installation and Setup](#installation-and-setup)
- [API Documentation](#api-documentation)
- [Testing and Deployment](#testing-and-deployment)
- [Security and Limitations](#security-and-limitations)
- [Official Documentation Links](#official-documentation-links)
- [Project Status](#project-status)

---

## Project Overview

During production incidents, engineers lose critical time searching scattered runbooks, postmortems, SOPs, and public troubleshooting guides while trying to avoid unverified or hallucinated fixes.

**Problem statement:** Conventional LLM chat assistants either guess procedures when private runbooks are missing or fail to verify whether their recommendations are supported by actual operational evidence.

**Main objectives:**
- Retrieve and grade relevant passages from private operational documents before answering.
- Rewrite failing queries and fall back to external web search (**Tavily**) only when private runbooks are insufficient.
- Verify every response for factual grounding (**IsSUP**) and operational usefulness (**IsUSE**), revising drafts automatically or refusing to guess when no reliable evidence exists.
- Provide a secure, containerized, full-stack web workspace with authentication, role-based access control, persistent memory, and auditable investigation logs.

### Target Users

| Role | Primary Use Cases |
|---|---|
| **SRE / DevOps Engineer** | Root-cause analysis, log/Kubernetes debugging, rollback checks, and follow-up incident investigations |
| **Platform / IT Engineer** | Runbook and SOP lookup, semantic search over indexed guides, and document ingestion/maintenance |
| **Incident Commander** | Incident triage, severity/status tracking, escalation guidance, evidence review, and audit trail export |

---

## Application Screenshots

All screenshots below were captured with Playwright directly from the running application using the built-in synthetic demo account and `sample_docs/` (no real API keys, personal details, or confidential data).

### Landing Page & Operational Overview

| Landing Page (`/`) | Operational Overview (`/overview`) |
|---|---|
| ![Landing Page](docs/images/landing-page.png) | ![Operational Overview](docs/images/overview-dashboard.png) |

### Incident Command Center & AI Copilot

| Incident Command Center (`/command-center`) | AI Copilot with Inline Citations (`/copilot`) |
|---|---|
| ![Incident Command Center](docs/images/incident-command-center.png) | ![AI Copilot Conversation](docs/images/ai-copilot.png) |

### Conversation History & Inline Workflow Trace

![Conversation History and Workflow Trace](docs/images/conversation-history.png)

### Document Upload & Private Knowledge Base

| Document Upload & Uploaded Documents List (`/documents`) | Private Knowledge Base & Retrieval Preview (`/knowledge-base`) |
|---|---|
| ![Document Upload and List](docs/images/document-upload.png) | ![Knowledge Base Semantic Search](docs/images/knowledge-base.png) |

### Evidence Explorer, Workflow Monitoring & Audit Logs

| Grounded Evidence & Citations (`/evidence`) | 12-Node LangGraph Workflow (`/workflow`) |
|---|---|
| ![Grounded Evidence Explorer](docs/images/evidence-citations.png) | ![LangGraph Workflow Monitoring](docs/images/workflow-monitoring.png) |

![Audit Logs with Filters and Export](docs/images/audit-logs.png)

### Responsive Mobile Interface (`375 × 812`)

| Mobile AI Copilot (`/copilot`) | Mobile Operational Overview (`/overview`) |
|---|---|
| <img src="docs/images/mobile-copilot.png" alt="Mobile AI Copilot" width="280"> | <img src="docs/images/mobile-overview.png" alt="Mobile Overview" width="280"> |

---

## System Architecture

### Reference Architecture Diagram

> **Note:** The original reference diagram below names OpenAI (`GPT-5 Mini` and `text-embedding-3-large`). The implemented application replaces OpenAI with **Google Gemini** (`gemini-3.5-flash-lite` and `gemini-embedding-2`, retaining the exact same **3,072-dimension** embeddings and Self-RAG workflow). See [OpenAI-to-Gemini Change](#openai-to-gemini-change).

![Original Reference Architecture Diagram](docs/images/architecture-diagram.png)

### Implemented System Architecture (Mermaid)

```mermaid
flowchart TD
    Users["Users (SRE / DevOps · Platform / IT · Incident Commander)"]
    UI["HTML / CSS / JavaScript Web UI (15 screens)"]
    API["FastAPI Backend (Auth, RBAC, Security Middleware, REST APIs)"]
    LG["LangGraph Self-RAG Engine"]
    PC["Pinecone Private Knowledge Base (namespace: runbooks, 3,072d)"]
    TV["Tavily Web Search Fallback"]
    GM["Google Gemini (gemini-3.5-flash-lite)"]
    CHK["IsSUP / IsUSE Verification & Revision"]
    OUT["Grounded Response with Citations & Trace"]
    DB["SQLite (WAL): Checkpoints · Conversations · Incidents · Users · Audit Logs"]

    Users --> UI
    UI --> API
    API --> LG
    LG --> PC
    LG --> TV
    LG --> GM
    GM --> CHK
    CHK --> OUT
    OUT --> API
    API --> UI
    LG <--> DB
    API <--> DB
```

### Document Ingestion Pipeline (Mermaid)

```mermaid
flowchart LR
    Files["PDF / TXT / MD / DOCX Runbooks & SOPs"]
    Loader["Document Loader (POST /api/upload)"]
    Extract["Text Extraction (sandboxed process: 60s / 512 MB for PDF & DOCX)"]
    Chunk["Chunking (1,000 chars, 200 overlap)"]
    Embed["Gemini Embeddings (gemini-embedding-2, 3,072 dimensions)"]
    Pinecone["Pinecone Index (namespace: runbooks + metadata)"]
    Meta["SQLite documents table"]

    Files --> Loader --> Extract --> Chunk --> Embed --> Pinecone
    Embed --> Meta
```

- **Re-indexing:** Re-uploading a document with the same filename removes all previous Pinecone chunks for that document ID (even if uploaded earlier from another machine) and updates the SQLite record cleanly without creating duplicate rows.
- **Metadata stored per vector:** `doc_id`, `source`, `chunk`, `text`, and `uploaded_at`.

---

## Self-RAG Workflow

The workflow in [`app/graph.py`](app/graph.py) implements 12 LangGraph nodes between `START` and `END`:

1. **Start** — Receives the user question and `thread_id`.
2. **Contextualize follow-up** (`contextualize`) — Rewrites follow-up questions into standalone queries using prior conversation history from SQLite checkpoints (or reads the initial question as-is).
3. **Decide retrieval** (`decide_retrieval`) — Classifies whether the query needs the private runbook knowledge base. Small talk/general prompts bypass search directly to generation.
4. **Pinecone semantic search** (`retrieve`) — Embeds the query with `gemini-embedding-2` and queries top-`K` (`5` default) passages from Pinecone namespace `runbooks`.
5. **Grade relevance** (`grade_documents`) — Uses structured Gemini output to score each retrieved passage and keep only relevant evidence.
6. **Rewrite query and retry** (`rewrite_query`) — If no passage is relevant and `retries < MAX_QUERY_RETRIES` (default `2`), rewrites the query and loops back to Pinecone search.
7. **Tavily web search fallback** (`web_search`) — When private runbooks remain insufficient after retries, calls Tavily to gather external troubleshooting evidence.
8. **Grade web evidence** (`grade_web_evidence`) — Filters Tavily results for relevance; both `"good"` and `"no good evidence"` routes continue to generation so the model either cites web sources with a public-web warning or refuses to guess.
9. **Generate answer** (`generate`) — Generates a structured answer with inline `[n]` citations grounded solely in accepted evidence (or asks for details/runbooks when none exists).
10. **IsSUP grounding check** (`check_support`) — Verifies that claims in the draft are supported by the retrieved evidence. Unsupported claims record specific feedback and route to revision.
11. **IsUSE usefulness check** (`check_usefulness`) — Verifies the answer is helpful, complete, and actionable. Incomplete drafts record missing items and route to revision.
12. **Revise answer when necessary** (`revise_answer`) — Increments `revisions` (up to `MAX_REVISIONS`, default `2`) and loops back to `generate` with targeted feedback.
13. **Final grounded response with sources** (`finalize`) — Returns the final answer, inline citations, `evidence_source`, `checks` (`supported`, `useful`, `retries`, `revisions`), and real execution `steps`.

### LangGraph Flowchart (Matches `app/graph.py`)

```mermaid
flowchart TD
    Start(["Start"]) --> Ctx["contextualize (Follow-up Memory)"]
    Ctx --> Decide["decide_retrieval (Need Private KB?)"]
    Decide -- "No" --> Gen["generate (Gemini Answer)"]
    Decide -- "Yes" --> Ret["retrieve (Pinecone Search)"]
    Ret --> GradeDoc["grade_documents (Grade Relevance)"]
    GradeDoc -- "Relevant evidence" --> Gen
    GradeDoc -- "Insufficient & retries < max" --> Rewrite["rewrite_query (Retry)"]
    Rewrite --> Ret
    GradeDoc -- "Still insufficient" --> Web["web_search (Tavily Fallback)"]
    Web --> GradeWeb["grade_web_evidence"]
    GradeWeb --> Gen
    Gen --> IsSUP["check_support (IsSUP Grounding)"]
    IsSUP -- "Unsupported & revisions < max" --> Revise["revise_answer"]
    IsSUP -- "Unsupported & max reached" --> Final["finalize (Final Grounded Response)"]
    IsSUP -- "Supported" --> IsUSE["check_usefulness (IsUSE Usefulness)"]
    IsUSE -- "Needs improvement & revisions < max" --> Revise
    IsUSE -- "Useful or max reached" --> Final
    Revise --> Gen
    Final --> End(["END"])
```

---

## Technology Stack

| Technology | Version / Model | Purpose |
|---|---|---|
| **Python** | 3.13 (Docker image; tested with 3.12–3.15) | Core application runtime |
| **FastAPI** | `0.168.4` (`uvicorn[standard] 0.58.0`) | Async REST API backend, auth/RBAC, static UI serving |
| **HTML, CSS, JavaScript** | Vanilla (zero build step) | 15-screen dark-mode workspace complying with strict CSP (`default-src 'self'`) |
| **LangGraph** | `1.3.5` (`langgraph-checkpoint-sqlite 3.2.0`) | Stateful Self-RAG workflow orchestration and SQLite checkpointing |
| **Google Gemini LLM** | `gemini-3.5-flash-lite` (`google-genai 3.12.0`) | Routing, grading, query rewriting, answer generation, IsSUP/IsUSE checks |
| **Google Gemini Embeddings** | `gemini-embedding-2` (3,072 dimensions) | Dense vector embeddings for runbooks and queries |
| **Pinecone** | `11.1.0` | Managed serverless vector database (`namespace: runbooks`) |
| **Tavily** | `0.8.5` | External web-search fallback when private runbooks are insufficient |
| **SQLite** | stdlib (`WAL` mode) | Persistent LangGraph checkpoints, conversations, incidents, users, sessions, workflow runs, and audit logs |
| **Docker** | `python:3.13-slim` | Hardened non-root container (`uid=10001`, no `pip`, `HEALTHCHECK`) |
| **GitHub Actions** | `.github/workflows/docker.yml` | Runs `unittest` suite, builds image, verifies startup, publishes to GHCR |
| **DigitalOcean** | `deploy.sh` (Droplet target) | Automated Docker deploy script with HTTP/HTTPS + Let's Encrypt auto-renewal |

### OpenAI-to-Gemini Change

The original project brief and reference architecture specify OpenAI (`GPT-5 Mini` and `text-embedding-3-large`). This repository intentionally uses **Google Gemini** (`gemini-3.5-flash-lite` and `gemini-embedding-2`) because:
- Gemini offers a free tier at [Google AI Studio](https://aistudio.google.com/apikey) without requiring a credit card.
- OpenAI retired `GPT-5 Mini` on **11 December 2026** ([OpenAI deprecations](https://developers.openai.com/api/docs/deprecations)).
- `gemini-embedding-2` produces the same **3,072-dimension** embeddings, preserving the exact retrieval and Self-RAG architecture.

> **Free-tier notice:** Google [uses free-tier Gemini content to improve its products](https://ai.google.dev/gemini-api/docs/pricing). Do not upload confidential company runbooks or secrets on a free key. In December 2026, free-tier quotas were approximately 15 requests/min and 500 requests/day for generation, and 100 chunks/min and 1,000/day for embeddings (check yours at [aistudio.google.com/rate-limit](https://aistudio.google.com/rate-limit)). When the per-minute limit is hit, the app automatically waits and retries; when the daily limit is reached, it returns HTTP `429`.

---

## Features

Only implemented features are listed below:

- **AI Incident Investigation:** Grounded troubleshooting answers with inline `[n]` citation buttons, Markdown rendering, and copyable code blocks across Incident Command Center (`/command-center`) and AI Copilot (`/copilot`).
- **Private Runbook Knowledge Base:** Vector indexing and semantic search preview (`POST /api/kb/search`) over Pinecone namespace `runbooks` (`/knowledge-base`).
- **Document Ingestion & Lifecycle:** Multi-file upload for **PDF, TXT, MD, and DOCX** (including DOCX headers, footers, tables, footnotes, endnotes, and comments), clean re-indexing without duplicate chunks, and admin-only deletion (`DELETE /api/documents/{doc_id}`).
- **Self-Corrective Retrieval:** LangGraph conditional routing that skips retrieval for small talk, grades relevance, rewrites queries up to `MAX_QUERY_RETRIES`, and falls back to Tavily.
- **Evidence Grading & Grounding:** Structured relevance grading (`grade_documents`, `grade_web_evidence`), grounding check (`IsSUP`), usefulness check (`IsUSE`), automatic revision (`revise_answer`), and explicit refusal when no reliable evidence exists.
- **Evidence Explorer & Workflow Monitoring:** Filterable evidence cards (`/evidence`) and a 12-node LangGraph execution dashboard (`/workflow`) plus collapsible inline `Workflow trace` drawers inside `/copilot`.
- **Persistent Conversation Memory & History:** LangGraph SQLite checkpoints (`thread_id`) with multi-turn follow-up context and reloadable conversation history.
- **Incident Management:** Create, search/filter by severity, update status/details (`PATCH`), link AI investigation threads, and delete incidents (`DELETE`, owner/admin only).
- **Authentication, RBAC & Admin User Management:** Registration (first user becomes `admin`, subsequent users `analyst`), login, logout, forgot/reset password, account profile card, and admin UI in `/settings` to update roles and generate single-use 30-minute reset links (plus CLI helper `app.manage`).
- **Audit Logging & Export:** Persistent SQLite audit trail (90-day retention policy display), server-side `action`/`status`/`search` filtering, and safe CSV/JSON export (`/audit`).
- **Docker & CI Support:** Hardened Dockerfile, GitHub Actions CI (`unittest` + build + startup check + GHCR publish), and DigitalOcean deployment script (`deploy.sh`).

---

## Project Structure

```text
.
├── .dockerignore
├── .env.example
├── .github/
│   └── workflows/
│       └── docker.yml          # CI: unittest, Docker build, startup check, GHCR push
├── .gitignore
├── Dockerfile                  # Non-root python:3.13-slim image with HEALTHCHECK
├── README.md
├── TESTING_GUIDE.md            # Manual & automated end-to-end verification checklist
├── deploy.sh                   # DigitalOcean Droplet deploy script (HTTP/HTTPS + certbot)
├── requirements.txt
├── app/
│   ├── __init__.py
│   ├── auth.py                 # scrypt hashing, SHA-256 session tokens, reset tokens
│   ├── check_keys.py           # Live check for Gemini, Pinecone, and Tavily keys
│   ├── config.py               # Environment settings & API key redaction
│   ├── extract.py              # Sandboxed PDF/DOCX text extractor (time/memory limits)
│   ├── graph.py                # LangGraph 12-node Self-RAG workflow
│   ├── ingestion.py            # Decode/extract → clean → chunk (1,000/200) → embed → Pinecone
│   ├── live_test.py            # End-to-end live verification against real APIs
│   ├── main.py                 # FastAPI app, HTML routes, REST APIs, auth/RBAC
│   ├── manage.py               # Local CLI: set-role & reset-link
│   ├── memory.py               # SQLite store (WAL): users, sessions, docs, incidents, runs, audit
│   ├── security.py             # CSP, HSTS, Origin CSRF, Host check, upload caps, RateLimiter
│   └── services.py             # Gemini, Pinecone, and Tavily service wrappers
├── docs/
│   └── images/                 # Supplied architecture diagram & Playwright screenshots
│       ├── ai-copilot.png
│       ├── architecture-diagram.png
│       ├── audit-logs.png
│       ├── conversation-history.png
│       ├── document-upload.png
│       ├── evidence-citations.png
│       ├── incident-command-center.png
│       ├── knowledge-base.png
│       ├── landing-page.png
│       ├── mobile-copilot.png
│       ├── mobile-overview.png
│       ├── overview-dashboard.png
│       └── workflow-monitoring.png
├── sample_docs/
│   ├── postmortem-db-connection-pool.md
│   ├── runbook-api-gateway-502.md
│   └── sop-kubernetes-crashloopbackoff.md
├── static/
│   ├── audit.html
│   ├── command-center.html
│   ├── common.js               # Shell, API client, 422 formatter, XSS-safe Markdown renderer
│   ├── copilot.html
│   ├── documents.html
│   ├── evidence.html
│   ├── favicon.svg
│   ├── forgot-password.html
│   ├── hero-swirl.webp
│   ├── index.html
│   ├── integrations.html
│   ├── knowledge-base.html
│   ├── login.html
│   ├── overview.html
│   ├── register.html
│   ├── reset-password.html
│   ├── settings.html
│   ├── theme.css
│   ├── workflow.html
│   └── pages/
│       ├── audit.js
│       ├── auth.js
│       ├── command-center.js
│       ├── copilot.js
│       ├── documents.js
│       ├── evidence.js
│       ├── integrations.js
│       ├── knowledge-base.js
│       ├── overview.js
│       ├── settings.js
│       └── workflow.js
└── tests/
    └── test_security_and_api.py  # Offline unittest regression suite
```

---

## Installation and Setup

### Prerequisites
- Python **3.12+** (Docker image uses Python **3.13**)
- API keys for:
  - **Google Gemini** (`GEMINI_API_KEY`) — [Google AI Studio](https://aistudio.google.com/apikey)
  - **Pinecone** (`PINECONE_API_KEY`) — Starter plan (**do not** create the index manually in the console; the app creates it on first use to avoid schema mismatches)
  - **Tavily** (`TAVILY_API_KEY`) — free monthly search tier at [tavily.com](https://tavily.com/)
- Optional: Docker for containerized execution

### Run Locally

```bash
# 1. Clone the repository
git clone https://github.com/AyushPatel9165/enterprise-incident-response.git
cd enterprise-incident-response

# 2. Create and activate a virtual environment
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Configure environment variables
cp .env.example .env               # Windows: copy .env.example .env
```

Edit `.env` **without quotes** (Docker's `--env-file` treats quotes literally):

```env
GEMINI_API_KEY=your_gemini_api_key_here
PINECONE_API_KEY=your_pinecone_api_key_here
TAVILY_API_KEY=your_tavily_api_key_here
```

Verify keys, optionally run the live end-to-end test, and start FastAPI:

```bash
# 5. Verify API keys against live services
python -m app.check_keys

# 6. Optional: full end-to-end live test (~5 min, ~50 Gemini requests)
python -m app.live_test

# 7. Start the FastAPI server
uvicorn app.main:app
```

Open **http://localhost:8000**, register the first account (automatically granted `admin`), upload the files in `sample_docs/` on **Documents**, and start investigating in **AI Copilot** or **Incident Command Center**.

Interactive OpenAPI docs are available at **http://localhost:8000/docs**.

### Optional Environment Variables

| Variable | Default | Notes |
|---|---|---|
| `GEMINI_API_KEY` | *(required)* | Google AI Studio key |
| `PINECONE_API_KEY` | *(required)* | Pinecone API key |
| `TAVILY_API_KEY` | *(fallback)* | Needed for Tavily web search fallback |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Generation & grading model |
| `PINECONE_INDEX` | `enterprise-incident-response` | Auto-created on first use |
| `PINECONE_CLOUD` / `PINECONE_REGION` | `aws` / `us-east-1` | Serverless index placement |
| `MAX_QUERY_RETRIES` | `2` | Query rewrites before Tavily fallback |
| `MAX_REVISIONS` | `2` | Answer revision attempts after IsSUP/IsUSE failure |
| `TOP_K` | `5` | Passages or web results per search |
| `MAX_UPLOAD_MB` | `10` | Per-file upload cap |
| `DATA_DIR` | `./data` | SQLite database directory |
| `WEB_CONCURRENCY` | `1` | Uvicorn workers in Docker (keep `1` on Windows) |

### Docker Build and Run

```bash
# Build locally
docker build -t enterprise-incident-response .

# Run locally with hardened flags and persistent volume
docker run -d --name eir --restart unless-stopped --env-file .env \
  --security-opt no-new-privileges --cap-drop ALL \
  --log-opt max-size=10m --log-opt max-file=3 \
  -p 8000:8000 -v eir-data:/srv/data enterprise-incident-response
```

Or pull the pre-built image published by GitHub Actions:

```bash
docker run -d --name eir --restart unless-stopped --env-file .env \
  --security-opt no-new-privileges --cap-drop ALL \
  --log-opt max-size=10m --log-opt max-file=3 \
  -p 80:8000 -v eir-data:/srv/data ghcr.io/ayushpatel9165/enterprise-incident-response:latest
```

---

## API Documentation

All routes below reflect the exact definitions in [`app/main.py`](app/main.py). Interactive schemas are available at `/docs` and `/redoc`.

### Health & Authentication

| Method | Path | Auth | Purpose | Request / Params | Response Format |
|---|---|---|---|---|---|
| `GET` | `/api/health` | Public | Server health check | None | `{"status": "ok", "model": "...", "embedding_model": "..."}` |
| `GET` | `/api/auth/me` | Public | Current session info | Cookie `eir_session` | `{"authenticated": bool, "user": {...}\|null, "has_users": bool}` |
| `POST` | `/api/auth/register` | Public (rate-limited) | Register user (first user = `admin`, else `analyst`) | `{"name", "email", "password", "requested_role"?}` | `{"user": {...}, "note": "..."}` + session cookie |
| `POST` | `/api/auth/login` | Public (rate-limited) | Sign in | `{"email", "password"}` | `{"user": {...}}` + session cookie |
| `POST` | `/api/auth/logout` | Public | Delete server session & clear cookie | None | `{"ok": true}` |
| `POST` | `/api/auth/forgot-password` | Public (rate-limited) | Record reset request (no user enumeration) | `{"email"}` | `{"ok": true, "message": "..."}` |
| `POST` | `/api/auth/reset-password` | Public (rate-limited) | Reset password via single-use token & revoke sessions | `{"token", "password"}` | `{"ok": true, "message": "..."}` |

### Core Self-RAG, Documents & Audit

| Method | Path | Auth | Purpose | Request / Params | Response Format |
|---|---|---|---|---|---|
| `POST` | `/api/chat` | User | Run LangGraph Self-RAG investigation | `{"message", "thread_id"?, "incident_id"?}` | `{"thread_id", "answer", "duration_ms", "evidence_source", "sources", "checks", "steps", "search_queries"}` |
| `POST` | `/api/upload` | User | Ingest PDF/TXT/MD/DOCX files into Pinecone | Multipart field `files` (max 20 files, 10 MB/file) | `{"results": [{"filename", "status", "chunks"\|"error"}]}` |
| `GET` | `/api/documents` | User | List indexed documents & limits | None | `{"documents": [...], "namespace", "embedding_model", "max_upload_mb", "missing_keys"}` |
| `DELETE` | `/api/documents/{doc_id}` | Admin | Delete document vectors from Pinecone & SQLite row | Path `doc_id` | `{"ok": true, "doc_id", "filename", "chunks_removed"}` |
| `GET` | `/api/history` | User | List conversations or load one thread (`403` across non-admin users) | Query `?thread_id=...` (optional) | `{"conversations": [...]}` or `{"thread_id", "messages": [...]}` |
| `GET` | `/api/audit` | User | Query SQLite audit logs (scoped for non-admins) | `?limit=100&action=...&status=all\|success\|failed&search=...` | `{"logs": [...], "retention_days": 90}` |
| `GET` | `/api/audit/export` | User | Download filtered audit logs (CSV formula-safe) | `?format=csv\|json&limit=500&action=...&status=...&search=...` | `text/csv` or `application/json` attachment |

### Workspace, Incidents, Knowledge Base & Settings

| Method | Path | Auth | Purpose | Request / Params | Response Format |
|---|---|---|---|---|---|
| `GET` | `/api/overview` | User | Dashboard counts, recent incidents & integration summary | None | `{"total_incidents", "active_incidents", "resolved_incidents", "indexed_documents", "total_chunks", "recent_incidents", "recent_runs", "missing_keys", "integrations"}` |
| `GET` | `/api/incidents` | User | List/search incidents | `?severity=...&search=...` | `{"incidents": [...]}` |
| `POST` | `/api/incidents` | User | Create incident | `{"title", "severity"?, "description"?}` | `{"incident": {...}}` |
| `GET` | `/api/incidents/{incident_id}` | User | Get incident details & user-scoped linked runs | Path `incident_id` | `{"incident": {...}, "runs": [...]}` |
| `PATCH` | `/api/incidents/{incident_id}` | Owner / Admin | Update incident fields or linked `thread_id` | `{"title"?, "severity"?, "status"?, "description"?, "thread_id"?}` | `{"incident": {...}}` |
| `DELETE` | `/api/incidents/{incident_id}` | Owner / Admin | Delete incident | Path `incident_id` | `{"ok": true, "id": "..."}` |
| `POST` | `/api/kb/search` | User | Direct semantic search on Pinecone | `{"query"}` | `{"query", "namespace", "model", "top_k", "results": [...]}` |
| `GET` | `/api/evidence` | User | Explore citations across user-scoped runs | `?filter=all\|runbooks\|web` | `{"items": [...], "total": int}` |
| `GET` | `/api/workflow/runs` | User | List recent Self-RAG workflow runs (user-scoped) | `?limit=30` | `{"runs": [...], "model": "..."}` |
| `GET` | `/api/workflow/runs/{thread_id}` | Owner / Admin | Get workflow runs for a thread (`403` across users) | Path `thread_id` | `{"thread_id", "runs": [...], "model": "..."}` |
| `GET` | `/api/integrations` | User | Summary of 6 platform integrations | None | `{"integrations": [...]}` |
| `POST` | `/api/integrations/verify` | Admin | Run live Gemini, Pinecone & Tavily checks | None | `{"integrations": [...]}` |
| `GET` | `/api/settings` | User | Current user, preferences & server policy | None | `{"user": {...}, "settings": {...}, "policy": {...}}` |
| `PATCH` | `/api/settings` | User | Update user preferences | `{"show_verification_badges": bool}` | `{"settings": {...}}` |

### Admin User Management

| Method | Path | Auth | Purpose | Request / Params | Response Format |
|---|---|---|---|---|---|
| `GET` | `/api/users` | Admin | List team accounts (no password hashes) | None | `{"users": [...]}` |
| `PATCH` | `/api/users/{user_id}/role` | Admin | Set user role (guards last remaining admin) | `{"role": "admin"\|"analyst"}` | `{"user": {...}}` |
| `POST` | `/api/users/{user_id}/reset-link` | Admin | Generate single-use 30-min reset path | Path `user_id` | `{"email", "reset_path", "expires_at", "ttl_minutes"}` |

### HTML Screen Routes (15 Screens)

- **Public:** `/` (landing), `/login`, `/register`, `/forgot-password`, `/reset-password`
- **Protected (redirect `302` → `/login?next=...` when signed out):** `/overview`, `/command-center`, `/copilot`, `/documents`, `/knowledge-base`, `/evidence`, `/workflow`, `/audit`, `/integrations`, `/settings`

---

## Testing and Deployment

### Verified Test Results

| Verification | Command / Source | Result |
|---|---|---|
| **Offline regression suite** | `python -m unittest discover -s tests -v` | **`9/9 OK`** — covers RBAC isolation (`SEC-1`/`SEC-2`/`SEC-4`), auth rate limiting (`SEC-3`), HSTS on verified HTTPS (`SEC-5`), admin `DELETE /api/documents/{doc_id}`, `DELETE /api/incidents/{id}`, admin user management + last-admin guard, single-use reset token redaction, audit filters + CSV formula neutralization, `route_after_support` → `revise_answer`, and Tavily failure degradation |
| **Live API key check** | `python -m app.check_keys` | **3/3 `OK`** (`GEMINI_API_KEY`, `PINECONE_API_KEY`, `TAVILY_API_KEY`) |
| **Live end-to-end Self-RAG test** | `python -m app.live_test` | **`18 PASS, 0 FAIL, 0 REVIEW`** in 241s — PDF/DOCX reading, 3 `sample_docs/` uploads & Pinecone search, runbook QA, follow-up memory, SOP lookup, triage/escalation, query rewrite + Tavily fallback, small talk, unknown-system refusal, history, audit log, and cross-site upload refusal |
| **Live Pinecone re-indexing** | Isolated audit script | Verified metadata keys (`chunk`, `doc_id`, `source`, `text`, `uploaded_at`), stale chunk removal on re-upload, and clean SQLite upsert |
| **Docker hardening & persistence** | `docker build` + `docker run` | Non-root `uid=10001`, no `pip`, hidden `Server` header, `--security-opt no-new-privileges --cap-drop ALL`, `HEALTHCHECK` `healthy`, SQLite persistence across `docker restart` |
| **Static JS & CSP checks** | `node --check` + `rg` audit | 12/12 JS files syntax-valid, **0 CSP violations**, `bash -n deploy.sh` OK |
| **GitHub Actions CI** | Run [`52523816350`](https://github.com/AyushPatel9165/enterprise-incident-response/actions/runs/52523816350) (`553f057`) | **`success`** in 57s — `unittest` suite, Docker build, startup check (`/`, `/login`, `/api/health`), and GHCR push |
| **Live DigitalOcean Droplet deploy** | `./deploy.sh DROPLET_IP ...` | **Pending / NOT TESTED** — script and GHCR image are ready; live Droplet provisioning, firewall, and TLS renewal have not yet been executed in this environment |

For step-by-step manual walkthroughs, see [`TESTING_GUIDE.md`](TESTING_GUIDE.md).

### Deploy to DigitalOcean

```bash
# HTTP on port 80
./deploy.sh DROPLET_IP

# HTTPS on port 443 (Let's Encrypt IP cert, auto-renewed every 12h)
./deploy.sh DROPLET_IP https

# HTTPS with a domain name and optional expiry notification email
CERT_EMAIL=ops@example.com ./deploy.sh DROPLET_IP your-domain.com
```

`deploy.sh` preserves any existing `/opt/eir/.env` on re-runs, pulls `ghcr.io/ayushpatel9165/enterprise-incident-response:latest`, validates API keys via `app.check_keys`, starts the container with `--security-opt no-new-privileges --cap-drop ALL` and persistent volume `eir-data:/srv/data`, and sets up Let's Encrypt auto-renewal cron on HTTPS modes.

> **Firewall reminder:** Docker-published ports bypass `ufw`. Configure a **DigitalOcean Cloud Firewall** to restrict ports `80`/`443` (keeping port `80` reachable by Let's Encrypt for TLS issuance/renewal) and keep **SSH port `22`** open for Droplet Console access.

### Local Admin CLI

```bash
python -m app.manage set-role <email> admin|analyst
python -m app.manage reset-link <email>
```

---

## Security and Limitations

### Implemented Security Measures
- **Authentication & Sessions:** `scrypt` password hashing (12+ char, mixed case, digit, special char policy); opaque session tokens stored as SHA-256 hashes in SQLite (`HttpOnly`, `SameSite=Lax`, `Secure` on verified HTTPS); single-use 30-minute password reset tokens that revoke active sessions on use.
- **Authorization & Isolation:** Role-based access (`admin` vs `analyst`). Conversations, workflow runs, evidence explorer, and audit logs are scoped to the owning user for non-admins; incident edits/deletions require owner or admin; document deletion, integration verification, and user management require admin.
- **Abuse & Request Protections:** Sliding-window rate limiting (`429` + `Retry-After`) on login, register, forgot-password, and reset-password; `Origin` CSRF checks on state-changing methods; DNS-rebinding `Host` check over plain HTTP (ignoring spoofed `X-Forwarded-Proto`).
- **Browser & Output Security:** Strict `Content-Security-Policy` (`default-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'`), `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin`, `Cache-Control: no-store` on `/api/`, and `Strict-Transport-Security` on verified HTTPS. Model output and citations are HTML-escaped; CSV exports neutralize formula injection (`=`, `+`, `-`, `@`, `\t`, `\r`).
- **Upload & Extractor Isolation:** Max 20 files / 100 MB per request, 10 MB per file, 1,000,000 chars per document; path-traversal filename sanitization; PDF and DOCX parsing runs in a separate subprocess capped at 60 seconds and 512 MB with a restricted environment containing no API keys.
- **Secrets Handling:** API keys are loaded solely from backend environment variables and redacted from logs, error messages, and audit exports via `config.redact()`.
- **Container Hardening:** Runs as non-root `appuser` (`uid=10001`), removes `pip`, hides the `Server` header, caps h11 header buffers (`64 KB`), and drops Linux capabilities (`--cap-drop ALL --security-opt no-new-privileges`).

### Known Limitations
- **Prompt injection risk:** Text from uploaded documents and Tavily web results is passed to Gemini. Prompts instruct the model to ignore embedded instructions, but no prompt can guarantee immunity—always review generated commands before executing them in production.
- **External service dependencies:** Queries and uploaded documents are sent to **Google Gemini** and **Pinecone**, and fallback queries are sent to **Tavily**. Keep secrets, passwords, and tokens out of prompts and uploaded files.
- **No OCR:** Scanned or image-only PDFs are rejected (no OCR engine).
- **Document size & passwords:** Documents over 1,000,000 characters must be split; files requiring a password to open are not supported (print/copy-restricted PDFs work).
- **No built-in SMTP:** Password resets do not send emails automatically; admins generate single-use reset links via `/settings` or `python -m app.manage reset-link`.
- **Single-worker concurrency note:** With `WEB_CONCURRENCY` > 1, in-memory rate limits are per process and simultaneous messages to the same conversation can overwrite state. Keep `WEB_CONCURRENCY=1` on SQLite deployments (especially on Windows).

---

## Official Documentation Links

- [FastAPI Documentation](https://fastapi.tiangolo.com/)
- [LangGraph Documentation](https://langchain-ai.github.io/langgraph/)
- [Google Gemini API Docs](https://ai.google.dev/gemini-api/docs) · [Rate Limits](https://aistudio.google.com/rate-limit) · [Pricing](https://ai.google.dev/gemini-api/docs/pricing)
- [Pinecone Documentation](https://docs.pinecone.io/)
- [Tavily Documentation](https://docs.tavily.com/)
- [Docker Documentation](https://docs.docker.com/)
- [GitHub Actions Documentation](https://docs.github.com/en/actions)
- [DigitalOcean Cloud Firewalls](https://docs.digitalocean.com/products/networking/firewalls/) · [Let's Encrypt IP Certificates](https://letsencrypt.org/2026/03/11/shorter-certs-certbot)

---

## Project Status

| Area | Status |
|---|---|
| Core FastAPI Backend, Auth, RBAC & SQLite | Complete & Verified |
| 15-Screen Web UI (Strict CSP, Responsive) | Complete & Verified |
| LangGraph Self-RAG Workflow (Gemini + Pinecone + Tavily) | Complete & Live-Tested (`18/18 PASS`) |
| Document Ingestion (PDF/TXT/MD/DOCX + Re-indexing + Delete) | Complete & Live-Tested |
| Automated Regression Tests & GitHub Actions CI | Passing (`9/9 OK`, CI Run `52523816350`) |
| Docker Image Build & GHCR Publishing | Complete & Healthy |
| **Live DigitalOcean Production Deployment** | **Pending** (requires target Droplet & SSH access) |
