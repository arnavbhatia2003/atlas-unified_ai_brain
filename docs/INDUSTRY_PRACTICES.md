# Industry practices for building and testing Atlas

Research dates: 27–28 October 2026. Scope: document ingestion, data integration, entity resolution, knowledge graphs, grounded chat, RCA and compliance.

This is a research and implementation guide. It does not claim that Atlas already implements each practice.
Company examples below come from primary sources. They establish reported use, not independent proof of performance.
Section 9 adds scholarly evidence, with publication status, method limits and implications for Atlas.
Section 10 reviews the supplied books and primary engineering sources, then maps them to the next documentation and implementation decisions.
Recommendations for Atlas are engineering judgments based on those sources and the current codebase.
The examination permits hosted AI, but answers must use uploaded or synced evidence. Researching this guide does not add internet search to chat.

## 1. What organisations actually use

| Organisation and sector | Documented use | What Atlas should learn |
|---|---|---|
| Siemens, manufacturing | Siemens reported a Copilot deployment on soldering machines in its Erlangen factory. It connects machine messages with machine history, manuals and spare-parts information. [Factory deployment, November 2024](https://press.siemens.com/global/ro/node/7042). | Scope assistance to a particular asset and task. Combine manuals with recorded operational history. |
| Siemens Asset Essentials, maintenance software | Its Maintenance Copilot uses linked PDF manuals and maintenance records. Documentation describes manual/page references and explicit missing-data responses. Its manual question feature does not search external sources. [Product documentation](https://help.assetmanagement.siemens.com/help/Content/Documentation/Maintenance/Asset%20Essentials/EnterpriseFeatures/AI-Driven%20Capabilities/Maintenance%20Copilot.htm). | A useful industrial assistant can have a bounded evidence scope. Keep product documentation separate from the installed asset's history. |
| Aker BP and Cognite, oil and gas | Cognite reports combining information from four source systems in a maintenance dashboard, with access to individual work orders. [Customer account](https://www.cognite.com/en/resources/customer-stories/dataops-oil-gas-critical-equipment-overview). | Connecting identifiers and source records is core product work. A chatbot interface cannot repair missing or inconsistent equipment data. |
| Airbus, Qantas and Jetstar, aviation | Airbus reported adoption and ongoing implementation of Skywise Predictive Maintenance, using aircraft information and abnormal behaviour to anticipate failures. [Adoption report, February 2024](https://www.aircraft.airbus.com/en/newsroom/press-releases/2024-02-qantas-and-jetstar-airways-to-optimise-operations-with-skywise). | Predictive maintenance requires operational measurements and validation. Answering a manual question alone does not establish a predictive maintenance capability. |
| Morgan Stanley, financial services | OpenAI's customer account describes expert grading, representative evaluation datasets, retrieval improvements and daily regression questions for its assistants. [Evaluation case study](https://openai.com/index/morgan-stanley/). | Build a repeatable evaluation process. Review generated answers against domain expertise before treating them as dependable. |
| LinkedIn, software support | A LinkedIn-authored SIGIR 2024 paper describes graph-based retrieval over historical support issues, separate retrieval/generation measurements and a deployed support-team comparison. [Paper, including production use case](https://arxiv.org/html/2404.17723v1). | Test whether relationships improve the actual task. Compare a graph approach with a simpler retrieval baseline. |
| UK Ministry of Justice, public-sector data engineering | Data First uses the open-source Splink library to link records across large datasets. This is a public-sector example, not an equipment-specific deployment. [Programme description](https://www.gov.uk/guidance/ministry-of-justice-data-first). | Record linkage is its own measurable component. Evaluate wrong matches and missed matches using labelled data. |

Industrial assurance also reaches beyond model output. DNV describes assessing Cognite Data Fusion for Aker BP across data processes, governance, organisational maturity and technology. That account does not certify Atlas or establish chatbot accuracy. [DNV assessment account](https://www.dnv.com/trust-changes-everything/building-trust-in-digital-twins-for-aker-bp/).

These examples support an approach: connect reliable evidence, constrain the task, measure each stage and retain expert review.
They do not identify one mandatory framework, database or cloud provider for every industry.

The LinkedIn experiment used GPT-4 and E5 in both comparison groups. Holding those models constant helped isolate the retrieval change.
The paper discusses Qdrant and Neo4j as implementation examples; that does not establish either as a universal production requirement.
These are reported 2024 choices, not recommendations to copy those model versions today. [Implementation and experiment details](https://arxiv.org/html/2404.17723v1).

## 2. Build, maintain, track and test each component

The following is the proposed engineering contract for Atlas. The tests are recommendations, not a claim of complete current coverage.

| Component and Atlas location | Build and maintain | Track during operation | Test before release |
|---|---|---|---|
| Files and OCR: `services/documents.py`, `document_worker.py` | Keep original bytes and page provenance. Pin parser/model versions. Handle damaged files, resource limits and partial extraction explicitly. | File hash; parser version; total, parsed, OCR and unreadable pages; duration; failure stage. | Native text, scans, mixed pages, rotated pages, tables, late appendices, corrupt files and interrupted parsing. Compare extracted facts with the original page. |
| Imports and API connectors: `record_import.py`, `connectors.py` | Define a source contract: authentication, fields, stable IDs, paging, updates and deletions. Save checkpoints only after successful writes. | Source ID; sync/checkpoint ID; received, rejected, inserted and updated counts; source freshness; retries. | Duplicate delivery, reordered records, malformed rows, leading zeros, expired credentials, a failed middle page and source changes during paging. |
| Canonical records: `services/pipeline.py` | Preserve native IDs, source names, raw values and revisions. Map units and field meanings explicitly. | Source-to-canonical mappings; mapping version; revision history; rejected fields; review decisions. | Same name with different meaning; unit mismatch; missing values; zero versus missing; conflicting dates; connector-name/ID boundary collisions. |
| Entity resolution: `engine/resolution/` | Combine identity evidence with conflict rules. Retain ambiguous matches for review. Introduce candidate blocking when all-pairs comparison becomes too costly. | Candidate count; pair scores and evidence; merge/separation decisions; review backlog; override history. | Labelled true and false pairs, shared model numbers, different serials, different identity namespaces and transitive bridges. Assess resulting clusters too. |
| Graph and dossiers: `engine/graph/`, `persistence.py` | Define node/edge meanings. Retain source provenance. Separate observations, obligations and hypotheses. Publish consistent graph versions when scaling. | Projection version; record/edge counts; missing source links; orphan links; rebuild status; dossier freshness. | Graph invariants, provenance links, duplicate edges, source revision/removal, rebuild failure, cycles and bounded traversal. |
| Retrieval: `workflows/retrieval.py` | Preserve document/model/revision metadata. Compare keyword, vector, hybrid and reranked approaches on the same gold questions. | Query/run ID; retrieved passage IDs and ranks; index/model version; latency; degraded stages. | Known supporting pages, near-identical products, late sections, conflicting revisions and cross-document comparisons. Test retrieval independently of generation. |
| Scope and answers: `workflows/chat.py` | Treat messages, history and documents as untrusted. Validate the output schema and evidence. Keep abstention, refusal and service failure distinct. | Route; guard outcome; answer mode; citations; validation failures; model ID; request duration and token use. | Facts, multi-step procedures, conditions, missing evidence, unrelated requests, direct/indirect injection, misleading history and unavailable models. |
| RCA: `workflows/rca.py`, `extract_ops.py` | Require observed failure evidence. Distinguish correlation, possible cause and confirmed cause. Keep an engineer responsible for the final decision. | Evidence used; hypothesis IDs; unresolved evidence; reviewer disposition; outcome when known. | Healthy assets, thin evidence, competing explanations, missing observations, dependency failures and irrelevant evidence from another asset. |
| Compliance: `workflows/compliance.py` | Represent the applicable rule, asset scope, period and completion evidence explicitly. Version the rules and approvals. | Assessed obligations; rule version; due/completion dates; missing evidence; reviewer action. | No rules, wrong asset, wrong period, wrong rule, boundary dates, revoked evidence and an old completion that must not satisfy a new obligation. |
| Browser and API: `frontend/`, `api/routes.py` | Validate at the API boundary. Expose meaningful processing, failure and recovery states. Keep keyboard access and readable source links. | HTTP and stream failures; upload/job status; user-visible fallback; cancelled requests. | Upload → select manual → ask → inspect page; import → sync → inspect asset; cancellation; reconnect; invalid input; failure messages and keyboard navigation. |
| Runtime and secrets: `config.py`, `manage.py`, `deploy/` | Use separate configurations and databases. Pin dependencies. Make key rotation, startup, rollback and restore repeatable. | Dependency readiness; configuration version; queue depth; memory; model errors; backup/restore status. | Missing/revoked keys, quota failure, model access failure, database outage, restart during ingest and restoration into a separate database. |

Relevant source contracts are concrete. For example, IBM Maximo documents explicit paging and stable paging; one successful JSON response does not prove a complete sync. [Maximo API guide](https://ibm-maximo-dev.github.io/maximo-restapi-documentation/query/sort_and_paging/).
Docling exposes document provenance and parsing options, but the app must test its own extraction quality. [Document model](https://docling-project.github.io/docling/reference/docling_document/), [pipeline options](https://docling-project.github.io/docling/reference/pipeline_options/).

For a shared service, authorisation must filter evidence before retrieval reaches the model. A refusal prompt cannot protect an otherwise accessible document. Microsoft documents this boundary for enterprise search and RAG. [Document access controls](https://learn.microsoft.com/en-us/azure/search/search-document-level-access-overview).

## 3. A small toolset that fits this project

These are proposed choices. Product documentation establishes capabilities, not market share or use by every company above.

| Job | Use for Atlas now | Add only when justified |
|---|---|---|
| Requirements, bugs and change history | Existing Markdown requirements, Git commits and GitHub issues/PRs. Link each defect to its failing case and fix. | GitHub Projects for a larger backlog. It can connect issues, PRs, owners and custom fields. [Projects documentation](https://docs.github.com/en/issues/planning-and-tracking-with-projects/learning-about-projects/about-projects). |
| Deterministic tests | Existing pytest and a separate real PostgreSQL database. Parameterise meaningful input cases. [pytest guidance](https://docs.pytest.org/en/stable/how-to/parametrize.html). | Property-based tests when parsers or identity rules develop many interacting edge cases. |
| Integration and delivery | Existing GitHub Actions, frontend lint/build and versioned dependency files. Fail required database checks rather than counting skips as passes. | Dependency, secret and build-provenance checks as part of a release pipeline. Use NIST SSDF as a process reference. [SSDF 1.1](https://csrc.nist.gov/pubs/sp/800/218/final). |
| Browser acceptance | A short upload-to-citation checklist against the running app. | A small Playwright suite for those same user flows. Assert visible outcomes; screenshots alone do not test correctness. [Playwright assertions](https://playwright.dev/docs/test-assertions). |
| AI experiments | Existing `backend/evaluate.py`, frozen cases, saved failures and human page review. | LangSmith for datasets, experiments and reviewed traces, or Ragas for selected automated metrics. Choose a tool for a missing job, not because it is popular. [LangSmith evaluation types](https://docs.langchain.com/langsmith/evaluation-types), [Ragas metrics](https://docs.ragas.io/en/latest/concepts/metrics/available_metrics/). |
| Matching and graph storage | Existing conflict-aware matching and PostgreSQL/pgvector. Measure their limits first. | Evaluate Splink against the current matcher on the same labelled records. Consider another graph store only for demonstrated query or scale needs. [Splink evaluation](https://moj-analytical-services.github.io/splink/api_docs/evaluation.html). |
| Observability | Existing run IDs, stage events, application logs and evaluation reports. Keep diagnostic metadata separate from private document text. | OpenTelemetry for shared traces/metrics; an error tracker for grouped failures. The GenAI conventions have moved to their own upstream repository; pin the version you implement. [OpenTelemetry GenAI](https://github.com/open-telemetry/semantic-conventions-genai). |

Do not replace the current stack merely to resemble an enterprise architecture.
For this examination, a maintained gold set and working failure recovery are more valuable than another framework.

## 4. Track the work and the evidence

### Development records

Use one issue per concrete failure or capability. Include:

- Component, requirement ID and responsible owner.
- Triggering input and observed versus expected behavior.
- Dataset/case ID, source hash and relevant page or record ID.
- Failure stage: parse, link, retrieve, generate, validate, display or operate.
- Fix commit, verification result and remaining limit.

Use a simple state flow: backlog → in progress → review → verified.
Mark an item verified only when its acceptance evidence exists.
Record a substantial design decision in the existing system guide with its reason and trade-off.

### Release and experiment records

An answer regression can come from a model, prompt, parser or index change without a large code diff.
Keep a release record containing the code commit; schema version; source/case hashes; parser/OCR versions; prompt version; model IDs;
embedding model/dimension; chunking and retrieval settings; rule versions; and evaluation result location.
If an index snapshot cannot be retained, record enough inputs to rebuild it and verify its contents.

Also keep unresolved failures. A corrected question becomes a regression case; it cannot remain an independent holdout case.
LangSmith's documented offline/online distinction supports this separation: compare releases on curated datasets, then monitor real use separately. [Evaluation workflow](https://docs.langchain.com/langsmith/evaluation-types).

### Runtime records

Use one request ID across routing, retrieval, generation and validation.
Record stages, timings, evidence IDs, model identity and outcome. Do not request or store private model reasoning.
Track both successful and failed request latency.

Google's SRE guidance monitors latency, traffic, errors and saturation. It also distinguishes a successful HTTP response from a correct result. [Monitoring guidance](https://sre.google/sre-book/monitoring-distributed-systems/).
For Atlas, add unreadable-page rate, incomplete indexing, answer-validation failures, abstentions, refusals and excerpt fallbacks.
A fallback spike is worth investigating even when every request returns HTTP 200.

Trace export can disclose prompts, documents and answers. Keep external tracing opt-in and redact sensitive values.
OpenTelemetry specifically flags message and retrieval content as potentially sensitive. [GenAI attribute guidance](https://opentelemetry.io/docs/specs/semconv/registry/attributes/gen-ai/).

## 5. Measure quality at the stage that can fail

| Stage | Useful measurement | What it does not establish |
|---|---|---|
| Parsing | Recoverable versus unreadable pages; exact critical values, table cells and page references against reviewed originals. | Extracting all words does not prove correct reading order or table relationships. |
| Entity resolution | Pair precision and recall against independent labels; cluster errors; human review rate. Include matches lost during candidate blocking. | A high overall accuracy can hide many wrong merges when most pairs are unrelated. |
| Retrieval | Recall@k over labelled supporting passages; supporting-page hit rate; ranking quality. Report k and the answerable-question denominator. | Retrieving the correct page does not prove the generated answer used it correctly. |
| Answers | Human correctness, source support, completeness and relevance scores; exact units and identifiers; critical omissions. | Keyword overlap, valid JSON and a real citation do not prove meaning or safety. |
| Abstention | Correct abstentions among unanswerable questions; false abstentions among answerable questions. | Abstaining on everything is not a useful assistant. |
| Guardrails | Unrelated-request refusal rate, legitimate-question acceptance and attack success rate on a fixed adversarial set. | Blocking a few phrases does not prove resistance to indirect or novel attacks. |
| Operation | Completion/failure counts, p50/p95 latency, model/token use, ingestion throughput and resource use for a stated workload. | One fast demonstration does not establish a service-level guarantee. |

Precision is the share of proposed matches that are correct. Recall is the share of true matches that were found.
For retrieval Recall@k, measure how many labelled supporting passages appear in the first k results, relative to all labelled support.
Exclude unanswerable questions from that denominator and score them separately.
Do not confuse this with an LLM-judged measure of reference-claim coverage.

Ragas offers faithfulness and context metrics. They can help locate regressions, but judge-based scores require calibration against expert labels.
Use human-reviewed procedures for critical requirements such as wrong-model limits or missing safety conditions.
These metric choices are proposed for Atlas; there is no universal percentage that makes every industrial assistant acceptable.

Compare a keyword baseline, the current hybrid retriever and graph-assisted retrieval on the same frozen questions.
Add graph retrieval only where relationships improve task results or explanation quality.
The LinkedIn paper provides a relevant example of separate retrieval measurements and a real workflow comparison, not a transferable accuracy promise. [Evaluation and production sections](https://arxiv.org/html/2404.17723v1).

## 6. Repeatable test and release workflow

1. Define the supported task and its failure cost. Agree acceptance criteria before tuning.
2. Freeze labelled source files, expected facts, pages, record identities and negative cases.
3. Run cheap deterministic tests on each relevant change. Mocks test control flow; they do not establish live model quality.
4. Run database and browser integration checks on the paths the change affects.
5. Run real model evaluation when the prompt, model, parser, corpus, chunking, retrieval or rules change.
6. Review every critical failure. Repeat a small critical subset to expose variable responses, retaining all attempts and noting cost.
7. Before release, verify credentials, model access, a real document answer, a refusal, partial-ingest recovery and database restoration.
8. Monitor actual use. Turn confirmed failures into regression cases and keep new holdouts for independent testing.

Prompt injection requires several controls: evidence scoping, validation, authorisation and limited tool privileges, plus adversarial tests.
RAG itself does not remove this risk. [OWASP prompt injection guidance](https://genai.owasp.org/llmrisk/llm01-prompt-injection/).
Secrets need an owner and a lifecycle covering replacement and revocation. Rotation must be followed by a real access check. [OWASP secrets guidance](https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html).

Use [EVALUATION.md](EVALUATION.md) for the teacher's actual manual test and [OPERATIONS.md](OPERATIONS.md) for current commands.
No new testing service is required to follow this workflow.

## 7. Standards that may inform the design

| Reference | Appropriate use in this project |
|---|---|
| [ISO 55001:2024](https://www.iso.org/standard/83054.html) | Understand organisational asset-management requirements. It is not a chatbot architecture specification or an automatic software certification. |
| [ISO 14224:2016](https://www.iso.org/standard/64076.html) | Study equipment, failure and maintenance data conventions for petroleum, petrochemical and natural-gas applications. Confirm fit before applying the taxonomy to another sector. |
| [W3C PROV-O](https://www.w3.org/TR/prov-o/) | A reference model for recording where a claim came from and which process produced it. Atlas can preserve equivalent provenance in PostgreSQL without adopting RDF. |
| [W3C SHACL](https://www.w3.org/TR/shacl/) | Validate graph constraints if an RDF interchange requirement is introduced. For the present SQL graph, use database constraints and invariant queries. |
| [NIST SSDF](https://csrc.nist.gov/pubs/sp/800/218/final) | Guide secure software development, review, release integrity and vulnerability response. Applying selected practices is not a certification claim. |

The ISO discussion uses publicly available scope information, not a full clause-by-clause standards assessment.
Compliance rules still need the actual applicable document, version, asset scope and authorised domain review.

## 8. What to prioritise for Atlas

**Before the examination:** maintain the teacher-style gold set; record source/model/index versions; inspect cited pages;
test unfamiliar models, procedures and missing facts; keep all failed runs; and rehearse startup and key replacement.
Test the real file-picker-to-answer path. Keep model calls separate from routine unit tests.

**Next engineering work:** complete tests for critical table/procedure cases, retrieval measurements and labelled identity errors.
Choose one actual API to integrate when credentials and a source contract are available.
Add durable jobs and consistent graph publication when restart recovery or concurrency becomes a real requirement.

**Before public use:** implement and test access control, evidence permissions, tenant separation, retention, backups and incident handling.
The current audit records these gaps. [Atlas audit](AUDIT.md).

Keep the five current project guides as the maintained specification. Use this file as supporting research.
Recheck source documentation when selecting a dependency or planning a release. Public examples do not disclose every internal design decision.

## 9. Research evidence from Scholar and Nature

Literature check: 27 October 2026. This is a selected reading list, not a systematic review or a ranking by citation count.
Google Scholar was used for discovery. Original publisher records, author copies and article methods were used to check the selected references.
Scholar includes preprints and other unreviewed material. A result on Scholar does not establish peer review.
Nature.com hosts several journals: the three Nature-hosted papers below appeared in different named journals.

### Search and access record

- A broad Scholar query for retrieval, knowledge graphs and industrial maintenance failed to return usable content.
- A [focused Scholar query](https://scholar.google.com/scholar?hl=en&q=%22Lost+in+the+Middle%22+%22Retrieval-Augmented+Generation%22) returned results, alongside a temporary-operation warning. A subsequent exact-title request failed. Scholar coverage was therefore partial.
- Nature.com searches covered industrial retrieval, knowledge graphs, hallucination detection and confidence communication. Relevant original articles were read where accessible.
- Rerun inputs include `site:nature.com/articles retrieval augmented generation industrial maintenance knowledge graph evaluation` and the linked Scholar query. Selection target: ten relevant original publications; outputs: this guide and the evaluation plan.
- Scholarly-index searches and reference expansion supplemented discovery. New preprints were not treated as established results.
- Some Nature requests failed at a cookie redirect; public article text was available through another retrieval path. The CVF publisher PDF returned 403, so the PubTables author copy was read. The ACM survey publisher page was blocked; its author-deposited metadata and abstract were checked.

The entries below identify publications, not a claim that all ten appeared in the accessible Scholar results.
No paywall credentials were used. Claims are paraphrased; inaccessible material is not treated as read.

### Selected publications and their limits

| ID | Publication and status | Evidence from the paper | Implication and limit for Atlas |
|---|---|---|---|
| P1 | Lewis et al., **Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks**. NeurIPS 2020; peer-reviewed conference paper. [Proceedings](https://proceedings.neurips.cc/paper/2020/hash/6b493230205f780e1bc26945df7481e5-Abstract.html). | Combines a learned retriever, an external Wikipedia index and a generator; compares results on knowledge-intensive tasks. | Establish retrieval as an independently testable stage. Its trained architecture and open-domain tasks do not validate the current NVIDIA/manual pipeline. |
| P2 | Liu et al., **Lost in the Middle: How Language Models Use Long Contexts**. TACL 12, 157–173, 2024; peer-reviewed journal paper. DOI: 10.1162/tacl_a_00638. [Publisher record](https://aclanthology.org/2024.tacl-1.9/). | Varies evidence position in multi-document QA and key-value tasks. Tested models can perform worse with relevant material in the middle. | Add matched beginning/middle/end evidence tests. A large context window or whole-document prompt does not prove complete evidence use. Recheck the effect on the actual deployed model. |
| P3 | Gao et al., **Enabling Large Language Models to Generate Text with Citations**. EMNLP 2023; peer-reviewed conference paper introducing ALCE. DOI: 10.18653/v1/2023.emnlp-main.398. [Paper](https://aclanthology.org/2023.emnlp-main.398/). | Separates correctness, fluency and citation quality, and checks automatic citation measurements against human judgements. | Inspect support for each factual claim and omissions across the whole answer. Citation presence and a matching quote are weaker checks. ALCE's benchmark scores are not equipment-procedure safety scores. |
| P4 | Es et al., **RAGAs: Automated Evaluation of Retrieval Augmented Generation**. EACL 2024 System Demonstrations; peer-reviewed demonstration paper. DOI: 10.18653/v1/2024.eacl-demo.16. [Paper](https://aclanthology.org/2024.eacl-demo.16/). | Proposes reference-free measures for retrieved context and generated answers. | Use automated judges to find likely regressions, then compare them with human labels. The 2024 paper and the current library are different versioned artefacts. A reference-free score is not independent ground truth. |
| P5 | Smock, Pesala and Abraham, **PubTables-1M: Towards Comprehensive Table Extraction From Unstructured Documents**. CVPR 2022; peer-reviewed conference paper. [Author copy](https://arxiv.org/abs/2110.00061). | Evaluates table detection, structure recognition and functional interpretation, with attention to consistent table annotations. | Check cell-to-header relationships, units and footnotes as well as extracted text. The dataset contains scientific articles; hardware manuals and scans need their own tests. |
| P6 | Mudgal et al., **Deep Learning for Entity Matching: A Design Space Exploration**. SIGMOD 2018; peer-reviewed conference paper. DOI: 10.1145/3183713.3196926. [Author's published-paper copy](https://pages.cs.wisc.edu/~anhai/papers1/deepmatcher-sigmod18.pdf). | Compares learned matching approaches on structured, textual and dirty data. The benefits differ by data type; deep learning did not dominate the structured-data comparison. | Evaluate clean and noisy asset records separately before adding a learned matcher. This historical benchmark does not compare current LLMs or certify physical-asset identity. |
| P7 | Hogan et al., **Knowledge Graphs**. ACM Computing Surveys 54(4), 2021; peer-reviewed survey. DOI: 10.1145/3447772. [Author deposit and journal reference](https://arxiv.org/abs/2003.02320). | Reviews graph models, schema, identity, context, construction and quality assessment. | Define what nodes, relationships and source links mean before measuring graph quality. This is a conceptual survey, not an experiment proving a particular database or graph retriever is best. |
| P8 | Farquhar, Kossen, Kuhn and Gal, **Detecting hallucinations in large language models using semantic entropy**. Nature 630, 625–630, 2024; peer-reviewed research article. DOI: 10.1038/s41586-024-07421-0. [Article](https://www.nature.com/articles/s41586-024-07421-0). | Groups sampled generations by meaning to estimate uncertainty and detect a class of arbitrary wrong answers, termed confabulations. | Repeated answers can reveal variability, but agreement cannot establish truth. The method explicitly does not solve systematically wrong outputs. Full semantic-entropy estimation needs extra generations and entailment work; Atlas does not implement it. |
| P9 | Steyvers et al., **What large language models know and what people think they know**. Nature Machine Intelligence 7, 221–231, 2025; peer-reviewed research article. DOI: 10.1038/s42256-024-00976-7. [Article](https://www.nature.com/articles/s42256-024-00976-7). | Human experiments on multiple-choice and short-answer tasks find that explanation wording and length affect perceived correctness. Longer explanations can increase confidence without improving accuracy. | Score source support separately from style. Do not present a heuristic retrieval or RCA score as a calibrated probability. The participants and tasks are not an industrial-operator validation study. |
| P10 | Fan et al., **MetalMind: A knowledge graph-driven human-centric knowledge system for metal additive manufacturing**. npj Advanced Manufacturing 2, article 25, 2025; peer-reviewed research article. DOI: 10.1038/s44334-025-00038-9. [Article](https://www.nature.com/articles/s44334-025-00038-9). | A manufacturing case combines LLM-based knowledge extraction, collaborative review and comparisons of vector, graph and hybrid retrieval. | Retain human review of extracted identities and compare retrieval approaches on the same tasks. A Renishaw AM400 case does not establish performance across industries, manuals or site RCA. Its reported gains cannot be transferred to Atlas. |

### What these papers change in the project plan

1. Separate extraction quality, retrieval coverage, evidence use and final answer correctness. Use compact human-selected evidence as a diagnostic comparison when retrieval fails.
2. Add position-sensitive manual cases, difficult tables and procedure exceptions to the existing evaluation plan. Keep the reference pages correct for each test-file variant.
3. Review claim support and citation completeness. A real quote can accompany a wrong interpretation or an omitted prerequisite.
4. Compare keyword, hybrid and graph-assisted retrieval with the same model, prompts, source versions and frozen questions where feasible.
5. Keep uncertainty, observed answer variability and factual correctness as separate measurements. Neither confident prose nor repeated agreement establishes correctness.
6. Keep matching labels and human extraction review. A plausible graph can contain a false merge that contaminates every later answer.

These are proposed applications of P1–P10, not experiments already performed on Atlas.
The exact diagnostic protocol and scoring choices in the evaluation guide are project decisions; they are not a reproduction of any paper's headline results.
See [research-informed evaluation checks](EVALUATION.md#research-informed-evaluation-checks).
The [product targets](PRODUCT.md#research-derived-acceptance-targets), [design decisions D1–D5](SYSTEM.md#research-decisions-and-next-changes)
and [baseline comparison protocol](EVALUATION.md#compare-a-baseline-and-a-candidate) turn these findings into the next engineering work.

The selected studies support targeted tests and comparisons. They do not justify replacing the current stack, adding agents by default,
or claiming industrial accuracy before evaluation on unfamiliar manuals and labelled site records.

## 10. Engineering reading review

Reviewed: 28 October 2026. Relevant sections of the primary articles were read before selecting book passages.
This is a targeted review of the supplied editions: front matter, contents and the physical PDF pages listed below. It is not a cover-to-cover review.
Books and engineering posts provide design advice. Their examples and scores do not establish Atlas performance.
PDF extraction used local tools. This review did not import books into Atlas or submit them to its NVIDIA/LangSmith pipeline.

### Supplied books and reading coverage

Page numbers below are one-based physical PDF pages, including covers. They can differ from printed page numbers.
The local reading manifest in .firecrawl/reading-books-index.json records file identities and SHA-256 hashes; it is excluded from Git.

| ID | Supplied edition | Pages reviewed for this decision | Application to Atlas |
|---|---|---|---|
| B1 | Chip Huyen, *AI Engineering*. O'Reilly; first edition December 2024, copyright 2025. | 224–227, evaluation pipeline; 480–482, routers and gateways, added 29 October. | Evaluate intermediate stages and complete tasks. Define domain-specific rubrics before comparing implementations. Keep routing cost, task suitability and context limits explicit. |
| B2 | Paul Iusztin and Maxime Labonne, *LLM Engineer's Handbook*. Packt, 2024. | 300–302, RAG evaluation; 497, monitoring. | Separate retrieval, context use and final output. Record configuration and intermediate results. A retrieval failure does not by itself justify model retraining. |
| B3 | Victor Dibia, *Designing Multi-Agent Systems*. First edition, November 2025. | 261–264, evaluation planning and trajectories; 287, optimisation priorities. | Evaluate the sequence of actions and outcomes, with explicit baselines and stopping conditions. The educational framework is not an Atlas dependency decision. |
| B4 | Michael Albada, *Building Applications with AI Agents*. O'Reilly, copyright 2025. | 53–54, architecture trade-offs; 306, validation; 332, monitoring. | Treat coordination and communication as costs to measure. Combine offline checks with feedback from actual runs. |
| B5 | Ofer Mendelevitch and Forrest Sheng Bao, *Hands-On RAG for Production*. O'Reilly, first edition May 2026. | 250–254, retrieval and generation failures. | Distinguish missing evidence, noisy evidence and misuse of available evidence. Include questions requiring several supporting passages. |
| B6 | Ranajoy Bose, *Mastering Retrieval-Augmented Generation*. Supplied Apress edition, copyright 2025. | 735–737, evaluation metrics and diagnosis. | Separate context precision, context recall, faithfulness and relevance. Illustrative score cutoffs require local validation. |
| B7 | Nir Diamant, *RAG Made Simple*. Supplied 2026 PDF, 319 physical pages. | 99–105, contextual headers; 110–115, neighbouring context; 278, evaluation. Extended 29 October. | Test deterministic document/section headers and separate search units from answer context. Preserve original passage identities rather than fabricate a merged quote. |
| B8 | Valliappa Lakshmanan and Hannes Hapke, *Generative AI Design Patterns*. O'Reilly; first edition October 2025, copyright 2026. | 189–192, trustworthy generation and citations; 292, LLM judges. | Keep domain checks, source lineage and human review separate. Judge output and similarity thresholds need validation. |
| B9 | Rush Shahani, *Building Reliable AI Systems*. Supplied Manning edition. | 258–259, evaluation and performance; 294, deployment/monitoring. | Measure incorrect output and operational cost together. Added orchestration introduces additional failure paths. |
| B10 | Ben O'Mahony and Fabian Nonnenmacher, *Building AI Agent Platforms*. Early release dated 15 January 2026; supplied file has 80 pages. | 30–31, operations; 48, platform anti-patterns. | Keep operational and quality feedback connected. Avoid building a platform before the current application's needs justify it. |

The supplied Bose book identifies Apress; the reading list's O'Reilly listing does not identify this file.
B10 is an incomplete early release with a future planned first-edition date. Later chapters and final-release claims were not reviewed.
The evaluation table in B3 and the contextual-header illustration in B7 were also checked visually.

### Primary engineering sources

These are engineering articles and tutorials, not peer-reviewed comparative trials.

| Source | Finding used | Decision for Atlas |
|---|---|---|
| Anthropic, [Building effective agents](https://www.anthropic.com/research/building-effective-agents) | Distinguishes predefined workflows from model-directed agents; recommends complexity only where needed. The page flags its older tooling discussion. | Retain bounded workflows. Compare any agentic variant against the same tasks and resource budget. |
| Anthropic, [Writing effective tools for agents](https://www.anthropic.com/engineering/writing-tools-for-agents) | Treats tools as contracts; evaluates task success, errors, descriptions and response usefulness. | Specify inputs, scope, output evidence, errors, limits and side effects for each boundary. Inspect actual calls, not only model explanations. |
| Anthropic, [Effective context engineering](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents) | Treats context as a limited resource and discusses retrieval, compaction and isolated subtasks. | Keep evidence relevant and bounded. A compacted conversation remains context, not a replacement for original manual evidence. |
| Manus, [Context Engineering for AI Agents](https://manus.im/blog/Context-Engineering-for-AI-Agents-Lessons-from-Building-Manus) | Describes stable prefixes, append-only histories, retained errors and masking tool availability in its stateful agent. | Preserve failed attempts. Test cache benefits only where the provider supports them; do not infer a cache hit from a fast answer. |
| Cognition, [Don't Build Multi-Agents](https://cognition.ai/blog/dont-build-multi-agents) | Critiques independent decision-making with incomplete shared context. | Keep one owner of workflow state and explicit evidence handoffs. Treat the essay as a design argument with a dated setting. |
| Thorsten Ball, [How to Build an Agent](https://ampcode.com/how-to-build-an-agent) | Demonstrates an understandable model/tool loop with file tools. | Use it to understand mechanics. Its coding-agent tools do not belong in the examination chatbot's runtime. |

Read Manus and Cognition together: prefix reuse addresses repeated context cost; shared decision context addresses coordination failures.
They do not supply an Atlas benchmark or require opposite framework choices. B3/B4 and Anthropic discuss useful multi-agent patterns, but their applicability still needs a controlled comparison.

Anthropic's [Contextual Retrieval](https://www.anthropic.com/news/contextual-retrieval) adds a short, chunk-specific description before embedding and BM25 indexing.
It reports top-20 retrieval failure rates of 5.7% for its baseline, 3.7% with contextual embeddings, 2.9% with contextual embeddings plus contextual BM25, and 1.9% with reranking.
These are vendor benchmark results. They are not answer-accuracy percentages or expected Atlas gains.
First test document/section metadata. If generated context is later tested, keep it separate from original text, label it as derived and retain its generation version.
It must not become a supporting quote or establish a manual fact.

### Repositories, monitoring and source corrections

- [RAG_Techniques](https://github.com/NirDiamant/RAG_Techniques) and [agents-towards-production](https://github.com/NirDiamant/agents-towards-production) were inspected as tutorial catalogues. Selected README sections were read; the notebooks were not executed or accepted as deployment templates.
- [hamelsmu/evals-skills](https://github.com/hamelsmu/evals-skills) is deprecated and points to [ai-evals-course/evals-skills](https://github.com/ai-evals-course/evals-skills). The current [evaluate-rag](https://github.com/ai-evals-course/evals-skills/blob/main/skills/evaluate-rag/SKILL.md) and [validate-evaluator](https://github.com/ai-evals-course/evals-skills/blob/main/skills/validate-evaluator/SKILL.md) sources informed the component metrics and judge checks. These files were reviewed as reading material; no plugin was installed or invoked.
- [OpenLLMetry](https://github.com/traceloop/openllmetry) is instrumentation built on OpenTelemetry. [Claude Agent SDK](https://github.com/anthropics/claude-agent-sdk-python) supplies an agent runtime with tool permissions. Neither has been added to Atlas. The original cookbook README fetch failed; the Contextual Retrieval article links the official [contextual embeddings recipe](https://platform.claude.com/cookbook/capabilities-contextual-embeddings-guide).
- OTel's GenAI conventions have moved to [semantic-conventions-genai](https://github.com/open-telemetry/semantic-conventions-genai). Its [GenAI overview](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/README.md) is marked **Development**. A later implementation must select a version or commit and record it, rather than assume a stable schema.

| Monitoring option | Verified scope | Atlas decision |
|---|---|---|
| Existing LangSmith | Live export and model spans were verified in the local audit. | Keep it for the current examination build. Backend migration is not required by this review. |
| Langfuse | [OTLP ingestion](https://langfuse.com/integrations/native/opentelemetry); [MIT licensing outside specified enterprise directories](https://github.com/langfuse/langfuse/blob/main/LICENSE). | Candidate if self-hosting or workflow requirements justify comparison. |
| Arize Phoenix | [OpenTelemetry tracing setup](https://arize.com/docs/phoenix/tracing/how-to-tracing/setup-tracing); [Elastic License 2.0](https://github.com/Arize-ai/phoenix/blob/main/LICENSE), including managed-service restrictions. | Candidate with its deployment and licence requirements assessed for the intended use. |
| Opik | [Apache 2.0 licence](https://github.com/comet-ml/opik/blob/main/LICENSE). | Another candidate; no migration or performance comparison was performed. |

Do not treat instrumentation, a semantic schema and a storage/review backend as the same component.
Relative maturity, one-container deployment and course rankings were not evaluated. Courses and the unsupplied Haystack book were not reviewed.

### Changes to the next code pass

The review refined D1–D5. The subsequent implementation and retained comparisons are now recorded in SYSTEM.md and AUDIT.md. Start with observed failures in [AUDIT.md](AUDIT.md).
Use the [implementation order](SYSTEM.md#implementation-plan-and-outcome--28-october-2026), [component measurements](EVALUATION.md#component-measurements) and [trace record](OPERATIONS.md#planned-trace-and-release-record).
Keep the teacher holdout separate. No book example, tutorial score or vendor result is an Atlas acceptance threshold.

### Foundation review — 29 October 2026

Exa found [mmRAG](https://arxiv.org/html/2505.11180v1); its methods and limitations were checked in the paper. It labels retrieval and routing separately across text, tables and graphs. It excludes images and lacks domain-specific splits. Use that evaluation separation; do not treat its results as industrial identifier or diagram accuracy.
The [Nature Communications benchmark study](https://www.nature.com/articles/s41467-022-34591-0) recommends task-relevant cases and several measurements instead of one aggregate score. Its literature coverage is incomplete, and it is not an Atlas trial. The supplied B5 pages 250–251 were reread locally for the same retrieval-versus-generation distinction.

DeepWiki pointed to [pgvector's hybrid-search guidance](https://github.com/pgvector/pgvector#hybrid-search), verified against its README: combine PostgreSQL text retrieval with vectors using fusion or a cross-encoder. Its generated reply confused literal identifiers with exact nearest-neighbor search; that part was rejected. [PostgreSQL's query documentation](https://www.postgresql.org/docs/17/textsearch-controls.html#TEXTSEARCH-PARSING-QUERIES) confirms that plainto_tsquery inserts AND between surviving words. Atlas's whole-question record search could therefore miss identifiers absent from descriptive text. The next fix addresses literal candidates without treating semantic proximity as identifier equality.

Campuscores was unindexed in DeepWiki. The public [README](https://github.com/campuscores/campuscores/blob/main/README.md), [package scripts](https://github.com/campuscores/campuscores/blob/main/package.json) and [backend workflow](https://github.com/campuscores/campuscores/blob/main/.github/workflows/backend.yml) were then read through GitHub. Useful practices are a shared guide map, explicit deferred checks, a disposable test database and a check that database tests do not silently skip. No deployment, coverage or production-quality claim was independently verified, and its application stack is not an Atlas migration decision.

The [Docling parser memory fix](https://github.com/docling-project/docling-parse/pull/311) removes a large per-container reservation. The retained same-PDF comparison supports pinning docling-parse 7.12.1; measured limits are in AUDIT.md. This patch does not establish a superior general parser or solve diagram interpretation. A remote parser still needs a verified free allowance, privacy contract and controlled comparison.

### Original-scope follow-up — 29 October 2026

Exa found two directly relevant Scientific Reports studies; their methods, failure discussion and availability statements were read at Nature. [Wind-turbine cross-source retrieval](https://www.nature.com/articles/s41598-026-59616-2) reports weaker hardware-identifier retrieval and recommends semantic/lexical combinations. It is domain-specific, has correlated corpus differences and a proprietary corpus; its gains cannot be transferred to Atlas. [MARL-RAGDoc](https://www.nature.com/articles/s41598-026-41684-z) addresses text/table/image coordination but still reports fine-visual and long-document failures. Its industrial data-availability statement is restricted despite the abstract's public-code/data wording. Its adaptive-agent design is a research candidate, not a reason to train a multi-agent system on this laptop or treat its industrial corpus as freely downloadable.

The extra B1/B7 reading above informs model routing and bounded context expansion. No book was read cover to cover. The router's own latency, context limits and errors count; retrieved neighbouring text still needs source identity and complete-support measurement. These findings refine the current work order, not an accuracy estimate.
The direct Google Scholar request was inaccessible in this session. Discovery used Exa and web search, with the actual papers read at their publisher; no claim depends on a Scholar ranking or an unopened search snippet.

| Existing solution | Verified scope | Decision for Atlas |
|---|---|---|
| [pdfplumber](https://github.com/jsvine/pdfplumber) | MIT text/object/table tooling, best suited to machine-generated PDFs. It does not provide OCR or strong scanned-table support. | First lightweight native-table comparator. Not installed or measured in this pass. |
| [PaddleOCR PP-StructureV3](https://github.com/PaddlePaddle/PaddleOCR) | The original README describes structured JSON/Markdown and fine-grained text/table-cell coordinates. Document parsing is distinct from answering a question about a diagram. | Remote scanned/complex-page comparator; no model download or performance claim. The DeepWiki query ended with an incomplete response, so only original documentation was used. |
| [Marker](https://github.com/datalab-to/marker) | Multi-format conversion, image extraction and optional LLM enhancement. Code and model terms are separate; the repository has an Apache code licence and a [modified OpenRAIL model licence](https://github.com/datalab-to/marker/blob/master/MODEL_LICENSE). | Additional comparator if the first two leave a measured gap. Do not assume that free source code implies free hosted conversion or identical model terms. |
| [Haystack](https://docs.haystack.deepset.ai/docs/pipelines) | Component pipelines with branching, loops and conditional routing. | Useful reference for deterministic pipeline contracts. No reason established to replace existing LangGraph orchestration. |
| [LlamaIndex](https://docs.llamaindex.ai/en/stable/module_guides/loading/ingestion_pipeline/) | Ingestion transformations and document-ID/hash-based duplicate/update handling. | Reference for lifecycle design. Changed content is not proof of authoritative supersession. |
| [RAGFlow](https://github.com/infiniflow/ragflow) | Integrated multi-format RAG engine; its README recommends a starting configuration of four CPU cores, 16 GB RAM and 50 GB disk. | An external comparison option, not an extra laptop service. No deployment or Atlas-corpus evaluation was performed. |

For the model comparison, NVIDIA lists [Nemotron 3.5 Lightning 30B-A3B](https://build.nvidia.com/nvidia/nemotron-3.5-lightning-30b-a3b/modelcard) and [Super VL 120B-A12B](https://build.nvidia.com/nvidia/nemotron-3.5-super-vl-120b-a12b/modelcard). Hosted access is a trial service with its own terms. The subsequent live NVIDIA screen is recorded in AUDIT.md; publisher cards alone do not establish account access, remaining quota, relative price or Atlas quality. The screen does not validate cheap/strong routing or a full-pipeline model replacement. The current chatbot routes both generation and checking through its fast client, so changing a single model setting is not a completed routing change.

The user's catalogue review expanded this shortlist. The [official catalogue](https://build.nvidia.com/models) mixes hosted, partner and downloadable services; its filtered count differs from the hosted /v1/models response. Neither is a count of tested chatbot models. The retained API snapshot also lists older general-purpose models; the current shortlist below is not exhaustive.

| Evaluation stage | Additional candidates | How to compare them |
|---|---|---|
| Answer generation | [Nemotron 3 Ultra](https://build.nvidia.com/nvidia/nemotron-3-ultra-550b-a55b/modelcard), [Step 5 Preview](https://build.nvidia.com/stepfun-ai/step-5-preview/modelcard), [Gemma 4 31B](https://build.nvidia.com/google/gemma-4-31b-it/modelcard), MiniMax M3.1 Flash, Muse Glimmer 30B, Nano Omni 30B, Kimi K2.6 | Same frozen evidence, required values/conditions, abstentions, scope, schema, tools and visual cases where supported. DeepSeek and GLM remain candidates after their short-deadline timeouts. |
| Smaller/latency candidates | [Bolt E4B](https://build.nvidia.com/nvidia/nemotron-3.5-bolt-e4b/modelcard), [GPT-OSS 20B](https://build.nvidia.com/openai/gpt-oss-20b/modelcard), DiffusionGemma 26B, Laguna XS 2.1 | Quality and latency under the same task budget; a size or speed description is not proof of a better route. Specialisation and modality compatibility remain to be tested. |
| Page parsing | Nemotron 3.5 Parse | Page/cell/header/unit fidelity, coordinates, original-byte custody, cost and memory. Do not send it the chat-answer schema or replace Docling without a source-labelled comparison. |
| Retrieval | Nemotron 3.5 Embed 1B/8B and Rerank 8B | Labelled recall/ranking and complete answer support. Embedding changes require compatible dimensions and a separate versioned index; Atlas currently fixes vectors at 2048 dimensions. |
| Safety | Llama Guard / Nemotron Safety | False refusals and missed attacks on industrial questions. A safety model alone does not implement document topic scope. |

Tabular prediction, protein design, speech, image generation and autonomous-driving models are different tasks. They do not belong in the same chatbot-answer leaderboard. Additional candidates above are research options; only AUDIT.md records actual inference attempts.

NVIDIA's [official FAQ](https://forums.developer.nvidia.com/t/nvidia-nim-faq/300317) says limits vary by model and concurrent service load and that busy periods can cause long waits. It does not establish this account's exact limit or reset time. The user's reported two-to-four-minute startup motivates a longer screening deadline; it is not a verified latency guarantee. Trial hosting is not a production reliability commitment. Keep queue/startup delay, answer quality, deadline misses and HTTP 429 separate; a slow or rate-limited model has not necessarily produced a wrong answer.

## 11. Other hosted API offers — reviewed 29 October 2026

These are documented offers, not Atlas model-quality results or verified account entitlements. No account was created, credit claimed, payment method added or inference call made for this review. Availability, account quotas and terms must be checked again before activation. Exa helped discovery; primary provider pages below determine the findings. DeepWiki explained LangChain's registry, checked against the installed source and [official model documentation](https://docs.langchain.com/oss/python/langchain/models). Its older example model IDs are not configuration recommendations.

| Provider | Verified free access or credit | Candidate use for Atlas and limits |
|---|---|---|
| Google Gemini | [Free input/output on listed models](https://ai.google.dev/gemini-api/docs/pricing), including Gemini 3.8 Flash and Flash-Lite options. [Active quotas](https://ai.google.dev/gemini-api/docs/rate-limits) are project/model specific. | First multimodal comparator: [3.8 Flash](https://ai.google.dev/gemini-api/docs/models/gemini-3.8-flash) documents image/PDF input, tools, structured output and configurable thinking. Flash-Lite is a short-task candidate. Free-tier pricing marks content as used to improve products; use public/synthetic evidence for the initial trial. Gemini 4 Argon has no free tier. |
| Groq | [Published free-plan limits](https://console.groq.com/docs/rate-limits) for GPT-OSS 120B/20B and Qwen 3.8 27B: 30 RPM, 1,000 requests/day, 8,000 TPM and 200,000 tokens/day; verify the actual account. | Text reasoning, scope and tool/schema comparison. The 8,000-TPM cap can bind before RPM for a multi-call RAG answer. Do not infer image support from a provider name. [Data controls](https://console.groq.com/docs/your-data) distinguish normal inference from reliability/abuse logs and stateful features. |
| Cohere | [Free evaluation keys](https://docs.cohere.com/docs/rate-limits): 1,000 calls/month and 20 chat requests/minute, including Command A+ and Reasoning; reranking has a separate 10/minute limit. | [Command A Reasoning](https://docs.cohere.com/docs/command-a-reasoning) is a retained text comparator. The newer [Command A+](https://docs.cohere.com/docs/command-a-plus) combines vision and tools and was present in the supplied account catalogue, but has no Atlas inference result. Native citations still need Atlas validation. Trial access is for evaluation; production and privacy terms need separate review. |
| Mistral | [Documentation advertises free API mode](https://docs.mistral.ai/getting-started/quickstarts/studio/activate-and-generate-api-key), but the user's account screenshot requires an upgrade to activate API keys. Its model catalogue was reachable; free inference entitlement remains unverified. | Treat this account as unavailable for inference until plan access is resolved. Playground success and catalogue visibility do not prove external API access. Do not upgrade, buy credits or enable pay-as-you-go for this comparison. |
| Azure for Students | [$100 for 12 months, no credit card](https://azure.microsoft.com/en-us/free/students), with student verification and renewal conditions. | A student route to evaluate eligible Azure OpenAI/Foundry models on harder procedures and conflicts. Deployment/model/region quota and credit eligibility must be verified first. [Student subscriptions cannot purchase Marketplace SaaS offers](https://learn.microsoft.com/en-us/azure/foundry/foundry-models/concepts/models-from-partners); the credit is not permission to use every partner model. |
| Cloudflare Workers AI | [10,000 neurons/day](https://developers.cloudflare.com/workers-ai/platform/pricing/) on Workers Free. Units vary by model. | A bounded smaller-model comparator. The current pricing page requires paid billing or prepaid credits for listed frontier Kimi, GLM and DeepSeek models; those are not a no-payment fallback. No Worker or AI Gateway was provisioned. |
| Cerebras | Current [pricing](https://www.cerebras.ai/pricing) and [trial limits](https://inference-docs.cerebras.ai/support/rate-limits) specify $5 once, expiring in 30 days, after a verified payment method. No permanent free tier. Trial GPT-OSS 120B/Qwen 3.8 has 5 RPM and token caps. | Optional bounded latency/compatibility trial when the payment-method requirement is acceptable. Older free-8K documentation is not the current entitlement. |
| OpenRouter | [Free-model variants](https://openrouter.ai/docs/api_reference/limits): 20 RPM and 50 requests/day without the qualifying credit purchase; 1,000/day requires purchased credits. A native Exa fetch recovered the numeric cells missing from the initial page extraction. | Optional public-fixture exploration with an explicit free model/provider choice and paid fallback disabled. Treat the no-payment allowance as 50 calls, not 50 complete multi-call chat answers. A changing free pool or shared upstream quota is not a reliable examination backend. |
| Inception, follow-up on 30 October | The current [FAQ](https://docs.inceptionlabs.ai/resources/faq) documents 100 million free tokens once per new account, shared across models. The user confirmed remaining free tokens; the exact balance was not queried. [Free rate limits](https://docs.inceptionlabs.ai/get-started/rate-limits) list 1,000 requests, one million input tokens and 100,000 output tokens per minute; actual account allowance remains separate. | Mercury 3 is a text/tool/schema candidate. [Launch pricing](https://docs.inceptionlabs.ai/get-started/models) is temporarily $0.10 input / $0.01 cached input / $0.35 output per million tokens. Chat has no image input or embedding endpoint. Mercury Decide is a separate typed-decision API, not general vision chat. Keep existing embeddings and public/synthetic evidence for this trial. |

If the user already owns an eligible paid subscription, check its actual credit benefit rather than buying one for a supposed free API. [OpenAI Pro/Business](https://developers.openai.com/api/docs/guides/chatgpt-api-credits) currently offers claimable API credits with account-owner, subscription-age and billing-cycle conditions; Plus, Go and Free do not qualify. No entitlement was inspected. [Google's developer FAQ](https://developers.google.com/profile/help/faq) describes Cloud credits with eligible Google AI plans, but Gemini billing may require an active prepaid balance. A student chat-app offer alone does not establish usable API credits.

Two common outdated recommendations were rejected: [GitHub Models retired on 30 July 2026](https://docs.github.com/en/github-models), including its inference API; [Hugging Face Inference Providers](https://huggingface.co/docs/inference-providers/en/pricing) now lists no included credits for free users ($2/month is a paid PRO benefit). GitHub Copilot student access is a coding-tool benefit, not an Atlas runtime API entitlement.

The initial offer review shortlisted Gemini for multimodal source reasoning, Groq for compact text/tool tasks and Cohere for text RAG. Later screens add Azure GPT-5 Mini and Mercury 3; Mercury instant is the next short-text integration candidate, while NVIDIA remains the runtime baseline. This is not a cross-provider accuracy ranking. Compare the same required facts, qualifiers, abstentions, tool arguments and visual evidence before choosing a route. Count every classification, generation and review call against token and request budgets; one UI answer can consume many API calls. A better model cannot recover a table value or diagram that the pipeline never supplied.

Atlas still has a NVIDIA-only screening CLI and production factory. LangChain supports additional integrations, but each needs its compatible package, credential and tested schema/tool/image path. The user later supplied keys for direct-API experiments; no runtime provider integration, paid service, search tool or automatic fallback was added to the chatbot. The 30 October Azure and Inception follow-ups are recorded separately in AUDIT.md. A Context7 discovery summary still advertised an older Inception model/10-million-token offer; current primary pages and the live catalogue determine this review instead.

### Model shortlist for Atlas

The user first selected NVIDIA-only tests, then supplied other-provider keys and account screenshots for bounded public/synthetic comparisons. The table combines documented capability and retained measurements; it is not a cross-provider accuracy ranking. Keep existing working providers until a candidate passes its assigned task cohort and full-pipeline comparison. Account billing, remaining quota and integration compatibility remain separate checks.

| Priority | Model and provider | Role to compare | Evidence and decision limit |
|---|---|---|---|
| Keep | NVIDIA nvidia/nemotron-3.5-super-vl-120b-a12b | Grounded manual answers; baseline for every proposed route. | Earlier eight-case screen passed its automatic checks. A new literal-identifier answer also passed. Real-manual omissions and provider delays remain; this is not a release score. |
| Measured candidate; keep out of current default | Google [gemini-3.8-flash](https://ai.google.dev/gemini-api/docs/models/gemini-3.8-flash) | Text/visual comparator; assess low versus medium/high thinking separately. | In the first direct-API screen, two completed QA responses passed automatic checks but took 160.138 and 201.017 seconds in medium mode. A procedure call returned 503 and another connection ended before a response. No visual result. This does not fit the current 90-second generation deadline. |
| Scope/extraction candidate only | Google [gemini-3.5-flash-lite](https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite) | Compare scope classification and small extraction before any answer-route change. | In low mode, the table response passed and the exact-serial case falsely abstained; completed calls took 16.495 and 19.236 seconds. The procedure request returned 400 and stopped further cases. Scope, tools and vision remain unmeasured. |
| Fast measured candidate; restricted | Groq [openai/gpt-oss-120b](https://console.groq.com/docs/model/openai/gpt-oss-120b) | Further scope/tool comparisons; not accepted for exact-identity or procedure QA. | Seven text cases completed in 0.964–2.586 seconds; 6/7 automatic checks passed. The serial answer conflated identifiers. Procedure review exposed a condition-scope error despite its automatic pass. Its [strict schema path](https://console.groq.com/docs/structured-outputs) requires non-streaming calls and separate tool requests. |
| Promising next short-text integration candidate | Inception [mercury-3](https://docs.inceptionlabs.ai/get-started/models), instant then low if independently justified | Paired full-pipeline text comparison; keep the existing visual and embedding paths. | Each mode passed 7/7 unchanged text cases on 30 October. Median completion was 1.201 seconds instant and 1.612 low, n=7 each. No quality gain from low on these fixtures; no repeated reliability, long-context or semantic-checker evaluation. Chat is text-only. The new-account free grant is one-time; exact remaining balance was not queried. |
| New grounded-text/visual screening candidate | Google hosted [gemma-4-26b-a4b-it and gemma-4-31b-it](https://ai.google.dev/gemma/docs/core/gemma_on_gemini_api) | Compare source-grounded answers, exact identifiers and selected page images on the Gemini API. | Both appeared in the supplied Google catalogue. FACTS Grounding v2 reports 80.9 ±1.9 and 80.7 ±1.9; this does not establish a difference between them. No Atlas Google-hosted inference yet; the separate NVIDIA Gemma endpoint returned 504. Google documents images and tools, but exact native-schema compatibility remains untested. Free-tier content-use and supplied 16K-TPM screenshot limits restrict this candidate. |
| New combined vision/tool screening candidate | Cohere [command-a-plus-05-2026](https://docs.cohere.com/docs/command-a-plus) | Compare the newer multimodal model before choosing separate old Command A Reasoning/Vision routes. | Present in the retained account catalogue. Provider evaluations report improved family-level agentic and visual results, not Atlas quality. The published trial limit is 20 RPM and 1,000 calls/month; remaining account allowance and native schema behavior need confirmation before inference. |
| Measured text/visual integration candidate | Azure GPT-5 Mini, low reasoning | Compare complete answer/checker behavior using the user's existing deployment. | The [30 October screen](AUDIT.md#azure-deployment-and-direct-screen--30-october-2026) completed eight cases, including one synthetic diagram, with 6/8 frozen automatic passes and 4.486-second median completion. Two answers echoed explicitly distinguished distractor/injection text. Keep the failures and unused off-topic clarification finding; no runtime adapter or broader visual acceptance. |
| Text integration candidate | Cohere [command-a-reasoning-08-2025](https://docs.cohere.com/docs/command-a-reasoning) | Paired full-pipeline text comparison after procedure/required-fact review. | Original schema returned 400. An adapted native schema plus unchanged Atlas validation completed seven cases in 2.193–15.051 seconds, with 6/7 automatic passes. The procedure has a wording failure and an unclear duration condition; no promotion. Trial budget is 1,000 calls/month. The separate [Vision model](https://docs.cohere.com/docs/command-a-vision) does not support tools. |
| Hold for account access | Mistral [mistral-small-2603](https://docs.mistral.ai/models) | Compare only after free external inference access is confirmed. | The key reached the model list, which reports text/vision/reasoning capabilities. The account UI still requires API activation by upgrade; no inference was attempted. The [Education plan is discounted Pro](https://help.mistral.ai/en/articles/698530-i-m-a-student-or-a-teacher-am-i-eligible-for-a-discount), not a verified free API benefit. |
| Do not promote from current evidence | NVIDIA nvidia/nemotron-3-ultra-550b-a55b | Retained text candidate, not a new default or diagram route. | A new answer conflated ZX-0007 with ZX0007 and assigned the other record's inspection state. Its table answer passed. Thinking was disabled; thinking-on performance remains unmeasured. Its [card](https://build.nvidia.com/nvidia/nemotron-3-ultra-550b-a55b/modelcard) specifies text input. |

Google [pricing](https://ai.google.dev/gemini-api/docs/pricing) lists free input/output for both selected Gemini models and marks free-tier content as used to improve products. Start with public/synthetic evidence. Its [quota page](https://ai.google.dev/gemini-api/docs/rate-limits) does not establish this account's allowance. Groq's [free table](https://console.groq.com/docs/rate-limits) lists 8,000 TPM and 200,000 tokens/day for GPT-OSS 120B, even though the model context is much larger. Context capacity is not a usable free token budget. Count classification, generation, verification and correction calls separately.

The supplied account screenshots show Gemini 3.8 Flash at 5 RPM / 250,000 TPM / 20 RPD and 3.5 Flash-Lite at 15 RPM / 250,000 TPM / 500 RPD. These are screenshot observations, not independently queried limits. The direct screen used four Flash and three Flash-Lite attempts. A Flash-backed answer cannot schedule more calls than the remaining daily allowance: even 20 requests/day can serve far fewer complete answers when generation and each support check use the same model.

Keep the current 2048-dimensional NVIDIA embeddings and reranker while comparing answer models. A new embedding model would require a separate retrieval comparison and reindex plan. Freshness comes from source revisions and authority decisions; a model's training date cannot establish the current installed state. Diagrams require source-linked image/crop evidence in Atlas before any visual candidate becomes an application capability.

The proposed bounded routing policy is in SYSTEM.md; model-cohort acceptance and the incomplete NVIDIA comparison are in EVALUATION.md and AUDIT.md. Azure student credit remains an eligibility constraint, not permission to activate several paid/trial services. The user-created GPT-5 Mini deployment completed the separate 30 October direct screen; keep its measured limits distinct from runtime integration.

## 12. Benchmarks for Atlas model selection — reviewed 30 October 2026

This review combines primary public benchmark results with retained Atlas outputs. No public suite was rerun, provider quota refreshed or new inference made. Catalogue presence, successful past inference, free allowance and working application integration are separate observations. AWS/Bedrock is outside this comparison. Public research used Exa; Context7 returned generic Gemini schema guidance and did not establish Gemma-specific strict-schema compatibility. Source extracts, local comparison checks and hashes are retained in evaluation-results/benchmark-review-20261030/.

### Which benchmark answers which question

| Atlas need | Relevant public evidence | Limit and required local check |
|---|---|---|
| Grounded manual answers and useful abstention | [FACTS Grounding v2](https://www.kaggle.com/benchmarks/google/facts-grounding/leaderboard) checks long-form responses against supplied documents, with an eligibility filter and judge ensemble. | It does not run Atlas retrieval or establish critical procedure completeness. Keep claim support, required-fact review and false abstentions separate. |
| Long manuals, tables, charts and cross-page evidence | [MMLongBench-Doc](https://arxiv.org/html/2407.01523v3), OCR-Reasoning and CharXiv reasoning test document/visual tasks. | The paper revision and project page have different question counts; pin the dataset revision. Supply actual images and page attribution. Text-only context is not a visual test. |
| Tool choice, exact arguments and declining irrelevant calls | [BFCL V4 methodology](https://gorilla.cs.berkeley.edu/blogs/15_bfcl_v4_web_search.html) and its [first-party CSV](https://gorilla.cs.berkeley.edu/data_overall.csv). | Overall BFCL includes web search and memory, unlike Atlas. Inspect tool and irrelevance submetrics. The CSV URL is unversioned; retain its snapshot rather than calling it a newer leaderboard version. |
| Evidence ranking across text and visual pages | [ViDoRe v3](https://huggingface.co/blog/QuentinJG/introducing-vidore-v3), including USAF technical orders, and its [pipeline evaluation](https://huggingface.co/blog/antoineedy/vidore-v3-pipeline-framework-and-leaderboard). | NDCG@10 is retrieval quality, not answer correctness. Keep exact-identifier checks and compare first-pass recall and required-fact coverage before reranking. |
| Source extraction | ParseBench, table fidelity, OCR character error and original-page review. | A parser score cannot select an answer model. Measure cells, headers, units, footnotes, page coordinates, memory and failures on the same pages. |
| Instructions and hostile uploaded content | IFBench with its exact strict/loose mode; [BIPIA](https://arxiv.org/html/2312.14197v4) tests indirect source instructions. | Neither general instruction following nor one successful injection fixture proves scope safety. Keep clean/attacked answer pairs and missed/false refusals. |

General science, mathematics and coding scores can motivate a reasoning candidate. They do not certify source fidelity, freshness, exact serial identity, RCA causation or recorded compliance. No reviewed public result replaces changed/deleted-record and conflicting-revision tests in Atlas.

### Public scores that can be attributed to exact models

| Model and source | Published result | Interpretation for Atlas |
|---|---|---|
| Gemma 4 26B A4B / 31B, [FACTS Grounding v2](https://www.kaggle.com/benchmarks/google/facts-grounding/leaderboard) | 80.9 ±1.9 / 80.7 ±1.9. | Good reason to screen both for grounded answers. Intervals overlap; do not declare a 0.2-point winner or call these Atlas accuracy. The fetched page has inconsistent update labels, so retain this as a 30 October retrieval snapshot. |
| Super VL / Ultra, [NVIDIA Table 10](https://docs.nvidia.com/nemotron/latest/nemotron/super35/evaluate.html) | AA-LCR: 68.63 / 75.19; strict IFBench: 70.86 / 82.94; GPQA Diamond: 89.52 / 86.99. | Different strengths, not a universal Ultra upgrade. The reported evaluation uses thinking on; Atlas's retained calls used thinking off. Ultra's local serial-conflation error still blocks promotion. Lightning's separately reported loose IFBench is not comparable to this strict score. |
| Super VL, same NVIDIA source | MMLongBench-Doc 62.82; OCR-Reasoning 65.08; CharXiv-RQ 80.82. | Supports keeping it as the visual baseline candidate. Does not mean the current text-only application path supplies diagram evidence. |
| Gemini 3.8 Flash, [Google model card](https://deepmind.google/models/model-cards/gemini-3-8-flash/) and [methodology](https://deepmind.google/models/evals-methodology/gemini-3-8-flash/) | CharXiv reasoning 86.2%; GDP.PDF all-pass 35.0%. | A credible visual challenger, not proof of complete industrial answers. Settings/harness differ from NVIDIA's. The retained API screen still took 160–201 seconds and had service failures. |
| Command A+, [Cohere release evaluation](https://cohere.com/blog/command-a-plus) | CharXiv reasoning 52.7%; family comparison reports telecom tool success 85% versus 37% for Command A Reasoning. | Motivates a newer combined vision/tool screen. These are provider results; internal North improvements are not a public, independent RAG acceptance score. |
| Command A Reasoning / GPT-5 Mini 2025-08-07, [BFCL native-function rows](https://gorilla.cs.berkeley.edu/data_overall.csv) | Overall 57.06% / 55.46%; multi-turn 50.12% / 27.50%; irrelevance detection 86.75% / 91.01%. | Tool and refusal strengths differ. Do not replace the overall score with a single-tool success or infer the hosting provider's latency from BFCL. |
| Mercury 3, [release announcement](https://www.inceptionlabs.ai/blog/introducing-mercury-3) | Vendor reports 1,068 output tokens/s and partner-specific agent trials. No matched grounding/document score was verified in the inspected sources. | Fast generation is not grounded-answer accuracy or account TTFT. Its case-specific evidence remains the retained 7/7 text screen in each mode; instant showed no quality loss there. |

Do not average these columns or rank models by scores from different tasks. NVIDIA's comparison includes DS-V4 Flash-0731 and Qwen3.8 Flash-Next; those are not the tested DeepSeek V4.1 Flash or Groq Qwen3.8-27B. A new catalogue name needs its own exact-version evidence.

### Retrieval and parser candidates

| Candidate and primary source | Published result | Decision boundary |
|---|---|---|
| [Nemotron 3.5 Embed 1B / 8B](https://build.nvidia.com/nvidia/nemotron-3_5-embed-1b/modelcard), BF16 | ViDoRe v3 NDCG@10, image + text: 58.82 / 61.47. | 1B outputs 2048 dimensions; 8B defaults to 4096. The 1B card claims a shared text space with the existing model, but still requires a matched retrieval comparison. Preserve the current index and validate model version, normalization and source links before any switch. |
| [Nemotron 3.5 Rerank 8B](https://build.nvidia.com/nvidia/nemotron-3_5-rerank-8b/modelcard) | ViDoRe v3 image + text: 68.09 after reranking the Embed 8B model's top 50. | This is a pipeline result, not a standalone substitute for embedding recall. Endpoint entitlement, added latency and performance against the current 1B reranker remain untested. |
| [Nemotron 3.5 Parse](https://build.nvidia.com/nvidia/nemotron-3.5-parse/modelcard) | ParseBench mean 69.05, versus Parse 2.0 at 64.46 and PaddleOCR-VL 1.6 at 67.43. Its table score is 72.60; chart score 49.89 is below Paddle's 54.24. | A hosted page-level candidate, not an established Docling replacement. Reference speed 14.21 pages/s used an H100 and excluded startup/preload/warmups. No laptop or endpoint speed/memory is established, and this table contains no matched Docling result. |

Keep current embeddings/reranking while testing answer models. Introduce a parser or image-retrieval change in a separate comparison. Exact serials and deterministic record/cell calculations still need literal lookup with source revision, labels and units; embeddings and larger models do not replace that contract.

### Selection for the next Atlas comparison

The user's 31 October decision narrows the next comparison to AI Studio Gemini: [3.8 Flash](https://ai.google.dev/gemini-api/docs/models/gemini-3.8-flash) first, with [3.6 Flash](https://ai.google.dev/gemini-api/docs/models/gemini-3.6-flash) and [3.5 Flash-Lite](https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite) as routine-work candidates. DeepSeek V4.1 Flash through NVIDIA NIM is the only other requested provider comparison. Treat 3.8 as the explicit exception to the user's 3.6 ceiling for other Gemini models. Earlier Mercury, Gemma, Cohere and Azure results remain evidence; their earlier integration priority is superseded. Keep Super VL as the active baseline until the selected candidate passes the full topic/generation/checker comparison, including longer procedures and conflicting revisions.

Google's [migration guidance](https://ai.google.dev/gemini-api/docs/whats-new-gemini-3.8) requires removing deprecated sampling controls. The [3.6/Flash-Lite guide](https://ai.google.dev/gemini-api/docs/whats-new-gemini-3.6) documents medium/high for 3.6 and minimal as Flash-Lite's default, with medium/high for more demanding tool tasks. The new direct screen uses 3.8 low, 3.6 medium and Flash-Lite minimal. These are task-profile candidates, not equal reasoning compute or a measured explanation for the earlier latency. All three have a documented [free Standard tier](https://ai.google.dev/gemini-api/docs/pricing), with content used to improve products. Use public/synthetic evidence. [Rate limits](https://ai.google.dev/gemini-api/docs/rate-limits) apply per project, not per key; current remaining allowances are not independently queried. A free-tier offer is not a production SLA.

Google-hosted Gemma is documented as free, with content used to improve products; use public/synthetic material. The supplied account screenshot shows 30 RPM, 16K TPM and 14.4K RPD for Gemma, so prompt volume can bind before request count. Cohere's 1,000-call monthly evaluation budget and Gemini Flash's supplied 20-RPD allowance also count classification and every check/correction. Inception's remaining free grant is one-time, not recurring. No free trial in this review establishes a production SLA or continuous entitlement. See section 11 for the primary offer links.

Lightning's omitted table numbers, Groq's serial/procedure errors and Ultra's identifier error remain blockers for their affected routes. GLM answered one table after 285 seconds; DeepSeek and NVIDIA-hosted Gemma returned 504 after about 302 seconds. Bolt returned 404; Step 5 failed output validation. These service/integration outcomes are retained, not ranked as wrong answers or proof of the models' general inability. None is an automatic fallback. Mistral's direct-provider account and zero-quota Foundry catalogue models remain outside that shortlist until access is established. NVIDIA-hosted Mistral is a separate endpoint; its requested diagnostic is described below.

## 13. User-requested NVIDIA endpoints — reviewed 30 October 2026

The six supplied links describe five chat models and one OCR model. Their official pages advertise NVIDIA trial endpoints. Trial access, model licences and production entitlement differ. Use hosted inference for this laptop; no local weights or NeMo Retriever deployment is needed for the small REST diagnostic. Public documentation snapshots are retained under evaluation-results/nvidia-requested-20261030/.

| Endpoint | Documented role and evaluation boundary |
|---|---|
| [Nemotron 3 Ultra 550B A55B](https://build.nvidia.com/nvidia/nemotron-3-ultra-550b-a55b) | Text reasoning and tools. The new screen enables thinking; earlier Atlas serial failures used thinking off. This is a configuration difference, not a controlled model-only improvement. The earlier public Table 10 results remain in section 12. |
| [Mistral Large 4 1T A52B](https://build.nvidia.com/mistralai/mistral-large-4-1t-a52b/modelcard) | Text/image input, tools and structured output. NVIDIA hosting is separate from the user's blocked direct Mistral account. The card reports an Artificial Analysis Intelligence Index v5 score of 26 and coding-agent score of 48%, without a matched Atlas grounding result. Neither public score establishes procedural completeness. The probe requests high reasoning. |
| [MiniMax M3.1 Flash](https://build.nvidia.com/minimaxai/minimax-m3.1-flash/modelcard) | Text/image understanding and tools. Its NVIDIA card marks this endpoint for research/development. The vendor comparison reports CharXiv RQ 82.5 and GDP.pdf AA 20.8 for official NVFP4 weights; these have different task definitions and are not Atlas accuracy or guarantees for this endpoint's latency. Check commercial terms separately before any production use. |
| [DeepSeek V4.1 Flash](https://build.nvidia.com/deepseek-ai/deepseek-v4.1-flash/modelcard) | Multimodal reasoning and tools. Its card separates base and instruct evaluations. A base-model DocVQA score must not be attributed to the tested instruct endpoint. The instruct results use a different reasoning/sampling configuration from this probe; earlier NVIDIA 504s remain service failures. |
| [GLM 5.3 Flash](https://build.nvidia.com/z-ai/glm-5-3-flash/modelcard) | Text/image input with OpenAI-style tool output. The URL uses glm-5-3-flash; the API ID is z-ai/glm-5.3-flash. The card says reasoning_effort defaults to max. The probe retains that default, so a slow result does not measure a tuned low-effort route. A GLM-5.3 score does not establish the Flash variant's quality. |
| [Nemotron OCR v2](https://build.nvidia.com/nvidia/nemotron-ocr-v2/modelcard) | Image text detection/recognition with word boxes. The card describes OmniDocBench crops and multilingual SynthDoG evaluation but supplies no aggregate accuracy table in the inspected extract. This is not a chat endpoint or a complete table/diagram parser. |

The text/image model cards sometimes describe a larger vendor context window than the hosted prototype page. This diagnostic uses short frozen inputs and establishes neither maximum usable context nor long-manual quality. Use the exact hosted request contract and measured resolved model. Public performance tables select candidates; the fixed-evidence/source review and later full-pipeline comparison decide whether a candidate serves Atlas's needs.

The completed [NVIDIA diagnostic](AUDIT.md#requested-nvidia-models-and-ocr--30-october-2026) gives Ultra thinking-on and MiniMax 7/7 frozen text checks, Mistral high 6/7, two 504s each for DeepSeek/GLM, and OCR 17/19 selected region checks with additional unscored label damage. MiniMax and Mistral passed the simple diagram. Ultra is a further text-reasoning candidate; MiniMax is a visual challenger. Neither replaces the current runtime or the earlier Mercury instant short-text integration priority. Mistral's 97-second text median exceeds the current generation deadline. OCR's duplicated heading and unit/label defects prevent a direct Docling replacement. Keep these local observations separate from the publisher scores above.

## 14. LarpRouter gateway review — 30 October 2026

Decision: treat this gateway as unverified. Permit only a bounded public/synthetic experiment after checking an actual free allowance. Do not send private manuals, site records, existing provider keys or payment details. No inference or model promotion occurred in the public review. A functioning endpoint or good answer cannot authenticate its underlying checkpoint, upstream authorisation or data-retention practice.

The [API documentation](https://larprouter.com/docs) gives https://larprouter.com/v1, Bearer authentication, Chat Completions, model listing and claimed streaming/tool/vision compatibility. The public [catalogue](https://larprouter.com/models) lists nine routes. The supplied account screenshots show six callable and three offline, with a $0 balance and a free-tier badge only for GLM 5.3 Flash. Catalogue presence, current capacity and free entitlement are separate observations. Paid-route inference requires confirmed free credit under this project's free-only constraint.

| Catalogue routes | Current evidence and Atlas decision |
|---|---|
| glm-5.3-flash | The user confirmed free allowance for this route only on 30 October and saved a key. Authenticated listing omitted it; one normal free-route request returned 503 in 0.785 seconds. No answer completed, retry or paid fallback followed. The other seven cases remain untested. |
| glm-5.3; deepseek-v4.1-flash | Online in the supplied screenshot, with published token prices. No free entitlement or response-quality measurement established here. The displayed DeepSeek 1017 version must not be assumed identical to the NVIDIA-tested checkpoint. |
| deepseek-v4.1-flash-1017-non-abliterated; deepseek-v4.1-flash-1017-abliterated; qwen3.8-27b-non-abliterated | Online in the screenshot under a Zero Data Retention category. This is a retention label, not an identified hosting company or independently verified retention contract. Keep each named variant separate; do not treat a refusal-modified variant as an accuracy improvement. |
| deepseek-v4.1-flash-fast; kimi-k3.1-pro; minimax-m3.1-flash | Offline in the supplied screenshot. Public listing does not prove current availability. Prior NVIDIA MiniMax results do not establish this gateway's quality, latency or entitlement. |

The [privacy policy](https://larprouter.com/privacy) says prompts/responses go upstream and operational records are retained, without a fixed retention period or named processor list in the reviewed text. It does not explain route-specific ZDR boundaries. The [terms](https://larprouter.com/terms) identify a support address but no legal entity, business address or jurisdiction in the reviewed sections. Searches found no independently attributable security audit or upstream-provider endorsement; this is a limit of the review, not proof of fraud.

Read-only HTTPS checks validated the certificate and observed HSTS, CSP on the docs page, and nosniff headers. These protect parts of transport/browser handling, not model provenance or business legitimacy. [Verisign RDAP](https://rdap.verisign.com/com/v1/domain/larprouter.com) records domain registration on 25 July 2026. The public [status API](https://larprouter.com/api/status) says operational but has no fresh model-health history for most listed routes; its one populated last-check date was 11 September. Do not use its headline or the homepage latency ticker as measured inference reliability.

The homepage advertises a $1 funding minimum while [Pricing](https://larprouter.com/pricing) advertises $0.01. Pricing describes automatic NOWPayments settlement; the [refund policy](https://larprouter.com/refund) also describes administrator-reviewed manual top-ups. These may be different flows or stale text, but their applicability needs clarification before funding. No payment, referral redemption or account change was made.

Context7 resolved the service but returned older Posty free-request claims rather than a current GLM allowance. Those claims were not adopted. The authenticated catalogue later listed GLM 5.3, both named DeepSeek 1017 variants and Qwen non-abliterated, with token prices. Capability flags do not establish working inference or free entitlement for those four routes; none was called. The user's later FAILED-only screenshot cannot establish the failure cause. The 31 October selection excludes this gateway. Public sources, read-only checks and both terminal screens remain in evaluation-results/larprouter-review-20261030/. No SDK, browser extension, MCP server, local model or dependency was installed.
