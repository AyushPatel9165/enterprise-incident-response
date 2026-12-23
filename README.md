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
LangGraph · OpenAI (`gpt-5.4-mini`, `text-embedding-3-large`) · Pinecone · Tavily · FastAPI · HTML, CSS, JavaScript · SQLite · Docker

> The original design names GPT-5 Mini, which OpenAI [shut down on 11 December 2026](https://developers.openai.com/api/docs/deprecations). Set `OPENAI_MODEL` to use a different model.

## Run locally
Tested with Python 3.13, 3.14 and 3.15.

```bash
git clone https://github.com/AyushPatel9165/enterprise-incident-response.git
cd enterprise-incident-response
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
# add your OpenAI, Pinecone and Tavily API keys to .env
uvicorn app.main:app
```

Open http://localhost:8000, upload the files in `sample_docs/`, then ask a question.

The app creates the Pinecone index on first use. **Do not create it by hand in the Pinecone console**: console-made indexes can use Pinecone's document schema, which rejects these uploads.

## Settings (`.env`)
Write values without quotes: Docker's `--env-file` treats quotes as part of the value.

| Variable | Default | Notes |
|---|---|---|
| `OPENAI_API_KEY` | | required (the account needs API credit) |
| `PINECONE_API_KEY` | | required |
| `TAVILY_API_KEY` | | needed for web search fallback |
| `OPENAI_MODEL` | `gpt-5.4-mini` | |
| `PINECONE_INDEX` | `enterprise-incident-response` | |
| `PINECONE_CLOUD` / `PINECONE_REGION` | `aws` / `us-east-1` | |
| `MAX_QUERY_RETRIES` | `2` | query rewrites before web search |
| `MAX_REVISIONS` | `2` | answer revisions |
| `TOP_K` | `5` | passages or web results per search |
| `MAX_UPLOAD_MB` | `10` | per file |
| `DATA_DIR` | `./data` | SQLite database |

## API
| Method | Path | Purpose |
|---|---|---|
| POST | `/api/chat` | `{"message": "...", "thread_id": "optional"}` → answer, sources, checks, steps |
| POST | `/api/upload` | multipart field `files` |
| GET | `/api/documents` | uploaded documents |
| GET | `/api/history` | conversations; add `?thread_id=...` for one conversation's messages |
| GET | `/api/audit?limit=100` | audit log |

Interactive API docs are at `/docs`.

## Docker
Every push to `main` builds the image with GitHub Actions (`.github/workflows/docker.yml`), checks that the container starts, and publishes `ghcr.io/ayushpatel9165/enterprise-incident-response:latest`.

```bash
docker run -d --name eir --restart unless-stopped --env-file .env \
  -p 80:8000 -v eir-data:/srv/data ghcr.io/ayushpatel9165/enterprise-incident-response
```
To build it yourself instead: `docker build -t enterprise-incident-response .`

The `eir-data` volume keeps memory and audit logs across restarts.

## Deploy on DigitalOcean
> **Security:** the design has no login. Anyone who can reach the app can use your API credit and read conversations. Allow only your IP or VPN on ports 80 and 443 with a DigitalOcean Cloud Firewall. Leave SSH (port 22) reachable, or the [Droplet Console](https://docs.digitalocean.com/products/droplets/how-to/connect-with-console/) stops working.

1. Create a Droplet from the **Docker on Ubuntu** Marketplace image.
2. On the Droplet, create `.env` (`nano .env`, same names as `.env.example`), then run the `docker run` command from the Docker section.
3. Open `http://DROPLET_IP`. The Droplet has its own database, so upload your documents there too; with the same Pinecone index, files with the same name replace the earlier copies.

After editing `.env`, or to update to a newer image: `docker pull ghcr.io/ayushpatel9165/enterprise-incident-response`, then `docker rm -f eir`, then run the same command again (`docker restart` does not reload `.env`).

### HTTPS on port 443
Point a domain at the Droplet and keep port 80 open to the internet while certbot runs.
```bash
docker rm -f eir
sudo ufw allow 80/tcp     # the "Docker on Ubuntu" Droplet firewall (UFW) blocks port 80 by default
sudo apt update && sudo apt install -y certbot
sudo certbot certonly --standalone -d your-domain.com
mkdir -p ~/certs
sudo cp -L /etc/letsencrypt/live/your-domain.com/{fullchain,privkey}.pem ~/certs/
sudo chown 10001 ~/certs/*.pem
docker run -d --name eir --restart unless-stopped --env-file .env \
  -v eir-data:/srv/data -v ~/certs:/certs:ro -p 443:8443 ghcr.io/ayushpatel9165/enterprise-incident-response \
  uvicorn app.main:app --host 0.0.0.0 --port 8443 \
  --ssl-keyfile /certs/privkey.pem --ssl-certfile /certs/fullchain.pem
```
After `sudo certbot renew` (certificates last 90 days), copy the files again and restart the container.

## Project structure
```
app/main.py        FastAPI: chat, upload, documents, history, audit APIs
app/graph.py       LangGraph Self-RAG workflow
app/ingestion.py   load → chunk (1,000 / 200) → embed → Pinecone
app/memory.py      SQLite: checkpoints, documents, audit log
app/services.py    OpenAI, Pinecone and Tavily calls
app/config.py      settings
static/            Incident Command Center UI
sample_docs/       demo runbook, SOP and postmortem
.github/workflows/ build the Docker image, check it starts, push it
```

## Limitations
- Scanned or image-only PDFs are not supported (no OCR).
- Files that need a password to open are not supported. PDFs that only restrict printing or copying work.
