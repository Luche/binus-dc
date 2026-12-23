# Installs binus-dc (plus uv and Python if missing), then runs the first-time setup.
#   irm https://raw.githubusercontent.com/Luche/binus-dc/main/install.ps1 -OutFile $env:TEMP\binus-dc-install.ps1
#   powershell -ExecutionPolicy Bypass -File $env:TEMP\binus-dc-install.ps1
# Without questions: add --email you@binus.ac.id --department "Data Science" --period "2026, Even Semester"
# Never `irm ... | iex` (here or in the command above): Windows Defender blocks that as Commando.B!ml.
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"  # the progress bar makes downloads very slow in Windows PowerShell

$source = "https://github.com/Luche/binus-dc/archive/refs/heads/main.zip"
$localBin = Join-Path $env:USERPROFILE ".local\bin"

function Assert-Ok($what) {
    if ($LASTEXITCODE -ne 0) { Write-Host "$what failed (exit code $LASTEXITCODE)."; exit 1 }
}

function Update-Path {
    $env:Path = @($env:Path, [Environment]::GetEnvironmentVariable("Path", "User"),
        [Environment]::GetEnvironmentVariable("Path", "Machine"), $localBin,
        (Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Links")) -join ";"
}

Update-Path
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "Installing uv (installs Python tools; https://docs.astral.sh/uv)..."
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        winget install --id astral-sh.uv -e --source winget --accept-source-agreements --accept-package-agreements
        Update-Path
    }
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        Write-Host "winget is not available or failed; downloading uv from GitHub..."
        $arch = if ($env:PROCESSOR_ARCHITECTURE -eq "ARM64") { "aarch64" } else { "x86_64" }
        $zip = Join-Path $env:TEMP "binus-dc-uv.zip"
        Invoke-WebRequest -UseBasicParsing "https://github.com/astral-sh/uv/releases/latest/download/uv-$arch-pc-windows-msvc.zip" -OutFile $zip
        New-Item -ItemType Directory -Force $localBin | Out-Null
        Expand-Archive -Force $zip $localBin
        Remove-Item $zip
    }
}

uv tool install --force --python 3.13 $source
Assert-Ok "Installing binus-dc"
uv tool update-shell
$app = Join-Path (uv tool dir --bin) "binus-dc.exe"
& $app setup @args
Assert-Ok "Setup"

Write-Host ""
Write-Host "Installed: $app"
Write-Host "Open a new PowerShell window, then run: binus-dc --dry-run"
