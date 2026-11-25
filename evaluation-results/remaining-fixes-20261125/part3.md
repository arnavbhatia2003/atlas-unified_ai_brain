# Part 3: handwriting and OCR (25 November 2026)
Development evidence only. Coop p2/p3 come from the practice-holdout cases, which are now development/regression cases. Nothing here is holdout accuracy.

## Method (`ocr/`)
- Gold: `ocr/gold-p2p3.json` copies 32 p2 fields and 3 p3 rules from the existing case gold. No new gold was written.
- p2 probe (`ocr/probe.py`): one Super VL call (nvidia/nemotron-3.5-super-vl-120b-a12b, temperature 0, no retry). It sends one fixed form-transcription prompt and returns JSON. p3 uses a plain-text transcription prompt. Images are rendered from the original PDF.
- Scoring (`ocr/score.py`): field = exact match after normalisation. Character accuracy = mean of max(0, 1 − Levenshtein/len(gold)) per field. p3 = all keywords of a rule present.
- Docling baseline: the stored Codespace OCR text from 24 November (`ocr/docling-stored-p2p3.json`). This plain text has no row binding, so row and X-mark fields score 0. Header and remark fields use the best substring match, a lenient upper bound.

## Results
| Candidate | Images sent | p2 exact /32 | p2 char acc | p3 /3 | Input tokens |
|---|---|---|---|---|---|
| Docling OCR as stored (default settings) | text | 1 | 0.141 | 2 | – |
| (i) current: 150 DPI page (app before this change) | 1 | 22, 23 | 0.794, 0.806 | 3 | 2,280 |
| (i) dpi300: native 300 DPI | 1 | 16 | 0.621 | – | 3,515 |
| (i) tiles: page + two 300 DPI halves | 3 | 24, 20 | 0.819, 0.707 | – | 8,936 |
| (i) upright: 300 DPI turned clockwise | 1 | 25, 25 | 0.824, 0.824 | – | 3,500 |
| (i) upright + two halves | 3 | 26, 26 | 0.828, 0.828 | – | 10,156 |
| (i) ccw: 300 DPI turned counterclockwise | 1 | 19 | 0.733 | – | 3,500 |
| **(i) rotations: 150 DPI page + clockwise + counterclockwise copies (winner)** | 3 | **27, 27** | **0.867, 0.871** | 3 | 6,482 |
| (ii) nvidia/nemotron-parse | – | not measured: no `*parse*` model in /v1/models (30 entries, `ocr/catalogue-01.json`) | | | |
| (iii) Docling OCR settings in the Codespace | – | not run. (i) reads the handwritten digits, so no Codespace start was requested. | | | |

- Turning the page caused the gain, not resolution. 300 DPI alone lost fields, and the upside-down turn lost fields. Unrotated tiles were unstable (24, then 20).
- In both winner runs, the 4P in the "Time of Obsn." column was missed. Run 04 read "4P" but put it in the X-mark list. It also read the X-mark dates (2, 4, 7, 12, 13, plus a false 31) without naming the columns. Run 01 assigned the same dates to every column. Run 04 read remark 1 as "blowing" instead of "Strong".
- 3 of 17 attempts returned HTTP 503 (current once, rotations twice). The later retries succeeded.

## Integrated change
`document_visuals._subset_main`: a selected PDF page with no native text layer also gets its existing 150 DPI derived PNG turned 90° each way. These copies are byte-identical to the measured winner (`ocr/integration-check-01.txt`). The copies use only the 8 MiB cap that remains after every selected page. If they do not fit, they are omitted with a visible `derived_notice`, and the selection is never rejected. `llm.provider_messages` sends NVIDIA the page image, then a note ("same original page … cite the original page"), then the two copies. Gemini still receives the original PDF page. Citations, packet ID, payload hash and custody stay on the original page bytes. The copies are not in `visual_description` and are never quoted.

## Not fixed
- FMH-1 p54: the repository OCR text layer reads "112K". That page has a native text layer, so it gets no copies. The claim check can still trust that text.
- Retrieval text for coop p2 is still the lossy Docling OCR. Only visual turns improve.
- Live chat effect is unmeasured. These are probes on one page, not answer runs.

## Calls
NVIDIA 17 inference attempts (14 completed, 3 HTTP 503), plus one free catalogue GET (not inference). Gemini 0. No 429, no 410. Codespace: 0 starts, 0 minutes. Workflow totals are in `calls-used.json`.

## Tests
Full offline suite: 727 passed (`part3-suite-run1.txt`). It includes 3 new tests: a scanned page gets turned copies and a text page does not; copies never reject a selection that fits; and NVIDIA block order, including the Gemini path staying unchanged.
