#requires -Version 5.1
# Run on a Mailbox server. Read-only: saves Test-EdgeSynchronization and Mail health results for the dashboard.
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

function ConvertTo-LocalTimeUtcText($Value) {
    # Certificate and backup times are local when they arrive without a kind.
    if ($Value -is [DateTime] -and $Value.Kind -eq [DateTimeKind]::Unspecified) {
        $Value = [DateTime]::SpecifyKind($Value, [DateTimeKind]::Local)
    }
    return ConvertTo-UtcText $Value
}

function Invoke-Exchange([scriptblock]$Command) {
    # The Exchange endpoint runs in no-language mode: pass literal commands only, without variables.
    if (-not $session) { throw "Exchange session unavailable: $sessionError" }
    Invoke-Command -Session $session -ScriptBlock $Command
}

function Get-HealthSection([scriptblock]$Read) {
    # One failed check must not hide the others or look like an empty, healthy result.
    try {
        return [ordered]@{ status = 'ok'; error = ''; items = @(& $Read) }
    } catch {
        return [ordered]@{ status = 'error'; error = $_.Exception.Message; items = @() }
    }
}

$report = [ordered]@{
    schemaVersion = 1; collectedAt = [DateTime]::UtcNow.ToString('o', [Globalization.CultureInfo]::InvariantCulture)
    status = 'ok'; error = ''; results = @(); health = $null
}
$session = $null
$sessionError = ''
try {
    $hostName = [System.Net.Dns]::GetHostEntry('').HostName
    $session = New-PSSession -ConfigurationName Microsoft.Exchange -ConnectionUri "http://$hostName/PowerShell/" -Authentication Kerberos
} catch {
    $sessionError = $_.Exception.Message
}
try {
    $results = @(Invoke-Exchange { Test-EdgeSynchronization })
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
}
try {
    $report.health = [ordered]@{
        certificates = Get-HealthSection {
            Invoke-Exchange { Get-ExchangeCertificate } | ForEach-Object {
                [ordered]@{
                    subject = [string]$_.Subject; friendlyName = [string]$_.FriendlyName
                    services = [string]$_.Services; notAfter = ConvertTo-LocalTimeUtcText $_.NotAfter
                }
            }
        }
        databases = Get-HealthSection {
            Invoke-Exchange { Get-MailboxDatabase -Status } | ForEach-Object {
                [ordered]@{
                    name = [string]$_.Name; server = [string]$_.Server; mounted = ($_.Mounted -eq $true)
                    recovery = ($_.Recovery -eq $true); size = [string]$_.DatabaseSize
                    lastFullBackup = ConvertTo-LocalTimeUtcText $_.LastFullBackup
                    lastIncrementalBackup = ConvertTo-LocalTimeUtcText $_.LastIncrementalBackup
                }
            }
        }
        disks = Get-HealthSection {
            Get-CimInstance -ClassName Win32_LogicalDisk -Filter 'DriveType=3' | Where-Object { $_.Size -gt 0 } | ForEach-Object {
                [ordered]@{ name = [string]$_.DeviceID; label = [string]$_.VolumeName; freeBytes = [long]$_.FreeSpace; sizeBytes = [long]$_.Size }
            }
        }
        services = Get-HealthSection {
            Invoke-Exchange { Test-ServiceHealth } | ForEach-Object {
                [ordered]@{
                    role = [string]$_.Role; running = ($_.RequiredServicesRunning -eq $true)
                    notRunning = @($_.ServicesNotRunning | Where-Object { $_ } | ForEach-Object { [string]$_ })
                }
            }
        }
        queues = Get-HealthSection {
            Invoke-Exchange { Get-Queue -ResultSize 500 } | ForEach-Object {
                [ordered]@{
                    identity = [string]$_.Identity; status = [string]$_.Status; deliveryType = [string]$_.DeliveryType
                    nextHopDomain = [string]$_.NextHopDomain; messageCount = [int]$_.MessageCount; lastError = [string]$_.LastError
                }
            }
        }
    }
} finally {
    if ($session) { Remove-PSSession $session -ErrorAction SilentlyContinue }
}

$temp = "$OutputPath.$PID.tmp"
$backup = "$OutputPath.$PID.bak"
try {
    $json = $report | ConvertTo-Json -Depth 6 -Compress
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
foreach ($name in $report.health.Keys) {
    if ($report.health[$name].status -ne 'ok') { Write-Output "Health check '$name' failed: $($report.health[$name].error)" }
}
if ($report.status -ne 'ok') {
    Write-Output "Test-EdgeSynchronization failed: $($report.error)"
    exit 1
}
Write-Output ('Saved: ' + (($report.results | ForEach-Object { "$($_.name)=$($_.syncStatus)" }) -join ', '))
exit 0
