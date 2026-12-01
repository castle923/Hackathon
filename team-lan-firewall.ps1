param([Parameter(Mandatory=$true)][string] $PythonPath)
$ErrorActionPreference = 'Stop'
$program = (Get-Item -LiteralPath $PythonPath).FullName
if ([IO.Path]::GetFileName($program) -ine 'python.exe') { throw 'Expected python.exe.' }
$name = 'Flowroom-LAN-Team-7410'
$scope = @('10.0.0.0/255.0.0.0', '172.16.0.0/255.240.0.0',
    '192.168.0.0/255.255.0.0', '100.64.0.0/255.192.0.0')
$rule = Get-NetFirewallRule -Name $name -PolicyStore ActiveStore -ErrorAction SilentlyContinue
if (!$rule) {
    $principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    if (!$principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        $powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        $child = Start-Process $powershell -Verb RunAs -WindowStyle Hidden -Wait -PassThru -ArgumentList @(
            '-NoProfile','-File', ('"' + $PSCommandPath + '"'), '-PythonPath', ('"' + $program + '"'))
        exit $child.ExitCode
    }
    New-NetFirewallRule -Name $name -DisplayName $name -Direction Inbound -Action Allow -Profile Any `
        -Program $program -Protocol TCP -LocalPort 7410 -LocalAddress $scope -RemoteAddress $scope | Out-Null
    $rule = Get-NetFirewallRule -Name $name -PolicyStore ActiveStore -ErrorAction Stop
}
$port = $rule | Get-NetFirewallPortFilter
$app = $rule | Get-NetFirewallApplicationFilter
$addresses = $rule | Get-NetFirewallAddressFilter
if ($rule.Enabled -ne 'True' -or $rule.Direction -ne 'Inbound' -or $rule.Action -ne 'Allow' -or
    $app.Program -ine $program -or $port.Protocol -ne 'TCP' -or $port.LocalPort -ne '7410' -or
    (Compare-Object $scope @($addresses.LocalAddress)) -or (Compare-Object $scope @($addresses.RemoteAddress))) {
    throw "Review Windows firewall rule $name before sharing."
}
