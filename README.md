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

## Run locally

Prerequisites: Python 3.13, Node.js 22 and Docker Desktop.

1. Copy `backend/.env.example` to `backend/.env` and set `NVIDIA_API_KEY` and `GEMINI_API_KEY`. The database settings already match step 2. Copy `frontend/.env.example` to `frontend/.env`.
2. Start PostgreSQL with pgvector (port 5434; the schema is applied on first start):

```powershell
docker compose --env-file backend/.env -f deploy/compose.local.yml up -d --wait
```

3. Install and start the backend:

```powershell
py -3.13 -m venv backend/.venv
backend/.venv/Scripts/python.exe -m pip install -r backend/requirements.txt
backend/.venv/Scripts/python.exe backend/manage.py upgrade
backend/.venv/Scripts/python.exe backend/manage.py check
backend/.venv/Scripts/python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8001 --workers 1
```

4. In a second terminal, start the frontend:

```powershell
cd frontend
npm ci
npm run dev -- --host 127.0.0.1 --port 5173
```

Open **http://localhost:5173** (use `localhost`, not `127.0.0.1`, or the browser blocks API calls). More options are in [docs/OPERATIONS.md](docs/OPERATIONS.md).

## Docs

[Product](docs/PRODUCT.md) · [System design](docs/SYSTEM.md) · [Operations](docs/OPERATIONS.md) · [Evaluation](docs/EVALUATION.md) · [Architecture notes](docs/architecture/README.md)

## Limits

Answers come only from uploaded documents and synced records; there is no web search. RCA produces hypotheses and compliance checks recorded obligations — neither certifies safety or legal compliance.

Built by Arnav Bhatia, with the interface from [Sukhesh's Atlas repository](https://github.com/Sukhesh-Garg07/Atlas_project). UCS503P Software Engineering project, Thapar Institute. [MIT licence](LICENSE).
