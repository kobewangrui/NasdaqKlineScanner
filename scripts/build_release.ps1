param(
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
$Spec = Join-Path $Root "packaging\NasdaqKlineScanner.spec"
$Dist = Join-Path $Root "dist"
$Build = Join-Path $Root "build"
$Release = Join-Path $Root "release"
$AppDist = Join-Path $Dist "NasdaqKlineScanner"
$PortableZip = Join-Path $Release "NasdaqKlineScanner-portable.zip"

New-Item -ItemType Directory -Force -Path $Release | Out-Null

python -m PyInstaller --noconfirm --clean --distpath $Dist --workpath $Build $Spec

if (!(Test-Path (Join-Path $AppDist "NasdaqKlineScanner.exe"))) {
    throw "Build did not create NasdaqKlineScanner.exe"
}

if (Test-Path $PortableZip) {
    Remove-Item -LiteralPath $PortableZip -Force
}
Compress-Archive -Path (Join-Path $AppDist "*") -DestinationPath $PortableZip -Force
Write-Host "Portable package: $PortableZip"

if ($SkipInstaller) {
    exit 0
}

$Candidates = @(
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    "C:\Program Files\Inno Setup 6\ISCC.exe"
)
$ISCC = $Candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (!$ISCC) {
    $Command = Get-Command iscc -ErrorAction SilentlyContinue
    if ($Command) {
        $ISCC = $Command.Source
    }
}

if ($ISCC) {
    & $ISCC (Join-Path $Root "packaging\installer.iss")
    Write-Host "Installer: $(Join-Path $Release 'NasdaqKlineScannerSetup.exe')"
} else {
    Write-Warning "Inno Setup was not found. Install it and rerun this script to create NasdaqKlineScannerSetup.exe."
}
