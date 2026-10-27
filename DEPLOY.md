# Deployment

Use [docs/OPERATIONS.md](docs/OPERATIONS.md) for the current setup, secrets, key rotation, restart and recovery steps.
Use [docs/AUDIT.md](docs/AUDIT.md) for release blockers.

The examination path is a local browser, one backend process and PostgreSQL with pgvector.
Hosted AI calls require network access; chat has no web search.

- deploy/compose.local.yml starts a separate database on loopback port 5434.
- Dockerfile contains the full OCR dependency set. Verify model downloads and scanned pages on the target host.
- Dockerfile.slim omits OCR and requires DOCLING_ENABLED=false.
- deploy/docker-compose.yml contains the existing VM backend/Caddy setup. Put it behind an authenticated private gateway before use.
- render.yaml and railway.toml are deployment templates, not proof that the current build fits a host's limits.
- frontend/vercel.json handles SPA routing. Set VITE_API_URL before building.

Set backend secrets in the host's environment settings. Recreate the backend after rotating them.
Keep one worker and one replica. Retain the database and validate a backup restoration before migration.
The API has no built-in login or tenant isolation. Do not expose unrestricted access to private documents or funded model calls.
