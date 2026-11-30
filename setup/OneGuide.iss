; OneGuide setup: installs OneGuide, asks where the listings come from (a Gracenote account, or
; just a ZIP code for TVTV.us) and where to write the guide, then builds it now and every day at 4 AM.
; Build: python -m PyInstaller --noconfirm OneGuide.spec, then
;   "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" setup\OneGuide.iss
; The guide page is the same as Direct Tuner Suite's.

#define AppVersion "1.3"

[Setup]
AppId={{B7E4F2A1-6C3D-4E8B-9F21-3A5D7C0E9B42}
AppName=OneGuide
AppVerName=OneGuide {#AppVersion}
AppVersion={#AppVersion}
AppPublisher=ferrellsl
AppPublisherURL=https://github.com/ferrellsl/OneGuide
DefaultDirName={autopf}\OneGuide
DefaultGroupName=OneGuide
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=admin
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
OutputDir=output
OutputBaseFilename=OneGuide-{#AppVersion}-setup
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
LicenseFile=..\LICENSE
UninstallDisplayIcon={app}\OneGuide.exe

[Files]
Source: "..\dist\OneGuide.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"
Source: "..\README.md"; DestDir: "{app}"
Source: "..\dist\OneGuide.exe"; Flags: dontcopy

[Dirs]
Name: "{commonappdata}\OneGuide"

[Icons]
; The task runs as Windows itself (it can read the protected login file); starting it needs an administrator.
Name: "{group}\Update the TV guide now"; Filename: "powershell.exe"; Parameters: "-NoProfile -WindowStyle Hidden -Command ""Start-Process schtasks.exe -Verb RunAs -WindowStyle Hidden -ArgumentList '/Run /TN \""OneGuide guide update\""'"""
Name: "{group}\TV guide log"; Filename: "{commonappdata}\OneGuide\oneguide.log"
Name: "{group}\TV guide folder"; Filename: "{code:GetGuideFolder}"
Name: "{group}\README"; Filename: "{app}\README.md"
Name: "{group}\Uninstall OneGuide"; Filename: "{uninstallexe}"

[UninstallRun]
Filename: "schtasks.exe"; Parameters: "/Delete /TN ""OneGuide guide update"" /F"; Flags: runhidden; RunOnceId: "RemoveGuideTask"

[UninstallDelete]
Type: files; Name: "{app}\update-guide.cmd"
Type: files; Name: "{commonappdata}\OneGuide\gracenote.json"
Type: filesandordirs; Name: "{commonappdata}\OneGuide\cache"

[Code]
const
  TaskName = 'OneGuide guide update';

var
  GracenotePage: TWizardPage;       // the guide source: Gracenote or TVTV.us
  GnRadio, TvRadio: TNewRadioButton;
  GnEmail: TNewEdit;
  GnPassword: TPasswordEdit;
  TvZip: TNewEdit;
  GnControls, TvControls: array of TControl;
  GracenoteButton: TNewButton;
  GracenoteLink: Integer;
  OutputPage: TInputDirWizardPage;
  LineupText: String;

function DataFolder(): String;
begin
  Result := ExpandConstant('{commonappdata}\OneGuide');
end;

function JsonEscape(const S: String): String;
begin
  Result := S;
  StringChangeEx(Result, '\', '\\', True);
  StringChangeEx(Result, '"', '\"', True);
end;

function GetGuideFolder(Param: String): String;
begin
  Result := OutputPage.Values[0];
end;

// The guide folder an earlier install wrote to (from its update-guide.cmd), or ''.
function EarlierGuideFolder(): String;
var
  Cmd: AnsiString;
  S: String;
  P: Integer;
begin
  Result := '';
  if not LoadStringFromFile(ExpandConstant('{autopf}\OneGuide\update-guide.cmd'), Cmd) then
    Exit;
  S := String(Cmd);
  P := Pos(' -o "', S);
  if P = 0 then Exit;
  S := Copy(S, P + 5, MaxInt);
  P := Pos('"', S);
  if P > 0 then
    Result := ExtractFileDir(Copy(S, 1, P - 1));
end;

// Runs a command hidden and returns its output (stdout and stderr) as text.
function RunCapture(const Exe, Params: String; var Output: String): Integer;
var
  OutFile: String;
  Lines: AnsiString;
begin
  OutFile := ExpandConstant('{tmp}\out.txt');
  if not Exec(ExpandConstant('{cmd}'), '/C ""' + Exe + '" ' + Params + ' > "' + OutFile + '" 2>&1"', '',
              SW_HIDE, ewWaitUntilTerminated, Result) then
    Result := -1;
  Output := '';
  if LoadStringFromFile(OutFile, Lines) then
    Output := Trim(String(Lines));
  DeleteFile(OutFile);
end;

function OneGuideTemp(): String;
begin
  ExtractTemporaryFile('OneGuide.exe');
  Result := ExpandConstant('{tmp}\OneGuide.exe');
end;

// ---------------------------------------------------------------- Gracenote page

procedure GracenoteClick(Sender: TObject);
var
  Code: Integer;
  Aid: String;
begin
  // Gracenote retires affiliate IDs now and then: each click opens the next of the ones we know.
  case GracenoteLink mod 3 of
    0: Aid := 'tribnyc2dl';
    1: Aid := 'orbebb';
  else
    Aid := 'cha';
  end;
  GracenoteLink := GracenoteLink + 1;
  GracenoteButton.Caption := 'Try another link';
  ShellExec('open', 'https://tvlistings.gracenote.com/grid-affiliates.html?aid=' + Aid, '', '', SW_SHOWNORMAL,
    ewNoWait, Code);
end;

// Writes the Gracenote login where only Windows itself and administrators can read it.
procedure SaveLogin(const Path: String; Lock: Boolean);
var
  Code: Integer;
  Lines: TArrayOfString;
begin
  // UTF-8, so a password with accented letters survives (OneGuide reads it with or without a BOM).
  SetArrayLength(Lines, 1);
  Lines[0] := '{"user": "' + JsonEscape(Trim(GnEmail.Text)) + '", "password": "' +
    JsonEscape(GnPassword.Text) + '"}';
  SaveStringsToUTF8File(Path, Lines, False);
  // *S-1-5-18 = SYSTEM, *S-1-5-32-544 = Administrators (names differ by language; SIDs don't)
  if Lock then
    Exec('icacls.exe', '"' + Path + '" /inheritance:r /grant:r *S-1-5-18:F *S-1-5-32-544:F', '', SW_HIDE,
    ewWaitUntilTerminated, Code);
end;

function CheckGracenote(): Boolean;
var
  LoginFile, Output: String;
  Code: Integer;
begin
  Result := False;
  if (Trim(GnEmail.Text) = '') or (GnPassword.Text = '') then
  begin
    MsgBox('Enter your Gracenote user name (your email address) and password.', mbError, MB_OK);
    Exit;
  end;
  LoginFile := ExpandConstant('{tmp}\gracenote.json');
  // Only for this check, deleted straight after: left readable so OneGuide can read it.
  SaveLogin(LoginFile, False);
  WizardForm.NextButton.Enabled := False;
  try
    Code := RunCapture(OneGuideTemp(), '--check-login -q -r 2 -c "' + ExpandConstant('{tmp}\gncache') + '" --login-file "' + LoginFile + '"', Output);
  finally
    WizardForm.NextButton.Enabled := True;
    DeleteFile(LoginFile);
  end;
  if Code = 0 then
  begin
    LineupText := Output;
    Result := True;
  end
  else
  begin
    if Output = '' then Output := 'OneGuide couldn''t reach Gracenote. Check the internet connection.';
    MsgBox('Gracenote didn''t accept that:' + #13#10#13#10 + Output, mbError, MB_OK);
  end;
end;

function IsZip(const S: String): Boolean;
var
  I: Integer;
begin
  Result := Length(S) = 5;
  for I := 1 to Length(S) do
    if (S[I] < '0') or (S[I] > '9') then
      Result := False;
end;

function CheckTvtv(): Boolean;
var
  Output: String;
  Code: Integer;
begin
  Result := False;
  TvZip.Text := Trim(TvZip.Text);
  if not IsZip(TvZip.Text) then
  begin
    MsgBox('Enter your five-digit ZIP code.', mbError, MB_OK);
    Exit;
  end;
  WizardForm.NextButton.Enabled := False;
  try
    Code := RunCapture(OneGuideTemp(), '--check-tvtv -q -r 2 -c "' + ExpandConstant('{tmp}\gncache') + '" --zip ' + TvZip.Text, Output);
  finally
    WizardForm.NextButton.Enabled := True;
  end;
  if Code = 0 then
  begin
    LineupText := Output;
    Result := True;
  end
  else
  begin
    if Output = '' then Output := 'OneGuide couldn''t reach TVTV.us. Check the internet connection.';
    MsgBox(Output, mbError, MB_OK);
  end;
end;

function UseTvtv(): Boolean;
begin
  Result := TvRadio.Checked;
end;

// Only the chosen source's boxes can be typed in.
procedure SourceClick(Sender: TObject);
var
  I: Integer;
begin
  for I := 0 to GetArrayLength(GnControls) - 1 do
    GnControls[I].Enabled := GnRadio.Checked;
  for I := 0 to GetArrayLength(TvControls) - 1 do
    TvControls[I].Enabled := TvRadio.Checked;
end;

function AddText(Parent: TWizardPage; const Caption: String; Left, Top: Integer; Bold: Boolean): TNewStaticText;
begin
  Result := TNewStaticText.Create(Parent);
  Result.Parent := Parent.Surface;
  Result.Caption := Caption;
  Result.Left := Left;
  Result.Top := Top;
  Result.Width := Parent.SurfaceWidth - Left;
  Result.WordWrap := True;
  Result.AutoSize := True;
  if Bold then
    Result.Font.Style := [fsBold];
end;

function AddEdit(Parent: TWizardPage; Left, Top, Width: Integer): TNewEdit;
begin
  Result := TNewEdit.Create(Parent);
  Result.Parent := Parent.Surface;
  Result.Left := Left;
  Result.Top := Top;
  Result.Width := Width;
end;

// The settings of an earlier install's guide task: which source, and its ZIP code.
procedure ReadEarlierGuide(var Tvtv: Boolean; var Zip: String);
var
  Cmd: AnsiString;
  S: String;
  P: Integer;
begin
  Tvtv := False;
  Zip := '';
  if not LoadStringFromFile(ExpandConstant('{autopf}\OneGuide\update-guide.cmd'), Cmd) then
    Exit;
  S := String(Cmd);
  Tvtv := Pos('--source tvtv', S) > 0;
  P := Pos('--zip ', S);
  if P > 0 then
    Zip := Copy(S, P + 6, 5);
  if not IsZip(Zip) then
    Zip := '';
end;

procedure CreateGuidePage();
var
  L, X, Y, EditW: Integer;
  T: TNewStaticText;
  Lbl1, Lbl2, LblZip: TNewStaticText;
  Earlier: Boolean;
  Zip: String;
begin
  GracenotePage := CreateCustomPage(wpWelcome, 'TV guide',
    'Where should the TV listings come from?');
  L := ScaleX(18);
  X := L + ScaleX(110);
  EditW := ScaleX(220);
  Y := 0;

  GnRadio := TNewRadioButton.Create(GracenotePage);
  GnRadio.Parent := GracenotePage.Surface;
  GnRadio.Caption := 'Gracenote (recommended)';
  GnRadio.Font.Style := [fsBold];
  GnRadio.Top := Y;
  GnRadio.Width := GracenotePage.SurfaceWidth;
  GnRadio.Height := ScaleY(17);
  GnRadio.Checked := True;
  GnRadio.OnClick := @SourceClick;
  Y := Y + ScaleY(20);
  T := AddText(GracenotePage, 'The most complete listings: descriptions, images, new/live flags. Needs a free ' +
    'Gracenote account: click Open Gracenote, create one, enter your ZIP code and choose your TV provider (for ' +
    'an antenna: the local broadcast lineup). If the page only shows an error, click again for another link.',
    L, Y, False);
  Y := Y + T.Height + ScaleY(8);
  Lbl1 := AddText(GracenotePage, 'Gracenote email:', L, Y + ScaleY(3), False);
  GnEmail := AddEdit(GracenotePage, X, Y, EditW);
  Y := Y + GnEmail.Height + ScaleY(6);
  Lbl2 := AddText(GracenotePage, 'Password:', L, Y + ScaleY(3), False);
  GnPassword := TPasswordEdit.Create(GracenotePage);
  GnPassword.Parent := GracenotePage.Surface;
  GnPassword.Left := X;
  GnPassword.Top := Y;
  GnPassword.Width := EditW;
  Y := Y + GnPassword.Height + ScaleY(6);
  GracenoteButton := TNewButton.Create(GracenotePage);
  GracenoteButton.Parent := GracenotePage.Surface;
  GracenoteButton.Caption := 'Open Gracenote';
  GracenoteButton.Left := X;
  GracenoteButton.Top := Y;
  GracenoteButton.Width := ScaleX(130);
  GracenoteButton.Height := WizardForm.NextButton.Height;
  GracenoteButton.OnClick := @GracenoteClick;
  Y := Y + GracenoteButton.Height + ScaleY(14);
  SetArrayLength(GnControls, 6);
  GnControls[0] := T; GnControls[1] := Lbl1; GnControls[2] := GnEmail;
  GnControls[3] := Lbl2; GnControls[4] := GnPassword; GnControls[5] := GracenoteButton;

  TvRadio := TNewRadioButton.Create(GracenotePage);
  TvRadio.Parent := GracenotePage.Surface;
  TvRadio.Caption := 'TVTV.us';
  TvRadio.Font.Style := [fsBold];
  TvRadio.Top := Y;
  TvRadio.Width := GracenotePage.SurfaceWidth;
  TvRadio.Height := ScaleY(17);
  TvRadio.OnClick := @SourceClick;
  Y := Y + ScaleY(20);
  T := AddText(GracenotePage, 'No account needed, just your ZIP code. Listings are less complete than ' +
    'Gracenote''s.', L, Y, False);
  Y := Y + T.Height + ScaleY(8);
  LblZip := AddText(GracenotePage, 'ZIP code:', L, Y + ScaleY(3), False);
  TvZip := AddEdit(GracenotePage, X, Y, ScaleX(70));
  TvZip.MaxLength := 5;
  Y := Y + TvZip.Height + ScaleY(14);
  SetArrayLength(TvControls, 3);
  TvControls[0] := T; TvControls[1] := LblZip; TvControls[2] := TvZip;

  AddText(GracenotePage, 'A Gracenote login is saved on this computer so the guide can update every day; only ' +
    'Windows itself and administrators can read it. With Gracenote, TVTV.us fills in on any day Gracenote fails.',
    0, Y, False);

  ReadEarlierGuide(Earlier, Zip);
  TvZip.Text := Zip;
  TvRadio.Checked := Earlier;
  GnRadio.Checked := not Earlier;
  SourceClick(nil);
end;

// ---------------------------------------------------------------- wizard

procedure InitializeWizard();
begin
  CreateGuidePage();
  OutputPage := CreateInputDirPage(GracenotePage.ID, 'Guide file',
    'Where should OneGuide write the guide?',
    'OneGuide writes xmltv.xml in this folder every day. Point your guide software at it: in Kodi''s ' +
    'PVR add-on, NextPVR, Jellyfin, Plex or Channels DVR, choose this XMLTV file. Use a folder on this ' +
    'computer; the daily update runs as Windows itself, which can''t write to network shares.',
    False, '');
  OutputPage.Add('');
  OutputPage.Values[0] := EarlierGuideFolder();
  if OutputPage.Values[0] = '' then
    OutputPage.Values[0] := ExpandConstant('{commonappdata}\OneGuide');
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if CurPageID = GracenotePage.ID then
    if UseTvtv() then
      Result := CheckTvtv()
    else
      Result := CheckGracenote();
  if (CurPageID = OutputPage.ID) and (Copy(OutputPage.Values[0], 1, 2) = '\\') then
  begin
    MsgBox('Choose a folder on this computer. The daily update can''t write to a network share; you can ' +
      'share the folder afterwards so other computers can read the guide.', mbError, MB_OK);
    Result := False;
  end;
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo,
  MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
begin
  Result := MemoDirInfo + NewLine + NewLine + 'Listings:' + NewLine + Space + LineupText + NewLine + NewLine +
    'Guide file:' + NewLine + Space + AddBackslash(OutputPage.Values[0]) + 'xmltv.xml' + NewLine + Space;
  if UseTvtv() then
    Result := Result + 'Built in the background starting now (about a minute), then every day at 4 AM'
  else
    Result := Result + 'Built in the background starting now (the first time takes up to an hour), then every day at 4 AM';
end;

// ---------------------------------------------------------------- install

procedure InstallGuide();
var
  Cmd, Source: String;
  Code: Integer;
begin
  ForceDirectories(OutputPage.Values[0]);
  if UseTvtv() then
  begin
    // No login: don't leave an earlier install's Gracenote password behind.
    DeleteFile(DataFolder() + '\gracenote.json');
    Source := '--source tvtv --zip ' + TvZip.Text;
  end
  else
  begin
    SaveLogin(DataFolder() + '\gracenote.json', True);
    // auto: TVTV.us steps in on a day Gracenote fails, with the account's ZIP code.
    Source := '--login-file "' + DataFolder() + '\gracenote.json" -D';
  end;
  Cmd := '@echo off' + #13#10 +
    'rem Builds the TV guide (OneGuide setup). Runs every day at 4 AM as the task "' + TaskName + '".' + #13#10 +
    'rem Add OneGuide options here, such as -I for local images or --signal; see README.md.' + #13#10 +
    'cd /d "%~dp0"' + #13#10 +
    '"%~dp0OneGuide.exe" ' + Source + ' -c "' + DataFolder() + '\cache" -o "' +
    AddBackslash(OutputPage.Values[0]) + 'xmltv.xml" -A "new live" > "' + DataFolder() + '\oneguide.log" 2>&1' + #13#10;
  SaveStringToFile(ExpandConstant('{app}\update-guide.cmd'), Cmd, False);

  // Daily at 4 AM as SYSTEM (it can read the login file), and catch up after the computer was off.
  Exec('powershell.exe', '-NoProfile -ExecutionPolicy Bypass -Command "' +
    '$a = New-ScheduledTaskAction -Execute ''' + ExpandConstant('{app}\update-guide.cmd') + ''';' +
    '$t = New-ScheduledTaskTrigger -Daily -At 4am;' +
    '$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 2);' +
    'Register-ScheduledTask -TaskName ''' + TaskName + ''' -Action $a -Trigger $t -Settings $s -User SYSTEM -RunLevel Highest -Force"',
    '', SW_HIDE, ewWaitUntilTerminated, Code);

  // The first Gracenote build fetches every series' details and can take half an hour or more,
  // so it runs in the background rather than keep Setup waiting.
  if not Exec('schtasks.exe', '/Run /TN "' + TaskName + '"', '', SW_HIDE, ewWaitUntilTerminated, Code) or (Code <> 0) then
    Exec(ExpandConstant('{app}\update-guide.cmd'), '', ExpandConstant('{app}'), SW_HIDE, ewNoWait, Code);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    WizardForm.StatusLabel.Caption := 'Setting up the daily guide update...';
    InstallGuide();
  end;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpFinished then
    WizardForm.FinishedLabel.Caption := 'OneGuide is building your guide in the background. It will be at ' +
      AddBackslash(OutputPage.Values[0]) + 'xmltv.xml, and is updated every day at 4 AM. Start menu, ' +
      'OneGuide, has the log and an Update now shortcut.';
end;
