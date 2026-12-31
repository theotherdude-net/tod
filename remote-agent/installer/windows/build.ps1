# Run in x64 Developer PowerShell for Visual Studio, with Rust MSVC and the Windows SDK.
[CmdletBinding()]
param([switch]$Offline)
$ErrorActionPreference = 'Stop'
$target = 'x86_64-pc-windows-msvc'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
function Invoke-CargoStep {
    & cargo.exe @args
    if ($LASTEXITCODE -ne 0) { throw 'Rust build step failed.' }
}
Push-Location $root
try {
    if ($Offline) { $env:CARGO_NET_OFFLINE = 'true' }
    $env:CARGO_INCREMENTAL = '0'
    $env:CARGO_TARGET_X86_64_PC_WINDOWS_MSVC_RUSTFLAGS = '-Ctarget-feature=+crt-static'
    $env:CARGO_TARGET_DIR = Join-Path $root 'target'
    $stage = Join-Path $root 'target\windows-setup'
    $release = Join-Path $root "target\$target\release"
    $output = Join-Path $root 'target\installers'
    foreach ($path in $stage, $output) {
        New-Item -ItemType Directory -Force -Path $path | Out-Null
    }
    Get-Command rc.exe, link.exe, cargo.exe, cl.exe | Select-Object Name, Source
    Invoke-CargoStep fmt --check
    # An unquoted -- is consumed by the PowerShell helper before it reaches Cargo.
    Invoke-CargoStep clippy --locked --all-targets --features windows-installer --target $target '--' -D warnings
    Invoke-CargoStep test --locked --features windows-installer --target $target
    Invoke-CargoStep build --locked --release --bin tod-agent --target $target
    & (Join-Path $release 'tod-agent.exe') --version
    if ($LASTEXITCODE -ne 0) { throw 'Agent failed to start.' }
    Copy-Item -LiteralPath (Join-Path $release 'tod-agent.exe') -Destination $stage -Force
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'setup.rc'), (Join-Path $PSScriptRoot 'setup.manifest') -Destination $stage -Force
    Copy-Item -LiteralPath (Join-Path $root '..\LICENSE') -Destination (Join-Path $stage 'LICENSE.txt') -Force
    $meta = (Invoke-CargoStep metadata --locked --format-version 1 --filter-platform $target | Out-String) | ConvertFrom-Json
    $notice = New-Object System.Text.StringBuilder
    foreach ($package in ($meta.packages | Where-Object source | Sort-Object name,version)) {
        [void]$notice.AppendLine("$($package.name) $($package.version)  $($package.license)")
        $dir = Split-Path -Parent $package.manifest_path
        $licenses = Get-ChildItem -LiteralPath $dir -File | Where-Object Name -Match '^(LICENSE|COPYING|NOTICE|COPYRIGHT)'
        if ($package.license_file) {
            $license = Get-Item -LiteralPath (Join-Path $dir $package.license_file)
            if ($license.DirectoryName -ne $dir) { throw 'Review dependency license path.' }
            $licenses = @($licenses) + @($license)
        }
        foreach ($license in ($licenses | Sort-Object FullName -Unique)) {
            [void]$notice.AppendLine([IO.File]::ReadAllText($license.FullName))
        }
    }
    [IO.File]::WriteAllText((Join-Path $stage 'THIRD-PARTY.txt'),$notice.ToString())
    Push-Location $stage
    try {
        & rc.exe /nologo /fo setup.res setup.rc
        if ($LASTEXITCODE -ne 0) { throw 'Windows resource compiler failed.' }
    } finally { Pop-Location }
    Invoke-CargoStep rustc --locked --release --features windows-installer --bin tod-agent-setup --target $target '--' '-Clink-arg=/MANIFEST:NO' "-Clink-arg=$stage\setup.res"
    $installer = Join-Path $output 'TOD-Agent-V10-windows-x64.exe'
    Copy-Item -LiteralPath (Join-Path $release 'tod-agent-setup.exe') -Destination $installer -Force
    if ((Get-Item -LiteralPath $installer).Length -lt (Get-Item -LiteralPath (Join-Path $stage 'tod-agent.exe')).Length) { throw 'Agent payload missing.' }
    Get-FileHash -Algorithm SHA256 -LiteralPath $installer
} finally { Pop-Location }
