Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

appDir = fso.GetParentFolderName(WScript.ScriptFullName)
serverPy = appDir & "\server.py"
pythonExe = "C:\Users\davir\EditorPRO_Engine\venv\Scripts\python.exe"
url = "http://127.0.0.1:8765"

' Verifica silenciosamente se o servidor local ja esta rodando
checkCmd = "powershell -NoProfile -WindowStyle Hidden -Command ""try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 1 " & url & "/status | Out-Null; exit 0 } catch { exit 1 }"""
isUp = sh.Run(checkCmd, 0, True)

If isUp = 0 Then
    sh.Run url, 1, False
Else
    ' Inicia o motor 100% invisivel (WindowStyle = 0) — server.py abre o navegador automaticamente
    sh.Run """" & pythonExe & """ -u """ & serverPy & """", 0, False
End If
