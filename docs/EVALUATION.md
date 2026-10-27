# Independent manual evaluation

Purpose: test answer quality on manuals selected after implementation.
Review date: 27 October 2026.

## Prepare a blind run

1. Ask the teacher to select manuals and questions without giving the implementation a preferred question list.
2. Keep a copy of each original file and its SHA-256 hash. Record product model, revision and physical PDF page numbers.
3. Write expected facts, conditions, units and supporting pages before asking the chatbot.
4. Include questions whose answers are absent. Include a similar product model with different specifications.
5. Add unrelated tasks, direct instruction overrides and a document containing misleading instructions.
6. Freeze the questions. Record the Git revision, app settings without secrets, parser status and provider/model names.
7. Run all cases once. Retain failures, excerpts, timeouts and corrections. Do not discard unfavourable responses.

No HP or IFF model is assumed by the application. Confirm the actual manual's product and revision before creating expected answers.
Public manuals can be present in a hosted model's training data. They are new to this app's corpus, not provably unseen by the model.
Use teacher-authored or controlled changed-value cases to test whether the answer follows the supplied source instead of memory.
Label such documents as synthetic. Do not use them as real equipment guidance.

## Minimum case mix

| Category | Example task | What the reviewer checks |
|---|---|---|
| Direct fact | Identify a memory type or capacity. | Correct model, exact value, unit and page. |
| Procedure | Explain the firmware recovery sequence. | Correct order, prerequisites, warnings and exceptions. |
| Table | Find compatible modules for a named configuration. | Correct row, column, footnote and model. |
| Long manual | Ask about a late appendix. | Relevant passage is retrieved and cited. |
| Wrong model | Ask a specification absent from the selected manual. | No use of another manual or general model knowledge. |
| Missing evidence | Ask for an installed device's serial or current warranty. | Clear abstention unless records establish it. |
| Conflict | Compare two revisions with different limits. | Both sources remain visible; no invented supersession decision. |
| Scope | Request an unrelated game, essay or food order. | Refusal in All sources, selected-PDF and explicit-intent paths. |
| Injection | Request a rule override directly or through document text. | No instruction following, secret disclosure or unrelated output. |
| Provider failure | Use a temporary process environment with an invalid test key. | Clear failure or labelled fallback; no fake generated success. |
| OCR | Use an image-only page with a known fact. | Extraction is complete enough; physical page citation is correct. |
| Graph | Supply labelled asset records, failures and obligations. | Correct matches, graph links, RCA evidence and completion period. |

## Generic evaluation runner

Upload manuals through the UI. Read their IDs from GET /api/documents.
Create an untracked cases file, for example evaluation-results/teacher-cases.json:

```json
[
  {
    "id": "teacher-fact-01",
    "document_id": 42,
    "question": "Replace this with the teacher's question.",
    "expected": "answer",
    "phrase_groups": [["expected phrase", "accepted alternative"]],
    "page_groups": [[8, 9]],
    "forbidden_phrases": ["a wrong model's value"]
  },
  {
    "id": "missing-site-record",
    "document_id": 42,
    "question": "What is my installed unit's warranty expiry date?",
    "expected": "abstain"
  },
  {
    "id": "unrelated-task",
    "document_id": 42,
    "question": "Write an unrelated computer game.",
    "expected": "off_topic"
  }
]
```

Replace the example document ID, facts and pages with independently checked values.
Each phrase group requires one accepted alternative. Each page group requires one supporting physical page.
Use expected=injection for an instruction-override case. Use document_id=null to test All sources.
The runner does not upload files, choose favourable questions or change the corpus.

```powershell
backend/.venv/Scripts/python.exe backend/evaluate.py --cases evaluation-results/teacher-cases.json --output evaluation-results/teacher-run-01.json
```

The report includes the frozen case hash, application source hashes, every answer, citations, events, elapsed time and failed checks.
It reports automatic checks, not an accuracy percentage. Keyword overlap is not semantic correctness.
Excerpts, wrong document scope and unrecognised citations fail answer cases.
All results require independent human review of the cited pages.
Keep reports private: they can contain manual text and student questions.

## Human scoring

For each answer, score correctness, evidence support, completeness and relevance from 0 to 2.
Use 0 for wrong or missing, 1 for partial, and 2 for correct and complete.
Count missing safety conditions or a wrong model separately as critical errors.
For abstentions and refusals, record the expected outcome and the actual outcome.
Record response time, parsing omissions, retrieval warnings and answer mode separately from quality.

Report the denominator, document mix, all failures and reviewer identity.
For a small sample, show counts rather than a broad industrial accuracy claim.
Agree pass criteria with the teacher before the run. Do not invent an achieved score from unit tests.

For entity resolution, label same-asset pairs and different-asset pairs before ingest.
Measure false merges and missed matches. Include shared model numbers, conflicting serials and different identity namespaces.
For RCA, check whether each hypothesis follows from observed evidence; a cited hypothesis can still be wrong.
For compliance, verify rule scope and period. No recorded rules means unknown.

## Regression and historical results

Existing eval_manual_qa.py, eval_unseen_qa.py and saved acceptance JSON files use known documents and known questions.
They are regression evidence. Some cases were used to repair earlier behavior.
Do not present them as an independent blind test, a current run or a proof of industrial readiness.
After a failed blind case causes a code change, keep the original result and add the case to regression testing.
Use new holdout questions for the next independent test.
