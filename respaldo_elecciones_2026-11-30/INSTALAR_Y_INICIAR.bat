@echo off
chcp 65001 >nul
cd /d "%~dp0"
title MONITOREO TECNICO CNE 2027

rem --- 1. Buscar Python REAL (ignora el atajo falso de Microsoft Store) ---
set "PY="
call :buscar_py
if not defined PY (
 echo No hay Python en esta PC. Instalando Python 3.12 automaticamente, espera...
 winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements
 call :buscar_py
)
if not defined PY (
 echo.
 echo No se pudo instalar Python automaticamente.
 echo Instalalo desde https://www.python.org/downloads/
 echo  ^(marca "Add python.exe to PATH"^) y vuelve a abrir este archivo.
 start "" https://www.python.org/downloads/
 pause
 exit /b
)
echo Python encontrado: %PY%

rem --- 2. Revisar archivos ---
if not exist "programa\servidor.py" ( echo FALTA programa\servidor.py & pause & exit /b )

rem --- modo automatico (lo usa VIGILANTE.bat): sin instalar nada y sin abrir el navegador ---
if /i "%~1"=="/rapido" (
 set "MONITOR_SIN_NAVEGADOR=1"
 goto iniciar
)

rem --- 3. Dependencias ---
%PY% -m pip install --disable-pip-version-check -q google-auth requests zeroconf openpyxl truststore pillow
if errorlevel 1 echo No se pudo instalar google-auth; revisa la conexion a Internet.

rem --- 3b. Cloudflare (camara en vivo del bot, sin dominio) ---
where cloudflared >nul 2>nul
if errorlevel 1 if not exist "%ProgramFiles(x86)%\cloudflared\cloudflared.exe" if not exist "%ProgramFiles%\cloudflared\cloudflared.exe" if not exist "programa\cloudflared.exe" (
 echo Instalando Cloudflare para la camara en vivo del bot, espera...
 winget install -e --id Cloudflare.cloudflared --silent --accept-package-agreements --accept-source-agreements
 if errorlevel 1 (
  echo No se pudo con winget. Descargando cloudflared.exe directamente...
  powershell -NoProfile -Command "try{Invoke-WebRequest -UseBasicParsing 'https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe' -OutFile 'programa\cloudflared.exe'}catch{exit 1}"
 )
)

rem --- 4. Usuarios: se manejan dentro de la pagina (menu Usuarios) ---
:iniciar
echo.
echo Ingreso inicial: usuario admin  /  clave CAMBIAR_ESTA_CLAVE
echo Si el reloj de la PC esta mal, Google NO entrega datos: revisa fecha, hora y zona horaria.
echo.
%PY% programa\servidor.py
set "SALIDA=%errorlevel%"
echo %date% %time% el programa termino con codigo %SALIDA%>> reportes\salidas.log
if /i "%~1"=="/rapido" exit /b
if not "%SALIDA%"=="0" (
 echo.
 echo  *** EL MONITOREO SE CERRO POR UNA FALLA ^(codigo %SALIDA%^). Se vuelve a abrir solo en 10 segundos... ***
 echo  ^(quedo anotado en reportes\falla_grave.log y reportes\salidas.log^)
 timeout /t 10
 goto iniciar
)
pause
exit /b

:buscar_py
py -3 -c "import sys" >nul 2>nul && (set "PY=py -3" & exit /b)
python -c "import sys" >nul 2>nul && (set "PY=python" & exit /b)
for %%V in (313 312 311 310) do (
 if exist "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe" (set "PY="%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"" & exit /b)
 if exist "%ProgramFiles%\Python%%V\python.exe" (set "PY="%ProgramFiles%\Python%%V\python.exe"" & exit /b)
)
exit /b
