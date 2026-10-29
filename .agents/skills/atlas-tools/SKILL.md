---
name: atlas-tools
description: Choose and use Atlas development tools for public research, Python import boundaries, RAG evaluation, existing architecture validation, or tool-setup diagnosis. Applies to the Atlas repository; these tools are separate from the deployed chatbot.
---

# Atlas Project Tools

Read [project memory](../../../AGENTS.md) and the [tool guide](../../../docs/OPERATIONS.md#developer-tools-and-skills). Use the tool that helps the current task; ordinary edits do not require every tool.

- **Exa MCP:** find current public research and official documentation. Verify important facts in the original source. Send public queries only.
- **DeepWiki MCP:** orient within a public repository, then inspect its actual source. Treat generated explanations and unindexed lookups as fallible.
- **Import Linter:** check the existing Python import contract when changing package boundaries or dependencies. Use backend/.venv and backend/.importlinter.
- **Ragas:** after error analysis, choose a defined metric and fixed source labels. Use backend/.venv-eval, RAGAS_DO_NOT_TRACK=true and tracing disabled. Hosted metrics need a declared budget and authorised evidence. Prefer evaluate_components.py for the diagnostic it already supports.
- **LikeC4:** validate an existing architecture model when it changes, using the pinned offline npx cache in Operations. Generate architecture artifacts only on explicit request; preserve Archify.

Check the current tool inventory before calling an MCP tool. Prefer an available native research tool over a separate HTTP client. Registration in codex mcp list does not prove connection in this session. If a configured server is absent, report that distinction and use official-source web research where available. Do not create duplicate servers or claim a restart/connection happened without verification.

Keep private sources and secrets out of public research. Keep failures and measurements under evaluation-results/. Update the existing guide that owns a changed decision. The SessionStart hook supplies a routing reminder; it does not execute these tools, grant permissions or run paid evaluations.
