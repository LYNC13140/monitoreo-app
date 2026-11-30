# Respaldo del programa · Monitoreo Técnico CNE 2027 (Guayas)

Copia del programa **tal como quedó funcionando al cierre de las Elecciones del 29/11/2026**
(jornada 06:12 del 29/11 → 16:55 del 30/11). Fecha del respaldo: 30/11/2026.

## Qué hay aquí
- `programa/servidor.py` — servidor web + monitoreo de enlaces, tickets, contingencias, mapa ELEC.
- `programa/telegram_bot.py` — bot de Telegram (operadores, asistentes, supervisores).
- `programa/personal.py`, `reubicaciones.py`, `otrs.py`, `cne_pdf.py`, `puente_usuarios.py` — módulos.
- `programa/templates/` — páginas web (panel, luz, sala, supervisor, operador…).
- `*.bat`, `VIGILANTE*`, `LEEME.txt` — instalador y vigilante para Windows.
- `GUARDIAN_TELEGRAM/` — script de Google para avisar si la PC se cae.
- La app de Telegram (operador, supervisor, mapa ELEC) está en el repositorio `lync13140.github.io`.

## Qué NO está (a propósito, porque este repositorio es PÚBLICO)
- `configuracion/` (token del bot, credenciales de Google, clave de OTRS, ID de la hoja).
- `usuarios/` y `reportes/` (nombres, cédulas, teléfonos, fotos, reportes de campo).
- Se reemplazó en el código: la clave inicial de admin → `CAMBIAR_ESTA_CLAVE`,
  el ID de la hoja de Google → `PONER_ID_DE_LA_HOJA`, la dirección de OTRS → `SERVIDOR-OTRS`
  y las cédulas/teléfonos de los supervisores en `personal.py` → vacío.

El **respaldo COMPLETO** (con datos y configuración) está solo en la PC del monitoreo:
`Escritorio\enlaces de guyas programas\RESPALDO_COMPLETO_ELECCIONES_2026-11-30.zip`.
