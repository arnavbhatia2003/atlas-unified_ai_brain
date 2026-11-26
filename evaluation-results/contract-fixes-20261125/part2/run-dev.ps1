# Contract-fixes Part 2 development re-test: 5 cases from dev-cases.json, one process, once each, no retries.
$ErrorActionPreference = 'Continue'
Set-Location 'C:\Users\there\Downloads\atlas'
$d = 'evaluation-results\contract-fixes-20261125\part2'
$py = 'backend\.venv\Scripts\python.exe'
$since = (Get-Content "$d\window-start-utc.txt").Trim()
$bpid = (Get-Content "$d\backend-pid.txt").Trim()
# Hydrogen account usage: the larger of the app ledger's last-24 h and since-Pacific-midnight counts (no direct probe in this workflow).
$u = (Get-Content "$d\usage-before-01.json" -Raw | ConvertFrom-Json).google.'gemini-4-hydrogen'
$h = [Math]::Max([int]$u.last_24h, [int]$u.since_pacific_midnight)
$env:LANGSMITH_TRACING = 'false'; $env:LANGCHAIN_TRACING_V2 = 'false'
(Get-Date).ToUniversalTime().ToString('o') | Set-Content "$d\run-started-utc.txt"
& $py "$d\run_cases.py" "$d\dev-run.json" $since $bpid $h > "$d\dev-run.console.txt" 2> "$d\dev-run.err.txt"
(Get-Date).ToUniversalTime().ToString('o') | Set-Content "$d\run-finished-utc.txt"
