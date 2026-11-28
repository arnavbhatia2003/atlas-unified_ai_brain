# WP-15 development rerun: start the backend as OPERATIONS.md says (one worker, loopback :8001) against the retained app DB.
# Process-only overrides: tracing off, NVIDIA_MAX_RPM=30, Docling off, no remote parser. Chat only; no upload runs.
# No chain or timeout override.
$ErrorActionPreference = 'Stop'
Set-Location 'C:\Users\there\Downloads\atlas'
$d = 'evaluation-results\wp15-rubrics-20261128'
$py = 'backend\.venv\Scripts\python.exe'
Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue  # The app DB comes from backend/.env, never the test DB.
$env:LANGSMITH_TRACING = 'false'; $env:LANGCHAIN_TRACING_V2 = 'false'
$env:NVIDIA_MAX_RPM = '30'; $env:DOCLING_ENABLED = 'false'; $env:REMOTE_PARSER_CODESPACE = ' '

Remove-Item Env:CHAT_MODEL_CHAIN, Env:CHAT_FAST_MODEL_CHAIN, Env:CHAT_VISUAL_MODELS, Env:CHAT_FALLBACK_TIMEOUT_SECONDS -ErrorAction SilentlyContinue
& $py evaluation-results\holdout-last-20261124\precheck.py "$d\settings-check.json" | Out-Null
& $py backend\manage.py check *> "$d\manage-check-gate.txt"
(Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ") | Set-Content "$d\window-start-utc.txt"
$p = Start-Process -FilePath $py -ArgumentList '-m','uvicorn','app.main:app','--app-dir','backend','--host','127.0.0.1','--port','8001','--workers','1','--no-proxy-headers' `
    -RedirectStandardOutput "$d\backend-out.txt" -RedirectStandardError "$d\backend-err.txt" -PassThru -WindowStyle Hidden
$p.Id | Set-Content "$d\backend-pid.txt"
(Get-Date).ToUniversalTime().ToString('o') | Set-Content "$d\backend-started-utc.txt"
@{LANGSMITH_TRACING='false'; LANGCHAIN_TRACING_V2='false'; NVIDIA_MAX_RPM=30; DOCLING_ENABLED='false'; REMOTE_PARSER_CODESPACE='" " (blank, disabled)';
  
  CHAT_MODEL_CHAIN='not set (config default)'; CHAT_FAST_MODEL_CHAIN='not set (config default)'; CHAT_VISUAL_MODELS='not set (config default)'} | ConvertTo-Json | Set-Content "$d\backend-env-overrides.json"
