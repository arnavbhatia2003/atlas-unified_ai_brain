---
name: atlas-tools
description: Choose Atlas development skills and tools for library documentation, public research, focused implementation, import boundaries, RAG evaluation, architecture validation or tool setup. Routes Context7, Ponytail and relevant installed marketplace plugins; separate from the deployed chatbot.
---

# Atlas Project Tools

Read [project memory](../../../AGENTS.md) and the [tool guide](../../../docs/OPERATIONS.md#developer-tools-and-skills). Use the tool that helps the current task; ordinary edits do not require every tool.

- **Context7 MCP:** retrieve current library, framework, SDK and API documentation when syntax, configuration, compatibility or version-specific behavior matters. Resolve the official library ID before querying, unless the user supplied an exact ID. Match the installed version where available and check examples against local pins. Send public technical questions, not private code or credentials. Use OpenAI Docs for OpenAI product and Codex configuration questions.
- **Ponytail:** use the installed ponytail:ponytail skill for implementation and review. Read its current SKILL.md from the session catalogue; preserve the active level and the user's ability to disable it. Inspect callers, make the smallest complete fix and run the required checks. Do not copy or replace the plugin.
- **Exa MCP:** find current public research and official documentation. Verify important facts in the original source. Send public queries only.
- **DeepWiki MCP:** orient within a public repository, then inspect its actual source. Treat generated explanations and unindexed lookups as fallible.
- **Import Linter:** check the existing Python import contract when changing package boundaries or dependencies. Use backend/.venv and backend/.importlinter.
- **Ragas:** after error analysis, choose a defined metric and fixed source labels. Use backend/.venv-eval, RAGAS_DO_NOT_TRACK=true and tracing disabled. Hosted metrics need a declared budget and authorised evidence. Prefer evaluate_components.py for the diagnostic it already supports.
- **LikeC4:** validate an existing architecture model when it changes, using the pinned offline npx cache in Operations. Generate architecture artifacts only on explicit request; preserve Archify.

For other marketplace plugins, inspect the current session's skill catalogue and tool inventory. Read the matching SKILL.md before use and choose the connected capability that serves the task, such as Sentry for a supplied issue or GitHub for an authorised repository review. Respect explicit-invocation rules, source permissions and external-action approval. Do not run every installed plugin or create duplicate installations, MCP registrations or hooks. A plugin listed in the marketplace is not proof that its tools are connected or authorised.

Check the current tool inventory before calling an MCP tool. Prefer an available native research tool over a separate HTTP client. Registration in codex mcp list does not prove connection in this session. If a configured server is absent, report that distinction and use official-source web research where available. Do not create duplicate servers or claim a restart/connection happened without verification.

Keep private sources and secrets out of public research. Keep failures and measurements under evaluation-results/. Update the existing guide that owns a changed decision. The SessionStart hook supplies a routing reminder; it does not execute these tools, grant permissions or run paid evaluations.
