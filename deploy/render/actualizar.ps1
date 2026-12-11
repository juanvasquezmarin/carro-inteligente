# Reconstruye el backend de IA, lo publica en Docker Hub y avisa como redesplegarlo.
# Uso:  powershell -ExecutionPolicy Bypass -File .\deploy\render\actualizar.ps1
param(
    [string]$Usuario = "juanpablovasquez"
)

$ErrorActionPreference = "Continue"
$raiz = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $raiz
$imagen = "$Usuario/carro-ia:latest"

Write-Host "Construyendo $imagen ..." -ForegroundColor Cyan
docker build -f deploy/render/Dockerfile -t $imagen .
if ($LASTEXITCODE -ne 0) { Write-Host "Fallo el build" -ForegroundColor Red; exit 1 }

Write-Host "Publicando en Docker Hub..." -ForegroundColor Cyan
docker push $imagen
if ($LASTEXITCODE -ne 0) { Write-Host "Fallo el push (revisa 'docker login')" -ForegroundColor Red; exit 1 }

Write-Host ""
Write-Host "Imagen publicada." -ForegroundColor Green
Write-Host "En Render: servicio carro-ia -> boton Manual Deploy -> Deploy latest image."
Write-Host "Cuando termine, el carro la usara sin tocar nada mas."
