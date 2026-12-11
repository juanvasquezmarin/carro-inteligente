# Levanta todo el carro: Docker, hotspot movil, contenedores y ESP32.
# Uso:  powershell -ExecutionPolicy Bypass -File .\start.ps1
$ErrorActionPreference = "Continue"
Set-Location (Split-Path -Parent $MyInvocation.MyCommand.Path)

function Esperar-Docker([int]$maxSegundos = 240) {
    for ($i = 0; $i -lt [int]($maxSegundos / 5); $i++) {
        docker version --format '{{.Server.Version}}' 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { return $true }
        Start-Sleep -Seconds 5
    }
    return $false
}

function Activar-Hotspot {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    })[0]
    function Await($t, $type) {
        $m = $asTaskGeneric.MakeGenericMethod($type)
        $task = $m.Invoke($null, @($t))
        $task.Wait(-1) | Out-Null
        $task.Result
    }
    [Windows.Networking.Connectivity.NetworkInformation, Windows.Networking.Connectivity, ContentType = WindowsRuntime] | Out-Null
    [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager, Windows.Networking.NetworkOperators, ContentType = WindowsRuntime] | Out-Null
    $perfil = [Windows.Networking.Connectivity.NetworkInformation]::GetInternetConnectionProfile()
    $mgr = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager]::CreateFromConnectionProfile($perfil)
    if ($mgr.TetheringOperationalState -ne 'On') {
        Await ($mgr.StartTetheringAsync()) ([Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult]) | Out-Null
    }
    return $mgr.TetheringOperationalState
}

# 1) Docker
Write-Host "1/4 Docker..." -ForegroundColor Cyan
if (-not (Get-Process 'Docker Desktop' -ErrorAction SilentlyContinue)) {
    Start-Process "C:\Program Files\Docker\Docker\Docker Desktop.exe"
}
if (-not (Esperar-Docker)) { Write-Host "Docker no arranco. Abrelo a mano y reintenta." -ForegroundColor Red; exit 1 }

# 2) Hotspot
Write-Host "2/4 Hotspot..." -ForegroundColor Cyan
$estado = Activar-Hotspot
Write-Host "   hotspot: $estado"

# 3) Contenedores
Write-Host "3/4 Contenedores..." -ForegroundColor Cyan
docker compose up -d
for ($i = 0; $i -lt 40; $i++) {
    try {
        $r = Invoke-RestMethod 'http://127.0.0.1:8080/api/health' -TimeoutSec 3
        if ($r.estado -eq 'activo') { break }
    } catch { Start-Sleep -Seconds 3 }
}

# 4) ESP32 (reset por COM3 si esta conectado)
Write-Host "4/4 ESP32..." -ForegroundColor Cyan
if (Get-CimInstance Win32_SerialPort -ErrorAction SilentlyContinue | Where-Object { $_.DeviceID -eq 'COM3' }) {
    try {
        $p = New-Object System.IO.Ports.SerialPort 'COM3', 115200
        $p.Open(); $p.DtrEnable = $false; $p.RtsEnable = $true
        Start-Sleep -Milliseconds 150
        $p.RtsEnable = $false; Start-Sleep -Milliseconds 150; $p.Close()
        Write-Host "   reset enviado por COM3"
    } catch { Write-Host "   no se pudo resetear: $($_.Exception.Message)" }
} else {
    Write-Host "   sin COM3: pulsa EN en la placa si hace falta"
}

Write-Host ""
Write-Host "Listo: http://127.0.0.1:8080" -ForegroundColor Green
