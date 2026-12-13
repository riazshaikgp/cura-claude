# Copy the plugin into Cura 5.11's user plugin folder. Close Cura first; it loads plugins at start-up.
#   powershell -ExecutionPolicy Bypass -File install.ps1
# Also removes the plugin's copy under its earlier name (ClaudeAssistant) so Cura doesn't load both.
$ErrorActionPreference = 'Stop'
if (Get-Process -Name 'UltiMaker-Cura' -ErrorAction SilentlyContinue) { throw 'Close Cura first.' }
$cura = Join-Path $env:APPDATA 'cura\5.11'
$src = Join-Path $PSScriptRoot 'AIPrintAssistant'
$dst = Join-Path $cura 'plugins\AIPrintAssistant\AIPrintAssistant'

$old = Join-Path $cura 'plugins\ClaudeAssistant'
if (Test-Path $old) {
    Remove-Item -Recurse -Force $old
    "Removed the old copy: $old"
}
# Cura's own list of installed packages may still name the old package; take that one entry out (backup first).
$packages = Join-Path $cura 'packages.json'
if ((Test-Path $packages) -and (Select-String -Path $packages -Pattern '"ClaudeAssistant"' -Quiet)) {
    Copy-Item $packages "$packages.before-rename.bak" -Force
    $json = Get-Content $packages -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($section in @('installed', 'to_install', 'to_remove')) {
        if ($json.$section -and $json.$section.PSObject.Properties['ClaudeAssistant']) {
            $json.$section.PSObject.Properties.Remove('ClaudeAssistant')
        }
    }
    [IO.File]::WriteAllText($packages, ($json | ConvertTo-Json -Depth 20), (New-Object Text.UTF8Encoding($false)))
    "Removed ClaudeAssistant from $packages (backup: packages.json.before-rename.bak)"
}

if (Test-Path $dst) { Remove-Item -Recurse -Force $dst }
New-Item -ItemType Directory -Force $dst | Out-Null
Copy-Item -Path (Join-Path $src '*') -Destination $dst -Recurse -Exclude '__pycache__'
"Installed to $dst"
