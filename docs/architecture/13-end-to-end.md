# Layer 13 - End-to-end

Two flows connect every layer above: getting data in, and getting an answer out.
Both stream their progress to the user.

## Getting data in

```mermaid
sequenceDiagram
    autonumber
    participant UI as Web app
    participant API as Backend
    participant DB as Database
    participant AI as Models

    UI->>API: sync a source
    API->>DB: store only new records
    API->>API: discover schema · resolve · build graph
    API->>AI: embed new text
    API->>DB: write assets, edges, knowledge docs
    API-->>UI: live status per step, then done
```

## Getting an answer out

```mermaid
sequenceDiagram
    autonumber
    participant UI as Web app
    participant API as Backend
    participant DB as Database
    participant AI as Models

    UI->>API: ask a question
    API->>API: route by intent
    API->>DB: search records + knowledge docs
    API->>AI: re-score, then reason over evidence
    AI-->>API: generated JSON and usage
    API->>API: validate response, citations and quotes
    API-->>UI: verified response contract or explicit failure
    API-->>UI: answer + citations + confidence
```

**How the live updates travel - Server-Sent Events (SSE):** a plain one-way stream
over ordinary HTTP where the server pushes messages as they happen. It is used so
each step's status and processing steps appear as they happen; validated answers are released after checks, with no polling
and no two-way socket to manage.

First processing status, first provider output and first validated answer are measured separately. Streaming status is not proof of token streaming or answer correctness.
