[Setup]
AppId=Lumi
AppName=Lumi
AppVersion={#AppVersion}
AppPublisher=Lumi contributors
AppPublisherURL=https://github.com/johnbobthescob/lumi
DefaultDirName={localappdata}\Programs\Lumi
PrivilegesRequired=lowest
ArchitecturesAllowed=x64
DisableDirPage=yes
DisableProgramGroupPage=yes
OutputDir={#DistDir}
OutputBaseFilename=LumiSetup
SetupIconFile=..\Lumi.ico
UninstallDisplayIcon={app}\Lumi.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#DistDir}\Lumi\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\Lumi"; Filename: "{app}\Lumi.exe"; WorkingDir: "{app}"
Name: "{userdesktop}\Lumi"; Filename: "{app}\Lumi.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\Lumi.exe"; Description: "Launch Lumi"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  if FileExists(ExpandConstant('{app}\uninstall.ps1')) then
    Result := 'Please uninstall the PowerShell version of Lumi first. Your data will be kept.';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    RegDeleteValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', 'Lumi');
end;
