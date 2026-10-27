# Local development, secrets and deployment

Reviewed: 28 October 2026. Commands below use PowerShell from the repository root.
Hosted AI needs network access. The chatbot has no web search.

## Prepare the environment

Install Python 3.13, Node.js 22.12 or later in the 22.x line, and Docker Desktop with Linux containers.
Use the checked-in npm lockfile. Python dependency files contain the current pinned environment.

Create environment files only when they do not exist:

```powershell
if (!(Test-Path backend/.env)) { Copy-Item backend/.env.example backend/.env }
if (!(Test-Path frontend/.env)) { Copy-Item frontend/.env.example frontend/.env }
```

Edit backend/.env in your editor. Never paste its contents into chat, tickets or a report.

| Setting | Purpose | Required action |
|---|---|---|
| DATABASE_URL | Direct PostgreSQL connection. | For the new local database, use port 5434 and database atlas. |
| ATLAS_DB_PASSWORD | Password used when Compose creates the local database. | Match the password in DATABASE_URL. URL-encode special characters in that URL. |
| NVIDIA_API_KEY | Hosted chat, embeddings and reranking. | Supply an active key with available quota. |
| CHAT_MODEL / CHAT_FAST_MODEL | Reasoning, answering and classification models. | Use models available to your NVIDIA account. |
| EMBEDDING_MODEL / EMBEDDING_DIM | Vector model and stored vector size. | Keep 2048 dimensions. Do not change models without reindexing. |
| EMBEDDINGS_ENABLED | Optional semantic indexing and matching. | Set false to use keyword retrieval and identifier matching. Chat still needs a model key. |
| DOCLING_ENABLED | OCR for image pages. | Use true with the full requirements. False cannot answer image-only content. |
| FRONTEND_ORIGIN | Allowed browser origin. | Use the actual frontend URL. This setting is not authentication. |
| LANGCHAIN_TRACING_V2 / LANGSMITH_TRACING | External trace export. | Keep both false unless you intend to export source text and answers. |
| VITE_API_URL | Browser's backend URL, in frontend/.env. | Use http://localhost:8001 locally. Never put a secret in VITE_* settings. |

SUPABASE_URL and SUPABASE_KEY are not needed for the direct database path.
Backend settings load backend/.env regardless of the launch folder.
Process environment values take precedence. Restart the process after changes; model clients and settings are cached.

## Start the local database

Keep an existing working database if you prefer. The following creates a separate local database on port 5434:

```powershell
docker compose --env-file backend/.env -f deploy/compose.local.yml up -d --wait
docker compose --env-file backend/.env -f deploy/compose.local.yml ps
```

The database binds to loopback. The named volume retains data across container restarts.
The first start applies backend/app/db/schema.sql. Changing POSTGRES_PASSWORD later does not change an existing database password.
Do not delete the volume to rotate a key or fix a connection string.

## Install and start the app

```powershell
py -3.13 -m venv backend/.venv
backend/.venv/Scripts/python.exe -m pip install -r backend/requirements.txt
backend/.venv/Scripts/python.exe backend/manage.py init-db
backend/.venv/Scripts/python.exe backend/manage.py check
backend/.venv/Scripts/python.exe backend/manage.py check-model
backend/.venv/Scripts/python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8001 --workers 1
```

The init command applies the schema without a reset. Back up an existing database before a schema update.
The check command tests database access, schema presence, vector support and configuration.
It does not call the model or verify credit. It never prints keys or the database URL.
The separate check-model command makes a small, real classification request and can spend credit.
It verifies the configured model's access and response contract without sending a manual.
An entry in the provider's model catalog does not prove that your account can call it.
On this account, the old nemotron-3-super-120b-a12b endpoint returned HTTP 404 during this audit.
The current example uses nemotron-3.5-super-vl-120b-a12b after a successful live contract check.
Provider access can change. Run check-model before the examination and after key rotation.

Open another terminal:

```powershell
Set-Location frontend
npm ci
npm run dev -- --host 127.0.0.1 --port 5173
```

Open http://localhost:5173. The app starts at the landing page; the dashboard is /home.
Check http://localhost:8001/api/health. Database health does not prove model availability or answer quality.
For image-only pages, confirm that the Docling check reports ready, then test a real scanned page.
OCR may download model files on first use. Cache them before the examination.

For a text-only installation, use backend/requirements-slim.txt and DOCLING_ENABLED=false.
That mode supports selectable text, structured records and hosted chat. It does not provide OCR.

### Test the built frontend

Keep the database and backend running. In the frontend folder, use the following instead of the development server:

```powershell
npm run build
npm run preview -- --host 127.0.0.1 --port 5173 --strictPort
```

Open http://localhost:5173. Upload a manual in Workflows → Documents, wait for processing, then use Ask document.
Import and sync site records through Connectors before testing asset graphs, RCA or recorded compliance.
A manual alone does not establish an installed asset or an observed failure.
The preview serves the local build; use the deployment section for a hosted release.

## Import data

- Manuals: Workflows → Documents. Upload PDF, PNG or JPEG; then select that document in Ask Copilot.
- Registers: Connectors → Add connector → Records / file. Import JSON, UTF-8 CSV or XLSX. Review the JSON, save, then sync.
- CSV/XLSX: use one header row, unique field names and stable, unique record_id values. Store serials and tags as text.
- Every ingestion path requires stable, nonempty record_id values. Missing or duplicate IDs fail before source records change.
- XLSX: use one worksheet and verified values. Formula and error cells are rejected. Export the intended sheet as CSV if necessary.
- Limits: manual upload accepts five files, 25 MB each and 50 MB total. Structured import accepts 5 MB, 10,000 rows and 128 tabular columns.
- API: supply a public HTTP(S) endpoint with a JSON array, records wrapper or supported system map. Responses are capped at 5 MB.

The API connector supports GET only. It has no vendor login, pagination or write-back.
Do not put tokens in connector URLs: endpoints appear in the UI.
Use exported records for protected vendor systems until a proper server-side adapter exists.

## Rotate credentials or recover after quota runs out

1. Create or obtain a replacement credential from the same provider account.
2. Replace NVIDIA_API_KEY in backend/.env or the deployment host's secret settings.
3. Stop and restart the backend. For containers, recreate the backend service; a restart alone can retain old environment values.
4. Run manage.py check and manage.py check-model. Ask one source-backed manual question and inspect its answer mode and cited page.
5. Revoke the old credential after the replacement works. Do not retain old keys in backup environment files.

Key rotation does not restore credit or bypass an account quota. A new key on an exhausted account can fail too.
During an outage, topic checks stop with a service message. A failed generation after retrieval produces labelled excerpts.
Do not report either outcome as a successful AI answer.

For a database password change, back up first. Change the database role password through the database administrator or provider console.
Then update DATABASE_URL and the local Compose password setting, and restart the backend.
Changing the environment file alone does not rotate the stored database password.
Do not place database passwords in shell history.

## Verify changes

### Inspect live model calls with LangSmith

Set LANGSMITH_TRACING=true and LANGCHAIN_TRACING_V2=true in backend/.env only when source-text export is intended.
Configure a LangSmith key in LANGSMITH_API_KEY or the existing LANGCHAIN_API_KEY setting, and set the project with LANGSMITH_PROJECT or LANGCHAIN_PROJECT.
Restart the backend after changes. Confirm that its chat run ID exists in LangSmith and inspect the child ChatNVIDIA calls, inputs, outputs, errors and token usage.
A tracing-enabled flag alone does not prove that export succeeded. HTTP 401/403 requires checking the credential, workspace permission and account region.
Use the provider's [tracing and region guidance](https://docs.langchain.com/langsmith/trace-with-langchain).

The current model disables thinking mode and requests answers below 180 words. A short model answer can complete quickly.
Guarded replies, greetings and computed lookups are distinct answer modes. They do not establish that an answer-generation model ran.
The app buffers generated answers until validation. When the provider delivers one content chunk, first-token time and token rate remain unavailable.
Use reported generation time, token usage and the real trace to inspect execution; response speed alone does not establish quality.

### Planned trace and release record

Status: a target for the next code pass. Existing LangSmith spans and HTTP metrics provide part of this record; complete retrieval lineage, cost accounting and stage coverage still need verification or instrumentation.
Keep LangSmith as the current backend. OTel is a possible common schema; OpenLLMetry is instrumentation; Langfuse, Phoenix and Opik are backend candidates. The [source review](INDUSTRY_PRACTICES.md#repositories-monitoring-and-source-corrections) records their current boundaries and licences.

- Link one request/task ID to classification, parsing/index version, retrieval candidates, selected context, generation, validation/retry and final answer mode.
- Record source hashes/revisions, scope, gold-case version, prompt version, requested/reported model, settings, retrieved handles/order/scores and passages actually supplied. Keep generated context labelled as derived.
- Record failures and each retry, stage/total duration, provider-reported token usage and cost where available. Missing usage or cost remains unknown. A fast guard reply and a validated model answer are separate outcomes.
- Pin a convention/instrumentation version if OTel is added. GenAI conventions remain in development; avoid silently mixing attribute versions or duplicate automatic/manual spans.
- Keep secret redaction, evidence permissions, retention and content-export controls explicit. Trace observable calls and outputs; do not require hidden model reasoning. Provider errors, invalid citations, fallback and false refusals need review alongside latency.

Bind a release record to the Git revision, corpus/parse/index versions, prompt/model settings, evaluation report and known failures.
After a key/model/index change, check startup and trace export with a representative case, then inspect the stored child model span. Preserve the earlier run for comparison.

### Routine checks

```powershell
Push-Location backend
.venv/Scripts/python.exe -m pytest -q -rs
Pop-Location
Push-Location frontend
npm run lint
npm run build
Pop-Location
```

Tests disable hosted models and tracing. Database tests use transactions and report unavailable databases as skipped tests.
Use a separate test database. CI creates its own database; a local run must not mistake skips for passes.
Use EVALUATION.md for real model checks. Those checks send selected source text to the provider and can spend credit.

## Deployment and recovery

The current app has no login or tenant isolation. Run the examination on localhost or behind an authenticated private gateway.
Do not expose an unrestricted public API with private manuals or a funded model key.
Use one backend worker and one replica because jobs and ingestion locks are held in memory.
The full Dockerfile includes OCR dependencies; Dockerfile.slim does not.
Set secrets in the host's environment settings. Set FRONTEND_ORIGIN to the browser origin.
Set VITE_API_URL before building the frontend; Vite embeds it into the build.

For the existing VM Compose deployment, recreate backend after a secret change:

```powershell
docker compose -f deploy/docker-compose.yml up -d --build --force-recreate backend
```

Apply the database schema on the target before startup. Retain and back up PostgreSQL data.
Original files live in the database, so a backup must include document_parses, not only graph tables.
Use pg_dump in custom format and pg_restore into a separate database to verify recovery.
With local Compose, use docker compose exec -T db pg_dump -U postgres -d atlas -Fc -f /tmp/atlas.dump,
then docker compose cp db:/tmp/atlas.dump to copy it to a protected local path. Supply the same Compose and environment file flags.
Do not pipe a binary backup through Windows PowerShell text redirection.

After restart, interrupted in-memory jobs are lost. Reprocess the retained document and verify its status and page counts.
Before any release, test startup, upload, an answer, a refusal, a model outage and backup restoration on the actual host.
