@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Activar inicio automatico del Monitoreo CNE
echo.
echo  Esto hace que el Monitoreo CNE 2027:
echo   1. Se abra SOLO al encender la PC / iniciar sesion.
echo   2. Se revise cada 2 MINUTOS: si se cerro o se TRABO, se vuelve a abrir solo.
echo.
set "VIG=%~dp0VIGILANTE_OCULTO.vbs"

schtasks /delete /tn "Monitoreo CNE 2027 - vigilante" /f >nul 2>nul
schtasks /create /tn "Monitoreo CNE 2027 - vigilante" /tr "wscript.exe \"%VIG%\"" /sc minute /mo 2 /f >nul
if errorlevel 1 (
 echo  [X] No se pudo crear la revision cada 2 minutos.
) else (
 echo  [OK] Revision cada 2 minutos activada.
)

powershell -NoProfile -ExecutionPolicy Bypass -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup')+'\Monitoreo CNE 2027.lnk');$s.TargetPath='wscript.exe';$s.Arguments='\"%VIG%\"';$s.WorkingDirectory='%~dp0';$s.WindowStyle=7;$s.Save()"
if errorlevel 1 (
 echo  [X] No se pudo crear el inicio automatico.
) else (
 echo  [OK] Inicio automatico al encender la PC activado.
)
echo.
echo  Ahora se revisa una vez...
call "%~dp0VIGILANTE.bat"
echo  Listo. Lo que haga el vigilante queda en reportes\vigilante.log
echo  Para quitarlo: QUITAR_INICIO_AUTOMATICO.bat
echo.
pause
