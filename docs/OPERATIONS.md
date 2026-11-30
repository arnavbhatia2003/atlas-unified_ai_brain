# Local development, secrets and deployment

Reviewed: 4 November 2026. Commands below use PowerShell from the repository root.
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
| GEMINI_API_KEY | AI Studio members of the default chains (free tier). | Without it, a Google fallback fails with a configuration error. No paid fallback is authorised. |
| GROQ_API_KEY / COHERE_API_KEY / MISTRAL_API_KEY | Opt-in provider evaluation only. | Keep values in backend/.env. These keys do not enable a runtime provider, prove free inference access or authorise paid fallback. |
| AZURE_OPENAI_API_KEY / AZURE_OPENAI_ENDPOINT / AZURE_OPENAI_DEPLOYMENT | Opt-in Azure direct-API evaluation only. | Use the resource key, HTTPS inference base URL and exact deployment name. These do not change the NVIDIA application factory. |
| INCEPTION_API_KEY | Opt-in Mercury direct-API evaluation only. | Confirm remaining free allowance; keep the key in backend/.env. This does not enable an application provider. |
| CHAT_MODEL_CHAIN / CHAT_FAST_MODEL_CHAIN | Ordered `provider:model` lists for answers and for routing/checks. | Defaults are in app/config.py (SYSTEM.md, Model roles). Providers are `nvidia` or `google_genai`. They replace CHAT_PROVIDER, CHAT_MODEL and CHAT_FAST_MODEL, which are now ignored. |
| CHAT_VISUAL_MODELS | Models verified for original-page input. | Default nvidia/nemotron-3.5-super-vl-120b-a12b,gemini-4-hydrogen,gemini-3.5-flash-lite,gemini-3.6-flash (WP-06 probe, 28 November). Add a model only after a visual case passes. Never list a text-only model such as Ultra. |
| CHAT_NVIDIA_THINKING_MODELS | NVIDIA answer members sent with thinking on. | Default nvidia/nemotron-3-ultra-550b-a55b. Other nvidia/nemotron-3* members send enable_thinking=false. Settings refuse these models in CHAT_FAST_MODEL_CHAIN. |
| CHAT_MAX_WAIT_SECONDS | In-place wait for model capacity in an answer run. | Default 120. After it, the run becomes `waiting` and finishes in the background. Uploads wait in the background at once. |
| CHAT_FALLBACK_TIMEOUT_SECONDS | Wait for a response before a non-final chain member is abandoned. | Default 30, from the ledger: no successful Super VL reply of 478 took longer than 27.3 s, and 68 took over 15 s (`evaluation-results/remaining-fixes-20261125/latency-01.json`). It counts only the dispatched provider call, not local admission. A 503 or timeout gets one same-model retry first. The last member is bounded only by the caller's deadline. |
| EMBEDDING_MODEL / EMBEDDING_DIM | Vector model and stored vector size. | nvidia/nemotron-3.5-embed-1b, 2048 dimensions. After a model change, back up, then run `backend/.venv/Scripts/python.exe backend/manage.py reembed`. It embeds only missing or other-model passages, skips provider-rejected ones, stops at the first failed document and prints coverage; it exits 1 while passages are missing. Rerun it to resume; finished sub-batches are kept. It makes one NVIDIA call per 50-passage batch, so set NVIDIA_MAX_RPM/NVIDIA_MAX_RPD in its process env for a capped run. |
| RERANK_MODEL | Hosted cross-encoder for hybrid retrieval. | nvidia/nemotron-3.5-rerank-8b. A failure keeps fused ranking with a warning and records its HTTP status in the ledger. |
| EMBEDDINGS_ENABLED | Optional semantic indexing and matching. | Set false to use keyword retrieval and identifier matching. Chat still needs a model key. A `fake:` EMBEDDING_MODEL gives deterministic test vectors, only with ATLAS_ALLOW_FAKE_MODELS=true in local mode. |
| UPLOAD_STALL_SECONDS / UPLOAD_MIN_FREE_DISK_MB | Upload stall window and free-disk floor. | Defaults 600 and 1024. See Application inference budget. |
| DOCLING_ENABLED | Local OCR/layout worker. | Keep false in the local app. Docling runs only in the student Codespace. Gemini original-page input is a separate path. |
| REMOTE_PARSER_CODESPACE | Codespace that reads scanned upload pages. | Empty by default: scanned pages fail visibly. Set the full name from `gh codespace list`. See Remote parsing for uploads. |
| FRONTEND_ORIGIN / FRONTEND_ORIGINS | Allowed browser origins. | Use the actual URL. CORS and unsafe-request origin checks use this list. For a hosted frontend, the exact pages.dev URL; see Hosted frontend on Cloudflare Pages. |
| ATLAS_ACCESS_MODE | local or gateway. | Local accepts loopback clients; hosted Compose forces gateway mode. |
| ATLAS_GATEWAY_TOKEN | Server-to-server gateway credential. | Use at least 32 random characters for hosted mode. Never put it in VITE_* variables. |
| LANGCHAIN_TRACING_V2 / LANGSMITH_TRACING | External trace export. | Keep both false unless you intend to export source text and answers. |
| VITE_API_URL | Browser's backend URL, in frontend/.env. | Use http://localhost:8001 locally. Never put a secret in VITE_* settings. Build-time default only: each visitor can override it in the app (sidebar -> Backend); the choice is kept in that browser. |

Atlas reads no SUPABASE_URL or SUPABASE_KEY; it connects to Postgres directly. The Supabase client packages were removed in WP-15.
Backend settings load backend/.env regardless of the launch folder.
Process environment values take precedence. Restart the process after changes; model clients and settings are cached.

## Start the local database

This checkout's retained database uses the supabase-db container on loopback port 5433. Its ledger upgrade and readiness passed on 4 November. Keep its existing DATABASE_URL. Start that database and wait for readiness before starting the backend:

```powershell
docker start supabase-db
docker exec supabase-db pg_isready
```

If readiness is still starting, repeat the second command. Both the backend and database were left stopped after verification. For a new installation, the following creates a separate local database on port 5434. It does not migrate the retained database's documents; do not start both paths for routine use.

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
backend/.venv/Scripts/python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8001 --workers 1 --no-proxy-headers
```

The init command applies the schema without a reset. Back up an existing database before a schema update. Apply DDL as the existing schema owner or an authorised local administrator; a restricted application login may fail on objects it does not own. A failed transaction is not a completed migration. Do not change ownership, delete data or grant the app superuser access to bypass that failure.
The check command tests database access, schema presence, vector support and configuration.
It does not call the model or verify credit. It never prints keys or the database URL.
The separate check-model command makes a small, real classification request and can spend credit.
It verifies the configured model's access and response contract without sending a manual.
An entry in the provider's model catalog does not prove that your account can call it.
On this account, the old nemotron-3-super-120b-a12b endpoint returned HTTP 404 during this audit.
The current example uses nemotron-3.5-super-vl-120b-a12b after a successful live contract check.
Provider access can change. Run check-model before the examination and after key rotation.

### Model preflight (WP-06)

Startup, then every six hours, compares every configured model with the providers' model lists. These GET requests are free and make no inference. `/api/health` (checks.models) and the Activity panel show missing members, members retired since startup (HTTP 404/410) and providers whose credential was rejected (HTTP 401/403). A rejected provider gets no further call until restart. The reranker is not in NVIDIA's /v1/models list, so it always shows as missing; that is a warning only.

```powershell
backend/.venv/Scripts/python.exe backend/manage.py preflight          # free list check
backend/.venv/Scripts/python.exe backend/manage.py preflight --probe  # plus one tiny real call per role; spends quota
```

The probe sends one short message to the answer and fast chains and one rerank and one embedding call. Each attempt is recorded in the ledger. A chain fallback can add calls, so set CHAT_MODEL_CHAIN and CHAT_FAST_MODEL_CHAIN in the process environment when a capped probe must not reach a scarce member.

### Model retirement procedure

Chat members: a 404/410 member is skipped until restart. Remove it from the chain setting, add a screened replacement (EVALUATION.md, screening), then restart and run `manage.py preflight`.

Embedding or reranker retirement: queries fall back to keyword search or RRF order with a warning, and `/api/health` raises a `model_retired` alert. Migrate as on 23–24 November:
1. Choose the new model. The embedding target is `gemini-embedding-2` with `outputDimensionality` 2048. It sends every passage to Google's free tier, which needs the user's approval for non-public documents (5A rule 6).
2. Back up the database (`pg_dump -Fc`, then `pg_restore --list`).
3. Set EMBEDDING_MODEL (or RERANK_MODEL), restart, and run `manage.py reembed` until it exits 0.
4. Check coverage: reembed prints covered, rejected and missing passage counts. Document pages also show semantic coverage.

Open another terminal:

```powershell
Set-Location frontend
npm ci
npm run dev -- --host 127.0.0.1 --port 5173
```

Open http://localhost:5173. The app starts at the landing page; the dashboard is /home.
Check http://localhost:8001/api/health. Database health does not prove model availability or answer quality.
Keep DOCLING_ENABLED=false on this laptop. For an image-only page, use the experimental original-page route below with a supported Gemini profile, or set REMOTE_PARSER_CODESPACE (see Remote parsing for uploads). Do not enable local OCR to work around a failed request.

For a text-only installation, use backend/requirements-slim.txt and DOCLING_ENABLED=false.
That mode supports selectable text, structured records and hosted chat. It does not provide OCR.

### Select manuals and original visual pages

In Ask Copilot, choose one to eight uploaded manuals. All sources and asset records is a separate explicit choice. Changing manuals or visual pages starts a new conversation. Refresh retains source/page selection in the URL; it does not retain the conversation. Missing IDs stop the request rather than selecting other files.

The original-page picker offers a checkbox for page 1 of a one-page source. For longer manuals, search by exact figure number or open the original to identify a physical page. Search uses indexed captions and imported OCR labels from the selected manuals.

For a reviewed Codespace result, copy its `manifest.json`, `source.pdf` and `document.json` to one local folder. Apply the additive schema update with `backend/manage.py init-db` as the schema owner. Then explicitly import the figure hints against the ID of the saved original:

```powershell
backend/.venv/Scripts/python.exe backend/manage.py import-figure-hints --document-id 42 --job-output evaluation-results/your-reviewed-codespace-job
```

Use your actual document ID and folder. The import needs read access to the saved document and insert/update access to `document_figure_hints`. The API needs read access to that table. The import accepts successful batches of up to ten physical pages and output files up to 16 MiB. In Ask Copilot, select the manual, open **Original visual pages**, and enter a figure number such as `1-4`. Check the suggested original page before adding it. Imported labels do not establish which arrow, value or condition the source supports. Pages without a matching label still need manual selection. This import makes no remote request.

Keep each job's manifest, source and parser output together. New batch manifests record artifact_sha256 from the same bytes the controller inspects. The importer rejects a digest mismatch before storing labels. Older manifests without this field still work for operator imports. File digests protect against mix-ups. The operator remains responsible for the origin of the manifest.

Expand Original visual pages for a scan, diagram or table with missing text. Open the original, enter physical PDF page numbers beside the manual (comma separated, within 1–1000), then Apply physical pages. Select at most four pages total and ask the question. Prepared input is limited to 8 MiB; original images are limited to 16 million pixels. This performs no local OCR/model inference. An unsupported configured model produces an explicit capability error. Check Audit for actual visual-answer measurements before presenting this route as accepted.

The selected Gemini profiles are still opt-in. Do not replace credentials or change the saved runtime merely to obtain a passing demonstration. Source links open physical pages; a changed source hash returns HTTP 409 and needs refreshed evidence.

### Application inference budget

Other existing installations need the additive ledger upgrade before running this version. chat_model_attempts retains attempt/usage metadata, not prompts or keys. It needs pending:boolean, provider:text, kind:text and provider_retry_after:double precision (added 23 November 2026). Stop the backend, apply schema with the owner/administrator credential in that process only, then check with the normal application login before restarting the one-worker backend:

```powershell
backend/.venv/Scripts/python.exe backend/manage.py init-db
backend/.venv/Scripts/python.exe backend/manage.py check
```

init-db retains existing records. check fails with an upgrade instruction when these columns are missing or mistyped. The upgrade is idempotent and defaults earlier rows to pending=false, provider=google_genai and kind=chat. Unknown earlier Google usage remains conservative; past NVIDIA usage is not invented. The application login needs SELECT/INSERT/UPDATE on the ledger and USAGE on its sequence, not wider schema ownership.

The current local database upgrade is complete. Earlier ownership failures were rolled back and retained. The successful administrator transaction applied only the ledger DDL and those narrow grants; existing project-table counts, source-payload digests and stored document-hash digests matched afterward. manage.py check passed with the application login and tracing disabled, without inference. Reports: evaluation-results/nvidia-accounting-20261104/local-schema-upgrade-04.json and local-readiness-04.txt. This result does not verify model access or live answers.

WP-09 upgrade (28 November 2026), after a `pg_dump -Fc` backup of the public schema (`pg_restore --list` read 200 entries). The app login could not run `manage.py upgrade`, because supabase_admin owns the older tables. So `app/db/schema.sql` was applied as supabase_admin with `psql --single-transaction`. Then, as the app login, the checkpoint tables were created and 29 originals moved out of the parse JSON, all hash-checked. The backend's startup DDL then failed: "must be owner of table conversation_turns". With the user's explicit approval, supabase_admin ran one transaction of `ALTER TABLE public.<t> OWNER TO postgres` for exactly run_items, run_stages, document_originals, conversations and conversation_turns. Their sequences and indexes followed the owner, and no data changed. Reverse: the same five statements with `OWNER TO supabase_admin`. Steps and row counts: `evaluation-results/wp09-extraction-integration-20261128/`.

Vector index (WP-11, 28 November 2026). A new database gets the HNSW indexes from `app/db/schema.sql`. A database with data builds them first, without blocking reads or writes:

```powershell
# After a pg_dump -Fc backup and pg_restore --list.
backend/.venv/Scripts/python.exe backend/manage.py vector-index
```

The action drops an invalid index left by an interrupted build, then builds each index CONCURRENTLY. It names any table another role owns; run the same `create index concurrently` statement as that owner. It needs pgvector 0.7 or later for halfvec. The local application database (pgvector 0.8.2) was backed up first (272 entries listed; copy checksum matched). `document_chunks` took the index as the app login (42 MB). The two empty record tables took theirs as supabase_admin. Document, passage and original counts were unchanged. At 50,000 synthetic passages the build took 42 s and 391 MB with maintenance_work_mem at 512 MB.

Asset mentions (WP-17, 29 November 2026). A new database gets `asset_mentions` from `app/db/schema.sql`. On the local application database only its `create table` statement ran, as the app login, after a `pg_dump -Fc` backup (`C:\Users\there\atlas-backups\atlas-wp17-20261129.dump`, SHA-256 matched the container copy). postgres owns the table and counts were unchanged (`evaluation-results/wp17-asset-identity-20261129/apply-asset-mentions.json`). Correction (WP-22, 29 November): those counts match the test database, so the table was still missing from the application database. It was created there as the app login after a `pg_dump -Fc` backup (`C:\Users\there\atlas-backups\atlas-wp22-20261129.dump`), with counts unchanged (`evaluation-results/wp22-rehearsal-20261129/apply-asset-mentions.json`). Start asset extraction from Documents ("Extract assets") or with `POST /api/documents/{id}/extract-assets`; it runs as its own background run.

Caches (WP-14, 28 November 2026). A new database gets `cache_entries` from `app/db/schema.sql`. On the local application database it was created after a `pg_dump -Fc` backup (275 entries listed, copy checksum matched) by running only its `create table` statement as the app login, so postgres owns it and no ownership change was needed (`evaluation-results/wp14-caching-20261128/apply_cache_entries.py`). Counts were unchanged. Commands:

```powershell
backend/.venv/Scripts/python.exe backend/manage.py cache stats
backend/.venv/Scripts/python.exe backend/manage.py cache clear --namespace answer
```

`cache clear` without `--namespace` empties every namespace, including the page render files in `backend/.cache/pages`. It removes no source data. CACHE_ENABLED=false turns every cache off; PAGE_CACHE_MAX_MB (default 1024) caps the page render files. `/api/health` reports the page cache size. Evaluations run without caches unless `evaluate.py --use-cache` is given.

The example environment defines CHAT_MAX_MODEL_CALLS=24, CHAT_MAX_ESTIMATED_TOKENS=400000 and CHAT_TIMEOUT_SECONDS=360. These limits apply separately to a complete chat turn or upload job across both providers, not to each file. Google additionally uses GEMINI_MAX_ESTIMATED_TPM=200000, GEMINI_MAX_RPD=20 and GEMINI_FAST_MAX_RPD=500. Existing model/shared NVIDIA pacing remains. Read actual provider limits before changing values; no NVIDIA daily/TPM allowance is inferred from Google's settings. NVIDIA_MAX_RPD=0 leaves NVIDIA without a daily cap. For a capped live evaluation, set it in the backend process env to the current rolling 24-hour NVIDIA ledger count plus the calls still allowed.

The required-fact parts and question-premise checks (25 November) run inside the existing completeness call. They add no model call; the checklist reply is longer and is counted in the same turn caps. A rejected premise or uncovered part spends the turn's single correction, so a run plan should not count on a third draft.

Turned copies of scanned pages (25 November) add no model call. They add about 4,200 Super VL input tokens per scanned page, within the existing 32,768-token page allowance, and up to two extra PNGs within the 8 MiB visual cap. All four coop pages with copies total 4.8 MB. The page-image probe is `evaluation-results/remaining-fixes-20261125/ocr/probe.py`. It records each attempt in calls-used.json before dispatch and refuses to overwrite a retained result.

Development reruns (25 November) use `evaluation-results/remaining-fixes-20261125/part4/start-backend.ps1`, then `run-dev.ps1`. The runner reads the workflow caps from calls-used.json before every case. It adds each dispatched ledger attempt after the case, and kills the backend when a cap is reached. Observed cost: 7–20 NVIDIA calls per case, 106 in total for 10 cases. Same-model retries spend the same 24-call and 400,000-token turn caps. Two page-image cases with many claims hit `ChatBudgetExceeded` before the fallback or correction checks ran.

The ledger covers Google chat/retries and NVIDIA async chat/streams, embedding queries/passage batches and reranker batches inside application chat and durable upload jobs. NVIDIA tools count even with Google as the answer provider. Both providers admit complete overview rewrite/review plans together; source groups use configured pacing, generation bounds and the remaining deadline. Other clients and actual remaining account allowance are unknown.

Drafts and their retries leave at least one call for mandatory completeness review. A reserved request can still stop before dispatch when reported token usage consumes the remaining turn allowance. The original sources and any labelled excerpts remain available.

The rolling one-minute request guard uses admitted ledger rows across restarts. It stops excess requests with a retry-later message. Known-unsent cancelled rows and future reservations do not use the minute's request allowance. A cancellation after admission with unknown usage remains counted. Google uses the stricter configured limit when both roles share a model. NVIDIA uses its configured shared limit across guarded chat, embedding and rerank attempts. These settings do not measure the provider's remaining quota.

Upload limits are per document and per stage (WP-07, 28 November 2026):
- Native parse: at most max(60 s, 2 s per page), then that file fails with the reason.
- Embedding: ceil(passages / 50) × 2 calls per document. Local pacing waits are allowed. Usage is retained per run, stage and document (`chat_model_attempts.item`), so a restart or resume does not reset it.
- Asset extraction: the CHAT_* caps, per document. Graph publication and other work outside these stages keep the CHAT_* caps for the run.
- Stall: no progress event for UPLOAD_STALL_SECONDS (default 600) makes the run `waiting`. A remote Docling batch extends the window by its 960 s job limit.

Embedding HTTP 429, 503, a timeout or a budget refusal makes the run `waiting`; it never fails the document. A 429 resumes at its Retry-After, an outage after 60 s, and a refusal is polled every 15 minutes and fails after 6 hours. HTTP 422 marks that passage keyword-only, as before. A saved document is searchable by keyword at once; the Documents page shows semantic coverage as n of m passages.

Each document's stage is a cursor in `run_items`. A restarted or resumed run skips finished documents and continues a saved document at its next embedding batch without parsing it again. A restart during remote page extraction still repeats that document's extraction. Explicit retry creates a linked new run, keeps the earlier failure and does not clear a provider cooldown. Budget notices are stored as run events. Direct record publication (including connector sync/removal), RCA and compliance create operation guards when standalone and retain parent limits when nested. Idle startup makes no model/parser warm-up request, and Docling defaults to disabled; an already queued upload may still resume. Standalone diagnostics use explicit evaluation budgets. First-request cold latency remains unmeasured. WP-07 needs `manage.py upgrade` (the `item` ledger column and `document_originals`).

The ledger's 24-hour window is deliberately rolling; Google's project RPD reset is midnight Pacific. A structured 429 pauses Google's model or all NVIDIA models locally (NVIDIA's account/model scope is unknown) until its Retry-After. An NVIDIA 429 without Retry-After pauses all NVIDIA models for 5 minutes, doubling with each consecutive NVIDIA 429 to at most 1 hour; an NVIDIA success resets it (29 November user decision: the limit is per minute). A Google 429 without Retry-After still pauses its model for the rolling 24 hours. Durable runs wait for the earliest resume time instead of failing (SYSTEM.md, Model roles). SDK errors without structured status remain unknown; no error-text parsing or blanket retry is added. Do not clear counters, create keys or switch providers to evade an unknown cooldown. No paid fallback is enabled.

Visual token allowances are coarse admission estimates. A large PDF container is not treated as that many tokens; actual provider usage remains separate. An over-budget or timed-out request stops with a clear event and retains sources. A provider request cancelled locally may still consume quota. Use the retained attempt IDs and LangSmith trace to diagnose it. [Google token counting](https://ai.google.dev/gemini-api/docs/tokens) and [project rate limits](https://ai.google.dev/gemini-api/docs/rate-limits) describe the external contract; local counters cannot guarantee it.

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

### Browser check with the test provider

The WP-05 script `evaluation-results/wp05-background-ui-20261126/browser-check.js` covers upload, navigating away and back, asking, a refresh mid-answer, Stop, Retry and two tabs on one conversation. It makes no model call.
1. Create a separate `atlas_browser` database in the test container, then run `manage.py init-db` and `manage.py upgrade` with DATABASE_URL pointing at it. Do not use the application database.
2. Start the backend on 127.0.0.1:8011 with `ATLAS_ALLOW_FAKE_MODELS=true`, `ATLAS_ACCESS_MODE=local`, `CHAT_MODEL_CHAIN=fake:test-answer`, `CHAT_FAST_MODEL_CHAIN=fake:test-fast`, `EMBEDDINGS_ENABLED=false`, tracing off, empty NVIDIA and Gemini keys, `FRONTEND_ORIGIN=http://127.0.0.1:5180` and `ATLAS_FAKE_MODEL_DELAY_SECONDS=3`. The delay keeps a turn running long enough to refresh or stop it. Startup still lists NVIDIA models once, without a key.
3. Build the frontend with `VITE_API_URL=http://127.0.0.1:8011` and run the preview on 127.0.0.1:5180.
4. Run `playwright-cli open`, then `playwright-cli --raw run-code --filename=browser-check.js`. It returns each step's observed run statuses and saves screenshots next to the script.
5. Rebuild the frontend without VITE_API_URL afterwards.

## Import data

- Manuals: Workflows → Documents. Upload PDF, PNG or JPEG; then select that document in Ask Copilot.
- Registers: Connectors → Add connector → Records / file. Import JSON, UTF-8 CSV or XLSX. Review the JSON, save, then sync.
- CSV/XLSX: use one header row, unique field names and stable, unique record_id values. Store serials and tags as text.
- Every ingestion path requires stable, nonempty record_id values. File import and `/api/ingest` fail before source records change when an ID is missing or repeated. A connector sync rejects only those rows, syncs the rest and lists the rejected rows in its report.
- A sync runs in the background (WP-16). It continues after the page closes, and Connectors shows its status and last report on return. The report counts new, changed, unchanged, absent and rejected rows and names schema changes; absent or rejected rows mark it partial. Run controls in `/api/runs` apply.
- An API fetch has a 15 s timeout and three attempts, 2 s and 4 s apart. A source that stays down (network error, HTTP 429 or 5xx) sets the run to waiting; it retries every 15 minutes and fails after 6 hours. Stored records and the published graph stay unchanged meanwhile. Other HTTP errors, private addresses and invalid JSON fail at once.
- XLSX: use one worksheet and verified values. Formula and error cells are rejected. Export the intended sheet as CSV if necessary.
- Limits: manual upload accepts eight PDF/PNG/JPEG files, 50 MiB each and 100 MiB total. A PDF may have up to 1,000 pages and an image up to 20 megapixels. Encrypted, corrupt or truncated files, longer PDFs and larger images fail with the reason; the other files continue. The same file again reuses the saved document; Reprocess parses it again. Uploads are refused (HTTP 507) below UPLOAD_MIN_FREE_DISK_MB free disk (default 1024). Structured import accepts 5 MB, 10,000 rows and 128 tabular columns.
- API: supply a public HTTP(S) endpoint with a JSON array, records wrapper or supported system map. Responses are capped at 5 MB.

The API connector supports GET only. It has no vendor login, pagination or write-back.
Do not put tokens in connector URLs: endpoints appear in the UI.
Use exported records for protected vendor systems until a proper server-side adapter exists.

## Rotate credentials or recover after quota runs out

1. Create or obtain a replacement credential from the same provider account.
2. Replace NVIDIA_API_KEY for NVIDIA or GEMINI_API_KEY for Google AI Studio in backend/.env or the deployment host's secret settings.
3. Stop and restart the backend. For containers, recreate the backend service; a restart alone can retain old environment values.
4. Run manage.py check and manage.py check-model. Ask one source-backed manual question and inspect its answer mode and cited page.
5. Revoke the old credential after the replacement works. Do not retain old keys in backup environment files.

Key rotation does not restore credit or bypass an account quota. A new key on an exhausted account can fail too.
During an outage, topic checks stop with a service message. A failed generation after retrieval produces labelled excerpts.
Do not report either outcome as a successful AI answer.

The offline restart rehearsal uses two temporary test credentials and checks that both Gemini roles receive the replacement at client construction. The eight uploaded PDF IDs and original hashes survive the restart. Run the live model check separately to verify provider authentication.

For a database password change, back up first. Change the database role password through the database administrator or provider console.
Then update DATABASE_URL and the local Compose password setting, and restart the backend.
Changing the environment file alone does not rotate the stored database password.
Do not place database passwords in shell history.

## Verify changes

For the first NVIDIA-only model comparison, use the dry-run/live command and bounds in [Evaluation](EVALUATION.md#screen-hosted-models-before-routing-changes). The live command uses the normal backend credential loader; never copy key values into cases, CLI arguments or reports. It does not require a running API or database and does not change backend/.env. Prefer public/synthetic evidence for cross-model screening.
LangChain's shared model interface has an AI Studio integration: a `google_genai:` chain member uses ChatGoogleGenerativeAI with GEMINI_API_KEY and vertexai=false. The screening command uses `init_chat_model(..., model_provider="nvidia")` with NVIDIA-specific options isolated in one constructor. Another provider needs its own installed integration, credential, compatible structured-output/tool/vision path and the same comparison. Do not assume changing a base URL or model string preserves every capability.
NVIDIA's [official FAQ](https://forums.developer.nvidia.com/t/nvidia-nim-faq/300317) says hosted limits vary by model and shared load. The account's exact quota/reset is unknown. NVIDIA_MAX_RPM is an application-local pacing setting, not a measured provider allowance; a configured value of 35 does not guarantee 35 successful requests per minute. The independent comparison pauses after each call and stops on HTTP 429. Do not immediately restart it, rotate keys or switch models to evade a cooldown. Keep any returned Retry-After value and check account status before a later run. No automatic retry or fallback is used by this harness.

Application reranking now uses the shared NVIDIA limiter for every SDK batch. langchain-nvidia-ai-endpoints 1.4.3 defaults to 32 passages per request, so 33 passages need two admissions. Both retrieval paths await the async SDK method; cancellation while waiting prevents later batches from starting. It cannot undo a request already sent. SDK batch hooks and its NVIDIARerank registry identity have offline regressions; rerun them before upgrading the dependency. No new setting or migration was added by this repair. Restart after the previously required budget-column upgrade. Durable NVIDIA usage/account-limit enforcement remains T05.

### Upgraded model clients — 31 October 2026

Full, slim and isolated evaluation requirements now align on langchain 1.4.7, core 1.7.3, langgraph 1.2.19 and langsmith 0.14.16. Google uses langchain-google-genai 4.4.2 / google-genai 2.34.0. Both environments pass pip check. Ragas stays at 0.4.3 in .venv-eval; Instructor's google-genai extra and pinned jsonref are required for its Google judge.

Since 13 November, answers use CHAT_MODEL_CHAIN and routing and evidence checks use CHAT_FAST_MODEL_CHAIN, with the fallback rules in SYSTEM.md. The rest of this section describes a direct Google call; inside a chain, the client's retry is off and the chain owns one same-model retry after HTTP 503 or a timeout (SYSTEM.md). Thinking levels are explicit and model-specific. Google requests omit sampling controls and disable SDK retries. The app's async client permits one selected server-error retry before any output, rechecking model rate admission and staying inside the caller's deadline. Retry-After waits above 30 seconds and 429 require a later user retry; invalid requests and credentials are not retried. A partial stream is never restarted or combined with another answer. Its per-model process-local rate buckets are separate from NVIDIA; these do not enforce an account's daily quota. CHAT_GENERATION_TIMEOUT_SECONDS (the draft deadline) defaults to 150: two 30 s Super VL attempts with backoff take up to 63 s, and the slowest measured Hydrogen response was 71.7 s.

Google receives a simplified native JSON grammar without array maxItems; the original Pydantic contracts and exact-span checks still run. Final text blocks are parsed without promoting reasoning blocks into answers or asset records. Preserve model messages, IDs and thought signatures for any future tool round trip; this app change does not implement an agent tool loop.

The answer subgraph emits generation, review, correction and terminal events. An answer-contract correction is separate from a transport retry and is allowed once. Review-service errors stop the answer; they do not start another draft. Completion-budget checks recognise both NVIDIA length and Google MAX_TOKENS. Stream usage totals are summed by the LangChain message contract rather than read from only the last delta. Keep all failed raw outputs and finish reasons in separately capped live diagnostics before JSON parsing.

Gemini source review reserves every claim/completeness request together. Google overviews reserve rewrites and their later mandatory checks as one post-draft plan before any rewrite. Future check bounds include maximum rewritten text and escaping. Mixed text/visual points reserve both possible review-model roles when necessary, then release the unused role. This is conservative and may reject work that a narrower exact plan could fit. Initial/correction drafts and extra transport retries still need separate admission within the same turn limits.

model_group_admitted reports reserved calls/tokens and the group deadline. Chat streams model_attempt when the application admits inference. An SDK call or provider response is separate evidence of dispatch. pending=true holds future daily/turn capacity without consuming the dispatched minute-token counter. Admission to inference sets pending=false and updates the request estimate/time. model_group_released identifies unused slots. Only known-unsent slots use cancelled/zero usage and release daily/turn allowance. Sent failures/cancellations with unknown usage, failed cleanup and interrupted processes retain conservative reservations. Apply the additive schema upgrade above before restarting; no dependency, model or environment-setting change is needed.

Google draft and retry admission checks room for one later completeness call against the local daily allowance of its review model. A simultaneous request can still use that capacity. If a complete source-call plan cannot fit the local daily/turn allowance or rate-pacing deadline, the request stops with budget_rejected and labelled excerpts. Admission rechecks minute usage and cooldown before each call. Narrow the question, select fewer pages or wait for allowance. Other clients' account usage remains unknown. Source-review evidence is retained under evaluation-results/review-admission-20261102/. Overview evidence is under evaluation-results/overview-admission-20261103/ and combined-budget-20261103/.

The previous blanket NVIDIA framework retry is removed. Its installed adapter discards structured HTTP status, so unknown failures stop visibly. The Google adapter also detaches an asynchronous response object on terminal errors because langchain-core 1.7.3 otherwise calls its json method synchronously. SDK status/details and Atlas attempt count remain. This repairs an error-reporting warning; it does not repair an upstream 503. These changes use the existing compatible pins; no dependency upgrade or local model load is needed.

### Inspect live model calls with LangSmith

Set LANGSMITH_TRACING=true and LANGCHAIN_TRACING_V2=true in backend/.env only when source-text export is intended.
Configure a LangSmith key in LANGSMITH_API_KEY or the existing LANGCHAIN_API_KEY setting, and set the project with LANGSMITH_PROJECT or LANGCHAIN_PROJECT.
Restart the backend after changes. Confirm that its chat run ID exists in LangSmith and inspect the child ChatNVIDIA calls, inputs, outputs, errors and token usage.
Each admitted attempt also has an Atlas inference attempt child span. Match its atlas_attempt_id to model_attempt/model_attempt_finished events and the durable ledger. Inspect status, structured HTTP status, duration and reported token counts. These small spans omit prompts and raw error text; the enclosing model trace still follows the content-export setting. Failed or cancelled usage can remain unknown. Attempt spans use the chain type so they do not duplicate model token/cost totals. Telemetry failure must not stop inference.
Use the same run ID to find chat events in the local evaluation report. The Q&A retrieved event records the ordered shortlist, retrieval scores and elapsed time, and available source/parse/index versions. The event omits passages and filenames. Scores measure retrieval ranking, not answer confidence.
A tracing-enabled flag alone does not prove that export succeeded. HTTP 401/403 requires checking the credential, workspace permission and account region.
Use the provider's [tracing and region guidance](https://docs.langchain.com/langsmith/trace-with-langchain).

The current model disables thinking mode and requests answers below 180 words. A short model answer can complete quickly.
Guarded replies, greetings and computed lookups are distinct answer modes. They do not establish that an answer-generation model ran.
The app buffers generated answers until validation. When the provider delivers one content chunk, first-token time and token rate remain unavailable.

The interface labels the observed first output as including waiting. It includes client admission, retries and local waiting, not isolated provider TTFT. The historical model_ttft_seconds field name remains for compatibility. Validated-answer delivery also includes evidence checks.
Use reported generation time, token usage and the real trace to inspect execution; response speed alone does not establish quality.

### Stage metrics

Apply the additive `run_stages` table with `backend/manage.py init-db` before restarting an existing installation; `manage.py check` reports schema=False until then.
- `GET /api/metrics/summary?hours=24` (1 to 720 hours) is read-only SQL over `run_stages` and `chat_model_attempts`. It returns per-stage p50 and p95 duration, counts by stage, status and error class, failed provider attempts by model and HTTP status, runs, calls and tokens per run kind, and the cache hit rate.
- `GET /api/runs/{run_id}/stages` returns one run's timeline and its first failed stage. evaluate.py records that stage and its taxonomy class per case as `first_failed_stage` and `failure_class`.

### Run controls

Run `backend/manage.py upgrade` before restarting an existing installation. It renames `document_jobs` to `runs` and `document_job_events` to `run_events` in place, keeps every row and event, and adds the run columns and `run_items`. Startup applies the same idempotent statements. Since WP-04 it also adds `conversations`, `conversation_turns` and the LangGraph checkpoint tables; chat, RCA and compliance runs fail until the checkpoint tables exist.
- `POST /api/chat`, `/api/rca` and `/api/compliance` create answer-lane runs and accept an `Idempotency-Key`. Their response tails the run and names it in the `X-Atlas-Run-Id` header (chat also sends `X-Atlas-Conversation-Id`).
- Long work is a run in one of two lanes. The ingest lane runs one run at a time. The answer lane runs up to CHAT_MAX_CONCURRENT_RUNS (default 2). Each lane queues up to RUNS_MAX_QUEUED (default 20) runs; a full queue returns HTTP 429. A second upload while one runs is queued, not refused.
- `GET /api/runs` (filters `lane`, `status`, `kind`) and `GET /api/runs/{id}` list runs. `GET /api/runs/{id}/stream` is SSE with the run_events ID as each event's `id:`. It replays after the `Last-Event-ID` header or the `after` query value and sends a heartbeat after 15 s without events.
- `POST /api/runs/{id}/cancel` stops a queued, waiting, paused or running run; a running run's task is cancelled. `/pause` pauses a queued or waiting run now, and a running run after its current item. `/resume` continues a paused run without counting a new attempt; saved documents are skipped by content hash. `/retry` creates a linked new run (parent_id) from retained input.
- A stage that raises `RunWaiting(resume_at, reason)` sets the run to waiting and emits a `waiting` event; the worker continues it at resume_at.
- Upload, server-path, reprocess and retry requests accept an `Idempotency-Key` header (1–200 printable ASCII characters). A repeat with the same key returns the same run.
- The UI uses `/api/runs` since WP-05. The `/api/documents/jobs` endpoints remain aliases for ingest-lane runs.
- The UI follows every run through `/api/runs/{id}/stream?after=`. Leaving a page detaches the viewer; the run continues. The sidebar Activity panel lists queued, running, waiting and paused runs and opens each one.
- `GET /api/conversations/{id}` also returns the conversation's runs with `parent_id`, so a retried turn resolves to its latest run.

### Planned trace and release record

Status: per-attempt lineage is implemented and three actual attempts were read back on 4 November, including two 503 failures. Complete retrieval lineage, cost accounting, successful-workflow coverage and other failure classes still need verification or instrumentation.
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
# Set this to a dedicated database; never use the app database or paste its URL into chat.
$env:ATLAS_TEST_DATABASE_URL = 'postgresql://TEST_USER:URL_ENCODED_TEST_PASSWORD@127.0.0.1:5434/atlas_tests'
Push-Location backend
.venv/Scripts/python.exe -m pytest -q -rs
Pop-Location
Push-Location frontend
npm run lint
npm run build
Pop-Location
```

Tests require ATLAS_TEST_DATABASE_URL and cannot inherit the application database from backend/.env.
Create that database and apply app/db/schema.sql before the first run. CI creates its own database.
Tests disable hosted models, tracing and developer env-file loading, including Pydantic's separate env-file reader. Database tests use transactions; older tests report unavailable databases as skips and the identifier integration tests fail. Inspect both failures and skips; neither counts as a verified database check.
On Windows, asyncio requires a local socket pair even for offline tests. A sandbox that denies loopback sockets can stall event-loop creation; this is separate from hosted-model access.
Use EVALUATION.md for real model checks. Those checks send selected source text to the provider and can spend credit.

First step before any live run: read `checks.models` in `/api/health`. At startup Atlas reads NVIDIA's `GET /v1/models` list and the Gemini models list once (no inference) and compares every configured answer, fast, embedding and rerank model. `missing` names unlisted models; `unchecked` names lists that could not be read. Startup stops only when every member of the answer, fast or embedding role is unlisted. The reranker is served from a separate retrieval route that this list does not cover, so an unlisted reranker is a warning only. Fix any other `missing` entry before the run. A listed model can still fail inference. evaluate.py copies this block to `runtime_model_preflight`.

After backend source edits, restart the process before live evaluation. `/api/health` reports its startup source fingerprint. The evaluator refuses a mismatched process and refuses to overwrite an existing report.
OCR keeps one model pipeline per worker. Partial Docling results remain visibly partial; original bytes and readable native pages remain available. Cell-crop OCR retains its original extraction and warnings. Worker errors log exception type and source-free stack locations, without copying source text or exception messages into logs.
Custody writes have a bounded 60-second database timeout for the approved large files. Ordinary queries keep the ten-second default. The 33.5 MB upload test saved its native passages, remained responsive during processing and retained identical original bytes after explicit cancellation. This does not establish completion time for all-page OCR.

### Requested NVIDIA REST screen — 30 October 2026

The private client in evaluation-results/nvidia-requested-20261030/ reuses the retained evidence and normal NVIDIA_API_KEY loader. Its default self-check loads no credential file or network connection. Live mode needs a new output path and disables tracing. Chat requests use https://integrate.api.nvidia.com/v1/chat/completions; image OCR uses the separately documented https://ai.api.nvidia.com/v1/cv/nvidia/nemotron-ocr-v2 endpoint and its input/merge_levels contract. Do not send OCR requests to Chat Completions or treat OCR text as a chatbot answer. The [Image OCR reference](https://docs.nvidia.com/nim/ingestion/image-ocr/2.0.0/api-reference.html) defines the payload and normalised word boxes; the [Retriever support matrix](https://docs.nvidia.com/nemo/retriever/26.8.1/extraction/prerequisites-support-matrix/) confirms the hosted route.

The chat screen caps attempts at 39, pauses 60 seconds after completion/failure and starts no call without 360 seconds remaining in its 3,600-second start budget. Connection/write/pool timeouts are 25 seconds; read timeout is 360 seconds. The client also checks elapsed time when response blocks arrive. These are network timeouts and read-loop bounds, not server-side cancellation or a strict total wall-clock deadline. Responses are capped at 2 MB. Check free physical memory before each call and stop below 512 MiB. No local weights, parser worker, retry, paid fallback or extra SDK is needed.

Stop the whole chat screen on HTTP 401/402/403/429 and preserve parsed Retry-After. Stop an affected model on 400/404/410/422, or after two consecutive service/timeouts; record the unattempted cases. Unexpected transport/response errors stop the screen. The two-call OCR probe starts only after chat is terminal without a quota, resource or unexpected-error stop, preserves the same one-minute pause and memory guard, and stops on any API/transport/schema error. A normal chat time-budget stop does not permit retrying completed or failed calls. Each OCR PNG is below 200 KB and is sent unchanged, with word-level boxes requested. No private book or site record is sent.

If the first batch reaches only its time budget, a second 1,800-second start-budget batch may finish original unattempted cases for responsive models. Freeze this selection rule before the first batch ends. Keep the first report intact, exclude every disabled model and completed/failed call, retain the same payloads and keep the total chat-attempt cap at 39. Quota, memory or unexpected-error stops forbid this continuation. OCR waits for both chat reports and measures the one-minute pause from the last attempted call across them.

Keep all reports. Non-streaming completion times do not measure client TTFT. Provider usage is not actual billed cost or a remaining free-balance check. This screen does not extend Atlas's 90-second generation or 60-second review deadlines. Use EVALUATION.md and AUDIT.md to interpret the outcome before considering integration.

### Selected Gemini and DeepSeek screen — 31 October 2026

The user's current comparison uses AI Studio's Gemini Developer API: gemini-3.8-flash low, gemini-3.6-flash medium and gemini-3.5-flash-lite minimal. DeepSeek uses NVIDIA NIM's deepseek-ai/deepseek-v4.1-flash, with the prior provider-default payload unchanged. The ignored client in evaluation-results/gemini-priority-20261031/screen_selected.py reuses retained request/response helpers and eight frozen public/synthetic cases. This initial direct screen preceded the SDK integration described below.

Without --live it checks adapters without loading credentials or using the network. Live mode requires --confirmed-free-allowance, --provider gemini or nvidia and --output pointing to a new JSON file in that experiment folder. Use only the previously authorised free allowances; a catalogue entry is not remaining credit. The normal loader reads GEMINI_API_KEY or NVIDIA_API_KEY from backend/.env. Keys stay in headers sent only to their official fixed HTTPS origins; redirects and external tracing are disabled. No web grounding or generated tool is executed.

The Gemini plan permits eight calls per model, 24 total, pauses 20 seconds after calls, caps output at 4,096 tokens and responses at 2 MB, and starts no call without 240 seconds remaining in its 1,800-second start budget. The separate DeepSeek plan permits eight calls, pauses 60 seconds and reserves 360 seconds within a 900-second start budget. Both stop below 512 MiB free physical memory. Connection/write/pool timeouts are 20 seconds. Read timeouts and elapsed checks on arriving blocks are 240 seconds for Gemini and 360 for DeepSeek; they are not server-side cancellation or strict wall deadlines. The first error disables the affected model. Authentication, payment or rate-limit errors stop the whole provider screen; retain Retry-After and do not switch keys or models to evade a cooldown. No retry or paid fallback is enabled.

Google's [current migration guide](https://ai.google.dev/gemini-api/docs/whats-new-gemini-3.8) deprecates sampling controls. This screen removes temperature while retaining the original prompts, immutable spans, schemas and gold labels. Supported thinking profiles differ, so compare configured candidates, not equal reasoning compute. Keep the earlier medium-Flash/low-Flash-Lite failures. The original offline grader runs with dotenv/tracing/network disabled. Non-streaming completion time is not TTFT. Current free balances, actual charges, repeated-load reliability and full LangChain/topic/checker compatibility remain separate checks. See AUDIT.md for terminal results.

Both smaller models rejected the procedure schema with 400. A deliberate one-call diagnostic retained the generic provider error. The companion screen_compatible.py prepares a separate controlled candidate: remove only native maxItems constraints, then apply the original full validation and gold offline. Google's [schema limitations](https://ai.google.dev/gemini-api/docs/structured-output) motivate that hypothesis; no cause is established solely by a generic 400. It has the same three profiles, caps and 24-call maximum. Keep its plan and report separate from the native baseline. The DeepSeek run later stopped at the memory guard, so its prepared time-budget continuation is ineligible. Do not override a resource stop; wait for adequate memory before starting a separate experiment.

The follow-up official-source review confirmed these usage boundaries:

- **Model effort:** 3.8 supports low/medium/high, with medium as default; 3.6 uses medium/high. Flash-Lite defaults to minimal for simple extraction/routing; Google recommends medium/high for demanding tool or reasoning tasks. A minimal-profile failure does not evaluate those stronger profiles. Keep effort changes separate from schema changes. Remove deprecated sampling controls and do not send prefilled nonempty model turns. See the [3.8 guide](https://ai.google.dev/gemini-api/docs/whats-new-gemini-3.8) and [3.6/Flash-Lite guide](https://ai.google.dev/gemini-api/docs/whats-new-gemini-3.6).
- **API surface:** generateContent remains a documented path and is used by the reviewed LangChain integration. Use its generationConfig.responseMimeType and responseJsonSchema fields; do not mix them with Interactions API fields. For [generateContent tool results](https://ai.google.dev/gemini-api/docs/generate-content/whats-new-gemini-3.5), preserve the returned FunctionCall ID and return matching functionResponse.id and name, once per call. Interactions uses call_id instead. Preserve the original model content parts and their [thought signatures](https://ai.google.dev/gemini-api/docs/generate-content/thought-signatures); do not flatten a tool conversation to name/args alone. The current one-turn argument screen does not test that round trip, and these rules cannot explain its earlier tool-free procedure rejection.
- **LangChain integration:** use the official [ChatGoogleGenerativeAI integration](https://docs.langchain.com/oss/python/integrations/chat/google_generative_ai) with the Developer API backend explicitly selected for AI Studio. Native structured output uses method=json_schema and still needs Atlas's full validation. Public [PyPI metadata](https://pypi.org/pypi/langchain-google-genai/4.4.2/json) on 31 October lists langchain-google-genai 4.4.2 requiring langchain-core >=1.6.10,<2 and google-genai >=2.20,<3; Atlas pins core 1.4.9. Do not run pip install -U into this environment. Resolve compatible versions across app/evaluation pins, NVIDIA, LangGraph and LangSmith before a controlled upgrade. No integration package was installed by this review.
- **DeepSeek on NIM:** keep the exact model ID and NVIDIA origin. The [V4.1 card](https://build.nvidia.com/deepseek-ai/deepseek-v4.1-flash/modelcard) and [publisher README](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash) describe numeric reference-encoder effort and large benchmark generation budgets. They do not establish accepted hosted HTTP fields. NVIDIA's [self-hosted guided-generation examples](https://docs.nvidia.com/nim/large-language-models/1.14.0/structured-generation.html) and V4-Pro examples are not a hosted V4.1 feature matrix. Do not copy their parser flags, reasoning values or 256K output recommendation into this trial client. Reasoning and final content are distinct; never display reasoning as the answer. The five retained outputs ended with stop and only 12–174 completion tokens, so a 4,096-token exhaustion diagnosis is unsupported. A later bounded comparison must first establish final-content delivery, then JSON/schema compatibility on the same evidence. No such new call occurred in this documentation review.

The prepared schema adapter also passed a lightweight regression for a data property literally named maxItems and for const/enum payloads containing that key. Remove schema constraints only; preserve property names and data values. This corrects an unexecuted helper, not the measured provider failure. Documentation extracts, package metadata and offline checks remain under evaluation-results/gemini-priority-20261031/.

### LarpRouter experiment — unverified gateway

This is an opt-in private evaluation, not a runtime provider. Keep a dedicated replacement key in backend/.env as LARPROUTER_API_KEY; do not reuse NVIDIA/Azure/other credentials or paste replacements into chat. The public review in INDUSTRY_PRACTICES.md section 14 does not certify the gateway. Confirm the key's actual free allowance first. A free-tier badge, a low token price and a $0 balance do not establish entitlement.

The private client in evaluation-results/larprouter-review-20261030/screen_free.py defaults to offline input checks. Live mode can make one authenticated GET /v1/models and at most eight inference calls to glm-5.3-flash. The user confirmed free allowance for this route only on 30 October 2026 and later saved the replacement key. Do not ask for the same eligibility confirmation again. The exact remaining quota is unknown. The client uses the original seven text cases and synthetic diagram, unchanged prompts/source spans/native schemas, temperature 0.5 and 4,096 output tokens per call. It enables no paid model or fallback. Its optional --probe-published-free-route allowed one normal request when that confirmed-free public route was absent from the authenticated catalogue; it did not override a pool or authentication denial. That request returned 503 and stopped. Keep both reports and the original strict client; no automatic retry is authorised. The user's current provider selection excludes this gateway.

Use only verified HTTPS to the fixed larprouter.com origin, refuse redirects and cap each response at 1 MB. The client requests identity encoding and rejects compressed or non-JSON success responses before decoding. Parse JSON as data; never execute generated tools, code, links or installation instructions. No third-party SDK is required. Disable tracing, use one call at a time, pause 60 seconds after catalogue/inference calls, stop below 512 MiB free physical memory and start no call without 180 seconds remaining in a 1,800-second budget. Connection/write/pool timeouts are 20 seconds and read timeout is 180 seconds, with an elapsed-time check on arriving response blocks. These do not guarantee a strict total deadline or server-side cancellation. Stop on any HTTP/transport/response error, including 402/429; retain Retry-After and use no retries or route switching. Do not change funding, model prices or key spending-limit settings; inference can consume the confirmed allowance.

The local self-check passed without loading credentials or attempting a network connection. A separate public GET /v1/models returned the expected 401 without a key; that is not a failed credential or model-quality test. Later authenticated listing returned 200 with four priced routes, excluding the confirmed-free model. Their inference was not attempted under the free-only constraint. The single free-route probe returned 503. Answer quality, remaining allowance and billed cost remain unmeasured. The application suites are not a substitute for this live diagnostic or a provider security audit.

## Developer tools and skills

These are development aids. The deployed chatbot cannot use Context7, Exa, DeepWiki or web search.
Use the existing guide that owns the change; the README links the document map. Read a skill's SKILL.md from the current session catalogue before using it. Skills provide instructions, not an operating-system sandbox.

| Tool or skill | Use when | Boundary |
|---|---|---|
| Ponytail | Implement or review a focused fix after reading callers and reproducing a failure. | Complete validation and tests; avoid new abstractions and dependencies without a need. |
| Context7 MCP | Check current library, framework, SDK or API syntax, configuration and version compatibility. | Use the available Context7 plugin. Resolve the official library ID, then query the needed concept; use version-specific documentation where available and compare local pins. Send public technical queries only. Use OpenAI Docs for OpenAI product/Codex questions. |
| PDF | Compare extraction, table cells or diagram claims with original physical pages. | Read only authorised files. Native text reading is cheap; render selected pages. Do not load an OCR model for ordinary reading. |
| Exa MCP | Find current public papers and official documentation for a specific decision. | Registered at https://mcp.exa.ai/mcp. Send public research queries only; verify original sources and retain failed searches. |
| DeepWiki MCP | Orient within a public repository before inspecting its source. | Registered at https://mcp.deepwiki.com/mcp. Check generated claims against source. An unindexed repository is a failed lookup, not a reviewed implementation. |
| Import Linter | Enforce an inspected Python dependency boundary. | Uses backend/.venv and requirements-dev.txt. The first contract keeps source parsing/evidence independent of HTTP and workflow orchestration. It does not prove general code quality. |
| Ragas | Add an evaluator after error analysis, fixed source labels and a documented metric definition. | Uses backend/.venv-eval and requirements-eval.txt. Keep it out of the application environment. ExactMatch needs no model; faithfulness and other model-based metrics need separate configuration, budget and human calibration. |
| LikeC4 | Validate an existing architecture model when that model changes. | CLI 1.60.0 through npx. No model has been generated by this setup. Do not create diagrams merely to exercise the CLI. |
| Archify / system-design artifact template | The user explicitly requests that architecture artifact. | Preserve existing user artifacts. They do not replace source inspection or tests. |
| OpenAI Docs | Answer an OpenAI product or Codex setup question. | Use official OpenAI sources. It is not a generic NVIDIA or PostgreSQL design skill. |
| LangSmith | Inspect an authorised live model run, its actual calls, evidence, errors and usage. | Keep current tracing controls. Routine tests disable export. It is not an accuracy score. |

For other installed marketplace plugins, choose from the current session's skill catalogue and tool inventory when a capability serves the task. Read its SKILL.md first. For example, use Sentry for an authorised issue investigation and GitHub for repository/PR work. Keep each plugin's source permissions, explicit-invocation rules and external-action approvals. Preserve its own hooks. Do not install duplicates or make all plugins mandatory. Installed, connected and authorised are separate states.

MCP registration is in the user's Codex configuration. Keep existing servers and credentials untouched.
Run `codex mcp list` to check registration. On 29 October both servers were enabled, and anonymous research calls succeeded. Both native tool sets were absent at the start of this review; the Exa plugin's native tools became available during it and successfully fetched primary documentation. DeepWiki still had no native tool entry in this chat. Configured state, HTTP reachability and current-session tool availability are separate checks. The earlier plugin directory search returned no Exa/DeepWiki result; this was not an exhaustive inventory or proof of a missing MCP installation. Import Linter, Ragas and LikeC4 are local packages/CLIs, so they do not appear as MCP servers or installed plugins. Prefer an available native tool; the public HTTP research client used here does not prove native connection for the standalone registered servers.
Exa has service limits; no unlimited free allowance is assumed. Do not add paid credentials or rely on student credits without verifying current eligibility.

### Discover the skill and review the hook

The repo skill is [.agents/skills/atlas-tools/SKILL.md](../.agents/skills/atlas-tools/SKILL.md), with the display name **Atlas Project Tools** and implicit selection enabled. It routes Context7, Ponytail, relevant installed marketplace plugins and the research/evaluation tools above. It reuses each plugin's instructions rather than copying them into the repo. Use `$atlas-tools` explicitly or find it through `/skills` in a fresh local Atlas session. The [skill discovery rules](https://learn.chatgpt.com/docs/build-skills) cover the repo .agents/skills directory; an already running session may need to refresh before showing a new skill.

In this session, Context7's native resolve-library-id and query-docs calls succeeded against its official /upstash/context7 documentation. Ponytail full was active and its installed SKILL.md was read. These are capability checks, not proof that every marketplace plugin is usable or that a future agent will select it correctly.

[.codex/hooks.json](../.codex/hooks.json) adds one SessionStart reminder. It prints short static routing context with the installed Python on PATH in isolated/no-site mode. It reads no prompt, transcript, environment file or credential, and makes no network/model call. Its command passed from the repo root and backend directory, including an input canary that was not echoed and a PYTHONPATH startup canary that was not executed. It does not force every tool to run or automatically grant paid-evaluation permission. Global hooks and MCP configuration were preserved.

Open a new local Atlas session, use `/mcp` to inspect live server connections, and `/hooks` to review and trust the revised hook. Codex [requires review of the exact non-managed hook definition](https://learn.chatgpt.com/docs/hooks#review-and-trust-hooks) before execution; changing its text requires renewed review. This session received the earlier routing reminder as developer context. The revised command was tested directly; its automatic delivery after review remains unverified. No trust entry was written or bypassed. Use the MCP servers panel in desktop settings or restart the IDE extension when its server list needs refreshing, then verify the tools rather than assuming a refresh succeeded.

For alternative inference providers, see the [dated offer review](INDUSTRY_PRACTICES.md#11-other-hosted-api-offers--reviewed-29-october-2026). Free quotas, student credits and paid subscriptions are different entitlements. Claim or configure only the selected provider; keep keys out of chat and VITE variables. No new provider was enabled by the review.

From the repository root:

```powershell
backend/.venv/Scripts/python.exe -m pip install -r backend/requirements-dev.txt
Push-Location backend
.venv/Scripts/lint-imports.exe --no-cache --no-logo
Pop-Location

# Evaluation dependencies are isolated from app pins; do not install this in .venv.
py -3.13 -m venv backend/.venv-eval
backend/.venv-eval/Scripts/python.exe -m pip install -r backend/requirements-eval.txt
$env:RAGAS_DO_NOT_TRACK = 'true'
$env:LANGSMITH_TRACING = 'false'
$env:LANGCHAIN_TRACING_V2 = 'false'
backend/.venv-eval/Scripts/python.exe -m pip check

# Reuse the reviewed package cache; this command validates a model only if one exists.
npx --offline --cache evaluation-results/tools-setup-20261029/npm-cache --ignore-scripts --yes --package=likec4@1.60.0 -- likec4 validate --help
```

Install once; reuse existing environments. The offline npx command requires the populated local cache. Importing Ragas is a dependency check, not a completed evaluation. The existing evaluate_components.py is the first choice for source-labelled retrieval diagnostics; do not build a parallel pipeline without a missing requirement.
Keep RAGAS_DO_NOT_TRACK=true for evaluation work and disable tracing for routine checks. Installing a virtual environment does not isolate filesystem or network access.
The machine has at most 16 GB RAM. Run one parser/model job at a time. Check free physical and committed memory before full-document OCR; stop heavy experiments when memory is low. Remote parsing remains an option to evaluate, not a configured free service. Do not upload private documents or promise a free student entitlement without checking the provider and the user's approval.

### Inspect existing Ragas results

Atlas currently uses Ragas as an evaluation library. It saves metric results and judge decisions in private JSON reports; no separate Ragas dashboard is configured. LangSmith contains traced application/judge calls. Enabling tracing does not publish these local metric values as experiment feedback; that needs an explicit evaluation/feedback integration. The [official Ragas integration guide](https://docs.ragas.io/en/stable/howtos/integrations/_langsmith/) describes tracing and evaluation separately.

Open evaluation-results/fullflow-20261101/ragas-review-20261104-01.html on this Windows laptop. This read-only snapshot shows all 26 frozen outcomes and source-review notes, 22 retrieval checks, an actual TI answer's Ragas scores/judge decisions and the separate repaired ESD answer. It makes no provider calls and changes no scores. In File Explorer, double-click the HTML file. From Windows PowerShell at the repository root:

```powershell
Invoke-Item .\evaluation-results\fullflow-20261101\ragas-review-20261104-01.html
```

The current raw reports beside it include ragas-text-lite-20261104-01.json and application-public-lite-20261104-01.json, application-controlled-lite-20261104-01.json and their attempt-trace readbacks. Native retrieval metrics are in evaluation-results/failure-matrix-20261104/ragas-frozen-native-03.json. Open JSON in VS Code. In LangSmith, select Atlas-Application-20261104 and search for a saved run or judge trace ID. The runs show decisions, timing and usage. Older snapshots remain historical. No metric feedback was published as an experiment; this is a dated local view, not a live monitor.

Keep reference-based factual F1, text-context faithfulness and page-retrieval metrics separate. A high score on one case is not corpus accuracy. The NASA diagram has no measured image-grounded faithfulness; independent human calibration remains incomplete. Review T02's coverage table in Evaluation before claiming benchmark coverage.

### Inspect and run the frozen development cases

Open backend/tests/fixtures/manual_exam/suites.json in VS Code. It maps all 15 required categories to 26 cases and lists two batches. The public-mixed batch uses cases.json plus visual-cases.json over mixed-corpus.json (eight sources). The controlled-and-revision batch uses adversarial-cases.json over adversarial-corpus.json (five sources). The four visibly fictional PDFs are committed under controlled/; the official TI file is pinned by URL/hash and retained privately. Keep originals frozen if a publisher changes its download.

The completion snapshot is evaluation-results/t02-completion-20261102/label-verification-02.json. Original pages/previews and two ready-bound local corpora are beside it. public-mixed-cases-02.json and controlled-and-revision-cases-02.json contain the frozen case lists; their corresponding *-corpus.json files resolve the retained originals. suites.json is an index, not a new runner format. Pass one case list and its matching corpus to the existing evaluate.py --cases/--corpus options when the live run is authorised and T05's budget is declared. Do not combine the 13 files into a single upload or start live inference merely to inspect labels.

Each answer case lists required_facts and source_page_groups. Serial/revision cases also use literal_groups; these preserve exact characters but do not judge meaning. T02's source review completed development labels, not answer acceptance. The current HTML includes every frozen case's outcome; it does not assign Ragas answer scores to all cases. See Evaluation for source conflicts, judge disagreements and synthetic-data limits.

The controlled PDF generator build_controlled_sources.py uses the existing bundled ReportLab 4.4.9 runtime. Application/test environments read the committed bytes and need no new dependency. Rebuild into a fresh directory inside this checkout, compare against adversarial-corpus.json hashes, and keep the labelled originals. Do not install a second parser/model stack to inspect these cases.

## Remote parsing for uploads

With DOCLING_ENABLED=false and REMOTE_PARSER_CODESPACE set, an upload page that has an image and no native text goes to that Codespace. Selectable pages keep native extraction and are searchable first. Transport is the authenticated GitHub CLI only: `gh codespace ssh` and `gh codespace cp`. There is no tunnel or third-party service.

1. Install the GitHub CLI and run `gh auth login` with the `codespace` scope. Start the backend from a shell where `gh` is on PATH.
2. Run `gh codespace list`. Put the full name in backend/.env as `REMOTE_PARSER_CODESPACE=<name>` and restart the backend.
3. The Codespace must use the parser branch with backend/.venv-docling ready and an SSH server. Atlas runs its `backend/docling_job.py` under /workspaces/<repository>/backend. Parser branch commit 5de52b3 adds the devcontainers sshd feature, and 9e9c59f adds the image fix it needs (see the Yarn NO_PUBKEY paragraph below). d0c3163 gives split chunks their own provenance; pulling it needs no rebuild. Pull them in the Codespace, then run Full Rebuild. Confirm that `head -1 /etc/os-release` shows Debian and that the setup import check passed. A rebuild reads the Codespace's own working copy. Atlas connects with the passphrase-free key ~/.ssh/codespaces.auto and BatchMode. If the key is missing, Atlas creates it with ssh-keygen, so the user's own passphrase-protected key is never used and no prompt can hang the job. File copies pass gh `-e` and scp `-O`. Without `-e`, gh quotes remote paths. Windows OpenSSH 9 scp otherwise uses SFTP, which keeps those quotes as part of the path, and legacy scp rejects a download whose quoted name does not match the received file. Atlas's remote paths contain only /tmp/atlas-remote-parser/<hex>/ names, so they need no quoting.
4. Atlas checks the state with `gh codespace list` before each document. It never starts the Codespace because of the $0 stop budget. Start it yourself, then retry the failed job.

The job shows `waiting_remote_parser` while the Codespace works. Atlas sends the whole original PDF and up to ten scanned physical pages per remote job, in a fresh /tmp/atlas-remote-parser/<id> folder that it deletes afterwards. It accepts only a manifest with no failure, the saved original's SHA-256, the requested pages, a matching artifact hash when the manifest has one, successful batches and content on the requested pages. document.json may be at most 16 MiB. Validation and source-export warnings become parse warnings.

If gh is missing, the Codespace is stopped or a check fails, the document is marked failed with the reason. The original and native passages stay saved; the job keeps its input for explicit retry. Restart recovery reruns the whole document. The remote job's own 900-second limit still bounds a run that Atlas abandoned, and its lock rejects a second job until then. The upload deadline (CHAT_TIMEOUT_SECONDS, default 360) covers the remote wait.

### Extractor settings measured in WP-08 (28 November 2026)

These are bake-off settings, not an upload integration. WP-09 integrates the extractors.
- Page image: pdfium at 150 dpi, long side at most 2,200 px, PNG. Only the PDF /Rotate is applied.
- Parse (`nvidia/nemotron-3.5-parse`): one PNG per multipart request to `https://ai.api.nvidia.com/v1/retrieval/nvidia/nemotron-3.5-parse/parse` with options `{"decoding": {"max_output_tokens": 9000}}`. It returns text with layout tags and tables as LaTeX `tabular`. It took 1.2–4.2 s per page.
- Two-pass Parse (`bakeoff.py parse_refine`): each Table/Chart box in the full-page reading, padded by 1% of the page, is rendered from the PDF at the largest scale that fits 1664 × 2048 px (the model card's recommended maximum, at most 4×) and parsed again. It took one extra call per region, 0.7–2.0 s each.
- OCR v2 (`nvidia/nemotron-ocr-v2`): a JPEG data URL under 170,000 base64 characters, posted as JSON to `https://ai.api.nvidia.com/v1/cv/nvidia/nemotron-ocr-v2`. It returns lines without table rows, in 0.6–1.7 s.
- Hydrogen: an 8,192-token output budget was used up by thinking on one dense form page, which returned no text. 32,768 tokens read it in 173 s.
- Docling in the Codespace through `remote_parser.parse_remote`: 10-page jobs took about 10–12 s per page, with peaks of 2.0–2.2 GiB RSS. A 10-page job holding FMH-1's oversized pages (2,532 × 3,269 pt) hit memory_limit. Those pages then failed in 2-page jobs, and in 1-page jobs with "Requested page previews are missing or duplicated". Split such documents before a Docling run.
- The run used one Codespace start of 17.7 minutes. The Codespace was stopped afterwards.

## Remote parsing within a free allowance

After a Codespace restart, reopen it from https://github.com/codespaces and use Terminal → New Terminal. Workspace files under /workspaces remain available, but a one-off docling_job.py or compare_parsing.py command does not resume automatically. Inspect its existing manifest.json, validation.json and worker.log first. An absent final manifest means completion is unconfirmed. Keep the old directory and use a fresh output directory for a deliberate new run. Do not restart the nine-job speed comparison until source fidelity has been reviewed.

The observed Hugging Face message about unauthenticated downloads is a public-model rate-limit warning. Later user logs show the models loaded; that warning did not cause the reported validation failures. No HF token is required by this setup for those public weights. An actual download exception must be diagnosed separately.

The 4 November local browser experiment verified multipart selection of eight public PDFs, all three upload limits, deduplication, stream reconnect, navigation/reload, cancellation, explicit retry and abrupt backend restart. Original HTTP hashes matched. Hosted inference and tracing were blocked; this is T18 recovery evidence, not a successful answer. Reports: evaluation-results/browser-recovery-20261104/. Native-only job messages now say Layout/OCR disabled instead of advertising Docling.

Atlas upload jobs are different from those CLI jobs. Postgres retains their input and status. The browser can reconnect without resubmitting. After an error or explicit cancellation, Retry saved inputs starts a new linked job and keeps the previous attempt and events. Successfully saved documents are deduplicated; failed inputs remain until the existing 30-day job-retention cleanup. A second upload is queued until the running one finishes (see Run controls). No automatic retry loop or model-provider fallback is implied.

Decision: prefer a personally owned GitHub Codespace for bounded parser comparisons if the student's Pro allowance is active. Use interactive Colab as the fallback for manual experiments. Neither is a production worker already integrated with Atlas. No account allowance was inspected and no cloud resource was provisioned by this review.

| Option, checked 29 October 2026 | Verified offer and limit | Atlas use |
|---|---|---|
| GitHub Codespaces | Verified students receive [GitHub Pro](https://github.com/education/students). Pro includes [180 core-hours and 20 GB storage per month](https://docs.github.com/en/billing/reference/product-usage-included). A four-core machine would use that compute allowance in 45 active hours if no other compute usage consumed it. Available machine sizes depend on the account. | Preferred remote batch comparison; keep project edits in the existing Windows checkout. Check the payer, remaining allowance and a budget that stops chargeable use. Stop idle compute; retained storage still counts. This does not promise continuous free hosting. |
| Google Colab | The [free notebook tier](https://research.google.com/colaboratory/faq.html) has variable, unguaranteed resources. New Colab Pro for Education signups are unavailable. | Interactive page batches only. Do not expose Atlas or a persistent parser API through a free notebook. Save results before the runtime ends. |
| Azure for Students | The [student offer](https://azure.microsoft.com/en-us/free/students) advertises $100 credit and no credit card. The user's screenshot shows $100 remaining, expiring 29 October 2027; this was not independently queried. | The user clarified that the remote workload is Docling. Prefer the bounded CPU-job experiment below to an always-running GPU endpoint. Region, quota and prices still need verification before provisioning. |
| Hugging Face Spaces | [Current documentation](https://huggingface.co/docs/hub/spaces-overview) says ordinary Gradio/Docker compute Spaces require a paid plan to create, despite CPU Basic having no hourly hardware charge. A separate free ZeroGPU exception has its own restrictions. | Do not make ordinary CPU Spaces the free baseline or assume older setup tutorials still apply. No suitable free parser endpoint was verified. |

For an initial remote trial, use a public official manual, one parser process, small page batches and a fixed timeout. Keep source SHA-256, one-based physical pages, parser/model versions, coordinates, table cells, elapsed time, peak resident/committed memory and failures. Retain the native-text baseline and both passing and failed pages. Do not upload the supplied books or private site records as part of this public benchmark.
Export source-linked JSON and compare it locally before promotion. A Markdown file alone is not a replacement for Atlas's custody data. An authenticated job API, bounded uploads, cancellation, restart/retry handling and result validation are still required before remote parsing can serve normal Atlas ingestion. Do not add a tunnel or silently route uploads to a third party.

### Docling in the student Codespace — prepared 31 October 2026

The user requires Docling on Codespaces only. DOCLING_ENABLED=false is saved in the ignored local backend/.env and is now the example setting. Restart an already running local backend to apply it. Local uploads retain native PDF text and extraction warnings; scanned pages require remote OCR. No automatic transfer to Codespaces is implemented.

The user confirmed an active student allowance, $0 billed usage, and a $0 Codespaces budget with stop usage enabled. Check remaining compute and storage before starting. The user ran bounded NASA tests in their existing four-core, 16 GB Codespace with two inference threads. The retained manifests record both settings. Use the GitHub machine setting to verify the allocation.

The reviewed parser-only branch is [codex/docling-cpu-20261031](https://github.com/arnavbhatia2003/atlas-unified_ai_brain/tree/codex/docling-cpu-20261031). It was published without pushing unrelated local commits. The local checkout remains on main; no worktree was created. Its commits use the user's configured author.

1. Open that branch. Select Code → Codespaces → … → New with options.
2. Confirm your personal account is the payer. Select the same branch and .devcontainer/docling/devcontainer.json.
3. Select 2-core / 8 GB RAM for the first bounded job. The user requested this option on 31 October; the configuration minimum was lowered from four cores / 16 GB. Four cores remains optional. Refresh the creation page after selecting the setup branch so GitHub reads the new minimum. Keep the $0 stop budget. [Creation options](https://docs.github.com/en/codespaces/developing-in-a-codespace/creating-a-codespace-for-a-repository?tool=webui), [machine types](https://docs.github.com/en/codespaces/customizing-your-codespace/changing-the-machine-type-for-your-codespace?tool=webui).
4. Create the Codespace and wait for the post-create setup to finish. It installs the OpenCV system libraries libgl1 and libglib2.0-0, then the pinned CPU parser in backend/.venv-docling. It checks OpenCV, RapidOCR and ONNX Runtime imports in that environment before reporting success. It starts no API, model conversion, model download or database. No AI-provider key is needed.
5. Run the first public-document job in the Codespace terminal, not Windows:

```bash
mkdir -p evaluation-results
curl --fail --location --proto '=https' --max-filesize 52428800 --output /tmp/lm35.pdf https://www.ti.com/lit/ds/symlink/lm35.pdf
backend/.venv-docling/bin/python backend/docling_job.py /tmp/lm35.pdf --pages 4 --expectations backend/tests/fixtures/parsing/ti-lm35.json --output evaluation-results/lm35-run-01
```

The first conversion downloads public Docling model files into the remote cache. Allow this cold start to finish within the job deadline. A failed setup or job is not a passing parse. Retain the whole output directory: source.pdf, source-evidence.json, pages/, document.json, config.json, validation.json, manifest.json and worker.log. The native text and page previews are checkpointed before model conversion, so they survive a model failure. Compare table labels, signs, units and cell relationships with physical page 4. The small development label file is tied to the original PDF hash; a revised download must fail those labels. Do not alter gold values to make a candidate pass. Do not upload private records or the supplied books for this first public check.

If a job reports worker_failed, read that job's worker.log before changing settings. The first user-run Codespace job on 1 November failed because OpenCV could not load libGL.so.1. Docling wrapped that import failure as "RapidOCR is not installed", despite the pinned package being present. The setup now installs the same shared libraries as the backend Dockerfile and checks imports after pip check. See the [Docling FAQ](https://github.com/docling-project/docling/blob/main/docs/faq/index.md). In an existing Codespace on the setup branch, run git pull --ff-only, then bash deploy/setup-docling-codespace.sh. A rebuild is not required for this fix. Use a new job output directory afterwards and retain the failed one.

Use backend/.venv-docling/bin/python -m pip for parser-environment diagnostics. Bare pip and the repository-root .venv are different environments. Do not upgrade RapidOCR/ONNX Runtime or install both OpenCV distributions to repair a missing system library; keep the reviewed pins. A successful pip check checks Python dependencies, not native shared-library availability or extraction accuracy.

The image's unrelated Yarn APT repository later blocked setup with NO_PUBKEY. The script now scopes both APT operations to the Bookworm image's /etc/apt/sources.list.d/debian.sources using the normal Debian signing keys. It excludes additional source fragments for those commands, preserves other cached repository lists, and leaves repository configuration unchanged. Missing Debian sources or an update error stops setup. No signing check is disabled and no key is imported. The same pull/setup commands apply; then wait for the parser-environment import check before rerunning a document job. See [APT configuration](https://manpages.debian.org/bookworm/apt/apt.conf.5.en.html).

The sshd feature installs at image build time, before post-create, so the script's scoping cannot protect it. On 14 November its own `apt-get update` failed with NO_PUBKEY 62D54FD4003F6525 on dl.yarnpkg.com. Codespaces then fell back to its Alpine recovery container, so post-create never built backend/.venv-docling. Parser branch commit 9e9c59f builds .devcontainer/docling/Dockerfile on the same pinned image. It removes only the source fragment that references dl.yarnpkg.com and fails if none is found. Yarn is not used by the parser. No key is imported and no signature check is disabled.

Inspect saved results before repeating model conversion. The validation report now includes each checked cell's observed text and a check_summary. numeric_sign_only_differences counts complete numeric literals that differ only in their leading ASCII/en-dash/minus glyph. It does not normalise ranges, identifiers, units, zeros, precision or missing signs. Exact passed flags, errors, warnings and benchmark gates remain unchanged; this is a diagnostic, not new acceptance criteria.

To review an existing job without loading models, first pull the setup branch, then run from the repository root:

```bash
backend/.venv-docling/bin/python backend/app/services/document_validation.py evaluation-results/lm35-run-02 --expectations backend/tests/fixtures/parsing/ti-lm35.json --output evaluation-results/lm35-run-02-review-01.json
```

This command checks retained source hashes and writes a new report only. It refuses to overwrite an existing output. A nonzero exit is expected while strict checks still fail; inspect check_summary and labelled_checks rather than treating an equivalent negative value as a lost sign. Original extraction files and labels stay unchanged. A glyph-only diagnostic does not explain missing source tokens, truncated labels or picture meaning, and does not make the result ready for promotion.

The FAST/ACCURATE table trial had mixed gains and losses. Keep FAST as the default. Parser revision atlas-evidence-6 includes visible text nested inside pictures and retains headers and footers as document_metadata passages. In the Codespace, pull the parser branch with `git pull --ff-only`. Replay the shared extraction function on saved documents[].document JSON and keep the old chunks. Both NASA page 38 replays recovered the three checked labels without running OCR again. Original images remain necessary for arrow directions. Reingest existing documents explicitly after reviewing the changed parse. The Codespaces worker still needs an authenticated upload connection.

Edit deploy/docling.json in the Codespace, or pass --config pointing to a copy. Unknown keys, duplicate keys and invalid values are rejected. Use --threads 4 or --batch-size 2 for a one-job override; the latter sets all three stage batches. Every run saves its effective settings. Existing Codespaces must fetch the updated setup branch first. The converter caches by the complete validated configuration.

| Setting | Default | Admitted range or choices |
|---|---:|---|
| threads | 2 | 1–32, also capped at Python's reported process CPU count |
| ocr_batch_size, layout_batch_size, table_batch_size | 1 each | 1–8 each; maximum batch sizes, not guaranteed occupancy |
| queue_max_size | 2 | 1–16 buffered pages |
| table_mode | fast | fast or accurate; keep FAST until a paired comparison supports a change |
| ocr_mode | auto | auto or full; English RapidOCR; full forces OCR and adds work |
| document_timeout_seconds | 180 | 30–900 per conversion; the outer job still stops at 900 seconds |
| export_page_images | true | Save original-page previews outside custody JSON |
| page_image_scale | 2.0 | 1–3; previews over 20 megapixels fail the required-preview check |

These are the [Docling pipeline controls](https://docling-project.github.io/docling/usage/advanced_options/) supported by the pinned 2.113.0 installation. Threads control model inference, not every parser/OCR library's thread pool. Higher batches and queues can increase memory. Text, layout, tables and OCR are enabled; picture regions and previews are retained for review. Picture descriptions, diagram interpretation, formula/code enrichment and multilingual acceptance are not implemented or validated. A saved image is not an interpreted diagram. See [enrichments](https://docling-project.github.io/docling/usage/enrichments/). No default can guarantee zero information loss.

For a controlled speed comparison, use a four-core Codespace and identical original pages in every trial:

```bash
backend/.venv-docling/bin/python backend/compare_parsing.py /tmp/lm35.pdf --pages 4,5,6,7 --expectations backend/tests/fixtures/parsing/ti-lm35.json --output evaluation-results/lm35-comparison-01 --plan-only
# After reviewing the plan, run the same command without --plan-only.
```

The default plan has nine sequential jobs: one warm-up, then two rounds of two threads / batch one, four threads / batch one, four threads / batch two and four threads / batch four. The second round reverses order. The warm-up is excluded from timing and measured trials disable Hugging Face downloads. Each job starts a fresh process, so timing includes model loading from the remote cache and preview export. Models are not kept resident between trials. One-page runs do not establish multi-page batching gains.

The runner freezes source, labels and code hashes, checks versions and requested settings, and stops at the first execution or validation failure without retrying. It retains every result. It reports elapsed time, pages per minute, peak sampled resident memory, and changes in tokens, literal cells, cell relationships, warnings and page/picture provenance. Labels include signs and original glyphs; differences require review. A faster candidate needs both retention and source-labelled checks before human review. Nothing changes the default automatically. Missing native text, unlabelled pages, OCR and picture meaning still need original-page review. This is parser evaluation, not chatbot/Ragas answer evaluation.

The job admits one PDF up to 50 MiB and 1–10 selected physical pages. One file lock permits one job. It samples the process tree every 250 ms, stops above 4 GiB resident memory or below 512 MiB available memory, and limits execution to 900 seconds. Native allocation spikes can precede a sampled limit; this is not a kernel memory limit. Source bytes, SHA-256, page mapping, Docling JSON, tables and coordinates remain in the output. A partial parse or missing page is a failure. This manual batch worker is not connected to Atlas uploads.

[GitHub bills included compute with a per-core multiplier](https://docs.github.com/en/billing/concepts/product-billing/github-codespaces). Before other monthly usage, 180 core-hours permits 90 hours on two cores, 45 on four, 22.5 on eight, 11.25 on sixteen or 5.625 on thirty-two. Storage has a separate 20 GB-month allowance and still counts while stopped. Choose … → Stop codespace after the job; closing its tab is insufficient. Set a short idle timeout in personal Codespaces preferences. The parser defaults to two inference threads and batches of one; extra machine cores alone do not establish a speedup. Measure a small batch before changing parser parallelism.

### Docling on Azure: proposed first experiment

Docling's local CPU parser does not need a Gemini, NVIDIA or Azure Foundry model key. Azure hosts the container; the parser loads its pinned local model files there. The user's $100 credit is not a separate LLM API key. No Azure/AWS resource was created or credit spent by this review.

Use the remaining personal student Codespaces allowance first for manual parser comparisons if it is available. For an Atlas remote-worker trial, prefer a manually triggered [Azure Container Apps Job](https://learn.microsoft.com/en-us/azure/container-apps/jobs). The following settings are a reviewable starting point, not a deployed configuration or proof that the parser fits:

| Setting | Initial proposal |
|---|---|
| Compute | CPU Consumption workload profile, 4 vCPU / 8 GiB, where region/subscription quota permits. [Consumption-only environments cap at 2 vCPU / 4 GiB](https://learn.microsoft.com/en-us/azure/container-apps/containers); select the compatible environment type. |
| Work | One public official manual; ten physical pages per bounded unit; one parser process; no GPU. Keep project edits in this Windows checkout. |
| Execution | Manual trigger, parallelism 1, completion count 1, replica timeout 900 seconds, retry limit 0 for the first measurement. Enforce one active execution in Atlas; per-execution parallelism alone does not prevent simultaneous job executions. |
| Worker | Reuse the pinned Atlas document_worker and its OCR/table refinements. Preserve selected physical pages and force_ocr_pages. Build/cache models remotely rather than running the heavy build on this laptop. |
| Custody | Keep original SHA-256, Docling JSON, table cells, coordinates, warnings, parser/model versions and measured peak memory. Compare original pages and retained labels before changing the local parser. More RAM does not repair extraction errors. |
| Input/output | Private bounded object storage, least-privilege job identity, validated result hashes and explicit retention. Keep 50 MiB/file and 100 MiB/batch admission limits. Do not expose an unauthenticated upload service or upload private books/site data for the initial trial. |

Azure's [Consumption grants](https://learn.microsoft.com/en-us/azure/container-apps/billing) include 180,000 vCPU-seconds and 360,000 GiB-seconds per subscription/month. At 4 vCPU and 8 GiB, each grant covers 45,000 seconds, or 12.5 replica-hours, if entirely unused and applicable. This is compute arithmetic, not a free-hosting guarantee. Image/model storage, Blob operations, logs, network and other resources can add charges. Confirm account eligibility and remaining grant before activation.
Keep the [student spending limit](https://learn.microsoft.com/en-us/azure/cost-management-billing/manage/spending-limit) enabled. It equals the credit amount and is not an adjustable $5 cap. Use a small trial budget and execution limits together: [budget alerts do not stop resources](https://learn.microsoft.com/en-us/azure/cost-management-billing/costs/tutorial-acm-create-budgets), and cost data can lag. Review the first batch's bill before expanding. If 8 GiB fails, retain the failed measurement and estimate a short-lived larger CPU allocation; do not silently create a Dedicated profile or GPU endpoint.

The Atlas-to-cloud job adapter is not implemented. It still needs authenticated submission, idempotency, cancellation/restart handling and result validation. The existing Dockerfile starts the full API, so a parser job needs an explicit reviewed worker entry point and a build context excluding virtual environments, credentials and source data. Official Docling Serve is another candidate, not a drop-in replacement for Atlas's patched worker. Its [current settings source](https://github.com/docling-project/docling-serve/blob/main/docling_serve/settings.py) defaults to two local workers, no API key and very high file/page/time limits; restrict these explicitly if that service is later compared.

### Azure model API access

This is separate from hosting Docling. In [Microsoft Foundry](https://ai.azure.com/), select the student subscription/project, inspect an eligible model sold by Azure, and review its per-token Standard deployment option and quota. Avoid provisioned capacity for a small comparison. The [deployment guide](https://learn.microsoft.com/en-us/azure/foundry/foundry-models/how-to/create-model-deployments) explains the resource endpoint, deployment name and resource credentials; these are not one subscription-wide AI key. Keep credentials in backend/.env, never chat or frontend variables. Student subscriptions cannot purchase the partner Marketplace SaaS offers described in the provider review.

The user reported a deployed GPT-5 Mini on 30 October. The local normal credential loader found all three AZURE_OPENAI settings without displaying their values. The inference base is `https://<resource>.openai.azure.com/openai/v1/`; the Foundry project URL ending in `/api/projects/<project>` is a different API. The bounded private worker in evaluation-results/azure-access-20261030/screen_azure.py accepts the resource root or v1 inference base and sends the exact deployment name, not a catalogue display name. It pins the user-provided resource host, disables redirects/tracing and uses the existing httpx package. No provider SDK or runtime route was installed.

The worker's default command checks the retained request adapter without loading credentials or calling Azure. `--live --output <new-path>` permits at most eight sequential fixed-evidence attempts, 4,096 completion tokens per call and low reasoning effort. It pauses 20 seconds after calls, keeps a 512 MiB free-memory guard, uses 20-second connection and 180-second read timeouts, and starts no new call without 180 seconds remaining in its 900-second start budget. A timeout does not cancel server-side inference. It stops on any API/transport error and retains HTTP 429 cooldown information. Use a new report path; keep failures. Results and limits belong in AUDIT.md and EVALUATION.md. These settings do not configure the running chatbot.

AWS adds no verified free advantage for this Docling trial. Do not open SageMaker/GPU resources just to obtain an API key. If a VM is considered later, Azure [Stopped (Allocated) remains billed](https://learn.microsoft.com/en-us/azure/virtual-machines/states-billing); deallocation stops VM compute charges while disks/network may remain billable. AWS [hosted endpoints need their own cleanup](https://docs.aws.amazon.com/sagemaker/latest/dg/realtime-endpoints-delete-resources.html); stopping a notebook is insufficient. No AWS entitlement or deployment was tested.

### Inception model evaluation

The official [LangChain example](https://docs.inceptionlabs.ai/integrations/langchain) uses ChatOpenAI with `https://api.inceptionlabs.ai/v1` and INCEPTION_API_KEY. Atlas has not installed that integration or changed its production factory. The private worker in evaluation-results/inception-access-20261030/screen_inception.py uses existing httpx and retained Azure/provider adapter functions instead. Its default command checks payloads without loading credentials or making network calls; `--live --output <new-path>` is a separate direct-API diagnostic, not a LangChain test.

The user confirmed remaining free tokens before inference. The [documented allowance](https://docs.inceptionlabs.ai/resources/faq) is a one-time shared new-account grant, not recurring unlimited access; its exact remaining count was not independently queried. The live catalogue listed mercury-3 and mercury-decide. The initial screen compared Mercury 3 instant/low on seven text cases each, 14 calls maximum, with 4,096 completion tokens per call and temperature 0.5. Both modes passed their seven automatic checks; AUDIT.md records outcomes and limits. Chat is text-only; the original diagram remains explicitly excluded. The [API](https://docs.inceptionlabs.ai/api-reference/chat/create-a-chat-completion) can reset invalid temperatures with a warning, so do not copy NVIDIA's zero-temperature setting. The existing 512 MiB guard, 20-second pause, 20-second connection and 180-second read timeouts remain; the request-start budget is 1,800 seconds. Stop on any API/transport error, preserve any Retry-After, use no retries/tracing/tools/paid fallback, and keep every report. Public/synthetic sources only; no new SDK or framework is needed for this screen.

## Deployment and recovery

Local mode accepts loopback clients only. It does not trust forwarded client addresses. Use one backend worker and one replica.
The Dockerfile includes OCR dependencies. Atlas is run locally; cloud hosting files (Render, Railway, Vercel) were removed on 29 November 2026. The Vercel project's Git connection was disconnected on 30 November 2026 (project kept, not deleted); the public frontend is hosted on Cloudflare Pages (below).
The VM Compose configuration builds a Caddy gateway that serves the frontend and proxies the API on the same HTTPS origin. Browser users sign in through Caddy. All authorised users share the same corpus; this does not provide tenant isolation.
The backend checks an internal gateway token, and its container has no published host port. Do not publish the backend port when using this boundary.
Server-folder ingestion is disabled in gateway mode. Use uploads there.

For a hosted build, set these fields in a protected environment file used with Compose: DOMAIN, ATLAS_GATEWAY_USER, ATLAS_GATEWAY_PASSWORD_HASH and ATLAS_GATEWAY_TOKEN.
Generate the password hash interactively with `docker run --rm -it caddy:2 caddy hash-password`. Use a password manager to generate the internal token. Store a bcrypt hash in single quotes in a Compose environment file so dollar signs stay literal. Do not store the plaintext login password there.
Caddy's [authentication documentation](https://caddyserver.com/docs/caddyfile/directives/basic_auth) requires a hashed password and HTTPS for this scheme.
Compose sets the backend origin to https://DOMAIN and gateway mode. The frontend build uses relative API URLs; no token enters browser assets.

```powershell
docker compose --env-file backend/.env -f deploy/docker-compose.yml config --quiet
docker compose --env-file backend/.env -f deploy/docker-compose.yml up -d --build
```

### Hosted frontend on Cloudflare Pages

The frontend is a static build and can be hosted separately from the backend, for example on Cloudflare Pages (free). One public copy serves every visitor; each visitor still runs their own backend (local development or Docker, README options A and B) and brings their own API keys. The hosted page carries only the interface.

Build settings: root directory `frontend`, build command `npm run build`, output directory `dist`. `frontend/public/_redirects` gives the single-page app its fallback route, so deep links such as `/ask` load. `VITE_API_URL` in the Pages build settings is only the default backend address baked into the bundle; never put a secret in a `VITE_*` variable.

Each visitor sets their backend address in the app (sidebar -> Backend -> Change address). The choice is kept in that browser (`localStorage` key `atlas.apiUrl`) and overrides the build default. The sidebar shows the connection state: connected, unreachable, or answered but unhealthy (see `/api/health`). A page that cannot load names the same address in its error, so a visitor who has not started a backend yet sees what to start and where to change the address.

While no backend is reachable at all, the app runs in demo mode: reads that fail with a network error (or reach an address that returns a web page instead of API data, such as the static host's SPA fallback) serve the bundled Riverbend seed data (`frontend/src/lib/demoData.ts`, the same records `demo/seed_data.py` loads) and every app page shows a "Demo mode — seed data" banner. Writes (uploads, chat runs, syncs, review decisions) are refused with a message instead of failing silently. Health is never faked, so the sidebar still reports unreachable. Any successful real API response turns demo mode off; a backend that answers with an HTTP error (for example health 503) shows the real error and no sample data. A CORS refusal also surfaces in the browser as a network error, so demo mode can appear while the backend is running but `FRONTEND_ORIGIN` is missing or wrong — check both before debugging further.

Backend side, per visitor:
- Set `FRONTEND_ORIGIN` in `backend/.env` to the exact hosted frontend URL (for example `https://your-atlas.pages.dev`, no trailing slash) and restart the backend. Preview deployments have different origins; add each one comma-separated to `FRONTEND_ORIGINS`, or test against the production URL. Do not use a wildcard to solve an origin error.
- Local mode accepts loopback clients only, so with a local backend the browser must run on the same machine as the backend. The hosted page can be opened from anywhere; its API calls still go to the visitor's own machine.
- A gateway-mode backend behind the Caddy login cannot be called cross-origin from the hosted page: the browser does not send the gateway login on API calls, and no token enters browser assets. For a hosted backend, use the VM Compose stack above, which serves its own frontend copy on the same HTTPS origin.

After a model-key or internal-token change, recreate the affected services. Keep the same internal token in the gateway and backend:

```powershell
docker compose --env-file backend/.env -f deploy/docker-compose.yml up -d --build --force-recreate backend caddy
```

The local examination does not require a gateway password. Keep it bound to 127.0.0.1 and configure the actual frontend origin.
A different Vite port must be added to FRONTEND_ORIGINS. Do not use a wildcard to solve an origin error.

Apply the schema before startup. Runs, their inputs and replayable events are stored in Postgres. A database lock enforces one active worker process; a second API process fails startup. Restarted work resumes from retained inputs, skipping documents already processed. After three interrupted attempts, the job becomes an error and keeps its input; inspect it before manually re-uploading or reprocessing. Explicitly cancelled jobs stay cancelled. Re-upload or reprocess to retry a failed/cancelled job.
Successful jobs clear their queued input bytes after the original document is retained. Failed/cancelled inputs and job history are kept for 30 days and pruned on startup. These inputs contain source files; protect database backups accordingly.
A failed queue worker makes health return 503. Restart the service after resolving the database problem.
`/api/health` also lists `checks.alerts` for the rolling 24 hours: failed upload jobs, failed provider attempts, a provider HTTP 429 cooldown and Google daily use at 80% or more of the local allowance. Alerts do not change the status code. They read only the local ledger, so other clients' usage and the actual account quota stay unknown.

`checks.storage` reports database size, original-file bytes, the page-cache size (0: no page cache exists yet) and free disk, with a warning below UPLOAD_MIN_FREE_DISK_MB.

Original files live in `document_originals` (document ID, SHA-256, media type, size, bytes), not in the parse JSON, so the document list and status queries read only small columns. Upgrading an existing database moves them: back up first (below), then run `backend/manage.py upgrade`. For each document it copies the original, checks its SHA-256 against the parse, and only then removes the JSON copy; a mismatch keeps the JSON copy and makes the command exit 1. An uploaded image keeps its own bytes; its converted PDF view is dropped. `manage.py check` fails while any parse still holds inline bytes. Until the upgrade runs, earlier documents show "Original file unavailable". This checkout's application database has not been upgraded yet.

Original files and all queue data live in PostgreSQL. A backup must include document_parses, document_originals, source revisions, review decisions, graph publication state and runs, run_events and run_items, rather than only graph tables.
Use pg_dump in custom format, then restore into a separate PostgreSQL instance with the same major version and required extensions. For local Compose, use `exec -T db pg_dump -U postgres -d atlas -Fc -f /tmp/atlas.dump`, then `cp db:/tmp/atlas.dump` to a protected local path, supplying the same Compose/environment flags.
Do not pipe a binary backup through Windows PowerShell text redirection.

A public-schema-only Supabase backup excludes provider auth/storage and may omit extension creation. Inspect `pg_restore --list`; install pgvector in the original namespace before restoring. If the target already has an empty public schema, use a reviewed restore list that omits the duplicate SCHEMA public entry. Do not drop the source database or its volume to make a restore work.
Use `pg_restore --exit-on-error --no-owner --no-acl --use-list=restore.list --dbname=TARGET backup.dump` only against the separately prepared target. Verify document counts and decode an original file to compare its SHA-256 with the source manifest. Merely listing a backup does not verify recovery.
The 28 October restore check recovered all 17 documents from the pre-change backup and matched the original uploaded PDF's byte hash. Failed setup attempts were retained beside the passing check.
The 29 November rehearsal (WP-21) dumped the test database with `pg_dump -Fc` (211 list entries) and restored it into a new scratch database in 3.7 s. Row counts matched for runs, run events, run items, parses, originals, passages and checkpoints, and all 3 originals matched their SHA-256. An attempt into an already existing scratch database failed and is retained.

### Release record and checkpoint pruning
- `manage.py release-record` writes `evaluation-results/releases/release-<sha>-<time>.json`: the Git SHA and whether tracked files differ, prompt version hashes, both model chains, visual, embedding and rerank models, parser and chunking versions, cache settings, the evidence paths in IMPLEMENTATION_PLAN.md's status table and, as known limits, every row there that is not done. It reads no secret and calls no service.
- `manage.py prune-checkpoints --older-than-days 30` deletes the checkpoint threads of runs that finished before the cutoff, and threads whose run row the startup prune already removed. Run rows, stages and events stay. Unfinished and paused runs keep their threads. Finished chat turns already delete their own thread.

### Load and restart limits (WP-21, 29 November 2026)
Measured offline on the test database with the test provider, embeddings off and memory sampled every 0.25 s (`evaluation-results/wp21-scale-recovery-20261129/`):
- 20 queued 20-page uploads with a restart after the fifth finished: all 20 done in 5.3 s; the interrupted run resumed on its second attempt. Two chat runs ran alongside an upload and finished. Peak backend memory 132 MB; free RAM stayed at 796 MB or more.
- One 1,000-page native-text PDF with a restart while it ran: done on the second attempt, 1,000 pages and 1,000 passages, 1.4 s, peak 143 MB. Its pages hold one short line each, so this bounds queue and parse overhead, not dense manuals or embedding time.
- Restart tests cover every run kind: chat turn, RCA, compliance, connector sync, records import, document ingest and reprocess, and asset extraction. All 16 passed.

Graph publication is transactional. Its fingerprint must match current source records before asset workflows run. A failed publication preserves the previous graph but blocks its use against changed records; sync/retry before diagnosis. Selected-document questions do not depend on the asset graph.
Before hosting, verify the actual domain, certificate, login, upload, answer, refusal, provider failure and recovery on that host. The local gateway image build and configuration check do not establish a deployed TLS service.
