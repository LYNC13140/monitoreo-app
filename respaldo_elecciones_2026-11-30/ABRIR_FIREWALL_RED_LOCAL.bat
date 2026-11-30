@echo off
rem Ejecutar con clic derecho > "Ejecutar como administrador" (solo una vez por PC)
netsh advfirewall firewall add rule name="Monitoreo CNE web" dir=in action=allow protocol=TCP localport=80,8080 profile=private,domain
netsh advfirewall firewall add rule name="Monitoreo CNE nombre (mDNS)" dir=in action=allow protocol=UDP localport=5353 profile=private,domain
pause
