<div align="center">
<img src="docs/images/atlas-logo.png" alt="Atlas" height="90" />

# Atlas — Unified Asset Intelligence

An AI copilot for industrial asset management. Ask questions of your manuals and asset records, get cited answers, and trace failures through a knowledge graph.

[Live demo](https://atlas-panda-psi.vercel.app/)
</div>

![Ask Copilot](docs/images/screen-ask-copilot.png)

## What it does

- **Ask Copilot** — chat with your documents and records. Answers follow the conversation, cite the exact page, render tables and diagrams, and can show the model's thinking. Attach PDFs or images straight into the chat.
- **Document ingestion** — PDFs, scans and images are read in the background (native text, hosted page reader for scans and tables) and kept with their original pages.
- **Connectors** — import equipment lists, work orders and incidents from JSON, CSV, Excel or an API. Fields are mapped for you to confirm.
- **Knowledge graph** — records describing the same asset are linked; uncertain matches go to a review queue.
- **RCA** — root-cause hypotheses for a failed asset, built from incidents, dependencies and manuals.
- **Compliance** — inspection status worked out from recorded intervals, as of any date.

| Knowledge graph | Root-cause analysis |
|---|---|
| ![Graph](docs/images/screen-graph-sphere.png) | ![RCA](docs/images/screen-rca.png) |
| **Compliance** | **Connectors** |
| ![Compliance](docs/images/screen-compliance.png) | ![Connectors](docs/images/screen-connectors.png) |

## Stack

FastAPI · LangGraph (durable runs, Postgres checkpoints) · PostgreSQL + pgvector · React 19 + Vite + Tailwind · NVIDIA NIM and Google Gemini (free tiers, with retries and fallback) · LangSmith tracing.

## Run locally

Prerequisites: Python 3.13, Node.js 22, Docker. Copy `backend/.env.example` to `backend/.env` and add your NVIDIA and Gemini keys.

```powershell
py -3.13 -m venv backend/.venv
backend/.venv/Scripts/python.exe -m pip install -r backend/requirements.txt
backend/.venv/Scripts/python.exe backend/manage.py check
backend/.venv/Scripts/python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8001 --workers 1
```

```powershell
cd frontend
npm ci
npm run dev -- --host 127.0.0.1 --port 5173
```

Open http://localhost:5173. Database setup, deployment and configuration are in [docs/OPERATIONS.md](docs/OPERATIONS.md).

## Docs

[Product](docs/PRODUCT.md) · [System design](docs/SYSTEM.md) · [Operations](docs/OPERATIONS.md) · [Evaluation](docs/EVALUATION.md) · [Architecture notes](docs/architecture/README.md)

## Limits

Answers come only from uploaded documents and synced records; there is no web search. RCA produces hypotheses and compliance checks recorded obligations — neither certifies safety or legal compliance.

Built by Arnav Bhatia, with the interface from [Sukhesh's Atlas repository](https://github.com/Sukhesh-Garg07/Atlas_project). UCS503P Software Engineering project, Thapar Institute. [MIT licence](LICENSE).
