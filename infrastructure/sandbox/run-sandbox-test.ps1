# Writes build\sandbox\musicallab-test.wsb and opens it in Windows Sandbox (feature
# Containers-DisposableClientVM, enabled once by an administrator). The sandbox gets the
# installer and the test script read-only, a results folder read-write, networking (to download
# the models) and no GPU, so it tests the CPU path of a clean machine.
$ErrorActionPreference = "Stop"
$repo = Resolve-Path "$PSScriptRoot\..\.."
$bundle = Join-Path $repo "apps\desktop\src-tauri\target\release\bundle\nsis"
if (-not (Get-ChildItem "$bundle\*-setup.exe" -ErrorAction SilentlyContinue)) { throw "no installer in ${bundle}: run npm run tauri:build" }
$work = Join-Path $repo "build\sandbox"
$results = Join-Path $work "results"
New-Item -ItemType Directory -Force $results | Out-Null
Get-ChildItem $results | Remove-Item -Recurse -Force
Copy-Item "$PSScriptRoot\inside.ps1" $work -Force
$tests = Join-Path $repo "tests\integration"
$wsb = @"
<Configuration>
  <VGpu>Disable</VGpu>
  <Networking>Enable</Networking>
  <MemoryInMB>8192</MemoryInMB>
  <ClipboardRedirection>Disable</ClipboardRedirection>
  <MappedFolders>
    <MappedFolder><HostFolder>$bundle</HostFolder><SandboxFolder>C:\mlab-installer</SandboxFolder><ReadOnly>true</ReadOnly></MappedFolder>
    <MappedFolder><HostFolder>$tests</HostFolder><SandboxFolder>C:\mlab-tests</SandboxFolder><ReadOnly>true</ReadOnly></MappedFolder>
    <MappedFolder><HostFolder>$work</HostFolder><SandboxFolder>C:\mlab-work</SandboxFolder><ReadOnly>true</ReadOnly></MappedFolder>
    <MappedFolder><HostFolder>$results</HostFolder><SandboxFolder>C:\mlab-results</SandboxFolder><ReadOnly>false</ReadOnly></MappedFolder>
  </MappedFolders>
  <LogonCommand>
    <Command>powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\mlab-work\inside.ps1</Command>
  </LogonCommand>
</Configuration>
"@
$file = Join-Path $work "musicallab-test.wsb"
Set-Content -Path $file -Value $wsb -Encoding utf8
"results will appear in $results (DONE when finished)"
Start-Process $file
