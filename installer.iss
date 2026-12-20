#define VersionFile FileOpen(AddBackslash(SourcePath) + "version.txt")
#define AppReleaseVersion Trim(FileRead(VersionFile))
#expr FileClose(VersionFile)

#define BuildDir AddBackslash(SourcePath) + "dist\MajesticLogAnalyzer\"
#if FileExists(BuildDir + "_internal\version.txt")
  #define BundledVersionPath BuildDir + "_internal\version.txt"
#else
  #define BundledVersionPath BuildDir + "version.txt"
#endif
#if !FileExists(BundledVersionPath)
  #error Missing the bundled version.txt. Run PyInstaller before compiling the installer.
#endif
#define BundledVersionFile FileOpen(BundledVersionPath)
#define BundledVersion Trim(FileRead(BundledVersionFile))
#expr FileClose(BundledVersionFile)
#if BundledVersion != AppReleaseVersion
  #expr Error("PyInstaller build version " + BundledVersion + " does not match version.txt (" + AppReleaseVersion + "). Rebuild with PyInstaller before compiling the installer.")
#endif

[Setup]
AppName=Majestic Log Analyzer
AppVersion={#AppReleaseVersion}
AppPublisher=pups284
DefaultDirName={autopf}\Majestic Log Analyzer
DefaultGroupName=Majestic Log Analyzer
UninstallDisplayName=Majestic Log Analyzer
UninstallDisplayIcon={app}\MajesticLogAnalyzer.exe
OutputBaseFilename=MajesticLogAnalyzerSetup
Compression=lzma2
SolidCompression=yes
SetupIconFile=icon.ico
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64compatible
ChangesAssociations=yes

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "uk"; MessagesFile: "compiler:Languages\Ukrainian.isl"

[CustomMessages]
; ─── English ───
en.DataFolder=Data folder (rules, notes)
en.UninstallApp=Uninstall Majestic Log Analyzer
en.AdditionalIcons=Additional icons:
en.DesktopIcon=Create a &desktop shortcut
en.AssocLog=Associate .log files with Majestic Log Analyzer
en.FileAssoc=File associations:

; ─── Русский ───
ru.DataFolder=Папка с данными (rules, notes)
ru.UninstallApp=Удалить Majestic Log Analyzer
ru.AdditionalIcons=Дополнительные ярлыки:
ru.DesktopIcon=Создать ярлык на рабочем столе
ru.AssocLog=Связать файлы .log с Majestic Log Analyzer
ru.FileAssoc=Ассоциация файлов:

; ─── Українська ───
uk.DataFolder=Папка з даними (rules, notes)
uk.UninstallApp=Видалити Majestic Log Analyzer
uk.AdditionalIcons=Додаткові ярлики:
uk.DesktopIcon=Створити ярлик на робочому столі
uk.AssocLog=Пов'язати файли .log з Majestic Log Analyzer
uk.FileAssoc=Асоціація файлів:

[InstallDelete]
Type: filesandordirs; Name: "{app}\*"

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[Files]
Source: "dist\MajesticLogAnalyzer\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs

; Создаём папку data в %APPDATA% заранее
[Dirs]
Name: "{userappdata}\MajesticLogAnalyzer\data"

[Icons]
Name: "{group}\Majestic Log Analyzer"; Filename: "{app}\MajesticLogAnalyzer.exe"
Name: "{group}\{cm:DataFolder}"; Filename: "{userappdata}\MajesticLogAnalyzer\data"
Name: "{group}\{cm:UninstallApp}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Majestic Log Analyzer"; Filename: "{app}\MajesticLogAnalyzer.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "{cm:DesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "assoclog"; Description: "{cm:AssocLog}"; GroupDescription: "{cm:FileAssoc}"

[Registry]
; ProgID нашего типа файла
Root: HKCR; Subkey: "MajesticLogAnalyzer.log"; ValueType: string; ValueName: ""; ValueData: "Majestic Log File"; Flags: uninsdeletekey
Root: HKCR; Subkey: "MajesticLogAnalyzer.log\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\MajesticLogAnalyzer.exe,0"; Flags: uninsdeletekey
Root: HKCR; Subkey: "MajesticLogAnalyzer.log\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\MajesticLogAnalyzer.exe"" ""%1"""; Flags: uninsdeletekey

; Связь расширения .log с ProgID (с флагом uninsdeletevalue, чтобы при удалении отвязать)
Root: HKCR; Subkey: ".log"; ValueType: string; ValueName: ""; ValueData: "MajesticLogAnalyzer.log"; Flags: uninsdeletevalue; Tasks: assoclog
