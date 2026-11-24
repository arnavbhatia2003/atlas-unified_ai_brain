# Part 2 sealed run: 10 unrun holdout cases then 6 unrun smoke cases, one process, once each, no retries.
# Probe offsets: health-probe-01.json sent 1 NVIDIA and 1 Flash-Lite attempt outside the ledger.
$ErrorActionPreference = 'Continue'
Set-Location 'C:\Users\there\Downloads\atlas'
$d = 'evaluation-results\holdout-final-20261124'
$py = 'backend\.venv\Scripts\python.exe'
$since = (Get-Content "$d\window-start-utc.txt").Trim()
$bpid = (Get-Content "$d\backend-pid.txt").Trim()
$env:LANGSMITH_TRACING = 'false'; $env:LANGCHAIN_TRACING_V2 = 'false'
(Get-Date).ToUniversalTime().ToString('o') | Set-Content "$d\run-started-utc.txt"
& $py "$d\run_cases.py" "$d\sealed-run.json" $since $bpid 1 1 > "$d\sealed-run.console.txt" 2> "$d\sealed-run.err.txt"
(Get-Date).ToUniversalTime().ToString('o') | Set-Content "$d\run-finished-utc.txt"
