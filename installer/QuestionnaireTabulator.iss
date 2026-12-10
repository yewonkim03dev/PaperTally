#define MyAppName "설문지 집계"
#define MyAppVersion "0.2.5"
#define MyExe "QuestionnaireTabulator.exe"
#define MyIcon "questionnaire.ico"

[Setup]
AppId={{15523176-B321-42CE-8256-ABE0A2786B06}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
DefaultDirName={localappdata}\Programs\QuestionnaireTabulator
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=..\release
OutputBaseFilename=PaperTallySetup-{#MyAppVersion}-x64
SetupIconFile=..\assets\{#MyIcon}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
UninstallDisplayIcon={app}\{#MyExe}

[Files]
Source: "..\dist\QuestionnaireTabulator\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\assets\{#MyIcon}"; DestDir: "{app}"; Flags: ignoreversion

[Tasks]
Name: "desktopicon"; Description: "바탕화면에 바로가기 만들기"

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyExe}"; IconFilename: "{app}\{#MyIcon}"
Name: "{userdesktop}\{#MyAppName}"; Filename: "{app}\{#MyExe}"; IconFilename: "{app}\{#MyIcon}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyExe}"; Description: "설문지 집계 실행"; Flags: nowait postinstall skipifsilent

[Code]
const
  SHCNE_UPDATEITEM = $00002000;
  SHCNF_PATHW = $0005;
  SHCNF_FLUSHNOWAIT = $2000;

procedure SHChangeNotify(EventId: Longint; Flags: Cardinal; ItemPath: String; Unused: Longint);
  external 'SHChangeNotify@shell32.dll stdcall';

procedure CurStepChanged(CurStep: TSetupStep);
var
  DesktopShortcut: String;
begin
  if (CurStep = ssPostInstall) and WizardIsTaskSelected('desktopicon') then
  begin
    DesktopShortcut := ExpandConstant('{userdesktop}\{#MyAppName}.lnk');
    if FileExists(DesktopShortcut) then
      SHChangeNotify(SHCNE_UPDATEITEM, SHCNF_PATHW or SHCNF_FLUSHNOWAIT, DesktopShortcut, 0);
  end;
end;
