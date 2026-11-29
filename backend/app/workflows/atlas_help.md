## What Atlas is
Atlas is an asset-knowledge assistant for industrial sites. It reads your manuals, datasheets, procedures and scanned forms, imports asset records such as equipment lists and work orders, links them into a knowledge graph, and answers questions with citations to the exact pages and records it used. It answers only from what you upload or sync. It does not browse the web.

## Asking questions (Ask Copilot)
Open Ask Copilot from the sidebar and type a question. Choose "All sources" to search every document and asset record, or pick up to eight manuals so answers use only those files. Each answer cites its sources with numbers such as [1]; open Sources under the answer to see the quoted passage and open the original page. Follow-up questions keep the conversation context, so you can say "and what about the other model?". Conversations are saved, and you can reopen them from the Conversations list. Use Stop to cancel an answer and Ask again to regenerate one.

## Attaching files in the chat
Click the paperclip next to the message box, or drag a file onto it, to upload a PDF, PNG or JPEG. The file is processed in the background and the conversation then uses it. Limits: 50 MB per file, 100 MB per upload, at most 1,000 pages per PDF and 20 megapixels per image. Word, Excel and PowerPoint files are not accepted; save them as PDF first.

## Chat settings
The settings button in the chat lets you change the answer length, the creativity (lower is more precise, higher is more varied), the level of detail, and whether the model's thinking is shown. Settings are saved in your browser.

## Uploading documents (Workflows, Documents)
Open Workflows, then Documents, to upload several manuals at once and follow their progress. Born-digital PDFs are read directly. Scanned pages, tables and figures are read by a hosted page reader; machine-read text is labelled so you can check it against the page image. Uploads run in the background: you can close the tab and come back. Each document shows how many passages are searchable. Reprocess re-reads a document, and Extract assets finds equipment mentioned in it.

## Connectors and asset records
Connectors import asset records from files (JSON, CSV or Excel) or from a connected system. Atlas maps their fields, links records that describe the same asset, and publishes them to the knowledge graph. A sync runs in the background and can be paused or resumed.

## Assets and the knowledge graph
Assets lists every canonical asset with its source records. Knowledge Graph shows how assets, documents, work orders and sensors connect; click a node to inspect it. Relationships come only from recorded data.

## Review queue
When Atlas is unsure whether two records describe the same asset, or when a connector's data changes shape, it adds an item to the Review queue instead of guessing. Approve or reject each item there.

## Root cause analysis (RCA)
Ask "why did <asset> fail?" or open Workflows, then RCA. Atlas gathers the asset's incidents, work orders, dependencies and relevant manual pages, and proposes cited hypotheses. RCA gives hypotheses to investigate; it does not certify equipment safety.

## Compliance
Ask "check compliance for <asset>" or open Workflows, then Compliance. Atlas compares recorded inspection and maintenance obligations with their intervals and last completion dates, as of a date you choose, and lists what is compliant, overdue, at risk or unknown. It checks recorded obligations only; it does not certify legal compliance.

## When an answer cannot be found
If the sources do not contain the answer, Atlas says so rather than guessing. Try naming the manual, using the document's own terms, giving a model or serial number, or selecting the relevant manuals. If a page is a scan or diagram, its image is checked with the answer.
