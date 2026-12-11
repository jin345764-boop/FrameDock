$ErrorActionPreference = 'Stop'
$sourceRoot = $PSScriptRoot
$installRoot = Join-Path $env:LOCALAPPDATA 'FrameDock\app'
try {
    [void][IO.Directory]::CreateDirectory($installRoot)
    if ([IO.Path]::GetFullPath($sourceRoot).TrimEnd('\') -ne [IO.Path]::GetFullPath($installRoot).TrimEnd('\')) {
        foreach ($file in Get-ChildItem -LiteralPath $sourceRoot -File) {
            if ($file.Extension -in @('.exe', '.py', '.ps1', '.bat', '.ico', '.md', '.txt') -or $file.Name -eq 'LICENSE') {
                Copy-Item -LiteralPath $file.FullName -Destination (Join-Path $installRoot $file.Name) -Force
            }
        }
        $webTarget = Join-Path $installRoot 'web'
        [void][IO.Directory]::CreateDirectory($webTarget)
        foreach ($file in Get-ChildItem -LiteralPath (Join-Path $sourceRoot 'web') -File) {
            Copy-Item -LiteralPath $file.FullName -Destination (Join-Path $webTarget $file.Name) -Force
        }
        $vendorSource = Join-Path $sourceRoot 'vendor'
        if (-not (Test-Path -LiteralPath $vendorSource)) { throw 'The Behance component folder is missing. Extract the complete ZIP first.' }
        $vendorTarget = Join-Path $installRoot 'vendor'
        [void][IO.Directory]::CreateDirectory($vendorTarget)
        Copy-Item -Path (Join-Path $vendorSource '*') -Destination $vendorTarget -Recurse -Force
    }
    . (Join-Path $installRoot 'shortcut.ps1')
    $shortcut = New-FrameDockShortcut -AppRoot $installRoot
    try { New-FrameDockRepairShortcut -AppRoot $installRoot | Out-Null } catch { Write-Host 'Repair shortcut could not be created.' }
    Write-Host 'FrameDock is installed. The desktop shortcut is ready.' -ForegroundColor Green
    & (Join-Path $installRoot 'bootstrap.ps1')
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    [void](Read-Host 'Press Enter to close')
    exit 1
}
