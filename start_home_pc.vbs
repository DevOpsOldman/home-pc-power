Option Explicit
Dim sh, fso, py, pyExe, script, localScript, installDir, installScript, shareDir, extra, startup, data, code, thisDir, localVbs, desktop, link, ico, parentDir, bootUnc, bootLetter, bootApp
Set sh = CreateObject("Wscript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
parentDir = fso.GetParentFolderName(WScript.ScriptFullName)
localScript = parentDir & "\home_pc_power.py"
installDir = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\home-pc-power")
installScript = installDir & "\home_pc_power.py"
data = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\home-pc-power")
bootUnc = ""
bootLetter = "Z:"
bootApp = "功能管理"
ReadBootstrap sh, fso, data, bootUnc, bootLetter, bootApp
shareDir = bootLetter & "\" & bootApp
startup = False
extra = ""
If WScript.Arguments.Count > 0 Then
  extra = " " & WScript.Arguments(0)
  If WScript.Arguments(0) = "--startup" Then startup = True
End If
script = ""
If fso.FileExists(localScript) And StrComp(parentDir, shareDir, 1) <> 0 Then
  script = localScript
End If
If script = "" Then
  If Not fso.FileExists(installScript) Then
    EnsureLocalProgram sh, fso, installDir, shareDir, bootUnc, bootLetter
  End If
  If fso.FileExists(installScript) Then script = installScript
End If
If script = "" Then
  If Not startup Then MsgBox "本机还没有功能管理。请先连上共享盘 " & shareDir & "，再打开一次，程序会复制到本机。", 48, "功能管理"
  WScript.Quit 1
End If
py = FindPython(sh, fso)
If py = "" Then
  If Not startup Then MsgBox "没有找到 Python。请先安装 Python 3，装到用户目录的 Programs\Python，或安装时勾选 Add python.exe to PATH。", 48, "功能管理"
  WScript.Quit 1
End If
code = sh.Run(py & " -c " & Chr(34) & "import win32api" & Chr(34), 0, True)
If code <> 0 Then
  If startup Then WScript.Quit 1
  pyExe = Replace(py, "pythonw.exe", "python.exe")
  MsgBox "这台电脑还没有 pywin32，开始安装。安装时请稍等。", 64, "功能管理"
  code = sh.Run(pyExe & " -m pip install --user --disable-pip-version-check pywin32", 1, True)
  If code <> 0 Then
    MsgBox "pywin32 没有装上。请打开命令行执行：" & vbCrLf & "python -m pip install pywin32", 48, "功能管理"
    WScript.Quit 1
  End If
End If
If Not fso.FolderExists(data) Then fso.CreateFolder data
thisDir = fso.GetParentFolderName(WScript.ScriptFullName)
If StrComp(thisDir, shareDir, 1) = 0 Then
  localVbs = data & "\start_home_pc.vbs"
  fso.CopyFile WScript.ScriptFullName, localVbs, True
  desktop = sh.SpecialFolders("Desktop") & "\功能管理.lnk"
  Set link = sh.CreateShortcut(desktop)
  If (Not fso.FileExists(desktop)) Or (InStr(1, link.Arguments, shareDir, 1) > 0) Then
    link.TargetPath = "wscript.exe"
    link.Arguments = "//nologo " & Chr(34) & installDir & "\start_home_pc.vbs" & Chr(34)
    link.WorkingDirectory = installDir
    link.WindowStyle = 7
    ico = installDir & "\home-pc.ico"
    If Not fso.FileExists(ico) Then ico = thisDir & "\home-pc.ico"
    If fso.FileExists(ico) Then link.IconLocation = ico
    link.Description = "功能管理"
    link.Save
  End If
End If
sh.CurrentDirectory = data
sh.Run py & " " & Chr(34) & script & Chr(34) & extra, 0, False

Sub ReadBootstrap(sh, fso, data, ByRef bootUnc, ByRef bootLetter, ByRef bootApp)
  Dim path, text, line, lines, i, pos, key, value
  path = data & "\share-boot.ini"
  If Not fso.FileExists(path) Then
    path = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\nas-share-mount\config.json")
    If fso.FileExists(path) Then
      text = ReadUtf8(path)
      ApplyMountJson text, bootUnc, bootLetter, bootApp
    End If
    Exit Sub
  End If
  text = ReadUtf8(path)
  lines = Split(Replace(text, vbCrLf, vbLf), vbLf)
  For i = 0 To UBound(lines)
    line = Trim(lines(i))
    pos = InStr(line, "=")
    If pos > 1 Then
      key = LCase(Trim(Left(line, pos - 1)))
      value = Trim(Mid(line, pos + 1))
      If key = "unc" And value <> "" Then bootUnc = value
      If key = "letter" And value <> "" Then bootLetter = value
      If key = "app_folder" And value <> "" Then bootApp = value
      If key = "app_dir" And value <> "" Then
        If InStr(value, "\") > 0 Then
          bootLetter = Left(value, InStr(value, "\") - 1)
          bootApp = Mid(value, InStr(value, "\") + 1)
        End If
      End If
    End If
  Next
End Sub

Sub ApplyMountJson(text, ByRef bootUnc, ByRef bootLetter, ByRef bootApp)
  Dim host, shareName
  host = JsonString(text, "lan_host")
  shareName = JsonString(text, "lan_share")
  If JsonString(text, "letter") <> "" Then bootLetter = JsonString(text, "letter")
  If JsonString(text, "app_folder") <> "" Then bootApp = JsonString(text, "app_folder")
  If host <> "" And shareName <> "" Then bootUnc = "\\" & host & "\" & shareName
End Sub

Function ReadUtf8(path)
  Dim stream
  Set stream = CreateObject("ADODB.Stream")
  stream.Type = 2
  stream.Charset = "utf-8"
  stream.Open
  stream.LoadFromFile path
  ReadUtf8 = stream.ReadText
  stream.Close
End Function

Function JsonString(text, key)
  Dim startPos, endPos
  JsonString = ""
  startPos = InStr(1, text, Chr(34) & key & Chr(34), 1)
  If startPos = 0 Then Exit Function
  startPos = InStr(startPos, text, ":")
  If startPos = 0 Then Exit Function
  startPos = InStr(startPos, text, Chr(34))
  If startPos = 0 Then Exit Function
  endPos = InStr(startPos + 1, text, Chr(34))
  If endPos = 0 Then Exit Function
  JsonString = Mid(text, startPos + 1, endPos - startPos - 1)
End Function

Sub EnsureLocalProgram(sh, fso, installDir, shareDir, bootUnc, bootLetter)
  Dim shareScript, names, i, src, programs, unc, letter
  shareScript = shareDir & "\home_pc_power.py"
  letter = bootLetter
  If letter = "" Then letter = "Z:"
  If Not fso.FileExists(shareScript) Then
    unc = bootUnc
    If unc <> "" Then
      sh.Run "cmd.exe /c net use " & letter & " " & Chr(34) & unc & Chr(34) & " /persistent:yes < nul", 0, False
      WScript.Sleep 4000
    End If
  End If
  If Not fso.FileExists(shareScript) Then Exit Sub
  programs = fso.GetParentFolderName(installDir)
  If Not fso.FolderExists(programs) Then fso.CreateFolder programs
  If Not fso.FolderExists(installDir) Then fso.CreateFolder installDir
  names = Array("home_pc_power.py", "start_home_pc.vbs", "home-pc.ico", "使用说明.md", "VERSION", "README.md")
  For i = 0 To UBound(names)
    src = shareDir & "\" & names(i)
    If fso.FileExists(src) Then fso.CopyFile src, installDir & "\" & names(i), True
  Next
End Sub

Function FindPython(sh, fso)
  Dim candidates, i, root, folder, exe
  FindPython = ""
  candidates = Array( _
    sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python\Python313\pythonw.exe"), _
    sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe"), _
    sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python\Python311\pythonw.exe"), _
    sh.ExpandEnvironmentStrings("%ProgramFiles%\Python313\pythonw.exe"), _
    sh.ExpandEnvironmentStrings("%ProgramFiles%\Python312\pythonw.exe"), _
    sh.ExpandEnvironmentStrings("%ProgramFiles%\Python311\pythonw.exe") _
  )
  For i = 0 To UBound(candidates)
    If fso.FileExists(candidates(i)) Then
      FindPython = Chr(34) & candidates(i) & Chr(34)
      Exit Function
    End If
  Next
  root = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python")
  If fso.FolderExists(root) Then
    For Each folder In fso.GetFolder(root).SubFolders
      exe = folder.Path & "\pythonw.exe"
      If fso.FileExists(exe) Then
        FindPython = Chr(34) & exe & Chr(34)
        Exit Function
      End If
    Next
  End If
End Function
