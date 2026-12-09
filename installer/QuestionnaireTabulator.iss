#define MyAppName "설문지 집계"
#define MyAppVersion "0.1.2"
#define MyExe "QuestionnaireTabulator.exe"

[Setup]
AppId={{15523176-B321-42CE-8256-ABE0A2786B06}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
DefaultDirName={localappdata}\Programs\QuestionnaireTabulator
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=..\release
OutputBaseFilename=QuestionnaireTabulatorSetup-x64
SetupIconFile=..\assets\questionnaire.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
UninstallDisplayIcon={app}\{#MyExe}

[Files]
Source: "..\dist\QuestionnaireTabulator\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Tasks]
Name: "desktopicon"; Description: "바탕화면에 바로가기 만들기"

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyExe}"
Name: "{userdesktop}\{#MyAppName}"; Filename: "{app}\{#MyExe}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyExe}"; Description: "설문지 집계 실행"; Flags: nowait postinstall skipifsilent
