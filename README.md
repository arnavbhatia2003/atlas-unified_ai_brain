<div align="center">
<img src="docs/images/atlas-logo.png" alt="Atlas" height="90" />

# Atlas — Unified Asset Intelligence

Source-backed questions over manuals, asset records and an evidence graph.
</div>

Atlas is a software engineering application in active development. Industrial chatbot acceptance is incomplete. It accepts manuals and structured records, proposes shared asset identities, and supports document questions, root-cause hypotheses and recorded compliance checks.

The chatbot answers from uploaded or synced evidence. It has no web search. NVIDIA is the default hosted provider. The opt-in AI Studio chat integration, NVIDIA embeddings and reranking need network access and valid account quota.

## Start here

| Guide | Contents |
|---|---|
| [Product requirements](docs/PRODUCT.md) | Problem, users, requirements, acceptance and limits. |
| [System design](docs/SYSTEM.md) | Components, data flow, storage model, trust boundaries and design decisions. |
| [Operations](docs/OPERATIONS.md) | Local database, environment files, key rotation, development and deployment. |
| [Evaluation](docs/EVALUATION.md) | Teacher-selected manuals, frozen cases, all results and human scoring. |
| [Audit](docs/AUDIT.md) | Fixed defects, remaining risks and verification evidence. |

[AGENTS.md](AGENTS.md) holds project memory and rules for future coding agents.
[TASKS.md](TASKS.md) is the current execution checklist, with demo blockers, acceptance evidence and later industrial/deployment work.
These five guides describe the current contract. Older architecture notes, screenshots and acceptance JSON files remain historical evidence; they are not current accuracy claims.

For component planning, see [industry practices](docs/INDUSTRY_PRACTICES.md): documented deployments, peer-reviewed research, development tools, monitoring and tests mapped to Atlas.
The [engineering reading review](docs/INDUSTRY_PRACTICES.md#10-engineering-reading-review) records selected pages from the supplied books, primary-source findings, corrections and the implementation decisions.

To understand the approach, read Product requirements, then System design, then Evaluation.
For the current examination work, begin with [the manual workflow and delivery gates](docs/SYSTEM.md#read-this-first-the-manual-examination-path). It explains direct Gemini PDFs, the optional role of Docling, the current gaps and the order of repairs.
Start optimisation with the [stage-by-stage plan](docs/SYSTEM.md#where-optimisation-starts) and [baseline comparison protocol](docs/EVALUATION.md#compare-a-baseline-and-a-candidate).
Research-derived targets and pending changes are marked separately from implemented behavior.

For a code change, read AGENTS.md, check the open Audit item, and use System design to find its owner.
Write the failure case with Evaluation before changing behavior. Use Operations for commands and environments.
Update the affected guide with the result and its limits; keep experiments under the ignored evaluation-results directory.
The [developer tools and skills guide](docs/OPERATIONS.md#developer-tools-and-skills) explains which research, architecture and evaluation tools to use, and when to leave them idle.
The repo skill `$atlas-tools` routes Context7, Ponytail and relevant installed marketplace plugins alongside the research and evaluation tools. Its [SessionStart hook](.codex/hooks.json) requires Codex's review of each changed definition before automatic use. The [API-offer review](docs/INDUSTRY_PRACTICES.md#11-other-hosted-api-offers--reviewed-29-october-2026) separates free quotas, trials and student credits from tested model quality.

The guides use short sentences, active voice and consistent terms, informed by [ASD-STE100](https://www.asd-ste100.org/assets/files/ASD-STE100_ISSUE9.pdf). No STE certification or measured compliance percentage is claimed.

## Local start

Prerequisites: Python 3.13, Node.js 22.12 or later in the 22.x line, and Docker Desktop with Linux containers.
Follow [Operations](docs/OPERATIONS.md) to create backend/.env and frontend/.env without replacing existing credentials.
New local Compose databases use port 5434; this checkout retains its existing database in supabase-db on 5433. Keep its existing DATABASE_URL and data. The backend uses 8001; the frontend uses 5173. The commands below start this checkout; use Operations for a new database and its schema setup.

```powershell
docker start supabase-db
py -3.13 -m venv backend/.venv
backend/.venv/Scripts/python.exe -m pip install -r backend/requirements.txt
backend/.venv/Scripts/python.exe backend/manage.py check
backend/.venv/Scripts/python.exe backend/manage.py check-model
backend/.venv/Scripts/python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8001 --workers 1 --no-proxy-headers
```

In a second terminal:

```powershell
Set-Location frontend
npm ci
npm run dev -- --host 127.0.0.1 --port 5173
```

Open http://localhost:5173. Upload manuals in Workflows → Documents. Import JSON, CSV or XLSX records in Connectors, review them, then sync.
Uploads, answers, RCA and compliance run in the background. You can leave a page or refresh; the sidebar Activity panel lists active runs and reopens them. Ask Copilot keeps conversations, with Stop and Retry on each turn.
The API connector accepts a public JSON GET response. It does not implement vendor authentication or pagination.
PDF questions do not require installed-asset extraction. The experimental Gemini original-page path can inspect explicitly selected scans and diagrams without Docling. Remote OCR integration and full visual-answer acceptance remain incomplete; keep Docling disabled on this laptop.

## Quality and limits

Run the backend tests and frontend lint/build as described in Operations. Unit tests disable hosted AI calls and external tracing.
For real answer evaluation, use teacher-authored cases with backend/evaluate.py and inspect every cited page.
A passing test suite, valid citation or matching quote does not prove answer correctness.
Known-document demo scripts remain regression tools, not a blind benchmark.
The latest full offline run passed 584 backend tests with hosted models and tracing disabled. T21's finite failure matrix passed; repeated app startup and failure cleanup preserve the worker/database lifecycle. Google and NVIDIA inference in chat and upload jobs has durable operation caps, including embedding/rerank batches. Upload recovery retains prior job usage; budget/deadline failure keeps originals/passages and retry input. Both providers reserve known overview rewrites and mandatory checks together. Direct record publication, RCA and compliance have guards; idle startup makes no model/parser warm-up request. This checkout's ledger upgrade and readiness passed with existing counts/source digests preserved; other installations need the [additive upgrade](docs/OPERATIONS.md#application-inference-budget). Full advance planning and live acceptance remain open. Standalone diagnostics own separate evaluation budgets. First-request cold latency, model quality and account allowance require separate measurements.

The retained eight-PDF diagnostic covers 525 pages with native-only warnings. Explicit corpus/page selection, original visual evidence and local Gemini budget guards are implemented. One scanned NASA answer completed with source checks in 231.834 seconds and scored reference-based Ragas factual F1 1.0; the Pico question still failed before publication. These agent-reviewed development results are not calibrated accuracy or full demo acceptance. Browser multipart upload, limits, duplicates, reconnect, cancellation, retry and abrupt-backend-restart checks passed locally with hosted methods blocked. Native-only progress now says OCR is disabled. This does not establish live answer quality. Both Codespace replays recovered omitted OCR labels from the frozen NASA scan. The parser still needs an authenticated upload connection. See [the current audit](docs/AUDIT.md) before the examination.

T02 has 26 source-reviewed development cases across 15 categories. An explicit Flash-Lite candidate ran all cases: twenty model responses, two guards and four visual-capability errors in the current integration. Source review found missing prerequisites/qualifications; the ESD control-character defect has a verified repair and separate rerun. The saved NVIDIA runtime is unchanged. Follow TASKS.md's active gates and [the coverage limits](docs/EVALUATION.md#t02-source-review-coverage). The [local Ragas result view](docs/OPERATIONS.md#inspect-existing-ragas-results) shows every outcome and the measured answer scores without making model calls. These are development diagnostics, not calibrated accuracy or teacher acceptance.

Run this version on localhost or through the configured authenticated gateway. Hosted Compose serves the interface and API through an authenticated HTTPS gateway. It is a shared workspace, with no tenant isolation.
Use one backend process. Postgres retains upload jobs and events; interrupted jobs resume after restart. RCA produces hypotheses; compliance checks records and does not certify legal compliance.
See the audit for the remaining work before industrial deployment.

## Repository

- backend/: FastAPI, PostgreSQL/pgvector, LangGraph workflows, parsers, tests and evaluation.
- frontend/: React, TypeScript and Vite.
- deploy/: local database and existing VM deployment configuration.
- demo/: labelled demonstration data and historical walkthroughs.
- docs/: the current guides plus historical evidence.

This repository combines the backend and prior documentation from [Arnav's Atlas repository](https://github.com/arnavbhatia2003/atlas-unified_ai_brain) with the interface from [Sukhesh's Atlas repository](https://github.com/Sukhesh-Garg07/Atlas_project).
Work remains in the existing checkout. New commits use the configured author, arnavbhatia2003 <bhatiaarnav03@gmail.com>.

[MIT licence](LICENSE).
