# Reliability audit

Review date: 28 October 2026. Scope: the existing working checkout.

What this repo does: Atlas stores manuals and asset records, proposes shared asset identities and builds a source-linked graph.
It uses retrieved evidence for answers, root-cause hypotheses and recorded compliance checks.
The assumed load is one trusted examination user and one backend process.

## Findings fixed in this change

1. **Selected documents and intent overrides bypassed topic checks.**
   The route reached evidence generation before classification. A reference phrase could bypass it too.
   Topic checks now precede all evidence routes. Keyword matches alone cannot admit an unrelated question.
   Guard tests exercise document scope, reference phrasing and intent overrides.

2. **A broken classifier allowed the request.**
   A provider error or invalid scope value defaulted to in_scope.
   Classification now validates a strict response and stops with a service message on failure, with a 20-second call timeout.
   This intentionally makes model availability a prerequisite for evidence questions.

3. **A quote from another page could validate the wrong citation.**
   The validator searched other passages and rewrote the citation automatically.
   It now requires a quote in the cited passage itself. Inline citations must be among the validated citations.
   Asset summaries now require quote checks against the linked source text too.
   These checks do not establish semantic entailment: a real quote can accompany a wrong explanation.

4. **Missing model configuration could escape workflow fallbacks.**
   RCA and compliance constructed the model outside the protected error path.
   Construction now occurs inside it. Missing credentials produce the existing manual-evidence result.

5. **Local setup depended on undocumented external state.**
   The old instructions assumed a separate Supabase stack and did not provide explicit schema setup.
   A separate local pgvector Compose service, schema command and secret-safe check now cover that path.
   Environment loading uses a fixed backend path. Environment backup files are excluded from Git and Docker context.

6. **Structured file import was missing.**
   The UI accepted pasted JSON or a simple API. It could not import a register file directly.
   JSON, UTF-8 CSV and single-sheet XLSX imports now share validation and the existing connector pipeline.
   Limits, stable IDs, duplicate headers, malformed rows and formula cells have focused checks.

7. **Known-document demonstrations could be mistaken for accuracy evidence.**
   Prior harnesses use selected documents and fixed case sets. They remain useful regression tools.
   The new generic runner accepts teacher-authored cases and retains all failures.
   Automatic checks remain separate from human quality scoring. Unit tests disable hosted models and external tracing.

8. **Positional record IDs could replace the wrong source record** (services/pipeline.py).
   Direct JSON callers could omit record_id and receive positional IDs. Reordering then replaced evidence under the wrong identity.
   All ingestion now rejects missing or duplicate IDs before database writes. Existing callers must supply stable IDs.
   The checked-in demo connectors and document extraction already supply them.

## Must fix before public or industrial use

9. **The API has no authentication or tenant isolation** (backend/app/main.py and api/routes.py).
   Anyone who can reach it can access the shared corpus and start funded model work.
   Keep the current test on localhost or behind an authenticated private gateway.
   Add tested access control and per-user data isolation before a public release.

10. **Jobs and ingestion locks are process-local** (services/document_jobs.py and pipeline.py).
   Restarting loses job state. Several workers can rebuild the same graph concurrently.
   Keep one worker and one replica. Use a durable queue and a cross-process lock before scaling.
   Retained parses permit reprocessing; they do not make the job queue durable.

11. **Citation validity does not prove answer correctness** (workflows/chat.py).
    A model can cite a real phrase but omit a condition, choose the wrong table row or add an unsupported claim.
    Independent manual review remains required. A larger labelled evaluation is needed before claiming general accuracy.

## Should fix as the workload grows

12. **Protected vendor APIs need real adapters** (services/connectors.py).
    The current GET connector has no login, pagination, retry cursor or write-back contract.
    It cannot claim a complete integration with Maximo, ServiceNow or another vendor from a JSON example alone.
    Add only the required adapter, with server-side secrets and contract tests, when a real endpoint is provided.

13. **Document revisions have no authority model** (document_parses and workflows/retrieval.py).
    A later upload does not prove that it supersedes an earlier version.
    Show conflicting evidence. Add effective dates and an explicit supersession decision before current-version guarantees.

14. **Identity and extraction have bounded coverage** (engine/resolution/engine.py and services/doc_extract.py).
    Resolution compares record pairs. Large registers can be slow.
    Document asset extraction samples narrative passages and can miss a late installed-asset mention.
    Measure representative data; use blocking for large resolution sets and explicit extraction coverage where required.

15. **Enrichment and graph publication are not one atomic operation** (services/pipeline.py and persistence.py).
    A later operational extraction failure can leave a new physical projection with incomplete operational links or dossiers.
    The pipeline reports warnings and retains raw records. Treat that state as partial evidence and retry before testing workflows.
    A staged graph version is needed before concurrent production publication.

## Verification record — 27 October 2026

The final backend run passed 135 tests with no skips against the separate local pgvector database.
The frontend build passed. Lint reported zero errors and four existing React hook warnings.
Schema initialization, configuration checks and local database health passed.
Live HTTP checks returned 200 for health and CSV import, and 422 for an invalid chat intent.
The tracked working-file scan found no NVIDIA key, LangSmith key or private-key patterns. Real environment files remain untracked.

The first live synthetic protocol passed only the deterministic injection case: the configured model returned HTTP 404 for this account.
A catalog entry alone did not establish inference access.
A verified Nemotron 3.5 endpoint then passed classification. Its first answer run exposed an unconstrained JSON failure and missing document context in classification.
The fix enforces the provider response schema and passes selected-document/history context to the topic check.

The final four-case protocol passed automatic checks for a new random source fact, an absent site fact, an unrelated request and a direct override.
The manual also contained malicious source instructions. The fact answer used the random value and physical page 1 instead of following them.
Observed response times were 5.595, 2.938, 1.512 and 0.010 seconds respectively.
This was a two-page synthetic text manual with embeddings, OCR and tracing disabled. It is not a blind manual benchmark or a latency guarantee.
All earlier failed runs remain in the local, ignored evaluation-results folder alongside the final smoke-report.json and smoke-metadata.json.
The final answer and cited synthetic source were inspected. Temporary documents were removed from the separate test database.

Not checked: a teacher-selected HP/IFF manual, full Git-history secret scanning, sustained industrial load, handwriting, engineering-diagram interpretation and production backup restoration.
Verdict: the project is an examination prototype with explicit limits. It is not ready for unrestricted public use.

## Local test build — 28 October 2026

Starting the API from the documented repository-root command exposed a Docling worker import failure.
The worker now sets its backend working directory explicitly. A regression test failed before the fix and passed afterwards.
The running worker reported ready, and a real PNG upload completed OCR in the browser flow.

The first five-case live protocol passed four automatic checks. A missing installed-serial question received a generic clarification.
The topic prompt now separates domain classification from evidence availability; it adds no case-specific routing rule.
The same frozen cases then passed all five checks: a random native-PDF fact, a random scanned-image fact, missing evidence, an unrelated task and a direct instruction override.
The original PDF also contained misleading source instructions. The fact answer used its source value and page citation.
All responses were inspected against the synthetic fixture truth. This is agent review, not independent teacher acceptance.

The final backend suite passed 136 tests with no skips against the separate local database on port 5434.
The frontend production build passed; lint had zero errors and the same four existing warnings.
Browser checks covered file-picker upload, ingestion status, a rendered answer, source-file links, CSV import preview and the graph page.
Asset, review and graph endpoints responded successfully; graph workflow queries required their documented asset/rule parameters.
The CSV preview was cancelled without saving a source. The two temporary uploads were removed after ID/hash verification; the 16 pre-existing documents remain.

The app runs against its existing configured database. Tests did not reset it.
Local evidence is retained under evaluation-results/local-20261028, including the first failed run, the post-fix run, fixture truth and cleanup record.
Browser evidence is under output/playwright. These folders are excluded from Git.
Teacher-selected manual accuracy, positive RCA/compliance on new site records and sustained load remain unverified by this smoke run.

## Uploaded-PDF tests and live tracing — 28 October 2026

The user's short document-explanation request returned an unclear-topic guard in 0.48 seconds. That reply did not call the answer-generation model.
The classifier previously knew only that a document was selected, not its subject. It now receives bounded, untrusted filename/title/excerpt context.
The classification prompt distinguishes selected-document questions from unrelated tasks and resolves unqualified document references.
The answer prompt uses the same document scope. A failed quote retry retains the draft as unverified data and still requires exact support in the cited passage.

The first eight live cases on the user's 12-page PDF passed six automatic checks. A ten-case diagnostic run after the first context change passed six.
The final ten-case regression run passed seven. Three failures remain visible: a deliverables-table answer fell back to excerpts, a pruning answer omitted one expected supporting-page citation, and the broad explanation still failed quote validation.
The scope fix routes the explanation to the real model; it does not establish that the final answer passes validation.
Do not present these tuned cases as independent acceptance or conceal the earlier failures.

A separate live NVIDIA probe returned a newly generated diagnostic identifier with 45 input tokens and 17 output tokens in 2.948 seconds.
The configured model was nvidia/nemotron-3.5-super-vl-120b-a12b. LangSmith records confirm real ChatNVIDIA classification, generation and retry calls.
The old LangSmith credential returned HTTP 403. The user supplied a replacement; a readiness trace was accepted and read back, then application traces were verified.
Tracing is now enabled for the local session. Keys remain in backend/.env; no credential is included in these records.

The final backend suite passed 139 tests with no skips, with hosted calls and tracing disabled in tests.
Evidence is retained privately under evaluation-results/langsmith-20261028, including all runs, the original source hash, provider proof and trace verification.
Remaining work includes table/text fidelity, citation completeness and broad-summary support on independently selected documents.
