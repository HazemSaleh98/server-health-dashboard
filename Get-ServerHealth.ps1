<#
.SYNOPSIS
    Collect a server health snapshot as JSON for the Server Health Dashboard.

.DESCRIPTION
    Reads CPU, memory, fixed disks, selected services, uptime and optional HTTP
    checks from the local Windows server and writes one status.json file.
    The dashboard loads that file as-is; collect-health.py writes the same
    schema on Linux.

    Nothing is installed and nothing is sent anywhere: the script only reads
    performance data and writes one file.

.PARAMETER OutFile
    Where to write the snapshot. Default: status.json in the current folder.

.PARAMETER Services
    Service names to report. Missing services are listed as not installed
    instead of failing the collection.

.PARAMETER Checks
    Optional URLs to test, for example https://intranet.contoso.local/health

.PARAMETER Samples
    How many history samples to take for the chart. Default 1.

.PARAMETER IntervalSeconds
    Seconds between samples. Default 4.

.EXAMPLE
    .\Get-ServerHealth.ps1 -OutFile C:\inetpub\health\status.json

.EXAMPLE
    .\Get-ServerHealth.ps1 -Services W3SVC,DNS,LanmanServer -Checks https://intranet.contoso.local/health -Samples 30
#>
[CmdletBinding()]
param(
    [string]$OutFile = 'status.json',
    [string[]]$Services = @('W3SVC', 'DNS', 'LanmanServer', 'WinRM'),
    [string[]]$Checks = @(),
    [int]$Samples = 1,
    [int]$IntervalSeconds = 4
)

$ErrorActionPreference = 'Stop'

function Get-CpuUsage {
    $cpu = Get-CimInstance -ClassName Win32_Processor | Measure-Object -Property LoadPercentage -Average
    if ($null -eq $cpu.Average) { return 0 }
    return [math]::Round([double]$cpu.Average, 1)
}

function Get-MemoryInfo {
    $os = Get-CimInstance -ClassName Win32_OperatingSystem
    $totalGb = [math]::Round($os.TotalVisibleMemorySize / 1MB, 1)
    $freeGb = [math]::Round($os.FreePhysicalMemory / 1MB, 1)
    $usedGb = [math]::Round($totalGb - $freeGb, 1)
    [pscustomobject]@{
        total_gb     = $totalGb
        used_gb      = $usedGb
        available_gb = $freeGb
        usage_pct    = if ($totalGb -gt 0) { [math]::Round(($usedGb / $totalGb) * 100, 1) } else { 0 }
    }
}

function Get-DiskInfo {
    Get-CimInstance -ClassName Win32_LogicalDisk -Filter 'DriveType = 3' | ForEach-Object {
        $totalGb = [math]::Round($_.Size / 1GB, 1)
        $freeGb = [math]::Round($_.FreeSpace / 1GB, 1)
        $usedGb = [math]::Round($totalGb - $freeGb, 1)
        [pscustomobject]@{
            mount     = $_.DeviceID
            fs        = $_.FileSystem
            total_gb  = $totalGb
            used_gb   = $usedGb
            free_gb   = $freeGb
            usage_pct = if ($totalGb -gt 0) { [math]::Round(($usedGb / $totalGb) * 100, 1) } else { 0 }
        }
    }
}

function Get-ServiceInfo {
    param([string[]]$Names)
    $result = @()
    foreach ($name in $Names) {
        $svc = Get-Service -Name $name -ErrorAction SilentlyContinue
        if ($null -eq $svc) {
            $result += [pscustomobject]@{ name = $name; status = 'not installed'; startup = '-'; detail = 'service not found on this host' }
            continue
        }
        $cim = Get-CimInstance -ClassName Win32_Service -Filter "Name='$name'" -ErrorAction SilentlyContinue
        $result += [pscustomobject]@{
            name    = $name
            status  = $svc.Status.ToString()
            startup = if ($cim) { $cim.StartMode } else { '-' }
            detail  = if ($cim) { $cim.DisplayName } else { '' }
        }
    }
    return $result
}

function Invoke-Check {
    param([string]$Url)
    $name = ([uri]$Url).Host
    $watch = [System.Diagnostics.Stopwatch]::StartNew()
    try {
        $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 8 -ErrorAction Stop
        $watch.Stop()
        [pscustomobject]@{
            name = "HTTP check $name"; target = $Url; status = 'pass'
            detail = "HTTP $([int]$response.StatusCode)"; latency_ms = [int]$watch.ElapsedMilliseconds
        }
    }
    catch {
        $watch.Stop()
        [pscustomobject]@{
            name = "HTTP check $name"; target = $Url; status = 'fail'
            detail = $_.Exception.Message; latency_ms = [int]$watch.ElapsedMilliseconds
        }
    }
}

# ---- collect -----------------------------------------------------------------
$os = Get-CimInstance -ClassName Win32_OperatingSystem
$boot = $os.LastBootUpTime
$uptimeHours = [math]::Round(((Get-Date) - $boot).TotalHours, 1)
$cpuInfo = Get-CimInstance -ClassName Win32_Processor | Select-Object -First 1

$history = @()
$cpuUsage = 0
$mem = $null
for ($i = 1; $i -le [math]::Max(1, $Samples); $i++) {
    $cpuUsage = Get-CpuUsage
    $mem = Get-MemoryInfo
    $history += [pscustomobject]@{
        t   = (Get-Date).ToString('HH:mm:ss')
        cpu = $cpuUsage
        mem = $mem.usage_pct
    }
    if ($i -lt $Samples) { Start-Sleep -Seconds $IntervalSeconds }
}

$snapshot = [ordered]@{
    host         = $env:COMPUTERNAME
    os           = $os.Caption
    kernel       = $os.BuildNumber
    collected_at = (Get-Date).ToString('o')
    collector    = 'Get-ServerHealth.ps1 1.0 (Windows)'
    uptime_hours = $uptimeHours
    boot_time    = $boot.ToString('o')
    cpu          = [pscustomobject]@{
        model     = $cpuInfo.Name
        cores     = [int]$cpuInfo.NumberOfLogicalProcessors
        usage_pct = $cpuUsage
    }
    memory       = $mem
    disks        = @(Get-DiskInfo)
    services     = @(if ($Services.Count -gt 0) { Get-ServiceInfo -Names $Services } else { @() })
    checks       = @(if ($Checks.Count -gt 0) { $Checks | ForEach-Object { Invoke-Check -Url $_ } } else { @() })
    load         = $null
    history      = @($history)
}

$json = $snapshot | ConvertTo-Json -Depth 6
$folder = Split-Path -Parent $OutFile
if ($folder -and -not (Test-Path -LiteralPath $folder)) {
    New-Item -ItemType Directory -Path $folder -Force | Out-Null
}
Set-Content -LiteralPath $OutFile -Value $json -Encoding UTF8
Write-Host "Snapshot written to $OutFile"
Write-Host ("CPU {0}% · memory {1}% · {2} disk(s) · {3} service(s)" -f $cpuUsage, $mem.usage_pct, $snapshot.disks.Count, $snapshot.services.Count)
