# Enterprise Incident Response

An AI copilot that investigates cloud incidents and recommends troubleshooting steps. It runs a LangGraph **Self-RAG** workflow over your private runbooks, SOPs and postmortems, and falls back to **Tavily** web search when they are not enough.

## Features
- Incident Command Center web UI: chat, document upload, conversation history, evidence and sources
- Upload runbooks, SOPs, guides and postmortems (PDF, TXT, MD, DOCX)
- Self-RAG: retrieval decision, document relevance grading, query rewriting, grounding check (IsSUP), usefulness check (IsUSE) and answer revision
- Web search fallback; if no reliable evidence exists, it says so instead of guessing
- Persistent conversation memory with LangGraph SQLite checkpoints
- Audit log of queries, sources and actions
- Docker image for a DigitalOcean Droplet

## Workflow
```
Question
 └─ Contextualize follow-up (conversation memory)
     └─ Decide retrieval ──(no private KB needed)──────────────────┐
         └─ Pinecone search → Grade relevance                      │
             ├─ relevant ──────────────────────────────────────────┤
             └─ not relevant → Rewrite query → search again (max 2)│
                  still insufficient → Tavily → Grade web evidence │
                       ├─ good ────────────────────────────────────┤
                       └─ bad (answer says so, no guessing) ───────┤
                                                                   ▼
                              Generate answer → IsSUP → IsUSE → Final answer + sources
                                    ▲              │       │
                                    └── Revise ◄───┴───────┘ (max 2)
```

## Tech stack
LangGraph · Google Gemini (`gemini-3.5-flash-lite`, `gemini-embedding-2`) · Pinecone · Tavily · FastAPI · HTML, CSS, JavaScript · SQLite · Docker

> The original design names OpenAI: GPT-5 Mini and `text-embedding-3-large`. This project uses Google Gemini instead, because Gemini has a free tier (and OpenAI [shut down GPT-5 Mini on 11 December 2026](https://developers.openai.com/api/docs/deprecations)). The workflow and the 3,072-dimension embeddings are the same.

## Gemini free tier
- Create the key at [Google AI Studio](https://aistudio.google.com/apikey); no card is needed.
- Google [uses free-tier content to improve its products](https://ai.google.dev/gemini-api/docs/pricing), so do not upload real company runbooks or secrets on a free key.
- Limits are per project and change over time; see yours at [aistudio.google.com/rate-limit](https://aistudio.google.com/rate-limit). In December 2026 they were about 15 requests a minute and 500 a day for the model, and 100 text chunks a minute and 1,000 a day for embeddings.
- One question makes about 5 model calls, so expect about 3 questions a minute and 100 a day. At the per-minute limit the app waits and carries on; at the daily limit it says so. The daily limit resets at midnight US Pacific time.

## Run locally
Tested with Python 3.13, 3.14 and 3.15 on Linux and Windows.

```bash
git clone https://github.com/AyushPatel9165/enterprise-incident-response.git
cd enterprise-incident-response
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
# add your Gemini, Pinecone and Tavily API keys to .env
python -m app.check_keys           # each of the three lines should say OK
python -m app.live_test            # optional: tests everything end to end with your keys
uvicorn app.main:app
```

Open http://localhost:8000, upload the files in `sample_docs/`, then ask a question.

`app.live_test` uploads the sample documents and asks one question for each path of the workflow. It takes about 5 minutes and about 50 of the free daily model requests, and saves the results to `live_test_report.txt` (without keys). Its documents and conversations stay in the app.

The app creates the Pinecone index on first use. **Do not create it by hand in the Pinecone console**: console-made indexes can use Pinecone's document schema, which rejects these uploads.

## Settings (`.env`)
Only the three API keys are needed; every other setting has a default. Write values without quotes: Docker's `--env-file` treats quotes as part of the value.

| Variable | Default | Notes |
|---|---|---|
| `GEMINI_API_KEY` | | required ([Google AI Studio](https://aistudio.google.com/apikey)) |
| `PINECONE_API_KEY` | | required |
| `TAVILY_API_KEY` | | needed for web search fallback |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | |
| `PINECONE_INDEX` | `enterprise-incident-response` | |
| `PINECONE_CLOUD` / `PINECONE_REGION` | `aws` / `us-east-1` | |
| `MAX_QUERY_RETRIES` | `2` | query rewrites before web search |
| `MAX_REVISIONS` | `2` | answer revisions |
| `TOP_K` | `5` | passages or web results per search |
| `MAX_UPLOAD_MB` | `10` | per file |
| `DATA_DIR` | `./data` | SQLite database |
| `WEB_CONCURRENCY` | `1` | app processes in Docker (a uvicorn setting); raise it on a bigger Droplet. Keep it at 1 when running directly on Windows, where uvicorn's multi-process mode can leave requests hanging |

## API
| Method | Path | Purpose |
|---|---|---|
| POST | `/api/chat` | `{"message": "...", "thread_id": "optional"}` → answer, sources, checks, steps |
| POST | `/api/upload` | multipart field `files` |
| GET | `/api/documents` | uploaded documents |
| GET | `/api/history` | conversations; add `?thread_id=...` for one conversation's messages |
| GET | `/api/audit?limit=100` | audit log |

Interactive API docs are at `/docs`.

## Security
- **Authentication built in:** scrypt password hashing (12+ char policy), SHA-256 hashed server-side SQLite sessions (`HttpOnly`, `SameSite=Lax`, `Secure` over HTTPS), single-use password reset tokens (`30 min` TTL). The first registered account becomes `admin`; subsequent accounts start as `analyst`. Promote roles or generate a local reset link (no SMTP needed) with `python -m app.manage set-role <email> admin` or `python -m app.manage reset-link <email>`.
- Requests sent from other websites are refused (`Origin` check).
- Over plain HTTP the app answers only to `localhost`, IP addresses and computer names, so another website cannot read it through your browser (DNS rebinding). With a domain name, use HTTPS.
- One upload takes at most 20 files and 100 MB in total, 10 MB per file. A document can have up to 1,000,000 characters (about 400 pages).
- PDF and DOCX files are read in a separate process limited to 60 seconds and 512 MB, so a crafted file cannot crash the app. That process gets no API keys.
- Browser security headers (`Content-Security-Policy: default-src 'self'`); model output and web results are shown as escaped text, never raw HTML.
- API keys are masked in error messages, the audit log and the server log.
- The Docker image refuses request headers over 64 KB and the commands below drop all container privileges.

What it cannot do:
- Text in uploaded documents and web results goes to the model. The prompts tell it to ignore instructions in that text, but no prompt can guarantee that, so read commands before running them.
- Whatever you type or upload is sent to Gemini and Pinecone, and a question the runbooks cannot answer is also sent to Tavily. Keep passwords and tokens out.

## Docker
Every push to `main` builds the image with GitHub Actions (`.github/workflows/docker.yml`), checks that the container starts, and publishes `ghcr.io/ayushpatel9165/enterprise-incident-response:latest`.

```bash
docker run -d --name eir --restart unless-stopped --env-file .env \
  --security-opt no-new-privileges --cap-drop ALL --log-opt max-size=10m --log-opt max-file=3 \
  -p 80:8000 -v eir-data:/srv/data ghcr.io/ayushpatel9165/enterprise-incident-response
```
To build it yourself instead: `docker build -t enterprise-incident-response .`

The `eir-data` volume keeps memory and audit logs across restarts.

## Deploy on DigitalOcean
> **Security:** the app includes login and role-based access, and you should still restrict port 80/443 with a DigitalOcean Cloud Firewall (e.g., to your IP/VPN or use HTTPS); `ufw` on the Droplet is not enough, because ports published by Docker bypass it. Leave SSH (port 22) reachable, or the [Droplet Console](https://docs.digitalocean.com/products/droplets/how-to/connect-with-console/) stops working.

Quick script from your computer (preserves any existing `.env` on the Droplet on re-runs):
```bash
./deploy.sh DROPLET_IP                  # HTTP on port 80
./deploy.sh DROPLET_IP https            # HTTPS on port 443 (Let's Encrypt IP cert, auto-renewed)
./deploy.sh DROPLET_IP your-domain.com  # HTTPS on port 443 (Let's Encrypt domain cert, auto-renewed)
```

Or run manually on the Droplet:
1. Create a Droplet from the **Docker on Ubuntu** Marketplace image.
2. On the Droplet, create `.env` (`nano .env`, same names as `.env.example`), check the keys with `docker run --rm --env-file .env ghcr.io/ayushpatel9165/enterprise-incident-response python -m app.check_keys`, then run the `docker run` command from the Docker section. To test everything there end to end (optional): `docker run --rm --env-file .env -v eir-data:/srv/data ghcr.io/ayushpatel9165/enterprise-incident-response python -m app.live_test`.
3. Open `http://DROPLET_IP`. The Droplet has its own database, so upload your documents there too; with the same Pinecone index, files with the same name replace the earlier copies.

After editing `.env`, or to update to a newer image: `docker pull ghcr.io/ayushpatel9165/enterprise-incident-response`, then `docker rm -f eir`, then run the same command again (`docker restart` does not reload `.env`).

### HTTPS on port 443
[Let's Encrypt](https://letsencrypt.org/2026/03/11/shorter-certs-certbot) issues free certificates for a Droplet's IP address as well as for a domain; running certbot with these options accepts its [terms](https://letsencrypt.org/repository/). Port 80 must be open to the internet while the certificate is issued **and at every renewal** (only certbot listens there; the app is on 443).

Run on the Droplet, in the folder that has `.env`:
```bash
docker rm -f eir
docker run --rm -p 80:80 -v /etc/letsencrypt:/etc/letsencrypt certbot/certbot certonly --standalone \
  --agree-tos --register-unsafely-without-email --cert-name eir \
  --preferred-profile shortlived --ip-address DROPLET_IP      # with a domain, use instead: -d your-domain.com
mkdir -p /opt/eir-certs
cp -L /etc/letsencrypt/live/eir/{fullchain,privkey}.pem /opt/eir-certs/ && chown -R 10001 /opt/eir-certs
docker run -d --name eir --restart unless-stopped --env-file .env \
  --security-opt no-new-privileges --cap-drop ALL --log-opt max-size=10m --log-opt max-file=3 \
  -v eir-data:/srv/data -v /opt/eir-certs:/certs:ro -p 443:8443 ghcr.io/ayushpatel9165/enterprise-incident-response \
  uvicorn app.main:app --host 0.0.0.0 --port 8443 \
  --ssl-keyfile /certs/privkey.pem --ssl-certfile /certs/fullchain.pem
```
A certificate for an IP address lasts 6 days, so renew automatically: run `nano /etc/cron.d/eir-cert` and add this single line.
```
17 */12 * * * root docker run --rm -p 80:80 -v /etc/letsencrypt:/etc/letsencrypt certbot/certbot renew -q; cmp -s /etc/letsencrypt/live/eir/fullchain.pem /opt/eir-certs/fullchain.pem || { cp -L /etc/letsencrypt/live/eir/fullchain.pem /etc/letsencrypt/live/eir/privkey.pem /opt/eir-certs/; chown -R 10001 /opt/eir-certs; docker restart eir; }
```
To update the app or reload `.env` later, run `docker rm -f eir` and then the last `docker run` command again.

## Project structure
```
app/main.py        FastAPI: chat, upload, documents, history, audit APIs
app/graph.py       LangGraph Self-RAG workflow
app/ingestion.py   load → chunk (1,000 / 200) → embed → Pinecone
app/extract.py     reads PDF and DOCX in a separate, limited process
app/security.py    blocks cross-site requests and oversized requests; security headers
app/memory.py      SQLite: checkpoints, documents, audit log
app/services.py    Gemini, Pinecone and Tavily calls
app/check_keys.py  checks the three keys against the real services
app/live_test.py   end-to-end test with the real services
app/config.py      settings
static/            Incident Command Center UI
sample_docs/       demo runbook, SOP and postmortem
deploy.sh          DigitalOcean Droplet deploy script (HTTP/HTTPS + auto-renew)
TESTING_GUIDE.md   end-to-end testing checklist
.github/workflows/ build the Docker image, check it starts, push it
```

## Limitations
- Scanned or image-only PDFs are not supported (no OCR).
- Documents over 1,000,000 characters must be split.
- Files that need a password to open are not supported. PDFs that only restrict printing or copying work.
- With `WEB_CONCURRENCY` above 1, two messages sent to the same conversation at the same moment can overwrite each other.
