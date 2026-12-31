; Inno Setup 6 Script — JARVIS Tactical Clean HUD v3.5.0 (PT-BR & English)
; Branded Windows Installer (MIT License — MaxFabio Baére)

#define MyAppName "JARVIS Tactical Clean HUD"
#define MyAppVersion "3.5.1"
#define MyAppPublisher "MaxFabio Baére"
#define MyAppExeName "JarvisTacticalClean.exe"

[Setup]
AppId={{8F54E1A2-7D31-4B94-9C1E-4A2B3C4D3500}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppCopyright=Copyright (C) 2027 MaxFabio Baére
DefaultDirName={localappdata}\JarvisTacticalClean
DefaultGroupName={#MyAppName}
LicenseFile=..\LICENSE
OutputDir=..\dist
OutputBaseFilename=Setup_JarvisTacticalClean_v3.5.1
SetupIconFile=..\web\assets\jarvis_tactical.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ShowLanguageDialog=yes

[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"; InfoBeforeFile: "..\packaging\INSTALL_INFO.txt"
Name: "english"; MessagesFile: "compiler:Default.isl"; InfoBeforeFile: "..\packaging\INSTALL_INFO_EN.txt"

[CustomMessages]
brazilianportuguese.DesktopIcon=Criar atalho na Área de Trabalho
brazilianportuguese.AdditionalIcons=Atalhos adicionais:
brazilianportuguese.LaunchApp=Abrir {#MyAppName} agora
english.DesktopIcon=Create a desktop shortcut
english.AdditionalIcons=Additional shortcuts:
english.LaunchApp=Launch {#MyAppName} now

[Tasks]
Name: "desktopicon"; Description: "{cm:DesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\JarvisTacticalClean\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\web\assets\jarvis_tactical.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\jarvis_tactical.ico"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\jarvis_tactical.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchApp}"; Flags: nowait postinstall skipifsilent

[Code]
var
  GeminiPage: TWizardPage;
  GeminiKeyEdit: TNewEdit;
  CommanderEdit: TNewEdit;
  SavedKeyVal: String;
  SavedNameVal: String;

procedure OpenAiStudioClick(Sender: TObject);
var
  ErrCode: Integer;
begin
  ShellExec('open', 'https://aistudio.google.com/apikey', '', '', SW_SHOWNORMAL, ewNoWait, ErrCode);
end;

function JsonEscape(S: String): String;
begin
  Result := S;
  StringChangeEx(Result, '\', '\\', True);
  StringChangeEx(Result, '"', '\"', True);
  StringChangeEx(Result, #13, '', True);
  StringChangeEx(Result, #10, '', True);
end;

function IsEnglish(): Boolean;
begin
  Result := (ActiveLanguage() = 'english');
end;

procedure InitializeWizard();
var
  InfoLabel: TNewStaticText;
  OpenBtn: TNewButton;
  KeyLabel: TNewStaticText;
  NameLabel: TNewStaticText;
  TopPos: Integer;
  PageTitle: String;
  PageSub: String;
  InfoTxt: String;
  BtnTxt: String;
  KeyTxt: String;
  NameTxt: String;
begin
  if IsEnglish() then
  begin
    PageTitle := 'Free Google Gemini Key (Online · 0 MB VRAM)';
    PageSub := 'Create your free key on Google AI Studio (optional — asked only once).';
    InfoTxt :=
      'A free Google Gemini API key unlocks online chat, vision, and 8 ultra-fluid voices with zero GPU usage. ' +
      'It is saved ONLY on your PC (config\local_secrets.json) and will NOT be requested again inside the app. ' +
      'Local AI (Ollama) starts empty and optional so you can choose based on your hardware.';
    BtnTxt := 'Open Google AI Studio (Free Key)';
    KeyTxt := 'Gemini API Key (AIza... — optional):';
    if FileExists(ExpandConstant('{localappdata}\JarvisTacticalClean\config\local_secrets.json')) then
      KeyTxt := 'Gemini API Key (already saved on this PC — leave blank to keep or paste to replace):';
    NameTxt := 'Your display name in the HUD (optional):';
  end
  else
  begin
    PageTitle := 'Chave Gratuita Google Gemini (Online · 0 MB VRAM)';
    PageSub := 'Crie sua chave gratuita no Google AI Studio (opcional — pedida só uma vez).';
    InfoTxt :=
      'A chave gratuita do Google Gemini libera chat, visão e 8 vozes online ultra-fluidas com zero uso de GPU. ' +
      'Ela fica salva SOMENTE no seu PC (config\local_secrets.json) e NÃO será pedida novamente dentro do app. ' +
      'A IA Local (Ollama) começa vazia e opcional para você escolher conforme seu hardware.';
    BtnTxt := 'Abrir Google AI Studio (Criar Chave Grátis)';
    KeyTxt := 'Chave API Gemini (AIza... — opcional):';
    if FileExists(ExpandConstant('{localappdata}\JarvisTacticalClean\config\local_secrets.json')) then
      KeyTxt := 'Chave API Gemini (já salva neste PC — deixe em branco para manter ou cole para trocar):';
    NameTxt := 'Seu nome no comando do HUD (opcional):';
  end;

  GeminiPage := CreateCustomPage(wpInfoBefore, PageTitle, PageSub);

  InfoLabel := TNewStaticText.Create(GeminiPage);
  InfoLabel.Parent := GeminiPage.Surface;
  InfoLabel.Left := 0;
  InfoLabel.Top := 0;
  InfoLabel.Width := GeminiPage.SurfaceWidth;
  InfoLabel.AutoSize := False;
  InfoLabel.Height := ScaleY(60);
  InfoLabel.WordWrap := True;
  InfoLabel.Caption := InfoTxt;

  TopPos := InfoLabel.Top + InfoLabel.Height + ScaleY(8);

  OpenBtn := TNewButton.Create(GeminiPage);
  OpenBtn.Parent := GeminiPage.Surface;
  OpenBtn.Left := 0;
  OpenBtn.Top := TopPos;
  OpenBtn.Width := ScaleX(290);
  OpenBtn.Height := ScaleY(28);
  OpenBtn.Caption := BtnTxt;
  OpenBtn.OnClick := @OpenAiStudioClick;

  TopPos := OpenBtn.Top + OpenBtn.Height + ScaleY(14);

  KeyLabel := TNewStaticText.Create(GeminiPage);
  KeyLabel.Parent := GeminiPage.Surface;
  KeyLabel.Left := 0;
  KeyLabel.Top := TopPos;
  KeyLabel.Caption := KeyTxt;

  GeminiKeyEdit := TNewEdit.Create(GeminiPage);
  GeminiKeyEdit.Parent := GeminiPage.Surface;
  GeminiKeyEdit.Left := 0;
  GeminiKeyEdit.Top := KeyLabel.Top + KeyLabel.Height + ScaleY(4);
  GeminiKeyEdit.Width := GeminiPage.SurfaceWidth;
  GeminiKeyEdit.Text := '';

  TopPos := GeminiKeyEdit.Top + GeminiKeyEdit.Height + ScaleY(14);

  NameLabel := TNewStaticText.Create(GeminiPage);
  NameLabel.Parent := GeminiPage.Surface;
  NameLabel.Left := 0;
  NameLabel.Top := TopPos;
  NameLabel.Caption := NameTxt;

  CommanderEdit := TNewEdit.Create(GeminiPage);
  CommanderEdit.Parent := GeminiPage.Surface;
  CommanderEdit.Left := 0;
  CommanderEdit.Top := NameLabel.Top + NameLabel.Height + ScaleY(4);
  CommanderEdit.Width := GeminiPage.SurfaceWidth;
  CommanderEdit.Text := '';
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  if (GeminiPage <> nil) and (CurPageID = GeminiPage.ID) then
  begin
    SavedKeyVal := Trim(GeminiKeyEdit.Text);
    SavedNameVal := Trim(CommanderEdit.Text);
  end;
  Result := True;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  CfgDir: String;
  AppCfgDir: String;
  SecretsJson: String;
  CfgJson: String;
  KeyVal: String;
  NameVal: String;
  LangVal: String;
begin
  if CurStep = ssPostInstall then
  begin
    CfgDir := ExpandConstant('{localappdata}\JarvisTacticalClean\config');
    ForceDirectories(CfgDir);

    if IsEnglish() then LangVal := 'en' else LangVal := 'pt-BR';

    KeyVal := SavedKeyVal;
    if KeyVal = '' then KeyVal := Trim(GeminiKeyEdit.Text);
    if KeyVal <> '' then
    begin
      SecretsJson := '{"gemini_api_key": "' + JsonEscape(KeyVal) + '"}' + #13#10;
      SaveStringToFile(CfgDir + '\local_secrets.json', SecretsJson, False);
      AppCfgDir := ExpandConstant('{app}\config');
      if CompareText(AppCfgDir, CfgDir) <> 0 then
      begin
        ForceDirectories(AppCfgDir);
        SaveStringToFile(AppCfgDir + '\local_secrets.json', SecretsJson, False);
      end;
    end;

    if not FileExists(CfgDir + '\config.json') then
    begin
      NameVal := SavedNameVal;
      if NameVal = '' then NameVal := Trim(CommanderEdit.Text);
      CfgJson :=
        '{' + #13#10 +
        '  "app_name": "JARVIS Tactical Clean HUD",' + #13#10 +
        '  "version": "3.5.1",' + #13#10 +
        '  "commander_name": "' + JsonEscape(NameVal) + '",' + #13#10 +
        '  "language": "' + LangVal + '",' + #13#10 +
        '  "first_run_completed": false,' + #13#10 +
        '  "ai_mode": "cloud_free",' + #13#10 +
        '  "local_ai_installed": false,' + #13#10 +
        '  "voice_engine": "gemini_charon",' + #13#10 +
        '  "mic_continuous": true,' + #13#10 +
        '  "voice_output_volume": 0.90' + #13#10 +
        '}' + #13#10;
      SaveStringToFile(CfgDir + '\config.json', CfgJson, False);
    end;
  end;
end;
