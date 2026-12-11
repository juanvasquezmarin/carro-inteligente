# Despliegue del frontend en AWS Lightsail Containers (la ruta que funciona en esta cuenta).
# Uso:  .\deploy\lightsail.ps1 -BackendUrl "https://tu-tunel.trycloudflare.com"
param(
    [Parameter(Mandatory = $true)][string]$BackendUrl,
    [string]$Service = "carro-frontend",
    [string]$Region = "us-east-1",
    [string]$Label = "app"
)
$ErrorActionPreference = "Continue"
Set-Location (Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path))

function Escribir-Json([string]$ruta, [string]$contenido) {
    [System.IO.File]::WriteAllText($ruta, $contenido, (New-Object System.Text.UTF8Encoding($false)))
}

$null = aws sts get-caller-identity 2>&1
if ($LASTEXITCODE -ne 0) { Write-Host "Credenciales AWS invalidas." -ForegroundColor Red; exit 1 }

# 1) Servicio de contenedores
$null = aws lightsail get-container-services --region $Region --query "containerServices[?containerServiceName=='$Service']" --output text 2>&1
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace((aws lightsail get-container-services --region $Region --query "containerServices[?containerServiceName=='$Service'].state" --output text))) {
    Write-Host "Creando servicio Lightsail $Service..."
    $null = aws lightsail create-container-service --service-name $Service --power nano --scale 1 --region $Region 2>&1
}
for ($i = 0; $i -lt 30; $i++) {
    $st = aws lightsail get-container-services --region $Region --query "containerServices[0].state" --output text
    if ($st -eq "READY") { break }
    Start-Sleep -Seconds 10
}
Write-Host "estado del servicio: $st"

# 2) Imagen (siempre se reconstruye para incluir los cambios del frontend)
Write-Host "Construyendo imagen..."
docker build -f deploy/Dockerfile -t carro-frontend:latest .
if ($LASTEXITCODE -ne 0) { Write-Host "Fallo el build" -ForegroundColor Red; exit 1 }
Write-Host "Subiendo imagen a Lightsail..."
$push = aws lightsail push-container-image --service-name $Service --label $Label --image carro-frontend:latest --region $Region 2>&1 | Out-String
$ref = ([regex]::Match($push, '":[^"]+"|:\S+\.\d+')).Value -replace '"', ''
if (-not $ref) { Write-Host "No se pudo subir la imagen:`n$push" -ForegroundColor Red; exit 1 }
Write-Host "imagen: $ref"

# 3) Despliegue
$payload = @{
    serviceName = $Service
    containers = @{
        $Label = @{
            image = $ref
            ports = @{ "80" = "HTTP" }
            environment = @{ BACKEND_URL = $BackendUrl }
        }
    }
    publicEndpoint = @{
        containerName = $Label
        containerPort = 80
        healthCheck = @{ healthyThreshold = 2; unhealthyThreshold = 2; timeoutSeconds = 5; intervalSeconds = 10; path = "/health"; successCodes = "200" }
    }
} | ConvertTo-Json -Depth 8
$file = Join-Path $env:TEMP "lightsail-deploy.json"
Escribir-Json $file $payload
$null = aws lightsail create-container-service-deployment --cli-input-json "file://$file" --region $Region 2>&1
$dep = aws lightsail get-container-service-deployments --service-name $Service --region $Region --query "deployments[0].version" --output text
if (-not $dep -or $dep -notmatch '^\d+$') {
    Write-Host "No se pudo crear el despliegue. Revisa la salida de AWS." -ForegroundColor Red
    exit 1
}
Write-Host "despliegue version $dep; esperando a ACTIVE..."

for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Seconds 15
    $cur = aws lightsail get-container-service-deployments --service-name $Service --region $Region --query "deployments[?version=='$dep'].state" --output text
    Write-Host "  despliegue: $cur"
    if ($cur -eq "ACTIVE") { break }
}
$url = aws lightsail get-container-services --region $Region --query "containerServices[0].url" --output text
Write-Host ""
Write-Host "Frontend en AWS: $url" -ForegroundColor Green
