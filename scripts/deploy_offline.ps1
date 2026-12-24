<#
.SYNOPSIS
    Trien khai goi phan mem 100% Offline tren may chu dich (PostgreSQL + Redis + Backend).
#>
param(
    [string]$BundleDir = ".",
    [switch]$SkipChecksum
)

$ErrorActionPreference = "Stop"

$ResolvedBundle = (Resolve-Path $BundleDir).Path
$ManifestPath = Join-Path $ResolvedBundle "manifest.json"

if (-not $SkipChecksum -and (Test-Path $ManifestPath)) {
    Write-Host "[1/4] Xac minh toan ven SHA-256 theo manifest.json..."
    $Manifest = Get-Content -Path $ManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($Entry in $Manifest.files) {
        $TargetFile = Join-Path $ResolvedBundle ($Entry.path -replace "/", "\")
        if (-not (Test-Path $TargetFile)) {
            throw "Thieu tep trong goi trien khai: $($Entry.path)"
        }
        $ActualHash = (Get-FileHash -Path $TargetFile -Algorithm SHA256).Hash.ToLower()
        if ($ActualHash -ne $Entry.sha256) {
            throw "Sai lech SHA-256 tai tep: $($Entry.path)"
        }
    }
    Write-Host "Xac minh SHA-256 dat 100% ($($Manifest.file_count) tep)."
} else {
    Write-Host "[1/4] Bo qua kiem tra SHA-256."
}

$LoadedDockerImages = $false
$ImagesDir = Join-Path $ResolvedBundle "docker_images"
if (Test-Path $ImagesDir) {
    $TarFiles = Get-ChildItem -Path $ImagesDir -Filter "*.tar" -File
    if ($TarFiles.Count -gt 0) {
        Write-Host "[2/4] Nap Docker images tu tep .tar noi bo..."
        foreach ($Tar in $TarFiles) {
            docker load -i $Tar.FullName
            if ($LASTEXITCODE -ne 0) {
                throw "Khong nap duoc Docker image: $($Tar.Name)"
            }
        }
        $LoadedDockerImages = $true
    }
} else {
    Write-Host "[2/4] Khong co thu muc docker_images; dung image san co hoac build noi bo."
}

Push-Location $ResolvedBundle
try {
    if (-not (Test-Path ".env") -and (Test-Path ".env.example")) {
        Copy-Item -Path ".env.example" -Destination ".env" -Force
        Write-Host "[3/4] Da khoi tao tep .env tu .env.example."
    } else {
        Write-Host "[3/4] Giu nguyen cau hinh .env hien co."
    }

    Write-Host "[4/4] Khoi dong ngan xep Docker Compose (PostgreSQL + Redis + Backend)..."
    if ($LoadedDockerImages) {
        docker compose up -d --no-build
    } else {
        if (Test-Path (Join-Path $ResolvedBundle "offline_wheels_linux")) {
            $env:WHEELHOUSE_DIR = "offline_wheels_linux"
        }
        docker compose up -d
    }
    if ($LASTEXITCODE -ne 0) {
        throw "Khoi dong docker compose that bai."
    }

    $MaxRetries = 15
    $Healthy = $false
    for ($Attempt = 1; $Attempt -le $MaxRetries; $Attempt++) {
        try {
            $Health = Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/v1/health" -TimeoutSec 3
            if ($Health.status -eq "ok") {
                $Healthy = $true
                break
            }
        } catch {
            Start-Sleep -Seconds 2
        }
    }

    if (-not $Healthy) {
        throw "Backend khong phan hoi /api/v1/health sau $MaxRetries lan thu."
    }

    $Storage = Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/v1/system/storage-health" -TimeoutSec 5
    $Advisor = Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/v1/advisor/status" -TimeoutSec 5
    Write-Host "He thong da san sang tai http://127.0.0.1:8000"
    Write-Host "Storage Health: DB=$($Storage.database_connected), Redis=$($Storage.redis_connected)"
    Write-Host "AI Advisor: mode=$($Advisor.active_mode), docs=$($Advisor.knowledge_documents), chunks=$($Advisor.knowledge_chunks)"
} finally {
    Pop-Location
}
