param([switch]$Offline)
$ErrorActionPreference = 'Stop'
$sdk = if ($env:ANDROID_HOME) { $env:ANDROID_HOME } else { $env:ANDROID_SDK_ROOT }
if (-not $sdk) { throw 'Set ANDROID_HOME to the Android SDK directory (API 35 and Build Tools 35.0.0).' }
$argsForGradle = @('-p', $PSScriptRoot, ':app:assembleDebug', '--console=plain')
if ($Offline) { $argsForGradle += '--offline' }
& (Join-Path $PSScriptRoot 'gradlew.bat') @argsForGradle
if ($LASTEXITCODE -ne 0) { throw 'Android build failed.' }

$built = Join-Path $PSScriptRoot 'app/build/outputs/apk/debug/app-debug.apk'
& (Join-Path $sdk 'build-tools/35.0.0/apksigner.bat') verify --verbose $built
if ($LASTEXITCODE -ne 0) { throw 'APK signature verification failed.' }
$directory = Join-Path (Split-Path -Parent $PSScriptRoot) 'outputs/android'
[void][System.IO.Directory]::CreateDirectory($directory)
$package = Join-Path $directory '电安卫士-车主端.apk'
Copy-Item -LiteralPath $built -Destination $package -Force
Get-FileHash -Algorithm SHA256 -LiteralPath $package
