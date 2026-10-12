# Layer 3 - Chain-of-custody (documents)

An uploaded document can never be silently lost. One save is the dividing line:
fail before it and nothing is written; fail after it and the parse is kept and
marked recoverable.

```mermaid
flowchart TB
    U["Upload document"] --> P["Parse"]
    P -->|fails| X1["Nothing saved<br/>clean retry"]:::bad
    P -->|ok| SAVE["DURABLE SAVE<br/>the boundary"]:::hero
    SAVE --> POST["Extract + store"]
    POST -->|fails| X2["Parse kept<br/>marked recoverable"]:::warn
    POST -->|ok| DONE["Linked to its asset"]:::good

    classDef hero fill:#4f46e5,color:#fff,stroke:#4f46e5;
    classDef good fill:#dcfce7,color:#166534,stroke:#16a34a;
    classDef warn fill:#fef9c3,color:#854d0e,stroke:#eab308;
    classDef bad fill:#fee2e2,color:#991b1b,stroke:#ef4444;
```

Both failure paths are covered by explicit tests, so the two cases are provably
distinct rather than merely claimed.

**Current document path — PDFium and Docling:** native selectable text and original bytes are saved first. Image pages then use a warmed local Docling worker with Heron layout, TableFormer FAST and RapidOCR/ONNX Runtime. PNG/JPEG uploads retain their original image bytes and produce a PDF page for OCR and citation viewing. OCR errors retain the saved original and mark processing recoverable. Image-only pages never claim success through text-only extraction. English printed text is supported; handwriting, poor scans and diagram interpretation remain limitations.

After parsing, passage embeddings are indexed for semantic retrieval. Native text can be searched before this finishes. Semantic index status is reported separately. Installed-asset extraction is optional and samples at most 24 narrative passages; a reference manual does not automatically establish installed equipment.

Next: how fields are understood — [04 schema discovery](04-schema-discovery.md).
