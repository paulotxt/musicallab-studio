# Copies a local FFmpeg build into engines/ai-engine/vendor/ffmpeg for DEVELOPMENT only.
# The build found on this machine is GPL (static_ffmpeg); it must NOT be shipped with the
# installer. Phase 07 replaces it with an LGPL build (see docs/LICENSE_AUDIT.md).
#
# Usage: powershell -ExecutionPolicy Bypass -File infrastructure/scripts/setup-ffmpeg-dev.ps1 [-Source <dir>]
param(
    [string]$Source = ""
)

$ErrorActionPreference = "Stop"
$repo = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$dest = Join-Path $repo "engines\ai-engine\vendor\ffmpeg"

if (-not $Source) {
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\Lib\site-packages\static_ffmpeg\bin\win32")
    )
    $onPath = Get-Command ffmpeg.exe -ErrorAction SilentlyContinue
    if ($onPath) { $candidates += (Split-Path $onPath.Source) }
    $Source = $candidates | Where-Object {
        (Test-Path (Join-Path $_ "ffmpeg.exe")) -and (Test-Path (Join-Path $_ "ffprobe.exe"))
    } | Select-Object -First 1
}

if (-not $Source) {
    Write-Error "No FFmpeg found. Pass -Source <folder containing ffmpeg.exe and ffprobe.exe>."
}

New-Item -ItemType Directory -Force $dest | Out-Null
foreach ($exe in "ffmpeg.exe", "ffprobe.exe") {
    Copy-Item (Join-Path $Source $exe) (Join-Path $dest $exe) -Force
}
& (Join-Path $dest "ffmpeg.exe") -hide_banner -version | Select-Object -First 1
Write-Output "FFmpeg (dev) copied to $dest"
