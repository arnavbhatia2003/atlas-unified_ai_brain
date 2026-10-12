# Layer 9 - Ask copilot

The chat is a router, not a free-roaming agent. A question is sorted to one handler,
so every answer is grounded and the number of model calls per turn stays fixed.

```mermaid
flowchart TB
    Q["User question"] --> RT{{"Route<br/>keywords first"}}:::hero
    RT --> ASK["Ask<br/>grounded answer from retrieval"]
    RT --> LK["Asset lookup<br/>answer from the knowledge document"]
    RT --> OV["Overview<br/>counts, straight from the database"]
    RT --> RCA["Root cause"]
    RT --> CMP["Compliance"]

    classDef hero fill:#4f46e5,color:#fff,stroke:#4f46e5;
```

## Why a router
A free agent can wander, call tools unpredictably, and invent. Fixing the routes
keeps answers traceable and cost bounded. Simple counts never touch a model at all.

Two things are computed rather than asked of the model, so they can't be
hallucinated: the **confidence** of an answer and any **contradicting evidence**,
from open identity-conflict review items. This is not complete semantic contradiction detection across PDFs, and heuristic confidence is not a calibrated correctness probability.

Actual route, retrieval, model-generation and validation steps stream to the UI. Grounded JSON is validated before the answer is displayed; the UI does not reveal private model reasoning. First model output and validated-answer latency are different measurements. Token rate is unavailable when the provider returns only a completed chunk. LangSmith tracing is configurable; it is now enabled locally with explicit user consent and each chat carries its root run ID.

Capabilities and conversation questions bypass PDF search. Recent logged incidents query operational graph links rather than relabel historical incident reports as recent events. Asset lookup can include graph relationships; RCA and compliance dispatch to their dedicated subgraphs. This remains a bounded read-only router, not an arbitrary write/execution agent.

**How this is wired - LangGraph:** a library for laying out LLM steps as an explicit
graph of stages. It is used so the route and each handler are inspectable and
testable, instead of one opaque prompt.

Two routes deserve their own view: [10 root cause](10-rca.md) and
[11 compliance](11-compliance.md).
