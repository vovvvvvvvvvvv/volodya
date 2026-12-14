; Inno Setup script for VideoMaker. Compile with ISCC.exe (build_all.bat does it for you).
#define AppName "VideoMaker"
#define AppVersion "1.0"
#define AppPublisher "Your Name"

[Setup]
AppId={{B7E0C1F2-6A43-4B9E-9D55-2C1F5E8A7D10}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=Output
OutputBaseFilename=VideoMaker_Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\VideoMaker.exe

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "Создать ярлык на рабочем столе"; GroupDescription: "Дополнительно:"

[Files]
Source: "dist\VideoMaker\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\VideoMaker.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\VideoMaker.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\VideoMaker.exe"; Description: "Запустить VideoMaker"; Flags: nowait postinstall skipifsilent
