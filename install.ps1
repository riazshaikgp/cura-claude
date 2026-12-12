# Copy the plugin into Cura 5.11's user plugin folder. Close Cura first; it loads plugins at start-up.
#   powershell -ExecutionPolicy Bypass -File A:\Projects\cura-claude\install.ps1
$ErrorActionPreference = 'Stop'
if (Get-Process -Name 'UltiMaker-Cura' -ErrorAction SilentlyContinue) { throw 'Close Cura first.' }
$src = Join-Path $PSScriptRoot 'ClaudeAssistant'
$dst = Join-Path $env:APPDATA 'cura\5.11\plugins\ClaudeAssistant\ClaudeAssistant'
if (Test-Path $dst) { Remove-Item -Recurse -Force $dst }
New-Item -ItemType Directory -Force $dst | Out-Null
Copy-Item -Path (Join-Path $src '*') -Destination $dst -Recurse -Exclude '__pycache__'
"Installed to $dst"
