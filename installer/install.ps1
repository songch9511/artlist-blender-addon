# Installs "Artlist for Blender" on Windows and prepares the Claude Code connection.
# Usage (PowerShell):  .\install.ps1          or          .\install.ps1 -Blender "C:\path\to\blender.exe"
param([string]$Blender = $env:BLENDER)
$ErrorActionPreference = "Stop"
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$zip = Get-ChildItem -Path $dir -Filter "artlist_blender-*.zip" | Sort-Object Name | Select-Object -Last 1
if (-not $zip) { Write-Host "The artlist_blender-*.zip file must be next to this script."; exit 1 }
if (-not $Blender) {
    $cmd = Get-Command blender -ErrorAction SilentlyContinue
    if ($cmd) { $Blender = $cmd.Source }
}
if (-not $Blender) {
    $found = Get-ChildItem -Path "$env:ProgramFiles\Blender Foundation" -Filter blender.exe -Recurse -ErrorAction SilentlyContinue |
        Sort-Object FullName | Select-Object -Last 1
    if ($found) { $Blender = $found.FullName }
}
if (-not $Blender) { Write-Host 'Blender was not found. Install Blender 4.2 or newer, or run: .\install.ps1 -Blender "C:\path\to\blender.exe"'; exit 1 }
Write-Host "Blender: $Blender"
$out = & $Blender --background --python-exit-code 1 --python (Join-Path $dir "install_addon.py") -- $zip.FullName 2>&1
$line = $out | Select-String "ARTLIST-INSTALL"
if ($LASTEXITCODE -ne 0 -or -not $line) { Write-Host "Installation failed. You can also drag $($zip.Name) onto the Blender window to install it."; exit 1 }
Write-Host $line
$claude = Get-Command claude -ErrorAction SilentlyContinue
if (-not $claude) { Write-Host "Claude Code was not found. Install it from https://claude.com/claude-code and run this script again."; exit 0 }
$servers = & $claude.Source mcp list 2>$null
if ($servers -match "mcp.artlist.io") { Write-Host "Claude Code already has the Artlist server." }
else { & $claude.Source mcp add --scope user --transport http artlist https://mcp.artlist.io/mcp; Write-Host "Added the Artlist server to Claude Code." }
Write-Host ""
Write-Host "Last step (once): sign in to Artlist by running"
Write-Host "    claude mcp login artlist"
Write-Host "Then open Blender: the Artlist bar is at the bottom of the 3D Viewport."
