# One Beat runner per deployment; the Redis lease keeps duplicates passive.
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$python = Join-Path $PSScriptRoot 'venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    $python = (Get-Command python -ErrorAction Stop).Source
}
$state = Join-Path $PSScriptRoot 'logs\beat'
New-Item -ItemType Directory -Force -Path $state | Out-Null
& $python -m celery -A celery_app.celery beat --loglevel=info --scheduler celery_scheduler:VerifiedScheduler --schedule (Join-Path $state 'schedule') --pidfile (Join-Path $state 'beat.pid')
exit $LASTEXITCODE
