$ErrorActionPreference = "Stop"
$stage = New-Item -ItemType Directory -Path (Join-Path $env:TEMP ([guid]::NewGuid()))
Copy-Item "$PSScriptRoot/Dockerfile","$PSScriptRoot/railway.json","$PSScriptRoot/../monitor.py","$PSScriptRoot/../https_monitor.py" -Destination $stage.FullName
railway up $stage.FullName --path-as-root -s https-monitor -e production --detach
exit $LASTEXITCODE
