<#
.SYNOPSIS
    Đóng gói toàn bộ phần mềm, mô hình nội bộ, kho SOP và tài nguyên triển khai 100% Offline.
.DESCRIPTION
    Tạo gói triển khai sạch (air-gapped bundle) kèm kiểm tra tính sẵn sàng offline và tệp manifest.json
    chứa mã băm SHA-256 cho toàn bộ tệp trong gói.
#>
param(
    [string]$OutputDir = "dist\ailog_offline_bundle",
    [switch]$IncludeWheels,
    [switch]$IncludeLlm,
    [switch]$IncludeDockerImages
)

$ErrorActionPreference = "Stop"

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$TargetDir = if ([System.IO.Path]::IsPathRooted($OutputDir)) {
    $OutputDir
} else {
    Join-Path $ProjectRoot $OutputDir
}

Write-Host "[1/5] Kiem tra dieu kien van hanh 100% Offline..."
$RequiredModels = @(
    "models\anomaly_iforest.joblib",
    "models\error_classifier_lgbm.joblib"
)
foreach ($RelPath in $RequiredModels) {
    $FullPath = Join-Path $ProjectRoot $RelPath
    if (-not (Test-Path $FullPath)) {
        throw "Thieu trong so mo hinh noi bo: $RelPath. Hay chay backend/scripts/train_ml_models.py truoc."
    }
}

$SopFiles = Get-ChildItem -Path (Join-Path $ProjectRoot "knowledge_base\runbooks") -Filter "SOP-*.md" -File
if ($SopFiles.Count -lt 5) {
    throw "Kho quy trinh SOP chua du 5 tai lieu (tim thay $($SopFiles.Count))."
}

$FrontendFiles = Get-ChildItem -Path (Join-Path $ProjectRoot "frontend") -Recurse -File
foreach ($F in $FrontendFiles) {
    $Hits = Select-String -Path $F.FullName -Pattern "http://|https://|innerHTML"
    if ($Hits) {
        throw "Phat hien tham chieu khong hop le trong frontend: $($F.FullName)"
    }
}

Write-Host "[2/5] Tao thu muc goi dong goi tai: $TargetDir"
if (Test-Path $TargetDir) {
    Remove-Item -Path $TargetDir -Recurse -Force
}
New-Item -Path $TargetDir -ItemType Directory -Force | Out-Null

$DirsToCopy = @(
    "backend",
    "config",
    "frontend",
    "knowledge_base",
    "models",
    "simulator"
)

foreach ($Dir in $DirsToCopy) {
    $Src = Join-Path $ProjectRoot $Dir
    $Dst = Join-Path $TargetDir $Dir
    New-Item -Path $Dst -ItemType Directory -Force | Out-Null

    $SourceItems = Get-ChildItem -Path $Src -Recurse -File | Where-Object {
        $Full = $_.FullName
        ($Full -notmatch "\\__pycache__\\") -and
        ($Full -notmatch "\\\.pytest_cache\\") -and
        ($Full -notmatch "\\\.ruff_cache\\") -and
        ($_.Extension -ne ".pyc") -and
        ($_.Extension -ne ".pyo")
    }
    foreach ($Item in $SourceItems) {
        $Rel = $Item.FullName.Substring($Src.Length).TrimStart("\")
        $DestFile = Join-Path $Dst $Rel
        $DestParent = Split-Path -Path $DestFile -Parent
        if (-not (Test-Path $DestParent)) {
            New-Item -Path $DestParent -ItemType Directory -Force | Out-Null
        }
        Copy-Item -Path $Item.FullName -Destination $DestFile -Force
    }
}

$RootFiles = @(
    "Dockerfile",
    "docker-compose.yml",
    ".dockerignore",
    ".env.example",
    "pyproject.toml",
    "README.md"
)
foreach ($File in $RootFiles) {
    $SrcFile = Join-Path $ProjectRoot $File
    if (Test-Path $SrcFile) {
        Copy-Item -Path $SrcFile -Destination (Join-Path $TargetDir $File) -Force
    }
}

$ScriptsDst = Join-Path $TargetDir "scripts"
New-Item -Path $ScriptsDst -ItemType Directory -Force | Out-Null
Copy-Item -Path (Join-Path $ProjectRoot "scripts\deploy_offline.ps1") `
    -Destination (Join-Path $ScriptsDst "deploy_offline.ps1") -Force

$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    $PythonExe = "python"
}

if ($IncludeWheels) {
    Write-Host "[3/5] Tai bo wheel Python phuc vu cai dat khong can Internet..."
    $WheelsDir = Join-Path $TargetDir "offline_wheels"
    New-Item -Path $WheelsDir -ItemType Directory -Force | Out-Null
    & $PythonExe -m pip download -r (Join-Path $ProjectRoot "backend\requirements.txt") -d $WheelsDir
    if ($LASTEXITCODE -ne 0) {
        throw "Loi khi tai Python wheels."
    }
    if ($IncludeLlm) {
        & $PythonExe -m pip download -r (Join-Path $ProjectRoot "backend\requirements-llm.txt") -d $WheelsDir
        if ($LASTEXITCODE -ne 0) {
            throw "Loi khi tai LLM wheel."
        }
    }
} else {
    Write-Host "[3/5] Bo qua tai Python wheels (khong truyen -IncludeWheels)."
}

if ($IncludeDockerImages) {
    Write-Host "[4/5] Build va xuat Docker images (.tar) cho moi truong air-gapped..."
    $ImagesDir = Join-Path $TargetDir "docker_images"
    New-Item -Path $ImagesDir -ItemType Directory -Force | Out-Null

    Push-Location $TargetDir
    try {
        $InstallLlmArg = if ($IncludeLlm) { "true" } else { "false" }
        if ($IncludeWheels) {
            $LinuxWheelsDir = Join-Path $TargetDir "offline_wheels_linux"
            New-Item -Path $LinuxWheelsDir -ItemType Directory -Force | Out-Null
            Write-Host "Tai bo wheel Linux (python:3.11-slim) phuc vu build Docker offline..."
            docker run --rm -v "${TargetDir}:/bundle" python:3.11-slim `
                pip download -r /bundle/backend/requirements.txt -d /bundle/offline_wheels_linux
            if ($LASTEXITCODE -ne 0) {
                throw "Loi khi tai Python wheels cho Linux container."
            }
            if ($IncludeLlm) {
                docker run --rm -v "${TargetDir}:/bundle" python:3.11-slim `
                    pip download -r /bundle/backend/requirements-llm.txt -d /bundle/offline_wheels_linux
                if ($LASTEXITCODE -ne 0) {
                    throw "Loi khi tai LLM wheel cho Linux container."
                }
            }
            docker build --build-arg WHEELHOUSE_DIR=offline_wheels_linux --build-arg INSTALL_LLM=$InstallLlmArg -t ailog-incident-backend:1.0.0 .
        } else {
            docker build --build-arg INSTALL_LLM=$InstallLlmArg -t ailog-incident-backend:1.0.0 .
        }
        if ($LASTEXITCODE -ne 0) { throw "Docker build that bai." }

        docker pull postgres:16-alpine
        if ($LASTEXITCODE -ne 0) { throw "Khong pull duoc postgres:16-alpine." }
        docker pull redis:7-alpine
        if ($LASTEXITCODE -ne 0) { throw "Khong pull duoc redis:7-alpine." }

        docker save -o (Join-Path $ImagesDir "ailog_stack_images.tar") `
            ailog-incident-backend:1.0.0 postgres:16-alpine redis:7-alpine
        if ($LASTEXITCODE -ne 0) { throw "Docker save that bai." }
    } finally {
        Pop-Location
    }
} else {
    Write-Host "[4/5] Bo qua xuat Docker images (khong truyen -IncludeDockerImages)."
}

Write-Host "[5/5] Tao tep kiem tra toan ven SHA-256 (manifest.json)..."
$ManifestEntries = @()
$BundleFiles = Get-ChildItem -Path $TargetDir -Recurse -File | Sort-Object FullName
foreach ($Item in $BundleFiles) {
    $Hash = (Get-FileHash -Path $Item.FullName -Algorithm SHA256).Hash.ToLower()
    $RelPath = $Item.FullName.Substring($TargetDir.Length).TrimStart("\") -replace "\\", "/"
    $ManifestEntries += [ordered]@{
        path = $RelPath
        size_bytes = $Item.Length
        sha256 = $Hash
    }
}

$ManifestObj = [ordered]@{
    generated_at = (Get-Date).ToString("o")
    file_count = $ManifestEntries.Count
    includes_wheels = [bool]$IncludeWheels
    includes_llm_wheel = [bool]($IncludeWheels -and $IncludeLlm)
    includes_docker_images = [bool]$IncludeDockerImages
    files = $ManifestEntries
}
$ManifestPath = Join-Path $TargetDir "manifest.json"
$ManifestObj | ConvertTo-Json -Depth 4 | Set-Content -Path $ManifestPath -Encoding UTF8

Write-Host "Hoan tat dong goi Offline ($($ManifestEntries.Count) tep) tai: $TargetDir"
