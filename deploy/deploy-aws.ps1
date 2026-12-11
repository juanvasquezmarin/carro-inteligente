# Despliega SOLO el frontend en AWS: ECR + App Runner.
# Uso:  .\deploy\deploy-aws.ps1 -BackendUrl "https://tu-tunel.trycloudflare.com"
param(
    [Parameter(Mandatory = $true)][string]$BackendUrl,
    [string]$Region = "us-east-1",
    [string]$Repo = "carro-frontend",
    [string]$Service = "carro-frontend"
)
$ErrorActionPreference = "Continue"
Set-Location (Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path))

# 0) Credenciales validas
$id = aws sts get-caller-identity 2>&1
if ($LASTEXITCODE -ne 0) {
    Write-Host "AWS rechaza las credenciales de ~\.aws\credentials." -ForegroundColor Red
    $id | Select-Object -Last 3
    exit 1
}
$Account = aws sts get-caller-identity --query Account --output text
$Registry = "$Account.dkr.ecr.$Region.amazonaws.com"
$Image = "$Registry/${Repo}:latest"
Write-Host "Cuenta $Account, region $Region"

# 1) Repositorio ECR
$null = aws ecr describe-repositories --repository-names $Repo --region $Region 2>&1
if ($LASTEXITCODE -ne 0) {
    Write-Host "Creando repositorio ECR $Repo..."
    $null = aws ecr create-repository --repository-name $Repo --region $Region --image-scanning-configuration scanOnPush=true 2>&1
}

# 2) Imagen
Write-Host "Construyendo imagen..."
docker build -f deploy/Dockerfile -t $Image .
if ($LASTEXITCODE -ne 0) { Write-Host "Fallo el build" -ForegroundColor Red; exit 1 }
Write-Host "Subiendo a ECR..."
aws ecr get-login-password --region $Region | docker login --username AWS --password-stdin $Registry | Out-Null
docker push $Image
if ($LASTEXITCODE -ne 0) { Write-Host "Fallo el push" -ForegroundColor Red; exit 1 }

# 3) Rol que permite a App Runner leer de ECR
$RoleName = "AppRunnerECRAccessRole"
$null = aws iam get-role --role-name $RoleName 2>&1
if ($LASTEXITCODE -ne 0) {
    Write-Host "Creando rol $RoleName..."
    $trust = @{
        Version = "2012-10-17"
        Statement = @(@{
            Effect = "Allow"
            Principal = @{ Service = "build.apprunner.amazonaws.com" }
            Action = "sts:AssumeRole"
        })
    } | ConvertTo-Json -Depth 6
    $trustFile = Join-Path $env:TEMP "apprunner-trust.json"
    [System.IO.File]::WriteAllText($trustFile, $trust, (New-Object System.Text.UTF8Encoding($false)))
    $null = aws iam create-role --role-name $RoleName --assume-role-policy-document "file://$trustFile" 2>&1
    $null = aws iam attach-role-policy --role-name $RoleName --policy-arn "arn:aws:iam::aws:policy/service-role/AWSAppRunnerServicePolicyForECRAccess" 2>&1
    Start-Sleep -Seconds 8
}
$RoleArn = aws iam get-role --role-name $RoleName --query Role.Arn --output text

# 4) Servicio App Runner (crea o actualiza)
$source = @{
    AuthenticationConfiguration = @{ AccessRoleArn = $RoleArn }
    AutoDeploymentsEnabled = $false
    ImageRepository = @{
        ImageIdentifier = $Image
        ImageRepositoryType = "ECR"
        ImageConfiguration = @{
            Port = "80"
            RuntimeEnvironmentVariables = @{ BACKEND_URL = $BackendUrl }
        }
    }
}

function Escribir-Json([string]$ruta, [string]$contenido) {
    [System.IO.File]::WriteAllText($ruta, $contenido, (New-Object System.Text.UTF8Encoding($false)))
}

$existing = aws apprunner list-services --query "ServiceSummaryList[?ServiceName=='$Service'].ServiceArn" --output text
if ([string]::IsNullOrWhiteSpace($existing)) {
    Write-Host "Creando servicio App Runner $Service..."
    $payload = @{
        ServiceName = $Service
        SourceConfiguration = $source
        InstanceConfiguration = @{ Cpu = "0.25 vCPU"; Memory = "0.5 GB" }
        HealthCheckConfiguration = @{ Protocol = "HTTP"; Path = "/health"; Interval = 10; Timeout = 5; HealthyThreshold = 1; UnhealthyThreshold = 5 }
    } | ConvertTo-Json -Depth 8
    $file = Join-Path $env:TEMP "apprunner-create.json"
    Escribir-Json $file $payload
    $arn = aws apprunner create-service --cli-input-json "file://$file" --query Service.ServiceArn --output text
} else {
    Write-Host "Actualizando servicio App Runner $Service..."
    $payload = @{ ServiceArn = $existing; SourceConfiguration = $source } | ConvertTo-Json -Depth 8
    $file = Join-Path $env:TEMP "apprunner-update.json"
    Escribir-Json $file $payload
    $arn = aws apprunner update-service --cli-input-json "file://$file" --query Service.ServiceArn --output text
}

if ([string]::IsNullOrWhiteSpace($arn) -or $arn -notmatch '^arn:') {
    Write-Host "No se pudo crear/actualizar el servicio. Revisa permisos de apprunner/iam." -ForegroundColor Red
    exit 1
}

Write-Host "Esperando a RUNNING (puede tardar unos minutos)..."
for ($i = 0; $i -lt 60; $i++) {
    Start-Sleep -Seconds 15
    $status = aws apprunner describe-service --service-arn $arn --query Service.Status --output text
    Write-Host "  estado: $status"
    if ($status -eq "RUNNING") { break }
}
$url = aws apprunner describe-service --service-arn $arn --query Service.ServiceUrl --output text
Write-Host ""
Write-Host "Frontend en AWS: https://$url" -ForegroundColor Green
