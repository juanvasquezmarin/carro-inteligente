# Tunel publico al gateway local para que el frontend de AWS pueda alcanzarlo.
# Uso:  .\deploy\tunnel.ps1        (dejalo abierto; copia la URL que imprime)
$ErrorActionPreference = "Stop"
$exe = Join-Path $PSScriptRoot "cloudflared.exe"

if (-not (Test-Path $exe)) {
    Write-Host "Descargando cloudflared..."
    Invoke-WebRequest "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe" -OutFile $exe
}

Write-Host "Abriendo tunel a http://localhost:8080 ..." -ForegroundColor Cyan
Write-Host "Copia la URL https://....trycloudflare.com que aparece abajo y usala como -BackendUrl." -ForegroundColor Yellow
& $exe tunnel --url http://localhost:8080 --no-autoupdate
