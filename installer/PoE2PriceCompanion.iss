; Inno Setup 6 script for PoE 2 Price Companion (Per-User Windows Installer)
; Build via build_installer.bat or:
;   ISCC.exe /DMyAppVersion=1.1.0 installer\PoE2PriceCompanion.iss

#ifndef MyAppVersion
  #define MyAppVersion "1.1.0"
#endif

#define MyAppName "PoE 2 Price Companion"
#define MyAppPublisher "Gabbygamer1973"
#define MyAppURL "https://github.com/Gabbygamer1973/poe2-price-companion"
#define MyAppExeName "PoE2PriceCompanion.exe"
#define MyAppMutex "PoE2PriceCompanion_SingleInstance_Mutex"

[Setup]
; Stable GUID so future releases upgrade in-place cleanly
AppId={{8F6C2B5D-4A1E-4C9B-9E3A-7D2F5B8C1A4E}}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}/releases
; Per-user install in %LOCALAPPDATA%\Programs — no UAC prompt, seamless in-app auto-updates
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
LicenseFile=..\LICENSE
OutputDir=..\dist\installer
OutputBaseFilename=PoE2PriceCompanion-Setup-{#MyAppVersion}
SetupIconFile=..\assets\poe2_companion.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
AppMutex={#MyAppMutex}
CloseApplications=force
RestartApplications=no
VersionInfoVersion={#MyAppVersion}
VersionInfoCompany={#MyAppPublisher}
VersionInfoProductName={#MyAppName}
VersionInfoDescription={#MyAppName} Installer

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "startupicon"; Description: "Launch {#MyAppName} automatically when Windows starts"; GroupDescription: "Windows Startup:"; Flags: unchecked

[Files]
Source: "..\dist\PoE2PriceCompanion\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "installed_marker.txt"; DestDir: "{app}"; DestName: ".installed"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Comment: "ToS-safe Path of Exile 2 price appraisal companion"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon; Comment: "ToS-safe Path of Exile 2 price appraisal companion"

[Registry]
; Shared HKCU Run entry (kept in sync with the in-app Settings → Start with Windows toggle)
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "PoE2PriceCompanion"; ValueData: """{app}\{#MyAppExeName}"""; Tasks: startupicon; Flags: uninsdeletevalue

[Run]
; Interactive installation checkbox
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
; Silent in-app auto-updater relaunch when invoked with /LAUNCHAFTER
Filename: "{app}\{#MyAppExeName}"; Flags: nowait; Check: ShouldLaunchAfterSilent

[Code]
function HasCommandLineSwitch(const SwitchName: string): Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
  begin
    if CompareText(ParamStr(I), SwitchName) = 0 then
    begin
      Result := True;
      Exit;
    end;
  end;
end;

function ShouldLaunchAfterSilent(): Boolean;
begin
  Result := WizardSilent and HasCommandLineSwitch('/LAUNCHAFTER');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: string;
  LegacyLnk: string;
begin
  if CurUninstallStep = usUninstall then
  begin
    RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'PoE2PriceCompanion');
    LegacyLnk := ExpandConstant('{userstartup}\{#MyAppName}.lnk');
    if FileExists(LegacyLnk) then
      DeleteFile(LegacyLnk);
  end;
  if (CurUninstallStep = usPostUninstall) and (not UninstallSilent) then
  begin
    DataDir := ExpandConstant('{localappdata}\PoE2PriceCompanion');
    if DirExists(DataDir) then
    begin
      if MsgBox(
        'Do you also want to remove your saved settings, queue history, and cache from:' + #13#10 + DataDir + '?',
        mbConfirmation,
        MB_YESNO or MB_DEFBUTTON2
      ) = IDYES then
      begin
        DelTree(DataDir, True, True, True);
      end;
    end;
  end;
end;
