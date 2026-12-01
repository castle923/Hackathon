# Flowroom member setup: download the kit, install what is missing, pair Gemini Planner, open Antigravity.
# Usage (PowerShell):
#   iwr https://raw.githubusercontent.com/castle923/Hackathon/main/setup.ps1 -OutFile $env:TEMP\flowroom-setup.ps1
#   powershell -ExecutionPolicy Bypass -File $env:TEMP\flowroom-setup.ps1 -Room <room URL>
param(
    [Parameter(Mandatory = $true)][string]$Room,
    [string]$KitDir = (Join-Path $env:USERPROFILE 'Flowroom\kit')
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
& $launcher.FullName --room $Room --yes
exit $LASTEXITCODE
