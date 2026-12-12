; Compile with Inno Setup 6 (ISCC.exe). MyAppVersion is passed from pyproject.toml.
#ifndef MyAppVersion
  #define MyAppVersion "0.1.0"
#endif
#define MyAppName "Parquet Studio"
#define MyAppExeName "ParquetStudio.exe"
#ifndef DistDir
  #define DistDir "..\..\dist\ParquetStudio"
#endif
#ifndef OutputDirPath
  #define OutputDirPath "..\..\installer"
#endif

[Setup]
AppId={{93247217-8372-4C1C-829D-9474EBBF32E8}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=Parquet Studio contributors
DefaultDirName={localappdata}\Programs\ParquetStudio
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
UninstallDisplayIcon={app}\{#MyAppExeName}
SetupIconFile=..\..\src\parquet_studio\assets\parquet-studio.ico
OutputDir={#OutputDirPath}
OutputBaseFilename=ParquetStudio-{#MyAppVersion}-windows-x64-setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent
