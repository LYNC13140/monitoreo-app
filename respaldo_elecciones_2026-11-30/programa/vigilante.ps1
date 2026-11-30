# Vigilante del Monitoreo CNE 2027: revisa que el programa este vivo y, si no, lo levanta.
param([string]$raiz)
$ErrorActionPreference = 'SilentlyContinue'
# la carpeta puede llegar con comillas o barra al final ("...PORTABLE\" rompe el parametro): se limpia
$raiz = ($raiz -replace '"', '').TrimEnd('\', '.', ' ')
if (-not $raiz -or -not (Test-Path (Join-Path $raiz 'programa\servidor.py'))) {
  $raiz = Split-Path -Parent $PSScriptRoot          # programa\..  = carpeta del Monitoreo
}
if (-not (Test-Path (Join-Path $raiz 'programa\servidor.py'))) { exit 0 }   # no se sabe donde esta: NO se toca nada
Set-Location $raiz
$log = Join-Path $raiz 'reportes\vigilante.log'
function Anotar($t) { Add-Content -Path $log -Value ("{0}  {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $t) -Encoding UTF8 }

# no reiniciar en bucle: si se abrio hace menos de 4 min, se espera
$marca = Join-Path $raiz 'reportes\vigilante_ultimo.txt'
if (Test-Path $marca) {
  if (((Get-Date) - (Get-Item $marca).LastWriteTime).TotalMinutes -lt 4) { exit 0 }
}

# 1) ¿contesta la pagina?
$contesta = $false
foreach ($p in 80, 8080) {
  try {
    $q = [System.Net.WebRequest]::Create("http://127.0.0.1:$p/tg/ping"); $q.Proxy = $null; $q.Timeout = 8000
    $s = (New-Object IO.StreamReader($q.GetResponse().GetResponseStream())).ReadToEnd()
    if ($s -eq 'ok') { $contesta = $true; break }
  } catch {}
}
# 2) ¿late? (el programa escribe reportes\latido_servidor.json cada 30 s; 6 min sin latir = trabado)
$late = $false
$f = Join-Path $raiz 'reportes\latido_servidor.json'
if (Test-Path $f) { if (((Get-Date) - (Get-Item $f).LastWriteTime).TotalSeconds -lt 360) { $late = $true } }

if ($contesta -or $late) { exit 0 }                 # basta UNA señal de vida para dejarlo tranquilo
# recien abierto (menos de 5 min): todavia esta arrancando, no se toca
$procs0 = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*programa\servidor.py*' }
foreach ($x in $procs0) { if (((Get-Date) - $x.CreationDate).TotalMinutes -lt 5) { exit 0 } }

# 3) ¿esta abierto pero trabado? -> se cierra
$procs = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*programa\servidor.py*' }
if ($procs) {
  Anotar ("TRABADO (contesta={0}, late={1}): el vigilante lo CIERRA y lo vuelve a abrir" -f $contesta, $late)
  foreach ($x in $procs) { Stop-Process -Id $x.ProcessId -Force }
  Start-Sleep -Seconds 3
} else {
  Anotar 'NO ESTABA ABIERTO: el vigilante lo abre'
}
Set-Content -Path $marca -Value (Get-Date) -Encoding UTF8
Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', ('"' + (Join-Path $raiz 'INSTALAR_Y_INICIAR.bat') + '" /rapido') -WorkingDirectory $raiz -WindowStyle Minimized
