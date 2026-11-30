@echo off
rem ================================================================
rem  VIGILANTE del Monitoreo CNE 2027  (revisa cada 2 minutos)
rem  1. Si el programa NO esta abierto           -> lo abre.
rem  2. Si esta abierto pero TRABADO (no late hace mas de 6 min o no
rem     contesta en la pagina)                     -> lo cierra y lo abre.
rem  Todo queda en reportes\vigilante.log
rem ================================================================
chcp 65001 >nul
cd /d "%~dp0"
if not exist "reportes" mkdir "reportes"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0programa\vigilante.ps1" "%~dp0."
exit /b
