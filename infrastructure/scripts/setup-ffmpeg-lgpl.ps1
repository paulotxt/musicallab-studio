# Downloads the LGPL FFmpeg build that ships with the installer (Phase 07, see docs/LICENSE_AUDIT.md)
# into engines/ai-engine/vendor/ffmpeg-lgpl. Pinned: dated FFmpeg-Builds release (formerly BtbN/FFmpeg-Builds), exact file
# name, size and SHA-256. A mismatch stops the script and nothing is extracted.
#
# Usage: powershell -ExecutionPolicy Bypass -File infrastructure/scripts/setup-ffmpeg-lgpl.ps1

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$Tag = "autobuild-2026-12-09-12-43"
$Name = "ffmpeg-n8.1.4-6-gb017be31ff-win64-lgpl-shared-8.1"
$Size = 81596861
$Sha256 = "e049b54216721009e113c226bbe8f9f851fc3110d999cfe35f9dcb8099bcf15b"
$Url = "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/$Tag/$Name.zip"

$repo = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$vendor = Join-Path $repo "engines\ai-engine\vendor"
$dest = Join-Path $vendor "ffmpeg-lgpl"
$download = Join-Path $vendor "_download-ffmpeg-lgpl"

if (Test-Path (Join-Path $dest "BUILD.txt")) {
    if ((Get-Content (Join-Path $dest "BUILD.txt") -TotalCount 1) -eq $Name) {
        Write-Output "FFmpeg LGPL already in $dest"
        exit 0
    }
}

New-Item -ItemType Directory -Force $download | Out-Null
$zip = Join-Path $download "$Name.zip"
if (-not (Test-Path $zip) -or (Get-Item $zip).Length -ne $Size) {
    Invoke-WebRequest -Uri $Url -OutFile "$zip.part" -UseBasicParsing
    Move-Item -Force "$zip.part" $zip
}
if ((Get-Item $zip).Length -ne $Size) { throw "Unexpected size: $((Get-Item $zip).Length)" }
$hash = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLowerInvariant()
if ($hash -ne $Sha256) { throw "SHA-256 mismatch: $hash" }

$unpack = Join-Path $download "unpacked"
if (Test-Path $unpack) { Remove-Item -Recurse -Force $unpack }
Expand-Archive -Path $zip -DestinationPath $unpack
$bin = Join-Path $unpack "$Name\bin"
if (-not (Test-Path (Join-Path $bin "ffmpeg.exe"))) { throw "bin\ffmpeg.exe not found in the archive" }

if (Test-Path $dest) { Remove-Item -Recurse -Force $dest }
New-Item -ItemType Directory -Force $dest | Out-Null
Copy-Item (Join-Path $bin "ffmpeg.exe"), (Join-Path $bin "ffprobe.exe"), (Join-Path $bin "*.dll") $dest
# The license text travels with the binaries (LGPL: users must get the license and know the source).
Copy-Item (Join-Path $unpack "$Name\LICENSE.txt") (Join-Path $dest "LICENSE.txt")
Set-Content -Encoding utf8 (Join-Path $dest "BUILD.txt") @($Name, $Url, "sha256 $Sha256",
    "Source: https://github.com/FFmpeg-Builds/FFmpeg-Builds (build scripts) and https://ffmpeg.org (FFmpeg source)")
Remove-Item -Recurse -Force $download

& (Join-Path $dest "ffmpeg.exe") -hide_banner -version | Select-Object -First 3
Write-Output "FFmpeg LGPL copied to $dest"
