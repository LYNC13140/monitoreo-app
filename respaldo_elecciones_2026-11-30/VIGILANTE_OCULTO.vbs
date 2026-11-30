' Abre el vigilante sin mostrar la ventana negra cada 2 minutos
Set sh = CreateObject("WScript.Shell")
carpeta = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
sh.Run """" & carpeta & "\VIGILANTE.bat""", 0, False
