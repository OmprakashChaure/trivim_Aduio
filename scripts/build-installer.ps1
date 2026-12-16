# Builds release/Trivim_Setup.exe: the local service, the desktop shell and FFmpeg in one installer.
# Needs Node.js with the packages installed, Rust, the backend's .venv with its dev extras, and scripts/fetch-ffmpeg.ps1 run once.
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $root 'services\backend\.venv\Scripts\python.exe'
$desktop = Join-Path $root 'apps\desktop'
$work = Join-Path $root 'work'
if (-not $env:CARGO_TARGET_DIR) { $env:CARGO_TARGET_DIR = Join-Path $work 'tauri-target' }

function Invoke-Step([string]$Name, [scriptblock]$Command) {
    Write-Output "== $Name"
    # Build tools report progress on stderr; only the exit code decides.
    $ErrorActionPreference = 'Continue'
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "$Name failed with exit code $LASTEXITCODE" }
}

if (-not (Test-Path (Join-Path $root 'packaging\ffmpeg\bin\ffmpeg.exe'))) { throw 'FFmpeg is missing. Run scripts/fetch-ffmpeg.ps1 first.' }

Invoke-Step 'Local service' {
    & $python -m PyInstaller --noconfirm --log-level WARN --distpath "$work\backend-dist" --workpath "$work\backend-build" "$root\packaging\backend\trivim-backend.spec"
}

Push-Location $desktop
try {
    Invoke-Step 'Licences' {
        $metadata = Join-Path $work 'cargo-metadata.json'
        cmd /c "cargo metadata --format-version 1 --filter-platform x86_64-pc-windows-msvc --manifest-path src-tauri\Cargo.toml > `"$metadata`""
        if ($LASTEXITCODE -eq 0) { & $python "$root\scripts\collect_licences.py" $metadata }
    }
    Invoke-Step 'Interface' { node node_modules\typescript\bin\tsc -b; if ($LASTEXITCODE -eq 0) { node node_modules\vite\bin\vite.js build --configLoader runner } }
    # The interface is already built, so the shell's own build step is left out.
    $override = Join-Path $work 'tauri.build.json'
    [IO.File]::WriteAllText($override, '{"build":{"beforeBuildCommand":""}}')
    Invoke-Step 'Desktop shell' { node node_modules\@tauri-apps\cli\tauri.js build --no-bundle --config $override }
    # The bundler alone reads the bundled files. Given to the build above, its helper would copy them all into the target
    # folder first, which is not needed and which some antivirus programs stop.
    Invoke-Step 'Installer' { node node_modules\@tauri-apps\cli\tauri.js bundle --bundles nsis --config src-tauri\tauri.bundle.conf.json }
} finally {
    Pop-Location
}

$release = Join-Path $root 'release'
New-Item -ItemType Directory -Force $release | Out-Null
$setup = Get-ChildItem (Join-Path $env:CARGO_TARGET_DIR 'release\bundle\nsis') -Filter 'Trivim_*-setup.exe' | Sort-Object LastWriteTime | Select-Object -Last 1
Copy-Item $setup.FullName (Join-Path $release 'Trivim_Setup.exe') -Force
$hash = (Get-FileHash (Join-Path $release 'Trivim_Setup.exe') -Algorithm SHA256).Hash.ToLower()
[IO.File]::WriteAllText((Join-Path $release 'Trivim_Setup.exe.sha256'), "$hash  Trivim_Setup.exe`n")
Write-Output "release\Trivim_Setup.exe is ready. SHA-256 $hash"
