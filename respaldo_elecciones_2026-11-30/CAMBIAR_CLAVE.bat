@echo off
cd /d "%~dp0"
echo Esto restablece la clave del usuario admin a CAMBIAR_ESTA_CLAVE (los demas usuarios se mantienen).
pause
set "PY=py -3"
py -3 -c "import sys" >nul 2>nul || set "PY=python"
%PY% -c "import sys;sys.path.insert(0,'programa');import servidor as s;s.organizar_carpeta();u=s.usuarios();u['admin']={'nombre':u.get('admin',{}).get('nombre','Administrador'),'rol':'admin','clave':s.hash_clave('CAMBIAR_ESTA_CLAVE')};s.guardar_json(s.F_USUARIOS,u);print('Listo: admin / CAMBIAR_ESTA_CLAVE')"
pause
