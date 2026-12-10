#ifndef EditionLabel
  #define EditionLabel "WALT"
#endif
#ifndef EditionSlug
  #define EditionSlug "WALT"
#endif
#ifndef EditionGuid
  #define EditionGuid "8E7B9C1A-54F2-4D3E-9A1C-70E6A8F1D204"
#endif
#ifndef EditionRunKey
  #define EditionRunKey "ElGrande"
#endif
#ifndef MyAppVersion
  #define MyAppVersion "0.18.33"
#endif
#define MyAppName EditionLabel
#define MyAppId "{{" + EditionGuid + "}"
#define MyAppPublisher "Tomey General Company LLC"
#define MyAppExeName "ElGrande.exe"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\..\artifacts
OutputBaseFilename={#EditionSlug}-Windows-v{#MyAppVersion}-Setup
SetupIconFile=..\..\build\icons\el-grande.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
CloseApplicationsFilter=*.exe,*.dll
RestartApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "autostart"; Description: "Start {#MyAppName} automatically when Windows signs in (keeps Autopilot running)"; GroupDescription: "Background Autopilot"

[Files]
Source: "..\..\dist\ElGrande\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; Commercial license lock profile (EL_GRANDE_REQUIRE_LICENSE=1) alongside ElGrande.exe
Source: "..\..\build\edition.env"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "{#EditionRunKey}"; ValueData: """{app}\{#MyAppExeName}"" --background"; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
