# Test the AI Print Assistant plugin in every unpacked Cura 5 version, one at a time, oldest first.
# For each version: unpack it (once) with 7-Zip, put a test copy of the plugin into that version's own settings
# folder (%APPDATA%\cura\<major.minor>), start it with AI_PRINT_ASSISTANT_AUTOTEST set so the plugin runs its
# self-test and closes Cura, and collect the results. A run that takes too long has its Cura stopped by process id.
# Needs, under -Root: downloads\ (the Windows .exe installers from github.com/Ultimaker/Cura/releases) and
# tools\7zip\7z.exe (full 7-Zip, for unpacking the installers without installing them). Results, dock pictures and
# QML messages go to results\; each version's chat, plate and backups to data\<version> (never the real ones).
#   powershell -ExecutionPolicy Bypass -File tests\run_cura_versions.ps1 [-Root A:\CuraVersions] [-Only "5.0.0,5.14.1"] [-Skip "5.2.2"] [-Claude 0]
param([string]$Root = 'A:\CuraVersions', [string]$Only = "", [string]$Skip = "", [string]$Claude = "1", [int]$TimeoutMin = 7)
$ErrorActionPreference = 'Stop'
$root = $Root
$seven = "$root\tools\7zip\7z.exe"
$plugin = Join-Path $PSScriptRoot '..\AIPrintAssistant'  # the plugin as it is in this repository
New-Item -ItemType Directory -Force "$root\results" | Out-Null

$installers = Get-ChildItem "$root\downloads" -Filter '*.exe' | ForEach-Object {
    if ($_.Name -match 'Cura-(\d+\.\d+\.\d+)-win64') { [pscustomobject]@{ Version = [version]$Matches[1]; File = $_.FullName } }
} | Sort-Object Version
$onlyList = @($Only -split ',' | Where-Object { $_ }); $skipList = @($Skip -split ',' | Where-Object { $_ })
if ($onlyList.Count) { $installers = $installers | Where-Object { $onlyList -contains $_.Version.ToString() } }
if ($skipList.Count) { $installers = $installers | Where-Object { $skipList -notcontains $_.Version.ToString() } }
"$(@($installers).Count) version(s) to test"

foreach ($i in $installers) {
    $v = $i.Version.ToString(); $mm = "$($i.Version.Major).$($i.Version.Minor)"
    $dir = "$root\$v"
    if (-not (Test-Path "$dir\*Cura.exe")) {
        "[$v] unpacking"
        & $seven x -y "-o$dir" $i.File | Out-Null
    }
    $exe = Get-ChildItem $dir -Filter '*Cura.exe' | Where-Object { $_.Name -notmatch 'uninst' } | Select-Object -First 1
    if (-not $exe) { "[$v] no Cura program in $dir"; continue }

    $cfg = "$env:APPDATA\cura\$mm"
    $dst = "$cfg\plugins\AIPrintAssistant\AIPrintAssistant"
    if (Test-Path $dst) { Remove-Item -Recurse -Force $dst }
    New-Item -ItemType Directory -Force $dst | Out-Null
    Copy-Item -Path "$plugin\*" -Destination $dst -Recurse -Exclude '__pycache__'

    $out = "$root\results\$v.json"
    if (Test-Path $out) { Remove-Item $out }
    $env:AI_PRINT_ASSISTANT_AUTOTEST = $out
    $env:AI_PRINT_ASSISTANT_DATA_DIR = "$root\data\$v"  # its own chat, plate and backups, not the real ones
    $env:AI_PRINT_ASSISTANT_AUTOTEST_CLAUDE = $Claude
    $log = "$cfg\cura.log"
    $logStart = if (Test-Path $log) { @(Get-Content $log).Count } else { 0 }
    "[$v] running $($exe.Name)"
    $p = Start-Process -FilePath $exe.FullName -WorkingDirectory $dir -PassThru
    if (-not $p.WaitForExit($TimeoutMin * 60000)) {
        "[$v] timed out after $TimeoutMin min: stopping process $($p.Id)"
        Stop-Process -Id $p.Id -Force
        Start-Sleep -Seconds 3
    }
    Remove-Item Env:\AI_PRINT_ASSISTANT_AUTOTEST, Env:\AI_PRINT_ASSISTANT_AUTOTEST_CLAUDE, Env:\AI_PRINT_ASSISTANT_DATA_DIR
    # QML messages about the dock in this run's part of the log (errors and warnings from AssistantPanel/Button.qml)
    $qml = @()
    if (Test-Path $log) {
        $lines = @(Get-Content $log)
        if ($lines.Count -lt $logStart) { $logStart = 0 }  # Cura started a new log file
        $qml = @($lines | Select-Object -Skip $logStart | Where-Object { $_ -match 'Assistant(Panel|Button)\.qml' })
    }
    Set-Content "$root\results\$v.qml.txt" -Value $qml -Encoding utf8  # -Value: an empty run empties the file too
    if (Test-Path $out) {
        $r = Get-Content $out -Raw | ConvertFrom-Json
        $summary = $r.lines | Where-Object { $_ -like 'Self-test finished*' } | Select-Object -Last 1
        $d = $r.dock
        "[$v] $summary | dock: panel $($d.panel_created) visible $($d.panel_visible) size $($d.panel_size -join 'x') button $($d.button_created) | QML messages: $($qml.Count)"
    } else {
        "[$v] no results: see $root\results\$v.log"
        if (Test-Path $log) { Get-Content $log -Tail 120 | Set-Content "$root\results\$v.log" -Encoding utf8 }
    }
}
