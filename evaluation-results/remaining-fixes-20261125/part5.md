# Part 5: TASKS reconciliation (25 November 2026)
No live call, no code change. Base: d343ec9.

Method: for every unchecked item T05–T33, the agent compared the item's "Done when" criteria with the retained evidence it cites and with the 23–25 November runs (practice-holdout-20261123, holdout-fixes/final/last-20261124, remaining-fixes-20261125 parts 1–4). An item is checked only if every criterion has retained evidence and a commit. The practice cases are development cases, so they cannot close T26.

Result: no item met every criterion, so none was newly checked. Count: 8 of 33 checked (T01–T04, T07, T08, T18, T21), 24 open (18 demo, 6 wider), and T31 descoped by the user's single-owner decision of 13 November 2026 (docs/PRODUCT.md). Each open item in TASKS.md now ends with one "Status, 25 November" line: what is done and the exact remaining gate.

Closest calls, kept open:
- T05: live multi-claim answers fit their caps, but the Part 4 `ChatBudgetExceeded` stops do not say which cap ran out, and the account allowance is unverified.
- T10: upload jobs reach the Codespace parser and an unavailable worker fails visibly, but no accepted live answer cites a remote-parsed page, and the Docling-role decision lacks a matched mixed-PDF comparison.
- T12: the page-boundary split fix restored one page group, but procedure-section and table-group constructions were not compared.
