# Cambia la IP de IP Webcam y reinicia el nodo de vision.
# Uso:  powershell -ExecutionPolicy Bypass -File .\camara.ps1 -Ip 192.168.137.42
param(
    [Parameter(Mandatory = $true)][string]$Ip
)

$ErrorActionPreference = "Stop"
$raiz = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $raiz

if ($Ip -notmatch '^\d{1,3}(\.\d{1,3}){3}$') {
    Write-Host "IP no valida: $Ip" -ForegroundColor Red
    exit 1
}

$url = "http://${Ip}:8080/video"
$lineas = @(Get-Content .env -ErrorAction SilentlyContinue)
$encontrada = $false
$lineas = $lineas | ForEach-Object {
    if ($_ -match '^CAMERA_URL=') { $encontrada = $true; "CAMERA_URL=$url" } else { $_ }
}
if (-not $encontrada) { $lineas += "CAMERA_URL=$url" }
Set-Content -Path .env -Value $lineas -Encoding UTF8
Write-Host "CAMERA_URL=$url" -ForegroundColor Green

Write-Host "Reiniciando vision y proxy de video..." -ForegroundColor Cyan
$ErrorActionPreference = "Continue"
docker compose up -d --force-recreate vision video 2>&1 | Select-Object -Last 3 | ForEach-Object { Write-Host $_ }
$ErrorActionPreference = "Stop"

Write-Host "Esperando a que conecte (25 s)..."
Start-Sleep -Seconds 25
try {
    $s = Invoke-RestMethod 'http://127.0.0.1:8080/api/estado' -TimeoutSec 5
    if ($s.camara) {
        Write-Host "Camara conectada." -ForegroundColor Green
    } else {
        Write-Host "Vision arranco pero aun no hay imagen. Revisa IP Webcam (pantalla encendida, Start server)." -ForegroundColor Yellow
    }
    Write-Host "Abre http://127.0.0.1:8080"
} catch {
    Write-Host "El carro no responde en local. Ejecuta .\start.ps1" -ForegroundColor Yellow
}
