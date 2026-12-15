# CampusNet Guard 实机测试监控（Windows，只读，不需要装 Python 和管理员权限）
#
# 先启动它，再去操作 CampusNet Guard；测完回到这个窗口按 Ctrl+C 收尾。
# 它只读系统状态、每 3 秒向认证服务器和探测站点各发一次不带账号密码的探测，
# 不会修改路由 / DNS / 代理 / 防火墙，也不会联网上传任何东西。
# 输出目录默认 %USERPROFILE%\campusnet-livetest\<时间>，收尾时自动打成同名 .zip。
# 学号、userIndex、queryString 等在落盘前打码。输出里没有账号密码，也不要提交进 git。
#
# 用法：双击 start-monitor.bat，或  powershell -NoProfile -ExecutionPolicy Bypass -File monitor.ps1
#       [-LaunchApp "C:\路径\CampusNet Guard.exe"]  由监控启动 App，App 关闭时监控自动收尾

param(
    [string]$PortalHost = '172.16.54.18',
    [int]$Port = 80,
    [string]$ProbeDomain = 'www.baidu.com',
    [double]$Interval = 1.5,
    [string]$OutDir = '',
    [string]$LaunchApp = '',
    [switch]$NoPrompt
)

$ErrorActionPreference = 'SilentlyContinue'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
$script:utf8 = New-Object System.Text.UTF8Encoding($false)

# ── 打码用的学号（只在内存里）──
$script:secret = ''
if (-not $NoPrompt) {
    $sec = Read-Host '学号（只用来给日志打码，不保存，可直接回车跳过）' -AsSecureString
    if ($sec -and $sec.Length -gt 0) {
        $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
        $script:secret = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
}

if (-not $OutDir) {
    $OutDir = Join-Path $env:USERPROFILE ('campusnet-livetest\' + (Get-Date).ToString('yyyyMMdd-HHmmss'))
}
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$script:eventsPath = Join-Path $OutDir 'events.jsonl'
$script:countersPath = Join-Path $OutDir 'counters.jsonl'

function Now { (Get-Date).ToString('HH:mm:ss.fff') }

function Mask([string]$t) {
    if ($null -eq $t) { return '' }
    if ($script:secret) { $t = $t.Replace($script:secret, '***') }
    $t = [regex]::Replace($t, '("?(?:userIndex|queryString|password|passwd|pwd|token|JSESSIONID|EPORTAL_[A-Z_]+|userId|userid|username)"?\s*[=:]\s*"?)([^&\s"'',;}]+)', '$1***', 'IgnoreCase')
    $t = [regex]::Replace($t, '\b[0-9a-fA-F]{24,}\b', '***')
    return $t
}

function Emit([string]$kind, $fields) {
    $o = [ordered]@{ t = (Now); kind = $kind }
    foreach ($k in $fields.Keys) { $o[$k] = $fields[$k] }
    $line = Mask ($o | ConvertTo-Json -Compress -Depth 6)
    [IO.File]::AppendAllText($script:eventsPath, $line + "`n", $script:utf8)
    $script:events += , $o
}

$script:events = @()
$script:last = @{}
$script:lastIfaces = ''
$script:prevCounters = @{}
$script:seenConns = @{}
$script:ownPorts = @{}
$script:watchIps = @()
$script:lastClass = $null
$script:lastProbeAt = (Get-Date).AddSeconds(-10)
$script:ifaces = @{}

function SetState([string]$what, [string]$value, [bool]$show = $true) {
    if ($script:last.ContainsKey($what) -and $script:last[$what] -eq $value) { return }
    $first = -not $script:last.ContainsKey($what)
    $script:last[$what] = $value
    Emit 'state' @{ what = $what; value = $value }
    if ($show) {
        $tag = ''
        if ($first) { $tag = '  (初始)' }
        Write-Host ("[{0}] {1}: {2}{3}" -f (Now), $what, $value, $tag)
    }
}

function IsTun([string]$alias, [string]$desc) {
    return (("$alias $desc") -match '(?i)wintun|tap-windows|\btun\b|singbox|sing-box|clash|meta tunnel|v2ray|xray|wireguard|nekoray|hiddify')
}

function RedactLocation([string]$loc) {
    if (-not $loc) { return '' }
    $parts = $loc.Split('?', 2)
    if ($parts.Count -lt 2) { return $parts[0] }
    $keys = ($parts[1].Split('&') | Where-Object { $_ } | ForEach-Object { $_.Split('=')[0] }) -join ','
    return ($parts[0] + '?[' + $keys + ']')
}

function IfaceForIp([string]$ip) {
    foreach ($name in $script:ifaces.Keys) {
        if ($script:ifaces[$name].inet -contains $ip) { return $name }
    }
    return '?'
}

# ── 采样 ──
function SampleOnce {
    $adapters = @{}
    Get-NetAdapter | ForEach-Object { $adapters[$_.Name] = $_ }

    $ifaces = [ordered]@{}
    Get-NetIPAddress -AddressFamily IPv4 | ForEach-Object {
        $alias = $_.InterfaceAlias
        $ip = $_.IPAddress
        if ($alias -like 'Loopback*' -or $ip -like '169.254.*') { return }
        if (-not $ifaces.Contains($alias)) {
            $ifaces[$alias] = @{ inet = @(); tun = (IsTun $alias $adapters[$alias].InterfaceDescription); index = [int]$_.InterfaceIndex }
        }
        $ifaces[$alias].inet += $ip
    }
    $script:ifaces = $ifaces
    $shape = [ordered]@{}
    foreach ($n in $ifaces.Keys) { $shape[$n] = @{ inet = @($ifaces[$n].inet); tun = [bool]$ifaces[$n].tun } }
    $shapeJson = $shape | ConvertTo-Json -Compress -Depth 5
    if ($shapeJson -ne $script:lastIfaces) {
        $script:lastIfaces = $shapeJson
        Emit 'ifaces' @{ value = $shape }
        $shown = ($ifaces.Keys | ForEach-Object { $_ + '=' + ($ifaces[$_].inet -join ',') + $(if ($ifaces[$_].tun) { '(TUN)' } else { '' }) }) -join '  '
        if (-not $shown) { $shown = '无' }
        Write-Host ("[{0}] 带 IPv4 的网卡: {1}" -f (Now), $shown)
    }

    $r = Find-NetRoute -RemoteIPAddress $PortalHost | Where-Object { $_.PSObject.Properties.Name -contains 'NextHop' } | Select-Object -First 1
    $portalIf = '?'
    $portalGw = '-'
    if ($r) { $portalIf = [string]$r.InterfaceAlias; $portalGw = [string]$r.NextHop }
    SetState '到认证服务器的出口网卡' $portalIf
    SetState '到认证服务器的网关' $portalGw $false

    $d = Get-NetRoute -DestinationPrefix '0.0.0.0/0' | Sort-Object { $_.RouteMetric + $_.InterfaceMetric } | Select-Object -First 1
    $defIf = '?'
    if ($d) { $defIf = [string]$d.InterfaceAlias }
    SetState '默认路由网卡' $defIf
    SetState '系统首选网卡' $defIf $false

    $tuns = @($ifaces.Keys | Where-Object { $ifaces[$_].tun })
    $tunText = '无'
    if ($tuns.Count -gt 0) { $tunText = $tuns -join ',' }
    SetState '带地址的 TUN 网卡' $tunText

    $names = @(Get-Process | Select-Object -ExpandProperty ProcessName -Unique)
    $proxyProcs = @($names | Where-Object { $_ -match '(?i)v2rayn|sing-box|xray|mihomo|clash|verge|hysteria|nekoray|tun2socks' } | Sort-Object)
    $appProcs = @($names | Where-Object { $_ -match '(?i)campusnet|cyber-lobster' } | Sort-Object)
    $pp = '无'; if ($proxyProcs.Count -gt 0) { $pp = $proxyProcs -join ',' }
    $ap = '未运行'; if ($appProcs.Count -gt 0) { $ap = $appProcs -join ',' }
    SetState '代理/TUN 进程' $pp
    SetState 'CampusNet 进程' $ap

    $reg = Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
    $px = '未开启'
    if ($reg.ProxyEnable -eq 1) { $px = 'ProxyEnable' }
    if ($reg.AutoConfigURL) { $px = $px + ',AutoConfigURL' }
    SetState '系统代理' $px

    # 网卡字节增量
    $delta = [ordered]@{}
    Get-NetAdapterStatistics | ForEach-Object {
        $cur = @([int64]$_.ReceivedBytes, [int64]$_.SentBytes)
        if ($script:prevCounters.ContainsKey($_.Name)) {
            $p = $script:prevCounters[$_.Name]
            $din = $cur[0] - $p[0]; $dout = $cur[1] - $p[1]
            if ($din -gt 0 -or $dout -gt 0) { $delta[$_.Name] = @($din, $dout) }
        }
        $script:prevCounters[$_.Name] = $cur
    }
    if ($delta.Count -gt 0) {
        $line = (([ordered]@{ t = (Now); d = $delta }) | ConvertTo-Json -Compress -Depth 4)
        [IO.File]::AppendAllText($script:countersPath, $line + "`n", $script:utf8)
    }

    # 到认证服务器 / 探测站点的 TCP 连接（含 TimeWait，短连接也抓得到）
    $remote = @($PortalHost) + @($script:watchIps)
    Get-NetTCPConnection -RemoteAddress $remote | ForEach-Object {
        $key = '{0}:{1}>{2}:{3}' -f $_.LocalAddress, $_.LocalPort, $_.RemoteAddress, $_.RemotePort
        if ($script:seenConns.ContainsKey($key)) { return }
        $script:seenConns[$key] = $true
        $iface = IfaceForIp ([string]$_.LocalAddress)
        Emit 'conn' @{ local_ip = [string]$_.LocalAddress; local_port = [int]$_.LocalPort; remote = ('{0}:{1}' -f $_.RemoteAddress, $_.RemotePort); state = [string]$_.State; iface = $iface }
        $own = ''
        if ($script:ownPorts.ContainsKey([int]$_.LocalPort)) { $own = '（监控自己的探测）' }
        Write-Host ("[{0}] 连接 {1}:{2} 源={3} 网卡={4}{5}" -f (Now), $_.RemoteAddress, $_.RemotePort, $_.LocalAddress, $iface, $own)
    }
}

# ── 探测：只读 GET，不带任何凭据；可绑定到指定网卡（IP_UNICAST_IF）──
function RawGet([string]$ip, [int]$port, [string]$hostHeader, [string]$path, [int]$bindIndex = 0, [int]$timeoutMs = 2500) {
    $res = @{ ok = $false }
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $sock = New-Object Net.Sockets.Socket([Net.Sockets.AddressFamily]::InterNetwork, [Net.Sockets.SocketType]::Stream, [Net.Sockets.ProtocolType]::Tcp)
    try {
        if ($bindIndex -gt 0) {
            $v = [Net.IPAddress]::HostToNetworkOrder([int]$bindIndex)
            $sock.SetSocketOption([Net.Sockets.SocketOptionLevel]::IP, [Net.Sockets.SocketOptionName]31, $v)
        }
        $ar = $sock.BeginConnect($ip, $port, $null, $null)
        if (-not $ar.AsyncWaitHandle.WaitOne($timeoutMs)) { throw 'connect timeout' }
        $sock.EndConnect($ar)
        $ep = $sock.LocalEndPoint
        $res.ok = $true
        $res.ms = [int]$sw.ElapsedMilliseconds
        $res.local_ip = $ep.Address.ToString()
        $res.local_port = [int]$ep.Port
        $sock.ReceiveTimeout = $timeoutMs
        $sock.SendTimeout = $timeoutMs
        $req = "GET $path HTTP/1.1`r`nHost: $hostHeader`r`nConnection: close`r`nUser-Agent: campusnet-livetest`r`n`r`n"
        [void]$sock.Send([Text.Encoding]::ASCII.GetBytes($req))
        $buf = New-Object byte[] 4096
        $n = $sock.Receive($buf)
        if ($n -gt 0) {
            $head = [Text.Encoding]::GetEncoding(28591).GetString($buf, 0, $n)
            $m = [regex]::Match($head, '^HTTP/\S+\s+(\d{3})')
            if ($m.Success) { $res.status = [int]$m.Groups[1].Value }
            $l = [regex]::Match($head, '(?im)^location:\s*(.+?)\s*$')
            if ($l.Success) { $res.location = $l.Groups[1].Value }
        }
    } catch {
        $res.err = $_.Exception.Message
    } finally {
        $sock.Close()
    }
    return $res
}

function ProbeOnce {
    $rec = [ordered]@{ domain = $ProbeDomain }
    $ip = $null
    try {
        $addr = [Net.Dns]::GetHostAddresses($ProbeDomain) | Where-Object { $_.AddressFamily -eq 'InterNetwork' } | Select-Object -First 1
        if ($addr) { $ip = $addr.ToString() }
    } catch {}
    if (-not $ip) {
        $rec.dns_err = 'resolve failed'
        $rec.http_class = 'error'
        $rec.ports = @()
        Emit 'probe' $rec
        return
    }
    $b = [Net.IPAddress]::Parse($ip).GetAddressBytes()
    $rec.dns_ip = $ip
    $rec.dns_fake = ($b[0] -eq 198 -and ($b[1] -eq 18 -or $b[1] -eq 19))
    if ($script:watchIps -notcontains $ip) { $script:watchIps += $ip }

    $ports = @()
    $phys = $null
    foreach ($n in $script:ifaces.Keys) { if (-not $script:ifaces[$n].tun) { $phys = $n; break } }
    $plain = RawGet $PortalHost $Port $PortalHost '/eportal/'
    if ($plain.local_port) { $script:ownPorts[[int]$plain.local_port] = $true; $ports += [int]$plain.local_port }
    $rec.portal_plain = @{ ok = $plain.ok; ms = $plain.ms; err = $plain.err; local_ip = $plain.local_ip }
    if ($phys) {
        $bound = RawGet $PortalHost $Port $PortalHost '/eportal/' $script:ifaces[$phys].index
        if ($bound.local_port) { $script:ownPorts[[int]$bound.local_port] = $true; $ports += [int]$bound.local_port }
        $rec.bound_iface = $phys
        $rec.portal_bound = @{ ok = $bound.ok; ms = $bound.ms; err = $bound.err; local_ip = $bound.local_ip }
    }
    $web = RawGet $ip 80 $ProbeDomain '/'
    if ($web.local_port) { $script:ownPorts[[int]$web.local_port] = $true; $ports += [int]$web.local_port }
    $loc = ''
    if ($web.location) { $loc = [string]$web.location }
    $class = 'error'
    if ($web.status) {
        $s = [int]$web.status
        if ($s -ge 300 -and $s -lt 400) {
            if ($loc.Contains($PortalHost) -or $loc.Contains('wlanuserip')) { $class = 'redirect_to_portal' } else { $class = 'redirect_other' }
        } elseif ($s -ge 200 -and $s -lt 300) { $class = 'reachable' } else { $class = "http_$s" }
    }
    $rec.http_status = $web.status
    $rec.http_location = RedactLocation $loc
    $rec.http_class = $class
    if ($web.err) { $rec.http_err = $web.err }
    $rec.ports = $ports
    Emit 'probe' $rec

    if ($null -ne $script:lastClass -and $class -ne $script:lastClass) {
        Emit 'probe_flip' @{ from = $script:lastClass; to = $class }
        Write-Host ("[{0}] 外网探测: {1} → {2}" -f (Now), $script:lastClass, $class)
    } elseif ($null -eq $script:lastClass) {
        $fk = '否'; if ($rec.dns_fake) { $fk = '是' }
        Write-Host ("[{0}] 外网探测初始: {1}（Fake-IP={2}）" -f (Now), $class, $fk)
    }
    $script:lastClass = $class
}

# ── 收尾：简短总结 + 打 zip ──
function Finish {
    $lines = @()
    $lines += "监控目录: $OutDir"
    $lines += "认证服务器: $PortalHost"
    $lines += ''
    $lines += '== 状态变化 =='
    foreach ($e in $script:events) {
        if ($e.kind -eq 'state') { $lines += ('{0}  {1}: {2}' -f $e.t, $e.what, $e.value) }
        if ($e.kind -eq 'probe_flip') { $lines += ('{0}  外网探测: {1} → {2}' -f $e.t, $e.from, $e.to) }
    }
    $lines += ''
    $lines += '== 到认证服务器/探测站点的连接，按源网卡统计（不含监控自己的探测）=='
    $byIf = @{}
    foreach ($e in $script:events) {
        if ($e.kind -eq 'conn' -and -not $script:ownPorts.ContainsKey([int]$e.local_port)) {
            if ($byIf.ContainsKey($e.iface)) { $byIf[$e.iface] += 1 } else { $byIf[$e.iface] = 1 }
        }
    }
    if ($byIf.Count -eq 0) { $lines += '  （没有抓到连接）' }
    foreach ($k in $byIf.Keys) { $lines += ('  {0}: {1} 条' -f $k, $byIf[$k]) }
    $lines += ''
    $lines += '学号、userIndex、queryString 等已打码；本目录不要提交进 git。更完整的总结请把整个目录（或同名 zip）交给 Claude 生成。'
    [IO.File]::WriteAllText((Join-Path $OutDir 'summary.txt'), (Mask ($lines -join "`r`n")), $script:utf8)
    try { Compress-Archive -Path (Join-Path $OutDir '*') -DestinationPath ($OutDir + '.zip') -Force } catch {}
    Write-Host ''
    Write-Host "监控结束。输出目录: $OutDir"
    if (Test-Path ($OutDir + '.zip')) { Write-Host "已打包: $OutDir.zip" }
}

Write-Host "监控已启动，输出目录: $OutDir"
Write-Host '现在可以去操作 CampusNet Guard 了。全部测完回到这个窗口按 Ctrl+C（或关掉 App）收尾。'
$appProc = $null
if ($LaunchApp) {
    $appProc = Start-Process -FilePath $LaunchApp -PassThru
    Write-Host "已启动 App: $LaunchApp"
}

try {
    while ($true) {
        try { SampleOnce } catch { Emit 'monitor_error' @{ where = 'sample'; err = $_.Exception.Message } }
        if (((Get-Date) - $script:lastProbeAt).TotalSeconds -ge 3) {
            try { ProbeOnce } catch { Emit 'monitor_error' @{ where = 'probe'; err = $_.Exception.Message } }
            $script:lastProbeAt = Get-Date
        }
        if ($appProc -and $appProc.HasExited) { break }
        Start-Sleep -Milliseconds ([int]($Interval * 1000))
    }
} finally {
    Finish
}
