#Requires -RunAsAdministrator
param(
    [ValidateRange(1,65535)][int] $LocalHttpsPort = 443,
    [string] $CaddyPath = (Join-Path $env:LOCALAPPDATA 'Flowroom\bin\caddy.exe')
)
$ErrorActionPreference = 'Stop'
if ($LocalHttpsPort -in 80,8787) { throw 'Choose a separate local HTTPS port.' }
$program = (Get-Item -LiteralPath $CaddyPath).FullName
if ([IO.Path]::GetFileName($program) -ine 'caddy.exe') { throw 'Expected caddy.exe.' }
$ports = @('80', [string]$LocalHttpsPort) | Sort-Object
$name = "Flowroom-Caddy-IP-In-80-$LocalHttpsPort"
$existing = Get-NetFirewallRule -Name $name -ErrorAction SilentlyContinue
if ($existing) {
    $filter = $existing | Get-NetFirewallPortFilter
    $app = $existing | Get-NetFirewallApplicationFilter
    if ($existing.Direction -ne 'Inbound' -or $existing.Action -ne 'Allow' -or
        $existing.Enabled -ne 'True' -or $filter.Protocol -ne 'TCP' -or
        $app.Program -ine $program -or (Compare-Object $ports @($filter.LocalPort | Sort-Object))) {
        throw "Existing rule $name differs. Check its settings in Windows Firewall."
    }
} else {
    New-NetFirewallRule -Name $name -DisplayName $name -Direction Inbound -Action Allow `
        -Profile Any -Program $program -Protocol TCP -LocalPort $ports | Out-Null
}
Get-NetFirewallRule -Name $name -PolicyStore ActiveStore -ErrorAction Stop | Select-Object Name,Enabled,Action
