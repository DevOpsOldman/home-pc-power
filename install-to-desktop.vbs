Option Explicit
Dim sh, fs, base, label, path, link
Set sh=CreateObject("WScript.Shell")
Set fs=CreateObject("Scripting.FileSystemObject")
base=fs.GetParentFolderName(WScript.ScriptFullName)
label=ChrW(&H529F) & ChrW(&H80FD) & ChrW(&H7BA1) & ChrW(&H7406) & ".lnk"
If Not fs.FileExists(base & "\start_home_pc.vbs") Or Not fs.FileExists(base & "\home-pc.ico") Then WScript.Quit 1
For Each path In Array(base & "\" & label, sh.SpecialFolders("Desktop") & "\" & label)
  Set link=sh.CreateShortcut(path)
  link.TargetPath=sh.ExpandEnvironmentStrings("%SystemRoot%\System32\wscript.exe")
  link.Arguments="//nologo " & Chr(34) & base & "\start_home_pc.vbs" & Chr(34)
  link.WorkingDirectory=base
  link.IconLocation=base & "\home-pc.ico,0"
  link.Save
Next
