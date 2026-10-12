# Layer 8 - Retrieval

A question is answered from evidence, not memory. Asset-record dense and keyword rankings are fused with RRF, then reranked. The best matching OKF dossier is appended as consolidated context. The earlier three-way diagram below describes the design intention, not an exact three-way RRF implementation.

```mermaid
flowchart TB
    Q["Question"] --> V["Vector search<br/>records by meaning"]
    Q --> K["Keyword search<br/>records by exact words"]
    Q --> B["Vector search<br/>knowledge documents"]

    V --> RRF{{"Fuse rankings"}}:::hero
    K --> RRF
    B --> RRF
    RRF --> RR["Re-score top matches"]
    RR --> TOP["Best evidence → answer"]:::good

    classDef hero fill:#4f46e5,color:#fff,stroke:#4f46e5;
    classDef good fill:#dcfce7,color:#166534,stroke:#16a34a;
```

## Why three searches, then two more steps
Meaning-search finds paraphrases; keyword-search catches exact ids and codes;
searching the knowledge documents pulls in already-consolidated context. Combining
all three recovers matches any single method misses.

- **Fusing rankings (Reciprocal Rank Fusion):** a method that blends several ranked
  lists by rank position, so no list needs a hand-tuned weight.
- **Re-scoring (cross-encoder rerank):** a model that reads the question and a
  candidate together and judges the pair directly - slower, so it runs only on the
  short list, buying precision at the top.

Both **vector search** (meaning) and **keyword search** (exact words) run inside the
same PostgreSQL instance - vectors via its `pgvector` extension, keywords via its
built-in full-text index.

Next, how a user actually asks: [09 Ask copilot](09-ask-copilot.md).

## Document retrieval

Short scoped documents (up to 60,000 characters) supply whole-document context. Larger PDFs use passage embeddings plus GIN full-text retrieval, RRF and NVIDIA reranking. Broad explanations retrieve opening and distributed passages rather than search for the word “explain”; these summaries explicitly state their sampled coverage. Explicitly named documents are retrieved separately for cross-document questions. Missing passage embeddings and reranker outages produce warnings. Dense indexing does not prove retrieval completeness or answer correctness.
