#requires -Version 5.1
# Run on a Mailbox server. Read-only: saves the Test-EdgeSynchronization result for the dashboard.
[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$OutputPath)
$ErrorActionPreference = 'Stop'

function ConvertTo-UtcText($Value) {
    if ($null -eq $Value -or "$Value" -eq '') { return '' }
    $time = [DateTime]$Value
    if ($time -eq [DateTime]::MinValue) { return '' }
    if ($time.Kind -eq [DateTimeKind]::Local) { $time = $time.ToUniversalTime() }
    # The property name says UTC, but the value may arrive without a kind.
    return [DateTime]::SpecifyKind($time, [DateTimeKind]::Utc).ToString('o', [Globalization.CultureInfo]::InvariantCulture)
}

$report = [ordered]@{
    schemaVersion = 1; collectedAt = [DateTime]::UtcNow.ToString('o', [Globalization.CultureInfo]::InvariantCulture)
    status = 'ok'; error = ''; results = @()
}
$session = $null
try {
    $hostName = [System.Net.Dns]::GetHostEntry('').HostName
    $session = New-PSSession -ConfigurationName Microsoft.Exchange -ConnectionUri "http://$hostName/PowerShell/" -Authentication Kerberos
    $results = @(Invoke-Command -Session $session -ScriptBlock { Test-EdgeSynchronization })
    if ($results.Count -eq 0) { throw 'Test-EdgeSynchronization returned no Edge subscription.' }
    $report.results = @($results | ForEach-Object {
        $lease = [string]$_.LeaseHolder
        if ($lease -match '^CN=([^,]+)') { $lease = $Matches[1] }
        [ordered]@{
            name = [string]$_.Name; syncStatus = [string]$_.SyncStatus
            lastSynchronizedUtc = ConvertTo-UtcText $_.LastSynchronizedUtc
            leaseHolder = $lease; failureDetail = [string]$_.FailureDetail
        }
    })
} catch {
    $report.status = 'error'
    $report.error = $_.Exception.Message
    $report.results = @()
} finally {
    if ($session) { Remove-PSSession $session -ErrorAction SilentlyContinue }
}

$temp = "$OutputPath.$PID.tmp"
$backup = "$OutputPath.$PID.bak"
try {
    $json = $report | ConvertTo-Json -Depth 5 -Compress
    [System.IO.File]::WriteAllBytes($temp, [System.Text.UTF8Encoding]::new($false).GetBytes($json))
    if ([System.IO.File]::Exists($OutputPath)) {
        # Windows PowerShell 5.1 coerces $null to an empty string here.
        [System.IO.File]::Replace($temp, $OutputPath, $backup)
    } else {
        [System.IO.File]::Move($temp, $OutputPath)
    }
} finally {
    foreach ($file in @($temp, $backup)) {
        if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue }
    }
}
if ($report.status -ne 'ok') {
    Write-Output "Test-EdgeSynchronization failed: $($report.error)"
    exit 1
}
Write-Output ('Saved: ' + (($report.results | ForEach-Object { "$($_.name)=$($_.syncStatus)" }) -join ', '))
exit 0
