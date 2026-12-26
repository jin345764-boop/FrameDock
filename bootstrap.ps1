$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ProgressPreference = 'SilentlyContinue'
$appRoot = $PSScriptRoot
$dataRoot = Join-Path $env:LOCALAPPDATA 'FrameDock'
$runtimeRoot = Join-Path $dataRoot 'runtime'
$pythonExe = Join-Path $runtimeRoot 'python.exe'
$appVersion = '1.0.10'
$startupMutex = $null
$hasStartupMutex = $false

function Get-FdRunningInstance {
    param([string]$InstanceFile)
    if (-not (Test-Path -LiteralPath $InstanceFile)) { return $null }
    try {
        $data = Get-Content -LiteralPath $InstanceFile -Raw | ConvertFrom-Json
        if ([int]$data.port -lt 1024 -or [int]$data.port -gt 65535 -or $data.token -notmatch '^[a-zA-Z0-9_-]{30,100}$') { return $null }
        $request = [Net.WebRequest]::Create('http://127.0.0.1:' + $data.port + '/api/ping')
        $request.Proxy = $null
        $request.Timeout = 3000
        $request.Headers.Add('X-FrameDock-Token', [string]$data.token)
        $response = $request.GetResponse()
        try {
            $reader = [IO.StreamReader]::new($response.GetResponseStream(), [Text.Encoding]::UTF8)
            try { $reply = $reader.ReadToEnd() | ConvertFrom-Json } finally { $reader.Dispose() }
        } finally { $response.Close() }
        if ($reply.app -ne 'FrameDock') { return $null }
        return @{ Info = $data; Version = $reply.version }
    } catch { return $null }
}

function Open-FdBrowser {
    param($Info)
    $address = 'http://127.0.0.1:' + $Info.port + '/#token=' + $Info.token
    $chromeProfile = Join-Path $dataRoot 'ChromeProfile'
    $chromeArguments = @("--user-data-dir=`"$chromeProfile`"", '--new-window', $address)
    $chromeCandidates = @(
        "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
        "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
        "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe"
    )
    foreach ($chrome in $chromeCandidates) {
        if (Test-Path -LiteralPath $chrome) {
            try { Start-Process -FilePath $chrome -ArgumentList $chromeArguments -ErrorAction Stop | Out-Null; return } catch { }
        }
    }
    try { Start-Process -FilePath 'chrome.exe' -ArgumentList $chromeArguments -ErrorAction Stop | Out-Null; return } catch { }
    Start-Process -FilePath $address -ErrorAction Stop | Out-Null
}

function Stop-FdPreviousInstance {
    param($Info)
    $request = [Net.WebRequest]::Create('http://127.0.0.1:' + $Info.port + '/api/shutdown')
    $request.Proxy = $null
    $request.Timeout = 60000
    $request.Method = 'POST'
    $request.ContentType = 'application/json'
    $request.Headers.Add('X-FrameDock-Token', [string]$Info.token)
    $payload = [Text.Encoding]::UTF8.GetBytes('{}')
    $request.ContentLength = $payload.Length
    $stream = $request.GetRequestStream()
    try { $stream.Write($payload, 0, $payload.Length) } finally { $stream.Close() }
    $response = $request.GetResponse()
    $response.Close()
}

try {
    Write-Host '  正在启动 FrameDock，请稍候...' -ForegroundColor Cyan
    $startupMutex = [Threading.Mutex]::new($false, 'Local\FrameDockStartup')
    try { $hasStartupMutex = $startupMutex.WaitOne(45000) } catch [Threading.AbandonedMutexException] { $hasStartupMutex = $true }
    if (-not $hasStartupMutex) { throw 'Another launch is still in progress. Please wait and try again.' }
    if (-not [Environment]::Is64BitOperatingSystem) { throw 'Windows 10/11 64-bit is required.' }
    if ($appRoot.Contains('"')) { throw 'Move FrameDock to a folder without quote characters.' }
    [void][IO.Directory]::CreateDirectory($dataRoot)
    . (Join-Path $appRoot 'shortcut.ps1')
    try { New-FrameDockShortcut -AppRoot $appRoot | Out-Null } catch { Write-Host '  Desktop shortcut could not be created.' }
    $instanceFile = Join-Path $dataRoot 'instance.json'
    $running = Get-FdRunningInstance -InstanceFile $instanceFile
    if ($running -and [Version]$running.Version -ge [Version]$appVersion) {
        Open-FdBrowser -Info $running.Info
        exit 0
    }
    if ($running) {
        Write-Host '  Closing the older FrameDock version. Download records are retained.'
        Stop-FdPreviousInstance -Info $running.Info
        for ($wait = 0; $wait -lt 40; $wait++) {
            if (-not (Test-Path $instanceFile)) { break }
            Start-Sleep -Milliseconds 250
        }
        if (Test-Path $instanceFile) { throw 'Please exit the older FrameDock window, then launch again.' }
        Start-Sleep -Milliseconds 300
    }
    if (-not (Test-Path $pythonExe)) {
        Write-Host ''
        Write-Host '  FrameDock - First launch setup' -ForegroundColor Magenta
        Write-Host '  Downloading the official portable Python runtime (~12 MB).'
        Write-Host '  No administrator permission or system Python installation is needed.'
        Write-Host ''
        $version = '3.13.9'
        try {
            $page = (Invoke-WebRequest -UseBasicParsing -Uri 'https://www.python.org/downloads/windows/' -TimeoutSec 35).Content
            $versions = [regex]::Matches($page, 'https://www\.python\.org/ftp/python/(3\.13\.\d+)/python-3\.13\.\d+-embed-amd64\.zip')
            if ($versions.Count -gt 0) {
                $version = ($versions | ForEach-Object { $_.Groups[1].Value } | Sort-Object { [Version]$_ } -Descending | Select-Object -First 1)
            }
        } catch { Write-Host '  Using the fallback Python runtime version.' }
        $archive = Join-Path $dataRoot ('python-' + [Guid]::NewGuid().ToString('N') + '.zip')
        $stage = Join-Path $dataRoot ('runtime-' + [Guid]::NewGuid().ToString('N'))
        try {
            $url = "https://www.python.org/ftp/python/$version/python-$version-embed-amd64.zip"
            Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $archive -TimeoutSec 240
            Expand-Archive -LiteralPath $archive -DestinationPath $stage -Force
            $candidate = Join-Path $stage 'python.exe'
            if (-not (Test-Path $candidate)) { throw 'The runtime archive is incomplete.' }
            $signature = Get-AuthenticodeSignature -LiteralPath $candidate
            if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'Python Software Foundation') {
                throw 'The official Python executable signature could not be verified. Check the network and system date, then retry.'
            }
            if (Test-Path $runtimeRoot) { Remove-Item -LiteralPath $runtimeRoot -Recurse -Force }
            Move-Item -LiteralPath $stage -Destination $runtimeRoot
        } finally {
            if (Test-Path $archive) { Remove-Item -LiteralPath $archive -Force }
            if (Test-Path $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
        }
    }
    $pth = Get-ChildItem -LiteralPath $runtimeRoot -Filter 'python*._pth' | Select-Object -First 1
    if (-not $pth) { throw 'Portable Python path configuration is missing.' }
    $stdZip = Get-ChildItem -LiteralPath $runtimeRoot -Filter 'python*.zip' | Select-Object -First 1
    if (-not $stdZip) { throw 'Portable Python standard library is missing. Open the FrameDock repair shortcut for help.' }
    [IO.File]::WriteAllLines($pth.FullName, @($stdZip.Name, '.', $appRoot), [Text.UTF8Encoding]::new($false))
    Write-Host '  正在启动下载器，稍后将在浏览器打开工作台...' -ForegroundColor Green
    $arguments = '"' + (Join-Path $appRoot 'app.py') + '" --no-open'
    $process = Start-Process -FilePath $pythonExe -ArgumentList $arguments -WorkingDirectory $appRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $dataRoot 'startup.log') -RedirectStandardError (Join-Path $dataRoot 'error.log')
    $opened = $false
    for ($attempt = 0; $attempt -lt 50; $attempt++) {
        Start-Sleep -Milliseconds 250
        $running = Get-FdRunningInstance -InstanceFile $instanceFile
        if ($running) {
            Open-FdBrowser -Info $running.Info
            $opened = $true
            break
        }
        $process.Refresh()
        if ($process.HasExited) {
            if ($process.ExitCode -ne 0) {
                $log = Get-Content -LiteralPath (Join-Path $dataRoot 'error.log') -Tail 12 -ErrorAction SilentlyContinue
                throw ($log -join [Environment]::NewLine)
            }
            throw 'FrameDock exited before its local service became ready.'
        }
    }
    if (-not $opened) { throw 'FrameDock did not become ready in time. Check error.log in the FrameDock data directory.' }
    exit 0
} catch {
    try { [void][IO.Directory]::CreateDirectory($dataRoot); Add-Content -LiteralPath (Join-Path $dataRoot 'launch_error.log') -Value ((Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + ' ' + $_.Exception.Message) -Encoding UTF8 } catch { }
    Write-Host ''
    Write-Host '  FrameDock 启动失败，错误信息：' -ForegroundColor Red
    Write-Host $_.Exception.Message
    Write-Host ''
    Write-Host '  请双击桌面的“FrameDock 修复工具”，检查程序并修复快捷方式。'
    Write-Host '  可在修复工具中选择“复制诊断信息”，再检查后发送给协助人员。'
    [void](Read-Host '  按回车键关闭')
    exit 1
} finally {
    if ($hasStartupMutex -and $startupMutex) { $startupMutex.ReleaseMutex() }
    if ($startupMutex) { $startupMutex.Dispose() }
}
