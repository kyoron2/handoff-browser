; Inno Setup 6 Script for Handoff (Per-user Windows x64 Installer)
; - Installs Handoff.exe (Desktop App) and handoff-mcp.exe (MCP stdio Server)
; - User data lives in %LOCALAPPDATA%\Handoff\data (NEVER touched by upgrades or uninstall)

#ifndef AppVersion
  #define AppVersion "2.0.0"
#endif

#define AppName "Handoff"
#define AppPublisher "Handoff"
#define AppURL "https://github.com/kyoron2/handoff-browser"
#define AppExeName "Handoff.exe"

[Setup]
AppId={{8C9E5A1B-6D4F-4E2A-9B3C-7F1E2D3C4B5A}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
AppUpdatesURL={#AppURL}/releases
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=Handoff-Setup-x64
SetupIconFile=..\web\app.ico
UninstallDisplayIcon={app}\{#AppExeName}
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
CloseApplicationsFilter=*.exe,*.dll
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; 升级自 v1.x 时自动清理已废弃的 CLI 伴生程序与本地 Skill 目录（绝不触碰用户 data 目录）
Type: files; Name: "{app}\handoff-cli.exe"
Type: filesandordirs; Name: "{app}\skills"

[Files]
Source: "..\dist\Handoff\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "data\*"

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[Code]
procedure StopRunningHandoffProcesses();
var
  ResultCode: Integer;
begin
  Exec(
    ExpandConstant('{sys}\taskkill.exe'),
    '/F /T /IM Handoff.exe /IM handoff-mcp.exe /IM handoff-cli.exe',
    '',
    SW_HIDE,
    ewWaitUntilTerminated,
    ResultCode
  );
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  if CurPageID = wpReady then
    StopRunningHandoffProcesses();
  Result := True;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopRunningHandoffProcesses();
  Result := '';
end;
