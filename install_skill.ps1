param(
    [string]$Destination = (Join-Path $HOME '.claude\skills\zotero-annotations'),
    [string]$Source = $PSScriptRoot
)

$ErrorActionPreference = 'Stop'

if (-not (Test-Path $Source)) {
    throw "Source folder not found: $Source"
}

$files = @('SKILL.md', 'zotero_annotation_tool.py', 'install_skill.ps1')
New-Item -ItemType Directory -Path $Destination -Force | Out-Null

foreach ($f in $files) {
    $src = Join-Path $Source $f
    if (Test-Path $src) {
        Copy-Item -Path $src -Destination (Join-Path $Destination $f) -Force
    }
}

Write-Host "Installed zotero-annotations skill to: $Destination"
Write-Host ""
Write-Host "Run it with:"
Write-Host "  python `"$Destination\zotero_annotation_tool.py`" `"D:\...\Zotero\storage\<STORAGE_KEY>`""
Write-Host ""
Write-Host "Optional for better PDF bookmarks/page labels:  pip install pymupdf"