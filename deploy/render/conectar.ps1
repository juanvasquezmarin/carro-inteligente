# Conecta el carro local con el backend de IA desplegado en Render.
# Uso:  powershell -ExecutionPolicy Bypass -File .\deploy\render\conectar.ps1 -Url https://carro-ia.onrender.com
param(
    [Parameter(Mandatory = $true)][string]$Url
)

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$raiz = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $raiz

$Url = $Url.Trim().TrimEnd('/')
if ($Url -notmatch '^https?://') { Write-Host "La URL debe empezar por https://" -ForegroundColor Red; exit 1 }

Write-Host "Comprobando $Url/health ..."
try {
    $salud = Invoke-RestMethod "$Url/health" -TimeoutSec 40
    Write-Host "  IA en linea: LLM=$($salud.modelos.llm) VLM=$($salud.modelos.vlm) clave=$($salud.clave)" -ForegroundColor Green
} catch {
    Write-Host "  No responde: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "  Si el servicio estaba dormido, espera ~50 s y reintenta." -ForegroundColor Yellow
    exit 1
}
if (-not $salud.clave) {
    Write-Host "  Falta OPENCODE_API_KEY en las variables de Render." -ForegroundColor Red
    exit 1
}

# .env: reemplaza o añade IA_URL
$envFile = Join-Path $raiz ".env"
$lineas = @(Get-Content $envFile -ErrorAction SilentlyContinue)
$encontrada = $false
$lineas = $lineas | ForEach-Object {
    if ($_ -match '^IA_URL=') { $encontrada = $true; "IA_URL=$Url" } else { $_ }
}
if (-not $encontrada) { $lineas += "IA_URL=$Url" }
Set-Content -Path $envFile -Value $lineas -Encoding UTF8
Write-Host "  .env actualizado: IA_URL=$Url"

# Los servicios leen IA_URL al arrancar: se recrean.
# (PowerShell 5.1 trata la salida de progreso de Docker como error si Stop está activo)
$ErrorActionPreference = "Continue"
docker compose up -d --force-recreate command-server vla graphql ia-keepalive 2>&1 |
    Select-Object -Last 4 | ForEach-Object { Write-Host $_ }
$ErrorActionPreference = "Stop"

Write-Host "Esperando a que el carro use la IA remota..."
Start-Sleep -Seconds 10
try {
    $estado = Invoke-RestMethod 'http://127.0.0.1:8080/api/estado' -TimeoutSec 5
    Write-Host "  robot: $($estado.estado)" -ForegroundColor Green
} catch {
    Write-Host "  El carro no responde en local (¿está Docker arriba?)." -ForegroundColor Yellow
}

try {
    $r = Invoke-RestMethod 'http://127.0.0.1:8080/api/comando' -Method Post `
        -ContentType 'application/json' -Body '{"texto":"gira a la izquierda"}' -TimeoutSec 120
    Write-Host "  comando de prueba -> $($r | ConvertTo-Json -Compress)" -ForegroundColor Green
} catch {
    Write-Host "  Comando de prueba falló: $($_.Exception.Message)" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "Listo. Frontend local: http://127.0.0.1:8080 (IA en $Url)" -ForegroundColor Green
