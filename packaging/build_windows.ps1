$ErrorActionPreference = "Stop"

$RootDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RootDir

$Python = Join-Path $RootDir ".venv\Scripts\python.exe"
$PyInstaller = Join-Path $RootDir ".venv\Scripts\pyinstaller.exe"
$AppDir = Join-Path $RootDir "dist\ModelFeatureInspector"
$ExePath = Join-Path $AppDir "ModelFeatureInspector.exe"
$ZipPath = Join-Path $RootDir "dist\Model-Feature-Inspector-Windows-x64.zip"

Write-Host "==> 1. Generating Windows AppIcon.ico ..."
& $Python packaging/make_icon.py --format ico

Write-Host "==> 2. Building standalone Windows app via PyInstaller ..."
if (Test-Path "build") { Remove-Item -Recurse -Force "build" }
if (Test-Path "dist") { Remove-Item -Recurse -Force "dist" }
& $PyInstaller --clean --noconfirm packaging/mfi_windows.spec

if (-not (Test-Path $ExePath)) {
    throw "Expected executable not found at $ExePath"
}

Write-Host "==> 3. Running frozen Windows app self-test ..."
$proc = Start-Process -FilePath $ExePath -ArgumentList "--self-test" -NoNewWindow -Wait -PassThru
if ($proc.ExitCode -ne 0) {
    throw "Self-test failed with exit code $($proc.ExitCode)"
}

Write-Host "==> 4. Packaging portable Windows ZIP archive ..."
if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }
Compress-Archive -Path $AppDir -DestinationPath $ZipPath -CompressionLevel Optimal

Write-Host ""
Write-Host "Build succeeded!"
Write-Host "  App Folder : $AppDir"
Write-Host "  ZIP Bundle : $ZipPath"
Get-Item $ZipPath | Select-Object Name, @{Name="SizeMB";Expression={[math]::Round($_.Length / 1MB, 1)}}
