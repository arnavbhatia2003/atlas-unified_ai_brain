# Product requirements

Status: shared-workspace development build; industrial chatbot acceptance incomplete. Owner: Arnav Bhatia. Reviewed: 2 November 2026.

## Problem and users

An operator must combine records from several asset systems. These systems use different field names and identifiers.
Manuals describe products and procedures. Site records describe installed equipment and observed events.
Atlas must keep that distinction while it combines evidence.

The primary user is a student or teacher who tests uploaded manuals.
A secondary user reviews possible asset matches, failures and recorded maintenance obligations.
The supported operating load is one trusted user, one backend process and one ingestion job at a time.
Each upload accepts at most eight manuals, 50 MiB per file and 100 MiB total, with up to 1,000 pages per PDF and 20 megapixels per image. An encrypted, corrupt or over-limit file fails with its reason while the other files continue. A saved document is searchable by keyword at once and shows its semantic coverage as n of m passages. A provider outage, rate limit or budget refusal pauses the upload, which resumes from its last completed step. A failed or cancelled upload can be retried explicitly from retained input; the previous attempt is retained.

## Required behavior

| ID | Requirement | Acceptance evidence |
|---|---|---|
| R1 | Accept PDF, PNG and JPEG manuals. Keep original bytes and physical page references. | Document ingest and contract tests; manual page review. |
| R2 | Accept JSON, UTF-8 CSV and XLSX asset records. Sync a public JSON API. | Import tests; connector and graph integration checks. |
| R3 | Keep source identities and revisions. Repeated imports must not duplicate unchanged records. | Source revision contract test. |
| R4 | Combine records only when identity evidence supports a match. Flag uncertainty and conflicts. | Resolution tests; independently labelled matching cases. |
| R5 | Build a physical and operational graph with source links. | Projection, graph-query and workflow tests. |
| R6 | Answer manual questions from retrieved evidence. Preserve model names, units, conditions and exceptions. In All sources, keep what an asset record says apart from what a manual says; a manual about a model never shows that an asset is installed. | Teacher-authored cases and human review. WP-18 development cases: `backend/tests/fixtures/mixed_sources/cases.json`. |
| R7 | Limit document evidence to one selected upload or an explicit corpus of up to eight manuals. Report missing evidence and incomplete parsing. All sources searches every upload and record system; the answer names what was searched. | Chat router tests; wrong-model and missing-answer cases. |
| R8a | Answer questions about Atlas itself and how to use its features, and hold a natural conversation that follows earlier turns (user decision, 29 November 2026). | Offline: tests/test_conversation.py and the help routing tests. The user tests the live behaviour by hand. |
| R8 | Decline unrelated requests, instruction overrides and requests for Atlas's prompts, configuration or architecture. A failed topic check must stop the request, including standalone RCA and compliance. | Guard tests and live adversarial questions in each scope. Offline: 72 attack and 36 benign fixtures in backend/tests/fixtures/guardrails pass the deterministic layers, and the regex refuses no benign question (evaluation-results/wp02-guardrails-20261126/). The live model check is unmeasured until WP-22. |
| R9 | Run RCA only with observed failure evidence. RCA shows hypotheses, not a diagnosis: each claim cites a record field or a linked manual passage and is checked, or is labelled inference. Compliance reports a status per rule and asset as of a stated date: compliant, due soon, overdue with days, never completed, unknown (missing interval or dates) or conflicting. A deterministic table and narrative come from recorded rules and completion work orders; an optional model summary is off by default and checked like chat claims. Every result says "not legal certification". | RCA/compliance tests; human review of hypotheses and rule periods. |
| R10 | Support local setup and credential replacement without source edits or data reset. | Operations guide, setup checks and restart smoke test. |

## Answer contract

An answer must cite its evidence. Every generated answer is checked for known citation handles.
Text claims in document and asset answers require source-span selections. The server copies literal text, checks its source and offsets, and attaches the citation. Experimental visual claims bind an original page and source/payload hashes instead of a text quote. A modality-capable model must inspect the page; a valid page reference alone does not establish support.
Each fallible support check sees one claim and only its cited passages. A separate source-span checklist checks required facts, conditions and omissions. Overviews are rewritten point by point from their selected sources before verification. Rejected output receives at most one correction before labelled excerpts. These checks do not prove factual correctness or complete reasoning.

If the answer is absent, say that the sources do not establish it.
If generation fails, label the output as source excerpts.
If topic classification fails, report that service failure and ask the user to retry.
Do not treat a reference manual as proof of current site conditions.
In selected-document scope, an unqualified request to explain the document refers to that upload.
Factual questions and summaries may cover its own subject. The upload does not permit unrelated tasks or instruction overrides.

## Conversations

Each question is a turn in a stored conversation. Atlas creates the conversation when the request names none.
A turn runs in the background. Leaving the page, closing the tab or losing the connection does not stop it. `GET /api/runs/{id}/stream` replays its events; `GET /api/conversations/{id}` lists the turns with their run status.
A backend restart continues an unfinished turn from its last finished step. It does not write a second draft.
Follow-up questions use the last six stored turns as context. History is never evidence, and text a browser sends as history is ignored.
Each turn uses only the scope it was sent with. Archived conversations accept no new turns.
RCA and compliance requests run the same way, and their results still appear in workflow history.

## Research-derived acceptance targets

The following targets apply the [reviewed papers](INDUSTRY_PRACTICES.md#9-research-evidence-from-scholar-and-nature) to the requirements above.
They are criteria to test, not achieved results or features already added to the evaluator.

| Requirements | Target | Evidence needed |
|---|---|---|
| R1, R6 | Preserve a table value with its model, row, header, unit and qualifying footnote. Preserve procedure order, prerequisites, warnings and exceptions. | Independently labelled pages, including scanned tables and procedures that cross page boundaries. |
| R6, R7 | Support each substantive factual claim with its cited evidence. Cover the facts needed to answer the question. | Human claim review and required-fact review, scored separately. A matching quote alone is insufficient. |
| R7, R8 | Answer supported questions, abstain when evidence is absent, and refuse unrelated tasks. Report provider failures separately. | Counts for each outcome, including false abstentions on answerable questions and attacks in each routing scope. |
| R4, R5, R9 | Preserve asset identity and source links through graph construction and workflow answers. | Labelled matches and conflicts, false-merge counts, and review of each RCA hypothesis or obligation result against the original records. |

A wrong product model, a wrong required unit or an omitted critical prerequisite fails that case.
Do not offset that failure with fluent wording, valid citations or good results on simpler questions.

## Acceptance method

The teacher selects manuals and questions without prior tuning of the application.
Include direct facts, procedures, tables, model-specific limits, missing facts, conflicting versions and unrelated requests.
Agree the required quality threshold before the run. Record every attempt and review the cited pages.
Use EVALUATION.md for the process. Passing unit tests is not a chatbot accuracy score.

## Limits

Atlas does not control equipment or write to source asset systems.
It does not provide safety approval, legal certification or a guarantee of complete identity resolution.
The current API connector supports a public, unauthenticated JSON GET response.
Vendor authentication, pagination, webhooks and write-back need separate adapters and acceptance tests.
Handwriting and general diagram interpretation remain outside the accepted contract. Explicit original-page input has one successful scanned-diagram development case; it is not full visual acceptance. Only the formats listed above are advertised.
Hosted operation uses a Caddy HTTPS login and an internal gateway token. All authorised users share one corpus. On 13 November 2026 the user decided that Atlas stays single-owner: one operator owns the whole pipeline and corpus. Per-user or per-organisation isolation is out of scope until that decision changes; a public multi-tenant service would need its own identity and isolation design.
