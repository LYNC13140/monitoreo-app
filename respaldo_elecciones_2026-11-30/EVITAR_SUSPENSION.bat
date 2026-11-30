@echo off
chcp 65001 >nul
title Evitar que la PC del Monitoreo se duerma
echo.
echo  Esto cambia la energia de ESTA PC para que NO se duerma ni se suspenda
echo  (enchufada a la corriente), y que al cerrar la tapa (si es laptop) siga encendida.
echo  Asi el Monitoreo no se detiene solo.
echo.
pause
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
powercfg /change disk-timeout-ac 0
powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 0
powercfg /setactive SCHEME_CURRENT
echo.
echo  [OK] Listo: la PC ya no se duerme enchufada, y cerrar la tapa no la apaga.
echo  (La pantalla si puede apagarse: eso no afecta al Monitoreo.)
echo.
pause
