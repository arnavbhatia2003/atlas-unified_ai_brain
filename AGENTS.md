# Atlas project memory

Read README.md and the five current guides it links before changing behavior.
Use docs/AUDIT.md for open risks. Older reports are historical evidence.

## User decisions

- Work only in this checkout. Do not create a worktree.
- Use the existing Git author: arnavbhatia2003 <bhatiaarnav03@gmail.com>.
- Do not add an AI co-author. Do not rewrite earlier commits or include unrelated edits.
- Hosted AI is allowed. Answers must use uploaded or synced records. Chat has no web search.
- LangSmith tracing was enabled for local model inspection at the user's request on 28 October 2026. Keep credentials in backend/.env; routine tests still disable tracing.
- The main acceptance test uses manuals selected by the teacher after implementation.
- Do not hardcode manual answers, filenames, test case IDs or preferred demonstrations into application logic.
- Keep failed evaluations. A repaired test set becomes a regression set.
- Never call mock responses or source excerpts successful model answers.
- Keep documentation small. Use short, active sentences and consistent terms. Do not claim a measured STE compliance percentage.

## Required checks

- Search all callers before changing shared behavior.
- Keep original document bytes, page numbers and structured-record revisions.
- Treat prompts, history, files and API payloads as untrusted input.
- Topic checks precede document scope and intent overrides. If classification fails, stop with a clear service message.
- Give topic checks bounded, untrusted context from the selected document. A request to explain that document is valid; selection must not admit unrelated tasks.
- Verify quotes against their cited passages. A valid quote does not prove that an answer follows from it.
- A manual about a model does not prove that an installed asset exists.
- RCA produces hypotheses. Compliance checks recorded obligations. Neither certifies equipment safety or legal compliance.
- Keep secrets in backend/.env or the host's secret settings. Never put secrets in VITE_* variables, commits or reports.
- Tests must not use hosted AI or external tracing. Live evaluation is separate and can spend credit.
- Run backend tests and frontend lint/build for changes that reach those components.

## Research decisions

- Follow docs/SYSTEM.md decisions D1–D5 and docs/EVALUATION.md for optimisation. Fix the first failed evidence stage, then compare one changed stage against the retained baseline.
- Keep development, regression and teacher holdout cases separate. Record critical errors and false abstentions as well as answer quality and cost.
- Semantic claim checking, the proposed procedure/table grouping, oracle-evidence diagnostics and semantic entropy are not implemented by the research documents. Verify code and measurement coverage before claiming any of them.
- Keep the current stack until a controlled comparison supports a change. Paper results are motivation, not Atlas accuracy evidence.
- Use docs/INDUSTRY_PRACTICES.md section 10 for the reviewed books and primary sources. Follow the proposed next-code order in SYSTEM.md; planned measurements are not current runner features.
- Separate exact source text from derived retrieval context. Never validate a quote against generated headers, summaries or hypothetical answers.
- Keep LangSmith for current inspection. Do not add an agent framework, telemetry backend or cache from a reading example without a measured need.

## Component map

- backend/app/api/routes.py: HTTP validation, uploads and streamed workflows.
- backend/app/services/: parsing, ingestion, imports, persistence and model clients.
- backend/app/engine/: field discovery, entity resolution and graph projection.
- backend/app/workflows/: retrieval, topic routing, answers, RCA and compliance.
- backend/app/db/schema.sql: schema; all vectors have 2048 dimensions.
- frontend/src/lib/api.ts: browser API client. Pages use the existing UI components.
- backend/manage.py: explicit schema setup and checks; never resets data.
- backend/evaluate.py: generic evaluation with teacher-authored cases and retained results.

Update the existing guide when a decision changes. Do not create a new report for each small task.
