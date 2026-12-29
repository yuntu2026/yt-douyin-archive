# Windows PowerShell 5.1+ / PowerShell 7. No elevation, PATH or execution policy changes.
[CmdletBinding()]
param([switch]$VerifyOnly)
$ErrorActionPreference = 'Stop'
if (-not [Environment]::Is64BitOperatingSystem -or !$env:LOCALAPPDATA) {
    throw 'Windows x64 required.'
}
$version = '1.1.0'
$expected = '1F9BA24A770F9E5D726434A0F991A3266DA94178F6A93E7CE4D6A95F82E660DE'
$name = "YuntuDouyin-$version-Windows-x64-Setup.exe"
$folder = Join-Path $env:LOCALAPPDATA 'Programs\YuntuDouyin'
$key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{E379AABE-7E8F-43BE-82C0-B19207A96540}_is1'
$previous = Get-ItemProperty -LiteralPath $key -ErrorAction SilentlyContinue
if ($previous.InstallLocation) { $folder = $previous.InstallLocation }
if (!$VerifyOnly -and $previous.DisplayVersion -and [version]$previous.DisplayVersion -gt [version]$version) {
    throw 'A newer release is installed. Refusing to downgrade.'
}
$installer = Join-Path $PSScriptRoot $name
if (!(Test-Path -LiteralPath $installer -PathType Leaf)) {
    $cache = Join-Path $env:TEMP ('YuntuDouyin-' + [guid]::NewGuid())
    New-Item -ItemType Directory -Path $cache | Out-Null
    gh release download "v$version" --repo yuntu2026/yt-douyin-archive --pattern $name --dir $cache
    if ($LASTEXITCODE) { throw 'Download failed. Place the official EXE next to this script and retry.' }
    $installer = Join-Path $cache $name
}
if ((Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash -ne $expected) {
    throw 'Installer digest mismatch. Stopped before installation.'
}
if ($VerifyOnly) {
    [pscustomobject]@{verified=$true; version=$version; sha256=$expected} | ConvertTo-Json -Compress
    return
}
$arguments = '/CURRENTUSER /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /NOCLOSEAPPLICATIONS /SP-'
$process = Start-Process -FilePath $installer -ArgumentList $arguments -WindowStyle Hidden -Wait -PassThru
if ($process.ExitCode -ne 0) { throw "Installer failed with exit code $($process.ExitCode)." }
$cli = Join-Path $folder 'yt-douyin.exe'
if (!(Test-Path -LiteralPath $cli -PathType Leaf)) { throw 'CLI missing after installation.' }
$status = & $cli doctor | ConvertFrom-Json
if ($LASTEXITCODE -or !$status.ok -or $status.version -ne $version) { throw 'CLI self-check failed.' }
[pscustomobject]@{installed=$true; version=$version; cli=$cli; checks=$status.checks} | ConvertTo-Json -Compress
