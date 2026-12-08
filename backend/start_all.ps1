# Start isolated workers plus the existing Drive scanner and Flask API.
$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot 'venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    $python = (Get-Command python -ErrorAction Stop).Source
}

foreach ($queue in @('default', 'fast_news', 'quick_commerce', 'heavy_ingestion')) {
    $workerScript = Join-Path $PSScriptRoot 'start_worker.ps1'
    $worker = Start-Process -FilePath 'powershell.exe' -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru -ArgumentList @(
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$workerScript`"", '-Queue', $queue
    )
    Write-Host "Started worker launcher for $queue (PID $($worker.Id))"
}

$beatScript = Join-Path $PSScriptRoot 'start_beat.ps1'
$beat = Start-Process -FilePath 'powershell.exe' -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru -ArgumentList @(
    '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$beatScript`""
)
Write-Host "Started Beat launcher (PID $($beat.Id))."

$scanner = Start-Process -FilePath $python -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru -ArgumentList 'worker_etl.py'
$api = Start-Process -FilePath $python -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru -ArgumentList @('app.py', '--runserver')
Write-Host "Started Drive scanner (PID $($scanner.Id)) and Flask API (PID $($api.Id))."
Write-Host 'Launch requests issued. Verify worker ping and active_queues before publishing work.'
