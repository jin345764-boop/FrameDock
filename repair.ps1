$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$dataRoot = Join-Path $env:LOCALAPPDATA 'FrameDock'
$appRoot = Join-Path $dataRoot 'app'
$runtime = Join-Path $dataRoot 'runtime'
function Show-Check {
    param([string]$Label, [bool]$OK)
    if ($OK) { Write-Host ("  [正常] " + $Label) -ForegroundColor Green }
    else { Write-Host ("  [缺失] " + $Label) -ForegroundColor Yellow }
}
function Repair-Checks {
    Write-Host "`n正在检查 FrameDock..." -ForegroundColor Cyan
    $required = @('FrameDock.exe', 'bootstrap.ps1', 'app.py', 'core.py', 'web\index.html')
    $missing = @($required | Where-Object { -not (Test-Path -LiteralPath (Join-Path $appRoot $_) -PathType Leaf) })
    Show-Check '程序文件' ($missing.Count -eq 0)
    Show-Check 'Python 运行环境' ((Test-Path -LiteralPath (Join-Path $runtime 'python.exe') -PathType Leaf) -and [bool](Get-ChildItem -LiteralPath $runtime -Filter 'python*.zip' -ErrorAction SilentlyContinue | Select-Object -First 1))
    if ($missing.Count) { Write-Host '  程序文件不完整。请重新解压安装包并运行安装程序；记录和组件不会主动删除。' }
    if (-not (Test-Path -LiteralPath (Join-Path $runtime 'python.exe'))) { Write-Host '  Python 缺失：启动 FrameDock 时会尝试重新配置，需要网络。' }
    try {
        . (Join-Path $appRoot 'shortcut.ps1')
        New-FrameDockShortcut -AppRoot $appRoot | Out-Null
        New-FrameDockRepairShortcut -AppRoot $appRoot | Out-Null
        Write-Host '  [完成] 已重建桌面快捷方式。' -ForegroundColor Green
    } catch { Write-Host ('  [未完成] 无法重建桌面快捷方式：' + $_.Exception.Message) -ForegroundColor Yellow }
    Write-Host '  此操作没有删除下载记录、设置或组件。'
}
function Copy-Diagnostics {
    $lines = [Collections.Generic.List[string]]::new()
    $lines.Add('FrameDock 1.0.11 startup diagnostics')
    $lines.Add('Windows: ' + [Environment]::OSVersion.VersionString)
    foreach ($name in @('launch_error.log', 'error.log', 'startup.log')) {
        $lines.Add('--- ' + $name + ' ---')
        $path = Join-Path $dataRoot $name
        if (Test-Path -LiteralPath $path -PathType Leaf) {
            foreach ($line in @(Get-Content -LiteralPath $path -Tail 40 -ErrorAction SilentlyContinue)) {
                $safe = $line -replace 'https?://[^\s"''<>]+', '[URL hidden]'
                $safe = $safe -replace '(?i)[a-z]:\\[^\s"''<>]+', '[path hidden]'
                $safe = $safe -replace '(?i)(token|password|cookie|authorization|proxy)[=: ]+[^\s,;]+', '$1=[hidden]'
                $lines.Add($safe)
            }
        } else { $lines.Add('(no log)') }
    }
    try {
        $text = $lines -join [Environment]::NewLine
        Set-Clipboard -Value $text
        Write-Host '诊断信息已复制。发送前请检查剪贴板内容是否包含你不想分享的信息。' -ForegroundColor Green
    } catch { Write-Host ('复制失败：' + $_.Exception.Message) -ForegroundColor Red }
}
try {
    Write-Host 'FrameDock 修复与诊断' -ForegroundColor Cyan
    Repair-Checks
    while ($true) {
        Write-Host "`n1 重新检查并修复快捷方式  2 复制诊断信息  3 启动 FrameDock  0 退出"
        $choice = Read-Host '请输入数字'
        switch ($choice) {
            '1' { Repair-Checks }
            '2' { Copy-Diagnostics }
            '3' {
                $exe = Join-Path $appRoot 'FrameDock.exe'
                if (Test-Path -LiteralPath $exe -PathType Leaf) { Start-Process -FilePath $exe -WorkingDirectory $appRoot; exit 0 }
                Write-Host '程序缺失。请从完整安装包重新运行安装程序。' -ForegroundColor Yellow
            }
            '0' { exit 0 }
            default { Write-Host '请输入 0、1、2 或 3。' }
        }
    }
} catch {
    Write-Host ('修复工具遇到问题：' + $_.Exception.Message) -ForegroundColor Red
    [void](Read-Host '按回车关闭')
    exit 1
}
