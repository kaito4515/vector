# Build Vector (Rust + WebView2) cleanly on Windows — works with MSVC OR self-contained rustup gnullvm!
param(
    [switch]$DebugBuild,
    [switch]$RunTests
)

$ErrorActionPreference = "Stop"
$RepoDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProfileFlag = if ($DebugBuild) { "" } else { "--release" }
$TargetSub = if ($DebugBuild) { "debug" } else { "release" }

$HasMsvc = $null -ne (Get-Command link.exe -ErrorAction SilentlyContinue)
$ToolchainArg = @()

if (-not $HasMsvc) {
    $GnuLlvmRoot = Join-Path $env:USERPROFILE ".rustup\toolchains\stable-x86_64-pc-windows-gnullvm\lib\rustlib\x86_64-pc-windows-gnullvm"
    $GnuSelf = Join-Path $env:USERPROFILE ".rustup\toolchains\stable-x86_64-pc-windows-gnu\lib\rustlib\x86_64-pc-windows-gnu\lib\self-contained"
    $RustLld = Join-Path $GnuLlvmRoot "bin\rust-lld.exe"
    if ((Test-Path $RustLld) -and (Test-Path $GnuSelf)) {
        $ExtraLibs = Join-Path $RepoDir "target\extra-libs"
        New-Item -ItemType Directory -Force $ExtraLibs | Out-Null
        Copy-Item (Join-Path $GnuSelf "libbcrypt.a"), (Join-Path $GnuSelf "libadvapi32.a") $ExtraLibs -Force
        $env:RUSTFLAGS = "-C linker=$RustLld -C link-self-contained=yes -L native=$ExtraLibs"
        $ToolchainArg = @("+stable-x86_64-pc-windows-gnullvm")
        Write-Host "Using self-contained LLVM-GNU Rust toolchain (no MSVC required)." -ForegroundColor Cyan
    }
}

if ($RunTests) {
    & cargo @ToolchainArg test --manifest-path (Join-Path $RepoDir "Cargo.toml")
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

$BuildArgs = @() + $ToolchainArg + @("build", "--manifest-path", (Join-Path $RepoDir "Cargo.toml"))
if ($ProfileFlag) { $BuildArgs += $ProfileFlag }
& cargo @BuildArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# Ensure WebView2Loader.dll sits alongside vector.exe for portable zero-setup launch
$OutDir = Join-Path $RepoDir "target\$TargetSub"
$Loader = Get-ChildItem (Join-Path $OutDir "build") -Recurse -Filter "WebView2Loader.dll" -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -like "*\x64\*" } | Select-Object -First 1
if ($Loader) {
    Copy-Item $Loader.FullName (Join-Path $OutDir "WebView2Loader.dll") -Force
}

Write-Host "Built: $(Join-Path $OutDir 'vector.exe')" -ForegroundColor Green
