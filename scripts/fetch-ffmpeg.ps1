# Downloads the pinned LGPL FFmpeg build into packaging/ffmpeg/bin.
# The archive is checked against a fixed SHA-256 before anything is extracted.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$url = 'https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/autobuild-2026-12-15-12-47/ffmpeg-n8.1.4-24-ge1b5b997de-win64-lgpl-shared-8.1.zip'
$sha256 = '6684797693953d52ce21d7a52e5a20233bcdd9e5fd9535f5c172ce694c5b4928'

$target = Join-Path $PSScriptRoot '..\packaging\ffmpeg'
$work = Join-Path ([IO.Path]::GetTempPath()) ("trivim-ffmpeg-" + [guid]::NewGuid())
New-Item -ItemType Directory -Force $work, (Join-Path $target 'bin') | Out-Null
try {
    $zip = Join-Path $work 'ffmpeg.zip'
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $zip
    $actual = (Get-FileHash $zip -Algorithm SHA256).Hash
    if ($actual -ne $sha256) { throw "FFmpeg checksum mismatch: expected $sha256, got $actual" }
    Expand-Archive $zip -DestinationPath (Join-Path $work 'x')
    $root = (Get-ChildItem (Join-Path $work 'x') -Directory | Select-Object -First 1).FullName
    Copy-Item (Join-Path $root 'bin\*') (Join-Path $target 'bin') -Include 'ffmpeg.exe', 'ffprobe.exe', '*.dll' -Force
    Copy-Item (Join-Path $root 'LICENSE.txt') $target -Force
    Write-Output "FFmpeg is ready in $(Resolve-Path (Join-Path $target 'bin'))"
} finally {
    Remove-Item -Recurse -Force $work
}
