# Part 4 development rerun: 10 cases from dev-cases.json, one process, once each, no retries.
$ErrorActionPreference = 'Continue'
Set-Location 'C:\Users\there\Downloads\atlas'
$d = 'evaluation-results\remaining-fixes-20261125\part4'
$py = 'backend\.venv\Scripts\python.exe'
$since = (Get-Content "$d\window-start-utc.txt").Trim()
$bpid = (Get-Content "$d\backend-pid.txt").Trim()
$h = (Get-Content "$d\settings-check.json" -Raw | ConvertFrom-Json).ledger.google_since_pacific_midnight.'gemini-4-hydrogen'
if (-not $h) { $h = 0 }
$h = [int]$h + 3  # the 3 Part 1 Hydrogen probes (04:39-04:44Z, same Pacific day) may be outside the app ledger
$env:LANGSMITH_TRACING = 'false'; $env:LANGCHAIN_TRACING_V2 = 'false'
(Get-Date).ToUniversalTime().ToString('o') | Set-Content "$d\run-started-utc.txt"
& $py "$d\run_cases.py" "$d\dev-run.json" $since $bpid $h > "$d\dev-run.console.txt" 2> "$d\dev-run.err.txt"
(Get-Date).ToUniversalTime().ToString('o') | Set-Content "$d\run-finished-utc.txt"
