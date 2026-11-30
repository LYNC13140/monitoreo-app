@echo off
chcp 65001 >nul
title Quitar inicio automatico del Monitoreo CNE
schtasks /delete /tn "Monitoreo CNE 2027 - vigilante" /f >nul 2>nul
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Monitoreo CNE 2027.lnk" >nul 2>nul
echo.
echo  [OK] Se quito el inicio automatico y la revision cada 20 minutos.
echo  El monitoreo sigue abierto si ya estaba abierto; se abre a mano con INSTALAR_Y_INICIAR.bat
echo.
pause
