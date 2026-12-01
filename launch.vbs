' SnipTool 源码启动器
' 后台启动 snip.pyw（不弹黑框）。只在“从源码运行”时需要，安装版请直接双击 exe。
'
' 查找 pythonw.exe 的顺序：
'   1) 环境变量 SNIPTOOL_PYTHONW
'   2) PATH 里的 pythonw.exe
'   3) %LOCALAPPDATA%\Programs\Python\*\pythonw.exe
'   4) %ProgramFiles%\Python*\pythonw.exe

Option Explicit

Dim fso, sh, base, script, exe, env

Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")

base = fso.GetParentFolderName(WScript.ScriptFullName)
script = base & "\snip.pyw"

If Not fso.FileExists(script) Then
    MsgBox "找不到 snip.pyw，请把本文件放在 snip.pyw 同一目录。", 16, "SnipTool"
    WScript.Quit 1
End If

exe = ""

' 1) 环境变量
env = sh.ExpandEnvironmentStrings("%SNIPTOOL_PYTHONW%")
If env <> "%SNIPTOOL_PYTHONW%" Then
    If fso.FileExists(env) Then exe = env
End If

' 2) PATH
If exe = "" Then exe = OnPath("pythonw.exe")

' 3) 常见安装目录
If exe = "" Then
    Dim roots(1), i
    roots(0) = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Programs\Python"
    roots(1) = sh.ExpandEnvironmentStrings("%ProgramFiles%") & "\Python"
    For i = 0 To 1
        If exe = "" Then
            If fso.FolderExists(roots(i)) Then exe = ScanFolder(roots(i))
        End If
    Next
End If

If exe = "" Then
    MsgBox "没有找到 pythonw.exe。" & vbCrLf & _
           "请先安装 Python 3.11+（含 Pillow），或设置环境变量 SNIPTOOL_PYTHONW 指向它。", _
           16, "SnipTool"
    WScript.Quit 1
End If

sh.CurrentDirectory = base
sh.Run """" & exe & """ """ & script & """", 0, False


Function OnPath(name)
    Dim exec, line
    OnPath = ""
    On Error Resume Next
    Set exec = sh.Exec("cmd /c where " & name)
    If Err.Number = 0 Then
        Do While Not exec.StdOut.AtEndOfStream
            line = Trim(exec.StdOut.ReadLine())
            If line <> "" Then
                If fso.FileExists(line) Then
                    OnPath = line
                    Exit Do
                End If
            End If
        Loop
    End If
    On Error GoTo 0
End Function


Function ScanFolder(root)
    Dim f, cand
    ScanFolder = ""
    On Error Resume Next
    For Each f In fso.GetFolder(root).SubFolders
        cand = f.Path & "\pythonw.exe"
        If fso.FileExists(cand) Then ScanFolder = cand
    Next
    On Error GoTo 0
End Function
