# Holdout-last sealed run: 7 never-run holdout cases then 6 never-run smoke cases, one process, once each, no retries.
# Probe offsets: stability-gate-01.json sent 3 NVIDIA attempts outside the ledger; no Flash-Lite probe.
$ErrorActionPreference = 'Continue'
Set-Location 'C:\Users\there\Downloads\atlas'
$d = 'evaluation-results\holdout-last-20261124'
$py = 'backend\.venv\Scripts\python.exe'
$since = (Get-Content "$d\window-start-utc.txt").Trim()
$bpid = (Get-Content "$d\backend-pid.txt").Trim()
$env:LANGSMITH_TRACING = 'false'; $env:LANGCHAIN_TRACING_V2 = 'false'
(Get-Date).ToUniversalTime().ToString('o') | Set-Content "$d\run-started-utc.txt"
& $py "$d\run_cases.py" "$d\sealed-run.json" $since $bpid 3 0 > "$d\sealed-run.console.txt" 2> "$d\sealed-run.err.txt"
(Get-Date).ToUniversalTime().ToString('o') | Set-Content "$d\run-finished-utc.txt"

