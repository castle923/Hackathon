# Flowroom member setup: download the kit, install what is missing, pair Gemini Planner, open Antigravity.
# Usage (PowerShell):
#   iwr https://raw.githubusercontent.com/castle923/Hackathon/main/setup.ps1 -OutFile $env:TEMP\flowroom-setup.ps1
#   powershell -ExecutionPolicy Bypass -File $env:TEMP\flowroom-setup.ps1 -Room <room URL>
#   Add -Wait to run the launcher in this console instead of a new window.
param(
    [Parameter(Mandatory = $true)][string]$Room,
    [string]$KitDir = (Join-Path $env:USERPROFILE 'Flowroom\kit'),
    [switch]$Wait
)
$ErrorActionPreference = 'Stop'
$zipUrl = 'https://raw.githubusercontent.com/castle923/Hackathon/main/downloads/team-antigravity.zip'
$zip = Join-Path $env:TEMP 'flowroom-team-antigravity.zip'

Write-Host "Downloading kit: $zipUrl"
Invoke-WebRequest -UseBasicParsing -Uri $zipUrl -OutFile $zip
New-Item -ItemType Directory -Force -Path $KitDir | Out-Null
Expand-Archive -LiteralPath $zip -DestinationPath $KitDir -Force
Remove-Item -LiteralPath $zip -Force

$launcher = Get-ChildItem -LiteralPath (Join-Path $KitDir 'Flowroom') -Filter 'Antigravity-*.cmd' | Select-Object -First 1
if (-not $launcher) { throw "Launcher not found in $KitDir\Flowroom" }
Write-Host "Kit: $($launcher.DirectoryName)"
Write-Host 'A browser window opens: sign in to your seat and press the Gemini Planner approval button.'
Write-Host 'Then sign in to Antigravity (agy) with your own Google account.'
if ($Wait) {
    & $launcher.FullName --room $Room --yes
    exit $LASTEXITCODE
}
# The launcher waits up to 10 minutes for browser approval and then opens agy interactively.
# Running it in its own window lets an LLM's shell return instead of timing out and killing the pairing.
Start-Process -FilePath $launcher.FullName -ArgumentList @('--room', $Room, '--yes') -WorkingDirectory $launcher.DirectoryName
Write-Host 'The launcher is running in a new window. Finish the approval and sign-in there.'
exit 0
