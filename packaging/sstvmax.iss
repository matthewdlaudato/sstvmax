; Inno Setup script for the SSTVMax Windows installer.
; Built by CI:  iscc /DAppVersion=0.1.0 packaging\sstvmax.iss
; Installs per-user (no admin prompt) into %LOCALAPPDATA%\Programs\SSTVMax.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
; AppId must never change: it lets a new version upgrade the old one in place.
AppId={{01AB632F-01AF-4CFE-8D17-74CBEB898376}
AppName=SSTVMax
AppVersion={#AppVersion}
AppVerName=SSTVMax {#AppVersion}
AppPublisher=KC1VXV
DefaultDirName={autopf}\SSTVMax
DefaultGroupName=SSTVMax
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist
OutputBaseFilename=SSTVMax-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\SSTVMax.exe
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\dist\SSTVMax\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion

[InstallDelete]
; clear the previous version's files so stale libraries never linger
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{group}\SSTVMax"; Filename: "{app}\SSTVMax.exe"
Name: "{autodesktop}\SSTVMax"; Filename: "{app}\SSTVMax.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\SSTVMax.exe"; Description: "Start SSTVMax"; Flags: nowait postinstall skipifsilent
