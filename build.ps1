<#
.SYNOPSIS
    Build JingleAllTheDay.exe and package it into the Windows installer in one step.

.DESCRIPTION
    Creates two folders under -OutputDir:
      build\      the PyInstaller app (JingleAllTheDay.exe + _internal), what the installer packages
      installer\  JingleAllTheDay-Setup-<version>.exe

    build\ is emptied first so files from older builds never end up in the installer.
    PyInstaller's intermediate files go to %TEMP%, not into -OutputDir.

.EXAMPLE
    .\build.ps1 -OutputDir "D:\releases\JATD"
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$OutputDir,
    # Empty = read APP_VERSION from app.py.
    [string]$AppVersion = ""
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not [System.IO.Path]::IsPathRooted($OutputDir)) {
    $OutputDir = Join-Path (Get-Location).Path $OutputDir
}
$OutputDir = [System.IO.Path]::GetFullPath($OutputDir)

$BuildDir = Join-Path $OutputDir "build"
$InstallerDir = Join-Path $OutputDir "installer"
$WorkDir = Join-Path $env:TEMP "JingleAllTheDay-pyinstaller-work"

if ($BuildDir.TrimEnd('\') -ieq (Join-Path $ProjectRoot "build").TrimEnd('\')) {
    throw "Choose an -OutputDir outside the project folder; build\ there would collide with source files."
}

New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null
if (Test-Path $BuildDir) {
    Write-Host "Clearing previous app build: $BuildDir"
    Remove-Item -Recurse -Force $BuildDir
}
New-Item -ItemType Directory -Force -Path $BuildDir | Out-Null
New-Item -ItemType Directory -Force -Path $InstallerDir | Out-Null

Write-Host ""
Write-Host "=== Step 1/2: Building JingleAllTheDay.exe ==="
& (Join-Path $ProjectRoot "build_exe.ps1") -DistPath $BuildDir -WorkPath $WorkDir

Write-Host ""
Write-Host "=== Step 2/2: Packaging installer ==="
$installerArgs = @{
    SourceDir = $BuildDir
    OutputDir = $InstallerDir
}
if (-not [string]::IsNullOrWhiteSpace($AppVersion)) {
    $installerArgs.AppVersion = $AppVersion
}
& (Join-Path $ProjectRoot "build_installer.ps1") @installerArgs

Write-Host ""
Write-Host "All done."
Write-Host "  App:       $BuildDir"
Write-Host "  Installer: $InstallerDir"
