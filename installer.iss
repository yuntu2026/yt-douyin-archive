#define Product "云途抖音入库工具"
[Setup]
AppId={{E379AABE-7E8F-43BE-82C0-B19207A96540}
AppName={#Product}
AppVersion=1.1.0
AppPublisher=云途
DefaultDirName={localappdata}\Programs\YuntuDouyin
DefaultGroupName={#Product}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
SetupIconFile=yuntu.ico
UninstallDisplayIcon={app}\{#Product}.exe
LicenseFile=LICENSE.txt
OutputDir=release
OutputBaseFilename=YuntuDouyin-1.1.0-Windows-x64-Setup
Compression=lzma2/fast
SolidCompression=yes
DisableProgramGroupPage=yes
DisableWelcomePage=no
CloseApplications=yes
[Languages]
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"
[Files]
Source: "dist\{#Product}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "docs\首次配置.md"; DestDir: "{app}"; Flags: ignoreversion
[Icons]
Name: "{autoprograms}\{#Product}"; Filename: "{app}\{#Product}.exe"
Name: "{autodesktop}\{#Product}"; Filename: "{app}\{#Product}.exe"
Name: "{autoprograms}\云途抖音入库工具 · 旧版表格"; Filename: "{app}\{#Product}.exe"; Parameters: "--legacy"
[Run]
Filename: "{app}\{#Product}.exe"; Description: "启动云途抖音入库工具"; Flags: nowait postinstall skipifsilent
