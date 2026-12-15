# Package the Windows GUI/CLI executables and smoke-test the CLI.
# Requires dist/campusnet-guard-gui.exe and dist/campusnet-guard-cli.exe
# from `python build.py`. Does not read or write the runner's real config.

$ErrorActionPreference = 'Stop'

$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
Set-Location $Root

$Gui = Join-Path $Root 'dist\campusnet-guard-gui.exe'
$Cli = Join-Path $Root 'dist\campusnet-guard-cli.exe'
foreach ($path in @($Gui, $Cli)) {
    if (-not (Test-Path -LiteralPath $path)) {
        throw "Missing build output: $path"
    }
}

$Stage = Join-Path $Root 'dist\windows-package'
if (Test-Path -LiteralPath $Stage) {
    Remove-Item -LiteralPath $Stage -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $Stage | Out-Null

Copy-Item -LiteralPath (Join-Path $Root 'docs\START_HERE_WINDOWS.txt') -Destination (Join-Path $Stage '0-先看我-使用说明.txt')
Copy-Item -LiteralPath $Gui -Destination (Join-Path $Stage '1-点我启动-校园网守护.exe')
Copy-Item -LiteralPath (Join-Path $Root 'docs\QUICK_START_WINDOWS.md') -Destination (Join-Path $Stage '2-快速使用指南.md')
Copy-Item -LiteralPath (Join-Path $Root 'docs\USER_GUIDE.md') -Destination (Join-Path $Stage '3-详细使用手册.md')
Copy-Item -LiteralPath $Cli -Destination (Join-Path $Stage '9-排障工具-不懂不用点.exe')
Copy-Item -LiteralPath (Join-Path $Root 'docs\DISCLAIMER.md') -Destination (Join-Path $Stage '9-免责声明.md')

$Zip = Join-Path $Root 'dist\campusnet-guard-windows.zip'
if (Test-Path -LiteralPath $Zip) {
    Remove-Item -LiteralPath $Zip -Force
}
Compress-Archive -Path (Join-Path $Stage '*') -DestinationPath $Zip -Force

$Hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $Zip).Hash.ToLower()
$HashFile = "$Zip.sha256.txt"
$utf8 = New-Object System.Text.UTF8Encoding $false
[System.IO.File]::WriteAllText($HashFile, "$Hash  campusnet-guard-windows.zip`n", $utf8)

$TempRoot = if ($env:RUNNER_TEMP) { $env:RUNNER_TEMP } else { [System.IO.Path]::GetTempPath() }
$Config = Join-Path $TempRoot 'campusnet-guard-smoke-config.json'
'{"current_user_id":"","accounts":{}}' | Set-Content -LiteralPath $Config -Encoding ascii
$env:CYBER_LOBSTER_CONFIG = $Config

function Invoke-CliSmoke([string]$Arguments) {
    $proc = New-Object System.Diagnostics.Process
    $proc.StartInfo.FileName = $Cli
    $proc.StartInfo.Arguments = $Arguments
    $proc.StartInfo.WorkingDirectory = $Root
    $proc.StartInfo.UseShellExecute = $false
    $proc.StartInfo.CreateNoWindow = $true
    $proc.StartInfo.RedirectStandardOutput = $true
    $proc.StartInfo.RedirectStandardError = $true
    # US-locale runners decode redirected stdout as cp1252. Ask the interpreter
    # for UTF-8; configure_stdio() still stops a crash if the bootloader ignores this.
    $proc.StartInfo.Environment["PYTHONUTF8"] = "1"
    $proc.StartInfo.Environment["PYTHONIOENCODING"] = "utf-8:backslashreplace"
    if (-not $proc.Start()) {
        throw "Failed to start CLI: $Arguments"
    }
    $stdoutTask = $proc.StandardOutput.ReadToEndAsync()
    $stderrTask = $proc.StandardError.ReadToEndAsync()
    if (-not $proc.WaitForExit(90000)) {
        try { $proc.Kill() } catch {}
        throw "CLI timed out after 90s: $Arguments"
    }
    $proc.WaitForExit()
    $stdout = $stdoutTask.GetAwaiter().GetResult()
    $stderr = $stderrTask.GetAwaiter().GetResult()
    if ($stdout) { Write-Host $stdout }
    if ($stderr) { Write-Host $stderr }
    if ($proc.ExitCode -ne 0) {
        throw "CLI exited $($proc.ExitCode): $Arguments"
    }
}

Invoke-CliSmoke '--help'
Invoke-CliSmoke '--version'
Write-Host "[OK] $Zip"
