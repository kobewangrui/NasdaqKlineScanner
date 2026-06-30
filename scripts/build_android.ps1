param(
    [ValidateSet("Debug", "Release")]
    [string]$BuildType = "Debug",
    [switch]$SkipToolSetup
)

$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$AndroidDir = Join-Path $RepoRoot "android"
$ReleaseDir = Join-Path $RepoRoot "release"
$ToolRoot = Join-Path $RepoRoot ".android-build"
$DownloadDir = Join-Path $ToolRoot "downloads"
$JdkDir = Join-Path $ToolRoot "jdk"
$SdkRoot = Join-Path $ToolRoot "sdk"
$GradleRoot = Join-Path $ToolRoot "gradle"

$GradleVersion = "8.10.2"
$GradleZipUrl = "https://services.gradle.org/distributions/gradle-$GradleVersion-bin.zip"
$JdkZipUrl = "https://api.adoptium.net/v3/binary/latest/17/ga/windows/x64/jdk/hotspot/normal/eclipse?project=jdk"
$CmdlineToolsUrl = "https://dl.google.com/android/repository/commandlinetools-win-14742923_latest.zip"

function New-Directory {
    param([string]$Path)
    New-Item -ItemType Directory -Force -Path $Path | Out-Null
}

function Get-SafeChildPath {
    param(
        [string]$Parent,
        [string]$Child
    )
    $resolvedParent = (Resolve-Path $Parent).Path
    $fullChild = [System.IO.Path]::GetFullPath((Join-Path $Parent $Child))
    if (-not $fullChild.StartsWith($resolvedParent, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Unsafe path outside tool directory: $fullChild"
    }
    return $fullChild
}

function Invoke-Download {
    param(
        [string]$Url,
        [string]$OutFile
    )
    if (Test-Path $OutFile) {
        Write-Host "Using cached download: $OutFile"
        return
    }
    Write-Host "Downloading: $Url"
    Invoke-WebRequest -Uri $Url -OutFile $OutFile
}

function Find-JavaHome {
    if (-not (Test-Path $JdkDir)) {
        return $null
    }
    $javaExe = Get-ChildItem -Path $JdkDir -Recurse -Filter java.exe -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -like "*\bin\java.exe" } |
        Select-Object -First 1
    if ($null -eq $javaExe) {
        return $null
    }
    return (Split-Path (Split-Path $javaExe.FullName -Parent) -Parent)
}

function Install-PortableJdk {
    $javaHome = Find-JavaHome
    if ($javaHome) {
        return $javaHome
    }

    New-Directory $DownloadDir
    New-Directory $JdkDir
    $zipPath = Join-Path $DownloadDir "temurin17-jdk.zip"
    Invoke-Download $JdkZipUrl $zipPath
    Write-Host "Extracting JDK..."
    Expand-Archive -Path $zipPath -DestinationPath $JdkDir -Force

    $javaHome = Find-JavaHome
    if (-not $javaHome) {
        throw "Portable JDK extraction succeeded, but java.exe was not found."
    }
    return $javaHome
}

function Install-AndroidCommandLineTools {
    $sdkManager = Join-Path $SdkRoot "cmdline-tools\latest\bin\sdkmanager.bat"
    if (Test-Path $sdkManager) {
        return $sdkManager
    }

    New-Directory $DownloadDir
    New-Directory $SdkRoot
    $zipPath = Join-Path $DownloadDir "android-commandlinetools.zip"
    Invoke-Download $CmdlineToolsUrl $zipPath

    $tempDir = Get-SafeChildPath $ToolRoot "cmdline-tools-temp"
    if (Test-Path $tempDir) {
        Remove-Item -LiteralPath $tempDir -Recurse -Force
    }
    New-Directory $tempDir
    Write-Host "Extracting Android command-line tools..."
    Expand-Archive -Path $zipPath -DestinationPath $tempDir -Force

    $targetParent = Join-Path $SdkRoot "cmdline-tools"
    $targetLatest = Join-Path $targetParent "latest"
    New-Directory $targetParent
    if (Test-Path $targetLatest) {
        Remove-Item -LiteralPath $targetLatest -Recurse -Force
    }
    Move-Item -LiteralPath (Join-Path $tempDir "cmdline-tools") -Destination $targetLatest
    Remove-Item -LiteralPath $tempDir -Recurse -Force

    if (-not (Test-Path $sdkManager)) {
        throw "sdkmanager.bat was not found after extracting Android command-line tools."
    }
    return $sdkManager
}

function Install-PortableGradle {
    $gradleBat = Join-Path $GradleRoot "gradle-$GradleVersion\bin\gradle.bat"
    if (Test-Path $gradleBat) {
        return $gradleBat
    }

    New-Directory $DownloadDir
    New-Directory $GradleRoot
    $zipPath = Join-Path $DownloadDir "gradle-$GradleVersion-bin.zip"
    Invoke-Download $GradleZipUrl $zipPath
    Write-Host "Extracting Gradle..."
    Expand-Archive -Path $zipPath -DestinationPath $GradleRoot -Force

    if (-not (Test-Path $gradleBat)) {
        throw "gradle.bat was not found after extracting Gradle."
    }
    return $gradleBat
}

function Install-AndroidPackages {
    param([string]$SdkManager)
    Write-Host "Installing Android SDK packages..."
    $yes = ("y`n" * 40)
    $yes | & $SdkManager "--sdk_root=$SdkRoot" "platform-tools" "platforms;android-35" "build-tools;35.0.0"
    $yes | & $SdkManager "--sdk_root=$SdkRoot" "--licenses" | Out-Host
}

New-Directory $ToolRoot
New-Directory $ReleaseDir

if ($SkipToolSetup) {
    if (-not $env:JAVA_HOME) {
        throw "SkipToolSetup was set, but JAVA_HOME is not defined."
    }
    if (-not $env:ANDROID_HOME -and -not $env:ANDROID_SDK_ROOT) {
        throw "SkipToolSetup was set, but ANDROID_HOME or ANDROID_SDK_ROOT is not defined."
    }
    $javaHome = $env:JAVA_HOME
    $SdkRoot = if ($env:ANDROID_HOME) { $env:ANDROID_HOME } else { $env:ANDROID_SDK_ROOT }
    $gradleBat = "gradle"
} else {
    $javaHome = Install-PortableJdk
    $sdkManager = Install-AndroidCommandLineTools
    $gradleBat = Install-PortableGradle

    $env:JAVA_HOME = $javaHome
    $env:ANDROID_HOME = $SdkRoot
    $env:ANDROID_SDK_ROOT = $SdkRoot
    $env:Path = "$javaHome\bin;$SdkRoot\platform-tools;$SdkRoot\cmdline-tools\latest\bin;$env:Path"
    Install-AndroidPackages $sdkManager
}

$env:JAVA_HOME = $javaHome
$env:ANDROID_HOME = $SdkRoot
$env:ANDROID_SDK_ROOT = $SdkRoot

Write-Host "JAVA_HOME=$javaHome"
Write-Host "ANDROID_SDK_ROOT=$SdkRoot"
Write-Host "Building Android $BuildType APK..."

Push-Location $AndroidDir
try {
    & $gradleBat --no-daemon ":app:assemble$BuildType"
} finally {
    Pop-Location
}

$lowerBuildType = $BuildType.ToLowerInvariant()
$apkPath = Join-Path $AndroidDir "app\build\outputs\apk\$lowerBuildType\app-$lowerBuildType.apk"
if ($BuildType -eq "Release") {
    $releaseCandidate = Join-Path $AndroidDir "app\build\outputs\apk\release\app-release-unsigned.apk"
    if (Test-Path $releaseCandidate) {
        $apkPath = $releaseCandidate
    }
}
if (-not (Test-Path $apkPath)) {
    throw "APK output was not found: $apkPath"
}

$targetName = if ($BuildType -eq "Debug") {
    "NasdaqKlineScanner-android-debug.apk"
} else {
    "NasdaqKlineScanner-android-release-unsigned.apk"
}
$targetPath = Join-Path $ReleaseDir $targetName
Copy-Item -LiteralPath $apkPath -Destination $targetPath -Force

Write-Host "APK created: $targetPath"
if ($BuildType -eq "Release") {
    Write-Host "Release APK is unsigned unless you configure signing in android/app/build.gradle."
} else {
    Write-Host "Debug APK is signed with the Android debug key and can be installed for testing."
}
