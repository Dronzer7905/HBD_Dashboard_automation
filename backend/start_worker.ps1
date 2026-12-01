# Start one isolated worker in the foreground; start_all.ps1 launches all four.
param(
    [ValidateSet('default', 'fast_news', 'quick_commerce', 'heavy_ingestion')]
    [string]$Queue = 'default'
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$python = Join-Path $PSScriptRoot 'venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    $python = (Get-Command python -ErrorAction Stop).Source
}

$workerProfiles = @{
    default = @{ Queues = 'default,celery'; Concurrency = 2 }
    fast_news = @{ Queues = 'fast_news'; Concurrency = 2 }
    quick_commerce = @{ Queues = 'quick_commerce'; Concurrency = 2 }
    heavy_ingestion = @{ Queues = 'heavy_ingestion'; Concurrency = 1 }
}
$workerProfile = $workerProfiles[$Queue]
& $python -c "import importlib.util; raise SystemExit(0 if importlib.util.find_spec('gevent') else 1)"
$pool = if ($LASTEXITCODE -eq 0) { 'gevent' } else { 'solo' }
$concurrency = if ($pool -eq 'solo') { 1 } else { $workerProfile.Concurrency }
Write-Host "Starting hbd-$Queue ($pool), consuming $($workerProfile.Queues)"
& $python -m celery -A celery_app.celery worker --loglevel=info -P $pool -c $concurrency -Q $workerProfile.Queues --hostname "hbd-$Queue@%h"
exit $LASTEXITCODE
