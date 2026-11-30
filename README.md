# Atlas — Unified Asset Intelligence

An AI copilot for industrial asset management. Ask questions of your manuals and asset records, get cited answers, and trace failures through a knowledge graph. Runs locally.

![Atlas landing page](docs/images/screen-landing.png)

## What it does

- **Ask Copilot** — chat with your documents and records. Answers follow the conversation, cite the exact page, render tables and diagrams, and can show the model's thinking. Attach PDFs or images straight into the chat.
- **Documents** — PDFs, scans and images are read in the background and kept with their original pages.
- **Connectors** — import equipment lists, work orders and incidents from JSON, CSV, Excel or an API.
- **Knowledge graph** — records describing the same asset are linked; uncertain matches go to a review queue.
- **RCA** — root-cause hypotheses for a failed asset, from its incidents, dependencies and manuals.
- **Compliance** — inspection status from recorded intervals, as of any date.

![Ask Copilot](docs/images/screen-ask-copilot.png)

| Documents | Root-cause analysis |
|---|---|
| ![Documents](docs/images/screen-documents.png) | ![RCA](docs/images/screen-rca.png) |
| **Compliance** | **Connectors** |
| ![Compliance](docs/images/screen-compliance.png) | ![Connectors](docs/images/screen-connectors.png) |

![How the knowledge graph connects](docs/images/screen-landing-graph.png)

## Stack

FastAPI · LangGraph (durable runs, Postgres checkpoints) · PostgreSQL + pgvector · React 19 + Vite + Tailwind · NVIDIA NIM and Google Gemini free tiers, with retries and fallback · LangSmith tracing.

## Run Atlas

Atlas has two parts: a static frontend and a backend with its PostgreSQL database. You can use a hosted frontend and run only the backend, or run everything on your own machine. Either way you bring your own free API keys; your documents and records stay in your backend's database, and nothing is sent anywhere except to the model providers you configure.

### Requirements

| | Minimum | Recommended |
|---|---|---|
| Python | 3.13 | 3.13 |
| Node.js | 22.12+ (22.x), only to build or run the frontend yourself | 22.x |
| Docker | for the database, or any PostgreSQL 16 with pgvector | Docker Desktop |
| RAM | 8 GB (no local Docling) | 16 GB |
| Disk | 2 GB free, plus your documents | 10 GB |
| API keys | NVIDIA NIM (free) | NVIDIA NIM and Google AI Studio (both free) |

### 1. Get API keys (free)

- **NVIDIA NIM** — https://build.nvidia.com → API Keys. Chat, embeddings, reranking and hosted page extraction.
- **Google AI Studio** — https://aistudio.google.com/apikey. Fallback, routing/checks and visual-page models.

Both go in `backend/.env` only. Never put a key in `frontend/.env` or any `VITE_*` variable: those are baked into the public bundle.

### 2. Run the backend (pick one)

First copy the settings file and fill in your keys (the database values already match the local database below):

```powershell
Copy-Item backend/.env.example backend/.env   # then edit: NVIDIA_API_KEY, GEMINI_API_KEY
```

**A. Local development** — database in Docker, backend from source:

```powershell
docker compose --env-file backend/.env -f deploy/compose.local.yml up -d --wait
py -3.13 -m venv backend/.venv
backend/.venv/Scripts/python.exe -m pip install -r backend/requirements.txt
backend/.venv/Scripts/python.exe backend/manage.py upgrade
backend/.venv/Scripts/python.exe backend/manage.py check
backend/.venv/Scripts/python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8001 --workers 1
```

Exactly one worker: a single process owns background jobs and rate limits. For a text-only install use `backend/requirements-slim.txt` instead of `requirements.txt` (selectable text and records; no OCR).

**B. Docker** — database and backend as containers on one machine. The backend container joins the database's Compose network, so its `DATABASE_URL` uses the service name `db`:

```powershell
docker compose --env-file backend/.env -f deploy/compose.local.yml up -d --wait
docker build -t atlas-backend .
docker run --rm --network atlas-local_default --env-file backend/.env -e DATABASE_URL=postgresql://postgres:atlas_local_dev@db:5432/atlas atlas-backend python manage.py upgrade
docker run -d --name atlas-backend --network atlas-local_default --env-file backend/.env -e PORT=8001 -e DATABASE_URL=postgresql://postgres:atlas_local_dev@db:5432/atlas -p 127.0.0.1:8001:8001 atlas-backend
```

Use the password from your `backend/.env` in both `DATABASE_URL` values. Check http://localhost:8001/api/health.

**C. Hosted backend (always-on VM)** — the Compose stack in `deploy/docker-compose.yml` runs the backend behind a Caddy HTTPS login and serves its own copy of the frontend on the same origin:

```powershell
# On the VM, with backend/.env filled in and DOMAIN set (see docs/OPERATIONS.md):
docker compose --env-file backend/.env -f deploy/docker-compose.yml up -d --build
```

Use this when you want one private hosted copy. The backend port is not published; sign in through Caddy.

### 3. Frontend (pick one)

**Hosted on Cloudflare Pages (free)** — one public copy serves every visitor; each visitor runs their own backend (option A or B above):

1. In Cloudflare Pages, connect this repository. Root directory `frontend`, build command `npm run build`, output directory `dist`. Optionally set `VITE_API_URL` in the build settings to a public backend URL; otherwise the default `http://localhost:8001` is baked in.
2. Open your `*.pages.dev` URL. In the sidebar under **Backend**, set your backend's address. The choice is kept in your browser only, and the sidebar shows whether the backend is connected.
3. In `backend/.env`, set `FRONTEND_ORIGIN` to the exact pages.dev URL (no trailing slash) and restart the backend.

With a local backend, open the page in a browser on the same machine: local mode only accepts loopback clients.

**What you see before a backend is connected (demo mode).** The frontend bundles the Riverbend seed data (the same records `demo/seed_data.py` loads). When no backend is reachable, every page shows that sample data — overview, assets, knowledge graph, documents, connectors, review queue, a sample conversation and sample RCA/compliance history — under a "Demo mode — seed data" banner. Nothing is configured yet and nothing you do is saved: uploads, chat, syncs and review decisions are refused with a message. To use your own data, run a backend (option A or B above), set its address in the sidebar under **Backend**, and set `FRONTEND_ORIGIN` on the backend as in step 3 above. The banner disappears on the first successful response and the pages show your data instead. If the backend answers but reports a problem (health 503), the real error is shown and no sample data is substituted — fix the backend, then reload.

**Local** — build and serve it yourself:

```powershell
Copy-Item frontend/.env.example frontend/.env
cd frontend
npm ci
npm run dev -- --host 127.0.0.1 --port 5173
```

Open **http://localhost:5173**.

### 4. Demo data (optional)

With the backend running, load the fictional Riverbend plant. `reset_data.py` deletes **all** Atlas data and asks first:

```powershell
backend/.venv/Scripts/python.exe demo/reset_data.py
backend/.venv/Scripts/python.exe demo/seed_data.py
```

The seed creates seven connectors and uploads four PDFs from `demo/data/` (it uses your model keys, so the backend needs network access). Files in `demo/data/extra` and `demo/data/images` are for live uploads.

### Docling (optional OCR and layout)

- **Off (default).** Scanned, table, figure and OCR-layer pages are read by hosted NVIDIA Parse/OCR v2 (`DOCUMENT_EXTRACTION_ENABLED`, needs the NVIDIA key). Selectable-text PDFs and records work fully. If hosted extraction is also off, image-only pages fail visibly and only native text is indexed.
- **GitHub Codespace (recommended for heavy OCR).** Run `deploy/setup-docling-codespace.sh`, then set `REMOTE_PARSER_CODESPACE` in `backend/.env`. No local RAM cost. See [docs/OPERATIONS.md](docs/OPERATIONS.md), "Remote parsing for uploads".
- **Local.** Install `backend/requirements-docling.txt` and set `DOCLING_ENABLED=true`. Needs several GB of RAM; keep it off on small laptops.

More detail is in [docs/OPERATIONS.md](docs/OPERATIONS.md).

UCS503P Software Engineering project, Thapar Institute. [MIT licence](LICENSE).
