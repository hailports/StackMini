# Opens hailports. The first run sets up its own Python in one folder.
# Every download is checked. No administrator rights are needed.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
# Opened from the newer PowerShell 7, this one would load that version's modules and fail to unzip.
$modules = [Environment]::GetEnvironmentVariable('PSModulePath', 'Machine')
if ($modules) { $env:PSModulePath = $modules }
$uvVersion = '0.14.0'
$files = $PSScriptRoot
$app = if ($env:HAILPORTS_APP_DIR) { $env:HAILPORTS_APP_DIR } else { Join-Path $env:LOCALAPPDATA 'hailports\app' }

function Stop-Setup([string]$text) { Write-Host ''; Write-Host $text; exit 1 }

# The x64 process on an ARM computer reports x64 here and ARM64 in the second name.
$chip = if ($env:PROCESSOR_ARCHITEW6432) { $env:PROCESSOR_ARCHITEW6432 } else { $env:PROCESSOR_ARCHITECTURE }
switch ($chip) {
  'AMD64' { $name = 'uv-x86_64-pc-windows-msvc'; $sum = '4599e5fcab7f4eb1c1524c2ead0a95f825971b5d32015cdc22477193b4b7e27f' }
  'ARM64' { $name = 'uv-aarch64-pc-windows-msvc'; $sum = '8499027486706f43a068b484e8ff22cc2eafe84d9207da46de848832544ff404' }
  default { Stop-Setup "hailports needs 64-bit Windows. This computer reports $chip." }
}

$wheel = Get-ChildItem -LiteralPath $files -Filter 'hailports_appliance-*.whl' | Select-Object -First 1
$lock = Join-Path $files 'requirements.txt'
if (-not $wheel -or -not (Test-Path -LiteralPath $lock)) { Stop-Setup 'Some hailports files are missing. Right-click the downloaded zip and choose Extract All, then try again.' }

$stamp = (Get-FileHash -LiteralPath $wheel.FullName -Algorithm SHA256).Hash.Substring(0, 12).ToLower()
$venv = Join-Path $app "venv-$stamp"
$python = Join-Path $venv 'Scripts\python.exe'
$ready = Join-Path $venv 'ready'

if (-not (Test-Path -LiteralPath $ready)) {
  Write-Host 'Setting up hailports. This happens once and takes a minute or two.'
  New-Item -ItemType Directory -Force -Path $app | Out-Null
  $env:UV_PYTHON_INSTALL_DIR = Join-Path $app 'python'
  $env:UV_CACHE_DIR = Join-Path $app 'cache'
  $env:UV_NO_CONFIG = '1'
  $uv = Join-Path $app "uv-$uvVersion.exe"
  if (-not (Test-Path -LiteralPath $uv)) {
    $work = Join-Path $app ('get-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $work | Out-Null
    try {
      $zip = Join-Path $work 'uv.zip'
      [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
      try { Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/astral-sh/uv/releases/download/$uvVersion/$name.zip" -OutFile $zip }
      catch { Stop-Setup 'The download stopped. Check the internet connection, then open this file again.' }
      if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $sum) { Stop-Setup 'A downloaded file did not match its published fingerprint, so nothing was installed. Try again later.' }
      Expand-Archive -LiteralPath $zip -DestinationPath (Join-Path $work 'out')
      $found = Get-ChildItem -LiteralPath (Join-Path $work 'out') -Recurse -Filter 'uv.exe' | Select-Object -First 1
      Move-Item -LiteralPath $found.FullName -Destination $uv
    } finally { Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue }
  }
  if (Test-Path -LiteralPath $venv) { Remove-Item -LiteralPath $venv -Recurse -Force }
  $failed = 'Setup could not finish. Check the internet connection and free disk space, then open this file again.'
  # Windows PowerShell treats text on the error stream as a failure, so only the exit code counts here.
  $ErrorActionPreference = 'Continue'
  & $uv venv --quiet --python 3.12 --managed-python $venv
  if ($LASTEXITCODE -ne 0) { Stop-Setup $failed }
  & $uv pip install --quiet --python $python --require-hashes --only-binary ':all:' -r $lock
  if ($LASTEXITCODE -ne 0) { Stop-Setup $failed }
  & $uv pip install --quiet --python $python --no-deps --offline $wheel.FullName
  if ($LASTEXITCODE -ne 0) { Stop-Setup $failed }
  $ErrorActionPreference = 'Stop'
  Remove-Item -LiteralPath (Join-Path $app 'cache') -Recurse -Force -ErrorAction SilentlyContinue
  $keep = Join-Path $app 'files'
  # Windows can spell one folder two ways (RUNNER~1 and runneradmin), so copy first and never compare full paths.
  $fresh = Join-Path $app ('files-' + [guid]::NewGuid().ToString('N'))
  New-Item -ItemType Directory -Path $fresh | Out-Null
  Copy-Item -LiteralPath $wheel.FullName, $lock, $PSCommandPath -Destination $fresh
  if (Test-Path -LiteralPath $keep) { Remove-Item -LiteralPath $keep -Recurse -Force }
  Move-Item -LiteralPath $fresh -Destination $keep
  if (-not $env:HAILPORTS_NO_SHORTCUT) {
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath('Programs')) 'hailports.lnk'))
    $link.TargetPath = 'powershell.exe'
    $link.Arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + (Join-Path $keep 'start.ps1') + '"'
    $link.Save()
  }
  New-Item -ItemType File -Path $ready | Out-Null
}

$ErrorActionPreference = 'Continue'
& $python -m hailports open @args
if ($LASTEXITCODE -ne 0) { Stop-Setup 'hailports did not open. Restart the computer, then try again.' }
Get-ChildItem -LiteralPath $app -Directory -Filter 'venv-*' | Where-Object { $_.Name -ne "venv-$stamp" } | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
exit 0
