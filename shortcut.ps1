function New-FrameDockShortcut {
    param([Parameter(Mandatory=$true)][string]$AppRoot)
    $target = Join-Path $AppRoot 'FrameDock.exe'
    if (-not (Test-Path -LiteralPath $target)) { throw 'FrameDock.exe is missing.' }
    $desktop = [Environment]::GetFolderPath('DesktopDirectory')
    if (-not $desktop) { throw 'The desktop folder could not be found.' }
    $shortcutPath = Join-Path $desktop 'FrameDock.lnk'
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($shortcutPath)
    $shortcut.TargetPath = $target
    $shortcut.WorkingDirectory = $AppRoot
    $icon = Join-Path $AppRoot 'FrameDock.ico'
    $shortcut.IconLocation = $(if (Test-Path -LiteralPath $icon) { $icon + ',0' } else { $target + ',0' })
    $shortcut.Description = 'FrameDock - Video downloader'
    $shortcut.WindowStyle = 1
    $shortcut.Save()
    if (-not (Test-Path -LiteralPath $shortcutPath)) { throw 'The desktop shortcut was not saved.' }
    return $shortcutPath
}

function New-FrameDockRepairShortcut {
    param([Parameter(Mandatory=$true)][string]$AppRoot)
    $target = Join-Path $AppRoot '修复与诊断.bat'
    if (-not (Test-Path -LiteralPath $target)) { throw 'Repair tool is missing.' }
    $desktop = [Environment]::GetFolderPath('DesktopDirectory')
    if (-not $desktop) { throw 'The desktop folder could not be found.' }
    $shortcutPath = Join-Path $desktop 'FrameDock 修复工具.lnk'
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($shortcutPath)
    $shortcut.TargetPath = $target
    $shortcut.WorkingDirectory = $AppRoot
    $icon = Join-Path $AppRoot 'FrameDock.ico'
    if (Test-Path -LiteralPath $icon) { $shortcut.IconLocation = $icon + ',0' }
    $shortcut.Description = 'FrameDock repair and diagnostics'
    $shortcut.Save()
    return $shortcutPath
}
