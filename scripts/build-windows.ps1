[CmdletBinding()]
param(
    [switch]$SkipSync,
    [switch]$SkipTests,
    [switch]$SkipInstaller
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
function Check-Exit([string]$Step) {
    if ($LASTEXITCODE -ne 0) { throw "$Step failed (exit $LASTEXITCODE)" }
}
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw 'uv not found. Install uv first.' }
if (-not $SkipSync) {
    uv sync --all-groups --python 3.12
    Check-Exit 'uv sync'
}
if (-not $SkipTests) {
    uv run --no-sync pytest -q
    Check-Exit 'pytest'
    uv run --no-sync python scripts/make_demo.py --output demo.parquet
    Check-Exit 'demo creation'
    uv run --no-sync python -m parquet_studio --smoke-test demo.parquet
    Check-Exit 'QML smoke test'
}
uv run --no-sync pyinstaller --noconfirm --clean --distpath dist --workpath build packaging/parquet_studio.spec
Check-Exit 'PyInstaller'
$exe = Join-Path $root 'dist\ParquetStudio\ParquetStudio.exe'
if (-not (Test-Path $exe)) { throw 'PyInstaller did not create ParquetStudio.exe' }
# Windowed executable: use Start-Process to wait for the real exit status.
$smokeArgs = @('--smoke-test')
$demo = Join-Path $root 'demo.parquet'
if (Test-Path $demo) { $smokeArgs += ('"' + $demo + '"') }
$proc = Start-Process -FilePath $exe -ArgumentList $smokeArgs -Wait -PassThru
if ($proc.ExitCode -ne 0) { throw "Frozen QML smoke test failed: $($proc.ExitCode)" }
if ($SkipInstaller) { exit 0 }
$version = uv run --no-sync python -c "import tomllib; print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])"
Check-Exit 'version lookup'
$version = $version.Trim()
$iscc = Get-Command ISCC.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1
if (-not $iscc) {
    $candidates = @(
        (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'),
        (Join-Path $env:ProgramFiles 'Inno Setup 6\ISCC.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe')
    )
    $iscc = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $iscc) { throw 'ISCC.exe not found. Install Inno Setup 6 (winget install JRSoftware.InnoSetup).' }
$dist = Join-Path $root 'dist\ParquetStudio'
$out = Join-Path $root 'installer'
New-Item -ItemType Directory -Force $out | Out-Null
& $iscc "/DMyAppVersion=$version" "/DDistDir=$dist" "/DOutputDirPath=$out" (Join-Path $root 'packaging\windows\ParquetStudio.iss')
Check-Exit 'Inno Setup'
Write-Host "Installer: $out\ParquetStudio-$version-windows-x64-setup.exe"
