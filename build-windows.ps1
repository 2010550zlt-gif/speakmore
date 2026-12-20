param([switch]$Offline, [string]$Output, [switch]$ChecksumsOnly, [switch]$IconsOnly)
$ErrorActionPreference = 'Stop'
if ($IconsOnly) {
  python -m vdict.brand_assets
  if ($LASTEXITCODE -ne 0) { throw 'Icon generation failed' }
  exit 0
}
$release = Join-Path $PSScriptRoot 'desktop/release'
if (-not $Output) { $Output = Join-Path $release ('local-' + (Get-Date -Format 'yyyyMMdd-HHmmss')) }
if ($ChecksumsOnly) {
  if (-not (Test-Path -LiteralPath $Output -PathType Container)) { throw "Build output missing: $Output" }
} else {
if (-not $Offline) {
  python -m pip install -r requirements-build.txt
  if ($LASTEXITCODE -ne 0) { throw "Python build dependencies failed (exit $LASTEXITCODE)" }
}
if (Test-Path -LiteralPath $Output) { throw "Build output already exists: $Output" }
python -m vdict.brand_assets
if ($LASTEXITCODE -ne 0) { throw 'Icon generation failed' }
New-Item -ItemType Directory -Force -Path (Join-Path $release 'core') | Out-Null
python -m PyInstaller --noconfirm --clean --onefile --name voicedict-core `
  --distpath (Join-Path $release 'core') --workpath (Join-Path $PSScriptRoot 'build/pyinstaller') `
  --add-data "validation/pricing.json;validation" --collect-all sounddevice --collect-all soxr `
  --collect-all sherpa_onnx --collect-submodules vdict core_entry.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed (exit $LASTEXITCODE)" }
Push-Location (Join-Path $PSScriptRoot 'desktop')
try {
  if (-not $Offline) {
    npm ci
    if ($LASTEXITCODE -ne 0) { throw "npm ci failed (exit $LASTEXITCODE)" }
  }
  if (-not $Offline) {
    .\node_modules\.bin\install-electron.cmd
    if ($LASTEXITCODE -ne 0) { throw "Electron runtime download failed (exit $LASTEXITCODE)" }
  }
  npm run build
  if ($LASTEXITCODE -ne 0) { throw "UI build failed (exit $LASTEXITCODE)" }
  .\node_modules\.bin\electron-builder.cmd --config.directories.output="$Output" --config.electronDist=node_modules/electron/dist
  if ($LASTEXITCODE -ne 0) { throw "electron-builder failed (exit $LASTEXITCODE)" }
} finally { Pop-Location }
}
Get-ChildItem $Output -File -Recurse | Where-Object { $_.Name -ne 'SHA256SUMS.txt' } | ForEach-Object {
  $hashAlgorithm = [System.Security.Cryptography.SHA256]::Create()
  $hashStream = [IO.File]::OpenRead($_.FullName)
  try { $fileHash = [BitConverter]::ToString($hashAlgorithm.ComputeHash($hashStream)).Replace('-', '').ToLowerInvariant() }
  finally { $hashStream.Dispose(); $hashAlgorithm.Dispose() }
  "$fileHash  $($_.FullName.Substring($Output.Length + 1))"
} | Set-Content -Encoding ascii (Join-Path $Output 'SHA256SUMS.txt')
Write-Host "Release artifacts and SHA-256 manifest: $Output"
