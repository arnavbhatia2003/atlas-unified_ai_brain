# Product requirements

Status: local academic prototype. Owner: Arnav Bhatia. Reviewed: 27 October 2026.

## Problem and users

An operator must combine records from several asset systems. These systems use different field names and identifiers.
Manuals describe products and procedures. Site records describe installed equipment and observed events.
Atlas must keep that distinction while it combines evidence.

The primary user is a student or teacher who tests uploaded manuals.
A secondary user reviews possible asset matches, failures and recorded maintenance obligations.
The supported operating load is one trusted user, one backend process and one ingestion job at a time.

## Required behavior

| ID | Requirement | Acceptance evidence |
|---|---|---|
| R1 | Accept PDF, PNG and JPEG manuals. Keep original bytes and physical page references. | Document ingest and contract tests; manual page review. |
| R2 | Accept JSON, UTF-8 CSV and XLSX asset records. Sync a public JSON API. | Import tests; connector and graph integration checks. |
| R3 | Keep source identities and revisions. Repeated imports must not duplicate unchanged records. | Source revision contract test. |
| R4 | Combine records only when identity evidence supports a match. Flag uncertainty and conflicts. | Resolution tests; independently labelled matching cases. |
| R5 | Build a physical and operational graph with source links. | Projection, graph-query and workflow tests. |
| R6 | Answer manual questions from retrieved evidence. Preserve model names, units, conditions and exceptions. | Teacher-authored cases and human review. |
| R7 | Limit document evidence to the selected upload. Report missing evidence and incomplete parsing. | Chat router tests; wrong-model and missing-answer cases. |
| R8 | Decline unrelated requests and instruction overrides. A failed topic check must stop the request. | Guard tests and live adversarial questions in each scope. |
| R9 | Run RCA only with observed failure evidence. Check compliance against recorded rules and matching completion records. | RCA/compliance tests; human review of hypotheses and rule periods. |
| R10 | Support local setup and credential replacement without source edits or data reset. | Operations guide, setup checks and restart smoke test. |

## Answer contract

An answer must cite its evidence. Every generated answer is checked for known citation handles.
Document and asset answers also require exact supporting text from each cited passage.
These checks detect missing evidence links. They do not prove factual correctness or complete reasoning.

If the answer is absent, say that the sources do not establish it.
If generation fails, label the output as source excerpts.
If topic classification fails, report that service failure and ask the user to retry.
Do not treat a reference manual as proof of current site conditions.

## Acceptance method

The teacher selects manuals and questions without prior tuning of the application.
Include direct facts, procedures, tables, model-specific limits, missing facts, conflicting versions and unrelated requests.
Agree the required quality threshold before the run. Record every attempt and review the cited pages.
Use EVALUATION.md for the process. Passing unit tests is not a chatbot accuracy score.

## Limits

The prototype does not control equipment or write to source asset systems.
It does not provide safety approval, legal certification or a guarantee of complete identity resolution.
The current API connector supports a public, unauthenticated JSON GET response.
Vendor authentication, pagination, webhooks and write-back need separate adapters and acceptance tests.
Handwriting, diagram interpretation and all file formats are outside the tested contract.
Public multi-user operation requires access control and tenant isolation before release.
