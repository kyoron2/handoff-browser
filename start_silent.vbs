Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
WshShell.Run """" & baseDir & "\.venv\Scripts\pythonw.exe"" """ & baseDir & "\app.py"" --start-minimized", 0, False
