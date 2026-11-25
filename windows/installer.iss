; Gold Intel for Windows — Inno Setup script. Built by .github/workflows/windows-installer.yml:
;   iscc /DAppVersion=0.6.0.12 windows\installer.iss
; Per-user install (no admin prompt). User data in %LOCALAPPDATA%\GoldIntel is never touched.

#ifndef AppVersion
  #define AppVersion "0.0.0.0"
#endif

[Setup]
AppId={{54B582D8-9435-4253-83A2-E96B1CB12598}
AppName=Gold Intel
AppVersion={#AppVersion}
AppVerName=Gold Intel {#AppVersion}
AppPublisher=Gold Intel (personal project; not affiliated with Blizzard)
VersionInfoVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\Gold Intel
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
OutputDir=..\dist-installer
OutputBaseFilename=GoldIntel-Setup-{#AppVersion}
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\GoldIntel.exe
UninstallDisplayName=Gold Intel
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=no
ArchitecturesInstallIn64BitMode=x64compatible
ArchitecturesAllowed=x64compatible

[Tasks]
Name: "startup"; Description: "Run in the background when I sign in (imports your scans automatically while you play)"; GroupDescription: "Background service:"
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\dist\GoldIntel\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\Gold Intel"; Filename: "{app}\GoldIntel.exe"
Name: "{userdesktop}\Gold Intel"; Filename: "{app}\GoldIntel.exe"; Tasks: desktopicon
Name: "{userstartup}\Gold Intel service"; Filename: "{app}\GoldIntel.exe"; Parameters: "--service"; Tasks: startup

[Run]
Filename: "{app}\GoldIntel.exe"; Description: "Open Gold Intel"; Flags: postinstall nowait skipifsilent
; In-app updates run this installer with /VERYSILENT: reopen Gold Intel when it's done.
Filename: "{app}\GoldIntel.exe"; Flags: nowait; Check: WizardSilent

[Code]
procedure StopService();
var
  Code: Integer;
begin
  if FileExists(ExpandConstant('{app}\GoldIntel.exe')) then
    Exec(ExpandConstant('{app}\GoldIntel.exe'), '--stop', '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopService();   { the running service holds its files open; the new one starts after install }
  Result := '';
end;

function InitializeUninstall(): Boolean;
begin
  StopService();
  Result := True;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    MsgBox('Gold Intel was removed. Your data (database, API keys, logs) is kept in ' +
           ExpandConstant('{localappdata}\GoldIntel') + '. Delete that folder to remove it too.' + #13#10#13#10 +
           'The in-game addon stays in your WoW AddOns folder.', mbInformation, MB_OK);
end;
