# Runs inside Windows Sandbox (LogonCommand of the .wsb written by run-sandbox-test.ps1).
# Clean Windows, no development tools: installs the MusicalLab Studio installer silently, starts
# the app and runs tests/integration/phase07_acceptance.py with the app's own embedded Python.
# Results go to C:\mlab-results (mapped read-write to the host).
$ErrorActionPreference = "Continue"
$out = "C:\mlab-results"
Start-Transcript -Path "$out\sandbox.log" -Force | Out-Null
"clean machine: $([Environment]::OSVersion.VersionString), user $env:USERNAME"
"python on PATH: $((Get-Command python.exe -ErrorAction SilentlyContinue).Source)"
"ffmpeg on PATH: $((Get-Command ffmpeg.exe -ErrorAction SilentlyContinue).Source)"
"nvidia driver: $(Test-Path "$env:SystemRoot\System32\nvcuda.dll")"

$setup = Get-ChildItem "C:\mlab-installer\*-setup.exe" | Select-Object -First 1
$t0 = Get-Date
Start-Process -FilePath $setup.FullName -ArgumentList "/S" -Wait
$dir = Join-Path $env:LOCALAPPDATA "MusicalLab Studio"
"installed $($setup.Name) in $([int]((Get-Date) - $t0).TotalSeconds) s to $dir"
$exe = Get-ChildItem $dir -Filter *.exe | Where-Object { $_.Name -notlike "uninstall*" } | Select-Object -First 1
"app: $($exe.FullName)"

foreach ($key in "HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",
                 "HKCU:\Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}") {
    "webview2 runtime ($key): $((Get-ItemProperty $key -ErrorAction SilentlyContinue).pv)"
}

# The installed app, as a user starts it. Its window is checked on a screenshot: the WebView2 in
# Windows Sandbox ignores --remote-debugging-port, so the engine checks run in --direct-engine mode.
Start-Process -FilePath $exe.FullName
Start-Sleep 45
"processes: $((Get-Process musicallab-desktop, msedgewebview2, python -ErrorAction SilentlyContinue | Group-Object Name | ForEach-Object { "$($_.Name) x$($_.Count)" }) -join ', ')"
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$screen = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
$bitmap = New-Object System.Drawing.Bitmap $screen.Width, $screen.Height
[System.Drawing.Graphics]::FromImage($bitmap).CopyFromScreen($screen.Location, [System.Drawing.Point]::Empty, $screen.Size)
$bitmap.Save("$out\app-window.png", [System.Drawing.Imaging.ImageFormat]::Png)
"screenshot: $out\app-window.png ($($screen.Width)x$($screen.Height))"

& "$dir\engine\python\python.exe" -I "C:\mlab-tests\phase07_acceptance.py" --direct-engine --install-dir $dir --expect-device cpu "$out\p07" *> "$out\acceptance.txt"
"acceptance exit $LASTEXITCODE"
Get-Content "$out\acceptance.txt" -Tail 30
Get-ChildItem "$env:LOCALAPPDATA\com.musicallab.studio\logs" -ErrorAction SilentlyContinue |
    Copy-Item -Destination $out -ErrorAction SilentlyContinue
Stop-Transcript | Out-Null
New-Item -ItemType File -Path "$out\DONE" -Force | Out-Null
