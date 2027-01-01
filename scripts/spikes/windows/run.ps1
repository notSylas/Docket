$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot
New-Item -ItemType Directory -Force results | Out-Null
Start-Transcript -Path results\run.log -Force | Out-Null

function Step($what, [scriptblock]$command) {
    Write-Host "== $what"
    $global:LASTEXITCODE = 1
    & $command | Out-Host
    if ($LASTEXITCODE -ne 0) { Write-Host "FAILED: $what (exit $LASTEXITCODE)"; return $false }
    return $true
}

$python = ".\venv\Scripts\python.exe"
$ready = $true
if (-not (Test-Path $python)) { $ready = Step "create Python 3.12 environment" { py -3.12 -m venv venv } }
if ($ready) { $ready = Step "install torch (CPU)" { & $python -m pip install torch==2.14.0 torchvision==0.29.0 --index-url https://download.pytorch.org/whl/cpu } }
if ($ready) { $ready = Step "install document parsers" { & $python -m pip install docling==2.129.0 docling-parse==7.20.0 pypdfium2==5.13.0 rapidocr==3.9.2 -c constraints.txt } }
if ($ready) { $ready = Step "download parser models" { & $python sandbox_spike.py --download } }
if ($ready) { Step "sandbox spike" { & $python sandbox_spike.py } | Out-Null }

if (Get-Command cargo -ErrorAction SilentlyContinue) {
    Set-Location window
    if (Step "build window spike" { cargo build --release }) {
        Step "window spike" { cargo run --release } | Out-Null
        Step "window spike, control" { cargo run --release -- --keep-inherit } | Out-Null
    }
    Set-Location ..
} else {
    Write-Host "Rust is not installed: window spike skipped (install from https://rustup.rs)"
}

Stop-Transcript | Out-Null
Compress-Archive -Path results\* -DestinationPath spike-results.zip -Force
Write-Host "Done. Send back: $PSScriptRoot\spike-results.zip"
