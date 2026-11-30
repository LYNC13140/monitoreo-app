# -*- coding: utf-8 -*-
"""Bot de Telegram para reportes de campo de los recintos (Monitoreo CNE 2027).

Funciona con "long polling": esta PC pregunta a Telegram si hay mensajes nuevos,
asi que NO hace falta abrir puertos ni publicar el Monitoreo en internet.
"""
import os, io, json, re, time, math, threading, urllib.request, urllib.parse, urllib.error, secrets, hmac, hashlib, base64
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


class PantallaVieja(ValueError):
    """Pantalla de la app abierta antes de un cambio de modo: `campos` va en la respuesta JSON (vieja, fin, titulo, texto, modo…)."""
    campos = {}

API = 'https://api.telegram.org'

ESTADOS_CONEXION = [
    ('ok', '✅ Enlace funcionando (sí hay internet)'),
    ('sin', '❌ Sin conexión (no hay internet)'),
    ('lento', '⚠️ Intermitente o muy lento'),
    ('login', '🔑 Hay internet pero no se puede ingresar al sistema'),
]
CORTO_ESTADO = {'ok': '✅ Enlace OK', 'sin': '❌ Sin conexión', 'lento': '⚠️ Intermitente / lento', 'login': '🔑 No ingresa al sistema',
                'error': '⚠️ Conecta con error / lento'}   # 'error' = reportes viejos
CAUSAS = [
    ('luz', '💡 Falta de energía eléctrica'),
    ('noprende', '🔌 El equipo no prende'),
    ('sinsenal', '📡 Equipo encendido pero sin internet'),
    ('cable', '🧵 Cable, antena o fibra dañada'),
    ('inundado', '🌊 Inundación / agua en el área'),
    ('robo', '🚨 Robo o daño del equipo'),
    ('acceso', '🚫 No dejan entrar / recinto cerrado'),
    ('nosabe', '❓ No se sabe la causa'),
]
LUCES = [('apagadas', 'Todas apagadas'), ('rojas', 'Encendidas en rojo o naranja'), ('parpadea', 'Parpadeando'), ('normales', 'Encendidas normal (verde)')]
REINICIO = [('si_sigue', 'Sí, y sigue igual'), ('si_volvio', 'Sí, y VOLVIÓ el internet'), ('no', 'No se ha reiniciado')]
LUZ_DESDE = [('<1h', 'Menos de 1 hora'), ('1-3h', 'Entre 1 y 3 horas'), ('>3h', 'Más de 3 horas'), ('nose', 'No sé')]
NOVEDADES = [
    ('inundado', '🌊 Inundación o lluvia fuerte'),
    ('acceso', '🚫 Problemas para ingresar'),
    ('danos', '🏚️ Daños en el recinto'),
    ('personal', '👥 Falta personal'),
    ('otro', '📝 Otra novedad'),
]
# Para filtros y reportes viejos: todo lo que sea "problema" del recinto
PROBLEMAS = [
    ('luz', '💡 Sin luz'), ('seguridad', '🚓 Sin policía / seguridad'), ('inundado', '🌊 Inundado'), ('noprende', '🔌 Equipo no prende'),
    ('sinsenal', '📡 Equipo sin internet'), ('equipo', '📡 Equipo sin conexión / dañado'), ('cable', '🧵 Cable / antena / fibra'),
    ('robo', '🚨 Robo o daño'), ('acceso', '🚫 No dejan entrar'), ('danos', '🏚️ Daños en el recinto'), ('personal', '👥 Falta personal'),
    ('nosabe', '❓ Causa desconocida'), ('otro', '📝 Otro'), ('llegada', '🛣️ No se pudo llegar al punto'),
    ('sistema', '🖥️ Error del sistema electoral (servidor rechazó)'), ('sinip', '🌐 Sin IP / problema de configuración'),
]
NOMBRE_ESTADO = {**CORTO_ESTADO}
NOMBRE_PROBLEMA = dict(PROBLEMAS)
NOMBRE_CAUSA = dict(CAUSAS)
NOMBRE_LUCES = dict(LUCES)
NOMBRE_REINICIO = dict(REINICIO)
NOMBRE_LUZ_DESDE = dict(LUZ_DESDE)
TIPOS = [
    ('test', '📶 Test de conexión'),
    ('enlace', '🔗 Estado del enlace'),
    ('luz', '💡 Reporte de luz (energía)'),
    ('inundacion', '🌊 Inundación'),
    ('equipo', '🔧 Equipo averiado'),
    ('conexion', '❌ Problemas de conexión'),
]
NOMBRE_TIPO = {**dict(TIPOS), 'menu': '📋 Reporte de visita', 'llegada': '📍 Llegada al recinto', 'prueba': '📶 Prueba de conexión'}
# pasos de cada tipo de reporte (los que no aplican se saltan solos)
FLUJOS = {
    'test':       ['ubicacion', 'foto', 'enlace', 'luz', 'luz_desde', 'causa', 'luces', 'reinicio', 'seguridad', 'novedades', 'comentario'],
    'enlace':     ['ubicacion', 'enlace', 'luz', 'luz_desde', 'causa', 'luces', 'reinicio', 'foto', 'seguridad', 'comentario'],
    'luz':        ['ubicacion', 'luz', 'luz_desde', 'enlace', 'foto', 'seguridad', 'comentario'],
    'inundacion': ['ubicacion', 'inundacion', 'foto', 'enlace', 'luz', 'luz_desde', 'seguridad', 'comentario'],
    'equipo':     ['ubicacion', 'equipo', 'luces', 'reinicio', 'foto', 'enlace', 'luz', 'luz_desde', 'comentario'],
    'conexion':   ['ubicacion', 'foto', 'enlace', 'causa', 'luces', 'reinicio', 'luz', 'luz_desde', 'seguridad', 'comentario'],
}
FOTO_OBLIGATORIA = {'test', 'inundacion', 'equipo', 'conexion'}
INUNDACION = [('poca', 'Poca agua, se puede trabajar'), ('ingreso', 'No se puede ingresar al recinto'),
              ('riesgo', 'El equipo está en riesgo (agua cerca)'), ('mojado', 'El equipo se mojó')]
EQUIPOS = [('router', '📡 Router / Mikrotik / Cisco'), ('ups', '🔋 UPS o regulador'), ('cable', '🧵 Cableado de red'),
           ('antena', '📶 Antena / fibra externa'), ('pc', '💻 Computador / escáner'), ('otro', '🔧 Otro equipo')]
NOMBRE_INUNDACION = dict(INUNDACION)
NOMBRE_EQUIPO = dict(EQUIPOS)
SESION_MAX_SEG = 40 * 60     # un reporte a medias se cancela después de 40 minutos
DUPLICADO_SEG = 15 * 60      # aviso si la misma persona reporta el mismo recinto en menos de 15 min
DISTANCIA_OK_M = 300  # por defecto; se cambia en Configuracion (margen_metros)


def distancia_m(lat1, lon1, lat2, lon2):
    r = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.asin(math.sqrt(a)))


def dist_ref(c_nuevo, c_orig, lat, lon):
    """📍 Recinto con CONTINGENCIA (reubicado): vale estar en el lugar NUEVO o en la escuela ORIGINAL.
    Devuelve (distancia_al_más_cercano, 'nuevo'|'original'|'', punto_usado). c_* son (lat, lon) o None."""
    d1 = distancia_m(c_nuevo[0], c_nuevo[1], lat, lon) if c_nuevo else None
    d2 = distancia_m(c_orig[0], c_orig[1], lat, lon) if c_orig else None
    if d2 is not None and (d1 is None or d2 < d1):
        return d2, 'original', c_orig
    return d1, ('nuevo' if c_orig else ''), c_nuevo


def etq_ref(ref, destino=''):
    """Texto del reporte: dónde marcó su ubicación un recinto con contingencia."""
    if ref == 'nuevo':
        return f"en {destino or 'el lugar de contingencia'} (contingencia)"
    if ref == 'original':
        return 'en su escuela original'
    return ''


def nombre_propio(t):
    menores = {'de', 'del', 'la', 'las', 'los', 'y', 'e'}
    pal = str(t or '').strip().split()
    return ' '.join(w.lower() if i and w.lower() in menores else w[:1].upper() + w[1:].lower() for i, w in enumerate(pal))


def parse_coord(txt):
    try:
        a, b = str(txt).replace(',', '.').split(';')
        return float(a), float(b)
    except Exception:
        return None


def resolver_prueba(l):
    """👥 Las pruebas de conexión de UN equipo (operador i + asistente i) para UNA prueba: cuenta UNA sola.
    · Gana la PRIMERA que salió bien (ok/ya), la mande el operador o el asistente; las demás no se cuentan dos veces ni la pisan.
    · Si ninguna salió bien, vale la última (como siempre).
    · Devuelve {'ganador', 'antes' (lo anterior), 'tambien' (lo que mandó la PAREJA después), 'fallo_previo' (fallos de la pareja antes del OK)}."""
    l = sorted(l, key=lambda x: (str(x.get('fecha', '')), x.get('id') if isinstance(x.get('id'), int) else 0))
    if not l:
        return None
    oks = [x for x in l if x.get('test_msg') in ('ok', 'ya')]
    if oks:
        g = oks[0]
        i = l.index(g)
        antes, despues = l[:i], l[i + 1:]
    else:
        g, antes, despues = l[-1], l[:-1], []
    mio = str(g.get('chat_id'))
    return {'ganador': g, 'antes': antes, 'tambien': [x for x in despues if str(x.get('chat_id')) != mio],
            'fallo_previo': [x for x in antes if str(x.get('chat_id')) != mio and oks]}


def credito_prueba(x):
    """Quién hizo una prueba: {'nombre', 'rol', 'hora', 'ok'}."""
    return {'nombre': nombre_propio(x.get('reportante', '')), 'rol': str(x.get('rol', '') or 'operador').lower(), 'hora': str(x.get('fecha', ''))[11:16],
            'ok': x.get('test_msg') in ('ok', 'ya'), 'resultado': x.get('test_msg', '')}


class Bot:
    def __init__(self, base, cfg, buscar_recinto, leer_json, guardar_json, personal=None, buscar_nombre=None, d_reportes=None, d_fotos=None, estado_grupo=None, cda=None):
        self.cda = cda                          # código de CDA -> código de recinto
        self.estado_grupo = estado_grupo        # [grupos] -> [{codigo, recinto, hace, campo}]
        self.buscar_nombre = buscar_nombre      # texto -> [ {codigo, recinto, canton, grupo} ]
        self.personal = personal
        self.base = Path(base)
        self.cfg = cfg
        self.buscar = buscar_recinto          # codigo -> dict o None
        self.leer_json, self.guardar_json = leer_json, guardar_json
        self.f_reg = self.base / 'telegram_registros.json'
        self.d_rep = Path(d_reportes) if d_reportes else self.base
        self.f_rep = self.d_rep / 'reportes_campo.json'
        self.d_fotos = Path(d_fotos) if d_fotos else self.base / 'fotos_campo'
        self.d_fotos.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.sesiones = {}       # chat_id -> estado de la conversacion
        self.estado = {'activo': False, 'usuario_bot': '', 'error': 'Sin token configurado', 'ultimo': ''}
        self.token_en_uso = ''
        self.offset = 0
        threading.Thread(target=self._bucle, daemon=True).start()

    def guardar_dia(self, rep):
        """reportes/por_dia/AAAA-MM-DD_reportes_campo.csv : lo que llegó cada día, para abrir en Excel."""
        import csv
        d = self.d_rep / 'por_dia'
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{rep['fecha'][:10]}_reportes_campo.csv"
        nuevo = not f.exists()
        with open(f, 'a', newline='', encoding='utf-8-sig') as fh:
            w = csv.writer(fh, delimiter=';')
            if nuevo:
                w.writerow(['#', 'Hora', 'Tipo de reporte', 'Inundación', 'Equipo averiado', 'Código', 'Recinto', 'Cantón', 'Grupo', 'Reportante', 'Rol', 'Teléfono', 'Enlace', 'Monitoreo decía', '¿Coincide?',
                            'Luz', 'Sin luz desde', 'Causa', 'Luces del equipo', 'Reinicio', 'Seguridad', 'Problemas', 'Comentario',
                            'Distancia al recinto (m)', 'Lejos', 'Remoto', 'Foto'])
            w.writerow([rep.get('id'), rep['fecha'][11:], NOMBRE_TIPO.get(rep.get('tipo'), ''), NOMBRE_INUNDACION.get(rep.get('inundacion'), ''),
                        NOMBRE_EQUIPO.get(rep.get('equipo'), ''), rep.get('codigo'), rep.get('recinto'), rep.get('canton'), rep.get('grupo'),
                        nombre_propio(rep.get('reportante', '')), rep.get('rol', ''), rep.get('telefono', ''), CORTO_ESTADO.get(rep.get('conexion'), ''),
                        rep.get('estado_hoja', ''), {True: 'Sí', False: 'NO'}.get(rep.get('coincide_hoja'), ''),
                        {'si': 'Sí', 'no': 'NO'}.get(rep.get('luz'), ''), NOMBRE_LUZ_DESDE.get(rep.get('luz_desde'), ''), NOMBRE_CAUSA.get(rep.get('causa'), ''),
                        NOMBRE_LUCES.get(rep.get('luces'), ''), NOMBRE_REINICIO.get(rep.get('reinicio'), ''), {'si': 'Sí', 'no': 'NO'}.get(rep.get('seguridad'), ''),
                        ', '.join(NOMBRE_PROBLEMA.get(n, n) for n in (rep.get('problemas') or rep.get('novedades', []))), rep.get('comentario', '') + (' | Otro: ' + rep['otro'] if rep.get('otro') else ''),
                        '' if rep.get('distancia_m') is None else rep.get('distancia_m'), 'Sí' if rep.get('lejos') else '', 'Sí' if rep.get('remoto') else '',
                        ('fotos/' + rep['foto']) if rep.get('foto') else ''])

    def margen(self):
        try:
            return max(50, int(self.cfg().get('margen_metros') or DISTANCIA_OK_M))   # estándar 300 m (se puede cambiar en Configuración)
        except Exception:
            return DISTANCIA_OK_M

    # ------------------------------------------------------------ datos
    def registros(self):
        """Un solo diccionario en memoria para todos los hilos (si alguien cambia el archivo, se vuelve a leer)."""
        try:
            mt = self.f_reg.stat().st_mtime if self.f_reg.exists() else 0
        except Exception:
            mt = 0
        c = self.__dict__.get('_regs_cache')
        if c is None or mt != self.__dict__.get('_regs_mt'):
            c = self.leer_json(self.f_reg, {})
            self._regs_cache, self._regs_mt = c, mt
        return c

    def guardar_registros(self, r):
        with self.lock:
            c = self.__dict__.get('_regs_cache')
            if c is not None and r is not c:      # otro hilo tenía una copia: mezclar sobre la compartida
                c.update(r)
                for k in [k for k in c if k not in r and k in self.__dict__.get('_regs_borrar', set())]:
                    c.pop(k, None)
                r = c
            self.guardar_json(self.f_reg, r)
            self._regs_cache = r
            try:
                self._regs_mt = self.f_reg.stat().st_mtime
            except Exception:
                pass

    def reportes(self):
        return self.leer_json(self.f_rep, [])

    def agregar_reporte(self, rep, dia=True):
        with self.lock:
            lista = self.leer_json(self.f_rep, [])
            rep['id'] = (max([x.get('id', 0) for x in lista]) + 1) if lista else 1
            lista.append(rep)
            self.guardar_json(self.f_rep, lista)
        if dia:
            try:
                self.guardar_dia(rep)
            except Exception:
                pass
        return rep['id']

    # ------------------------------------------------------------ API Telegram
    _ritmo_lock = threading.Lock()
    _ultimo_envio = [0.0]
    _en_cola = [0]          # mensajes esperando turno para salir (si hay muchos, Telegram está saturado)
    _espaciado = [0.04]     # 25 mensajes por segundo (Telegram permite ~30, se deja margen); si Telegram pide calma (429), se ajusta solo

    # ------------------------------------------------------------ 🛣️ rutas a Telegram (el MISMO bot): directa y de respaldo
    _api_i = [0]
    _api_fallas = [0]
    _api_desde = [0.0]

    def _api_rutas(self):
        """Directa (api.telegram.org) + rutas de respaldo: un reenviador propio (p. ej. Cloudflare Worker) que llega a Telegram
        cuando la red de la PC bloquea o corta a Telegram. Se ponen en configuracion/telegram_respaldo.txt (una por línea)
        o en la configuración «telegram_api_respaldo»."""
        r = [API, 'directo:' + API]                            # 1) por el proxy de Windows (como siempre)  2) directo, SIN el proxy de la red
        try:
            extra = self.cfg().get('telegram_api_respaldo') or []
            r += [extra] if isinstance(extra, str) else list(extra)
        except Exception:
            pass
        try:
            f = self.base.parent / 'configuracion' / 'telegram_respaldo.txt'
            if f.exists():
                r += [x.strip() for x in f.read_text(encoding='utf-8').splitlines() if x.strip().startswith(('https://', 'gas:https://'))]
        except Exception:
            pass
        return list(dict.fromkeys(x.rstrip('/') for x in r if x))

    def _api_ruta(self):
        rutas = self._api_rutas()
        i = self._api_i[0] if self._api_i[0] < len(rutas) else 0
        if i and time.time() - self._api_desde[0] > 600:     # cada 10 min se vuelve a probar la ruta de siempre
            i = self._api_i[0] = 0
            self._api_fallas[0] = 0
        return rutas[i]

    def _api(self):
        r = self._api_ruta()
        return r[8:] if r.startswith('directo:') else r

    def _tg(self, cola):
        """URL completa a Telegram. Por el puente de respaldo NO va «/bot…» (algunos filtros de red cortan ese patrón):
        bot<token>/<metodo> → <puente>/m/<token>/<metodo> · file/bot<token>/<ruta> → <puente>/f/<token>/<ruta>"""
        base = self._api()
        if base == API:
            return f'{base}/{cola}'
        if base.startswith('gas:'):                       # 🟢 puente por Google Apps Script
            return base + '#' + cola
        if cola.startswith('file/bot'):
            return f'{base}/f/{cola[8:]}'
        if cola.startswith('bot'):
            return f'{base}/m/{cola[3:]}'
        return f'{base}/{cola}'

    def _por_google(self, url, datos, timeout):
        """Llamada a Telegram a través del puente de Google (Apps Script). url = gas:<exec>|<clave>#bot<token>/<metodo>"""
        dest, cola = url[4:].split('#', 1)
        exec_url, _, clave = dest.partition('|')
        cuerpo = json.dumps({'k': clave, 'p': cola, 'b': datos or {}}).encode('utf-8')
        r = urllib.request.Request(exec_url, data=cuerpo, headers={'Content-Type': 'application/json'})
        with self._abrir(r, timeout + 15) as f:
            data = f.read()
        return 200, data

    def _api_sin_proxy(self):
        return self._api_ruta().startswith('directo:')

    def _abrir(self, req, timeout):
        """urlopen que respeta la ruta elegida: si es «directo», no usa el proxy de la red."""
        if self._api_sin_proxy():
            return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout)
        return urllib.request.urlopen(req, timeout=timeout)

    def _api_fallo(self, e):
        rutas = self._api_rutas()
        if len(rutas) < 2:
            return
        self._api_fallas[0] += 1
        if self._api_fallas[0] >= 2:
            self._api_i[0] = (self._api_i[0] + 1) % len(rutas)
            self._api_fallas[0] = 0
            self._api_desde[0] = time.time()
            nom = ('DIRECTO (sin el proxy de la red) ' if rutas[self._api_i[0]].startswith('directo:') else '') + rutas[self._api_i[0]].split('//')[-1]
            self.log(f'TELEGRAM: la ruta anterior falla ({str(e)[:80]}) → ahora por {nom}')

    def _llamar(self, metodo, datos=None, timeout=40, intento=0):
        token = self.token_en_uso
        url = self._tg(f'bot{token}/{metodo}')
        body = json.dumps(datos or {}).encode('utf-8')
        pago = metodo in ('sendMessage', 'sendPhoto', 'sendDocument') and self._pago_activo()
        if pago and datos is not None:
            datos = {**datos, 'allow_paid_broadcast': True}      # Telegram cobra Stars por lo que pase de 30/s
            body = json.dumps(datos).encode('utf-8')
        if metodo in ('sendMessage', 'sendPhoto', 'editMessageText', 'sendDocument') and not pago:   # Telegram admite ~30 mensajes por segundo
            self._en_cola[0] += 1
            try:
                with self._ritmo_lock:        # turno en orden de llegada (justo para todos): se reserva la hora de salida
                    turno = max(time.time(), self._ultimo_envio[0] + self._espaciado[0])
                    if turno - time.time() > 5:        # ⏰ el reloj de la PC se movió hacia atrás: no quedarse esperando horas
                        turno = time.time()
                    self._ultimo_envio[0] = turno
                espera = turno - time.time()
                if espera > 0:
                    time.sleep(espera)
            finally:
                self._en_cola[0] -= 1
        req = urllib.request.Request(url, data=body, headers={'Content-Type': 'application/json'}) if not url.startswith('gas:') else None
        t0_ = time.time()
        try:
            rr = self._por_google(url, datos, timeout) if url.startswith('gas:') else self._http_post(url, body, timeout)
            if rr is None:
                with self._abrir(req, timeout) as r:
                    res = json.load(r)
            else:
                st_, data_ = rr
                if st_ != 200:
                    raise urllib.error.HTTPError(url, st_, 'HTTP %s' % st_, {}, io.BytesIO(data_))
                res = json.loads(data_.decode('utf-8'))
            if metodo != 'getUpdates' and time.time() - t0_ > 5:
                self.log(f"TELEGRAM LENTO: {metodo} tardó {time.time() - t0_:.1f} s (internet / proxy lento)")
        except urllib.error.HTTPError as e:
            if e.code in (400, 403) and pago:
                try:
                    desc = e.read().decode('utf-8', 'replace')
                except Exception:
                    desc = ''
                if any(k in desc.lower() for k in ('paid', 'star', 'broadcast', 'balance')):
                    self._pago_falla[0] = time.time()
                    self.log('ENVÍO PAGADO rechazado por Telegram (¿sin saldo de Stars?): se vuelve al modo normal de 30/s por 30 min')
                    d2 = {k: v for k, v in (datos or {}).items() if k != 'allow_paid_broadcast'}
                    return self._llamar(metodo, d2, timeout, intento + 1)
                raise urllib.error.HTTPError(url, e.code, desc[:200], {}, io.BytesIO(desc.encode()))
            if e.code == 429 and intento < 3:        # demasiados mensajes: esperar lo que pide Telegram y reintentar
                self._espaciado[0] = min(0.07, self._espaciado[0] * 1.2)
                try:
                    ra = json.loads(e.read().decode()).get('parameters', {}).get('retry_after', 2)
                except Exception:
                    ra = 2
                time.sleep(min(float(ra), 15))
                return self._llamar(metodo, datos, timeout, intento + 1)
            if e.code in (502, 503, 504, 520, 521, 522, 524):
                self._api_fallo(e)
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            self._api_fallo(e)
            raise
        self._api_fallas[0] = 0
        if not res.get('ok'):
            raise RuntimeError(res.get('description', 'error de Telegram'))
        if pago:
            self._pago_ok[0] = time.time()
        if self._espaciado[0] > 0.04:
            self._espaciado[0] = max(0.04, self._espaciado[0] * 0.98)
        return res['result']

    _pago_ok = [0.0]
    _pago_falla = [0.0]

    def _pago_activo(self):
        """Envío masivo pagado (opción de Configuración). Si Telegram lo rechaza (sin saldo de Stars), se apaga solo 30 min."""
        try:
            return bool(self.cfg().get('telegram_pago')) and time.time() - self._pago_falla[0] > 1800
        except Exception:
            return False

    def _http_post(self, url, body, timeout):
        """Conexión que se mantiene abierta por hilo (no se abre una conexión segura nueva en cada mensaje: con miles
        de usuarios es lo que más tarda). Respeta el proxy de Windows. Si algo no cuadra, devuelve None y se usa el método de siempre."""
        if self.__dict__.get('_ka_off', 0) >= 5:
            return None
        import http.client, ssl, socket as _so
        pu = urllib.parse.urlsplit(url)
        tl = self._tl
        sin_px = self._api_sin_proxy() and 'api.telegram.org' in (pu.netloc or '')
        clave = (pu.scheme, pu.netloc, sin_px)
        conn = getattr(tl, 'conn', None)
        if conn is None or getattr(tl, 'conn_clave', None) != clave:
            try:
                px = None if sin_px or urllib.request.proxy_bypass(pu.hostname or '') else urllib.request.getproxies().get(pu.scheme)
            except Exception:
                px = None
            if px and '@' in px:
                return None                       # proxy con usuario y clave: mejor el método de siempre
            if pu.scheme == 'https':
                ctx = ssl.create_default_context()
                if px:
                    pp = urllib.parse.urlsplit(px if '://' in px else 'http://' + px)
                    conn = http.client.HTTPSConnection(pp.hostname, pp.port or 8080, timeout=timeout, context=ctx)
                    conn.set_tunnel(pu.hostname, pu.port or 443)
                else:
                    conn = http.client.HTTPSConnection(pu.hostname, pu.port or 443, timeout=timeout, context=ctx)
            else:
                if px:
                    return None
                conn = http.client.HTTPConnection(pu.hostname, pu.port or 80, timeout=timeout)
            tl.conn, tl.conn_clave = conn, clave
        conn.timeout = timeout
        if conn.sock is not None:
            try:
                conn.sock.settimeout(timeout)
            except Exception:
                pass
        ruta = pu.path + ('?' + pu.query if pu.query else '')
        for k in range(2):
            try:
                conn.request('POST', ruta, body=body, headers={'Content-Type': 'application/json', 'Connection': 'keep-alive'})
                r = conn.getresponse()
                return r.status, r.read()
            except (http.client.RemoteDisconnected, BrokenPipeError, ConnectionResetError, http.client.CannotSendRequest, http.client.ResponseNotReady):
                conn.close()                      # la conexión vieja se cerró: se abre otra y se reintenta una vez
                if k == 1:
                    tl.conn = None
                    return None
            except _so.timeout:
                conn.close(); tl.conn = None
                raise
            except (ssl.SSLError, OSError, http.client.HTTPException):
                conn.close(); tl.conn = None
                self._ka_off = self.__dict__.get('_ka_off', 0) + 1
                if self._ka_off >= 5:
                    self.log('Conexión persistente con Telegram desactivada (se usa el método normal)')
                return None
        return None

    def enviar(self, chat, texto, teclado=None, inline=None):
        self.bitacora_act(chat, 'out', texto)
        fz = getattr(self._tl, 'fusion', None)
        if fz and fz['chat'] == chat and fz.get('texto') is not None and teclado is None and len(fz['texto']) + len(texto) < 3800:
            # respuesta a un botón: en vez de "editar el mensaje + mandar otro", se edita UNA vez con todo (la mitad de mensajes)
            previo = fz.pop('texto')
            self._editar_real(chat, fz['msg'], previo + '\n\n' + texto, inline)
            return {'message_id': fz['msg']}
        if fz and fz['chat'] == chat and fz.get('texto') is not None:
            self._flush_fusion()
        d = {'chat_id': chat, 'text': texto, 'parse_mode': 'HTML', 'disable_web_page_preview': True}
        if inline is not None:
            d['reply_markup'] = {'inline_keyboard': inline}
        elif teclado is not None:
            d['reply_markup'] = teclado
        for intento in range(3):                 # si la conexión está lenta, se reintenta (antes el mensaje se perdía sin avisar)
            try:
                return self._llamar('sendMessage', d, 20 + intento * 10)
            except urllib.error.HTTPError as e:
                if e.code in (400, 403):         # mensaje inválido o el usuario bloqueó al bot: no tiene sentido reintentar
                    self.log(f'ERROR enviando a {chat}: HTTP {e.code}')
                    return None
            except Exception as e:
                if intento == 2:
                    self.log(f'ERROR enviando a {chat} tras 3 intentos: {e!r} → queda en la bandeja de salida')
                    self.a_bandeja(d)
            time.sleep(2 + intento * 3)
        return None

    _tl = threading.local()

    def editar(self, chat, msg_id, texto, inline=None):
        self.bitacora_act(chat, 'out', '✏️ ' + str(texto))
        fz = getattr(self._tl, 'fusion', None)
        if fz and fz['chat'] == chat and fz['msg'] == msg_id and inline is None:
            if fz.get('texto') is not None:          # dos ediciones seguidas del mismo mensaje: vale la última
                fz['texto'] = texto
            else:
                fz['texto'] = texto
            return
        return self._editar_real(chat, msg_id, texto, inline)

    def _flush_fusion(self):
        fz = getattr(self._tl, 'fusion', None)
        if fz and fz.get('texto') is not None:
            self._editar_real(fz['chat'], fz['msg'], fz.pop('texto'))

    def _editar_real(self, chat, msg_id, texto, inline=None):
        d = {'chat_id': chat, 'message_id': msg_id, 'text': texto, 'parse_mode': 'HTML'}
        if inline is not None:
            d['reply_markup'] = {'inline_keyboard': inline}
        try:
            self._llamar('editMessageText', d, 20)
        except Exception:
            pass

    def enviar_foto(self, chat, ruta, texto):
        self.bitacora_act(chat, 'out', '🖼️ ' + str(texto))
        token = self.token_en_uso
        limite = secrets.token_hex(8)
        datos = Path(ruta).read_bytes()
        partes = [f'--{limite}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{chat}\r\n'.encode(),
                  f'--{limite}\r\nContent-Disposition: form-data; name="caption"\r\n\r\n{texto[:1000]}\r\n'.encode('utf-8'),
                  f'--{limite}\r\nContent-Disposition: form-data; name="parse_mode"\r\n\r\nHTML\r\n'.encode(),
                  f'--{limite}\r\nContent-Disposition: form-data; name="photo"; filename="foto.jpg"\r\nContent-Type: image/jpeg\r\n\r\n'.encode(),
                  datos, f'\r\n--{limite}--\r\n'.encode()]
        req = urllib.request.Request(self._tg(f'bot{token}/sendPhoto'), data=b''.join(partes),
                                     headers={'Content-Type': f'multipart/form-data; boundary={limite}'})
        try:
            self._abrir(req, 40).read()
            return True
        except Exception:
            return self.enviar(chat, texto) is not None

    def enviar_documento(self, chat, nombre, datos, texto=''):
        self.bitacora_act(chat, 'out', f'📄 {nombre} ' + str(texto))
        limite = secrets.token_hex(8)
        partes = [f'--{limite}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{chat}\r\n'.encode(),
                  f'--{limite}\r\nContent-Disposition: form-data; name="caption"\r\n\r\n{texto[:1000]}\r\n'.encode('utf-8'),
                  f'--{limite}\r\nContent-Disposition: form-data; name="parse_mode"\r\n\r\nHTML\r\n'.encode(),
                  f'--{limite}\r\nContent-Disposition: form-data; name="document"; filename="{nombre}"\r\n'
                  'Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet\r\n\r\n'.encode(),
                  datos, f'\r\n--{limite}--\r\n'.encode()]
        req = urllib.request.Request(self._tg(f'bot{self.token_en_uso}/sendDocument'), data=b''.join(partes),
                                     headers={'Content-Type': f'multipart/form-data; boundary={limite}'})
        try:
            self._abrir(req, 120).read()
            return True
        except Exception as e:
            self.log(f'ERROR enviando documento a {chat}: {e!r}')
            return False

    def bajar_foto(self, file_id, nombre):
        info = self._llamar('getFile', {'file_id': file_id}, 20)
        url = self._tg(f"file/bot{self.token_en_uso}/{info['file_path']}")
        destino = self.d_fotos / nombre
        destino.parent.mkdir(parents=True, exist_ok=True)
        with self._abrir(url, 60) as r:
            destino.write_bytes(r.read())
        return nombre

    # ------------------------------------------------------------ bitácora
    def log(self, texto):
        """reportes/bot_registro.log: cada mensaje y cada error, para revisar qué pasó."""
        try:
            f = self.d_rep / 'bot_registro.log'
            if f.exists() and f.stat().st_size > 3_000_000:
                f.replace(f.with_name('bot_registro_anterior.log'))
            with open(f, 'a', encoding='utf-8') as fh:
                fh.write(time.strftime('%Y-%m-%d %H:%M:%S') + '  ' + texto.replace('\n', ' | ')[:400] + '\n')
        except Exception:
            pass

    # ------------------------------------------------------------ bucle
    def _bucle(self):
        while True:
            try:
                self._ciclo()
            except Exception as e:  # nunca dejar que el bot se detenga
                self.estado.update(activo=False, error='Error interno del bot: ' + str(e)[:120])
                self.log('ERROR bucle: ' + repr(e))
                time.sleep(5)

    # ------------------------------------------------------------ muchos usuarios a la vez
    HILOS = 32      # hilos para atender mensajes a la vez (la mayor parte del tiempo esperan a Telegram)

    def _encolar(self, u):
        chat = (u.get('message') or u.get('callback_query', {}).get('message') or {}).get('chat', {}).get('id')
        if '_pool' not in self.__dict__:
            self._pool = ThreadPoolExecutor(self.HILOS, thread_name_prefix='bot')
            self._pool_acc = ThreadPoolExecutor(6, thread_name_prefix='accion')
            self._colas, self._activos, self._qlock = {}, set(), threading.Lock()
        if chat and (u.get('callback_query') or (u.get('message') or {}).get('chat', {}).get('type', 'private') == 'private'):
            m_ = u.get('message') or {}
            u['_recibido'] = time.time()      # al instante: "escribiendo…" aunque haya fila de espera
            self._pool_acc.submit(self._accion, chat, 'upload_photo' if (m_.get('photo') or m_.get('document')) else 'typing')
        with self._qlock:
            self._pend = self.__dict__.get('_pend', 0) + 1
            self._colas.setdefault(chat, deque()).append(u)
            if chat in self._activos:
                return
            self._activos.add(chat)
        self._pool.submit(self._drenar, chat)

    def _drenar(self, chat):
        while True:
            with self._qlock:
                q = self._colas.get(chat)
                if not q:
                    self._activos.discard(chat)
                    self._colas.pop(chat, None)
                    return
                u = q.popleft()
                self._pend = max(0, self.__dict__.get('_pend', 1) - 1)
            self.bitacora_act(chat, 'in', self.resumen_update(u))
            try:
                self._procesar_con_espera(chat, u)
            except Exception as e:
                self.bitacora_act(chat, 'error', f'{e!r}')
                self.log(f'ERROR procesando mensaje de {chat}: {e!r}')
                if chat:
                    self.sesiones.pop(chat, None)
                    self.enviar(chat, '⚠️ Ocurrió un error y se canceló el reporte. Pulsa 📝 Nuevo reporte para empezar otra vez.', self.teclado_menu(chat))
                self.estado['error_mensaje'] = 'Error procesando mensaje: ' + str(e)[:120]

    def cola_pendiente(self):
        return sum(len(q) for q in self.__dict__.get('_colas', {}).values())

    # ------------------------------------------------------------ fuera de línea
    MIN_FUERA_SEG = 180

    def revisar_fuera_de_linea(self):
        """Compara con el último latido: si el programa o internet estuvieron caídos más de 3 min, lo registra y avisa."""
        ahora = time.time()
        f = self.d_rep / 'latido.json'
        if not hasattr(self, '_latido'):
            self._latido = (self.leer_json(f, {}) or {}).get('ts') or ahora
            self._latido_escrito = 0
        prev, self._latido = self._latido, ahora
        if ahora - self._latido_escrito > 60:
            self._latido_escrito = ahora
            try:
                self.guardar_json(f, {'ts': ahora, 'hora': time.strftime('%Y-%m-%d %H:%M:%S')})
            except Exception:
                pass
        if ahora - prev < self.MIN_FUERA_SEG:
            return None
        ev = {'desde': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(prev)), 'hasta': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ahora)),
              'minutos': round((ahora - prev) / 60), 't_desde': prev, 't_hasta': ahora}
        self.log(f"SISTEMA FUERA DE LÍNEA de {ev['desde']} a {ev['hasta']} ({ev['minutos']} min)")
        try:
            with self.lock:
                l = self.leer_json(self.d_rep / 'fuera_de_linea.json', [])
                l.append({k: ev[k] for k in ('desde', 'hasta', 'minutos')})
                self.guardar_json(self.d_rep / 'fuera_de_linea.json', l[-200:])
        except Exception:
            pass
        txt = (f"🔌 <b>El sistema de monitoreo estuvo FUERA DE LÍNEA</b>\nDesde {ev['desde'][11:16]} ({ev['desde'][:10]}) hasta {ev['hasta'][11:16]} · "
               f"<b>{self.duracion(ev['minutos'])}</b>.\nLos mensajes enviados en ese tiempo no se procesaron; ya está otra vez en línea ✅.")
        for k, v in list(self.registros().items()):
            if v.get('estado') == 'aprobado' and (v.get('avisos') or (v.get('supervisor') and not v.get('grupo_sup'))):
                try:
                    self.enviar(int(k), txt)
                except Exception:
                    pass
        return ev

    def duracion(self, minutos):
        return f'{minutos // 60} h {minutos % 60} min' if minutos >= 60 else f'{minutos} min'

    def mensaje_viejo(self, u, ev, avisados):
        """Un mensaje que llegó mientras el sistema estaba apagado: no se procesa, se le explica a la persona."""
        m = u.get('message')
        if not m or m.get('date', 0) >= ev['t_hasta'] - 5:
            return False
        chat = m.get('chat', {}).get('id')
        if chat and chat not in avisados:
            avisados.add(chat)
            self.sesiones.pop(chat, None)
            hora = time.strftime('%H:%M', time.localtime(m.get('date', 0)))
            self.enviar(chat, f"⚠️ <b>El sistema estuvo fuera de línea</b> desde las {ev['desde'][11:16]} hasta las {ev['hasta'][11:16]}.\n"
                              f"Tu mensaje de las {hora} llegó mientras estaba apagado y <b>no se procesó</b>.\n"
                              "✅ Ya estamos en línea: escriba <b>reiniciar</b> y vuelva a hacerlo.", self.teclado_menu(chat))
        self.log(f"mensaje viejo (fuera de línea) de {chat} ignorado")
        return True

    def _ciclo(self):
        token = (self.cfg().get('telegram_token') or '').strip()
        if not token:
            self.estado.update(activo=False, usuario_bot='', error='Sin token configurado')
            self.token_en_uso = ''
            time.sleep(5)
            return
        if token != self.token_en_uso:
            self.token_en_uso = token
            self.offset = 0
            try:
                yo = self._llamar('getMe', timeout=15)
                try:
                    self._llamar('deleteWebhook', {'drop_pending_updates': False}, 15)
                except Exception:
                    pass
                self.estado.update(activo=True, usuario_bot=yo.get('username', ''), error='', conectado_desde=time.strftime('%Y-%m-%d %H:%M:%S'))
                self._llamar('setMyCommands', {'commands': [
                    {'command': 'start', 'description': '🏠 Menú principal'},
                    {'command': 'reiniciar', 'description': '🔄 Si algo no responde o no ve el menú nuevo'},
                    {'command': 'ayuda', 'description': 'ℹ️ Cómo usar el bot'}]}, 15)
                self.log(f"Conectado como @{yo.get('username', '')}")
            except Exception as e:
                self.estado.update(activo=False, error='Token inválido o sin internet: ' + str(e)[:120])
                self.log('ERROR al conectar: ' + str(e)[:200])
                time.sleep(20)
                self.token_en_uso = ''
                return
        try:
            updates = self._llamar('getUpdates', {'offset': self.offset, 'timeout': 10,
                                                  'allowed_updates': ['message', 'edited_message', 'callback_query']}, 25)
            self.estado.update(activo=True, error='', ultimo=time.strftime('%Y-%m-%d %H:%M:%S'))
            try:
                self.vaciar_bandeja()
            except Exception as e:
                self.log(f'ERROR vaciando la bandeja de salida: {e!r}')
            caida = self.revisar_fuera_de_linea()
            try:
                self.reintentar_avisos()
            except Exception as e:
                self.log(f'ERROR reintentando avisos: {e!r}')
            avisados = set()
            for u in updates:
                self.offset = u['update_id'] + 1
                if caida and self.mensaje_viejo(u, caida, avisados):
                    continue
                self.estado['mensajes'] = self.estado.get('mensajes', 0) + 1
                self.estado['ultimo_mensaje'] = time.strftime('%Y-%m-%d %H:%M:%S')
                self._encolar(u)
        except urllib.error.HTTPError as e:
            if e.code == 409:
                self.estado.update(activo=False, error='El bot está abierto en otra PC o programa (solo puede funcionar en uno a la vez).')
            elif e.code == 401:
                self.estado.update(activo=False, error='Token inválido: revísalo en Configuración.')
            else:
                self.estado.update(activo=False, error=f'Telegram respondió HTTP {e.code}')
            self.log(f'ERROR HTTP {e.code} en getUpdates')
            time.sleep(10)
        except Exception as e:
            self.estado.update(activo=False, error='Sin conexión con Telegram: ' + str(e)[:100])
            self.log('ERROR conexión: ' + str(e)[:200])
            time.sleep(8)

    # ------------------------------------------------------------ conversación
    def teclado_menu(self, chat=None):
        # 🛰️ Centro de Reportes: botones en cuadrícula, como una app
        filas = [[{'text': '🚨 Incidencias'}, {'text': '🔗 Enlaces'}], [{'text': '📷 Evidencias'}, {'text': '📊 Reportes'}],
                 [{'text': '📤 Enviar reporte'}], [{'text': '🏠 Panel'}, {'text': '⚙️ Configuración'}]]
        r = self.registros().get(str(chat), {}) if chat else {}
        if r.get('supervisor'):
            filas.insert(2, [{'text': '📊 Estado de mi grupo' if r.get('grupo_sup') else '📊 Estado general (todo Guayas)'}])
        return {'keyboard': filas, 'resize_keyboard': True, 'is_persistent': True}

    def preguntar(self, chat, texto, opciones, prefijo, columnas=1, s=None):
        if s is not None and s.get('cabecera'):
            texto = s.pop('cabecera') + '\n\n' + texto
        filas, fila = [], []
        for k, t in opciones:
            fila.append({'text': t, 'callback_data': f'{prefijo}:{k}'})
            if len(fila) == columnas:
                filas.append(fila); fila = []
        if fila:
            filas.append(fila)
        extra = getattr(self._tl, 'extra_fila', None)
        if extra:
            filas.append(extra)
            self._tl.extra_fila = None
        filas.append([{'text': '❌ Cancelar reporte', 'callback_data': 'x:cancelar'}])
        return self.enviar(chat, texto, inline=filas)

    def procesar(self, u):
        if 'callback_query' in u:
            q = u['callback_query']
            self.log(f"botón {q.get('message', {}).get('chat', {}).get('id')}: {q.get('data', '')}")
            return self.boton(q)
        m = u.get('message') or {}
        chat = m.get('chat', {}).get('id')
        if not chat or m.get('chat', {}).get('type') != 'private':
            return
        txt = (m.get('text') or '').strip()
        tipo = 'texto' if txt else 'foto' if m.get('photo') else 'ubicación' if m.get('location') else 'contacto' if m.get('contact') else 'documento' if m.get('document') else 'otro'
        self.log(f"mensaje {chat} ({tipo}): {txt[:80]}")
        regs = self.registros()
        r = regs.get(str(chat))
        if self.atender_bloqueado(chat, (m.get('contact') or {}).get('phone_number') or (r or {}).get('telefono', ''), m):
            return
        if r is None or r.get('estado') in ('registrando', 'pendiente'):
            return self.registro(chat, m, txt, regs)
        if r.get('estado') == 'bloqueado':
            return self.enviar(chat, '⛔ Tu usuario no está autorizado para enviar reportes. Contáctate con tu supervisor.', {'remove_keyboard': True})
        t = txt.lower()
        s = self.sesiones.get(chat)
        if s and time.time() - s.get('inicio', time.time()) > self.limite_sesion(s):
            self.sesiones.pop(chat, None)
            s = None
            self.enviar(chat, '⌛ El reporte anterior se canceló porque pasaron más de 40 minutos. Empieza uno nuevo.')
        if t in ('/cancelar', 'cancelar', '❌ cancelar'):
            self.sesiones.pop(chat, None)
            return self.enviar(chat, 'Reporte cancelado. No se guardó nada.', self.teclado_menu(chat))
        if t in ('/start', '/ayuda', 'ayuda', 'ℹ️ ayuda', '/menu', 'menu', 'menú'):
            if not self.verificar_vigente(chat, r, regs):
                return
            return self.enviar(chat, self.texto_ayuda(r), self.teclado_menu(chat))
        if t in ('/misreportes', '📋 mis reportes', 'mis reportes'):
            return self.mis_reportes(chat)
        if t in ('📊 estado de mi grupo', '/migrupo', '📊 estado general (todo guayas)', '/estado') and r.get('supervisor'):
            return self.estado_de_grupo(chat, r)
        if t in ('/reportar', '📝 nuevo reporte', 'reportar', 'nuevo reporte'):
            if not self.verificar_vigente(chat, r, regs):
                return
            return self.iniciar_reporte(chat, r)
        if not s:
            return self.enviar(chat, self.txt_usa_menu(chat, r, 'un recinto'), self.teclado_menu(chat))
        paso = s['paso']
        if paso == 'codigo':
            return self.paso_codigo(chat, r, s, txt)
        if paso == 'ubicacion':
            return self.paso_ubicacion(chat, s, m)
        if paso == 'foto':
            return self.paso_foto(chat, s, m, txt)
        if paso == 'comentario':
            if s.get('comentario_obligatorio') and t in ('sin comentario', '/saltar', ''):
                return self.enviar(chat, '✍️ En este caso el comentario es <b>obligatorio</b>: explica brevemente qué pasa.')
            if not txt:
                return self.enviar(chat, '✍️ Escribe el comentario como texto, o pulsa <b>Sin comentario</b>.')
            s['comentario'] = '' if t in ('sin comentario', '/saltar') else txt[:600]
            return self.siguiente(chat, s)
        return self.enviar(chat, '👆 Responde con los <b>botones</b> del mensaje anterior, o escribe /cancelar.')

    def texto_ayuda(self, r):
        sup = r.get('supervisor')
        return (f"Hola <b>{nombre_propio(r.get('nombre', ''))}</b> 👋\n\n"
                "<b>📝 Nuevo reporte</b> — eliges " + ("la escuela (código, código de CDA o nombre)" if sup else "tu escuela")
                + " y qué quieres reportar:\n" + '\n'.join('   ' + t for _, t in TIPOS) + "\n"
                + ("" if sup else "Debes estar en la institución: te pediré tu <b>ubicación</b> y una <b>foto</b>.\n")
                + "Según lo que elijas te pregunto lo necesario: enlace, luz, causa, luces del equipo, reinicio, seguridad y comentario.\n\n"
                  "<b>📋 Mis reportes</b> — tus últimos reportes.\n"
                + ("<b>📊 Estado de mi grupo</b> — los recintos de tu grupo que están caídos.\n" if sup and r.get('grupo_sup') else '')
                + "\nEn cualquier momento escribe /cancelar.")

    def iniciar_reporte(self, chat, r):
        remoto = bool(r.get('supervisor'))
        s = {'paso': 'codigo', 'novedades': [], 'remoto': remoto, 'inicio': time.time()}
        self.sesiones[chat] = s
        mios = r.get('recintos') or []
        if mios:
            filas = []
            for cod in mios[:10]:
                rec = self.buscar(cod) or {}
                filas.append([{'text': f"🏫 {cod} · {(rec.get('localidad') or rec.get('recinto') or '')[:70]}", 'callback_data': 'mr:' + cod}])
            if remoto:
                filas.append([{'text': '🔎 Otro recinto (escribir código o nombre)', 'callback_data': 'mr:otro'}])
            filas.append([{'text': '❌ Cancelar', 'callback_data': 'x:cancelar'}])
            return self.enviar(chat, '📝 <b>Nuevo reporte</b>\n🏫 ¿De qué <b>escuela</b> es el reporte?', inline=filas)
        if remoto:
            return self.enviar(chat, '📝 <b>Nuevo reporte</b>\n🏫 Escribe el <b>código del recinto</b> (ej. 8188), el código de CDA escrito así: <b>CDA 522</b> o parte del <b>nombre de la escuela</b>:')
        self.sesiones.pop(chat, None)
        return self.enviar(chat, '⚠️ No tienes recintos asignados en la lista. Contáctate con tu supervisor.', self.teclado_menu(chat))

    def paso_codigo(self, chat, r, s, txt):
        if not s.get('remoto'):
            return self.enviar(chat, '👆 Elige tu recinto con los <b>botones</b>. Solo puedes reportar los recintos que tienes asignados.')
        tx = txt.strip()
        if tx.upper().startswith('CDA') and tx[3:].strip().isdigit() and self.cda:   # "CDA 522" → su recinto
            otro = self.cda(tx[3:].strip())
            rec = self.buscar(otro) if otro else None
            if not rec:
                return self.enviar(chat, f'❓ No encontré el CDA {tx[3:].strip()}. Revísalo (o /cancelar).')
            return self.elegir_recinto(chat, r, s, otro, rec, None)
        cod = tx if tx.isdigit() else ''
        if not cod and len(txt.strip()) >= 3 and self.buscar_nombre:
            res = self.buscar_nombre(txt.strip())[:8]
            if not res:
                return self.enviar(chat, '❓ No encontré escuelas con ese nombre. Prueba con otra palabra o escribe el código (o /cancelar).')
            filas = [[{'text': f"🏫 {x['codigo']} · {x['recinto'][:70]} ({x.get('canton', '')[:14]})", 'callback_data': 'mr:' + x['codigo']}] for x in res]
            filas.append([{'text': '❌ Cancelar', 'callback_data': 'x:cancelar'}])
            return self.enviar(chat, f'🔎 Encontré estas escuelas{" (primeras 8: escribe algo más específico)" if len(res) == 8 else ""}. Elige una:', inline=filas)
        if cod and self.cda and False:   # ya no se ofrecen dos escuelas: manda el código de recinto
            otro = self.cda(cod)
            r1, r2 = self.buscar(cod), (self.buscar(otro) if otro and otro != cod else None)
            if r1 and r2 and r1.get('codigo') == cod:
                filas = [[{'text': f"🏫 Recinto {cod} · {(r1.get('localidad') or r1.get('recinto') or '')[:70]}", 'callback_data': 'mr:' + cod}],
                         [{'text': f"🏫 CDA {cod} → recinto {otro} · {(r2.get('localidad') or r2.get('recinto') or '')[:70]}", 'callback_data': 'mr:' + otro}],
                         [{'text': '❌ Cancelar', 'callback_data': 'x:cancelar'}]]
                return self.enviar(chat, f'🔎 El número <b>{cod}</b> puede ser un <b>código de recinto</b> o un <b>código de CDA</b>. ¿Cuál es?', inline=filas)
        rec = self.buscar(cod) if cod else None
        if not rec:
            return self.enviar(chat, '❓ No encontré ese código (ni como recinto ni como CDA). Revísalo, o escribe parte del nombre de la escuela (o /cancelar).')
        return self.elegir_recinto(chat, r, s, cod, rec, None)

    def elegir_recinto(self, chat, r, s, cod, rec, msg):
        if rec.get('codigo') and rec['codigo'] != cod:   # escribió el código de CDA: usar el de recinto
            s['nota_cda'] = f"ℹ️ El código {cod} es de CDA → recinto {rec['codigo']}\n"
            cod = rec['codigo']
        s.pop('cabecera', None)
        if s.get('remoto') and r.get('grupo_sup'):
            mis_grupos = str(r.get('grupo_sup')).split(' / ')
            if (rec.get('grupo') or '') not in mis_grupos:
                txt = self.rechazo(f"<b>{cod} · {rec.get('localidad') or rec.get('recinto', '')}</b> no es una unidad educativa de tu grupo ({', '.join(mis_grupos)}).",
                                   'solo puedes reportar las escuelas de tu grupo: escribe otro código o nombre, o /cancelar.')
                return self.editar(chat, msg, txt) if msg else self.enviar(chat, txt)
        self.fijar_recinto(s, cod, rec, r)
        fuera = ''
        hoja = {'FALLO': '🔴 En el monitoreo figura <b>CAÍDO (FALLO)</b>', 'ACTIVO': '🟢 En el monitoreo figura <b>ACTIVO</b>'}.get(s.get('estado_hoja'), '⚪ Sin estado en el monitoreo')
        texto = s.pop('nota_cda', '') + f"🏫 <b>{cod} · {s['recinto']}</b>\n{s['provincia']} · {s['canton']}\n{hoja}{fuera}"
        if msg:
            self.editar(chat, msg, '🏫 Escuela elegida: <b>' + cod + '</b>')
        s['cabecera'] = texto
        return self.decidir_punto(chat, r, s, cod)

    def pedir_tipo(self, chat, s):
        s['paso'] = 'tipo'
        return self.preguntar(chat, '📋 ¿Qué quieres <b>reportar</b>?', TIPOS, 'tp', 1, s)

    # ---------- motor de pasos: según el tipo, pregunta solo lo que aplica
    def aplica(self, s, paso):
        tipo, cx, causa = s.get('tipo'), s.get('conexion'), s.get('causa')
        if paso == 'ubicacion':
            return not s.get('remoto')
        if paso == 'luz_desde':
            return s.get('luz') == 'no'
        if paso == 'causa':
            return bool(cx) and cx != 'ok'
        if paso == 'luces':
            return tipo == 'equipo' or causa in ('noprende', 'sinsenal', 'nosabe', 'luz')
        if paso == 'reinicio':
            if s.get('luces') == 'apagadas' and s.get('luz') == 'no':
                return False      # sin luz y equipo apagado: no tiene sentido reiniciar
            return tipo == 'equipo' or causa in ('noprende', 'sinsenal', 'nosabe', 'cable', 'inundado', 'luz')
        if paso == 'luz':
            return 'luz' not in s
        return True

    def siguiente(self, chat, s):
        flujo = FLUJOS.get(s.get('tipo'), FLUJOS['test'])
        while s.get('i', 0) < len(flujo):
            paso = flujo[s['i']]
            s['i'] = s.get('i', 0) + 1
            if self.aplica(s, paso):
                return getattr(self, 'pedir_' + paso)(chat, s)
        return self.pedir_confirmacion(chat, s)

    def volver_a(self, chat, s, paso):
        flujo = FLUJOS.get(s.get('tipo'), FLUJOS['test'])
        s['i'] = flujo.index(paso) if paso in flujo else s.get('i', 0)
        return self.siguiente(chat, s)

    def pedir_inundacion(self, chat, s):
        s['paso'] = 'inundacion'
        return self.preguntar(chat, '🌊 ¿Cómo está la <b>inundación</b>?', INUNDACION, 'in')

    def pedir_equipo(self, chat, s):
        s['paso'] = 'equipo'
        return self.preguntar(chat, '🔧 ¿Qué <b>equipo</b> está averiado?', EQUIPOS, 'eq')

    def pedir_luz_desde(self, chat, s):
        s['paso'] = 'luz_desde'
        return self.preguntar(chat, '🕯️ ¿Desde hace cuánto <b>no hay luz</b>?', LUZ_DESDE, 'ld', 2)

    def pedir_luces(self, chat, s):
        s['paso'] = 'luces'
        return self.preguntar(chat, '🔦 ¿Cómo están las <b>luces del equipo</b> (router / Mikrotik / Cisco)?', LUCES, 'lc')

    def pedir_reinicio(self, chat, s):
        s['paso'] = 'reinicio'
        return self.preguntar(chat, '🔄 ¿Se <b>reinició el equipo</b> (apagar 30 segundos y volver a prender)?', REINICIO, 'rn')

    def paso_ubicacion(self, chat, s, m):
        loc = m.get('location')
        if not loc:
            return self.enviar(chat, '📍 La ubicación es <b>obligatoria</b>. Pulsa el botón <b>📍 Enviar mi ubicación</b> (con el GPS encendido).', self.teclado_ubicacion())
        if m.get('forward_origin') or m.get('forward_date') or m.get('venue'):
            return self.enviar(chat, '⚠️ Envía tu ubicación <b>actual</b> con el botón. No se aceptan ubicaciones reenviadas ni elegidas en el mapa.', self.teclado_ubicacion())
        if loc.get('horizontal_accuracy') and loc['horizontal_accuracy'] > 1500:
            return self.enviar(chat, f"📡 La ubicación es muy imprecisa (±{int(loc['horizontal_accuracy'])} m). Activa el GPS, sal a un lugar abierto y envíala otra vez.", self.teclado_ubicacion())
        s['lat'], s['lon'] = loc['latitude'], loc['longitude']
        s['precision_m'] = loc.get('horizontal_accuracy')
        c = parse_coord(s.get('coordenadas'))
        s['distancia_m'], s['punto_ref'], _ = dist_ref(c, parse_coord(s.get('coordenadas_orig')), s['lat'], s['lon']) if c else (None, '', None)
        d = s['distancia_m']
        if d is not None and d > self.margen() and not s.get('aviso_lejos'):
            s['aviso_lejos'] = True
            return self.preguntar(chat, f"🚩 Estás a <b>{d/1000:.1f} km</b> del recinto (se permite hasta {self.margen()} m).\n"
                                        'Acércate a la institución y envía otra vez tu ubicación, o continúa igual (el reporte quedará marcado como <b>LEJOS DEL RECINTO</b>).',
                                  [('otra', '📍 Enviar otra vez'), ('seguir', '➡️ Continuar igual')], 'ub', 2)
        return self.siguiente(chat, s)

    def paso_foto(self, chat, s, m, txt):
        if self.foto_opcional(s) and txt.lower() in ('sin foto', '/sinfoto'):
            s['foto_id'] = ''
            return self.siguiente(chat, s)
        if m.get('forward_origin') or m.get('forward_date'):
            return self.enviar(chat, '⚠️ No se aceptan fotos <b>reenviadas</b>. Toma la foto ahora con la cámara 📷.')
        fotos = m.get('photo')
        if not fotos:
            if m.get('document'):
                return self.enviar(chat, '⚠️ Envíala como <b>foto</b>, no como archivo. Usa el clip 📎 → <b>Cámara</b>.')
            return self.enviar(chat, '📷 Falta la <b>foto del test de conexión</b>. Tómala ahora con la cámara (clip 📎 → Cámara).')
        mejor = max(fotos, key=lambda f: f.get('file_size', 0) or f.get('width', 0))
        if (mejor.get('width') or 0) * (mejor.get('height') or 0) and (mejor.get('width') or 0) < 320:
            return self.enviar(chat, '⚠️ La foto es muy pequeña para leerla. Envíala otra vez con buena calidad.')
        s['foto_id'] = mejor['file_id']
        s['foto_hora'] = m.get('date')
        s['foto_texto'] = (m.get('caption') or '')[:300]
        return self.siguiente(chat, s)

    def foto_opcional(self, s):
        return s.get('remoto') or s.get('tipo') not in FOTO_OBLIGATORIA

    def pedir_enlace(self, chat, s):
        s['paso'] = 'enlace'
        op = [x for x in ESTADOS_CONEXION if x[0] != 'ok'] if s.get('tipo') == 'conexion' else ESTADOS_CONEXION
        pre = 'Según el test, ¿' if s.get('tipo') in ('test', 'conexion') else '¿'
        return self.preguntar(chat, f'📶 {pre}<b>funciona el enlace</b> (internet) del recinto?', op, 'cx')

    def pedir_luz(self, chat, s):
        s['paso'] = 'luz'
        return self.preguntar(chat, '💡 ¿Hay <b>energía eléctrica</b> (luz) en el recinto?', [('si', '💡 Sí hay luz'), ('no', '🕯️ No hay luz')], 'lz', 2)

    def pedir_causa(self, chat, s):
        s['paso'] = 'causa'
        sug = '\n(Dijiste que no hay luz: si esa es la causa, elige 💡)' if s.get('luz') == 'no' else ''
        return self.preguntar(chat, '🔍 ¿Cuál es la <b>causa principal</b> de que el enlace no funcione?' + sug, CAUSAS, 'ca')

    def pedir_seguridad(self, chat, s):
        s['paso'] = 'seguridad'
        return self.preguntar(chat, '🚓 ¿Hay <b>policía o seguridad</b> en el recinto en este momento?', [('si', '✅ Sí hay'), ('no', '❌ No hay')], 'sg', 2)

    def pedir_novedades(self, chat, s):
        s['paso'] = 'novedades'
        return self.enviar(chat, '📌 ¿Hay <b>otras novedades</b>? Marca todas las que apliquen y pulsa <b>Listo</b>:', inline=self.botones_novedades(s))

    def botones_novedades(self, s):
        filas = [[{'text': ('☑️ ' if k in s['novedades'] else '⬜ ') + t, 'callback_data': 'nv:' + k}] for k, t in NOVEDADES]
        filas.append([{'text': 'Ninguna', 'callback_data': 'nv:ninguna'}, {'text': '✅ Listo', 'callback_data': 'nv:listo'}])
        return filas

    def pedir_comentario(self, chat, s):
        s['paso'] = 'comentario'
        s['comentario_obligatorio'] = (s.get('causa') == 'nosabe' or 'otro' in s['novedades'] or s.get('conexion') == 'login'
                                       or s.get('equipo') == 'otro' or s.get('tipo') == 'equipo')
        if s['comentario_obligatorio']:
            return self.enviar(chat, '✍️ Escribe un <b>comentario</b> explicando qué pasa (obligatorio en este caso):', {'remove_keyboard': True})
        return self.enviar(chat, '✍️ ¿Algún <b>comentario</b>? Escríbelo, o pulsa <b>Sin comentario</b>.',
                           {'keyboard': [[{'text': 'Sin comentario'}], [{'text': 'cancelar'}]], 'resize_keyboard': True, 'one_time_keyboard': True})

    def pedir_confirmacion(self, chat, s):
        s['paso'] = 'enviar'
        return self.enviar(chat, '🧾 <b>Revisa tu reporte</b>\n\n' + self.resumen(s) + '\n\n¿Todo correcto? ¿Lo envío?',
                           inline=[[{'text': '📤 Enviar reporte', 'callback_data': 'env:si'}], [{'text': '❌ Cancelar', 'callback_data': 'env:no'}]])

    def boton(self, q):
        chat = q['message']['chat']['id']
        msg = q['message']['message_id']
        data = q.get('data', '')
        try:
            self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
        except Exception:
            pass
        regs = self.registros()
        r = regs.get(str(chat), {})
        s = self.sesiones.get(chat)
        if r.get('estado') != 'aprobado':
            return self.editar(chat, msg, '⛔ No estás registrado. Escribe /start.')
        if data == 'x:cancelar':
            self.sesiones.pop(chat, None)
            self.editar(chat, msg, '❌ Reporte cancelado. No se guardó nada.')
            return self.enviar(chat, 'Cuando quieras, pulsa 📝 Nuevo reporte.', self.teclado_menu(chat))
        if not s:
            return self.editar(chat, msg, '⌛ Este reporte ya no está activo. Pulsa 📝 Nuevo reporte.')
        pref, _, val = data.partition(':')
        paso = s['paso']
        if pref == 'mr' and paso == 'codigo':
            if val == 'otro':
                if not s.get('remoto'):
                    return
                return self.editar(chat, msg, '🔎 Escribe el <b>código del recinto</b> o parte del <b>nombre de la escuela</b>:')
            if not s.get('remoto') and val not in (r.get('recintos') or []):
                return self.editar(chat, msg, '⛔ Ese recinto no está asignado a ti.')
            rec = self.buscar(val)
            if not rec:
                return self.editar(chat, msg, '❓ No encontré ese recinto en la hoja. Avísale a tu supervisor.')
            return self.elegir_recinto(chat, r, s, val, rec, msg)
        if pref == 'dp' and paso == 'duplicado':
            if val == 'no':
                self.sesiones.pop(chat, None)
                self.editar(chat, msg, 'Listo, no se envió otro reporte.')
                return self.enviar(chat, 'Menú 👇', self.teclado_menu(chat))
            s['dup_ok'] = True
            self.editar(chat, msg, '✅ Vamos con un reporte nuevo de este recinto.')
            return self.pedir_tipo(chat, s)
        if pref == 'tp' and paso == 'tipo':
            s['tipo'] = val; s['i'] = 0
            if val == 'luz':
                s.pop('luz', None)
            self.editar(chat, msg, '📋 Tipo de reporte: <b>' + NOMBRE_TIPO.get(val, val) + '</b>')
            return self.siguiente(chat, s)
        if pref == 'in' and paso == 'inundacion':
            s['inundacion'] = val
            if 'inundado' not in s['novedades']:
                s['novedades'].append('inundado')
            self.editar(chat, msg, '🌊 Inundación: <b>' + NOMBRE_INUNDACION.get(val, val) + '</b>')
            return self.siguiente(chat, s)
        if pref == 'eq' and paso == 'equipo':
            s['equipo'] = val
            self.editar(chat, msg, '🔧 Equipo averiado: <b>' + NOMBRE_EQUIPO.get(val, val) + '</b>')
            return self.siguiente(chat, s)
        if pref == 'ub' and paso == 'ubicacion':
            if val == 'otra':
                s.pop('aviso_lejos', None)
                self.editar(chat, msg, '📍 Envía otra vez tu ubicación cuando estés en la institución.')
                return self.enviar(chat, '📍 Pulsa <b>📍 Enviar mi ubicación</b>:', self.teclado_ubicacion())
            s['lejos_confirmado'] = True
            self.editar(chat, msg, f"🚩 Continúa a {(s.get('distancia_m') or 0)/1000:.1f} km del recinto (quedará marcado LEJOS).")
            return self.siguiente(chat, s)
        if pref == 'cx' and paso == 'enlace':
            s['conexion'] = val
            self.editar(chat, msg, '📶 Enlace: <b>' + CORTO_ESTADO.get(val, val) + '</b>')
            h = s.get('estado_hoja')
            if val == 'ok' and h == 'FALLO' and not s.get('discrepancia_vista'):
                s['discrepancia_vista'] = True
                s['paso'] = 'discrepancia'
                return self.preguntar(chat, '⚠️ Dices que el enlace <b>funciona</b>, pero el monitoreo lo marca <b>CAÍDO</b>.\n'
                                            'Abre una página web en el equipo del recinto para confirmar.',
                                      [('ok', '✅ Confirmo: sí funciona'), ('repetir', '🔁 Repetir el test')], 'dc')
            s['coincide_hoja'] = None if h not in ('FALLO', 'ACTIVO') else ((val == 'ok') == (h == 'ACTIVO'))
            return self.siguiente(chat, s)
        if pref == 'dc' and paso == 'discrepancia':
            if val == 'repetir':
                self.editar(chat, msg, '🔁 Repite el test de conexión y envía la foto nueva.')
                s.pop('conexion', None)
                return self.volver_a(chat, s, 'foto') if 'foto' in FLUJOS.get(s.get('tipo'), []) else self.volver_a(chat, s, 'enlace')
            s['coincide_hoja'] = False
            self.editar(chat, msg, '✅ Confirmado: el enlace funciona (quedará anotado que el monitoreo decía CAÍDO).')
            return self.siguiente(chat, s)
        if pref == 'lz' and paso == 'luz':
            s['luz'] = val
            self.editar(chat, msg, '💡 Energía eléctrica: <b>' + ('Sí hay' if val == 'si' else 'NO hay') + '</b>')
            return self.siguiente(chat, s)
        if pref == 'ld' and paso == 'luz_desde':
            s['luz_desde'] = val
            self.editar(chat, msg, '🕯️ Sin luz desde: <b>' + NOMBRE_LUZ_DESDE.get(val, val) + '</b>')
            return self.siguiente(chat, s)
        if pref == 'ca' and paso == 'causa':
            s['causa'] = val
            self.editar(chat, msg, '🔍 Causa: <b>' + NOMBRE_CAUSA.get(val, val) + '</b>')
            return self.siguiente(chat, s)
        if pref == 'lc' and paso == 'luces':
            s['luces'] = val
            self.editar(chat, msg, '🔦 Luces del equipo: <b>' + NOMBRE_LUCES.get(val, val) + '</b>')
            return self.siguiente(chat, s)
        if pref == 'rn' and paso == 'reinicio':
            s['reinicio'] = val
            self.editar(chat, msg, '🔄 Reinicio: <b>' + NOMBRE_REINICIO.get(val, val) + '</b>')
            if val == 'si_volvio':
                self.enviar(chat, '🎉 ¡Bien! Quedará anotado que el enlace <b>volvió después de reiniciar</b>.')
            return self.siguiente(chat, s)
        if pref == 'sg' and paso == 'seguridad':
            s['seguridad'] = val
            self.editar(chat, msg, '🚓 Policía / seguridad: <b>' + ('Sí hay' if val == 'si' else 'NO hay') + '</b>')
            return self.siguiente(chat, s)
        if pref == 'nv' and paso == 'novedades':
            if val == 'listo':
                txt = ', '.join(dict(NOVEDADES)[p] for p in s['novedades']) or 'Ninguna'
                self.editar(chat, msg, '📌 Otras novedades: <b>' + txt + '</b>')
                return self.siguiente(chat, s)
            if val == 'ninguna':
                s['novedades'] = []
            elif val in s['novedades']:
                s['novedades'].remove(val)
            else:
                s['novedades'].append(val)
            return self.editar(chat, msg, '📌 ¿Hay <b>otras novedades</b>? Marca todas las que apliquen y pulsa <b>Listo</b>:', self.botones_novedades(s))
        if pref == 'env' and paso == 'enviar':
            if val == 'no':
                self.sesiones.pop(chat, None)
                self.editar(chat, msg, '❌ Reporte cancelado. No se guardó nada.')
                return self.enviar(chat, 'Cuando quieras, pulsa 📝 Nuevo reporte.', self.teclado_menu(chat))
            return self.guardar_y_avisar(chat, msg, r, s)
        # botón de un paso anterior: ignorar
        return None

    def despues_de_luz(self, chat, s):
        if s.get('conexion') == 'ok':
            return self.pedir_seguridad(chat, s)
        return self.pedir_causa(chat, s)

    def guardar_y_avisar(self, chat, msg, r, s):
        self.editar(chat, msg, '⏳ Guardando el reporte...')  # se reemplaza al terminar
        fecha = time.strftime('%Y-%m-%d %H:%M:%S')
        nombre_foto = f"{time.strftime('%Y-%m-%d')}/{time.strftime('%Y%m%d_%H%M%S')}_{s['codigo']}_{chat}.jpg"
        try:
            foto = self.bajar_foto(s['foto_id'], nombre_foto) if s.get('foto_id') else ''
        except Exception as e:
            self.log(f'ERROR bajando foto de {chat}: {e!r}')
            foto = ''
        rep = {'fecha': fecha, 'codigo': s['codigo'], 'recinto': s['recinto'], 'provincia': s['provincia'], 'canton': s['canton'],
               'grupo': s.get('grupo', ''), 'conexion': s['conexion'], 'estado_hoja': s.get('estado_hoja', ''), 'coincide_hoja': s.get('coincide_hoja'),
               'luz': s.get('luz', ''), 'luz_desde': s.get('luz_desde', ''), 'causa': s.get('causa', ''), 'luces': s.get('luces', ''),
               'reinicio': s.get('reinicio', ''), 'seguridad': s.get('seguridad', ''), 'novedades': s.get('novedades', []),
               'tipo': s.get('tipo', ''), 'inundacion': s.get('inundacion', ''), 'equipo': s.get('equipo', ''),
               'problemas': self.problemas_de(s), 'comentario': s.get('comentario', ''), 'foto_texto': s.get('foto_texto', ''),
               'foto': foto, 'lat': s.get('lat'), 'lon': s.get('lon'), 'precision_m': s.get('precision_m'), 'distancia_m': s.get('distancia_m'),
               'lejos': bool(s.get('distancia_m') is not None and s['distancia_m'] > self.margen()),
               'chat_id': chat, 'reportante': r.get('nombre', ''), 'cedula': r.get('cedula', ''), 'telefono': r.get('telefono', ''), 'rol': s.get('rol', ''),
               'margen_m': self.margen(), 'remoto': bool(s.get('remoto')), 'duracion_seg': round(time.time() - s.get('inicio', time.time())), 'revisado': False}
        rid = self.agregar_reporte(rep)
        self.log(f"REPORTE #{rid} guardado: {s['codigo']} {s['conexion']} por {r.get('nombre', '')}")
        self.sesiones.pop(chat, None)
        self.editar(chat, msg, f'✅ <b>Reporte #{rid} guardado.</b>\n\n' + self.resumen(s))
        self.enviar(chat, '¡Gracias! 👍 Usa el menú de abajo para otro reporte.', self.teclado_menu(chat))
        aviso = f"📋 <b>Reporte #{rid}</b> · {nombre_propio(r.get('nombre', ''))}\n" + self.resumen(s)
        for a in self.destinatarios(rep, chat):
            if foto:
                self.enviar_foto(a, self.d_fotos / foto, aviso)
            else:
                self.enviar(a, aviso)

    def problemas_de(self, s):
        p = []
        if s.get('luz') == 'no':
            p.append('luz')
        if s.get('seguridad') == 'no':
            p.append('seguridad')
        if s.get('causa') and s['causa'] != 'luz':
            p.append(s['causa'])
        if s.get('equipo'):
            p.append('equipo')
        for n in s.get('novedades', []):
            if n not in p:
                p.append(n)
        return p

    def puntos_escuela(self, cod):
        """Parejas del distributivo = EQUIPOS: equipo 1 = operador 1 + asistente 1, equipo 2 = operador 2 + asistente 2…
        (mismo orden que personal.equipo_de: id ascendente dentro de cada rol; solo activos; índice guardado por fecha del personal.json)"""
        try:
            pares = self.personal.equipo_pares(cod) if self.personal else [(None, None)]
            nom = self.personal.nombre_de if self.personal else (lambda i: '')
            return [{'op': nombre_propio(nom(o)) if o is not None else '—', 'asis': nombre_propio(nom(a)) if a is not None else '—',
                     'ids': [x for x in (o, a) if x is not None]} for o, a in pares]
        except Exception:
            return [{'op': '—', 'asis': '—', 'ids': []}]

    def equipos_de(self, cod):
        """Cuántos equipos (conexiones) tiene el recinto: 1 en casi todos."""
        try:
            return self.personal.equipos_de(cod) if self.personal else 1
        except Exception:
            return 1

    def equipo_persona(self, r, cod):
        """(n, K): el equipo de esta persona (registro del bot) en ese recinto y cuántos equipos tiene el recinto."""
        try:
            if not self.personal or not cod:
                return 1, 1
            return self.personal.equipo_de_ids(r.get('personas'), cod), self.personal.equipos_de(cod)
        except Exception:
            return 1, 1

    @staticmethod
    def etq_equipo(cod, n, k):
        """«641 · equipo 2/3» cuando el recinto tiene más de un equipo; solo el código si tiene uno."""
        return f'{cod} · equipo {n}/{k}' if k and k > 1 else str(cod)

    def mi_punto(self, r, cod, pts):
        ids = set(r.get('personas') or [])
        return next((k for k, x in enumerate(pts, 1) if ids & set(x['ids'])), None)

    def hechos_por_punto(self, cod, n):
        out, sin = {}, []
        hoy = time.strftime('%Y-%m-%d')
        todos = [x for x in self.reportes() if x.get('codigo') == cod and x.get('estado_reporte', 'completo') == 'completo'
                 and str(x.get('fecha', '')).startswith(hoy) and (not x.get('remoto') or x.get('punto')) and x.get('origen') != 'web' and not x.get('dup_de')]   # lo de la página NO ocupa el punto
        for x in todos:
            k = x.get('punto')
            if isinstance(k, int) and 1 <= k <= n and k not in out:
                out[k] = x
            else:
                sin.append(x)
        for x in sin:           # reportes viejos sin número de punto: ocupan el primero libre
            libre = next((k for k in range(1, n + 1) if k not in out), None)
            if libre:
                out[libre] = x
        return out

    def puntos_de(self, cod):
        """Puntos de trabajo de la escuela = parejas operador/asistente del distributivo (mínimo 1)."""
        try:
            pers = [p_ for p_ in self.personal.lista() if p_.get('codigo') == cod and not p_.get('inactivo')] if self.personal else []
        except Exception:
            pers = []
        return max(1, sum(1 for p_ in pers if p_.get('rol') == 'operador'), sum(1 for p_ in pers if p_.get('rol') == 'asistente'))

    def reportes_hoy(self, cod):
        hoy = time.strftime('%Y-%m-%d')
        return [x for x in self.reportes() if x.get('codigo') == cod and x.get('estado_reporte', 'completo') == 'completo'
                and not x.get('remoto') and str(x.get('fecha', '')).startswith(hoy)]

    def editar_reporte(self, rid, cambios, por):
        """El supervisor / admin corrige un reporte desde la página. Queda el historial de lo cambiado."""
        permitidos = {'test_msg', 'luz', 'ingreso', 'inundacion_sn', 'llegada', 'policia', 'ffaa', 'comentario'}
        cambios = {k: str(v)[:600] for k, v in (cambios or {}).items() if k in permitidos}
        with self.lock:
            lista = self.leer_json(self.f_rep, [])
            x = next((r_ for r_ in lista if r_.get('id') == rid), None)
            if not x:
                return None
            antes = {k: x.get(k, '') for k in cambios}
            x.update(cambios)
            if 'test_msg' in cambios:
                tm = cambios['test_msg']
                x['conexion'] = {'ya': 'ok', 'rechazo': 'login'}.get(tm, tm)
                x['test_msg_txt'] = re.sub(r'^\S+\s', '', dict(self.PREGUNTAS['conexion'][1]).get(tm, ''))
            pr = [p_ for p_ in x.get('problemas', []) if p_ in ('equipo', 'cable', 'noprende', 'sinsenal', 'otro')]
            if x.get('conexion') == 'ok':
                pr = [p_ for p_ in pr if p_ == 'otro']
            for k, cond in (('luz', x.get('luz') == 'no'), ('acceso', x.get('ingreso') == 'no'), ('inundado', x.get('inundacion_sn') == 'si'),
                            ('llegada', x.get('llegada') == 'no'), ('seguridad', 'no' in (x.get('policia'), x.get('ffaa'))), ('sistema', x.get('test_msg') == 'rechazo')):
                if cond:
                    pr.append(k)
            x['problemas'] = pr
            x['seguridad'] = 'no' if 'no' in (x.get('policia'), x.get('ffaa')) else ('si' if x.get('policia') else '')
            x.setdefault('ediciones', []).append({'por': por, 'fecha': time.strftime('%Y-%m-%d %H:%M:%S'), 'antes': antes, 'despues': cambios})
            self.guardar_json(self.f_rep, lista)
        self.log(f"REPORTE #{rid} EDITADO por {por}: {cambios}")
        if x.get('chat_id'):
            self.enviar(x['chat_id'], f"✏️ Tu reporte <b>#{rid}</b> ({x.get('codigo')} · {x.get('recinto', '')}) fue <b>corregido</b> por {por}.")
        return x

    def ultimo_reporte(self, chat, cod):
        for x in reversed(self.reportes()):
            if x.get('chat_id') == chat and x.get('codigo') == cod and x.get('estado_reporte', 'completo') == 'completo':
                return x
        return None

    def mis_reportes(self, chat):
        l = [x for x in self.reportes() if x.get('chat_id') == chat][-5:][::-1]
        if not l:
            return self.enviar(chat, 'Todavía no has enviado reportes.', self.teclado_menu(chat))
        txt = '📋 <b>Tus últimos reportes</b>\n\n' + '\n\n'.join(
            f"#{x['id']} · {x['fecha'][5:16]}\n🏫 {x['codigo']} · {x.get('recinto', '')}\n{CORTO_ESTADO.get(x.get('conexion'), '')}"
            + (' · 💡 sin luz' if x.get('luz') == 'no' else '') + (' · ' + NOMBRE_CAUSA.get(x.get('causa'), '') if x.get('causa') else '') for x in l)
        return self.enviar(chat, txt, self.teclado_menu(chat))

    def estado_de_grupo(self, chat, r):
        if not self.estado_grupo:
            return self.enviar(chat, 'No disponible.', self.teclado_menu(chat))
        grupos_sup = [g for g in str(r.get('grupo_sup', '')).split(' / ') if g]
        general = not grupos_sup
        l = self.estado_grupo(None if general else grupos_sup)
        rs = getattr(self.estado_grupo, 'ultimo_resumen', None) or {}
        tot = rs.get('totales', {})
        cab = ('📊 <b>Estado general — todo Guayas</b>' if general else f"📊 <b>Estado de tu grupo</b> ({', '.join(grupos_sup)})")
        cab += (f"\n🏫 Unidades educativas: <b>{tot.get('asignados', 0)}</b> · 🟢 Activos: <b>{tot.get('activos', 0)}</b> · 🔴 Caídos: <b>{tot.get('fallos', 0)}</b>"
                + (f" · ⚪ Sin datos: {tot['sin_datos']}" if tot.get('sin_datos') else ''))
        if rs.get('actualizado'):
            cab += f"\n🕒 Datos de: {rs['actualizado']}"
        if general and rs.get('grupos'):
            cab += '\n\n<b>Por grupo:</b>\n' + '\n'.join(f"{'🔴' if g['fallos'] else '🟢'} {g['nombre']}: {g['activos']}/{g['total']} activos" + (f" · <b>{g['fallos']} caído{'s' if g['fallos'] != 1 else ''}</b>" if g['fallos'] else '') for g in rs['grupos'])
        if not l:
            return self.enviar(chat, cab + '\n\n✅ No hay enlaces caídos ahora.', self.teclado_menu(chat))
        txt = cab + f"\n\n<b>Enlaces caídos ahora</b> ({len(l)}):\n" + '\n'.join(
            f"🔴 {x['codigo']} · {x['recinto']}" + (f" ({x['grupo'].split(' - ')[0]})" if general and x.get('grupo') else '') + (f" — {x['hace']}" if x.get('hace') else '')
            + (f"\n    📋 último reporte: {x['campo']}" if x.get('campo') else '') for x in l[:40])
        if len(l) > 40:
            txt += f"\n… y {len(l) - 40} más (ver la página web)."
        return self.enviar(chat, txt[:4000], self.teclado_menu(chat))

    def destinatarios(self, rep, quien):
        """Admins con 'Recibe avisos' + supervisor(es) del grupo del recinto (si están en el bot)."""
        out = []
        for k, v in list(self.registros().items()):
            if v.get('estado') != 'aprobado' or str(k) == str(quien):
                continue
            general = v.get('supervisor') and not v.get('grupo_sup')     # los 3 supervisores generales reciben todo
            if v.get('avisos') or general or (v.get('supervisor') and rep.get('grupo') and rep['grupo'] in str(v.get('grupo_sup', '')).split(' / ')):
                out.append(int(k))
        return out

    def describir_personas(self, pers):
        from personal import ROLES
        return '\n'.join(f"• {ROLES.get(p.get('rol'), p.get('rol'))}" + (f" · <b>{p.get('codigo')} · {p.get('recinto')}</b>" if p.get('codigo') else '') + (f" ({p.get('grupo')})" if p.get('grupo') else '') + (f"\n   Usuario CNE: <code>{p.get('usuario_cne')}</code>" if p.get('usuario_cne') else '') for p in pers)

    def vincular(self, r, pers):
        p0 = pers[0]
        r.update(nombre=p0.get('nombre', r.get('nombre', '')), cedula=p0.get('cedula', r.get('cedula', '')),
                 personas=[p.get('id') for p in pers], recintos=sorted({p.get('codigo') for p in pers if p.get('codigo')}),
                 roles={p.get('codigo'): p.get('rol') for p in pers},
                 supervisor=any(p.get('rol') in ('supervisor', 'responsable') for p in pers),
                 grupo_sup=next((p.get('grupo') for p in pers if p.get('rol') in ('supervisor', 'responsable') and p.get('grupo')), ''))

    def txt_usa_menu(self, chat, r, que='tu escuela'):
        return f'Usa el menú de abajo 👇\n<b>📝 Nuevo reporte</b> para reportar {que}.'

    MSG_NO_REG = ('⛔ <b>Usted no tiene un número registrado.</b>\n'
                  'Contáctese con su <b>supervisor</b> para que lo agregue a la lista. Gracias.')

    def registro(self, chat, m, txt, regs):
        r = regs.get(str(chat))
        boton_tel = {'keyboard': [[{'text': '📱 Compartir mi número', 'request_contact': True}]], 'resize_keyboard': True, 'one_time_keyboard': True}
        ct = m.get('contact')
        if not ct and sum(ch.isdigit() for ch in txt) >= 9:
            return self.enviar(chat, '📱 <b>No escribas el número.</b> Pulsa el botón de abajo <b>📱 Compartir mi número</b> '
                                     '(así Telegram confirma que el número es tuyo).', boton_tel)
        if not ct:
            if r is None:
                regs[str(chat)] = {'estado': 'registrando', 'usuario_tg': m.get('from', {}).get('username', ''), 'creado': time.strftime('%Y-%m-%d %H:%M:%S')}
                self.guardar_registros(regs)
            return self.enviar(chat, '👋 Bienvenido al bot de <b>Monitoreo CNE 2027</b>.\n\nPara identificarte, pulsa el botón <b>📱 Compartir mi número</b>.', boton_tel)
        if ct.get('user_id') != m.get('from', {}).get('id'):
            if self.intento_no_autorizado(m, 'contacto_ajeno', chat, '', '📱 Debe compartir <b>su propio número</b>, no el de otra persona.') == 'bloqueado':
                return None
            return self.enviar(chat, '📱 <b>Mandó un contacto de su agenda.</b> Así no sirve.\n👇 Toque el botón grande <b>📱 Compartir mi número</b> que está ABAJO, '
                                     'en el teclado del bot (no use el clip 📎 ni elija un contacto).', boton_tel)
        tel = ct.get('phone_number', '')
        pers = self.personal.por_telefono(tel) if self.personal else []
        if not pers and self.es_tel_luz(tel):               # 📲 uno de los 2 números de avisos de luz / clima / contingencias
            frm = m.get('from', {})
            r = regs.get(str(chat)) or {'creado': time.strftime('%Y-%m-%d %H:%M:%S'), 'usuario_tg': frm.get('username', '')}
            from personal import norm_tel as _nt
            info_ = next((v for k, v in (self.cfg().get('luz_avisos_info') or {}).items() if _nt(k) == _nt(tel)), {}) or {}
            r.update(estado='aprobado', luz_avisos=True, telefono=tel, auto=True,
                     nombre=info_.get('nombre') or ' '.join(x for x in (frm.get('first_name'), frm.get('last_name')) if x) or 'Avisos de luz')
            r.pop('paso', None)
            regs[str(chat)] = r
            self.guardar_registros(regs)
            self.quitar_intento(tel)
            self.log(f"REGISTRO {chat}: avisos de luz ({tel})")
            return self.enviar(chat, (f"👋 Bienvenido, <b>{r['nombre']}</b>.\n" if info_.get('nombre') else '') + "✅ <b>Listo.</b> Desde ahora le llegan aquí, las 24 horas, las <b>novedades de luz, inundaciones, lluvia y contingencias</b> "
                                     "de las escuelas de Guayas.\n\nToque <b>📊 Resumen ahora</b> o <b>🕘 Últimas 24 h</b> cuando quiera.", self.teclado_luz(chat))
        if not pers:
            regs.pop(str(chat), None)
            self.guardar_registros(regs)
            self.registrar_intento(chat, tel, m.get('from', {}))
            self.log(f'RECHAZADO {chat}: número {tel} no está en la lista')
            return self.intento_no_autorizado(m, 'numero_no_esta', chat, tel)
        r = regs.get(str(chat)) or {'creado': time.strftime('%Y-%m-%d %H:%M:%S'), 'usuario_tg': m.get('from', {}).get('username', '')}
        r['telefono'] = tel
        self.vincular(r, pers)
        self._restaurar_flags_salir(r, tel)
        r['estado'] = 'aprobado'; r['auto'] = True; r.pop('paso', None)
        regs[str(chat)] = r
        self.guardar_registros(regs)
        self.quitar_intento(tel)
        self.log(f"REGISTRO {chat}: {r['nombre']} ({tel})")
        if all(p_.get('rol') == 'cpe' for p_ in pers):
            return self.aviso_cpe(chat)
        if all(p_.get('rol') == 'autoridad' for p_ in pers):
            return self.bienvenida_autoridad(chat, pers[0])
        return self.enviar(chat, f"✅ Hola <b>{nombre_propio(r['nombre'])}</b>, te encontré en la lista:\n{self.describir_personas(pers)}\n\n"
                                 'Ya puedes reportar con <b>📤 Enviar reporte</b> y ver todo en <b>🏠 Panel</b> (botón de abajo 👇).', self.teclado_menu(chat))

    # números que intentaron entrar sin estar en la lista
    def intentos(self):
        l = self.leer_json(self.base / 'telegram_intentos.json', [])
        return l if isinstance(l, list) else []

    def registrar_intento(self, chat, tel, frm):
        from personal import norm_tel
        with self.lock:
            l = [x for x in self.leer_json(self.base / 'telegram_intentos.json', []) if norm_tel(x.get('telefono')) != norm_tel(tel)]
            l.append({'telefono': tel, 'chat_id': chat, 'nombre_tg': ' '.join(x for x in (frm.get('first_name'), frm.get('last_name')) if x),
                      'usuario_tg': frm.get('username', ''), 'fecha': time.strftime('%Y-%m-%d %H:%M:%S')})
            self.guardar_json(self.base / 'telegram_intentos.json', l[-300:])
        self.avisar_admins(f"⛔ Intento de ingreso con un número que no está en la lista: <b>{tel}</b> ({' '.join(x for x in (frm.get('first_name'), frm.get('last_name')) if x)}).\n"
                           'Si es personal del recinto, agrégalo en Monitoreo → Personal.')

    # ------------------------------------------------------------ 🕵️ intentos RECHAZADOS (seguridad)
    RECHAZO_TXT = {'registrado': '👤 Está en la lista (bot en pausa)', 'en_proceso': '⏳ Empezó a registrarse y no terminó',
                   'desconocido': '❓ Desconocido (no está registrado)', 'numero_no_esta': '📵 Su número NO está en la lista',
                   'contacto_ajeno': '🎭 Compartió el número de OTRA persona', 'bloqueado': '⛔ Bloqueado', 'grupo': '👥 Desde un grupo',
                   'inscrito_pausa': '👤 Inscrito (su número está en la lista) · modo apagado', 'pide_cedula': '🪪 Su número no está en la lista: se le pidió la cédula', 'cedula_no_existe': '🪪 Escribió una cédula que no está en la lista', 'datos': '📝 Aceptó y envió sus datos'}

    def rechazos(self):
        d = self.leer_json(self.d_rep / 'telegram_rechazos.json', {})
        return d if isinstance(d, dict) else {}

    def registrar_rechazo(self, m, motivo, chat=None, tel=''):
        """Guarda QUIÉN intentó usar el bot y fue rechazado: todo lo que Telegram entrega de esa cuenta
        (nombre y @usuario de Telegram, ID, idioma, foto de perfil, y el número / la ubicación SOLO si la persona los compartió)."""
        try:
            m = m or {}
            frm = m.get('from') or {}
            ch = m.get('chat') or {}
            chat = chat or ch.get('id') or frm.get('id')
            if not chat:
                return
            reg = self.registros().get(str(chat)) or {}
            if not motivo:
                motivo = ('registrado' if reg.get('estado') == 'aprobado' else 'en_proceso' if reg else 'desconocido')
            ct, loc = m.get('contact') or {}, m.get('location') or {}
            txt = (m.get('text') or m.get('caption') or ('📷 foto' if m.get('photo') else '📱 contacto' if ct else '📍 ubicación' if loc
                   else '🎤 audio' if m.get('voice') else '📎 archivo' if m.get('document') else '🎞️ video' if m.get('video') else '(otro)'))[:160]
            ahora = time.strftime('%Y-%m-%d %H:%M:%S')
            with self.lock:
                d = self.rechazos()
                e = d.get(str(chat)) or {'chat_id': chat, 'primera': ahora, 'veces': 0, 'motivos': {}, 'mensajes': []}
                e['veces'] += 1
                e['ultima'] = ahora
                e['motivos'][motivo] = e['motivos'].get(motivo, 0) + 1
                e['clasif'] = motivo
                e['nombre_tg'] = ' '.join(x for x in (frm.get('first_name'), frm.get('last_name')) if x) or e.get('nombre_tg', '')
                e['usuario_tg'] = frm.get('username') or e.get('usuario_tg', '')
                e['idioma'] = frm.get('language_code') or e.get('idioma', '')
                e['premium'] = bool(frm.get('is_premium')) or e.get('premium', False)
                e['es_bot'] = bool(frm.get('is_bot'))
                if ch.get('type') and ch.get('type') != 'private':
                    e['grupo'] = {'id': ch.get('id'), 'titulo': ch.get('title', ''), 'tipo': ch.get('type')}
                if ct:
                    e['contacto'] = {'telefono': ct.get('phone_number', ''), 'nombre': ' '.join(x for x in (ct.get('first_name'), ct.get('last_name')) if x),
                                     'es_suyo': ct.get('user_id') == frm.get('id')}
                tel = tel or (ct.get('phone_number') if ct and ct.get('user_id') == frm.get('id') else '') or reg.get('telefono', '')
                if tel:
                    e['telefono'] = tel
                if loc:
                    e['ubicacion'] = {'lat': loc.get('latitude'), 'lon': loc.get('longitude'), 'precision': loc.get('horizontal_accuracy'), 'fecha': ahora}
                if reg.get('estado') == 'aprobado':
                    e['en_lista'] = {'nombre': reg.get('nombre', ''), 'rol': reg.get('rol', '') or ('supervisor' if reg.get('supervisor') else ''),
                                     'codigo': reg.get('codigo', ''), 'telefono': reg.get('telefono', '')}
                e['mensajes'] = (e.get('mensajes', []) + [{'t': ahora, 'txt': txt, 'motivo': motivo}])[-60:]
                d[str(chat)] = e
                if len(d) > 1500:   # se guardan los 1500 más recientes
                    d = dict(sorted(d.items(), key=lambda kv: kv[1].get('ultima', ''))[-1500:])
                self.guardar_json(self.d_rep / 'telegram_rechazos.json', d)
                nueva_foto = not e.get('foto') and not e.get('foto_buscada') and frm.get('id')
                if nueva_foto:
                    e['foto_buscada'] = ahora
                    self.guardar_json(self.d_rep / 'telegram_rechazos.json', d)
            self.log(f"RECHAZO {chat} [{motivo}] {e['nombre_tg']}{' @' + e['usuario_tg'] if e['usuario_tg'] else ''}: {txt[:60]}")
            if nueva_foto:
                threading.Thread(target=self._foto_rechazo, args=(chat, frm.get('id')), daemon=True).start()
            return e
        except Exception as ex:
            self.log(f'ERROR guardando rechazo: {ex!r}')
            return {}

    # ------------------------------------------------------------ 📜 RECORRIDO: qué hizo cada persona en el bot (liviano)
    def bitacora_act(self, chat, tipo, txt=''):
        """tipo: in (escribió/tocó), out (el bot respondió), app (acción en la app), error. Se guarda en lote cada 3 s."""
        try:
            if not chat:
                return
            q = self.__dict__.get('_act_q')
            if q is None:
                q = self.__dict__.setdefault('_act_q', deque(maxlen=50000))
                threading.Thread(target=self._act_escritor, daemon=True).start()
            q.append((time.strftime('%Y-%m-%d'), time.strftime('%H:%M:%S'), chat, tipo, re.sub(r'<[^>]+>', '', str(txt))[:220],
                      self._ensayo_id() if hasattr(self, '_ensayo_id') else ''))      # 🫧 la actividad de un ensayo va marcada: no cuenta como «conectados» en modo normal
        except Exception:
            pass

    def _act_escritor(self):
        d_ = self.d_rep / 'actividad'
        d_.mkdir(parents=True, exist_ok=True)
        ult_limpieza = ''
        while True:
            time.sleep(3)
            q = self.__dict__.get('_act_q')
            if not q:
                continue
            lote = {}
            try:
                while q:
                    dia, h, c, k, x, e_ = q.popleft()
                    lote.setdefault(dia, []).append(json.dumps({'t': h, 'c': c, 'k': k, 'x': x, **({'e': e_} if e_ else {})}, ensure_ascii=False))
                for dia, l in lote.items():
                    with open(d_ / f'{dia}.jsonl', 'a', encoding='utf-8') as f:
                        f.write('\n'.join(l) + '\n')
                hoy = time.strftime('%Y-%m-%d')
                if ult_limpieza != hoy:            # se guardan 60 días
                    ult_limpieza = hoy
                    lim = time.strftime('%Y-%m-%d', time.localtime(time.time() - 60 * 86400))
                    for f in d_.glob('*.jsonl'):
                        if f.stem < lim:
                            f.unlink()
            except Exception as e:
                self.log(f'ERROR guardando recorrido: {e!r}')

    @staticmethod
    def resumen_update(u):
        m, q = u.get('message') or u.get('edited_message') or {}, u.get('callback_query')
        if q:
            return '🔘 botón: ' + str(q.get('data', ''))[:80]
        if m.get('web_app_data'):
            return '📱 app: ' + str(m['web_app_data'].get('data', ''))[:120]
        if m.get('contact'):
            return '📱 compartió número ' + str(m['contact'].get('phone_number', ''))
        if m.get('location'):
            return f"📍 ubicación {m['location'].get('latitude')},{m['location'].get('longitude')}"
        if m.get('photo'):
            return '📷 foto' + (': ' + m['caption'][:80] if m.get('caption') else '')
        if m.get('document'):
            return '📎 archivo ' + str(m['document'].get('file_name', ''))[:60]
        if m.get('voice') or m.get('audio'):
            return '🎤 audio'
        if m.get('video') or m.get('video_note'):
            return '🎞️ video'
        return '✍️ ' + (m.get('text') or '(otro)')[:180]

    def actividad_de(self, chat, dia=None, maximo=600):
        f = self.d_rep / 'actividad' / f"{dia or time.strftime('%Y-%m-%d')}.jsonl"
        if not f.is_file():
            return []
        clave = f'"c": {int(chat)},'
        out = []
        with open(f, encoding='utf-8') as h:
            for l in h:
                if clave in l:
                    try:
                        out.append(json.loads(l))
                    except Exception:
                        pass
        return out[-maximo:]

    def actividad_resumen(self, dia=None):
        f = self.d_rep / 'actividad' / f"{dia or time.strftime('%Y-%m-%d')}.jsonl"
        res = {}
        if f.is_file():
            with open(f, encoding='utf-8') as h:
                for l in h:
                    try:
                        j = json.loads(l)
                    except Exception:
                        continue
                    x = res.setdefault(j['c'], {'chat': j['c'], 'in': 0, 'out': 0, 'app': 0, 'error': 0, 'primera': j['t'], 'ultima': j['t'], 'ult_error': ''})
                    x[j['k']] = x.get(j['k'], 0) + 1
                    x['ultima'] = j['t']
                    if j['k'] == 'error':
                        x['ult_error'] = j['x'][:120]
        regs, rech = self.registros(), self.rechazos()
        for c, x in res.items():
            r = regs.get(str(c)) or {}
            x['nombre'] = r.get('nombre') or (rech.get(str(c)) or {}).get('nombre_tg', '') or ''
            x['rol'] = r.get('rol', '') or ('supervisor' if r.get('supervisor') else '') or ('autoridad' if r.get('autoridad') else '')
            x['codigo'] = r.get('codigo', '')
            x['telefono'] = r.get('telefono', '') or (rech.get(str(c)) or {}).get('telefono', '')
            x['inscrito'] = r.get('estado') == 'aprobado'
        return sorted(res.values(), key=lambda x: x['ultima'], reverse=True)

    INTENTO_NO_AUT = ('desconocido', 'en_proceso', 'numero_no_esta', 'contacto_ajeno')
    MSG_AVISO_INGRESO = ("⚠️ <b>Usted está intentando ingresar al bot del Monitoreo Técnico CNE 2027</b>, de uso exclusivo del "
                         "personal autorizado del Consejo Nacional Electoral.\n\n"
                         "Su cuenta <b>no está registrada</b>. Este intento <b>quedó registrado</b> (cuenta de Telegram, ID, número si lo compartió, fecha y hora).\n\n"
                         "👷 Si usted es parte del personal, comuníquese con su <b>supervisor</b>.\n"
                         "⛔ Con <b>{n}</b> intentos no autorizados la cuenta se <b>bloquea</b> automáticamente.")
    MSG_AUTO_BLOQ = ("⛔ <b>Su cuenta fue BLOQUEADA</b> por intentos de ingreso no autorizados al bot del Monitoreo Técnico CNE 2027.\n"
                     "El intento quedó registrado.\n\n"
                     "👷 Si usted es parte del personal, pida a su <b>supervisor</b> que lo desbloquee (aunque ya lo hayan agregado a la lista).")

    def max_intentos(self):
        try:
            return max(1, int(self.cfg().get('rechazos_max_intentos', 2)))
        except Exception:
            return 2

    def es_inscrito_tel(self, tel):
        try:
            return bool(tel and self.personal and self.personal.por_telefono(tel))
        except Exception:
            return False

    MSG_INSCRITO_PAUSA = ("⏸️ <b>Usted sí está inscrito</b>, pero en este momento <b>el modo no está activo</b> "
                         "(no hay prueba, simulacro ni elecciones).\n\n"
                         "📞 Pida al <b>administrador</b> que active el modo para poder hacer esto. Cuando se active, le llegará un aviso por aquí.")

    def _bloqueo_auto(self, chat, e, tel, motivo, n, ocultar_tel=False):
        """🚨 Bloquea la cuenta por intentos no autorizados; avisa a la persona y a los jefes (botón 🔓)."""
        item = {'telefono': e.get('telefono', '') or tel, 'chat_id': chat, 'nombre_tg': e.get('nombre_tg', ''), 'usuario_tg': e.get('usuario_tg', '')}
        self.bloquear([item], 'sistema (intentos)', f'{n} intentos de ingreso no autorizados ({motivo})')
        self.enviar(chat, self.MSG_AUTO_BLOQ, {'remove_keyboard': True})
        self.__dict__.setdefault('_aviso_bloq', {})[chat] = time.time()
        quien = (e.get('nombre_tg') or '(sin nombre)') + (f" @{e['usuario_tg']}" if e.get('usuario_tg') else '')
        txt = (f"🚨 <b>BLOQUEO AUTOMÁTICO</b> por {n} intentos de ingreso no autorizados\n"
               f"👤 {quien} · ID {chat}\n📱 {('***' + ''.join(c for c in item['telefono'] if c.isdigit())[-3:] if ocultar_tel else item['telefono']) if item['telefono'] else 'no compartió número'}\n"
               f"✍️ Último: {(e.get('mensajes') or [{}])[-1].get('txt', '')[:80]}\n\n"
               "Si es personal del monitoreo, toque 🔓 para desbloquearlo. Todo está en Monitoreo → Personal → 🕵️ Intentos rechazados.")
        kb = {'inline_keyboard': [[{'text': '🔓 Desbloquear', 'callback_data': f'desbloq:{chat}'}]]}
        for a in self.jefes_desbloqueo():
            self.enviar(a, txt, kb)
        self.log(f"BLOQUEO AUTOMÁTICO {chat} ({n} intentos, {motivo})")
        return 'bloqueado'

    def intento_no_autorizado(self, m, motivo, chat, tel='', extra_txt=''):
        """Anota el intento, AVISA a la persona (para que sepa a qué está entrando), le pide ACEPTAR el envío de sus datos
        y, al llegar al máximo, la BLOQUEA. Los inscritos (su número está en la lista) NUNCA se bloquean."""
        e = self.registrar_rechazo(m, motivo, chat, tel) or {}
        if self.es_inscrito_tel(e.get('telefono') or tel):
            return 'inscrito'
        n = sum(v for k, v in (e.get('motivos') or {}).items() if k in self.INTENTO_NO_AUT)
        mx = self.max_intentos()
        if n >= mx:
            return self._bloqueo_auto(chat, e, tel, motivo, n)
        self.enviar(chat, (extra_txt + '\n\n' if extra_txt else '') + self.MSG_AVISO_INGRESO.format(n=mx), {'remove_keyboard': True})
        if not e.get('acepto'):
            self.enviar(chat, "📝 <b>¿Acepta enviar sus datos</b> (número de teléfono y ubicación) al administrador del monitoreo "
                              "para que revise su ingreso?\n<i>Si usted es personal inscrito, así se comprueba su número.</i>",
                        inline=[[{'text': '✅ Acepto', 'callback_data': 'consent:si'}, {'text': '❌ No acepto', 'callback_data': 'consent:no'}]])
        return 'avisado'

    def consentimiento(self, q):
        """Respuesta al «¿Acepta enviar sus datos?» de una persona NO inscrita."""
        chat = (q.get('message') or {}).get('chat', {}).get('id') or (q.get('from') or {}).get('id')
        si = str(q.get('data', '')).endswith(':si')
        try:
            self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
        except Exception:
            pass
        with self.lock:
            d = self.rechazos()
            e = d.get(str(chat)) or {'chat_id': chat, 'primera': time.strftime('%Y-%m-%d %H:%M:%S'), 'veces': 0, 'motivos': {}, 'mensajes': []}
            e['acepto' if si else 'no_acepto'] = time.strftime('%Y-%m-%d %H:%M:%S')
            e['mensajes'] = (e.get('mensajes', []) + [{'t': time.strftime('%Y-%m-%d %H:%M:%S'), 'txt': '✅ aceptó enviar sus datos' if si else '❌ NO aceptó enviar sus datos', 'motivo': 'consentimiento'}])[-60:]
            d[str(chat)] = e
            self.guardar_json(self.d_rep / 'telegram_rechazos.json', d)
        self.log(f"CONSENTIMIENTO {chat}: {'ACEPTÓ' if si else 'NO aceptó'} enviar sus datos")
        if not si:
            return self.enviar(chat, '❌ Entendido. Sin sus datos no se puede revisar su ingreso: <b>este bot es solo para personal autorizado</b>. '
                                     'Si es parte del personal, comuníquese con su supervisor.', {'remove_keyboard': True})
        return self.enviar(chat, '✅ <b>Gracias.</b> Toque los dos botones de abajo para enviar su <b>número</b> y su <b>ubicación</b>.',
                           {'keyboard': [[{'text': '📱 Enviar mi número', 'request_contact': True}], [{'text': '📍 Enviar mi ubicación', 'request_location': True}]],
                            'resize_keyboard': True, 'one_time_keyboard': False})

    def datos_consentidos(self, m, chat):
        """Número / ubicación que manda alguien que ACEPTÓ: se guardan y NO cuentan como intento."""
        e = self.rechazos().get(str(chat)) or {}
        if not e.get('acepto') or not (m.get('contact') or m.get('location')):
            return None
        ct = m.get('contact') or {}
        if ct and ct.get('user_id') != (m.get('from') or {}).get('id'):
            return None                                   # el número de OTRA persona sí cuenta como intento
        e = self.registrar_rechazo(m, 'datos', chat, ct.get('phone_number', '') if ct else '') or {}
        if ct and self.es_inscrito_tel(ct.get('phone_number', '')):
            return 'inscrito'
        if m.get('location') and not e.get('telefono'):
            return self.enviar(chat, '📍 Ubicación recibida. Falta su <b>número</b>: toque 📱 Enviar mi número.')
        if ct and not e.get('ubicacion'):
            return self.enviar(chat, '📱 Número recibido. Falta su <b>ubicación</b>: toque 📍 Enviar mi ubicación.')
        self.enviar(chat, '✅ <b>Datos recibidos.</b> El administrador revisará su ingreso. Si es parte del personal, avise a su supervisor.', {'remove_keyboard': True})
        quien = (e.get('nombre_tg') or '(sin nombre)') + (f" @{e['usuario_tg']}" if e.get('usuario_tg') else '')
        for a in self.jefes_desbloqueo():
            self.enviar(a, f"🕵️ <b>Persona NO inscrita envió sus datos</b> (aceptó)\n👤 {quien} · ID {chat}\n📱 {e.get('telefono') or '-'}"
                           + (f"\n📍 https://maps.google.com/?q={e['ubicacion']['lat']},{e['ubicacion']['lon']}" if e.get('ubicacion') else '')
                           + "\nVer en Monitoreo → Personal → 🕵️ Intentos rechazados.")
        return 'ok'

    def jefes_desbloqueo(self):
        """Administradores y supervisores generales (los que pueden desbloquear)."""
        out = []
        for k, v in list(self.registros().items()):
            if v.get('estado') == 'aprobado' and (v.get('avisos') or (v.get('supervisor') and not v.get('grupo_sup'))) and str(k).lstrip('-').isdigit():
                out.append(int(k))
        return out

    def puede_desbloquear(self, chat):
        r = self.registros().get(str(chat)) or {}
        return r.get('estado') == 'aprobado' and bool(r.get('avisos') or r.get('supervisor'))

    def desbloquear_desde_tg(self, q):
        """Botón 🔓 Desbloquear que llega a admins / supervisores."""
        quien = (q.get('message') or {}).get('chat', {}).get('id')
        obj = str(q.get('data', '')).split(':', 1)[1]
        if not self.puede_desbloquear(quien):
            self._llamar('answerCallbackQuery', {'callback_query_id': q['id'], 'text': 'Solo un supervisor o administrador puede desbloquear.', 'show_alert': True}, 10)
            return None
        b = next((x for x in self.bloqueos() if str(x.get('chat_id')) == obj), None)
        if not b:
            self._llamar('answerCallbackQuery', {'callback_query_id': q['id'], 'text': 'Ya estaba desbloqueado.'}, 10)
            return None
        nombre = (self.registros().get(str(quien)) or {}).get('nombre', str(quien))
        self.desbloquear([obj] + ([b['telefono']] if b.get('telefono') else []), f'{nombre} (Telegram)')
        self._llamar('answerCallbackQuery', {'callback_query_id': q['id'], 'text': '🔓 Desbloqueado'}, 10)
        try:
            self.enviar(int(obj), '🔓 <b>Su cuenta fue desbloqueada.</b> Escriba /start y comparta su número para ingresar.')
        except Exception:
            pass
        return self.enviar(quien, f"🔓 Listo: desbloqueado {b.get('nombre_tg') or obj}{(' (' + b['telefono'] + ')') if b.get('telefono') else ''}.")

    def avisar_desbloqueo(self, chat, ya_puede=False):
        """Avisa a la persona (desde la web del admin) que ya la desbloquearon. ya_puede=True: su número ya está en la lista
        y se le pone el botón de compartir contacto para iniciar sesión."""
        if not chat or not str(chat).lstrip('-').isdigit():
            return False
        try:
            if ya_puede:
                return bool(self.enviar(int(chat), '✅ Ya puede ingresar. Toque 📱 Iniciar sesión.',
                                        {'keyboard': [[{'text': '📱 Iniciar sesión (compartir mi número)', 'request_contact': True}]],
                                         'resize_keyboard': True, 'one_time_keyboard': True}))
            return bool(self.enviar(int(chat), '🔓 <b>Su cuenta fue desbloqueada.</b> Escriba /start y comparta su número para ingresar.'))
        except Exception as e:
            self.log(f'ERROR avisando desbloqueo a {chat}: {e!r}')
            return False

    def _foto_rechazo(self, chat, uid):
        """Foto de perfil pública de Telegram (si la persona tiene una visible)."""
        try:
            r = self._llamar('getUserProfilePhotos', {'user_id': uid, 'limit': 1}, 20) or {}
            fotos = r.get('photos') or []
            if not fotos:
                return
            nombre = f"_rechazos/{chat}.jpg"
            self.bajar_foto(sorted(fotos[0], key=lambda f: f.get('width', 0))[-1]['file_id'], nombre)
            with self.lock:
                d = self.rechazos()
                if str(chat) in d:
                    d[str(chat)]['foto'] = nombre
                    self.guardar_json(self.d_rep / 'telegram_rechazos.json', d)
        except Exception as ex:
            self.log(f'foto de perfil de {chat} no disponible: {ex!r}')

    # ------------------------------------------------------------ bloqueados
    def bloqueos(self):
        return self.leer_json(self.base / 'telegram_bloqueados.json', [])

    def esta_bloqueado(self, chat, tel=''):
        from personal import norm_tel
        t_ = norm_tel(tel)
        return next((b for b in self.bloqueos() if (b.get('chat_id') and str(b['chat_id']) == str(chat)) or (t_ and norm_tel(b.get('telefono')) == t_)), None)

    def atender_bloqueado(self, chat, tel='', m=None):
        b = self.esta_bloqueado(chat, tel)
        if not b:
            return False
        # 🔓 Bloqueado SOLO por intentos (no por un administrador) y hay una jornada activa: se le da otra oportunidad UNA vez al día
        try:
            j_ = self.jornada_info() if callable(self.jornada_info) else None
            ya_ = self.__dict__.setdefault('_auto_desbloq', {})
            if str(b.get('por', '')).startswith('sistema') and isinstance(j_, dict) and j_.get('inicio') and ya_.get(chat) != time.strftime('%Y-%m-%d'):
                ya_[chat] = time.strftime('%Y-%m-%d')
                self.desbloquear([str(chat)] + ([b.get('telefono')] if b.get('telefono') else []), 'automático (jornada activa)')
                with self.lock:
                    dr = self.rechazos()
                    if str(chat) in dr:
                        dr[str(chat)]['motivos'] = {}
                        self.guardar_json(self.d_rep / 'telegram_rechazos.json', dr)
                self.log(f'🔓 DESBLOQUEO AUTOMÁTICO {chat} (estaba bloqueado por intentos)')
                self.enviar(chat, '🔓 <b>Su acceso se reactivó.</b>\n👇 Toque el botón <b>📱 Compartir mi número</b> de abajo.\n'
                                  'Si su número no está en la lista, le pediremos su <b>cédula</b> y podrá actualizarlo usted mismo.',
                            {'keyboard': [[{'text': '📱 Compartir mi número', 'request_contact': True}]], 'resize_keyboard': True, 'one_time_keyboard': True})
                return True
        except Exception as e:
            self.log(f'ERROR desbloqueo automático {chat}: {e!r}')
        av = self.__dict__.setdefault('_aviso_bloq', {})
        if time.time() - av.get(chat, 0) > 3600:      # le avisa una vez por hora; el resto se ignora
            av[chat] = time.time()
            self.enviar(chat, self.MSG_AUTO_BLOQ if str(b.get('por', '')).startswith('sistema') else
                        '⛔ <b>Este número está bloqueado</b> para usar el bot del Monitoreo CNE.\nSi es un error, pida a su <b>supervisor</b> que lo desbloquee.', {'remove_keyboard': True})
        self.log(f"BLOQUEADO {chat} ({b.get('telefono', '')}): mensaje ignorado")
        self.registrar_rechazo(m or {'chat': {'id': chat}}, 'bloqueado', chat, tel or b.get('telefono', ''))
        return True

    def bloquear(self, items, por, motivo=''):
        from personal import norm_tel
        n = 0
        with self.lock:
            l = self.leer_json(self.base / 'telegram_bloqueados.json', [])
            ya = {norm_tel(b.get('telefono')) for b in l} | {str(b.get('chat_id')) for b in l if b.get('chat_id')}
            for x in items:
                tel, chat = str(x.get('telefono', '')), x.get('chat_id')
                if (norm_tel(tel) and norm_tel(tel) in ya) or (chat and str(chat) in ya):
                    continue
                l.append({'telefono': tel, 'chat_id': chat, 'nombre_tg': x.get('nombre_tg', ''), 'usuario_tg': x.get('usuario_tg', ''),
                          'fecha': time.strftime('%Y-%m-%d %H:%M:%S'), 'por': por, 'motivo': str(motivo)[:200]})
                n += 1
            self.guardar_json(self.base / 'telegram_bloqueados.json', l)
            tels = {norm_tel(x.get('telefono')) for x in items}
            chats = {str(x.get('chat_id')) for x in items if x.get('chat_id')}
            it = self.leer_json(self.base / 'telegram_intentos.json', [])
            self.guardar_json(self.base / 'telegram_intentos.json', [x for x in it if norm_tel(x.get('telefono')) not in tels])
        regs = self.registros()
        quit = [k for k, v in regs.items() if k in chats or norm_tel(v.get('telefono')) in tels]
        for k in quit:
            regs.pop(k, None)
            self.sesiones.pop(int(k), None) if str(k).lstrip('-').isdigit() else None
        if quit:
            self.guardar_registros(regs)
        self.log(f"BLOQUEO de {n} número(s) por {por}: {', '.join(str(x.get('telefono')) for x in items)[:300]}")
        return n

    def desbloquear(self, telefonos, por):
        from personal import norm_tel
        ts = {norm_tel(x) for x in telefonos}
        with self.lock:
            l = self.leer_json(self.base / 'telegram_bloqueados.json', [])
            nl = [b for b in l if norm_tel(b.get('telefono')) not in ts and str(b.get('chat_id')) not in set(map(str, telefonos))]
            self.guardar_json(self.base / 'telegram_bloqueados.json', nl)
            libres = {str(b.get('chat_id')) for b in l if b not in nl and b.get('chat_id')}
            if libres:          # se le vuelven a dar sus intentos
                d = self.rechazos()
                for k in libres & set(d):
                    d[k]['motivos'] = {a: v for a, v in d[k].get('motivos', {}).items() if a not in self.INTENTO_NO_AUT}
                    d[k]['desbloqueado'] = f"{time.strftime('%Y-%m-%d %H:%M')} por {por}"
                self.guardar_json(self.d_rep / 'telegram_rechazos.json', d)
        self.log(f"DESBLOQUEO de {len(l) - len(nl)} número(s) por {por}")
        return len(l) - len(nl)

    def quitar_intento(self, tel):
        from personal import norm_tel
        with self.lock:
            l = self.leer_json(self.base / 'telegram_intentos.json', [])
            n = [x for x in l if norm_tel(x.get('telefono')) != norm_tel(tel)]
            if len(n) != len(l):
                self.guardar_json(self.base / 'telegram_intentos.json', n)

    def _pers_de_registro(self, r):
        """La(s) persona(s) de la lista que corresponden a alguien ya registrado en Telegram: por su número, o —si le
        CORRIGIERON el número en la lista— por su ficha (misma persona, misma cédula). Así no se le cae el acceso."""
        from personal import norm_ced
        if not self.personal:
            return []
        pers = self.personal.por_telefono(r.get('telefono'))
        if not pers and r.get('personas') and norm_ced(r.get('cedula')):
            pers = [p for p in self.personal.por_ids(r['personas']) if norm_ced(p.get('cedula')) == norm_ced(r.get('cedula')) and not p.get('inactivo')]
        return pers

    def sincronizar_registros(self):
        """🔄 Cuando cambia la lista de personal (número, escuela, función, nombre…), los ya registrados en Telegram se
        actualizan solos: no hace falta que vuelvan a registrarse."""
        cambios = []
        P = self.personal
        if P:                                   # ⚡ la lista se lee UNA sola vez (antes: una vez por cada registrado → minutos con la PC trabada)
            from personal import norm_tel as _nt
            _l = P.lista()
            _pt, _pi = {}, {}
            for _p in _l:
                _pi[_p.get('id')] = _p
                if not _p.get('inactivo'):
                    _t = _nt(_p.get('celular'))
                    if len(_t) >= 8:
                        _pt.setdefault(_t, []).append(_p)
            P.por_telefono = lambda tel: list(_pt.get(_nt(tel), [])) if len(_nt(tel)) >= 8 else []
            P.por_ids = lambda ids: (lambda s_: [_p for _p in _l if _p.get('id') in s_])(set(ids or []))
        try:
            return self._sincronizar_registros(cambios)
        finally:
            if P:
                P.__dict__.pop('por_telefono', None)
                P.__dict__.pop('por_ids', None)

    def _sincronizar_registros(self, cambios):
        with self.lock:
            regs = self.registros()
            for k, r in list(regs.items()):
                if r.get('estado') != 'aprobado' or r.get('luz_avisos') or r.get('demo_op'):
                    continue
                pers = self._pers_de_registro(r)
                if not pers:
                    continue
                antes = (r.get('nombre'), r.get('personas'), r.get('recintos'), r.get('roles'), r.get('supervisor'), r.get('grupo_sup'))
                self.vincular(r, pers)
                if antes != (r.get('nombre'), r.get('personas'), r.get('recintos'), r.get('roles'), r.get('supervisor'), r.get('grupo_sup')):
                    cambios.append(k)
                    self.__dict__.setdefault('_sup_cache', {}).pop(int(k), None)
            if cambios:
                self.guardar_registros(regs)
        if cambios:
            self.log(f"🔄 REGISTROS ACTUALIZADOS desde la lista de personal: {len(cambios)} persona(s) ({', '.join(cambios[:10])}{'…' if len(cambios) > 10 else ''})")
        return len(cambios)

    def verificar_vigente(self, chat, r, regs):
        """En cada reporte vuelve a mirar la lista: si lo quitaron, ya no puede reportar (si solo le corrigieron el número, sigue)."""
        pers = self._pers_de_registro(r)
        if not pers:
            regs.pop(str(chat), None)
            self.guardar_registros(regs)
            self.sesiones.pop(chat, None)
            self.enviar(chat, self.MSG_NO_REG + '\n\nSi ya lo agregaron, escribe /start y comparte tu número otra vez.', {'remove_keyboard': True})
            return False
        self.vincular(r, pers)
        self.guardar_registros(regs)
        return True

    def teclado_ubicacion(self):
        return {'keyboard': [[{'text': '📍 Enviar mi ubicación', 'request_location': True}], [{'text': 'cancelar'}, {'text': '🚪 Salir'}]], 'resize_keyboard': True, 'one_time_keyboard': True}

    def pedir_ubicacion(self, chat, s):
        if s.get('remoto'):
            s['lat'] = s['lon'] = s['distancia_m'] = None
            return self.siguiente(chat, s)
        s['paso'] = 'ubicacion'
        return self.enviar(chat, '📍 Comparte tu <b>ubicación actual</b> con el botón de abajo (activa el GPS).\nAsí confirmamos que estás en la institución.', self.teclado_ubicacion())

    def pedir_foto(self, chat, s):
        s['paso'] = 'foto'
        que = {'test': 'del <b>test de conexión</b> (pantalla del equipo o del test)', 'inundacion': 'de la <b>inundación</b> (dónde está el agua y el equipo)',
               'equipo': 'del <b>equipo averiado</b> (que se vean las luces)', 'conexion': 'del <b>test de conexión</b> o del error en pantalla',
               'luz': 'del <b>recinto sin luz</b> o del medidor', 'enlace': 'del <b>test de conexión</b>'}.get(s.get('tipo'), 'del test de conexión')
        d = s.get('distancia_m')
        ok = '' if d is None or s.get('remoto') else (f'✅ Estás en el recinto ({d} m).\n\n' if d <= self.margen() else f'🚩 Quedará marcado: a {d/1000:.1f} km del recinto.\n\n')
        if self.foto_opcional(s):
            return self.enviar(chat, ok + f'📷 Si puedes, envía una <b>foto</b> {que}. Si no, pulsa <b>Sin foto</b>.',
                               {'keyboard': [[{'text': 'Sin foto'}], [{'text': 'cancelar'}]], 'resize_keyboard': True, 'one_time_keyboard': True})
        return self.enviar(chat, ok + f'📷 Toma <b>ahora</b> una <b>foto</b> {que}.\nUsa el clip 📎 → <b>Cámara</b>. No se aceptan fotos reenviadas.')

    def fijar_recinto(self, s, cod, rec, r):
        from personal import ROLES
        s.update(codigo=cod, recinto=rec.get('localidad') or rec.get('recinto', ''), provincia=rec.get('provincia', ''),
                 canton=rec.get('canton_inf') or rec.get('canton', ''), grupo=rec.get('grupo', ''), coordenadas=rec.get('coordenadas', ''),
                 coordenadas_orig=rec.get('coordenadas_orig', ''), contingencia=rec.get('contingencia', ''),
                 estado_hoja=rec.get('estado', ''), rol=ROLES.get((r.get('roles') or {}).get(cod, ''), 'Supervisor' if r.get('supervisor') else 'Otro recinto' if r.get('recintos') else ''))

    def resumen(self, s):
        d = s.get('distancia_m')
        lugar = ('🧭 Reporte remoto de supervisor' if s.get('remoto') else '❔ recinto sin coordenadas' if d is None
                 else (f'✅ En el recinto ({d} m)' if d <= self.margen() else f'🚩 LEJOS DEL RECINTO ({d/1000:.1f} km)'))
        lineas = [f"📋 <b>{NOMBRE_TIPO.get(s.get('tipo'), 'Reporte')}</b>", f"🏫 <b>{s.get('codigo')} · {s.get('recinto')}</b>",
                  f"{s.get('provincia', '')} · {s.get('canton', '')}" + (f" · 👤 {s['rol']}" if s.get('rol') else ''),
                  (f"📶 Enlace: <b>{CORTO_ESTADO.get(s.get('conexion'), '—')}</b>" if s.get('conexion') else '📶 Enlace: —')
                  + ('  ⚠️ (el monitoreo decía CAÍDO)' if s.get('coincide_hoja') is False and s.get('conexion') == 'ok' else '')
                  + ('  ⚠️ (el monitoreo decía ACTIVO)' if s.get('coincide_hoja') is False and s.get('conexion') != 'ok' else '')]
        if s.get('inundacion'):
            lineas.append('🌊 Inundación: <b>' + NOMBRE_INUNDACION.get(s['inundacion'], s['inundacion']) + '</b>')
        if s.get('equipo'):
            lineas.append('🔧 Equipo averiado: <b>' + NOMBRE_EQUIPO.get(s['equipo'], s['equipo']) + '</b>')
        if s.get('luz'):
            lineas.append('💡 Luz: <b>' + ('Sí hay' if s['luz'] == 'si' else 'NO hay') + '</b>' + (f" ({NOMBRE_LUZ_DESDE.get(s.get('luz_desde'), '')})" if s.get('luz_desde') else ''))
        if s.get('causa'):
            lineas.append('🔍 Causa: <b>' + NOMBRE_CAUSA.get(s['causa'], s['causa']) + '</b>')
        if s.get('luces'):
            lineas.append('🔦 Luces del equipo: ' + NOMBRE_LUCES.get(s['luces'], s['luces']))
        if s.get('reinicio'):
            lineas.append('🔄 Reinicio: ' + NOMBRE_REINICIO.get(s['reinicio'], s['reinicio']))
        if s.get('seguridad'):
            lineas.append('🚓 Seguridad: <b>' + ('Sí hay' if s['seguridad'] == 'si' else 'NO hay') + '</b>')
        nv = s.get('novedades') or []
        lineas.append('📌 Novedades: ' + (', '.join(dict(NOVEDADES).get(n, n) for n in nv) if nv else 'Ninguna'))
        lineas.append('📍 ' + lugar)
        lineas.append('📷 ' + ('Foto del test adjunta' if s.get('foto_id') else 'Sin foto'))
        if s.get('comentario'):
            lineas.append('💬 ' + s['comentario'])
        return '\n'.join(lineas)

    def admins(self):
        return [int(k) for k, v in list(self.registros().items()) if v.get('estado') == 'aprobado' and v.get('avisos')]

    def avisar_admins(self, texto):
        for a in self.admins():
            self.enviar(a, texto)

    # ------------------------------------------------------------ acciones desde la web
    def cambiar_registro(self, chat_id, accion):
        regs = self.registros()
        r = regs.get(str(chat_id))
        if not r:
            return False
        if accion == 'aprobar':
            if self.personal and r.get('sugeridos'):
                self.personal.actualizar_telefono_cedula(r.get('cedula'), r.get('telefono'))
                self.vincular(r, self.personal.por_ids(r.pop('sugeridos')))
            r['estado'] = 'aprobado'
            self.enviar(int(chat_id), '✅ Tu registro fue <b>aprobado</b>. Ya puedes enviar reportes con 📝 Nuevo reporte.', self.teclado_menu())
        elif accion == 'bloquear':
            r['estado'] = 'bloqueado'
            self.sesiones.pop(int(chat_id), None)
        elif accion == 'avisos_si':
            r['avisos'] = True
        elif accion == 'avisos_no':
            r['avisos'] = False
        elif accion == 'borrar':
            regs.pop(str(chat_id), None)
        self.guardar_registros(regs)
        return True

    def vincular_codigos(self, chat_id, codigos):
        regs = self.registros()
        r = regs.get(str(chat_id))
        if not r:
            return False
        r['recintos'] = sorted({c for c in codigos if c})
        self.guardar_registros(regs)
        return True

    def marcar_revisado(self, rid, valor=True):
        with self.lock:
            lista = self.leer_json(self.f_rep, [])
            for x in lista:
                if x.get('id') == rid:
                    x['revisado'] = bool(valor)
            self.guardar_json(self.f_rep, lista)

    # =====================================================================
    #  REPORTE POR MENÚ (versión actual): escuela → ubicación (≤300 m) → menú
    #  📷 Test de conexión · ⚠️ Problemas · 💬 Comentario · ✅ Terminar
    #  Cada parte se guarda al terminarla y se vuelve al menú.
    # =====================================================================
    PROBLEMAS_MENU = [('luz', '💡 Luz (energía eléctrica)'), ('inundacion', '🌊 Inundación'), ('equipo', '🔧 Equipo averiado / no prende'),
                      ('cable', '🧵 Cable, antena o fibra dañada'), ('acceso', '🚫 No dejan entrar / recinto cerrado'),
                      ('seguridad', '🚓 No hay policía / seguridad'), ('otro', '📝 Otro problema')]

    def en_sitio_obligatorio(self, s):
        return not s.get('remoto')          # operador / asistente: debe estar en la institución

    def limite_m(self, s=None):
        """Distancia máxima a la escuela: la de la persona (si se puso en Personal) o la general de Configuración."""
        if s and s.get('radio_m'):
            return int(s['radio_m'])
        return self.margen()

    def radio_persona(self, r, cod):
        try:
            for p_ in (self.personal.por_ids(r.get('personas')) if self.personal else []):
                if p_.get('codigo') == cod and str(p_.get('radio_m') or '').isdigit():
                    return max(20, int(p_['radio_m']))   # excepción por persona
        except Exception:
            pass
        return None

    def procesar(self, u):
        if 'callback_query' in u:
            q = u['callback_query']
            self.log(f"botón {q.get('message', {}).get('chat', {}).get('id')}: {q.get('data', '')}")
            return self.boton(q)
        m = u.get('message') or {}
        chat = m.get('chat', {}).get('id')
        if not chat or m.get('chat', {}).get('type') != 'private':
            return
        txt = (m.get('text') or '').strip()
        tipo = 'texto' if txt else 'foto' if m.get('photo') else 'ubicación' if m.get('location') else 'contacto' if m.get('contact') else 'documento' if m.get('document') else 'otro'
        self.log(f"mensaje {chat} ({tipo}): {txt[:80]}")
        regs = self.registros()
        r = regs.get(str(chat))
        if self.atender_bloqueado(chat, (m.get('contact') or {}).get('phone_number') or (r or {}).get('telefono', ''), m):
            return
        if r is None or r.get('estado') in ('registrando', 'pendiente'):
            return self.registro(chat, m, txt, regs)
        if r.get('estado') == 'bloqueado':
            return self.enviar(chat, '⛔ Tu usuario no está autorizado para enviar reportes. Contáctate con tu supervisor.', {'remove_keyboard': True})
        t = txt.lower()
        if t in ('🚪 salir', '/salir', 'salir'):
            return self.salir(chat, regs, 'salir')
        if self.inactivo(chat):
            return self.salir(chat, regs, 'inactividad')
        s = self.sesiones.get(chat)
        if s and time.time() - s.get('ultimo', s.get('inicio', time.time())) > self.limite_sesion(s):
            self.sesiones.pop(chat, None)
            s = None
            self.enviar(chat, '⌛ El reporte anterior se cerró por inactividad (lo que alcanzaste a hacer quedó guardado). Empieza uno nuevo.')
        if s:
            s['ultimo'] = time.time()
        if t in ('/cancelar', 'cancelar'):
            return self.cancelar(chat, s)
        if t in ('/start', '/ayuda', 'ayuda', 'ℹ️ ayuda', '/menu', 'menu', 'menú'):
            if not self.verificar_vigente(chat, r, regs):
                return
            return self.enviar(chat, self.texto_ayuda2(r), self.teclado_menu(chat))
        if t in ('/misreportes', '📋 mis reportes', 'mis reportes'):
            return self.mis_reportes(chat)
        if t in ('📊 estado de mi grupo', '/migrupo', '📊 estado general (todo guayas)', '/estado') and r.get('supervisor'):
            return self.estado_de_grupo(chat, r)
        if t in ('/reportar', '📝 nuevo reporte', 'reportar', 'nuevo reporte'):
            if not self.verificar_vigente(chat, r, regs):
                return
            return self.iniciar_reporte(chat, r)
        if not s:
            return self.enviar(chat, self.txt_usa_menu(chat, r, 'tu escuela'), self.teclado_menu(chat))
        paso = s['paso']
        if paso == 'codigo':
            return self.paso_codigo(chat, r, s, txt)
        if paso == 'ubicacion':
            return self.paso_ubicacion2(chat, r, s, m)
        if paso == 'ubic_auto':
            return self.paso_ubic_auto(chat, r, s, m)
        if paso == 'motivo_reemplazo':
            return self.paso_motivo(chat, r, s, txt)
        if paso == 'ubic_sup':
            return self.paso_ubic_sup(chat, r, s, m)
        if paso.startswith('foto:'):
            return self.paso_foto2(chat, r, s, m, txt, paso[5:])
        if paso in ('comentario', 'comentario_otro'):
            if not txt or t in ('sin comentario', '/saltar'):
                if paso == 'comentario_otro':
                    return self.enviar(chat, '✍️ Describe el problema con un texto (obligatorio).')
                return self.menu_reporte(chat, s)
            if paso == 'comentario_otro':
                s['otro'] = txt[:600]
                self.marcar_problema(s, 'otro')
            else:
                s['comentario'] = ((s.get('comentario') or '') + ('\n' if s.get('comentario') else '') + txt)[:1200]
            return self.guardar_parte(chat, r, s, 'Comentario guardado' if paso == 'comentario' else 'Problema guardado')
        return self.enviar(chat, '👆 Usa los <b>botones</b> del último mensaje, o escribe /cancelar.')

    def texto_ayuda2(self, r):
        sup = r.get('supervisor')
        return (f"Hola <b>{nombre_propio(r.get('nombre', ''))}</b> 👋\n\n"
                "<b>📝 Nuevo reporte</b>\n" + ("1. Eliges la escuela (código, código de CDA o nombre) y desde dónde reportas\n2. Si estás en la escuela o en otro lugar, envías tu ubicación\n" if sup else
                  f"1. Envías tu <b>ubicación</b>: el bot encuentra solo tu escuela (debes estar a <b>{self.limite_m()} m o menos</b>)\n2. La llegada queda marcada sola por el GPS\n")
                + "3. El bot te guía <b>en orden</b>, un paso a la vez (Sí / No y foto):\n   1️⃣ 🛣️ Llegada al punto\n   2️⃣ 🚪 Ingreso a la unidad educativa\n"
                  "   3️⃣ 🚓 Seguridad (Policía y Militares)\n   4️⃣ 💡 Energía eléctrica\n   5️⃣ 🌊 Inundación\n   6️⃣ 📶 Conexión (test; la foto es obligatoria)\n"
                  "4. Al final ves el <b>resumen</b>: puedes corregir cualquier paso, agregar un comentario y pulsar <b>✅ ENVIAR REPORTE</b>.\n"
                  "Si no se pudo llegar o entrar, el bot salta solo los pasos que no aplican.\n\n🚪 <b>Salir</b> cierra la sesión. Tras 40 min sin uso se cierra sola.\n\n"
                  "<b>📋 Mis reportes</b> — tus últimos reportes.\n"
                + (("<b>📊 Estado de mi grupo</b> — cuántos enlaces activos y caídos hay en tus unidades educativas.\n" if r.get('grupo_sup') else
                    "<b>📊 Estado general</b> — el total de Guayas, por grupo, y los enlaces caídos.\n") if sup else '')
                + "\nEn cualquier momento escribe /cancelar.")

    def cancelar(self, chat, s):
        self.sesiones.pop(chat, None)
        if s and s.get('rid'):
            self.actualizar_reporte(s['rid'], {'estado_reporte': 'cancelado'})
            return self.enviar(chat, 'Reporte cancelado. (Las partes ya guardadas quedan como reporte cancelado.)', self.teclado_menu(chat))
        return self.enviar(chat, 'Reporte cancelado. No se guardó nada.', self.teclado_menu(chat))

    # ---- después de elegir la escuela
    def pedir_tipo(self, chat, s):     # reemplaza el menú de tipos: ahora va la ubicación y luego el menú
        s.setdefault('problemas', []); s.setdefault('fotos', [])
        if self.en_sitio_obligatorio(s):
            s['paso'] = 'ubicacion'
            cab = s.pop('cabecera', '')
            return self.enviar(chat, (cab + '\n\n' if cab else '') + f"📍 Envía tu <b>ubicación actual</b> con el botón de abajo (GPS encendido).\n"
                               f"Solo es válida si estás a <b>{self.limite_m(s)} m o menos</b> de la escuela.", self.teclado_ubicacion())
        s['lat'] = s['lon'] = s['distancia_m'] = None
        s['paso'] = 'lugar'
        cab = s.pop('cabecera', '')
        return self.preguntar(chat, (cab + '\n\n' if cab else '') + '🧭 ¿Desde <b>dónde</b> estás reportando?', self.LUGARES_SUP, 'lg')

    LUGARES_SUP = [('escuela', '🏫 Estoy en la escuela'), ('cpe', '🏢 Estoy en el CPE (delegación)'), ('otro', '📍 Otro lugar (envío mi ubicación)')]

    def texto_lugar(self, s):
        d = s.get('distancia_m')
        if not s.get('remoto'):
            return f'en la escuela ({d} m)' if d is not None else 'escuela sin coordenadas (sin verificar)'
        lg = s.get('lugar_sup')
        if lg == 'cpe':
            dc = s.get('cpe_dist')
            return ('CPE (delegación) — verificado por GPS a ' + f'{dc} m' if dc is not None else 'CPE (delegación) — sin verificar (falta la ubicación del CPE en Configuración)') + ' — supervisor'
        if lg == 'escuela':
            return f'en la escuela ({d} m) — supervisor' if d is not None else 'en la escuela — supervisor (escuela sin coordenadas)'
        if lg == 'otro':
            return ('otro lugar' + (f' a {d/1000:.1f} km de la escuela' if d is not None and d >= 1000 else f' a {d} m de la escuela' if d is not None else '')) + ' — supervisor'
        return '<i>pendiente</i>'

    def pedir_policia(self, chat, s):
        s['paso'] = 'seg_pol'
        return self.preguntar(chat, '🚓 ¿La <b>Policía</b> se encuentra en el sitio?', [('si', '✅ Sí está'), ('no', '❌ No está')], 'sp', 2)

    def paso_ubic_sup(self, chat, r, s, m):
        loc = m.get('location')
        if not loc or m.get('forward_origin') or m.get('forward_date') or m.get('venue'):
            return self.enviar(chat, '📍 Pulsa <b>📍 Enviar mi ubicación</b> (ubicación actual, no reenviada).', self.teclado_ubicacion())
        c = parse_coord(s.get('coordenadas'))
        d, s['punto_ref'], _ = dist_ref(c, parse_coord(s.get('coordenadas_orig')), loc['latitude'], loc['longitude']) if c else (None, '', None)
        if s.get('lugar_sup') == 'cpe':
            cc = parse_coord(self.cfg().get('cpe_coordenadas', ''))
            radio = int(self.cfg().get('cpe_radio') or 300)
            if cc:
                dc = distancia_m(cc[0], cc[1], loc['latitude'], loc['longitude'])
                if dc > radio:
                    self.log(f"CPE RECHAZADO {chat}: a {dc} m del CPE")
                    s['paso'] = 'lugar'
                    txt = f'{dc/1000:.1f} km' if dc >= 1000 else f'{dc} m'
                    return self.preguntar(chat, self.rechazo(f'usted está <b>FUERA del CPE</b> (la delegación está a <b>{txt}</b>; se permite hasta {radio} m).',
                                                             'si no está en el CPE, elija <b>«Otro lugar»</b> o «Estoy en la escuela» 👇'), self.LUGARES_SUP, 'lg')
                s['cpe_dist'] = dc
            else:
                s['cpe_dist'] = None
        s.update(lat=loc['latitude'], lon=loc['longitude'], precision_m=loc.get('horizontal_accuracy'), distancia_m=d)
        aviso = ''
        if s.get('lugar_sup') == 'escuela' and d is not None and d > self.limite_m(s):
            self.log(f"ESCUELA RECHAZADA (supervisor) {chat}: a {d} m de {s.get('codigo')}")
            s['paso'] = 'lugar'
            txt = f'{d/1000:.1f} km' if d >= 1000 else f'{d} m'
            return self.preguntar(chat, self.rechazo(f"usted <b>NO está en el punto</b>: la escuela {s.get('codigo')} está a <b>{txt}</b> (se permite hasta {self.limite_m(s)} m).",
                                                     'si no está en la escuela, elija <b>«Otro lugar»</b> o <b>«Estoy en el CPE»</b> 👇 (o acérquese y vuelva a enviar la ubicación).'),
                                  self.LUGARES_SUP, 'lg')
        if s.get('lugar_sup') == 'escuela' and d is not None:
            aviso = f'✅ Verificado: está en la escuela (a {d} m).'
        elif s.get('lugar_sup') == 'escuela':
            aviso = '⚠️ La escuela no tiene coordenadas en la hoja: queda como <b>sin verificar</b>.'
        self.enviar(chat, '✅ Ubicación recibida: ' + self.texto_lugar(s), self.teclado_menu(chat))
        return self.menu_reporte(chat, s, aviso)

    UBIC_VALIDA_SEG = 20 * 60      # al terminar, si la ubicación tiene más de 20 min se vuelve a pedir

    def validar_ubicacion(self, chat, r, s, m):
        """True si la ubicación es válida (≤300 m y GPS ±300 m). Si no, responde y devuelve False."""
        loc = m.get('location')
        lim = self.limite_m(s)
        if not loc:
            self.enviar(chat, '📍 La ubicación es <b>obligatoria</b>. Pulsa <b>📍 Enviar mi ubicación</b>.', self.teclado_ubicacion())
            return False
        if m.get('forward_origin') or m.get('forward_date') or m.get('venue'):
            self.enviar(chat, self.rechazo('la ubicación es <b>reenviada o elegida en el mapa</b>.', 'pulsa <b>📍 Enviar mi ubicación</b> para mandar la actual.'), self.teclado_ubicacion())
            return False
        prec = loc.get('horizontal_accuracy')
        if prec and prec > lim:
            self.enviar(chat, self.rechazo(f'el GPS tiene <b>poca precisión</b> (±{int(prec)} m; se necesita ±{lim} m o mejor).', 'sal a un lugar abierto, espera unos segundos y envíala otra vez.'), self.teclado_ubicacion())
            return False
        c = parse_coord(s.get('coordenadas'))
        d, s['punto_ref'], _ = dist_ref(c, parse_coord(s.get('coordenadas_orig')), loc['latitude'], loc['longitude']) if c else (None, '', None)
        if d is not None and d > lim:
            s['intentos_fuera'] = s.get('intentos_fuera', 0) + 1
            self.log(f"UBICACIÓN RECHAZADA {chat}: {d} m de {s['codigo']} (intento {s['intentos_fuera']})")
            txt = f'{d/1000:.1f} km' if d >= 1000 else f'{d} m'
            self.registrar_fuera(chat, r, s, loc, d, prec)
            self.enviar(chat, f"⛔ <b>Usted no puede enviar este reporte</b> porque está <b>fuera de la ubicación</b> de la unidad educativa.\n\n"
                              f"🏫 {s['codigo']} · {s['recinto']}\n📏 Está a <b>{txt}</b>. Debe estar a <b>{lim} m o menos</b>.\n\n"
                              "Cuando esté en la institución, pulse otra vez <b>📍 Enviar mi ubicación</b>, o /cancelar.\n"
                              "<i>El intento queda registrado y se avisa a su supervisor.</i>", self.teclado_ubicacion())
            return False
        s.update(lat=loc['latitude'], lon=loc['longitude'], precision_m=prec, distancia_m=d, ubic_ts=time.time(), sin_coordenadas=c is None)
        return True

    def registrar_fuera(self, chat, r, s, loc, d, prec):
        """Deja constancia del intento fuera de la escuela (una ficha por sesión) y avisa al supervisor."""
        datos = self.datos_reporte(r, s, chat)
        datos.update(lat=loc['latitude'], lon=loc['longitude'], precision_m=prec, distancia_m=d, lejos=True,
                     estado_reporte='fuera', intentos_fuera=s['intentos_fuera'], ultimo_intento=time.strftime('%Y-%m-%d %H:%M:%S'))
        try:
            if s.get('rid_fuera'):
                self.actualizar_reporte(s['rid_fuera'], datos)
            else:
                datos.update(fecha=time.strftime('%Y-%m-%d %H:%M:%S'), revisado=False)
                s['rid_fuera'] = self.agregar_reporte(datos, dia=False)
        except Exception as e:
            self.log(f'no se pudo registrar intento fuera: {e}')
        if s['intentos_fuera'] == 1:
            txt = f'{d/1000:.1f} km' if d >= 1000 else f'{d} m'
            aviso = (f"⛔ <b>Intento de reporte FUERA de la escuela</b>\n👤 {nombre_propio(r.get('nombre', ''))} ({s.get('rol', '')}) {r.get('telefono', '')}\n"
                     f"🏫 {s['codigo']} · {s['recinto']}\n📏 Estaba a <b>{txt}</b> (límite {self.limite_m(s)} m)")
            for a in self.destinatarios({'grupo': s.get('grupo', '')}, chat):
                try:
                    self.enviar(a, aviso)
                except Exception:
                    pass

    def paso_ubicacion2(self, chat, r, s, m):
        if not self.validar_ubicacion(chat, r, s, m):
            return None
        if s.get('rid_fuera'):     # llegó a la escuela: la ficha de intento queda como antecedente
            self.actualizar_reporte(s['rid_fuera'], {'estado_reporte': 'fuera', 'nota': 'luego envió desde la escuela'})
        d = s.get('distancia_m')
        self.enviar(chat, (f'✅ Ubicación válida: está en la escuela ({d} m).' if d is not None else
                           '✅ Ubicación recibida. ⚠️ Esta escuela no tiene coordenadas registradas: el reporte quedará marcado <b>sin verificar</b>.'),
                    self.teclado_menu(chat))
        if s.pop('fin_pendiente', False):
            return self.finalizar(chat, r, s)
        return self.menu_reporte(chat, s)

    def inactivo(self, chat):
        """Más de 40 min sin usar el bot → la sesión se cierra (hay que volver a iniciar sesión con el número)."""
        act = self.__dict__.setdefault('actividad', {})
        ahora = time.time()
        ult = act.get(chat, ahora)          # tras reiniciar el programa se cuenta desde ahora
        act[chat] = ahora
        return ahora - ult > self.limite_sesion(self.sesiones.get(chat))

    FLAGS_SALIR = ('avisos', 'sugeridos')

    def _f_flags_salir(self):
        return self.base / 'telegram_flags_salir.json'

    def _guardar_flags_salir(self, r):
        """Al «salir» se borra el registro; lo que NO sale de la lista de personal (avisos del admin, sugeridos) se guarda por número."""
        try:
            if not isinstance(r, dict) or not r.get('telefono'):
                return
            from personal import norm_tel
            fl = {k: r[k] for k in self.FLAGS_SALIR if k in r}
            if not fl:
                return
            with self.lock:
                d = self.leer_json(self._f_flags_salir(), {})
                d[norm_tel(r['telefono'])] = fl
                self.guardar_json(self._f_flags_salir(), d)
        except Exception as e:
            self.log(f'ERROR guardando flags al salir: {e!r}')

    def _restaurar_flags_salir(self, r, tel):
        try:
            from personal import norm_tel
            with self.lock:
                d = self.leer_json(self._f_flags_salir(), {})
                fl = d.pop(norm_tel(tel), None)
                if fl:
                    r.update({k: v for k, v in fl.items() if k in self.FLAGS_SALIR})
                    self.guardar_json(self._f_flags_salir(), d)
        except Exception as e:
            self.log(f'ERROR devolviendo flags al volver a entrar: {e!r}')

    @property
    def f_salidos(self):
        return self.base / 'telegram_salidos.json'

    def salidos(self):
        """{chat: {nombre, roles, recintos, personas, telefono, cedula, fecha_salida}} de quienes escribieron «salir» (se guarda por fecha del archivo)."""
        try:
            mt = self.f_salidos.stat().st_mtime if self.f_salidos.exists() else 0
        except Exception:
            mt = 0
        c = self.__dict__.get('_salidos_cache')
        if c is None or mt != self.__dict__.get('_salidos_mt'):
            c = self.leer_json(self.f_salidos, {})
            if not isinstance(c, dict):
                c = {}
            self._salidos_cache, self._salidos_mt = c, mt
        return c

    def _archivar_salida(self, chat, r):
        """Antes de borrar el registro: guarda quién era (últimos 5000). Los teléfonos solo viven aquí; la web nunca los muestra."""
        if not isinstance(r, dict) or r.get('estado') != 'aprobado':
            return
        with self.lock:
            d = dict(self.salidos())
            d.pop(str(chat), None)
            d[str(chat)] = {'nombre': r.get('nombre') or r.get('nombre_tg') or '', 'roles': r.get('roles') or {}, 'recintos': list(r.get('recintos') or []),
                            'personas': list(r.get('personas') or []), 'telefono': r.get('telefono', ''), 'cedula': r.get('cedula', ''),
                            'supervisor': bool(r.get('supervisor')), 'autoridad': bool(r.get('autoridad')),
                            'fecha_salida': time.strftime('%Y-%m-%d %H:%M:%S')}
            if len(d) > 5000:
                for k in sorted(d, key=lambda k: d[k].get('fecha_salida', ''))[:len(d) - 5000]:
                    d.pop(k, None)
            self.guardar_json(self.f_salidos, d)
            self._salidos_cache = None

    def salir(self, chat, regs, motivo):
        s = self.sesiones.pop(chat, None)
        if s and s.get('rid'):
            self.actualizar_reporte(s['rid'], {'estado_reporte': 'cancelado' if motivo == 'salir' else 'incompleto'})
        try:
            self._archivar_salida(chat, regs.get(str(chat)))       # 🗄️ queda quién era (nombre, roles, recintos) para el historial / «Conectados»
        except Exception as e_:
            self.log(f'ERROR archivando la salida de {chat}: {e_!r}')
        self._guardar_flags_salir(regs.get(str(chat)))      # 🛡️ avisos del admin / supervisor: se conservan por teléfono para devolverlos al volver a entrar
        regs.pop(str(chat), None)          # debe volver a identificarse con su número
        self.guardar_registros(regs)
        self.__dict__.setdefault('actividad', {}).pop(chat, None)
        self.log(f"SESIÓN CERRADA {chat} ({motivo})")
        boton = {'keyboard': [[{'text': '📱 Iniciar sesión (compartir mi número)', 'request_contact': True}]], 'resize_keyboard': True, 'one_time_keyboard': True}
        if motivo == 'salir':
            txt = '🚪 <b>Saliste del bot.</b>' + (' El reporte que estaba abierto se canceló.' if s else '')
        else:
            txt = '🔒 <b>Tu sesión se cerró</b> por más de 40 minutos sin actividad.' + (' Lo que alcanzaste a guardar quedó como reporte <b>incompleto</b>.' if s else '')
        return self.enviar(chat, txt + '\n\nPara volver a entrar pulsa <b>📱 Iniciar sesión</b>.', boton)

    # ---- menú principal del reporte
    def menu_reporte(self, chat, s, aviso=''):
        s['paso'] = 'menu'
        test = s.get('conexion')
        est = []
        est.append('📷 Test de conexión: ' + (f"<b>{CORTO_ESTADO.get(test)}</b>" + (' · con foto' if s.get('foto_test') else ' · sin foto') if test else '<i>pendiente</i>'))
        pb = [dict(self.PROBLEMAS_MENU).get(p, p) for p in s.get('problemas', [])]
        est.append('⚠️ Problemas: ' + (', '.join(pb) if pb else '<i>ninguno</i>'))
        SN = {'si': 'Sí', 'no': 'NO'}
        est.append('🚓 Policía / 🪖 FF.AA.: ' + (SN.get(s.get('policia'), '—') + ' / ' + SN.get(s.get('ffaa'), '—') if s.get('policia') else '<i>pendiente</i>'))
        if s.get('comentario'):
            est.append('💬 Comentario: ' + s['comentario'][:80])
        est.append('📍 Desde: ' + self.texto_lugar(s))
        cab = f"🏫 <b>{s['codigo']} · {s['recinto']}</b>"
        txt = (aviso + '\n\n' if aviso else '') + cab + '\n' + '\n'.join(est) + '\n\n¿Qué quieres hacer?'
        filas = [[{'text': ('✅ ' if test else '') + '📷 Test de conexión (foto + enlace)', 'callback_data': 'h:test'}],
                 [{'text': '⚠️ Reportar un problema', 'callback_data': 'h:prob'}],
                 [{'text': ('✅ ' if s.get('policia') else '') + '🚓 Policía y FF.AA. en el sitio', 'callback_data': 'h:seg'}],
                 [{'text': '💬 Agregar comentario', 'callback_data': 'h:com'}],
                 [{'text': '✅ Terminar y enviar', 'callback_data': 'h:fin'}],
                 [{'text': '❌ Cancelar reporte', 'callback_data': 'x:cancelar'}, {'text': '🚪 Salir', 'callback_data': 'x:salir'}]]
        return self.enviar(chat, txt, inline=filas)

    def menu_problemas(self, chat, s, texto='⚠️ ¿Qué <b>problema</b> hay en la escuela?'):
        s['paso'] = 'problemas'
        filas = [[{'text': ('☑️ ' if k in s.get('problemas', []) else '') + t, 'callback_data': 'p:' + k}] for k, t in self.PROBLEMAS_MENU]
        filas.append([{'text': '↩️ Volver al menú', 'callback_data': 'p:volver'}])
        return self.enviar(chat, texto, inline=filas)

    def pedir_foto2(self, chat, s, para, texto):
        s['paso'] = 'foto:' + para
        opcional = s.get('remoto')
        como = ('\n\n📸 <b>Cómo tomar la foto:</b>\n1️⃣ Toca el <b>clip 📎</b> (abajo, junto a donde se escribe el mensaje)\n'
                '2️⃣ Toca el ícono de la <b>cámara</b> 📷 y toma la foto\n3️⃣ Pulsa <b>enviar</b> ➤\n'
                '<i>(Telegram no permite un botón que abra la cámara; siempre es con el clip 📎.)</i>')
        if opcional:
            return self.enviar(chat, texto + como + '\n\nSi no tienes foto, pulsa <b>Sin foto</b>.', {'keyboard': [[{'text': 'Sin foto'}], [{'text': 'cancelar'}]], 'resize_keyboard': True, 'one_time_keyboard': True})
        return self.enviar(chat, texto + como + '\nNo se aceptan fotos reenviadas ni archivos.', {'remove_keyboard': True})

    def paso_foto2(self, chat, r, s, m, txt, para):
        nombre = None
        if s.get('remoto') and txt.lower() in ('sin foto', '/sinfoto'):
            nombre = ''
        else:
            if m.get('forward_origin') or m.get('forward_date'):
                return self.enviar(chat, '⚠️ No se aceptan fotos <b>reenviadas</b>. Tómala ahora con la cámara 📷.')
            fotos = m.get('photo')
            if not fotos:
                if m.get('document'):
                    return self.enviar(chat, '⚠️ Envíala como <b>foto</b>, no como archivo (clip 📎 → Cámara).')
                return self.enviar(chat, '📷 Falta la <b>foto</b>. Tómala ahora con la cámara (clip 📎 → Cámara).')
            mejor = max(fotos, key=lambda f: f.get('file_size', 0) or f.get('width', 0))
            if (mejor.get('width') or 999) < 320:
                return self.enviar(chat, '⚠️ La foto es muy pequeña. Envíala otra vez con buena calidad.')
            nombre = f"{time.strftime('%Y-%m-%d')}/{time.strftime('%Y%m%d_%H%M%S')}_{s['codigo']}_{para}_{chat}.jpg"
            try:
                nombre = self.bajar_foto(mejor['file_id'], nombre)
            except Exception as e:
                self.log(f'ERROR bajando foto {chat}: {e!r}')
                return self.enviar(chat, '⚠️ No pude descargar la foto. Envíala otra vez.')
            s['fotos'].append({'parte': para, 'foto': nombre, 'hora': time.strftime('%H:%M:%S')})
        if para == 'test':
            s['foto_test'] = nombre
            s['paso'] = 'enlace'
            return self.preguntar(chat, '📶 Según el test, ¿cómo está el <b>enlace</b> (internet)?',
                                  [('ok', '✅ Enlace ACTIVO (sí hay internet)'), ('sin', '❌ Enlace CAÍDO (no hay internet)'),
                                   ('lento', '⚠️ Intermitente o muy lento'), ('login', '🔑 Hay internet pero no ingresa al sistema')], 'cx')
        if nombre:
            s.setdefault('fotos_problema', {})[para] = nombre
        return self.guardar_parte(chat, r, s, '✅ ' + dict(self.PROBLEMAS_MENU).get(para, 'Problema') + ' guardado')

    def marcar_problema(self, s, k):
        s.setdefault('problemas', [])
        if k not in s['problemas']:
            s['problemas'].append(k)

    def boton(self, q):
        chat = q['message']['chat']['id']
        msg = q['message']['message_id']
        data = q.get('data', '')
        try:
            self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
        except Exception:
            pass
        regs = self.registros()
        r = regs.get(str(chat), {})
        s = self.sesiones.get(chat)
        if r.get('estado') != 'aprobado':
            return self.editar(chat, msg, '⛔ No estás registrado. Escribe /start.')
        if data == 'x:salir':
            self.editar(chat, msg, '🚪 Saliste.')
            return self.salir(chat, regs, 'salir')
        if self.inactivo(chat):
            self.editar(chat, msg, '🔒 Sesión cerrada por inactividad.')
            return self.salir(chat, regs, 'inactividad')
        if data == 'x:cancelar':
            self.editar(chat, msg, '❌ Cancelado.')
            return self.cancelar(chat, s)
        if not s:
            return self.editar(chat, msg, '⌛ Este reporte ya no está activo. Pulsa 📝 Nuevo reporte.')
        s['ultimo'] = time.time()
        pref, _, val = data.partition(':')
        paso = s['paso']
        if pref == 'mr' and paso == 'codigo':
            if val == 'otro':
                return self.editar(chat, msg, '🔎 Escribe el <b>código del recinto</b>, el <b>código de CDA</b> o parte del <b>nombre de la escuela</b>:') if s.get('remoto') else None
            if not s.get('remoto') and val not in (r.get('recintos') or []):
                return self.editar(chat, msg, '⛔ Esa escuela no está asignada a ti.')
            rec = self.buscar(val)
            if not rec:
                return self.editar(chat, msg, '❓ No encontré esa escuela en la hoja. Avísale a tu supervisor.')
            return self.elegir_recinto(chat, r, s, val, rec, msg)
        if pref == 'dp' and paso == 'duplicado':
            if val == 'no':
                self.sesiones.pop(chat, None)
                self.editar(chat, msg, 'Listo, no se envió otro reporte.')
                return self.enviar(chat, 'Menú 👇', self.teclado_menu(chat))
            s['dup_ok'] = True
            self.editar(chat, msg, '✅ Vamos con un reporte nuevo de esta escuela.')
            return self.pedir_tipo(chat, s)
        if pref == 'h' and paso == 'menu':
            if val == 'test':
                self.editar(chat, msg, '📷 Test de conexión')
                return self.pedir_foto2(chat, s, 'test', '📷 Toma <b>ahora</b> la <b>foto del test de conexión</b> (pantalla del equipo o del test).')
            if val == 'seg':
                self.editar(chat, msg, '🚓 Policía y FF.AA.')
                return self.pedir_policia(chat, s)
            if val == 'prob':
                self.editar(chat, msg, '⚠️ Problemas')
                return self.menu_problemas(chat, s)
            if val == 'com':
                self.editar(chat, msg, '💬 Comentario')
                s['paso'] = 'comentario'
                return self.enviar(chat, '✍️ Escribe tu <b>comentario</b>:', {'keyboard': [[{'text': 'Sin comentario'}]], 'resize_keyboard': True, 'one_time_keyboard': True})
            if val == 'fin':
                falta = []
                if not s.get('conexion'):
                    falta.append('📷 Test de conexión (foto + enlace)')
                elif not s.get('remoto') and not s.get('foto_test'):
                    falta.append('la foto del test de conexión')
                if not s.get('policia') or not s.get('ffaa'):
                    falta.append('🚓 Policía y FF.AA. en el sitio (sí o no)')
                if s.get('conexion') and s['conexion'] != 'ok' and not s.get('problemas'):
                    falta.append('⚠️ el problema (el enlace no está activo)')
                if falta:
                    return self.enviar(chat, '⚠️ Antes de terminar falta: ' + ', '.join(falta) + '.')
                if self.en_sitio_obligatorio(s) and time.time() - s.get('ubic_ts', 0) > self.UBIC_VALIDA_SEG:
                    self.editar(chat, msg, '📍 Confirmar ubicación')
                    s['paso'] = 'ubicacion'; s['fin_pendiente'] = True
                    return self.enviar(chat, '📍 Pasó un rato desde su ubicación. Para enviar, confirme que <b>sigue en la escuela</b>: pulse <b>📍 Enviar mi ubicación</b>.', self.teclado_ubicacion())
                self.editar(chat, msg, '✅ Terminando...')
                return self.finalizar(chat, r, s)
        if pref == 'cx' and paso == 'enlace':
            s['conexion'] = val
            self.editar(chat, msg, '📶 Enlace: <b>' + CORTO_ESTADO.get(val, val) + '</b>')
            h = s.get('estado_hoja')
            if val == 'ok' and h == 'FALLO':
                s['paso'] = 'discrepancia'
                return self.preguntar(chat, '⚠️ Dices que el enlace está <b>ACTIVO</b>, pero el monitoreo lo marca <b>CAÍDO</b>.\nAbre una página web en el equipo para confirmar.',
                                      [('ok', '✅ Confirmo: sí hay internet'), ('repetir', '🔁 Repetir el test')], 'dc')
            s['coincide_hoja'] = None if h not in ('FALLO', 'ACTIVO') else ((val == 'ok') == (h == 'ACTIVO'))
            return self.despues_test(chat, r, s)
        if pref == 'dc' and paso == 'discrepancia':
            if val == 'repetir':
                self.editar(chat, msg, '🔁 Repite el test.')
                s.pop('conexion', None)
                return self.pedir_foto2(chat, s, 'test', '📷 Toma otra vez la <b>foto del test de conexión</b>.')
            s['coincide_hoja'] = False
            self.editar(chat, msg, '✅ Confirmado: hay internet (quedará anotado que el monitoreo decía CAÍDO).')
            return self.despues_test(chat, r, s)
        if pref == 'sp' and paso == 'seg_pol':
            s['policia'] = val
            self.editar(chat, msg, '🚓 Policía en el sitio: <b>' + ('Sí' if val == 'si' else 'NO') + '</b>')
            s['paso'] = 'seg_ffaa'
            return self.preguntar(chat, '🪖 ¿Las <b>Fuerzas Armadas</b> se encuentran en el sitio?', [('si', '✅ Sí están'), ('no', '❌ No están')], 'sf', 2)
        if pref == 'sf' and paso == 'seg_ffaa':
            s['ffaa'] = val
            self.editar(chat, msg, '🪖 FF.AA. en el sitio: <b>' + ('Sí' if val == 'si' else 'NO') + '</b>')
            falta = s.get('policia') == 'no' or val == 'no'
            s['seguridad'] = 'no' if falta else 'si'
            if falta:
                self.marcar_problema(s, 'seguridad')
            elif 'seguridad' in s.get('problemas', []):
                s['problemas'].remove('seguridad')
            return self.guardar_parte(chat, r, s, '✅ Policía y FF.AA. guardado')
        if pref == 'lg' and paso == 'lugar':
            s['lugar_sup'] = val
            self.editar(chat, msg, '📍 Reportas desde: <b>' + dict(self.LUGARES_SUP).get(val, val) + '</b>')
            s['paso'] = 'ubic_sup'
            if val == 'cpe':
                return self.enviar(chat, '🏢 Para verificar que estás en el <b>CPE (delegación)</b>, envía tu <b>ubicación actual</b> con el botón de abajo.', self.teclado_ubicacion())
            return self.enviar(chat, '📍 Envía tu <b>ubicación actual</b> con el botón de abajo (GPS encendido).', self.teclado_ubicacion())
        if pref == 'p' and paso == 'problemas':
            if val == 'volver':
                self.editar(chat, msg, '↩️ Menú')
                return self.menu_reporte(chat, s)
            self.editar(chat, msg, '⚠️ Problema: <b>' + dict(self.PROBLEMAS_MENU).get(val, val) + '</b>')
            if val == 'luz':
                s['paso'] = 'luz'
                return self.preguntar(chat, '💡 ¿Hay <b>energía eléctrica</b> en la escuela?', [('si', '💡 Sí hay luz'), ('no', '🕯️ NO hay luz')], 'lz', 2)
            if val == 'inundacion':
                s['paso'] = 'inundacion'
                return self.preguntar(chat, '🌊 ¿Cómo está la <b>inundación</b>?', INUNDACION, 'in')
            if val == 'equipo':
                s['paso'] = 'equipo'
                return self.preguntar(chat, '🔧 ¿Qué <b>equipo</b> tiene el problema?', EQUIPOS, 'eq')
            if val == 'cable':
                self.marcar_problema(s, 'cable')
                return self.pedir_foto2(chat, s, 'cable', '📷 Toma una <b>foto</b> del cable, antena o fibra dañada.')
            if val == 'acceso':
                self.marcar_problema(s, 'acceso')
                return self.guardar_parte(chat, r, s, '✅ "No dejan entrar" guardado')
            if val == 'seguridad':
                return self.pedir_policia(chat, s)
            if val == 'otro':
                s['paso'] = 'comentario_otro'
                return self.enviar(chat, '✍️ Describe el <b>problema</b>:')
        if pref == 'lz' and paso == 'luz':
            s['luz'] = val
            self.editar(chat, msg, '💡 Luz: <b>' + ('Sí hay' if val == 'si' else 'NO hay') + '</b>')
            if val == 'no':
                self.marcar_problema(s, 'luz')
                s['paso'] = 'luz_desde'
                return self.preguntar(chat, '🕯️ ¿Desde hace cuánto <b>no hay luz</b>?', LUZ_DESDE, 'ld', 2)
            if 'luz' in s.get('problemas', []):
                s['problemas'].remove('luz')
            return self.guardar_parte(chat, r, s, '✅ Luz guardada')
        if pref == 'ld' and paso == 'luz_desde':
            s['luz_desde'] = val
            self.editar(chat, msg, '🕯️ Sin luz desde: <b>' + NOMBRE_LUZ_DESDE.get(val, val) + '</b>')
            return self.guardar_parte(chat, r, s, '✅ "Sin luz" guardado')
        if pref == 'in' and paso == 'inundacion':
            s['inundacion'] = val
            self.marcar_problema(s, 'inundacion')
            self.editar(chat, msg, '🌊 Inundación: <b>' + NOMBRE_INUNDACION.get(val, val) + '</b>')
            return self.pedir_foto2(chat, s, 'inundacion', '📷 Toma una <b>foto de la inundación</b> (dónde está el agua y el equipo).')
        if pref == 'eq' and paso == 'equipo':
            s['equipo'] = val
            self.marcar_problema(s, 'equipo')
            self.editar(chat, msg, '🔧 Equipo: <b>' + NOMBRE_EQUIPO.get(val, val) + '</b>')
            s['paso'] = 'luces'
            return self.preguntar(chat, '🔦 ¿Cómo están las <b>luces del equipo</b>?', LUCES, 'lc')
        if pref == 'lc' and paso == 'luces':
            s['luces'] = val
            self.editar(chat, msg, '🔦 Luces: <b>' + NOMBRE_LUCES.get(val, val) + '</b>')
            s['paso'] = 'reinicio'
            return self.preguntar(chat, '🔄 ¿Se <b>reinició el equipo</b> (apagar 30 s y volver a prender)?', REINICIO, 'rn')
        if pref == 'rn' and paso == 'reinicio':
            s['reinicio'] = val
            self.editar(chat, msg, '🔄 Reinicio: <b>' + NOMBRE_REINICIO.get(val, val) + '</b>')
            return self.pedir_foto2(chat, s, 'equipo', '📷 Toma una <b>foto del equipo</b> (que se vean las luces).')
        return None

    def despues_test(self, chat, r, s):
        if s['conexion'] == 'ok':
            return self.guardar_parte(chat, r, s, '✅ Test de conexión guardado: enlace ACTIVO')
        self.guardar_parte(chat, r, s, None)
        return self.menu_problemas(chat, s, '✅ Test guardado: enlace <b>' + CORTO_ESTADO.get(s['conexion'], '') + '</b>.\n\n⚠️ ¿Cuál es el <b>problema</b>? (puedes reportar varios, uno por uno)')

    # ---- guardado por partes
    def datos_reporte(self, r, s, chat):
        return {'codigo': s['codigo'], 'recinto': s['recinto'], 'provincia': s['provincia'], 'canton': s['canton'], 'grupo': s.get('grupo', ''),
                'conexion': s.get('conexion', ''), 'estado_hoja': s.get('estado_hoja', ''), 'coincide_hoja': s.get('coincide_hoja'),
                'luz': s.get('luz', ''), 'luz_desde': s.get('luz_desde', ''), 'inundacion': s.get('inundacion', ''), 'equipo': s.get('equipo', ''),
                'luces': s.get('luces', ''), 'reinicio': s.get('reinicio', ''), 'seguridad': s.get('seguridad', ''), 'otro': s.get('otro', ''),
                'problemas': [{'inundacion': 'inundado'}.get(p, p) for p in s.get('problemas', [])], 'novedades': [],
                'causa': next((p for p in s.get('problemas', []) if p in ('luz', 'cable', 'acceso', 'inundacion', 'equipo')), ''),
                'comentario': s.get('comentario', ''), 'foto': s.get('foto_test') or (s['fotos'][0]['foto'] if s.get('fotos') else ''),
                'fotos': s.get('fotos', []), 'lat': s.get('lat'), 'lon': s.get('lon'), 'precision_m': s.get('precision_m'),
                'distancia_m': s.get('distancia_m'), 'lejos': False, 'margen_m': self.limite_m(s), 'remoto': bool(s.get('remoto')),
                'policia': s.get('policia', ''), 'ffaa': s.get('ffaa', ''), 'lugar_sup': s.get('lugar_sup', ''), 'lugar_txt': re.sub('<[^>]+>', '', self.texto_lugar(s)),
                'sin_verificar': bool(not s.get('remoto') and s.get('sin_coordenadas')), 'intentos_fuera': s.get('intentos_fuera', 0),
                'chat_id': chat, 'reportante': r.get('nombre', ''), 'cedula': r.get('cedula', ''), 'telefono': r.get('telefono', ''), 'rol': s.get('rol', ''),
                'tipo': 'menu', 'duracion_seg': round(time.time() - s.get('inicio', time.time()))}

    def guardar_parte(self, chat, r, s, aviso):
        datos = self.datos_reporte(r, s, chat)
        if s.get('rid'):
            self.actualizar_reporte(s['rid'], datos)
        else:
            datos.update(fecha=time.strftime('%Y-%m-%d %H:%M:%S'), estado_reporte='en curso', revisado=False)
            s['rid'] = self.agregar_reporte(datos, dia=False)
        self.log(f"PARTE guardada reporte #{s['rid']} ({s['codigo']}): {aviso}")
        if aviso is None:
            return None
        return self.menu_reporte(chat, s, aviso)

    def finalizar(self, chat, r, s):
        hp = self.hechos_por_punto(s['codigo'], s['puntos']) if s.get('puntos') else {}
        if s.get('puntos') and s.get('punto') in hp and hp[s['punto']].get('id') != s.get('reemplaza'):
            self.sesiones.pop(chat, None)
            self.log(f"PUNTOS COMPLETOS al enviar {chat} en {s['codigo']}")
            return self.enviar(chat, self.rechazo(f"mientras llenabas, otra persona envió el <b>punto {s.get('punto')}</b> de esta escuela.",
                                                  'si hay que corregir algo, pide a tu supervisor que edite el reporte desde la página.'), self.teclado_menu(chat))
        # 1) guardar en el sistema (si falla, la sesión sigue abierta para reintentar)
        try:
            datos = self.datos_reporte(r, s, chat)
            if not s.get('rid'):
                datos.update(fecha=time.strftime('%Y-%m-%d %H:%M:%S'), revisado=False)
                s['rid'] = self.agregar_reporte(datos, dia=False)
            datos.update(estado_reporte='completo', terminado=time.strftime('%Y-%m-%d %H:%M:%S'))
            rep = self.actualizar_reporte(s['rid'], datos)
            if not rep:
                raise RuntimeError('no se encontró el reporte guardado')
        except Exception as e:
            self.log(f"ERROR al guardar el reporte de {chat}: {e!r}")
            return self.resumen_menu(chat, s, self.rechazo('No se pudo GUARDAR tu reporte en el sistema (error interno).',
                                                            'Tus datos siguen aquí: pulsa otra vez <b>✅ ENVIAR REPORTE</b> en unos segundos. Si se repite, avisa a tu supervisor.'))
        if s.get('reemplaza'):
            self.actualizar_reporte(s['reemplaza'], {'estado_reporte': 'reemplazado', 'reemplazado_por': s['rid'], 'motivo_reemplazo': s.get('motivo_reemplazo', ''),
                                                      'reemplazado_el': time.strftime('%Y-%m-%d %H:%M:%S')})
            self.actualizar_reporte(s['rid'], {'reemplaza': s['reemplaza'], 'motivo_reemplazo': s.get('motivo_reemplazo', '')})
            self.log(f"REPORTE #{s['reemplaza']} REEMPLAZADO por #{s['rid']}: {s.get('motivo_reemplazo', '')}")
        try:
            self.guardar_dia(rep)
        except Exception:
            pass
        self.sesiones.pop(chat, None)
        self.log(f"REPORTE #{s['rid']} TERMINADO: {s['codigo']} {s.get('conexion')} por {r.get('nombre', '')}")
        res = self.resumen2(s)
        aviso = (f"📋 <b>Reporte #{s['rid']}</b>\n👤 Enviado por: <b>{nombre_propio(r.get('nombre', ''))}</b> ({s.get('rol') or ('Supervisor' if s.get('remoto') else '')})"
                 f" · 📱 {r.get('telefono', '')}\n🕒 {time.strftime('%d/%m/%Y %H:%M')}\n\n" + res)
        # 2) avisar a supervisores / admins; lo que falle queda en cola y se reintenta solo
        dest = self.destinatarios(rep, chat)
        ok, fallo = 0, []
        for a in dest:
            bien = self.enviar_foto(a, self.d_fotos / rep['foto'], aviso) if rep.get('foto') else self.enviar(a, aviso) is not None
            if bien:
                ok += 1
            else:
                fallo.append(a)
        if fallo:
            self.encolar_aviso(fallo, aviso, rep.get('foto', ''), s['rid'], chat)
        nombres_sup = ', '.join(nombre_propio(self.registros().get(str(a), {}).get('nombre', '')) for a in dest if a not in fallo)[:200]
        estado_aviso = ('✅ Aviso entregado a: ' + nombres_sup if ok and not fallo else
                        f'✅ Entregado a {ok} · ⏳ {len(fallo)} pendiente(s): <b>se reintentará automáticamente</b> y te avisaré.' if fallo and ok else
                        '⏳ El aviso al supervisor no se pudo entregar ahora: <b>se reintentará automáticamente</b> y te avisaré.' if fallo else
                        'ℹ️ Tu supervisor aún no usa el bot: el reporte queda en la página del monitoreo.')
        self.enviar(chat, f"✅ <b>REPORTE ENVIADO CON ÉXITO</b>\n🧾 Reporte <b>#{s['rid']}</b> · 🕒 {time.strftime('%d/%m/%Y %H:%M:%S')}\n"
                          f"💾 Guardado en el sistema del monitoreo.{self.nota_orden(s.get('codigo'), s['rid'])}\n📣 {estado_aviso}\n\n" + res, self.teclado_menu(chat))

    # ---------------------------------------------------------- mensajes claros de rechazo
    @staticmethod
    def rechazo(motivo, que_hacer=''):
        return f"⛔ <b>NO SE ACEPTÓ</b>\n<b>Motivo:</b> {motivo}" + (f"\n<b>Qué hacer:</b> {que_hacer}" if que_hacer else '')

    # ---------------------------------------------------------- avisos pendientes (reintento automático)
    def encolar_aviso(self, chats, texto, foto, rid, autor):
        with self.lock:
            l = self.leer_json(self.d_rep / 'avisos_pendientes.json', [])
            for c in chats:
                l.append({'chat': c, 'texto': texto, 'foto': foto, 'rid': rid, 'autor': autor, 'intentos': 0, 'desde': time.strftime('%Y-%m-%d %H:%M:%S')})
            self.guardar_json(self.d_rep / 'avisos_pendientes.json', l)
        self.log(f"AVISO PENDIENTE del reporte #{rid}: {len(chats)} destinatario(s), se reintentará")

    def reintentar_avisos(self):
        if time.time() - self.__dict__.get('_ult_reint', 0) < 60:
            return
        self._ult_reint = time.time()
        f = self.d_rep / 'avisos_pendientes.json'
        with self.lock:
            l = self.leer_json(f, [])
        if not l:
            return
        quedan, entregados = [], {}
        for x in l:
            bien = self.enviar_foto(x['chat'], self.d_fotos / x['foto'], x['texto']) if x.get('foto') else self.enviar(x['chat'], x['texto']) is not None
            if bien:
                entregados.setdefault((x['autor'], x['rid']), 0)
                entregados[(x['autor'], x['rid'])] += 1
            else:
                x['intentos'] += 1
                if x['intentos'] < 60:          # se reintenta durante ~1 hora
                    quedan.append(x)
                else:
                    self.log(f"AVISO del reporte #{x['rid']} a {x['chat']} descartado tras 60 intentos")
        with self.lock:
            actual = self.leer_json(f, [])
            nuevos = actual[len(l):]          # lo que llegó mientras se reintentaba
            self.guardar_json(f, quedan + nuevos)
        for (autor, rid), n in entregados.items():
            self.log(f"AVISO del reporte #{rid} entregado en el reintento ({n})")
            self.enviar(autor, f"📣 ✅ El aviso de tu reporte <b>#{rid}</b> ya se entregó a tu supervisor (en el reintento).")

    def resumen2(self, s):
        d = s.get('distancia_m')
        l = [f"🏫 <b>{s['codigo']} · {s['recinto']}</b>", f"{s.get('provincia', '')} · {s.get('canton', '')}" + (f" · 👤 {s['rol']}" if s.get('rol') else ''),
             '📶 Enlace: <b>' + CORTO_ESTADO.get(s.get('conexion'), '—') + '</b>' + ('  ⚠️ (el monitoreo decía CAÍDO)' if s.get('coincide_hoja') is False and s.get('conexion') == 'ok' else '')]
        if s.get('luz'):
            l.append('💡 Luz: <b>' + ('Sí hay' if s['luz'] == 'si' else 'NO hay') + '</b>' + (f" ({NOMBRE_LUZ_DESDE.get(s.get('luz_desde'), '')})" if s.get('luz_desde') else ''))
        if s.get('inundacion'):
            l.append('🌊 Inundación: ' + NOMBRE_INUNDACION.get(s['inundacion'], ''))
        if s.get('equipo'):
            l.append('🔧 Equipo: ' + NOMBRE_EQUIPO.get(s['equipo'], '') + (f" · luces {NOMBRE_LUCES.get(s.get('luces'), '').lower()}" if s.get('luces') else '')
                     + (f" · reinicio: {NOMBRE_REINICIO.get(s.get('reinicio'), '').lower()}" if s.get('reinicio') else ''))
        if s.get('policia') or s.get('ffaa'):
            l.append('🚓 Policía: <b>' + {'si': 'Sí está', 'no': 'NO está'}.get(s.get('policia'), '—') + '</b> · 🪖 FF.AA.: <b>' + {'si': 'Sí está', 'no': 'NO está'}.get(s.get('ffaa'), '—') + '</b>')
        if s.get('intentos_fuera'):
            l.append(f"⛔ Antes intentó {s['intentos_fuera']} vez/veces desde fuera de la escuela")
        for k, t in (('cable', '🧵 Cable, antena o fibra dañada'), ('acceso', '🚫 No dejan entrar'), ('seguridad', '🚓 No hay policía / seguridad')):
            if k == 'seguridad' and (s.get('policia') or s.get('ffaa')):
                continue
            if k in s.get('problemas', []):
                l.append(t)
        if s.get('otro'):
            l.append('📝 Otro: ' + s['otro'][:120])
        if s.get('comentario'):
            l.append('💬 ' + s['comentario'][:200])
        l.append('📍 Desde dónde: ' + self.texto_lugar(s))
        l.append(f"📷 Fotos: {len([f for f in s.get('fotos', []) if f.get('foto')])}")
        return '\n'.join(l)

    def actualizar_reporte(self, rid, campos):
        with self.lock:
            lista = self.leer_json(self.f_rep, [])
            rep = None
            for x in lista:
                if x.get('id') == rid:
                    x.update(campos); rep = x
            self.guardar_json(self.f_rep, lista)
        return rep

    # =====================================================================
    #  MENÚ POR SECCIONES (versión actual)
    #  Cada sección: Sí / No  →  📷 Tomar foto / ⏭️ Sin foto  →  vuelve al menú
    # =====================================================================
    SECCIONES = [('seguridad', '🚓 Seguridad (Policía y Militares)'), ('conexion', '📶 Conexión (test de conexión)'),
                 ('energia', '💡 Energía eléctrica'), ('ingreso', '🚪 Ingreso a la unidad educativa'),
                 ('inundacion', '🌊 Inundación'), ('llegada', '🛣️ Llegada al punto')]
    PREGUNTAS = {
        'conexion': ('📶 Haz el <b>test de conexión</b> en el equipo. ¿Qué <b>mensaje</b> salió en la pantalla?',
                     [('ok', '✅ «¡Test de conexión realizado con éxito!»'), ('ya', '⚠️ «Su usuario ya realizó el test de conexión»'),
                      ('rechazo', '⛔ «Error durante la inicialización: el servidor rechazó la solicitud»'),
                      ('sin', '❌ No hay internet / el test no abre'), ('lento', '〰️ Intermitente / muy lento')]),
        'energia': ('💡 ¿Hay <b>energía eléctrica</b> en la unidad educativa?', [('si', '💡 Con energía'), ('no', '🕯️ Sin energía')]),
        'ingreso': ('🚪 ¿Se puede <b>ingresar</b> a la unidad educativa?', [('si', '✅ Sí se puede ingresar'), ('no', '⛔ No se puede ingresar')]),
        'inundacion': ('🌊 ¿Hay <b>inundación</b>?', [('no', '✅ No hay inundación'), ('si', '🌊 Sí hay inundación')]),
        'llegada': ('🛣️ ¿Se pudo <b>llegar al punto</b>?', [('si', '✅ Sí se pudo llegar'), ('no', '⛔ No se pudo llegar')]),
    }
    SN_HAY = {'si': 'Sí se encuentra', 'no': 'NO se encuentra'}
    CAUSAS_CX = [('noenciende', '🔌 El equipo NO enciende (sin luces)'), ('rojo', '🔴 El equipo enciende pero está sin internet (luces rojas o apagadas)'),
                 ('fibra', '🧵 Fibra o cable dañado / cortado'), ('antena', '📡 Antena caída o dañada'),
                 ('sinluz', '💡 No hay energía eléctrica'), ('nosabe', '❓ No se sabe la causa')]
    FOTO_CAUSA = {'noenciende': 'del <b>equipo apagado</b> (que se vea que no tiene luces)', 'rojo': 'de las <b>luces del equipo</b>',
                  'fibra': 'de la <b>fibra o cable dañado</b>', 'antena': 'de la <b>antena</b>', 'sinluz': 'del <b>equipo sin energía</b>',
                  'nosabe': 'del <b>equipo</b> o del <b>test de conexión</b>'}

    def texto_seccion(self, s, sec):
        v = s.get('sec', {}).get(sec)
        if sec == 'seguridad':
            if not s.get('policia') or not s.get('ffaa'):
                return ''
            return f"Policía: <b>{self.SN_HAY[s['policia']]}</b> · Militares: <b>{self.SN_HAY[s['ffaa']]}n</b>"
        if sec == 'conexion' and v in ('sin', 'lento', 'equipo') and s.get('causa_cx'):
            return '<b>' + re.sub(r'^\S+\s', '', dict(self.PREGUNTAS[sec][1]).get(v, v)) + '</b> → ' + re.sub(r'^\S+\s', '', dict(self.CAUSAS_CX).get(s['causa_cx'], ''))
        if not v:
            return ''
        return '<b>' + re.sub(r'^\S+\s', '', dict(self.PREGUNTAS[sec][1]).get(v, v)) + '</b>'

    def quien(self, s):
        r = self.registros().get(str(s.get('chat')), {}) if s.get('chat') else {}
        rol = s.get('rol') or ('Supervisor' if s.get('remoto') else '')
        return (rol + ' ' if rol else '') + nombre_propio(r.get('nombre', ''))

    def foto_obligatoria_sec(self, s, sec):
        return sec == 'conexion' and not s.get('remoto')

    def menu_reporte(self, chat, s, aviso=''):
        s['paso'] = 'menu'
        s['chat'] = chat
        s.setdefault('sec', {})
        fotos = s.get('fotos_sec', {})
        est = []
        for k, titulo in self.SECCIONES:
            tx = self.texto_seccion(s, k)
            est.append(('✅ ' if tx else '⬜ ') + titulo + ': ' + (tx + (' 📷' if fotos.get(k) else '') if tx else '<i>pendiente</i>'))
        if s.get('comentario'):
            est.append('💬 ' + s['comentario'][:80])
        est.append('📍 Desde: ' + self.texto_lugar(s))
        falta = self.faltantes(s)
        pie = ('\n\n✅ <b>Todo completo.</b> Ya puedes pulsar <b>Terminar y enviar</b>.' if not falta else
               '\n\n📝 Para poder enviar falta: ' + ', '.join(falta) + '.' + ('' if s.get('sec') else '\nEmpieza eligiendo una sección 👇'))
        txt = ((aviso + '\n\n') if aviso else '') + f"🏫 <b>{s['codigo']} · {s['recinto']}</b>\n👤 Reporta: <b>{self.quien(s)}</b>\n\n" + '\n'.join(est) + pie + '\n\n👇 Elige una sección:'
        filas = [[{'text': ('✅ ' if self.texto_seccion(s, k) else '') + titulo, 'callback_data': 'sc:' + k}] for k, titulo in self.SECCIONES]
        filas.append([{'text': '💬 Comentario / otro problema', 'callback_data': 'h:com'}])
        if s.get('sec'):       # sin nada llenado no aparece; si falta algo, al pulsarlo dice qué falta
            filas.append([{'text': '✅ Terminar y enviar' if not falta else '📤 Terminar y enviar (falta completar)', 'callback_data': 'h:fin'}])
        filas.append([{'text': '❌ Cancelar reporte', 'callback_data': 'x:cancelar'}, {'text': '🚪 Salir', 'callback_data': 'x:salir'}])
        return self.enviar(chat, txt, inline=filas)

    def poner_problema(self, s, k, si):
        s.setdefault('problemas', [])
        if si and k not in s['problemas']:
            s['problemas'].append(k)
        if not si and k in s['problemas']:
            s['problemas'].remove(k)

    def aplicar_seccion(self, s, sec, v):
        s.setdefault('sec', {})[sec] = v
        if sec == 'conexion':
            s['conexion'] = {'equipo': 'sin', 'ya': 'ok', 'rechazo': 'login'}.get(v, v)
            s['test_msg'] = v
            s['equipo'] = 'otro' if v == 'equipo' else ''
            self.poner_problema(s, 'equipo', v == 'equipo')
            self.poner_problema(s, 'sistema', v == 'rechazo')
            hay_internet = v in ('ok', 'ya', 'rechazo')      # con esos 3 mensajes el equipo SÍ llegó al servidor
            hoja = (s.get('estado_hoja') or '').upper()
            s['coincide_hoja'] = (hay_internet == (hoja == 'ACTIVO')) if hoja in ('ACTIVO', 'FALLO') else None
        elif sec == 'energia':
            s['luz'] = v
            self.poner_problema(s, 'luz', v == 'no')
        elif sec == 'ingreso':
            s['acceso'] = v
            self.poner_problema(s, 'acceso', v == 'no')
        elif sec == 'inundacion':
            s['inundacion_sn'] = v
            s['inundacion'] = ''
            self.poner_problema(s, 'inundacion', v == 'si')
        elif sec == 'llegada':
            s['llegada'] = v
            self.poner_problema(s, 'llegada', v == 'no')

    # ---------------------------------------------------------- cámara en vivo (mini app de Telegram)
    url_publica = None   # el servidor pone aquí una función que devuelve la dirección https del túnel (o '')

    def camara_url(self, s, sec):
        base = (self.url_publica() if callable(self.url_publica) else '') or ''
        if not base.startswith('https://') or s.get('clip_ok', {}).get(sec):
            return ''
        s['nonce'] = secrets.token_urlsafe(9)
        s['nonce_sec'] = sec
        return f"{base.rstrip('/')}/tg/camara?n={s['nonce']}"

    def foto_max_seg(self):
        try:
            return max(20, int(self.cfg().get('foto_max_seg') or 60))
        except Exception:
            return 60

    def pedir_foto_sec(self, chat, s, sec):
        s['paso'] = 'foto:sec_' + sec
        s.setdefault('foto_ts', {})[sec] = time.time()
        titulo = dict(self.SECCIONES)[sec]
        url = self.camara_url(s, sec)
        if url:
            obligatoria = self.foto_obligatoria_sec(s, sec)
            que = (self.FOTO_CAUSA.get(s.get('causa_cx'), 'del <b>test de conexión</b> (pantalla con el resultado)') if sec == 'conexion' else 'de ' + titulo)
            filas = [[{'text': '📷 Abrir cámara', 'web_app': {'url': url}}]]
            if not obligatoria:
                filas.append([{'text': '⏭️ Sin foto', 'callback_data': 'fz:sin:' + sec}])
            filas.append([{'text': '❓ No me abre la cámara', 'callback_data': 'fz:clip:' + sec}])
            return self.enviar(chat, f"📷 Toma la foto {que}{' (<b>obligatoria</b>)' if obligatoria else ''}.\n\n"
                                     "Pulsa <b>📷 Abrir cámara</b>: se abre la cámara en vivo, apunta, pulsa el botón redondo y luego <b>Enviar</b>.\n"
                                     "<i>La foto se toma en ese momento: no se puede elegir de la galería.</i>", inline=filas)
        if self.foto_obligatoria_sec(s, sec):
            que = ('de la <b>pantalla con el mensaje del test</b> (que se lea el mensaje)' if s.get('sec', {}).get('conexion') in ('ok', 'ya', 'rechazo')
                   else self.FOTO_CAUSA.get(s.get('causa_cx'), 'del <b>test de conexión</b> (pantalla con el resultado)'))
            return self.enviar(chat, f'📷 Envía ahora la <b>foto</b> {que}. Es <b>obligatoria</b> y tienes <b>{self.foto_max_seg()} segundos</b>.' + self.como_foto(), {'remove_keyboard': True})
        return self.enviar(chat, f'📷 ¿Deseas enviar una <b>foto</b> de {titulo}?\n<i>Debe tomarse AHORA con la cámara; no se acepta escoger de la galería. Las fotos repetidas o ya usadas se rechazan.</i>', inline=[
            [{'text': '📷 Tomar foto', 'callback_data': 'fz:tomar:' + sec}, {'text': '⏭️ Sin foto', 'callback_data': 'fz:sin:' + sec}]])

    def _ahash(self, ruta):
        try:
            from PIL import Image
            im = Image.open(ruta).convert('L').resize((9, 8))
            px = list(im.getdata())
            return sum(1 << i for i in range(64) if px[(i // 8) * 9 + i % 8] > px[(i // 8) * 9 + i % 8 + 1])
        except Exception:
            return None

    def foto_repetida(self, mejor, nombre, s, chat, parecido=True):
        """Rechaza una foto que ya se envió antes (misma foto de la galería, reenviada o casi idéntica)."""
        import hashlib
        ruta = self.d_fotos / nombre
        f = self.d_rep / 'fotos_usadas.json'
        with self.lock:
            reg = self.leer_json(f, {'u': {}, 'h': {}, 'a': {}})
            uid = mejor.get('file_unique_id') or ''
            md5 = hashlib.md5(ruta.read_bytes()).hexdigest() if ruta.exists() else ''
            ah = self._ahash(ruta) if parecido else None
            if ah is not None and not 10 <= bin(ah).count('1') <= 54:
                ah = None          # foto casi lisa (oscura, pantalla en negro): no se compara por parecido
            prev = reg['u'].get(uid) if uid else None
            prev = prev or (reg['h'].get(md5) if md5 else None)
            if not prev and ah is not None:
                for k, v in reg['a'].items():
                    if bin(int(k) ^ ah).count('1') <= 3:
                        prev = v
                        break
            if prev and md5 and reg['h'].get(md5) is prev and str(prev.get('chat')) == str(chat) and prev.get('codigo') == s.get('codigo', ''):
                # 🔁 es EXACTAMENTE el mismo archivo de la MISMA persona: el mismo envío que se vuelve a procesar
                # (la PC se cerró a medias o el teléfono reintentó). No es trampa: se acepta para no perder el reporte.
                self.log(f"FOTO {chat} ({s.get('codigo')}): mismo archivo ya recibido antes ({prev.get('fecha', '')}) → se acepta (reenvío del mismo reporte)")
                return None
            if prev:
                try:
                    ruta.unlink()
                except Exception:
                    pass
                self.log(f"FOTO REPETIDA rechazada {chat} ({s.get('codigo')}): ya usada {prev}")
                return self.rechazo(f"la foto es <b>REPETIDA</b>: ya se envió antes ({prev.get('fecha', '')}, escuela {prev.get('codigo', '')}).",
                                    'toma una foto <b>NUEVA</b> ahora con la cámara y envíala.')
            info = {'fecha': time.strftime('%d/%m %H:%M'), 'codigo': s.get('codigo', ''), 'chat': chat}
            if uid:
                reg['u'][uid] = info
            if md5:
                reg['h'][md5] = info
            if ah is not None:
                reg['a'][str(ah)] = info
            self.guardar_json(f, reg)
        return None

    def como_foto(self):
        return ('\n\n📸 <b>Cómo tomar la foto:</b>\n1️⃣ Toca el <b>clip 📎</b> (abajo, junto a donde se escribe)\n'
                '2️⃣ Toca el cuadro de la <b>CÁMARA</b> 📷 (el primero, arriba a la izquierda). <b>No elijas una foto de la galería.</b>\n'
                '3️⃣ Toma la foto en el sitio y pulsa <b>enviar</b> ➤\n'
                '<i>Se rechazan fotos repetidas, reenviadas o ya usadas. Cada foto queda registrada con hora, escuela y quién la envió.</i>')

    _paso_foto_hub = paso_foto2

    def paso_foto2(self, chat, r, s, m, txt, para):
        if not para.startswith('sec_'):
            return self._paso_foto_hub(chat, r, s, m, txt, para)
        sec = para[4:]
        titulo = dict(self.SECCIONES)[sec]
        if txt.lower() in ('sin foto', '/sinfoto', '⏭️ sin foto'):
            if self.foto_obligatoria_sec(s, sec):
                return self.enviar(chat, '⚠️ En la sección Conexión la foto es <b>obligatoria</b>.' + self.como_foto())
            return self.guardar_parte(chat, r, s, f'✅ {titulo} guardado (sin foto)')
        if m.get('forward_origin') or m.get('forward_date'):
            self.log(f"FOTO REENVIADA rechazada {chat} ({s.get('codigo')}, {sec})")
            return self.enviar(chat, self.rechazo('la foto es <b>REENVIADA</b> de otro chat.', 'tómala ahora con la cámara 📷 y envíala.'))
        if (m.get('photo') or m.get('document')) and self.solo_camara(s, sec):
            self.log(f"FOTO POR CLIP RECHAZADA {chat} ({s.get('codigo')}, {sec}): debe usar la cámara en vivo")
            self.enviar(chat, self.rechazo('la foto llegó por el <b>clip 📎</b> (puede ser de la galería).', 'usa el botón <b>📷 Abrir cámara</b> 👇'))
            return self.pedir_foto_sec(chat, s, sec)
        fotos = m.get('photo')
        if not fotos:
            if m.get('document'):
                self.log(f"FOTO COMO ARCHIVO rechazada {chat} ({s.get('codigo')}, {sec})")
                return self.enviar(chat, self.rechazo('la enviaste como <b>ARCHIVO</b> (documento), no como foto.', 'envíala como foto con el clip 📎 → Cámara.') + self.como_foto())
            return self.enviar(chat, '📷 Envía la <b>foto</b>' + ('' if self.foto_obligatoria_sec(s, sec) else ' o pulsa <b>⏭️ Sin foto</b>') + '.' + self.como_foto())
        mejor = max(fotos, key=lambda f: f.get('file_size', 0) or f.get('width', 0))
        if (mejor.get('width') or 999) < 320:
            self.log(f"FOTO PEQUEÑA rechazada {chat} ({s.get('codigo')}, {sec})")
            return self.enviar(chat, self.rechazo('la foto es <b>muy pequeña</b> o borrosa para revisarla.', 'tómala otra vez más cerca y con buena luz.'))
        ts = (s.get('foto_ts') or {}).get(sec)
        tarde = (m.get('date') or time.time()) - ts if ts else 0
        if tarde > self.foto_max_seg():
            s['foto_ts'][sec] = time.time()          # nuevo plazo desde ahora
            self.log(f"FOTO FUERA DE TIEMPO rechazada {chat} ({s.get('codigo')}, {sec}): {int(tarde)} s")
            return self.enviar(chat, self.rechazo(f"la foto llegó <b>FUERA DE TIEMPO</b>: {int(tarde)} segundos después de pedirla (máximo {self.foto_max_seg()} s).",
                                                  f"tienes <b>{self.foto_max_seg()} segundos desde ahora</b>: abre el clip 📎 → <b>Cámara</b>, toma una foto NUEVA y envíala enseguida."))
        nombre = f"{time.strftime('%Y-%m-%d')}/{time.strftime('%Y%m%d_%H%M%S')}_{s['codigo']}_{sec}_{chat}.jpg"
        try:
            nombre = self.bajar_foto(mejor['file_id'], nombre)
        except Exception as e:
            self.log(f'ERROR bajando foto {chat}: {e!r}')
            return self.enviar(chat, '⚠️ No pude descargar la foto. Envíala otra vez.')
        rep_ = self.foto_repetida(mejor, nombre, s, chat)
        if rep_:
            s.setdefault('foto_ts', {})[sec] = time.time()
            return self.enviar(chat, rep_ + f'\nTienes <b>{self.foto_max_seg()} segundos</b> para enviar una foto distinta.' + self.como_foto())
        s.setdefault('fotos', []).append({'parte': sec, 'foto': nombre, 'hora': time.strftime('%H:%M:%S'), 'origen': 'clip', 'segundos': int(tarde)})
        s.setdefault('fotos_sec', {})[sec] = nombre
        if sec == 'conexion':
            s['foto_test'] = nombre
            self.revisar_foto_test(chat, s, nombre)
        return self.guardar_parte(chat, r, s, f'✅ <b>Foto recibida y guardada</b> ({int(tarde)} s) · {titulo} ✅')

    def solo_camara(self, s, sec):
        base = (self.url_publica() if callable(self.url_publica) else '') or ''
        return base.startswith('https://') and not s.get('clip_ok', {}).get(sec) and self.cfg().get('solo_camara', True)

    @staticmethod
    def validar_init_data(init_data, token, max_seg=6 * 3600):
        """Comprueba que los datos vienen de Telegram (firma HMAC con el token del bot). Devuelve el usuario o None."""
        try:
            pares = dict(urllib.parse.parse_qsl(init_data or '', keep_blank_values=True))
            h = pares.pop('hash', '')
            dcs = '\n'.join(f'{k}={v}' for k, v in sorted(pares.items()))
            clave = hmac.new(b'WebAppData', token.encode(), hashlib.sha256).digest()
            if not h or not hmac.compare_digest(hmac.new(clave, dcs.encode(), hashlib.sha256).hexdigest(), h):
                return None
            if time.time() - int(pares.get('auth_date', 0)) > max_seg:
                return None
            return json.loads(pares.get('user', '{}'))
        except Exception:
            return None

    def info_camara(self, init_data, nonce):
        u = self.validar_init_data(init_data, self.token_en_uso)
        if not u:
            return None, 'No se pudo verificar que vienes de Telegram. Cierra y vuelve a pulsar 📷 Abrir cámara.'
        chat = u.get('id')
        s = self.sesiones.get(chat)
        if not s or s.get('nonce') != nonce or not str(s.get('paso', '')).startswith('foto:sec_'):
            return None, 'Este botón ya no está activo. Vuelve al chat y pulsa el último 📷 Abrir cámara.'
        r = self.registros().get(str(chat), {})
        sec = s.get('nonce_sec')
        return {'chat': chat, 'codigo': s['codigo'], 'recinto': s['recinto'], 'seccion': dict(self.SECCIONES).get(sec, sec),
                'quien': self.quien({**s, 'chat': chat}), 'nombre': nombre_propio(r.get('nombre', '')),
                'distancia': s.get('distancia_m'), 'lat': s.get('lat'), 'lon': s.get('lon')}, None

    def foto_camara(self, init_data, nonce, datos, meta=None):
        """Recibe la foto tomada con la cámara en vivo de la mini app y sigue el reporte en el chat."""
        inf, err = self.info_camara(init_data, nonce)
        if err:
            return err
        chat = inf['chat']
        s = self.sesiones[chat]
        sec = s['nonce_sec']
        if not datos or len(datos) < 15000:
            return 'La foto llegó vacía o muy pequeña. Tómala otra vez.'
        if datos[:3] != b'\xff\xd8\xff':
            return 'Formato de foto no válido.'
        nombre = f"{time.strftime('%Y-%m-%d')}/{time.strftime('%Y%m%d_%H%M%S')}_{s['codigo']}_{sec}_{chat}.jpg"
        ruta = self.d_fotos / nombre
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_bytes(datos)
        rep_ = self.foto_repetida({}, nombre, s, chat, parecido=False)   # foto tomada en vivo: solo se rechaza si es idéntica
        if rep_:
            return re.sub('<[^>]+>', '', rep_)
        s.pop('nonce', None)
        s['ultimo'] = time.time()
        s.setdefault('fotos', []).append({'parte': sec, 'foto': nombre, 'hora': time.strftime('%H:%M:%S'), 'origen': 'camara', **({'meta': meta} if meta else {})})
        s.setdefault('fotos_sec', {})[sec] = nombre
        if sec == 'conexion':
            s['foto_test'] = nombre
            self.revisar_foto_test(chat, s, nombre)
        self.log(f"FOTO CÁMARA EN VIVO recibida {chat} ({s['codigo']}, {sec})")
        r = self.registros().get(str(chat), {})
        self.guardar_parte(chat, r, s, f"✅ {dict(self.SECCIONES)[sec]} guardado con foto 📷 (cámara en vivo)")
        return None

    def faltantes(self, s):
        sec = s.get('sec', {})
        f = []
        if not self.texto_seccion(s, 'seguridad'):
            f.append('🚓 Seguridad')
        if not sec.get('llegada'):
            f.append('🛣️ Llegada al punto')
        if sec.get('llegada') == 'si':
            if not sec.get('ingreso'):
                f.append('🚪 Ingreso')
            if sec.get('ingreso') == 'si':
                for k in ('conexion', 'energia', 'inundacion'):
                    if not sec.get(k):
                        f.append(dict(self.SECCIONES)[k])
        if sec.get('conexion') in ('sin', 'lento') and not s.get('causa_cx'):
            f.append('🔎 la causa de la falla de conexión')
        if sec.get('conexion') and self.foto_obligatoria_sec(s, 'conexion') and not s.get('foto_test'):
            f.append('📷 la foto del test de conexión')
        return f

    _boton_hub = boton

    def boton(self, q):
        chat = q['message']['chat']['id']
        msg = q['message']['message_id']
        data = q.get('data', '')
        if self.atender_bloqueado(chat, '', {'from': q.get('from') or {}, 'chat': {'id': chat, 'type': 'private'}, 'text': '🔘 botón ' + str(q.get('data', ''))[:40]}):
            return None
        s = self.sesiones.get(chat)
        pref = data.split(':', 1)[0]
        if pref not in ('sc', 'sv', 'fz') and data != 'h:fin':
            return self._boton_hub(q)
        try:
            self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
        except Exception:
            pass
        regs = self.registros()
        r = regs.get(str(chat), {})
        if r.get('estado') != 'aprobado':
            return self.editar(chat, msg, '⛔ No estás registrado. Escribe /start.')
        if self.inactivo(chat):
            self.editar(chat, msg, '🔒 Sesión cerrada por inactividad.')
            return self.salir(chat, regs, 'inactividad')
        if not s:
            return self.editar(chat, msg, '⌛ Este reporte ya no está activo. Pulsa 📝 Nuevo reporte.')
        s['ultimo'] = time.time()
        partes = data.split(':')
        if pref == 'sc':
            sec = partes[1]
            self.editar(chat, msg, dict(self.SECCIONES).get(sec, sec))
            return self.abrir_seccion(chat, s, sec)
        if pref == 'sv' and s.get('paso') == 'sec':
            sec, v = partes[1], partes[2]
            if sec == 'pol':
                s['policia'] = v
                self.editar(chat, msg, '🚓 Policía: <b>' + self.SN_HAY[v] + '</b>')
                return self.preguntar(chat, '🪖 ¿Los <b>Militares (FF.AA.)</b> se encuentran en el sitio?', [('si', '✅ Sí se encuentran'), ('no', '❌ No se encuentran')], 'sv:mil', 2)
            if sec == 'mil':
                s['ffaa'] = v
                self.editar(chat, msg, '🪖 Militares: <b>' + self.SN_HAY[v] + 'n</b>')
                falta = s.get('policia') == 'no' or v == 'no'
                s['seguridad'] = 'no' if falta else 'si'
                s.setdefault('sec', {})['seguridad'] = s['seguridad']
                self.poner_problema(s, 'seguridad', falta)
                return self.pedir_foto_sec(chat, s, 'seguridad')
            if sec == 'causa':
                s['causa_cx'] = v
                self.poner_problema(s, 'equipo', v in ('noenciende', 'rojo'))
                self.poner_problema(s, 'cable', v in ('fibra', 'antena'))
                if v in ('noenciende', 'rojo'):
                    s['equipo'] = 'router'
                if v == 'sinluz':
                    self.aplicar_seccion(s, 'energia', 'no')
                self.editar(chat, msg, '🔎 Causa: <b>' + re.sub(r'^\S+\s', '', dict(self.CAUSAS_CX).get(v, v)) + '</b>')
                return self.pedir_foto_sec(chat, s, 'conexion')
            self.aplicar_seccion(s, sec, v)
            self.editar(chat, msg, dict(self.SECCIONES)[sec] + ': ' + self.texto_seccion(s, sec))
            if sec == 'conexion':
                s.pop('causa_cx', None)
                self.poner_problema(s, 'equipo', False); self.poner_problema(s, 'cable', False); s['equipo'] = ''
                if v in ('sin', 'lento'):
                    return self.preguntar(chat, '🔎 ¿Qué se observa? Elige la <b>causa</b>:', self.CAUSAS_CX, 'sv:causa')
                if v == 'ya':
                    self.enviar(chat, 'ℹ️ Ese mensaje significa que <b>el enlace SÍ funciona</b>: el test ya se había registrado antes con ese usuario. No es una falla.')
                elif v == 'rechazo':
                    self.enviar(chat, '⚠️ <b>Hay conexión</b>, pero el <b>sistema electoral rechazó la solicitud</b>. No es una falla del enlace de CNT: '
                                      '<b>llama al Soporte Electoral</b> y anota el número de caso en el comentario. Queda registrado como 🖥️ error del sistema.')
            return self.pedir_foto_sec(chat, s, sec)
        if pref == 'fz' and s.get('paso') == 'foto:sec_' + partes[2]:
            sec = partes[2]
            if partes[1] == 'clip' and not s.setdefault('clip_aviso', {}).get(sec):   # 1.ª vez: primero que dé permiso a la cámara
                s['clip_aviso'][sec] = True
                self.editar(chat, msg, '❓ No abre la cámara')
                self.enviar(chat, '📷 Casi siempre es porque Telegram no tiene <b>permiso de cámara</b>:\n'
                                  '• <b>Android:</b> Ajustes › Aplicaciones › Telegram › Permisos › Cámara › <b>Permitir</b>\n'
                                  '• <b>iPhone:</b> Ajustes › Telegram › activa <b>Cámara</b>\n'
                                  'Actívalo y vuelve a pulsar <b>📷 Abrir cámara</b>. También ayuda actualizar Telegram.\n'
                                  '<i>Si aun así no abre, pulsa otra vez «No me abre la cámara».</i>')
                return self.pedir_foto_sec(chat, s, sec)
            if partes[1] == 'clip':     # 2.ª vez: su Telegram no abre la mini app; se permite el clip, marcado en el reporte
                s.setdefault('clip_ok', {})[sec] = True
                s.setdefault('fotos_por_clip', []).append(sec)
                self.log(f"CÁMARA no abrió para {chat} ({s.get('codigo')}, {sec}): se permite el clip")
                self.editar(chat, msg, '📎 Enviarás la foto con el clip')
                return self.enviar(chat, '📎 Entonces envía la foto con el clip.' + self.como_foto() +
                                   '\n<i>Quedará anotado que esta foto se envió por el clip (puede venir de la galería).</i>', {'remove_keyboard': True})
            if partes[1] == 'tomar':
                s.setdefault('foto_ts', {})[sec] = time.time()      # desde aquí corre el minuto para enviar la foto
                self.editar(chat, msg, '📷 Foto de ' + dict(self.SECCIONES)[sec])
                return self.enviar(chat, f'📷 Toma la foto ahora: tienes <b>{self.foto_max_seg()} segundos</b> para enviarla.' + self.como_foto(), {'keyboard': [[{'text': '⏭️ Sin foto'}]], 'resize_keyboard': True, 'one_time_keyboard': True})
            self.editar(chat, msg, '⏭️ Sin foto')
            return self.guardar_parte(chat, r, s, f'✅ {dict(self.SECCIONES)[sec]} guardado (sin foto)')
        if data == 'h:fin':
            if s.get('paso') != 'menu':
                return self.enviar(chat, '👆 Termina primero la sección abierta (o vuelve al menú).')
            if not s.get('sec') and not s.get('comentario'):
                return self.enviar(chat, '⚠️ <b>No has llenado nada.</b> No se envió ni se guardó ningún reporte.\nElige una sección del menú y complétala.')
            falta = self.faltantes(s)
            if falta:
                return self.enviar(chat, '⚠️ Todavía no se puede enviar. Falta completar:\n• ' + '\n• '.join(falta))
            if self.en_sitio_obligatorio(s) and time.time() - s.get('ubic_ts', 0) > self.UBIC_VALIDA_SEG:
                self.editar(chat, msg, '📍 Confirmar ubicación')
                s['paso'] = 'ubicacion'; s['fin_pendiente'] = True
                return self.enviar(chat, '📍 Pasó un rato desde su ubicación. Para enviar, confirme que <b>sigue en la escuela</b>: pulse <b>📍 Enviar mi ubicación</b>.', self.teclado_ubicacion())
            self.editar(chat, msg, '✅ Enviando...')
            return self.finalizar(chat, r, s)
        return None

    _datos_hub = datos_reporte

    def datos_reporte(self, r, s, chat):
        d = self._datos_hub(r, s, chat)
        sec = s.get('sec', {})
        d.update(energia=sec.get('energia', ''), ingreso=sec.get('ingreso', ''), inundacion_sn=sec.get('inundacion', ''),
                 llegada=sec.get('llegada', ''), conexion_sec=sec.get('conexion', ''), causa_cx=s.get('causa_cx', ''),
                 causa_cx_txt=re.sub(r'^\S+\s', '', dict(self.CAUSAS_CX).get(s.get('causa_cx'), '')) if s.get('causa_cx') else '', fotos_sec=s.get('fotos_sec', {}),
                 causa=next((p for p in s.get('problemas', []) if p in ('luz', 'equipo', 'acceso', 'inundacion')), ''))
        return d

    def resumen2(self, s):
        l = [f"🏫 <b>{s['codigo']} · {s['recinto']}</b>", f"👤 Reporta: <b>{self.quien(s)}</b>", f"{s.get('provincia', '')} · {s.get('canton', '')}" + (f" · {s['grupo']}" if s.get('grupo') else '')]
        for k, titulo in self.SECCIONES:
            tx = self.texto_seccion(s, k)
            if tx:
                l.append(f"{titulo}: {tx}" + (' 📷' if s.get('fotos_sec', {}).get(k) else ''))
        if s.get('coincide_hoja') is False:
            l.append('⚠️ No coincide con el monitoreo (decía ' + ('CAÍDO' if (s.get('estado_hoja') or '').upper() == 'FALLO' else 'ACTIVO') + ')')
        if s.get('comentario'):
            l.append('💬 ' + s['comentario'][:300])
        l.append('📍 Desde dónde: ' + self.texto_lugar(s))
        if s.get('intentos_fuera'):
            l.append(f"⛔ Antes intentó {s['intentos_fuera']} vez/veces desde fuera de la escuela")
        l.append(f"📷 Fotos: {len([f for f in s.get('fotos', []) if f.get('foto')])}")
        return '\n'.join(l)

    # =====================================================================
    #  REPORTE GUIADO EN ORDEN (como se hace en la realidad)
    #  1 Llegada → 2 Ingreso → 3 Seguridad → 4 Energía → 5 Inundación → 6 Conexión
    #  Después de cada paso pasa solo al siguiente; al final queda el resumen para revisar y enviar.
    # =====================================================================
    SECCIONES = [('llegada', '🛣️ Llegada al punto'), ('ingreso', '🚪 Ingreso a la unidad educativa'),
                 ('seguridad', '🚓 Seguridad (Policía y Militares)'), ('energia', '💡 Energía eléctrica'),
                 ('inundacion', '🌊 Inundación'), ('conexion', '📶 Conexión (test de conexión)')]
    NUM = ['1️⃣', '2️⃣', '3️⃣', '4️⃣', '5️⃣', '6️⃣']

    def aplica(self, s, k):
        sec = s.get('sec', {})
        if k == 'llegada':
            return True
        if sec.get('llegada') != 'si':
            return False
        if k in ('energia', 'conexion'):
            return sec.get('ingreso') == 'si'
        return True

    def hecho(self, s, k):
        return bool(self.texto_seccion(s, k))

    def pendientes(self, s):
        return [k for k, _ in self.SECCIONES if self.aplica(s, k) and not self.hecho(s, k)]

    def abrir_seccion(self, chat, s, sec, cabecera=''):
        s['paso'] = 'sec'
        orden = [k for k, _ in self.SECCIONES]
        n = orden.index(sec) + 1
        tit = dict(self.SECCIONES)[sec]
        enc = (cabecera + '\n\n' if cabecera else '') + f"{self.NUM[n - 1]} <b>Paso {n} de {len(orden)} · {tit}</b>\n"
        if sec == 'seguridad':
            return self.preguntar(chat, enc + '🚓 ¿La <b>Policía</b> se encuentra en el sitio?', [('si', '✅ Sí se encuentra'), ('no', '❌ No se encuentra')], 'sv:pol', 2)
        preg, ops = self.PREGUNTAS[sec]
        return self.preguntar(chat, enc + preg, ops, 'sv:' + sec, 2 if len(ops) == 2 else 1)

    def menu_reporte(self, chat, s, aviso=''):
        s['chat'] = chat
        s.setdefault('sec', {})
        # quien está validado en la escuela por GPS ya llegó al punto
        if 'llegada' not in s['sec'] and s.get('distancia_m') is not None and s['distancia_m'] <= self.limite_m(s) and \
                (self.en_sitio_obligatorio(s) or s.get('lugar_sup') == 'escuela'):
            self.aplicar_seccion(s, 'llegada', 'si')
            s['llegada_auto'] = True
            aviso = (aviso + '\n' if aviso else '') + f"✅ 1️⃣ Llegada al punto: <b>Sí</b> (GPS: estás a {s['distancia_m']} m de la escuela)"
        pend = self.pendientes(s)
        cab = f"🏫 <b>{s['codigo']} · {s['recinto']}</b>\n👤 {self.quien(s)}"
        if pend and not s.get('revisando'):
            return self.abrir_seccion(chat, s, pend[0], ((aviso + '\n\n') if aviso else '') + cab)
        s['revisando'] = False
        return self.resumen_menu(chat, s, aviso)

    def resumen_menu(self, chat, s, aviso=''):
        s['paso'] = 'menu'
        fotos = s.get('fotos_sec', {})
        est = []
        for i, (k, titulo) in enumerate(self.SECCIONES):
            if not self.aplica(s, k):
                est.append(f"➖ {self.NUM[i]} {titulo}: <i>no aplica</i>")
                continue
            tx = self.texto_seccion(s, k)
            est.append(f"{'✅' if tx else '⬜'} {self.NUM[i]} {titulo}: " + ((tx + (' 📷' if fotos.get(k) else '')) if tx else '<i>pendiente</i>'))
        if s.get('comentario'):
            est.append('💬 ' + s['comentario'][:80])
        est.append('📍 Desde: ' + self.texto_lugar(s))
        falta = self.faltantes(s)
        pie = ('\n\n✅ <b>Todo completo.</b> Revisa y pulsa <b>Enviar reporte</b>. Si algo está mal, toca la sección para corregirla.' if not falta else
               '\n\n📝 Falta: ' + ', '.join(falta) + '.')
        txt = ((aviso + '\n\n') if aviso else '') + f"📋 <b>RESUMEN DEL REPORTE</b>\n🏫 <b>{s['codigo']} · {s['recinto']}</b>\n👤 {self.quien(s)}\n\n" + '\n'.join(est) + pie
        filas = []
        if not falta:
            filas.append([{'text': '✅ ENVIAR REPORTE', 'callback_data': 'h:fin'}])
        else:
            filas.append([{'text': '▶️ Continuar con lo que falta', 'callback_data': 'h:seguir'}])
        filas += [[{'text': f"✏️ {self.NUM[i]} {titulo}", 'callback_data': 'sc:' + k}] for i, (k, titulo) in enumerate(self.SECCIONES) if self.aplica(s, k)]
        filas.append([{'text': '💬 Agregar comentario / otro problema', 'callback_data': 'h:com'}])
        filas.append([{'text': '❌ Cancelar reporte', 'callback_data': 'x:cancelar'}, {'text': '🚪 Salir', 'callback_data': 'x:salir'}])
        return self.enviar(chat, txt, inline=filas)

    def faltantes(self, s):
        sec = s.get('sec', {})
        f = [dict(self.SECCIONES)[k] for k in self.pendientes(s)]
        if sec.get('conexion') in ('sin', 'lento') and not s.get('causa_cx') and self.aplica(s, 'conexion'):
            f.append('🔎 la causa de la falla de conexión')
        if sec.get('conexion') and self.aplica(s, 'conexion') and self.foto_obligatoria_sec(s, 'conexion') and not s.get('foto_test'):
            f.append('📷 la foto del test de conexión')
        return f

    _boton_guiado = boton

    def boton(self, q):
        if str(q.get('data', ''))[:3] in ('pt:', 'rp:'):
            return self.boton_punto(q)
        if q.get('data') == 'h:seguir':
            chat = q['message']['chat']['id']
            s = self.sesiones.get(chat)
            try:
                self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
            except Exception:
                pass
            if not s:
                return self.editar(chat, q['message']['message_id'], '⌛ Este reporte ya no está activo. Pulsa 📝 Nuevo reporte.')
            self.editar(chat, q['message']['message_id'], '▶️ Continuando…')
            return self.menu_reporte(chat, s)
        return self._boton_guiado(q)

    # =====================================================================
    #  OPERADOR / ASISTENTE: no elige la escuela; la ubicación GPS la encuentra
    # =====================================================================
    _iniciar_reporte_base = iniciar_reporte

    def iniciar_reporte(self, chat, r):
        if r.get('supervisor'):
            return self._iniciar_reporte_base(chat, r)
        if not r.get('recintos'):
            return self.enviar(chat, '⚠️ No tienes unidades educativas asignadas en la lista. Contáctate con tu supervisor.', self.teclado_menu(chat))
        self.sesiones[chat] = {'paso': 'ubic_auto', 'novedades': [], 'remoto': False, 'inicio': time.time(), 'problemas': [], 'fotos': []}
        return self.enviar(chat, '📝 <b>Nuevo reporte</b>\n\n📍 Para empezar, envía tu <b>ubicación actual</b> con el botón de abajo (GPS encendido).\n'
                                 f'El bot encuentra solo tu unidad educativa: debes estar a <b>{self.radio_persona(r, (r.get("recintos") or [""])[0]) or self.limite_m()} m o menos</b> de ella.', self.teclado_ubicacion())

    def paso_ubic_auto(self, chat, r, s, m):
        loc = m.get('location')
        lims = {cod: (self.radio_persona(r, cod) or self.limite_m()) for cod in (r.get('recintos') or [])}
        lim = max(lims.values()) if lims else self.limite_m()
        if not loc:
            return self.enviar(chat, '📍 La ubicación es <b>obligatoria</b>. Pulsa <b>📍 Enviar mi ubicación</b>.', self.teclado_ubicacion())
        if m.get('forward_origin') or m.get('forward_date') or m.get('venue'):
            return self.enviar(chat, self.rechazo('la ubicación es <b>reenviada o elegida en el mapa</b>.', 'pulsa <b>📍 Enviar mi ubicación</b> para mandar la actual.'), self.teclado_ubicacion())
        prec = loc.get('horizontal_accuracy')
        if prec and prec > lim:
            return self.enviar(chat, self.rechazo(f'el GPS tiene <b>poca precisión</b> (±{int(prec)} m; se necesita ±{lim} m o mejor).', 'sal a un lugar abierto, espera unos segundos y envíala otra vez.'), self.teclado_ubicacion())
        cands, sin_coord = [], []
        for cod in r.get('recintos') or []:
            rec = self.buscar(cod)
            if not rec:
                continue
            c = parse_coord(rec.get('coordenadas'))
            if not c:
                sin_coord.append((cod, rec))
                continue
            cands.append((distancia_m(c[0], c[1], loc['latitude'], loc['longitude']), cod, rec))
        cands.sort(key=lambda x: x[0])
        dentro = [x for x in cands if x[0] <= lims.get(x[1], lim)]
        if dentro:
            d, cod, rec = dentro[0]
            if self.radio_persona(r, cod):
                s['radio_m'] = self.radio_persona(r, cod)
        elif not cands and len(sin_coord) == 1:      # su escuela no tiene coordenadas en la hoja: se acepta, marcado "sin verificar"
            (cod, rec), d = sin_coord[0], None
        else:
            if cands:
                d, cod, rec = cands[0]
                lim = lims.get(cod, lim)
                s['radio_m'] = lim if self.radio_persona(r, cod) else None
                self.fijar_recinto(s, cod, rec, r)
                s['intentos_fuera'] = s.get('intentos_fuera', 0) + 1
                self.registrar_fuera(chat, r, s, loc, d, prec)
                txt = f'{d/1000:.1f} km' if d >= 1000 else f'{d} m'
                self.log(f"UBICACIÓN RECHAZADA {chat}: {d} m de {cod} (su escuela más cercana)")
                return self.enviar(chat, f"⛔ <b>Usted no puede enviar este reporte</b> porque no está en su unidad educativa.\n\n"
                                         f"🏫 Su escuela más cercana: <b>{cod} · {rec.get('localidad') or rec.get('recinto', '')}</b>\n📏 Está a <b>{txt}</b>. Debe estar a <b>{lim} m o menos</b>.\n\n"
                                         "Cuando esté en la institución, pulse otra vez <b>📍 Enviar mi ubicación</b>, o /cancelar.\n<i>El intento queda registrado y se avisa a su supervisor.</i>",
                                   self.teclado_ubicacion())
            return self.enviar(chat, '⚠️ Tus unidades educativas no tienen coordenadas en la hoja y no puedo ubicarte. Contáctate con tu supervisor.', self.teclado_menu(chat))
        s['ubic_ok'] = {'codigo': cod, 'lat': loc['latitude'], 'lon': loc['longitude'], 'precision_m': prec, 'distancia_m': d}
        self.log(f"UBICADO {chat} en {cod} ({d} m)")
        return self.elegir_recinto(chat, r, s, cod, rec, None)

    _pedir_tipo_base = pedir_tipo

    def pedir_tipo(self, chat, s):
        u = s.get('ubic_ok')
        if u and u.get('codigo') == s.get('codigo') and not s.get('remoto'):
            s.setdefault('problemas', []); s.setdefault('fotos', [])
            s.update(lat=u['lat'], lon=u['lon'], precision_m=u['precision_m'], distancia_m=u['distancia_m'], ubic_ts=time.time(),
                     sin_coordenadas=u['distancia_m'] is None)
            cab = s.pop('cabecera', '')
            d = u['distancia_m']
            self.enviar(chat, (cab + '\n\n' if cab else '') + (f"✅ <b>Te ubiqué en tu unidad educativa</b> (estás a {d} m)." if d is not None else
                              '✅ Ubicación recibida. ⚠️ Tu escuela no tiene coordenadas en la hoja: el reporte quedará <b>sin verificar</b>.'), self.teclado_menu(chat))
            return self.menu_reporte(chat, s)
        return self._pedir_tipo_base(chat, s)

    # =====================================================================
    #  Revisión automática de la foto del test (por los colores del mensaje del sistema electoral)
    #  verde = «realizado con éxito» · naranja = «ya realizó el test» · rojo = «el servidor rechazó la solicitud»
    # =====================================================================
    NOMBRE_TEST = {'ok': '✅ «Test de conexión realizado con éxito»', 'ya': '⚠️ «Su usuario ya realizó el test de conexión»',
                   'rechazo': '⛔ «El servidor rechazó la solicitud»'}

    def detectar_test(self, ruta):
        try:
            from PIL import Image
            im = Image.open(ruta).convert('RGB')
            im.thumbnail((400, 400))
            n = im.size[0] * im.size[1]
            c = {'ok': 0, 'ya': 0, 'rechazo': 0}
            for h, s_, v in im.convert('HSV').getdata():
                if s_ < 100 or v < 80:
                    continue
                if 95 <= h <= 138:
                    c['ok'] += 1
                elif 14 <= h <= 32:
                    c['ya'] += 1
                elif h <= 10 or h >= 240:
                    c['rechazo'] += 1
            orden = sorted(c.items(), key=lambda kv: -kv[1])
            (k1, v1), (_, v2) = orden[0], orden[1]
            if v1 / n >= 0.008 and v1 >= 1.5 * max(v2, 1):
                return k1, {k: round(100 * v / n, 1) for k, v in c.items()}
            return None, {k: round(100 * v / n, 1) for k, v in c.items()}
        except Exception:
            return None, {}

    def revisar_foto_test(self, chat, s, nombre):
        det, pct = self.detectar_test(self.d_fotos / nombre)
        s['foto_detecta'] = det or ''
        elegido = s.get('sec', {}).get('conexion')
        self.log(f"FOTO TEST {chat} ({s.get('codigo')}): elegido={elegido} detectado={det} {pct}")
        if not det:
            return
        if (elegido in ('ok', 'ya', 'rechazo') and det != elegido) or (elegido in ('sin', 'lento') and det in ('ok', 'ya')):
            s['foto_no_coincide'] = True
            self.enviar(chat, f"🤖 <b>Ojo:</b> la foto parece mostrar {self.NOMBRE_TEST[det]}, pero elegiste "
                              f"<b>{re.sub(r'^\S+\s', '', dict(self.PREGUNTAS['conexion'][1]).get(elegido, elegido))}</b>.\n"
                              "Si te equivocaste, corrígelo en el resumen (✏️ 6️⃣ Conexión). Queda anotado para revisión.")
        else:
            s['foto_no_coincide'] = False

    _datos_test = datos_reporte

    def datos_reporte(self, r, s, chat):
        d = self._datos_test(r, s, chat)
        tm = s.get('sec', {}).get('conexion', '')
        d.update(punto=s.get('punto'), puntos=s.get('puntos'), punto_cubierto=bool(s.get('punto_cubierto')), mi_punto=s.get('mi_punto'),
                 cpe_dist=s.get('cpe_dist'), test_msg=tm, test_msg_txt=re.sub(r'^\S+\s', '', dict(self.PREGUNTAS['conexion'][1]).get(tm, '')) if tm else '',
                 foto_detecta=s.get('foto_detecta', ''), foto_no_coincide=bool(s.get('foto_no_coincide')))
        return d

    # ---------------------------------------------------------- ubicación del CPE desde el bot
    guardar_cfg = None   # el servidor pone aquí una función (clave, valor)

    _procesar_cpe = procesar

    def procesar(self, u):
        m = u.get('message') or {}
        chat = m.get('chat', {}).get('id')
        txt = (m.get('text') or '').strip().lower()
        if chat and (txt in ('/fijarcpe', '/cpe') or (self.sesiones.get(chat) or {}).get('paso') == 'fijar_cpe'):
            r = self.registros().get(str(chat), {})
            if not (r.get('estado') == 'aprobado' and r.get('supervisor') and not r.get('grupo_sup')):
                if txt in ('/fijarcpe', '/cpe'):
                    return self.enviar(chat, self.rechazo('solo un <b>supervisor general</b> puede fijar la ubicación del CPE.'))
                return self._procesar_cpe(u)
            if txt in ('/fijarcpe', '/cpe'):
                self.sesiones[chat] = {'paso': 'fijar_cpe', 'inicio': time.time()}
                return self.enviar(chat, '🏢 Estando <b>dentro del CPE (delegación)</b>, envía tu ubicación actual: se guardará como la ubicación oficial del CPE.', self.teclado_ubicacion())
            loc = m.get('location')
            if txt in ('cancelar', '/cancelar'):
                self.sesiones.pop(chat, None)
                return self.enviar(chat, 'Cancelado.', self.teclado_menu(chat))
            if not loc or m.get('forward_origin') or m.get('forward_date') or m.get('venue'):
                return self.enviar(chat, '📍 Pulsa <b>📍 Enviar mi ubicación</b> (la actual, no reenviada).', self.teclado_ubicacion())
            if callable(self.guardar_cfg):
                self.guardar_cfg('cpe_coordenadas', f"{loc['latitude']:.6f};{loc['longitude']:.6f}")
            self.sesiones.pop(chat, None)
            self.log(f"CPE FIJADO por {chat}: {loc['latitude']:.6f};{loc['longitude']:.6f}")
            return self.enviar(chat, f"✅ Ubicación del CPE guardada ({loc['latitude']:.5f}, {loc['longitude']:.5f}). Desde ahora se verifica a quien diga «Estoy en el CPE».", self.teclado_menu(chat))
        return self._procesar_cpe(u)

    # =====================================================================
    #  PUNTOS DE LA ESCUELA (operador 1, operador 2…)
    #  · Operador / asistente: la 1.ª vez elige su punto y queda fijo; solo puede volver a enviar SU punto.
    #  · Supervisor general: cualquier escuela y cualquier punto · Supervisor de grupo: las de su grupo.
    #  · Volver a enviar = pide el motivo; el anterior queda en el historial como «reemplazado».
    # =====================================================================
    def mi_punto(self, r, cod, pts=None):
        try:
            for p_ in (self.personal.por_ids(r.get('personas')) if self.personal else []):
                if p_.get('codigo') == cod and str(p_.get('punto') or '').isdigit():
                    return int(p_['punto'])
        except Exception:
            pass
        return None

    def fijar_mi_punto(self, r, cod, k):
        try:
            lista = self.personal.lista()
            ids = set(r.get('personas') or [])
            for p_ in lista:
                if p_.get('id') in ids and p_.get('codigo') == cod:
                    p_['punto'] = str(k)
            self.personal.guardar(lista)
        except Exception as e:
            self.log(f'no se pudo fijar el punto: {e!r}')

    def estado_puntos(self, cod, n, hechos):
        asignados = {}
        try:
            for p_ in self.personal.lista():
                if p_.get('codigo') == cod and str(p_.get('punto') or '').isdigit() and not p_.get('inactivo'):
                    asignados.setdefault(int(p_['punto']), []).append(f"{'Op.' if p_['rol'] == 'operador' else 'Asist.'} {nombre_propio(p_['nombre']).split(' ')[0]}")
        except Exception:
            pass
        l = []
        for k in range(1, n + 1):
            x = hechos.get(k)
            l.append(f"{'✅' if x else '⏳'} <b>Punto {k}</b>" + (f" ({', '.join(asignados[k])})" if asignados.get(k) else '') +
                     (f" — enviado {str(x.get('terminado') or x.get('fecha', ''))[11:16]} por {nombre_propio(x.get('reportante', ''))} (#{x['id']})" if x else ' — falta'))
        return '\n'.join(l)

    def decidir_punto(self, chat, r, s, cod):
        n = self.puntos_de(cod)
        hechos = self.hechos_por_punto(cod, n)
        s['puntos'] = n
        mi = None if s.get('remoto') else self.mi_punto(r, cod)
        s['mi_punto'] = mi
        cab = s.pop('cabecera', '')
        estado = self.estado_puntos(cod, n, hechos)
        if n == 1 and not hechos:
            s['punto'] = 1
            s['cabecera'] = cab
            return self.pedir_tipo(chat, s)
        if mi and mi <= n:            # operador / asistente con su punto ya fijado
            if mi not in hechos:
                s['punto'] = mi
                s['cabecera'] = (cab + f"\n\n🏫 Puntos de esta escuela:\n{estado}\n\n📍 Usted es del <b>punto {mi}</b>.").strip()
                return self.pedir_tipo(chat, s)
            s['paso'] = 'elegir_punto'
            return self.preguntar(chat, (cab + '\n\n' if cab else '') + f"🏫 Puntos de esta escuela:\n{estado}\n\n"
                                  f"ℹ️ <b>Su punto ({mi}) ya fue enviado hoy.</b> Usted solo puede enviar el punto {mi}. ¿Quiere <b>volver a enviarlo</b>? (el anterior queda en el historial)",
                                  [(f'{mi}', f'🔄 Volver a enviar el punto {mi}'), ('no', '❌ No, dejarlo así')], 'rp', 1)
        s['paso'] = 'elegir_punto'
        quien = '¿De qué <b>punto</b> hace el test de conexión?' if s.get('remoto') else \
            '¿De qué <b>punto</b> es usted? Elíjalo bien: <b>quedará fijo</b> y después solo podrá enviar ese punto.'
        ops = [(str(k), (f'🔄 Punto {k} (ya enviado: reemplazar)' if k in hechos else f'📍 Punto {k}')) for k in range(1, n + 1)]
        return self.preguntar(chat, (cab + '\n\n' if cab else '') + f"🏫 Esta escuela tiene <b>{n} punto(s)</b>:\n{estado}\n\n{quien}", ops, 'pt', 2 if n <= 4 else 3)

    def boton_punto(self, q):
        chat = q['message']['chat']['id']
        msg = q['message']['message_id']
        try:
            self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
        except Exception:
            pass
        s = self.sesiones.get(chat)
        r = self.registros().get(str(chat), {})
        if not s or s.get('paso') != 'elegir_punto':
            return self.editar(chat, msg, '⌛ Este paso ya no está activo. Pulsa 📝 Nuevo reporte.')
        pref, val = q['data'][:2], q['data'][3:]
        if val == 'no':
            self.sesiones.pop(chat, None)
            self.editar(chat, msg, '👌 Se deja como está.')
            return self.enviar(chat, 'No se envió nada nuevo. Tu reporte anterior sigue vigente.', self.teclado_menu(chat))
        k = int(val)
        mi = s.get('mi_punto')
        if not s.get('remoto') and mi and k != mi:
            return self.editar(chat, msg, self.rechazo(f'usted es del <b>punto {mi}</b>; no puede enviar el punto {k}.', 'pide a tu supervisor que lo cambie si está mal asignado.'))
        hechos = self.hechos_por_punto(s['codigo'], s['puntos'])
        s['punto'] = k
        if not s.get('remoto') and not mi:
            self.fijar_mi_punto(r, s['codigo'], k)
            s['mi_punto'] = k
            self.log(f"PUNTO FIJADO {chat} en {s['codigo']}: {k}")
        if k in hechos:
            s['reemplaza'] = hechos[k]['id']
            s['paso'] = 'motivo_reemplazo'
            self.editar(chat, msg, f"🔄 Volver a enviar el <b>punto {k}</b> (reemplaza al reporte #{hechos[k]['id']})")
            return self.enviar(chat, '✍️ Escribe el <b>motivo</b> por el que se vuelve a enviar (por ejemplo: «cambió el estado del enlace», «me equivoqué en la foto»):',
                               {'keyboard': [[{'text': 'cancelar'}]], 'resize_keyboard': True, 'one_time_keyboard': True})
        self.editar(chat, msg, f"📍 Reporte del <b>punto {k}</b>" + (' (queda fijo para usted)' if not s.get('remoto') and not mi else ''))
        return self.pedir_tipo(chat, s)

    def paso_motivo(self, chat, r, s, txt):
        if len((txt or '').strip()) < 5:
            return self.enviar(chat, self.rechazo('el motivo es muy corto.', 'escribe en una frase por qué se vuelve a enviar.'))
        s['motivo_reemplazo'] = txt.strip()[:300]
        self.enviar(chat, f"✅ Motivo guardado. Al enviar, el reporte <b>#{s['reemplaza']}</b> quedará como <b>reemplazado</b> en el historial.", self.teclado_menu(chat))
        return self.pedir_tipo(chat, s)

    # ---------------------------------------------------------- personal del CPE (digitación): sin acceso al bot
    def solo_cpe(self, r):
        try:
            pers = self.personal.por_ids(r.get('personas')) if self.personal and r.get('personas') else []
        except Exception:
            pers = []
        return bool(pers) and all(p_.get('rol') == 'cpe' for p_ in pers)

    def aviso_cpe(self, chat):
        try:
            gen = self.personal.generales() if self.personal else []
        except Exception:
            gen = []
        cont = '\n'.join(f"👤 <b>{nombre_propio(g.get('nombre', ''))}</b>" + (f" · 📞 {g.get('celular')}" if g.get('celular') else '') for g in gen)
        self.log(f"CPE sin acceso {chat}")
        return self.enviar(chat, "🏢 Usted está registrado como <b>personal del CPE (digitación de actas)</b>.\n"
                                 "Este bot es solo para el personal de los recintos y sus supervisores, así que <b>no puede hacer reportes aquí</b>.\n\n"
                                 "Para cualquier novedad, <b>contáctese con el supervisor general</b>:\n" + (cont or 'su supervisor general'),
                           {'keyboard': [[{'text': 'ℹ️ Ayuda'}], [{'text': '🚪 Salir'}]], 'resize_keyboard': True, 'is_persistent': True})

    _procesar_rol = procesar

    def procesar(self, u):
        m = u.get('message') or {}
        chat = m.get('chat', {}).get('id')
        if chat and not u.get('callback_query'):
            r = self.registros().get(str(chat))
            t_ = (m.get('text') or '').strip().lower()
            if r and r.get('estado') == 'aprobado' and t_ not in ('🚪 salir', '/salir', 'salir') and self.solo_cpe(r):
                self.sesiones.pop(chat, None)
                return self.aviso_cpe(chat)
        return self._procesar_rol(u)

    _boton_rol = boton

    def boton(self, q):
        chat = q.get('message', {}).get('chat', {}).get('id')
        r = self.registros().get(str(chat))
        if r and r.get('estado') == 'aprobado' and self.solo_cpe(r):
            try:
                self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
            except Exception:
                pass
            return self.aviso_cpe(chat)
        return self._boton_rol(q)


    # ---------------------------------------------------------- AUTORIDAD (Directora de la Delegación): solo resúmenes ejecutivos
    resumen_directora = None
    BOTONES_AUT = {'📊 resumen general': 'general', '🌐 pruebas de conexión': 'pruebas', '⚠️ problemas en escuelas': 'problemas',
                   '🚪 problemas de ingreso': 'ingreso', '🌧️ clima y riesgos': 'clima', '📥 informe completo (excel)': 'excel',
                   '📡 enlaces arriba / abajo': 'enlaces', '🚓 seguridad e inundaciones': 'seguridad'}
    informe_completo = None      # lo pone servidor.py: devuelve (nombre, bytes) del Excel completo

    def chats_autoridad(self):
        return [int(k) for k, v in list(self.registros().items()) if v.get('estado') == 'aprobado' and self.autoridad_de(v)]

    def autoridad_de(self, r):
        try:
            pers = self.personal.por_ids(r.get('personas')) if self.personal and r.get('personas') else []
        except Exception:
            pers = []
        return pers[0] if pers and all(p_.get('rol') == 'autoridad' for p_ in pers) else None

    def teclado_autoridad(self):
        return {'keyboard': [[{'text': '📊 Resumen general'}], [{'text': '📡 Enlaces arriba / abajo'}, {'text': '🌐 Pruebas de conexión'}],
                             [{'text': '🚓 Seguridad e inundaciones'}, {'text': '🚪 Problemas de ingreso'}],
                             [{'text': '⚠️ Problemas en escuelas'}, {'text': '🌧️ Clima y riesgos'}], [{'text': '📥 Informe completo (Excel)'}], [{'text': '🚪 Salir'}]],
                'resize_keyboard': True, 'is_persistent': True}

    def nombre_autoridad(self, p):
        pal = nombre_propio(p.get('nombre', '')).split()
        corto = ' '.join(pal[:1] + pal[2:3]) if len(pal) >= 4 else ' '.join(pal)      # "Rosa Piedad Tapia Andino" -> "Rosa Tapia"
        return (p.get('trato', '') + ' ' + corto).strip()

    def bienvenida_autoridad(self, chat, p):
        self.log(f"AUTORIDAD ingresó {chat}: {p.get('nombre')}")
        n = self.nombre_autoridad(p)
        el = p.get('genero') != 'm'
        self.enviar(chat, f"🌟 <b>{'Bienvenida' if el else 'Bienvenido'}, {n}</b>\n<i>{p.get('cargo') or 'Autoridad de la Delegación Provincial Electoral del Guayas'}</i>\n\n"
                          f"Es un gusto {'saludarla' if el else 'saludarlo'}. Este es el bot de <b>Monitoreo Técnico CNE 2027</b> del Guayas.\n"
                          "Aquí verá, en resumen y en el momento que lo necesite, cómo están las escuelas de toda la provincia:\n\n"
                          "📊 <b>Resumen general</b> — todo en un solo mensaje\n"
                          "📡 <b>Enlaces arriba / abajo</b> — cuántos funcionan, cuáles cayeron y cuáles volvieron\n"
                          "🌐 <b>Pruebas de conexión</b> — cuántas escuelas ya hicieron el test y su resultado\n"
                          "🚓 <b>Seguridad e inundaciones</b> — escuelas que no abrieron, sin policía, inundaciones y contingencias\n"
                          "🚪 <b>Problemas de ingreso</b> — escuelas cerradas o a las que no se pudo llegar\n"
                          "⚠️ <b>Problemas en escuelas</b> — sin luz, equipos, seguridad\n"
                          "🌧️ <b>Clima y riesgos</b> — escuelas con riesgo por lluvia\n"
                          "📥 <b>Informe completo</b> — el Excel con todo el detalle\n\n"
                          "Durante el <b>simulacro</b> y el <b>día de elecciones</b> le llegará un aviso automático cada 10 % de avance, "
                          "y al <b>50 %</b> y al <b>100 %</b> el informe completo en Excel.\n\n"
                          "Use los botones de abajo 👇. La información se actualiza sola con lo que reporta el personal en territorio.",
                   self.teclado_autoridad())
        return self.enviar_resumen_aut(chat, 'general')

    def enviar_resumen_aut(self, chat, sec):
        if sec == 'excel':
            self.enviar(chat, '⏳ Preparando el informe completo... (puede tardar un minuto)', self.teclado_autoridad())
            try:
                nombre, datos = self.informe_completo('pedido por la Directora')
                cab = (self.etiqueta_modo() + '\n') if getattr(self, 'etiqueta_modo', None) else ''
                return self.enviar_documento(chat, nombre, datos, cab + '📥 <b>Informe completo</b> · todo Guayas') or self.enviar(chat, '⚠️ No se pudo enviar el archivo. Intente de nuevo.')
            except Exception as e:
                self.log(f"ERROR informe completo: {e!r}")
                return self.enviar(chat, '⚠️ No se pudo generar el informe en este momento.', self.teclado_autoridad())
        try:
            txt = self.resumen_directora(sec) if self.resumen_directora else 'El resumen no está disponible en este momento.'
        except Exception as e:
            self.log(f"ERROR resumen directora: {e!r}")
            txt = '⚠️ No se pudo armar el resumen en este momento. Intente de nuevo en un minuto.'
        return self.enviar(chat, txt, self.teclado_autoridad())

    _procesar_aut = procesar

    def procesar(self, u):
        m = u.get('message') or {}
        chat = m.get('chat', {}).get('id')
        if chat and not u.get('callback_query'):
            r = self.registros().get(str(chat))
            t_ = (m.get('text') or '').strip().lower()
            p = self.autoridad_de(r) if r and r.get('estado') == 'aprobado' else None
            if p:
                self.sesiones.pop(chat, None)
                if t_ in ('🚪 salir', '/salir', 'salir'):
                    # 🏛️ la Directora NO pierde su registro al «salir»: solo se guarda el menú (no se le vuelve a pedir el número)
                    self.log(f"AUTORIDAD cerró el menú {chat}")
                    return self.enviar(chat, '🚪 <b>Listo, se cerró el menú.</b>\nSu acceso queda guardado: cuando quiera volver toque '
                                             '<b>🏛️ Entrar al monitoreo</b> (no hace falta volver a compartir el número).',
                                       {'keyboard': [[{'text': '🏛️ Entrar al monitoreo'}]], 'resize_keyboard': True, 'is_persistent': True})
                if t_ in self.BOTONES_AUT:
                    return self.enviar_resumen_aut(chat, self.BOTONES_AUT[t_])
                if t_ in ('/start', 'hola', 'menu', 'menú', '/menu', 'ℹ️ ayuda', 'ayuda', '/ayuda', '🏛️ entrar al monitoreo', 'entrar',
                          'reiniciar', '/reiniciar', 'actualizar', 'reset', '🔄 reiniciar'):
                    return self.bienvenida_autoridad(chat, p)
                return self.enviar_resumen_aut(chat, 'general')
        return self._procesar_aut(u)

    _boton_aut = boton

    def boton(self, q):
        chat = q.get('message', {}).get('chat', {}).get('id')
        r = self.registros().get(str(chat))
        if r and r.get('estado') == 'aprobado' and self.autoridad_de(r):
            try:
                self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
            except Exception:
                pass
            return self.enviar_resumen_aut(chat, 'general')
        return self._boton_aut(q)

    # ---------------------------------------------------------- MODO NORMAL: no se reciben reportes hasta que el admin active una jornada
    jornada_info = None      # lo pone servidor.py: devuelve la jornada activa (prueba / simulacro / elecciones) o None
    jornada_cambiar = None   # lo pone servidor.py: activar_jornada(modo, usuario, avisar)
    _iniciar_jor = iniciar_reporte

    def iniciar_reporte(self, chat, r):
        try:
            j = self.jornada_info() if self.jornada_info else {'modo': 'sin_control'}
        except Exception:
            j = {'modo': 'sin_control'}
        if j and j.get('modo') == 'ensayo':
            self.enviar(chat, '🧰 <b>MODO PRUEBAS</b> · lo que reporte ahora es <b>solo de prueba</b>: queda aparte y no se mezcla con lo real.')
        if not j:
            self.log(f"REPORTE NO PERMITIDO {chat} ({r.get('nombre', '')}): modo normal")
            return self.enviar(chat, "⏸️ <b>Todavía no se puede reportar.</b>\n"
                                     "No ha comenzado una <b>prueba técnica</b>, un <b>simulacro</b> ni las <b>elecciones</b>.\n\n"
                                     "Espere a que el <b>administrador</b> lo active: le llegará un aviso por aquí. 🙏", self.teclado_menu(chat))
        return self._iniciar_jor(chat, r)

    # ---------------------------------------------------------- 🧰 ENSAYO: los reportes de prueba quedan marcados y solo se ven durante el ensayo
    def _ensayo_id(self):
        try:
            j = self.jornada_info() if self.jornada_info else None
        except Exception:
            j = None
        return j['id'] if j and j.get('modo') == 'ensayo' else ''

    def reportes(self):
        e = self._ensayo_id()
        lc = getattr(self, 'leer_cache', None)
        base = lc(self.f_rep, []) if lc else self.leer_json(self.f_rep, [])
        return [dict(r) for r in base if (r.get('ensayo') or '') == e]

    _agregar_base = agregar_reporte

    def agregar_reporte(self, rep, dia=True):
        e = self._ensayo_id()
        if e:
            rep['ensayo'] = e
            dia = False            # el ensayo no se escribe en los CSV por día
        return self._agregar_base(rep, dia)

    def chats_generales(self):
        return [int(k) for k, v in list(self.registros().items()) if v.get('estado') == 'aprobado' and v.get('supervisor') and not v.get('grupo_sup')
                and not self.autoridad_de(v)]

    # ---------------------------------------------------------- MODO NORMAL: el bot NO acepta nada de nadie (solo la Directora puede consultar)
    MSG_NORMAL = ("⏸️ <b>El modo no está activo</b> (no hay prueba, simulacro ni elecciones), "
                  "así que ahora no se recibe ningún mensaje ni reporte.\n\n"
                  "📞 Por favor, <b>pida al administrador que active el modo</b> para poder hacer esto. Cuando se active, le llegará un aviso por aquí. 🙏")
    _procesar_normal = procesar

    def _es_admin_update(self, u):
        q = u.get('callback_query') or {}
        m = u.get('message') or {}
        chat = (q.get('message') or m).get('chat', {}).get('id')
        r = self.registros().get(str(chat)) if chat else None
        if not (r and r.get('estado') == 'aprobado'):
            return False
        pp = getattr(self, 'puede_pedir', None)       # administrador o supervisor general/nacional (los que tienen «ver como»)
        return bool(r.get('avisos') or (pp(r) if pp else False))

    def _es_autoridad_update(self, u):
        q = u.get('callback_query') or {}
        m = u.get('message') or {}
        chat = (q.get('message') or m).get('chat', {}).get('id')
        r = self.registros().get(str(chat)) if chat else None
        if r and r.get('estado') == 'aprobado' and self.autoridad_de(r):
            return True
        ct = m.get('contact')
        if ct and self.personal and ct.get('user_id') == m.get('from', {}).get('id'):
            try:
                pers = self.personal.por_telefono(ct.get('phone_number', ''))
                return bool(pers) and all(p_.get('rol') == 'autoridad' for p_ in pers)
            except Exception:
                return False
        return False

    def _es_supervisor_update(self, u):
        """🧭 ¿Es un SUPERVISOR (o admin)? Ellos siempre pueden entrar y usar su menú, aunque el modo esté en pausa (modo normal).
        Vale el registro aprobado o, si todavía no se vincula, su número en Personal con rol supervisor (el que comparte o el que ya dejó)."""
        try:
            q = u.get('callback_query') or {}
            m = u.get('message') or {}
            chat = (q.get('message') or m).get('chat', {}).get('id')
            if not chat:
                return False
            r = self.registros().get(str(chat)) or {}
            if r.get('estado') == 'aprobado':
                return bool(r.get('supervisor') or r.get('avisos'))
            if r.get('estado') not in (None, '', 'registrando') or not self.personal:     # «registrando» = tocó /start y falta su número
                return False
            ct = m.get('contact') or {}
            tel = ct.get('phone_number', '') if ct and ct.get('user_id') == (m.get('from') or {}).get('id') else ''
            tel = tel or (self.rechazos().get(str(chat)) or {}).get('telefono', '')
            pers = self.personal.por_telefono(tel) if tel else []
            return bool(pers) and any(p_.get('rol') == 'supervisor' for p_ in pers)
        except Exception:
            return False

    def procesar(self, u):
        try:
            activo = self.jornada_info() if self.jornada_info else True
        except Exception:
            activo = True
        if activo or self._es_autoridad_update(u) or self._es_admin_update(u) or self._es_supervisor_update(u):   # 🛠️ admin y supervisor general/nacional siempre usan su menú y «ver como» (aunque esté en pausa)
            return self._procesar_normal(u)
        q = u.get('callback_query')
        m = u.get('message') or {}
        chat = (q.get('message') if q else m or {}).get('chat', {}).get('id')
        if q:
            try:
                self._llamar('answerCallbackQuery', {'callback_query_id': q['id'], 'text': '⏸️ El bot está en pausa: espere a que el administrador active la jornada.',
                                                     'show_alert': True}, 10)
            except Exception:
                pass
            return None
        if not chat:
            return None
        if m.get('chat', {}).get('type', 'private') != 'private':
            self.registrar_rechazo(m, 'grupo', chat)
            return None
        self.sesiones.pop(chat, None)
        reg_ = self.registros().get(str(chat)) or {}
        if self.esta_bloqueado(chat, reg_.get('telefono', '')):
            self.registrar_rechazo(m, 'bloqueado', chat)
            return None
        if reg_.get('estado') != 'aprobado':
            ct_ = m.get('contact') or {}
            tel_ = ct_.get('phone_number', '') if ct_.get('user_id') == (m.get('from') or {}).get('id') else ''
            ya_ = (self.rechazos().get(str(chat)) or {})
            if self.es_inscrito_tel(tel_ or ya_.get('telefono', '')):
                # 👤 su número SÍ está en la lista (todavía no se vinculó): nunca se bloquea; se le dice que el modo no está activo
                self.registrar_rechazo(m, 'inscrito_pausa', chat, tel_)
                ult = self.__dict__.setdefault('_aviso_normal', {})
                if time.time() - ult.get(chat, 0) > 300 or tel_:
                    ult[chat] = time.time()
                    return self.enviar(chat, self.MSG_INSCRITO_PAUSA, {'remove_keyboard': True})
                return None
            dc_ = self.datos_consentidos(m, chat)
            if dc_ == 'inscrito':
                self.registrar_rechazo(m, 'inscrito_pausa', chat, tel_)
                return self.enviar(chat, self.MSG_INSCRITO_PAUSA, {'remove_keyboard': True})
            if dc_:
                return None
            # 🕵️ no es de la lista: se le AVISA que está intentando entrar a un bot de uso exclusivo, se anota todo y al 2.º intento se bloquea
            self.intento_no_autorizado(m, 'en_proceso' if reg_ else 'desconocido', chat, tel_)
            return None
        self.registrar_rechazo(m, 'registrado', chat)
        ult = self.__dict__.setdefault('_aviso_normal', {})
        if time.time() - ult.get(chat, 0) < 300:          # dentro de 5 min: respuesta corta (nunca se queda mudo), máx. 1 por segundo
            corto = self.__dict__.setdefault('_aviso_normal_c', {})
            if time.time() - corto.get(chat, 0) < 0.8:
                return None
            corto[chat] = time.time()
            return self.enviar(chat, '⏸️ El modo sigue <b>sin activar</b>. Pida al <b>administrador</b> que lo active.', {'remove_keyboard': True})
        ult[chat] = time.time()
        self.log(f"MENSAJE NO ACEPTADO {chat} (modo normal)")
        return self.enviar(chat, self.MSG_NORMAL, {'remove_keyboard': True})

    # ---------------------------------------------------------- reporte hecho desde la PÁGINA WEB (admin o supervisor de su grupo)
    def reporte_web(self, base, campos, por, fotos=None):
        """Crea un reporte igual a los del bot, con origen 'web'. Los problemas se calculan con las mismas reglas."""
        permitidos = {'test_msg', 'luz', 'ingreso', 'inundacion_sn', 'llegada', 'policia', 'ffaa', 'comentario', 'causa_txt_web'}
        c = {k: str(v)[:600] for k, v in (campos or {}).items() if k in permitidos and v not in (None, '')}
        x = {**base, **c, 'fecha': time.strftime('%Y-%m-%d %H:%M:%S'), 'terminado': time.strftime('%Y-%m-%d %H:%M:%S'),
             'estado_reporte': 'completo', 'revisado': False, 'remoto': True, 'origen': 'web', 'tipo': 'web',
             'reportante': por.get('nombre', ''), 'rol': por.get('rol', ''), 'telefono': por.get('celular', ''), 'cedula': por.get('cedula', ''),
             'chat_id': None, 'lugar_txt': '🖥️ Desde la página web (' + por.get('usuario', '') + ')', 'novedades': [], 'fotos': fotos or [],
             'foto': (fotos or [{}])[0].get('foto', '') if fotos else ''}
        tm = c.get('test_msg', '')
        x['conexion'] = {'ya': 'ok', 'rechazo': 'login'}.get(tm, tm)
        x['test_msg_txt'] = re.sub(r'^\S+\s', '', dict(self.PREGUNTAS['conexion'][1]).get(tm, '')) if tm else ''
        pr = []
        for k, cond in (('luz', x.get('luz') == 'no'), ('acceso', x.get('ingreso') == 'no'), ('inundado', x.get('inundacion_sn') == 'si'),
                        ('llegada', x.get('llegada') == 'no'), ('seguridad', 'no' in (x.get('policia'), x.get('ffaa'))), ('sistema', tm == 'rechazo')):
            if cond:
                pr.append(k)
        if tm in ('sin', 'lento'):
            pr.append('equipo')
        x['problemas'] = pr
        x['seguridad'] = 'no' if 'no' in (x.get('policia'), x.get('ffaa')) else ('si' if x.get('policia') else '')
        rid = self.agregar_reporte(x, dia=True)
        self.log(f"REPORTE WEB #{rid} ({x.get('codigo')}) por {por.get('nombre', '')}: {c}")
        return {**x, 'id': rid}


    # ---------------------------------------------------------- "⏳ espere": que la persona sepa que el bot NO se colgó
    ESPERA_SEG = 3          # si tarda más que esto, se le avisa
    LENTO_SEG = 25          # si tarda muchísimo, segundo aviso (con la fila de espera)

    def _accion(self, chat, accion='typing'):
        try:
            self._llamar('sendChatAction', {'chat_id': chat, 'action': accion}, 8)
        except Exception:
            pass

    def _procesar_con_espera(self, chat, u):
        m = u.get('message') or {}
        aviso = {}
        t0 = u.get('_recibido') or time.time()        # cuenta desde que llegó (incluye la espera en la fila)
        hecho = threading.Event()

        def _espera():
            if not chat or hecho.is_set():
                return
            if self._en_cola[0] >= 6 or self.__dict__.get('_pend', 0) > self.HILOS:
                # Telegram saturado (muchísimos usuarios): otro mensaje empeoraría la fila → solo "escribiendo…" cada 4 s
                while not hecho.wait(4):
                    self._accion(chat)
                return
            r_ = self.enviar(chat, '⏳ <b>Un momento por favor…</b> estoy procesando su información. No es necesario volver a pulsar.')
            if r_:
                aviso['id'] = r_.get('message_id')

        def _lento():
            if chat and not hecho.is_set():
                ult_ = self.__dict__.setdefault('_aviso_lento', {})
                if time.time() - ult_.get(chat, 0) < 900:       # máximo un aviso de "lento" cada 15 min por persona
                    return
                ult_[chat] = time.time()
                fila = self.__dict__.get('_pend', 0) + self._en_cola[0]
                seg = int(fila * self._espaciado[0] * 1.3) + 5
                self.enviar(chat, '🐢 <b>Hay muchas personas usando el bot ahora</b>' + (f' ({fila} mensajes en fila)' if fila > 20 else '') +
                                  '. Su mensaje <b>sí llegó</b> y se guarda en orden: ' + (f'le respondo en aprox. <b>{seg} s</b>.' if fila > 20 else 'ya le respondo.') +
                                  '\n<i>No es necesario volver a pulsar.</i>')
                self._accion(chat)

        ya = time.time() - t0
        t1 = threading.Timer(max(0.1, self.ESPERA_SEG - ya), _espera)
        t2 = threading.Timer(max(0.2, self.LENTO_SEG - ya), _lento)
        t1.daemon = t2.daemon = True
        t1.start(); t2.start()
        q_ = u.get('callback_query')
        if q_ and chat:
            self._tl.fusion = {'chat': chat, 'msg': q_.get('message', {}).get('message_id')}
        try:
            return self.procesar(u)
        finally:
            hecho.set()
            try:
                self._flush_fusion()
            finally:
                self._tl.fusion = None
            t1.cancel(); t2.cancel()
            dur = time.time() - t0
            if aviso.get('id'):
                try:
                    self._llamar('deleteMessage', {'chat_id': chat, 'message_id': aviso['id']}, 10)
                except Exception:
                    pass
            if dur > self.ESPERA_SEG:
                self.log(f"LENTO {chat}: {dur:.1f} s para responder")
                self.estado['lento'] = {'fecha': time.strftime('%Y-%m-%d %H:%M:%S'), 'seg': round(dur, 1)}


    # ---------------------------------------------------------- SIN SEÑAL: no se pierde nada
    SESION_REPORTE_SEG = 6 * 3600     # un reporte ya empezado se guarda hasta 6 h (por si se va la señal)
    REGRESO_SEG = 180                 # si vuelve a escribir después de 3 min con un reporte abierto: "volvió la señal"

    def limite_sesion(self, s):
        return self.SESION_REPORTE_SEG if s and s.get('rid') else SESION_MAX_SEG

    def a_bandeja(self, d):
        """Respuesta del bot que no se pudo enviar (la PC sin internet): se guarda y se manda cuando vuelva la conexión."""
        f = self.d_rep / 'bandeja_salida.json'
        with self.lock:
            l = self.leer_json(f, [])
            l.append({'d': d, 'hora': time.strftime('%H:%M'), 't': time.time()})
            self.guardar_json(f, l[-1000:])

    def vaciar_bandeja(self):
        f = self.d_rep / 'bandeja_salida.json'
        if not f.exists():
            return
        with self.lock:
            l = self.leer_json(f, [])
            self.guardar_json(f, [])
        if not l:
            return
        quedan, n = [], 0
        for x in l:
            if time.time() - x.get('t', 0) > 6 * 3600:      # muy viejo: ya no sirve
                continue
            d = dict(x['d'])
            d['text'] = f"📶 <i>(mensaje de las {x.get('hora', '')} que no se pudo enviar por falta de conexión)</i>\n" + str(d.get('text', ''))
            try:
                self._llamar('sendMessage', d, 20)
                n += 1
            except urllib.error.HTTPError:
                pass
            except Exception:
                quedan.append(x)
        if quedan:
            with self.lock:
                self.guardar_json(f, quedan + self.leer_json(f, []))
        if n:
            self.log(f"BANDEJA: {n} mensajes pendientes enviados al volver la conexión")

    _espera_base = _procesar_con_espera

    def _procesar_con_espera(self, chat, u):
        act = self.__dict__.setdefault('_ult_act', {})
        ant = act.get(chat)
        act[chat] = time.time()
        s = self.sesiones.get(chat)
        q = u.get('callback_query') or {}
        if chat and s and s.get('rid') and ant and time.time() - ant > self.REGRESO_SEG and not str(q.get('data', '')).startswith('h:'):
            hechas = 6 - len(self.pendientes(s)) if hasattr(self, 'pendientes') else None
            self.enviar(chat, f"📶 <b>Volvió la señal.</b> Tu reporte de <b>{s.get('codigo', '')} · {s.get('recinto', '')}</b> está <b>guardado</b> hasta donde llegaste"
                              + (f" ({hechas} de 6 partes)" if hechas is not None else '') + ".\nPuedes seguir, o enviar ya lo que tienes:",
                        inline=[[{'text': '▶️ Continuar', 'callback_data': 'h:seguir'}], [{'text': '📤 Enviar ahora lo que ya tengo', 'callback_data': 'h:enviarya'}]])
        return self._espera_base(chat, u)

    _boton_senal = boton

    def boton(self, q):
        if q.get('data') != 'h:enviarya':
            return self._boton_senal(q)
        chat = q['message']['chat']['id']
        try:
            self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
        except Exception:
            pass
        s = self.sesiones.get(chat)
        r = self.registros().get(str(chat), {})
        if not s or not s.get('rid'):
            return self.editar(chat, q['message']['message_id'], '⌛ Este reporte ya no está abierto. Pulsa 📝 Nuevo reporte.')
        falta = self.faltantes(s)
        if not falta:
            self.editar(chat, q['message']['message_id'], '📤 Enviando…')
            return self.finalizar(chat, r, s)
        try:
            datos = self.datos_reporte(r, s, chat)
        except Exception:
            datos = {}
        datos.update(estado_reporte='incompleto', sin_senal=True, faltaba=falta, terminado=time.strftime('%Y-%m-%d %H:%M:%S'))
        self.actualizar_reporte(s['rid'], datos)
        self.sesiones.pop(chat, None)
        self.log(f"ENVIADO SIN COMPLETAR (sin señal) #{s['rid']} ({s.get('codigo')}) por {chat}: faltó {falta}")
        self.editar(chat, q['message']['message_id'], '📤 Enviado.')
        return self.enviar(chat, f"📤 <b>REPORTE ENVIADO</b> con lo que alcanzaste a llenar (#{s['rid']}).\n"
                                 f"Quedó como <b>INCOMPLETO por falta de señal</b>. Faltó: {', '.join(re.sub('<[^>]+>', '', x) for x in falta)}.\n"
                                 "Tu supervisor lo verá. Cuando tengas buena señal puedes hacer uno nuevo con 📝 Nuevo reporte.", self.teclado_menu(chat))


    # ---------------------------------------------------------- web + Telegram en la misma escuela: conviven, no se pisan
    def registros_hoy(self, cod):
        hoy = time.strftime('%Y-%m-%d')
        return [x for x in self.reportes() if x.get('codigo') == cod and str(x.get('fecha', '')).startswith(hoy)
                and x.get('estado_reporte', 'completo') in ('completo', 'incompleto')]

    def nota_orden(self, cod, rid):
        """'Es el registro N.º 2 de esta escuela hoy (1 desde la página)'. Nada se reemplaza: todo queda en el reporte de la escuela."""
        try:
            l = sorted(self.registros_hoy(cod), key=lambda x: (x.get('fecha', ''), x.get('id', 0)))
            n = next((i + 1 for i, x in enumerate(l) if x.get('id') == rid), len(l))
            web = sum(1 for x in l if x.get('origen') == 'web' and x.get('id') != rid)
            if n <= 1:
                return ''
            return f"\n📑 Es el <b>registro N.º {n}</b> de esta escuela hoy" + (f" ({web} hecho(s) desde la página web)" if web else '') + \
                   ': queda junto a los anteriores en el reporte de la escuela.'
        except Exception:
            return ''

    _decidir_web = decidir_punto

    def decidir_punto(self, chat, r, s, cod):
        try:
            web = [x for x in self.registros_hoy(cod) if x.get('origen') == 'web']
            if web and not s.get('aviso_web'):
                s['aviso_web'] = True
                u_ = web[-1]
                n = len(self.registros_hoy(cod))
                self.enviar(chat, f"ℹ️ Esta escuela ya tiene <b>{len(web)} registro(s) de hoy hecho(s) desde la página web</b> "
                                  f"(último: {nombre_propio(u_.get('reportante', ''))} a las {str(u_.get('fecha', ''))[11:16]}).\n"
                                  f"✅ <b>Puedes reportar igual</b>: el tuyo quedará como el <b>registro N.º {n + 1}</b> de la escuela y no borra el anterior.")
        except Exception:
            pass
        return self._decidir_web(chat, r, s, cod)


    # ---------------------------------------------------------- ⚡ TODO NORMAL: un solo toque cuando la escuela está bien
    RAPIDAS = (('llegada', 'si'), ('ingreso', 'si'), ('seguridad', 'si'), ('energia', 'si'), ('inundacion', 'no'))
    _abrir_rapido = abrir_seccion

    def abrir_seccion(self, chat, s, sec, cabecera=''):
        hechas = {k for k in (s.get('sec') or {}) if k != 'llegada' or not s.get('llegada_auto')}
        rapidas = [k for k, _ in self.RAPIDAS if self.aplica(s, k) and k not in (s.get('sec') or {})]
        if not hechas and sec in rapidas and len(rapidas) >= 3 and not s.get('rapido_visto'):
            s['rapido_visto'] = True
            self._tl.extra_fila = [{'text': '⚡ TODO NORMAL (se puede ingresar, hay Policía y Militares, hay luz, no hay inundación)', 'callback_data': 'h:normal'}]
        try:
            return self._abrir_rapido(chat, s, sec, cabecera)
        finally:
            self._tl.extra_fila = None

    _boton_rapido = boton

    def boton(self, q):
        if q.get('data') != 'h:normal':
            return self._boton_rapido(q)
        chat = q['message']['chat']['id']
        msg = q['message']['message_id']
        try:
            self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
        except Exception:
            pass
        s = self.sesiones.get(chat)
        r = self.registros().get(str(chat), {})
        if not s or r.get('estado') != 'aprobado':
            return self.editar(chat, msg, '⌛ Este reporte ya no está activo. Pulsa 📝 Nuevo reporte.')
        s['ultimo'] = time.time()
        hecho = []
        for sec, v in self.RAPIDAS:
            if not self.aplica(s, sec) or sec in (s.get('sec') or {}):
                continue
            if sec == 'seguridad':
                s['policia'], s['ffaa'], s['seguridad'] = 'si', 'si', 'si'
                s.setdefault('sec', {})['seguridad'] = 'si'
                self.poner_problema(s, 'seguridad', False)
            else:
                self.aplicar_seccion(s, sec, v)
            hecho.append(dict(self.SECCIONES)[sec])
        s['todo_normal'] = True
        self.log(f"TODO NORMAL {chat} ({s.get('codigo')}): {', '.join(hecho)}")
        self.editar(chat, msg, '⚡ <b>TODO NORMAL</b> ✅\n' + '\n'.join('✅ ' + h for h in hecho))
        return self.guardar_parte(chat, r, s, '⚡ Registrado como normal. Ahora solo falta el test de conexión.')

    # ---------------------------------------------------------- 🌧️ PREGUNTA DE LLUVIA AL PERSONAL (el servidor decide a quién y cuándo)
    obs_clima = None        # lo pone servidor.py: registra la respuesta y devuelve el texto para contestar

    def preguntar_lluvia(self, chat, cod, recinto, motivo, tipo='lluvia'):
        """La pregunta cambia según el peligro: inundación → ¿hay agua acumulada?; tormenta → ¿hay luz?"""
        filas = [[{'text': '☀️ No llueve', 'callback_data': f'll:{cod}:no'}, {'text': '🌦️ Llueve poco', 'callback_data': f'll:{cod}:poco'}],
                 [{'text': '🌧️ Llueve FUERTE', 'callback_data': f'll:{cod}:fuerte'}, {'text': '⛈️ Tormenta eléctrica', 'callback_data': f'll:{cod}:tormenta'}]]
        if tipo == 'inundacion':
            pre = '¿Cómo está <b>ahora</b> tu escuela? ¿Llueve? ¿Ya hay agua acumulada?'
            filas.append([{'text': '🌊 Ya hay AGUA ACUMULADA en la escuela', 'callback_data': f'll:{cod}:agua'}])
        elif tipo == 'electrico':
            pre = '¿Cómo está <b>ahora</b> tu escuela? ¿Sigue habiendo luz?'
            filas.append([{'text': '⚡ Se fue la LUZ', 'callback_data': f'll:{cod}:sinluz'}])
        else:
            pre = '¿Cómo está el clima <b>ahora</b> en tu escuela?'
        return self.enviar(chat, f"🌧️ <b>Pregunta rápida del monitoreo</b> · {cod} · {recinto}\n{motivo}\n\n{pre}", inline=filas)

    def preguntar_drenaje(self, chat, cod, recinto, n):
        return self.enviar(chat, f"🌊 <b>Seguimiento</b> · {cod} · {recinto}\nHace un rato reportaste lluvia fuerte o agua en la escuela. "
                                 f"¿Qué pasa con el agua <b>ahora</b>?{' (revisión ' + str(n) + ')' if n > 1 else ''}",
                           inline=[[{'text': '✅ Ya bajó / drena bien', 'callback_data': f'dr:{cod}:baja'}],
                                   [{'text': '⚠️ Sigue igual (charcos, no sube)', 'callback_data': f'dr:{cod}:igual'}],
                                   [{'text': '🌊 Está SUBIENDO / se está inundando', 'callback_data': f'dr:{cod}:sube'}]])

    _boton_lluvia = boton

    def boton(self, q):
        data = str(q.get('data', ''))
        if not (data.startswith('ll:') or data.startswith('dr:')):
            return self._boton_lluvia(q)
        chat = q['message']['chat']['id']
        msg = q['message']['message_id']
        try:
            self._llamar('answerCallbackQuery', {'callback_query_id': q['id'], 'text': '✅ Recibido, gracias'}, 10)
        except Exception:
            pass
        _, cod, val = (data.split(':') + ['', ''])[:3]
        r = self.registros().get(str(chat), {})
        if r.get('estado') != 'aprobado':
            return self.editar(chat, msg, '⛔ No estás registrado. Escribe /start.')
        ETQ = {'no': '☀️ No llueve', 'poco': '🌦️ Llueve poco', 'fuerte': '🌧️ Llueve FUERTE', 'tormenta': '⛈️ Tormenta eléctrica',
               'agua': '🌊 Ya hay agua acumulada', 'sinluz': '⚡ Se fue la luz', 'baja': '✅ El agua ya bajó', 'igual': '⚠️ Sigue igual', 'sube': '🌊 El agua está SUBIENDO'}
        try:
            texto = self.obs_clima(cod, chat, r, 'lluvia' if data.startswith('ll:') else 'drenaje', val) if self.obs_clima else 'Gracias.'
        except Exception as e:
            self.log(f'ERROR registrando observación de clima: {e!r}')
            texto = 'Gracias, quedó anotado.'
        self.log(f"CLIMA OBSERVADO {chat} ({cod}): {ETQ.get(val, val)}")
        return self.editar(chat, msg, f"🌧️ {cod} · tu respuesta: <b>{ETQ.get(val, val)}</b>\n\n{texto}")

    # ------------------------------------------------------------ ficha de cada escuela (cómo está conectado el equipo)
    guia_conexion = None            # lo pone servidor.py: guia_conexion(codigo) → texto

    _teclado_menu_ficha = teclado_menu

    def teclado_menu(self, chat=None):
        t = self._teclado_menu_ficha(chat)
        r = self.registros().get(str(chat), {}) if chat else {}
        roles_ = [(r.get('roles') or {}).get(c) for c in (r.get('recintos') or [])]
        if roles_ and all(x == 'contacto' for x in roles_) and not r.get('supervisor'):     # rector / conserje: recibe avisos y preguntas, no hace reportes
            return {'keyboard': [[{'text': '📝 Avisar algo de mi escuela'}]] + ([[{'text': '🔌 Cómo conectar en mi escuela'}]] if self.guia_conexion else [])
                                + [[{'text': 'ℹ️ Ayuda'}, {'text': '🚪 Salir'}]],
                    'resize_keyboard': True, 'is_persistent': True}
        if r.get('avisos') and not r.get('supervisor') and r.get('estado') == 'aprobado':     # administrador con avisos: también ve el informe general
            t = dict(t, keyboard=[t['keyboard'][0], [{'text': '📊 Estado general (todo Guayas)'}]] + t['keyboard'][1:])
        if self.guia_conexion and any(x in ('operador', 'asistente') for x in roles_):
            t = dict(t, keyboard=t['keyboard'][:-1] + [[{'text': '🔌 Cómo conectar en mi escuela'}]] + t['keyboard'][-1:])
        return t

    _procesar_ficha = procesar

    def procesar(self, u):
        m = u.get('message') or {}
        t = str(m.get('text') or '').strip().lower()
        chat_ = (m.get('chat') or {}).get('id')
        r_ = self.registros().get(str(chat_), {}) if chat_ else {}
        roles_ = [(r_.get('roles') or {}).get(c) for c in (r_.get('recintos') or [])]
        if r_.get('estado') == 'aprobado' and roles_ and all(x == 'contacto' for x in roles_) and not r_.get('supervisor') \
                and t in ('/reportar', '📝 nuevo reporte', 'reportar', 'nuevo reporte') and (not self.jornada_info or self.jornada_info()):
            return self.enviar(chat_, '🏫 Usted está registrado como <b>contacto de la escuela</b>: recibirá avisos y preguntas rápidas de seguridad '
                                      '(lluvia, agua, luz). Los reportes del recinto los hace el <b>operador</b> del CNE. ¡Gracias por su ayuda!', self.teclado_menu(chat_))
        if t in ('📊 estado general (todo guayas)', '/estado', '📊 estado de mi grupo', '/migrupo') and r_.get('estado') == 'aprobado' \
                and (r_.get('supervisor') or r_.get('avisos')) and self.informe_grupo and (not self.jornada_info or self.jornada_info()):
            return self.enviar_informe(chat_, r_ if r_.get('supervisor') else dict(r_, grupo_sup=''), 'res')
        s_n = self.sesiones.get(chat_) if chat_ else None
        if s_n and s_n.get('paso') == 'nota_esc' and r_.get('estado') == 'aprobado' and self.nota_escuela:
            fotos = m.get('photo') or []
            txt_n = str(m.get('text') or m.get('caption') or '').strip()
            if txt_n.lower() in ('/cancelar', 'cancelar'):
                self.sesiones.pop(chat_, None)
                return self.enviar(chat_, 'Listo, no se envió nada.', self.teclado_menu(chat_))
            if not txt_n and not fotos:
                return self.enviar(chat_, '✍️ Escriba lo que ve, o envíe una <b>foto</b> (puede ponerle un texto). /cancelar para salir.')
            self.sesiones.pop(chat_, None)
            return self.enviar(chat_, self.nota_escuela(s_n['cod'], chat_, r_, txt_n, fotos[-1]['file_id'] if fotos else ''), self.teclado_menu(chat_))
        if t == '📝 avisar algo de mi escuela' and r_.get('estado') == 'aprobado' and (not self.jornada_info or self.jornada_info()):
            cods_n = [c for c in (r_.get('recintos') or []) if (r_.get('roles') or {}).get(c) == 'contacto'] or (r_.get('recintos') or [])
            if cods_n:
                return self.abrir_nota(chat_, cods_n[0])
        if t in ('🔌 cómo conectar en mi escuela', '/conectar', 'como conectar', 'cómo conectar') and self.guia_conexion:
            chat = (m.get('chat') or {}).get('id')
            r = self.registros().get(str(chat), {})
            if r.get('estado') == 'aprobado' and (not self.jornada_info or self.jornada_info()):
                cods = [c for c in (r.get('recintos') or []) if (r.get('roles') or {}).get(c) in ('operador', 'asistente')] or (r.get('recintos') or [])
                for c in cods[:3]:
                    self.enviar(chat, self.guia_conexion(c), self.teclado_menu(chat))
                return
        return self._procesar_ficha(u)

    # ------------------------------------------------------------ informe del grupo (supervisor) / general (admin) por zonas
    informe_grupo = None            # lo pone servidor.py: informe_bot(grupos, seccion) → [mensajes]
    contingencia_cb = None          # lo pone servidor.py: respuesta_contingencia(tipo, cod, val, chat, registro)

    def botones_informe(self):
        return [[{'text': '🔴 Caídos', 'callback_data': 'eg:cai'}, {'text': '⏳ Falta test', 'callback_data': 'eg:test'}],
                [{'text': '⚠️ Test con problema', 'callback_data': 'eg:mal'}, {'text': '📵 Sin Telegram', 'callback_data': 'eg:tg'}],
                [{'text': '🌧️ Riesgos y contingencias', 'callback_data': 'eg:rie'}],
                [{'text': '🔄 Actualizar resumen', 'callback_data': 'eg:res'}]]

    def enviar_informe(self, chat, r, sec='res'):
        grupos_sup = [g for g in str(r.get('grupo_sup', '')).split(' / ') if g]
        try:
            partes = self.informe_grupo(grupos_sup or None, sec)
        except Exception as e:
            self.log(f'ERROR informe de grupo: {e!r}')
            return self.enviar(chat, '⚠️ No pude armar el informe ahora. Intenta de nuevo en un minuto.', self.teclado_menu(chat))
        for i, t in enumerate(partes):
            self.enviar(chat, t, inline=self.botones_informe() if i == len(partes) - 1 else None)

    _estado_de_grupo_viejo = estado_de_grupo

    def estado_de_grupo(self, chat, r):
        if not self.informe_grupo:
            return self._estado_de_grupo_viejo(chat, r)
        return self.enviar_informe(chat, r, 'res')

    _boton_inf = boton

    def boton(self, q):
        data = str(q.get('data', ''))
        if not data.startswith(('eg:', 'cg:', 'vf:')):
            return self._boton_inf(q)
        chat = q['message']['chat']['id']
        msg = q['message']['message_id']
        try:
            self._llamar('answerCallbackQuery', {'callback_query_id': q['id'], 'text': '⏳ Un momento…' if data.startswith(('eg:', 'cg:ver')) else '✅ Recibido'}, 10)
        except Exception:
            pass
        r = self.registros().get(str(chat), {})
        if r.get('estado') != 'aprobado':
            return self.editar(chat, msg, '⛔ No estás registrado. Escribe /start.')
        if data.startswith('eg:'):
            if not r.get('supervisor') and not r.get('avisos'):
                return self.enviar(chat, '⛔ Este informe es para supervisores.')
            return self.enviar_informe(chat, r, data[3:] or 'res')
        if not self.contingencia_cb:
            return
        p = data.split(':')
        if data.startswith('cg:'):
            if not r.get('supervisor') and not r.get('avisos'):
                return self.enviar(chat, '⛔ Solo el supervisor o el administrador decide la contingencia.')
            tipo, val, cod = 'cg', p[1], p[2] if len(p) > 2 else ''
            if val == 'rep' and cod:          # el supervisor está en la escuela y quiere reportarla él mismo
                self.iniciar_reporte(chat, r)
                s_ = self.sesiones.get(chat)
                if s_ and s_.get('paso') == 'codigo':
                    return self.paso_codigo(chat, r, s_, cod)
                return
        else:
            tipo, cod, val = 'vf', p[1], p[2] if len(p) > 2 else ''
            if val == 'rep':
                return self.abrir_nota(chat, cod)
        try:
            editar, aparte = self.contingencia_cb(tipo, cod, val, chat, r)
        except Exception as e:
            self.log(f'ERROR contingencia {data}: {e!r}')
            return self.enviar(chat, '⚠️ No se pudo registrar, intenta de nuevo.')
        if editar:
            self.editar(chat, msg, editar)
        if aparte:
            self.enviar(chat, aparte, inline=None)

    nota_escuela = None             # lo pone servidor.py: nota_escuela(cod, chat, registro, texto, foto_id) → texto de respuesta

    def abrir_nota(self, chat, cod):
        self.sesiones[chat] = {'paso': 'nota_esc', 'cod': cod, 't': time.time()}
        return self.enviar(chat, f"📝 <b>Reporte desde la escuela · {cod}</b>\nEscriba <b>lo que está pasando</b> (agua, lluvia, luz, acceso, seguridad…) "
                                 "o envíe una <b>foto</b>. Le llega de inmediato al supervisor del grupo.\n\n/cancelar para salir.")

    def enviar_foto_id(self, chat, file_id, texto):
        try:
            return self._llamar('sendPhoto', {'chat_id': chat, 'photo': file_id, 'caption': texto[:1000], 'parse_mode': 'HTML'}, 30)
        except Exception as e:
            self.log(f'ERROR reenviando foto a {chat}: {e!r}')
            return self.enviar(chat, texto + '\n📷 (envió una foto, no se pudo reenviar)')

    # ------------------------------------------------------------ 🧰 MODO PRUEBAS = CAPACITACIÓN EN EL CPE
    # En el modo «Pruebas (ensayo)» NO se valida que el operador esté en SU escuela: la capacitación se hace en el CPE.
    # Solo se aceptan reportes enviados DENTRO del CPE (coordenadas y radio de Configuración); fuera del CPE no deja.
    def en_capacitacion(self):
        try:
            j = self.jornada_info() if self.jornada_info else None
        except Exception:
            j = None
        if not (j and j.get('modo') == 'ensayo'):
            return False
        try:                                       # 🗳️ ensayo ORIGINAL (de ley): todo igual que el día de elecciones (sin CPE, fotos reales)
            return str(self.cfg().get('pruebas_lugar') or 'cpe') != 'original'
        except Exception:
            return True

    def _cpe(self):
        return parse_coord(self.cfg().get('cpe_coordenadas', '')), int(self.cfg().get('cpe_radio') or 300)

    def pruebas_casa(self):
        try:
            return self.en_capacitacion() and str(self.cfg().get('pruebas_lugar') or 'cpe') == 'casa'
        except Exception:
            return False

    def lugar_pruebas(self, r, lat, lon, acc=0, cods=None):
        """🧰 MODO PRUEBAS: vale estar en el CPE (Delegación del Guayas) O en su propio recinto (cada uno con su radio normal).
        Devuelve (ok, lugar 'cpe'/'recinto', distancia_m, codigo, texto_error)."""
        cc, radio = self._cpe()
        holgura = min(float(acc or 0), 50)
        if self.pruebas_casa():                # 🏠 MODO CASA: prueba desde donde esté; solo se GUARDA dónde estaba (no se valida)
            dmin, cmin = None, ''
            for cod in (cods if cods is not None else (r.get('recintos') or [])):
                c = parse_coord((self.buscar(cod) or {}).get('coordenadas', ''))
                if c:
                    d_ = round(distancia_m(c[0], c[1], lat, lon))
                    if dmin is None or d_ < dmin:
                        dmin, cmin = d_, cod
            self.log(f"PRUEBAS (modo casa simulado): en su casa a {dmin if dmin is not None else '?'} m de su recinto {cmin} · {lat:.5f},{lon:.5f} → cuenta como EN EL RECINTO")
            return True, 'casa', (0 if dmin is not None else None), cmin, ''
        mejor = None
        if cc:
            d = round(distancia_m(cc[0], cc[1], lat, lon))
            if d - holgura <= radio:
                return True, 'cpe', d, '', ''
            mejor = (d, 'el CPE', radio)
        for cod in (cods if cods is not None else (r.get('recintos') or [])):
            rec = self.buscar(cod) or {}
            c = parse_coord(rec.get('coordenadas', ''))
            if not c:
                continue
            lim = self.radio_persona(r, cod) or self.limite_m({'codigo': cod})
            d = round(dist_ref(c, parse_coord(rec.get('coordenadas_orig', '')), lat, lon)[0])      # 📍 contingencia: vale el lugar nuevo o la escuela original
            if d - holgura <= lim:
                return True, 'recinto', d, cod, ''
            if mejor is None or d < mejor[0]:
                mejor = (d, f'su recinto {cod}', lim)
        if mejor is None:
            return True, '', None, '', ''
        d, nom, lim = mejor
        txt = f'{d/1000:.1f} km' if d >= 1000 else f'{d} m'
        return False, '', d, '', f'está a <b>{txt}</b> de {nom}. En pruebas debe estar en el <b>CPE</b> o en <b>su recinto</b> ({lim} m o menos).'

    _validar_ubicacion_escuela = validar_ubicacion

    def validar_ubicacion(self, chat, r, s, m):
        if not self.en_capacitacion():
            return self._validar_ubicacion_escuela(chat, r, s, m)
        loc = m.get('location')
        cc, radio = self._cpe()
        if not loc:
            self.enviar(chat, '📍 La ubicación es <b>obligatoria</b>. Pulsa <b>📍 Enviar mi ubicación</b>.', self.teclado_ubicacion())
            return False
        if m.get('forward_origin') or m.get('forward_date') or m.get('venue'):
            self.enviar(chat, self.rechazo('la ubicación es <b>reenviada o elegida en el mapa</b>.', 'pulsa <b>📍 Enviar mi ubicación</b> para mandar la actual.'), self.teclado_ubicacion())
            return False
        prec = loc.get('horizontal_accuracy')
        if prec and prec > max(radio, 300):
            self.enviar(chat, self.rechazo(f'el GPS tiene <b>poca precisión</b> (±{int(prec)} m).', 'sal a un lugar abierto, espera unos segundos y envíala otra vez.'), self.teclado_ubicacion())
            return False
        cods = [s['codigo']] if s.get('codigo') else None
        ok, lugar, d, cod_ok, err = self.lugar_pruebas(r, loc['latitude'], loc['longitude'], prec, cods)
        if not ok:
            self.log(f"PRUEBAS: ubicación rechazada {chat}: {re.sub('<[^>]+>', '', err)}")
            self.enviar(chat, "🧰 <b>MODO PRUEBAS</b>\n⛔ Usted " + err + "\n\n"
                              "📍 Vale estar en el <b>CPE</b> (Delegación Provincial Electoral del Guayas) <b>o</b> en <b>su recinto</b>.\n"
                              "Cuando esté en uno de los dos, pulse otra vez <b>📍 Enviar mi ubicación</b>, o /cancelar.", self.teclado_ubicacion())
            return False
        s.update(lat=loc['latitude'], lon=loc['longitude'], precision_m=prec, capacitacion=True, lugar_pruebas=lugar,
                 distancia_m=(d if lugar in ('recinto', 'casa') else None), cpe_dist=(d if lugar == 'cpe' else None),
                 ubic_ts=time.time(), sin_coordenadas=False)
        if cod_ok:
            s['cod_pruebas'] = cod_ok
        return True

    _paso_ubicacion2_escuela = paso_ubicacion2

    def paso_ubicacion2(self, chat, r, s, m):
        if not self.en_capacitacion():
            return self._paso_ubicacion2_escuela(chat, r, s, m)
        if not self.validar_ubicacion(chat, r, s, m):
            return None
        self.enviar(chat, f"✅ Ubicación válida: está <b>en el CPE</b> ({s.get('cpe_dist')} m).\n"
                          "🧰 <i>Modo capacitación: este reporte es de práctica y no cuenta para la jornada real.</i>", self.teclado_menu(chat))
        if s.pop('fin_pendiente', False):
            return self.finalizar(chat, r, s)
        return self.menu_reporte(chat, s)

    _paso_ubicacion_escuela = paso_ubicacion

    def paso_ubicacion(self, chat, s, m):
        if not self.en_capacitacion():
            return self._paso_ubicacion_escuela(chat, s, m)
        r = self.registros().get(str(chat), {})
        if not self.validar_ubicacion(chat, r, s, m):
            return None
        return self.siguiente(chat, s)

    _paso_ubic_sup_escuela = paso_ubic_sup

    def paso_ubic_sup(self, chat, r, s, m):
        if self.en_capacitacion() and s.get('lugar_sup') != 'escuela':
            s['lugar_sup'] = 'cpe'           # en pruebas el supervisor reporta desde el CPE o desde la escuela
        return self._paso_ubic_sup_escuela(chat, r, s, m)

    _paso_ubic_auto_escuela = paso_ubic_auto

    def paso_ubic_auto(self, chat, r, s, m):
        """Capacitación: en vez de buscar la escuela por GPS, se exige estar en el CPE y se usa la escuela asignada."""
        if not self.en_capacitacion():
            return self._paso_ubic_auto_escuela(chat, r, s, m)
        tmp = {}
        if not self.validar_ubicacion(chat, r, tmp, m):
            return None
        cods = [c for c in (r.get('recintos') or []) if self.buscar(c)]
        if not cods:
            return self.enviar(chat, '⚠️ No tienes unidades educativas asignadas en la lista. Contáctate con tu supervisor.', self.teclado_menu(chat))
        cod = tmp.get('cod_pruebas') if tmp.get('cod_pruebas') in cods else cods[0]
        s['capacitacion'] = True
        s['ubic_ok'] = {'codigo': cod, 'lat': tmp['lat'], 'lon': tmp['lon'], 'precision_m': tmp.get('precision_m'), 'distancia_m': tmp.get('distancia_m'), 'cpe_dist': tmp.get('cpe_dist')}
        en = 'el CPE' if tmp.get('lugar_pruebas') == 'cpe' else ('modo CASA (se guardó desde dónde prueba)' if tmp.get('lugar_pruebas') == 'casa' else f'su recinto {cod}')
        dd = tmp.get('cpe_dist') if tmp.get('lugar_pruebas') == 'cpe' else tmp.get('distancia_m')
        self.log(f"PRUEBAS {chat}: en {en} ({dd} m), practica con {cod}")
        self.enviar(chat, f"✅ <b>Está en {en}</b>" + (f' ({dd} m)' if dd is not None else '') + " · 🧰 <b>modo pruebas</b>\n"
                          f"Practica el reporte de su escuela <b>{cod}</b>. <i>Es de práctica: no cuenta para la jornada real.</i>")
        return self.elegir_recinto(chat, r, s, cod, self.buscar(cod), None)

    _pedir_tipo_cap = pedir_tipo

    def pedir_tipo(self, chat, s):
        u = s.get('ubic_ok')
        if s.get('capacitacion') and u and u.get('codigo') == s.get('codigo') and not s.get('remoto'):
            s.setdefault('problemas', []); s.setdefault('fotos', [])
            s.update(lat=u['lat'], lon=u['lon'], precision_m=u['precision_m'], distancia_m=None, ubic_ts=time.time(), sin_coordenadas=False)
            cab = s.pop('cabecera', '')
            self.enviar(chat, (cab + '\n\n' if cab else '') + f"✅ <b>Estás en el CPE</b> ({u.get('cpe_dist')} m) · 🧰 <b>modo capacitación</b>\n"
                              f"Practicas el reporte de tu escuela <b>{s.get('codigo')}</b>. <i>No cuenta para la jornada real.</i>", self.teclado_menu(chat))
            return self.menu_reporte(chat, s)
        return self._pedir_tipo_cap(chat, s)

    _iniciar_reporte_cap = iniciar_reporte

    def iniciar_reporte(self, chat, r):
        if not self.en_capacitacion() or r.get('supervisor') or not r.get('recintos'):
            return self._iniciar_reporte_cap(chat, r)
        self.sesiones[chat] = {'paso': 'ubic_auto', 'novedades': [], 'remoto': False, 'inicio': time.time(), 'problemas': [], 'fotos': [], 'capacitacion': True}
        _, radio = self._cpe()
        return self.enviar(chat, '📝 <b>Nuevo reporte</b> · 🧰 <b>MODO PRUEBAS / CAPACITACIÓN</b>\n\n'
                                 f'Vale estar en el <b>CPE</b> (Delegación, {radio} m o menos) <b>o</b> en <b>su recinto</b>.\n'
                                 'Es para practicar.\n\n📍 Envíe su <b>ubicación actual</b> con el botón de abajo.',
                         self.teclado_ubicacion())

    _menu_reporte_cap = menu_reporte

    def menu_reporte(self, chat, s, aviso=''):
        s.setdefault('sec', {})
        if s.get('capacitacion') and 'llegada' not in s['sec']:      # en el CPE: la «llegada» se da por hecha (es práctica)
            self.aplicar_seccion(s, 'llegada', 'si')
            s['llegada_auto'] = True
            aviso = (aviso + '\n' if aviso else '') + f"✅ 1️⃣ Llegada al punto: <b>Sí</b> (estás en el CPE · capacitación)"
        return self._menu_reporte_cap(chat, s, aviso)

    _procesar_start = procesar

    def procesar(self, u):
        """«/start inv» (el enlace de invitación t.me/Guayas_bot?start=inv) se trata igual que /start."""
        m = u.get('message') or {}
        if str(m.get('text') or '').startswith('/start '):
            m['text'] = '/start'
        return self._procesar_start(u)

    # ------------------------------------------------------------ 🔳 QR del bot para que el supervisor invite en campo
    _teclado_menu_qr = teclado_menu

    def teclado_menu(self, chat=None):
        t = self._teclado_menu_qr(chat)
        r = self.registros().get(str(chat), {}) if chat else {}
        if r.get('estado') == 'aprobado' and (r.get('supervisor') or r.get('avisos')) and isinstance(t, dict) and t.get('keyboard'):
            t = dict(t, keyboard=t['keyboard'][:-1] + [[{'text': '🔳 QR para invitar al bot'}]] + t['keyboard'][-1:])
        return t

    def enviar_qr(self, chat):
        import urllib.parse as _up
        usuario = (self.estado.get('usuario_bot') or 'Guayas_bot').lstrip('@')
        link = f'https://t.me/{usuario}?start=inv'
        cap = ("🔳 <b>QR del bot de Monitoreo CNE 2027</b>\n\nMuéstralo en la pantalla a tu operador, asistente o al rector de la escuela:\n"
               "1️⃣ Que lo escanee con la cámara del celular\n2️⃣ Se abre Telegram → pulsa <b>Iniciar</b>\n3️⃣ Pulsa <b>📱 Compartir mi número</b>\n\n"
               f"Si no puede escanear, que abra este enlace:\n👉 {link}\n\n<i>Debe usar el MISMO celular que está registrado en el distributivo.</i>")
        try:
            return self._llamar('sendPhoto', {'chat_id': chat, 'caption': cap, 'parse_mode': 'HTML',
                                              'photo': 'https://api.qrserver.com/v1/create-qr-code/?size=700x700&margin=20&data=' + _up.quote(link)}, 40)
        except Exception as e:
            self.log(f'QR no se pudo enviar como imagen: {e!r}')
            return self.enviar(chat, cap)

    _procesar_qr = procesar

    def procesar(self, u):
        m = u.get('message') or {}
        if str(m.get('text') or '').strip().lower() in ('🔳 qr para invitar al bot', '/qr'):
            chat = (m.get('chat') or {}).get('id')
            r = self.registros().get(str(chat), {})
            if r.get('estado') == 'aprobado' and (r.get('supervisor') or r.get('avisos')):
                return self.enviar_qr(chat)
        return self._procesar_qr(u)


    # ====================================================================== 🛰️ CENTRO DE REPORTES (panel tipo app)
    panel_datos = None              # lo pone servidor.py

    PANEL_TXT = {'🏠 panel': 'home', '/panel': 'home', '🚨 incidencias': 'inc', '🔗 enlaces': 'enl', '📷 evidencias': 'evi',
                 '📊 reportes': 'rep', '⚙️ configuración': 'cfg', '⚙️ configuracion': 'cfg'}

    def _corto(self, t, n=34):
        t = str(t or '')
        return t if len(t) <= n else t[:n].rsplit(' ', 1)[0] + '…'

    def _barra(self, a, b, n=10):
        k = round(n * a / b) if b else 0
        return '🟩' * k + '⬜' * (n - k)

    def panel_botones(self, d=None):
        return [[{'text': '🚨 Incidencias ›', 'callback_data': 'pn:inc'}, {'text': '🔗 Enlaces ›', 'callback_data': 'pn:enl'}],
                [{'text': '📷 Evidencias ›', 'callback_data': 'pn:evi'}, {'text': '📊 Reportes ›', 'callback_data': 'pn:rep'}],
                [{'text': '📤  ENVIAR REPORTE', 'callback_data': 'pn:env'}],
                [{'text': '⚙️ Configuración', 'callback_data': 'pn:cfg'}, {'text': '🔄 Actualizar', 'callback_data': 'pn:home'}]]

    def panel_texto(self, chat, r, sec='home'):
        d = self.panel_datos(dict(r, _chat=chat))
        cab = ("🏛️ <b>CNE</b> │ Consejo Nacional Electoral\n━━━━━━━━━━━━━━━━━━\n"
               f"📡 <b>CENTRO DE REPORTES</b>\n<i>Panel de monitoreo y gestión</i>\n{d['modo']} · 🏫 {d['alcance']}\n")
        volver = [[{'text': '⬅️ Volver al panel', 'callback_data': 'pn:home'}, {'text': '📤 Enviar reporte', 'callback_data': 'pn:env'}]]
        tot_p = d['resueltos'] + d['pendientes']
        if sec == 'home':
            t = (cab + "━━━━━━━━━━━━━━━━━━\n📈 <b>Resumen rápido</b>\n\n"
                 f"✅ Resueltos ........ <b>{d['resueltos']}</b>\n"
                 f"⏳ Pendientes ....... <b>{d['pendientes']}</b>\n"
                 f"📝 Registrados ...... <b>{d['registrados']}</b>\n\n"
                 f"{self._barra(d['resueltos'], tot_p)} {round(100 * d['resueltos'] / tot_p) if tot_p else 0} %\n"
                 f"<i>✅ puntos con test de conexión OK · ⏳ por hacer o con problema · 📝 reportes enviados</i>\n\n"
                 f"🔗 Enlaces: 🟢 {d['activos']} activos · 🔴 {d['caidos']} caídos · 🚨 Incidencias: {len(d['incidencias'])}\n"
                 + ("🧰 <i>Modo pruebas: vale reportar desde el CPE o desde su recinto.</i>\n" if d['cpe'] else '')
                 + f"━━━━━━━━━━━━━━━━━━\n🕒 {d['hora']}")
            return t, self.panel_botones(d)
        if sec == 'inc':
            l = d['incidencias']
            t = cab + f"\n🚨 <b>INCIDENCIAS</b> ({len(l)})\n<i>Novedades reportadas en la jornada</i>\n\n" + (
                '\n'.join(f"• <b>{x['codigo']}</b> {self._corto(x['recinto'])} — {x['txt']}" for x in l[:40]) or '✅ No hay incidencias abiertas.')
            return t[:4000], [[{'text': '➕ Registrar novedad', 'callback_data': 'pn:env'}]] + volver[:1]
        if sec == 'enl':
            l = sorted(d['enlaces'], key=lambda e: (e['estado'] == 'ACTIVO', e['codigo']))
            ico = {'ACTIVO': '🟢', 'FALLO': '🔴'}
            t = cab + f"\n🔗 <b>ENLACES</b> · 🟢 {d['activos']} · 🔴 {d['caidos']}\n<i>Estado de la conexión de internet</i>\n\n" + '\n'.join(
                f"{ico.get(e['estado'], '⚪')} <b>{e['codigo']}</b> {self._corto(e['recinto'])}" + (f" · {e['ping']}" if e['estado'] == 'ACTIVO' and e['ping'] else '')
                + (f" · caído desde {e['desde'][11:16] or e['desde']}" if e['estado'] == 'FALLO' and e['desde'] else '') for e in l[:45])
            if len(l) > 45:
                t += f"\n…y {len(l) - 45} más (ver 📊 Reportes)"
            extra = [[{'text': '🔌 Cómo conectar en mi escuela', 'callback_data': 'pn:con'}]] if not d['supervisor'] else [[{'text': '🔴 Ver caídos con teléfonos', 'callback_data': 'eg:cai'}]]
            return t[:4000], extra + volver[:1]
        if sec == 'evi':
            l = d['evidencias']
            t = cab + f"\n📷 <b>EVIDENCIAS</b> · {sum(f['n'] for f in l)} foto(s) en {len(l)} reporte(s)\n<i>Fotos enviadas en la jornada</i>\n\n" + (
                '\n'.join(f"📷 {f['fecha'][11:16]} · <b>{f['codigo']}</b> · {f['n']} foto(s) · {f['quien']}" for f in l[:25]) or 'Todavía no hay fotos.\nEnvía una con 📤 Enviar reporte.')
            return t[:4000], volver
        if sec == 'rep':
            mis = d['mis']
            t = (cab + "\n📊 <b>REPORTES</b>\n<i>Resumen y estadísticas</i>\n\n"
                 f"🧪 Puntos: ✅ {d['resueltos']} con test OK · ⏳ {d['pendientes'] - d['con_problema']} por hacer · ⚠️ {d['con_problema']} con problema\n"
                 f"📝 Reportes enviados: {d['registrados']}\n")
            if d['pendientes_l'] and not d['supervisor']:
                t += '\n<b>Falta:</b>\n' + '\n'.join(f"⏳ {c} · punto {x['punto']}" + (f" ({x['resultado']})" if x['estado'] == 'mal' else '') for c, x in d['pendientes_l'][:10])
            if mis:
                t += '\n\n<b>Tus últimos reportes:</b>\n' + '\n'.join(f"#{x['id']} · {x['fecha'][11:16]} · {x['codigo']} · {CORTO_ESTADO.get(x.get('conexion'), '')}" for x in mis)
            bt = ([[{'text': '📊 Informe de mi grupo', 'callback_data': 'eg:res'}, {'text': '⏳ Falta test', 'callback_data': 'eg:test'}]] if d['supervisor'] else [])
            return t[:4000], bt + volver
        if sec == 'cfg':
            roles = ', '.join(sorted({v for v in (r.get('roles') or {}).values()})) or ('supervisor' if r.get('supervisor') else '')
            t = (cab + "\n⚙️ <b>CONFIGURACIÓN</b>\n\n"
                 f"👤 {r.get('nombre', '')}\n📞 {r.get('telefono', '')}\n🎖️ {roles}\n"
                 + (f"🏫 {', '.join((r.get('recintos') or [])[:6])}\n" if r.get('recintos') else '')
                 + (f"👥 {r.get('grupo_sup')}\n" if r.get('grupo_sup') else ''))
            return t, [[{'text': 'ℹ️ Ayuda', 'callback_data': 'pn:ayu'}, {'text': '🚪 Salir del bot', 'callback_data': 'pn:sal'}]] + volver[:1]
        return self.panel_texto(chat, r, 'home')

    def panel(self, chat, r, sec='home', editar_msg=None):
        if not self.panel_datos:
            return self.enviar(chat, 'Menú 👇', self.teclado_menu(chat))
        try:
            t, bt = self.panel_texto(chat, r, sec)
        except Exception as e:
            self.log(f'ERROR panel {sec}: {e!r}')
            return self.enviar(chat, '⚠️ No pude cargar el panel. Intenta de nuevo.', self.teclado_menu(chat))
        if editar_msg:
            try:
                return self._llamar('editMessageText', {'chat_id': chat, 'message_id': editar_msg, 'text': t, 'parse_mode': 'HTML',
                                                        'reply_markup': {'inline_keyboard': bt}}, 20)
            except Exception:
                pass
        return self.enviar(chat, t, inline=bt)

    def _panel_permitido(self, r):
        roles_ = [(r.get('roles') or {}).get(c) for c in (r.get('recintos') or [])]
        if roles_ and all(x == 'contacto' for x in roles_) and not r.get('supervisor'):
            return False                          # el rector / conserje tiene su menú propio
        return r.get('estado') == 'aprobado' and not self.autoridad_de(r)

    _procesar_panel = procesar

    def procesar(self, u):
        if 'callback_query' in u and str(u['callback_query'].get('data', '')).startswith('pn:'):
            q = u['callback_query']
            chat, msg, sec = q['message']['chat']['id'], q['message']['message_id'], q['data'][3:]
            try:
                self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
            except Exception:
                pass
            r = self.registros().get(str(chat), {})
            if not self._panel_permitido(r) or (self.jornada_info and not self.jornada_info()):
                return self.enviar(chat, self.MSG_NORMAL)
            if sec == 'env':
                return self.iniciar_reporte(chat, r)
            if sec == 'con' and self.guia_conexion:
                for c in (r.get('recintos') or [])[:3]:
                    self.enviar(chat, self.guia_conexion(c), self.teclado_menu(chat))
                return
            if sec == 'ayu':
                return self._procesar_panel({'message': {**q['message'], 'text': 'ℹ️ Ayuda', 'from': q.get('from', {})}})
            if sec == 'sal':
                return self._procesar_panel({'message': {**q['message'], 'text': '🚪 Salir', 'from': q.get('from', {})}})
            return self.panel(chat, r, sec, editar_msg=msg)
        m = u.get('message') or {}
        t = str(m.get('text') or '').strip().lower()
        chat = (m.get('chat') or {}).get('id')
        if t and chat:
            r = self.registros().get(str(chat), {})
            ok_ = self._panel_permitido(r) and (not self.jornada_info or self.jornada_info())
            if ok_ and t == '📤 enviar reporte':
                m['text'] = '📝 Nuevo reporte'
            elif ok_ and (t in self.PANEL_TXT or t in ('/start', '/menu', 'menu', 'menú')) and not self.sesiones.get(chat):
                return self.panel(chat, r, self.PANEL_TXT.get(t, 'home'))
            elif ok_ and t in self.PANEL_TXT:
                return self.panel(chat, r, self.PANEL_TXT[t])
        return self._procesar_panel(u)

    # ------------------------------------------------------------ 🎫 /ticket CÓDIGO NÚMERO (admin registra el ticket OTRS desde el celular)
    ticket_otrs = None              # lo pone servidor.py

    _procesar_tk = procesar

    def procesar(self, u):
        m = u.get('message') or {}
        t = str(m.get('text') or '').strip()
        if t.lower().startswith('/ticket') and self.ticket_otrs:
            chat = (m.get('chat') or {}).get('id')
            r = self.registros().get(str(chat), {})
            if r.get('estado') == 'aprobado' and (r.get('avisos') or r.get('supervisor')):
                p = t.split()
                if len(p) == 2 and getattr(self, 'ticket_otrs_texto', None):
                    return self.enviar(chat, self.ticket_otrs_texto(p[1]))
                if len(p) < 3:
                    return self.enviar(chat, '✍️ Escribe: <code>/ticket CÓDIGO NÚMERO</code>\nEjemplo: <code>/ticket 6142 255348</code>\nPara ver el texto: <code>/ticket 6142</code>')
                try:
                    x = self.ticket_otrs(p[1], 'registrar', p[2], r.get('nombre', ''))
                    return self.enviar(chat, f"✅ Ticket <b>N.º {p[2]}</b> registrado para <b>{p[1]}</b>.\nEstado: 🎫 creado. "
                                             "Si el enlace sube queda 🔍 en revisión; si vuelve a caer te aviso como ⚡ intermitente.")
                except Exception as e:
                    return self.enviar(chat, f'⚠️ {e}')
        return self._procesar_tk(u)

    # ====================================================================== 🛠️ DAÑO DE FIBRA / EQUIPO → TICKET
    # Supervisor / admin: botón propio, el ticket se genera sin pedirlo (grupal solo sus escuelas, general y admin todas).
    # Operador / asistente: lo menciona en su reporte normal → va al supervisor para que autorice (✅ / ❌).
    danio_reporte = None            # lo pone servidor.py: danio_reportado(cod, tipo, detalle, registro, chat, fuente)
    danio_de_reporte = None         # lo pone servidor.py: mira un reporte guardado
    danio_cb = None                 # lo pone servidor.py: autorizar_danio(cod, 'si'|'no', chat, registro)
    danio_puede = None              # lo pone servidor.py: _puede_autorizar(chat, registro, cod)
    BOTON_DANIO = '🛠️ Daño fibra / equipo (ticket)'
    BOTON_PEND = '📥 Por autorizar'
    danio_pendientes = None         # lo pone servidor.py: pendientes_autorizar(chat, registro)

    _agregar_danio = agregar_reporte

    def agregar_reporte(self, rep, dia=True):
        rid = self._agregar_danio(rep, dia)
        try:
            if self.danio_de_reporte and not rep.get('ensayo') and rep.get('codigo') and rep.get('chat_id'):
                chat = rep['chat_id']
                r = self.registros().get(str(chat), {})
                res = self.danio_de_reporte(rep, r)
                if res and res.get('mensaje'):
                    threading.Timer(3, lambda: self.enviar(chat, '🛠️ ' + res['mensaje'])).start()
        except Exception as e:
            self.log(f'ERROR daño→ticket del reporte #{rep.get("id")}: {e!r}')
        return rid

    _teclado_menu_danio = teclado_menu

    def teclado_menu(self, chat=None):
        t = self._teclado_menu_danio(chat)
        r = self.registros().get(str(chat), {}) if chat else {}
        if r.get('estado') == 'aprobado' and (r.get('supervisor') or r.get('avisos')) and isinstance(t, dict) and t.get('keyboard'):
            t = dict(t, keyboard=t['keyboard'][:-1] + [[{'text': self.BOTON_DANIO}, {'text': self.BOTON_PEND}]] + t['keyboard'][-1:])
        return t

    def _botones_menu(self, chat):
        try:
            return {b.get('text', '').strip().lower() for fila in (self.teclado_menu(chat) or {}).get('keyboard', []) for b in fila}
        except Exception:
            return set()

    _procesar_danio = procesar

    def procesar(self, u):
        if not hasattr(self, '_tk'):
            self._tk = {}
        if 'callback_query' in u and str(u['callback_query'].get('data', '')).startswith(('tk:', 'tkt:', 'tkd:')):
            q = u['callback_query']
            chat, msg = q['message']['chat']['id'], q['message']['message_id']
            try:
                self._llamar('answerCallbackQuery', {'callback_query_id': q['id'], 'text': '⏳ Un momento…'}, 10)
            except Exception:
                pass
            r = self.registros().get(str(chat), {})
            if r.get('estado') != 'aprobado':
                return
            p = q['data'].split(':')
            if p[0] == 'tk' and self.danio_cb and len(p) == 3:
                txt = self.danio_cb(p[2], p[1], chat, r)
                if p[1] == 've':            # 🔎 comprobar: mensaje aparte, con los botones para decidir
                    return self.enviar(chat, txt, inline=[[{'text': '✅ Sí, crear ticket', 'callback_data': f'tk:si:{p[2]}'}, {'text': '❌ No hace falta', 'callback_data': f'tk:no:{p[2]}'}],
                                                          [{'text': '⏸️ Resolver después', 'callback_data': f'tk:lu:{p[2]}'}]])
                return self.editar(chat, msg, txt)
            if p[0] == 'tkt' and len(p) == 3:
                if p[1] == 'x':
                    self._tk.pop(chat, None)
                    return self.editar(chat, msg, 'Cancelado.')
                self._tk[chat] = {'paso': 'det', 'cod': p[2], 'tipo': p[1], 't': time.time()}
                return self.editar(chat, msg, f"✍️ <b>{p[2]}</b> · {({'fibra': '🧵 Daño de fibra', 'equipo': '🖥️ Daño de equipo', 'enlace': '📡 Enlace caído', 'otro': '❓ Otro', 'luz': '💡 Sin luz', 'lluvia': '🌧️ Lluvia', 'inundacion': '🌊 Inundación (equipo seco)', 'mojado': '💧 Equipo mojado', 'sinip': '🌐 Sin IP / configuración', 'apagado': '⚫ Equipo apagado'}).get(p[1], '')}\n\n"
                                              "Escribe en una línea qué pasó (ej.: <i>cortaron la fibra en el poste de la esquina</i>), o pulsa «Sin detalle».",
                                   [[{'text': '➡️ Sin detalle', 'callback_data': 'tkd:-'}]])
            if p[0] == 'tkd':
                s = self._tk.get(chat)
                if s and s.get('paso') == 'det':
                    self.editar(chat, msg, '⏳ Generando…')
                    return self._danio_fin(chat, r, s, '')
            return
        m = u.get('message') or {}
        t = str(m.get('text') or '').strip()
        chat = (m.get('chat') or {}).get('id')
        if chat and t:
            r = self.registros().get(str(chat), {})
            jefe = r.get('estado') == 'aprobado' and (r.get('supervisor') or r.get('avisos'))
            if jefe and t.lower() in (self.BOTON_PEND.lower(), '/pendientes') and self.danio_pendientes:
                self._tk.pop(chat, None)
                l = self.danio_pendientes(chat, r)
                if not l:
                    return self.enviar(chat, '📥 <b>Por autorizar</b>\n\n✅ No hay pedidos de ticket esperando tu decisión.', self.teclado_menu(chat))
                self.enviar(chat, f"📥 <b>POR AUTORIZAR · {len(l)}</b>\nPedidos de ticket de operadores / asistentes. Comprueba (🔎) y decide uno por uno:")
                ic = {'fibra': '🧵', 'equipo': '🖥️', 'enlace': '📡'}
                for x in l[:15]:
                    self.enviar(chat, f"{ic.get(x['tipo'], '❓')} <b>{x['codigo']}</b> · {x['recinto']}\n{x['cargo']} {x['por']} · hace {x['espera']}"
                                      + (f"\n<i>«{x['detalle'][:150]}»</i>" if x['detalle'] else '') + f"\n📡 Enlace: <b>{x['enlace'] or '—'}</b>"
                                      + (f"\n⏸️ Dejado para después por {x['pospuesto']}" if x['pospuesto'] else ''),
                                inline=[[{'text': '✅ Crear', 'callback_data': f"tk:si:{x['codigo']}"}, {'text': '❌ No', 'callback_data': f"tk:no:{x['codigo']}"},
                                         {'text': '⏸️ Después', 'callback_data': f"tk:lu:{x['codigo']}"}, {'text': '🔎', 'callback_data': f"tk:ve:{x['codigo']}"}]])
                if len(l) > 15:
                    self.enviar(chat, f"…y {len(l) - 15} más. Resuelve estos y vuelve a pulsar {self.BOTON_PEND}.")
                return
            if jefe and t.lower() in (self.BOTON_DANIO.lower(), '/danio', '/daño'):
                self.sesiones.pop(chat, None)
                self._tk[chat] = {'paso': 'cod', 't': time.time()}
                return self.enviar(chat, "🛠️ <b>Daño de fibra o de equipo</b>\n\nEscribe el <b>código</b> de la escuela (ej.: <code>6142</code>).\n"
                                         + ("<i>Solo escuelas de tu grupo.</i>" if r.get('grupo_sup') else "<i>Puedes reportar cualquier escuela.</i>")
                                         + "\n\nEl ticket se genera solo; no tienes que pedirlo.")
            s = self._tk.get(chat)
            if s and (time.time() - s.get('t', 0) > 15 * 60 or t.startswith('/') or t.lower() in self._botones_menu(chat)):
                self._tk.pop(chat, None)
                s = None
            if s and s['paso'] == 'cod':
                cod = re.sub(r'\D', '', t)
                if not cod:
                    return self.enviar(chat, '✍️ Escribe solo el número del código (ej.: 6142).')
                if self.danio_puede and not self.danio_puede(chat, r, cod):
                    self._tk.pop(chat, None)
                    return self.enviar(chat, f'⛔ La escuela {cod} no es de tu grupo (o el código no existe).', self.teclado_menu(chat))
                s.update(paso='tipo', cod=cod, t=time.time())
                return self.enviar(chat, f"🏫 <b>{cod}</b> · ¿Qué se dañó?", inline=[
                    [{'text': '🧵 Fibra', 'callback_data': f'tkt:fibra:{cod}'}, {'text': '🖥️ Equipo', 'callback_data': f'tkt:equipo:{cod}'}],
                    [{'text': '📡 Enlace caído', 'callback_data': f'tkt:enlace:{cod}'}, {'text': '❓ Otro', 'callback_data': f'tkt:otro:{cod}'}],
                    [{'text': '💧 Equipo MOJADO (inundación)', 'callback_data': f'tkt:mojado:{cod}'}, {'text': '🌐 Sin IP / configuración', 'callback_data': f'tkt:sinip:{cod}'}],
                    [{'text': '💡 Sin luz (no se crea ticket)', 'callback_data': f'tkt:luz:{cod}'}, {'text': '🌧️ Lluvia (no ticket)', 'callback_data': f'tkt:lluvia:{cod}'}],
                    [{'text': '🌊 Inundación, equipo SECO (no ticket)', 'callback_data': f'tkt:inundacion:{cod}'}, {'text': '⚫ Equipo APAGADO (no ticket)', 'callback_data': f'tkt:apagado:{cod}'}],
                    [{'text': '✖️ Cancelar', 'callback_data': f'tkt:x:{cod}'}]])
            if s and s['paso'] == 'det':
                return self._danio_fin(chat, r, s, t)
        return self._procesar_danio(u)

    def _danio_fin(self, chat, r, s, detalle):
        self._tk.pop(chat, None)
        if not self.danio_reporte:
            return self.enviar(chat, '⚠️ Función no disponible.', self.teclado_menu(chat))
        try:
            res = self.danio_reporte(s['cod'], s['tipo'], detalle, r, chat, 'telegram')
            return self.enviar(chat, res['mensaje'], self.teclado_menu(chat))
        except Exception as e:
            return self.enviar(chat, f'⚠️ {e}', self.teclado_menu(chat))

    # ====================================================================== 👵 OPERADOR FÁCIL
    # Para operadores y asistentes (gente de 50 a 75 años): un botón grande con lo que toca hacer ahora, una pregunta a la vez.
    #  0) 🚗 SALGO PARA MI RECINTO → comparte su ubicación en tiempo real → se guarda el recorrido (segundo plano)
    #  1) 📍 LLEGUÉ → ubicación (≤ 300 m) → foto → ¿escuela ABIERTA? (si no: aviso urgente a supervisores y fin)
    #     → ¿fácil acceso? → ¿inundación? → ¿corte de luz en el sector? → 🪖 foto con los militares recibiendo el equipo
    #     → ¿equipos prendidos o apagados? → ¿la institución tiene luz? → 📷 foto del punto → ✅ punto operativo (reporte a supervisores)
    #  2) 📶 PRUEBA DE CONEXIÓN 1, 2, 3 → ubicación (debe estar en el punto) → ¿qué salió en la pantalla? → foto → (si falla) ¿cómo está el equipo?
    #     Se mide contra la hora que le dijeron (Configuración) o contra la hora en que el supervisor la PIDIÓ (📢 Pedir prueba).
    # Los supervisores y administradores siguen con su menú de siempre (+ 📢 Pedir prueba de conexión).
    OP_SALGO = '▶️ INICIAR MI DÍA'
    OP_SALGO_REC = '🚗 YA SALGO A MI RECINTO'
    OP_DONDE = '📍 ¿POR DÓNDE VOY? (tocar aquí)'
    OP_YALLEGUE = '🏁 YA LLEGUÉ'
    OP_UBIC_INICIO = '📍 TOCAR AQUÍ PARA SALIR'
    OP_LLEGUE = '📍 LLEGUÉ A MI RECINTO'
    OP_REABRIO = '🔄 YA ABRIERON LA ESCUELA'
    OP_PRUEBA = '📶 PRUEBA DE CONEXIÓN {n}'
    OP_REPETIR = '🔁 REPETIR LA PRUEBA {n}'
    OP_LISTO = '✅ YA HICE TODO POR HOY'
    OP_LLAMAR = '📞 Mi supervisor'
    OP_AYUDA = '❓ Ayuda'
    OP_MENU = '🏠 Ver cómo voy'
    OP_UBIC = '📍 ENVIAR MI UBICACIÓN'
    OP_NOLLEGO = '⛔ No puedo llegar al recinto'
    OP_VOLVER = '↩️ Volver'
    OP_YAESTOY = '📍 YA ESTOY EN MI RECINTO'
    BOTON_PEDIR = '📢 Pedir prueba de conexión'
    BOTON_PROBAR = '🧪 Probar como operador'
    OP_SALIR_PRUEBA = '🚪 Salir de la prueba'
    OP_CAMINO = '⚠️ AVISAR PROBLEMA EN EL CAMINO'
    OP_CAMINO_TIPOS = [('inundacion', '🌊 Inundación'), ('acceso', '🚧 Difícil acceso'), ('paso', '⛔ No se puede pasar / ingresar'),
                       ('luz', '💡 Corte de luz en la zona'), ('otro', '📝 Otro problema')]
    OP_PROBLEMAS = [('inseguridad', '🚓 Inseguridad o peligro'), ('lluvia', '🌊 Lluvia o inundación'), ('camino', '🚧 Camino cerrado / sin transporte'),
                    ('otro', '📝 Otro problema')]
    OP_PANTALLA = [('ok', '✅ «Test de conexión realizado con éxito»'), ('ya', '⚠️ «Su usuario ya realizó el test de conexión»'),
                   ('rechazo', '⛔ «Error: el servidor rechazó la solicitud»'), ('sin', '❌ No hay internet / no abre'), ('lento', '〰️ Muy lento o se corta')]
    OP_EQUIPO = [('noenciende', '🔌 El equipo NO prende'), ('rojo', '🔴 Prende pero sin internet'), ('sinip', '🌐 Prende pero NO tiene IP (sin IP asignada)'),
                 ('sinluz', '💡 No hay luz en la escuela'), ('nosabe', '❓ No sé')]
    # preguntas de la llegada, en orden: (clave, pregunta, [(valor, botón)])
    OP_CHECK = [('abierta', '🏫 ¿La escuela está <b>ABIERTA</b>?', [('si', '✅ SÍ, está abierta'), ('no', '🔒 NO, está cerrada')]),
                ('acceso', '🚪 ¿Hay <b>fácil acceso</b> para entrar?', [('si', '✅ SÍ, fácil acceso'), ('no', '⛔ NO, es difícil entrar')]),
                ('inundacion', '🌊 ¿Hay <b>inundación</b>?', [('no', '✅ NO hay inundación'), ('si', '🌊 SÍ hay inundación')]),
                ('corte', '💡 Mire afuera (postes, casas, tiendas): ¿el <b>BARRIO tiene luz</b>?', [('no', '💡 SÍ, el barrio tiene luz'), ('si', '🕯️ NO, el barrio está sin luz')])]

    def es_op_facil(self, r):
        if r.get('demo_op') and r.get('estado') == 'aprobado':
            return True
        roles = set((r.get('roles') or {}).values())
        return (r.get('estado') == 'aprobado' and not r.get('supervisor') and not r.get('avisos') and bool(r.get('recintos'))
                and bool(roles & {'operador', 'asistente'}))

    def es_jefe(self, r):
        return r.get('estado') == 'aprobado' and bool(r.get('supervisor') or r.get('avisos'))

    # ---------------------------------------------------------------- 🖼️ guías con dibujos y barra de avance
    def _op_guia(self, chat, nombre, pie='', forzar=False):
        """Manda la tarjeta con dibujos (programa/guias/guia_*.png) una vez al día por persona (o siempre si se pide la ayuda)."""
        ruta = Path(__file__).parent / 'guias' / f'guia_{nombre}.png'
        if not ruta.exists():
            return
        f = self.d_rep / 'op_guias.json'
        with self.lock:
            d = self.leer_json(f, {})
            if d.get('dia') != time.strftime('%Y-%m-%d'):
                d = {'dia': time.strftime('%Y-%m-%d'), 'v': {}}
            vistos = d['v'].setdefault(str(chat), [])
            if nombre in vistos and not forzar:
                return
            if nombre not in vistos:
                vistos.append(nombre)
            self.guardar_json(f, d)
        try:
            self.enviar_foto(chat, ruta, pie or '👆 Mire el dibujo: ahí están los pasos.')
        except Exception as e:
            self.log(f'ERROR mandando guía {nombre} a {chat}: {e!r}')

    @staticmethod
    def _op_barra(i, n):
        return f"{'🟩' * i}{'⬜' * (n - i)}  <b>Paso {i} de {n}</b>"

    def _op_tarjeta(self, chat, nombre, caption, inline=None, teclado=None, corto=''):
        """Pregunta como DIBUJO (programa/guias/paso_*.png) con los botones de respuesta debajo de la foto.
        La 1.ª vez se sube la imagen; después se reusa el file_id de Telegram (rápido, no gasta datos)."""
        ruta = Path(__file__).parent / 'guias' / f'paso_{nombre}.png'
        mk = {'inline_keyboard': inline} if inline else teclado
        texto_largo = caption
        if ruta.exists():
            caption = corto or ''              # 🖼️ con dibujo: casi sin texto (el dibujo ya lo dice todo)
            f = self.d_rep / 'guias_ids.json'
            ids = self.leer_json(f, {})
            clave = f'{nombre}:{int(ruta.stat().st_mtime)}:{self.token_en_uso[:10]}'
            try:
                if ids.get(clave):
                    self._llamar('sendPhoto', {'chat_id': chat, 'photo': ids[clave], 'caption': caption[:1000], 'parse_mode': 'HTML',
                                               **({'reply_markup': mk} if mk else {})}, 30)
                    return True
                limite = secrets.token_hex(8)
                partes = [f'--{limite}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{chat}\r\n'.encode(),
                          f'--{limite}\r\nContent-Disposition: form-data; name="caption"\r\n\r\n{caption[:1000]}\r\n'.encode('utf-8'),
                          f'--{limite}\r\nContent-Disposition: form-data; name="parse_mode"\r\n\r\nHTML\r\n'.encode()]
                if mk:
                    partes.append(f'--{limite}\r\nContent-Disposition: form-data; name="reply_markup"\r\n\r\n{json.dumps(mk, ensure_ascii=False)}\r\n'.encode('utf-8'))
                partes += [f'--{limite}\r\nContent-Disposition: form-data; name="photo"; filename="{nombre}.png"\r\nContent-Type: image/png\r\n\r\n'.encode(),
                           ruta.read_bytes(), f'\r\n--{limite}--\r\n'.encode()]
                req = urllib.request.Request(self._tg(f'bot{self.token_en_uso}/sendPhoto'), data=b''.join(partes),
                                             headers={'Content-Type': f'multipart/form-data; boundary={limite}'})
                res = json.loads(self._abrir(req, 60).read() or b"{}")
                fid = (((res.get('result') or {}).get('photo') or [{}])[-1]).get('file_id') if isinstance(res.get('result'), dict) else None
                if fid:
                    with self.lock:
                        ids = self.leer_json(f, {})
                        ids[clave] = fid
                        self.guardar_json(f, ids)
                return True
            except Exception as e:
                self.log(f'ERROR tarjeta {nombre} a {chat}: {e!r} (se manda como texto)')
        if inline:
            self.enviar(chat, texto_largo, inline=inline)
        else:
            self.enviar(chat, texto_largo, teclado)
        return False

    def horas_pruebas(self):
        t = str(self.cfg().get('horas_pruebas') or '08:00, 12:00, 16:00')
        h = [x.zfill(5) for x in re.findall(r'\b(\d{1,2}:\d{2})\b', t)][:3]
        return (h + ['08:00', '12:00', '16:00'][len(h):])[:3]

    def _op_cods(self, r):
        if r.get('demo_op'):
            return [r['demo_op']]
        return [c for c in (r.get('recintos') or []) if (r.get('roles') or {}).get(c) in ('operador', 'asistente')]

    # ---------------------------------------------------------------- órdenes del supervisor (📢 pedir prueba)
    def _f_ordenes(self):
        return self.d_rep / 'pruebas_ordenes.json'

    def ordenes_hoy(self):
        """Las pruebas que se activaron EN ESTE MODO (desde que el administrador lo inició). No hay horas fijas:
        la prueba empieza cuando el administrador / supervisor la activa."""
        lc = getattr(self, 'leer_cache', None)          # ⚡ se consulta cientos de veces por envío: no releer si no cambió
        d = lc(self._f_ordenes(), {}) if lc else self.leer_json(self._f_ordenes(), {})
        e_ = self._ensayo_id() if hasattr(self, '_ensayo_id') else ''
        l = [dict(o) for o in (d.get('l', []) if isinstance(d, dict) and d.get('dia') == time.strftime('%Y-%m-%d') else []) if (o.get('ens') or '') == e_]   # 🫧 las órdenes de un ensayo solo valen dentro de él
        try:
            ini = str((self.jornada_info() or {}).get('inicio', '')) if self.jornada_info else ''
        except Exception:
            ini = ''
        if ini[:10] == time.strftime('%Y-%m-%d'):
            l = [o for o in l if str(o.get('hora', '')) >= ini[11:16]]      # lo pedido ANTES de iniciar este modo ya no cuenta
        return l

    def _orden_para(self, n, grupo):
        """La última orden de la prueba n que alcanza a ese grupo (o a todos)."""
        l = [o for o in self.ordenes_hoy() if o.get('n') == n and (not o.get('grupos') or grupo in o['grupos'])]
        return l[-1] if l else None

    def _op_programada(self, n, grupo):
        """Hora contra la que se mide la prueba n: la orden del supervisor (si la hubo) o la hora de Configuración."""
        o = self._orden_para(n, grupo)
        if o:
            return o['hora'], o
        hs = self.horas_pruebas()
        return (hs[n - 1] if n <= 3 else ''), None

    def _op_atraso(self, n, grupo):
        h, o = self._op_programada(n, grupo)
        if not h:
            return '', None, o
        prog = time.mktime(time.strptime(time.strftime('%Y-%m-%d ') + h, '%Y-%m-%d %H:%M'))
        return h, round((time.time() - prog) / 60), o

    @staticmethod
    def _op_atraso_txt(m):
        if m is None:
            return ''
        if m < -15:
            return f'{-m} min antes'
        if m <= 15:
            return 'a tiempo'
        return f'{m // 60} h {m % 60} min tarde' if m >= 60 else f'{m} min tarde'

    # ---------------------------------------------------------------- 🚗 recorrido (ubicación en tiempo real)
    def _f_rec(self, dia=None):
        d = self.d_rep / 'recorridos'
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{dia or time.strftime('%Y-%m-%d')}.json"

    def recorrido(self, chat, dia=None):
        return self.leer_json(self._f_rec(dia), {}).get(str(chat))

    def _rec_guardar(self, chat, cambios=None, punto=None):
        with self.lock:
            f = self._f_rec()
            d = self.leer_json(f, {})
            x = d.setdefault(str(chat), {'puntos': []})
            if cambios:
                x.update(cambios)
            if punto:
                p = x['puntos']
                if not p or punto[0] - p[-1][0] >= 25 or distancia_m(p[-1][1], p[-1][2], punto[1], punto[2]) >= 40:
                    p.append(punto)
                    if len(p) >= 2:
                        x['km'] = round(x.get('km', 0) + distancia_m(p[-2][1], p[-2][2], punto[1], punto[2]) / 1000, 2)
            self.guardar_json(f, d)
            return dict(x)

    # ---------------------------------------------------------------- 🚗 el viaje: el bot va preguntando por dónde va
    def _op_destino_coord(self, chat, r, rc=None, pos=None):
        rc = rc if rc is not None else (self.recorrido(chat) or {})
        if rc.get('destino') == 'cpe' or (self.en_capacitacion() and rc.get('destino') != 'recinto'):
            c, radio = self._cpe()
            return c, radio, 'el CPE'
        cods = self._op_cods(r)
        cod = rc.get('codigo') or (cods[0] if cods else '')
        rec = self.buscar(cod) or {}
        c = parse_coord(rec.get('coordenadas', ''))
        if pos and c and rec.get('coordenadas_orig'):                      # 🛟 contingencia: vale llegar al lugar nuevo o a la escuela original
            c = dist_ref(c, parse_coord(rec.get('coordenadas_orig')), pos[0], pos[1])[2] or c
        return c, (self.radio_persona(r, cod) or self.limite_m({'codigo': cod})), (rec.get('localidad') or rec.get('recinto') or 'su recinto')

    @staticmethod
    def _km(d):
        return f'{d / 1000:.1f} km'.replace('.', ',') if d >= 1000 else f'{int(d)} m'

    def _teclado_viaje(self):
        return {'keyboard': [[{'text': self.OP_DONDE, 'request_location': True}], [{'text': self.OP_CAMINO}],
                             [{'text': self.OP_YALLEGUE, 'request_location': True}], [{'text': self.OP_MENU}, {'text': self.OP_LLAMAR}]],
                'resize_keyboard': True, 'is_persistent': True}

    def op_salgo(self, chat, r):
        """▶️ INICIAR MI DÍA → ¿a dónde va? (un toque)."""
        cods = self._op_cods(r)
        nom = ((self.buscar(cods[0]) or {}).get('localidad', '') if cods else '')
        return self._op_tarjeta(chat, 'destino', '▶️ <b>¡Buenos días!</b>\n\n¿A dónde va <b>ahora</b>?',
                                [[{'text': f'🏫 A MI RECINTO ({nom})' if nom else '🏫 A MI RECINTO', 'callback_data': 'op:dst:recinto'}],
                                 [{'text': '🏢 AL CPE (Delegación)', 'callback_data': 'op:dst:cpe'}]])

    def _op_destino(self, chat, r, dest):
        cods = self._op_cods(r)
        rc = self.recorrido(chat) or {}
        self._rec_guardar(chat, {'inicio': rc.get('inicio') or time.strftime('%Y-%m-%d %H:%M:%S'), 'codigo': cods[0] if cods else '',
                                 'nombre': r.get('nombre', ''), 'destino': dest, 'fin': '', 'cerca': '', 'esperando_inicio': True,
                                 'salio_' + dest: time.strftime('%Y-%m-%d %H:%M:%S'), 'preguntas': 0, 'ult_pregunta': time.time()})
        self.log(f"VIAJE {chat} ({r.get('nombre', '')}) hacia {dest}")
        return self._op_tarjeta(chat, 'salir', f"{'🏢' if dest == 'cpe' else '🏫'} <b>Va {'al CPE' if dest == 'cpe' else 'a su recinto'}.</b>\n\n"
                                 "👇 Toque el <b>botón azul de abajo</b> para decir <b>dónde está</b> ahora.",
                                teclado={'keyboard': [[{'text': self.OP_UBIC_INICIO, 'request_location': True}], [{'text': self.OP_MENU}]],
                                         'resize_keyboard': True, 'is_persistent': True})

    def _op_viaje_punto(self, chat, r, m, vivo=False):
        """Cada ubicación del viaje (un toque o en tiempo real): cuánto falta; cerca → pregunta cómo está el camino; llegó → empieza la llegada."""
        loc = m['location']
        rc = self.recorrido(chat) or {}
        x = self._rec_guardar(chat, {'ult_punto_ts': time.time(), 'esperando_inicio': False, **({'vivo': True} if vivo else {})},
                              [int(time.time()), loc['latitude'], loc['longitude']])
        c, radio, nombre = self._op_destino_coord(chat, r, x, (loc['latitude'], loc['longitude']))
        if not c:
            if not vivo:
                self.enviar(chat, '👍 Recibido. Cuando llegue, toque <b>🏁 YA LLEGUÉ</b>.', self._teclado_viaje())
            return None
        d = distancia_m(c[0], c[1], loc['latitude'], loc['longitude'])
        self._rec_guardar(chat, {'falta_m': d})
        if d <= radio:                                    # 🎉 llegó
            if x.get('destino') == 'cpe' and not self.en_capacitacion():
                self._rec_guardar(chat, {'llego_cpe': time.strftime('%Y-%m-%d %H:%M:%S'), 'destino': ''})
                return self.enviar(chat, '🏢 <b>¡Llegó al CPE!</b>\n\nCuando salga hacia su recinto, toque <b>🚗 YA SALGO A MI RECINTO</b>.',
                                   self._op_teclado(chat, r))
            if vivo and x.get('aviso_llego'):
                return None
            self._rec_guardar(chat, {'aviso_llego': time.strftime('%H:%M')})
            self.enviar(chat, f'🎉 <b>¡Llegó a {nombre}!</b>', {'remove_keyboard': True})
            return self.op_llegada(chat, r, ubic=m)
        if d <= float(self.cfg().get('viaje_cerca_km') or 2) * 1000 and not x.get('cerca') and x.get('destino') != 'cpe':
            self._rec_guardar(chat, {'cerca': time.strftime('%H:%M')})
            return self._op_tarjeta(chat, 'cerca', f'🚗 <b>Ya está cerca</b>: le faltan <b>{self._km(d)}</b>.\n\n¿Cómo está el camino?', corto=f'🚗 Le faltan {self._km(d)}', inline=
                                    [[{'text': '✅ TODO BIEN, YA LLEGO', 'callback_data': 'op:cer:ok'}],
                                     [{'text': '🌊 ESTÁ INUNDADO', 'callback_data': 'op:cer:inundacion'}],
                                     [{'text': '🚧 DIFÍCIL ACCESO', 'callback_data': 'op:cer:acceso'}],
                                     [{'text': '⛔ NO PUEDO LLEGAR', 'callback_data': 'op:cer:nopuedo'}]])
        if vivo:
            return None
        primero = len(x.get('puntos', [])) <= 1
        return self.enviar(chat, (f"🚗 <b>¡Buen viaje!</b> Le faltan <b>{self._km(d)}</b>.\n📍 Cuando el bot le pregunte, toque el <b>botón azul</b>." if primero else
                                  f"👍 Le faltan <b>{self._km(d)}</b>."), self._teclado_viaje())

    def _op_cerca(self, chat, r, que, k):
        """Respuestas de «ya está cerca, ¿cómo está el camino?» y «¿puede llegar igual?»."""
        tr = self.recorrido(chat) or {}
        pt = (tr.get('puntos') or [[0, None, None]])[-1]
        cods = self._op_cods(r)
        cod = tr.get('codigo') or (cods[0] if cods else '')
        if que == 'cer' and k == 'ok':
            return self.enviar(chat, '👍 <b>Siga con cuidado.</b> Cuando llegue, toque <b>🏁 YA LLEGUÉ</b>.', self._teclado_viaje())
        if que == 'cer' and k in ('inundacion', 'acceso'):
            s = self._op_nueva(chat, r, 'camino', cod, camino_tipo=k, lat=pt[1], lon=pt[2])
            try:
                rid, rep = self._op_guardar(chat, r, s)
                self._op_avisar(chat, r, s, rid, rep)
            except Exception as e:
                self.log(f'ERROR aviso de camino {chat}: {e!r}')
            self.sesiones.pop(chat, None)
            self._rec_guardar(chat, {'problema_cerca': k})
            return self._op_tarjeta(chat, 'igual', '📨 Ya se avisó a su supervisor.\n\n¿Puede <b>llegar igual</b>?',
                                    [[{'text': '✅ SÍ, SIGO', 'callback_data': 'op:igual:si'}], [{'text': '⛔ NO PUEDO LLEGAR', 'callback_data': 'op:igual:no'}]])
        if que == 'igual' and k == 'si':
            return self.enviar(chat, '👍 <b>Cuídese.</b> Cuando llegue, toque <b>🏁 YA LLEGUÉ</b>.', self._teclado_viaje())
        # no puede llegar
        motivo = {'inundacion': 'lluvia', 'acceso': 'camino'}.get(tr.get('problema_cerca'))
        s = self._op_nueva(chat, r, 'llegada', cod, check={}, llegada='no', no_llego=True, lat=pt[1], lon=pt[2])
        if motivo:
            s['llegada_problemas'] = [motivo]
            return self._op_terminar(chat, r, s)
        s['paso'] = 'op_prob_tipo'
        return self._op_tarjeta(chat, 'nollego', '⛔ ¿Por qué <b>no puede llegar</b>?', self._op_inline(self.OP_PROBLEMAS, 'pt'))

    def _op_viaje_activo(self, est):
        tr = est['traslado']
        return bool(tr.get('inicio') and tr.get('destino') and not tr.get('fin') and not est['llegada'])

    # ---------------------------------------------------------------- lo hecho hoy
    def _desde_jornada(self):
        """Desde cuándo cuenta lo del operador: HOY, y si hoy se inició un modo (prueba / simulacro / elecciones), desde ese momento
        (igual que el avance de la Directora y la web: al cambiar de modo todo empieza desde cero)."""
        hoy = time.strftime('%Y-%m-%d')
        try:
            ini = str((self.jornada_info() or {}).get('inicio', '')) if self.jornada_info else ''
        except Exception:
            ini = ''
        return ini if ini[:10] == hoy else hoy

    def _op_hoy(self, chat, r, cod=None):
        hoy = time.strftime('%Y-%m-%d')
        desde = self._desde_jornada()
        cods = [cod] if cod else self._op_cods(r)
        base = self.__dict__.setdefault('_demo_reps', {}).get(str(chat), []) if r.get('demo_op') else self.reportes()
        reps = [x for x in base if x.get('codigo') in cods and str(x.get('fecha', '')).startswith(hoy) and str(x.get('fecha', '')) >= desde
                and x.get('estado_reporte', 'completo') == 'completo' and x.get('origen') == 'bot_facil']
        ced_, tel_ = re.sub(r'\D', '', str(r.get('cedula') or '')), re.sub(r'\D', '', str(r.get('telefono') or ''))[-9:]

        def mio(x):                          # 🧍 el avance es de la PERSONA (chat, cédula o teléfono): «salir» y volver a entrar —aunque sea con otro chat— no lo pierde
            if str(x.get('chat_id')) == str(chat):
                return True
            if r.get('demo_op'):
                return False
            return bool((ced_ and re.sub(r'\D', '', str(x.get('cedula') or '')) == ced_) or (len(tel_) >= 9 and re.sub(r'\D', '', str(x.get('telefono') or ''))[-9:] == tel_))
        lleg = [x for x in reps if x.get('tipo') == 'llegada' and mio(x)]
        cod_ = cod or (lleg[-1]['codigo'] if lleg else (cods[0] if cods else ''))
        punto = None
        try:
            if cod_:
                pts = self.puntos_escuela(cod_)
                punto = self.mi_punto(r, cod_, pts)
                if punto is None:            # sin punto fijado: el de su pareja en el distributivo (operador N + asistente N)
                    ids = set(r.get('personas') or [])
                    punto = next((k for k, x in enumerate(pts, 1) if ids & set(x['ids'])), None)
        except Exception:
            pass
        eq, neq = self.equipo_persona(r, cod_) if cod_ and not r.get('demo_op') else (1, 1)
        try:
            enc_ = cod_ and not r.get('demo_op') and any((self.personal._eq_indice()['de'].get(i_) or ('',))[0] == str(cod_) for i_ in (r.get('personas') or []))
        except Exception:
            enc_ = False
        if neq > 1 or enc_:
            punto = eq                       # 👥 su «punto» ES su equipo (operador i + asistente i), nunca el de otro
        pr = [x for x in reps if x.get('tipo') == 'prueba' and x.get('codigo') == cod_
              and ((punto and x.get('punto') == punto) or mio(x))]
        por_n, det = {}, {}
        agr = {}
        for x in pr:
            agr.setdefault(x.get('prueba_n'), []).append(x)
        for n_, l_ in agr.items():             # 👥 por EQUIPO cuenta UNA: la primera que salió bien (operador o asistente); la pareja no la pisa
            rs_ = resolver_prueba(l_)
            por_n[n_], det[n_] = rs_['ganador'], rs_
        grupo = (self.buscar(cod_) or {}).get('grupo', '') if cod_ else ''
        extra = sorted({o['n'] for o in self.ordenes_hoy() if o.get('n', 0) > 3 and (not o.get('grupos') or grupo in o['grupos'])})
        return {'codigo': cod_, 'grupo': grupo, 'punto': punto, 'llegada': lleg[-1] if lleg else None, 'pruebas': por_n,
                'extra': extra, 'traslado': self.recorrido(chat) or {}, 'equipo': eq, 'equipos': neq, 'pruebas_det': det}

    def _op_llego(self, est):
        lg = est['llegada']
        return bool(lg and lg.get('llegada') == 'si' and lg.get('escuela_abierta') != 'no')

    def _op_siguiente(self, est):
        """('salgo'|'llegada'|'reabrio'|'prueba'|'repetir'|'listo', n)"""
        lg = est['llegada']
        tr = est['traslado']
        if not lg:
            if self._op_viaje_activo(est):
                return 'viaje', None
            if tr.get('llego_cpe') and not tr.get('destino'):
                return 'salgo_rec', None
            return ('llegada', None) if tr.get('inicio') else ('salgo', None)
        if lg.get('llegada') == 'no':
            return 'llegada', None
        if lg.get('escuela_abierta') == 'no':
            return 'reabrio', None
        for n in [1, 2, 3] + est['extra']:
            x = est['pruebas'].get(n)
            if not x:
                ult = est['pruebas'].get(n - 1) if n > 1 else None
                if ult and ult.get('test_msg') in ('sin', 'lento'):
                    return 'repetir', n - 1
                return 'prueba', n
        ult_n = max([3] + est['extra'])
        if est['pruebas'].get(ult_n, {}).get('test_msg') in ('sin', 'lento'):
            return 'repetir', ult_n
        return 'listo', None

    def _op_teclado(self, chat, r=None, est=None):
        r = r or self.registros().get(str(chat), {})
        est = est or self._op_hoy(chat, r)
        que, n = self._op_siguiente(est)
        if que == 'viaje':
            k = self._teclado_viaje()
            if r.get('demo_op'):
                k['keyboard'].append([{'text': self.OP_SALIR_PRUEBA}])
            return k
        if que in ('salgo', 'salgo_rec', 'viaje'):        # 🚫 sin «Iniciar mi día»: solo «ya estoy en mi recinto»
            que = 'llegada'
        b1 = {'salgo': self.OP_SALGO, 'salgo_rec': self.OP_SALGO_REC, 'llegada': self.OP_YAESTOY, 'reabrio': self.OP_REABRIO,
              'prueba': self.OP_PRUEBA.format(n=n), 'repetir': self.OP_REPETIR.format(n=n), 'listo': self.OP_LISTO, 'espera': self.OP_MENU}[que]
        boton = {'text': b1, **({'request_location': True} if que in ('llegada', 'reabrio') else {})}
        filas = [[boton]]
        if que == 'salgo':
            filas.append([{'text': self.OP_YAESTOY, 'request_location': True}])
        if que == 'repetir' and (n + 1) in [1, 2, 3] + est['extra'] and (n + 1) not in est['pruebas']:
            filas.append([{'text': self.OP_PRUEBA.format(n=n + 1)}])
        filas.append([{'text': self.OP_MENU}])
        filas.append([{'text': self.OP_LLAMAR}, {'text': self.OP_AYUDA}])
        if r.get('demo_op'):
            filas.append([{'text': self.OP_SALIR_PRUEBA}])
        return {'keyboard': filas, 'resize_keyboard': True, 'is_persistent': True}

    _teclado_menu_facil = teclado_menu

    def teclado_menu(self, chat=None):
        r = self.registros().get(str(chat), {}) if chat else {}
        if chat and self.es_op_facil(r):
            try:
                return self._op_teclado(chat, r)
            except Exception as e:
                self.log(f'ERROR teclado operador fácil {chat}: {e!r}')
        t = self._teclado_menu_facil(chat)
        if chat and self.es_jefe(r) and isinstance(t, dict) and t.get('keyboard') and not self.autoridad_de(r):
            fila = ([{'text': self.BOTON_PEDIR}, {'text': self.BTN_QUIEN_VOLVIO}] if self.puede_pedir(r) else []) + [{'text': self.BOTON_PROBAR}]
            filas_ = [fila]
            info_, de_g_ = self._ps_info(r)
            if info_ is not None:
                filas_.append([{'text': self.BTN_MI_GRUPO if de_g_ else self.BTN_POR_SUP}])
            arriba_ = [[{'text': self.BTN_RECORDAR}]] if info_ is not None and not self._en_normal() else []   # 📣 a la vista, arriba de todo
            t = dict(t, keyboard=arriba_ + t['keyboard'][:-1] + filas_ + t['keyboard'][-1:])
        return t

    _teclado_ubic_facil = teclado_ubicacion

    def teclado_ubicacion(self):
        if getattr(self._tl, 'op', False):
            filas = [[{'text': self.OP_UBIC, 'request_location': True}]]
            if getattr(self._tl, 'op_llegada', False):
                filas.append([{'text': self.OP_NOLLEGO}])
            filas.append([{'text': self.OP_VOLVER}])
            return {'keyboard': filas, 'resize_keyboard': True, 'one_time_keyboard': True}
        return self._teclado_ubic_facil()

    def _op_saludo(self):
        h = int(time.strftime('%H'))
        return 'Buenos días' if h < 12 else 'Buenas tardes' if h < 19 else 'Buenas noches'

    def _op_estado_txt(self, chat, r, est):
        """Corto: la escuela, una línea con cómo va el día y qué botón tocar."""
        rec = (self.buscar(est['codigo']) or {}) if est['codigo'] else {}
        tr = est['traslado']
        lg = est['llegada']
        l = ['🧪 <b>MODO PRUEBA</b> (no se guarda nada)'] if r.get('demo_op') else []
        l.append(f"🏫 <b>{est['codigo']} · {(rec.get('localidad') or rec.get('recinto', ''))}</b>")
        if rec.get('contingencia') and rec.get('coordenadas_orig') and not r.get('demo_op'):
            l.append(f"📍 Su recinto tiene contingencia en <b>{__import__('html').escape(rec['contingencia'][:60])}</b>. Puede marcar llegada allí o en su escuela.")
        ll = '📍⬜' if not lg else '📍⛔' if lg.get('llegada') == 'no' else '📍🔒' if lg.get('escuela_abierta') == 'no' else f"📍✅ {lg['fecha'][11:16]}"
        partes = [ll]
        for n in [1, 2, 3] + est['extra']:
            x = est['pruebas'].get(n)
            partes.append(f"📶{n} " + (('✅' if x.get('test_msg') in ('ok', 'ya') else '❌') if x else '⬜'))
        l.append('   '.join(partes))
        que, n = self._op_siguiente(est)
        h = self._op_programada(n, est['grupo'])[0] if n else ''
        l.append({'salgo': '👇 Al llegar toque <b>📍 YA ESTOY EN MI RECINTO</b>',
                  'viaje': '🚗 En camino' + (f" · faltan <b>{self._km(tr['falta_m'])}</b>" if tr.get('falta_m') else '') + '\n👇 Toque el <b>botón azul</b>',
                  'salgo_rec': '🏢 En el CPE\n👇 Toque <b>🚗 YA SALGO A MI RECINTO</b>',
                  'llegada': '👇 Toque <b>📍 YA ESTOY EN MI RECINTO</b>',
                  'reabrio': '👇 Cuando abran, toque <b>🔄 YA ABRIERON LA ESCUELA</b>',
                  'prueba': f"⏰ Prueba {n} a las <b>{h}</b>" if h else f"👇 Toque <b>📶 PRUEBA {n}</b>",
                  'repetir': f"👇 Toque <b>🔁 REPETIR LA PRUEBA {n}</b>",
                  'listo': '🎉 <b>¡Listo por hoy! Gracias.</b>',
                  'espera': f"⏳ <b>Espere:</b> su supervisor le avisará cuándo hacer la <b>prueba de conexión {n}</b>. Le llegará un mensaje."}[que])
        return '\n'.join(l)

    def _op_bienvenida(self, chat, r):
        """👋 Una vez al día: saludo con el nombre de la persona y buenos deseos (solo texto, no cambia nada más)."""
        try:
            hoy, b = time.strftime('%Y-%m-%d'), self.__dict__.setdefault('_op_bienv', {})
            if b.get(str(chat)) == hoy:
                return ''
            b[str(chat)] = hoy
            nom = nombre_propio(r.get('nombre', ''))
            return (f"👋 <b>¡{self._op_saludo()}{', ' + nom if nom else ''}!</b>\nBienvenido(a) al <b>Sistema de Monitoreo CNE · Guayas</b>.\n"
                    "🌟 ¡Que tenga un <b>excelente día</b>! Gracias por ser parte de este equipo. 💪\n\n")
        except Exception:
            return ''

    def op_menu(self, chat, r, aviso=''):
        self.sesiones.pop(chat, None)
        est = self._op_hoy(chat, r)
        return self.enviar(chat, self._op_bienvenida(chat, r) + ((aviso + '\n\n') if aviso else '') + self._op_estado_txt(chat, r, est), self._op_teclado(chat, r, est))

    def _op_inline(self, pares, pref):
        return [[{'text': t, 'callback_data': f'op:{pref}:{k}'}] for k, t in pares]

    def _op_nueva(self, chat, r, accion, cod, **extra):
        rec = self.buscar(cod) or {}
        s = {'facil': True, 'accion': accion, 'inicio': time.time(), 'problemas': [], 'fotos': [], 'novedades': [], **extra}
        if getattr(self._tl_cap, 'tcli', None):
            s['t_cli'] = s['inicio'] = self._tl_cap.tcli
        self.fijar_recinto(s, cod, rec, r)
        s['punto'] = self._op_hoy(chat, r, cod).get('punto')
        s['capacitacion'] = self.en_capacitacion()
        self.sesiones[chat] = s
        return s

    def _op_pedir_ubic(self, chat, s, titulo):
        s['paso'] = 'op_ubic'
        titulo = self._op_barra(1, 10 if s['accion'] == 'llegada' else 3) + '\n' + titulo
        self._tl.op, self._tl.op_llegada = True, s['accion'] == 'llegada'
        try:
            return self._op_tarjeta(chat, 'ubicacion' if s['accion'] == 'llegada' else 'ubic_prueba',
                                    f"{titulo}\n🏫 {s['codigo']} · {s['recinto']}\n\nToque el botón azul de abajo:\n<b>{self.OP_UBIC}</b>",
                                    teclado=self.teclado_ubicacion(), corto='🧰 Capacitación: debe estar en el CPE' if s['capacitacion'] else '')
        finally:
            self._tl.op = self._tl.op_llegada = False

    # ---------------------------------------------------------------- 📍 LLEGADA
    def op_llegada(self, chat, r, cod=None, ubic=None):
        cods = self._op_cods(r)
        if ubic and not cod and len(cods) > 1:          # varias escuelas: la más cercana a donde está
            loc = ubic['location']
            cerc = [(distancia_m(*c_, loc['latitude'], loc['longitude']), k) for k in cods for c_ in [parse_coord((self.buscar(k) or {}).get('coordenadas', ''))] if c_]
            cod = min(cerc)[1] if cerc else cods[0]
        if not cod and len(cods) > 1:
            self.sesiones[chat] = {'facil': True, 'paso': 'op_escuela', 'inicio': time.time(), 'accion': 'elegir'}
            return self.enviar(chat, '🏫 ¿A cuál recinto llegó?', inline=[[{'text': f"{c} · {(self.buscar(c) or {}).get('localidad', '')[:70]}", 'callback_data': f'op:esc:{c}'}] for c in cods])
        s = self._op_nueva(chat, r, 'llegada', cod or cods[0], check={})
        if ubic:                                          # ya mandó la ubicación con el botón: se revisa de una
            s['paso'] = 'op_ubic'
            return self._op_procesar({'message': {**ubic, 'chat': {'id': chat, 'type': 'private'}}})
        return self._op_pedir_ubic(chat, s, '📍 <b>LLEGADA</b>: su ubicación')

    def fotos_sim(self):
        """🧪 MODO PRUEBAS con fotos simuladas: se practica el paso pero la foto no viaja (no gasta los servidores de paso ni la red del CPE)."""
        try:
            return self.en_capacitacion() and str(self.cfg().get('pruebas_fotos') or 'simuladas') != 'reales'
        except Exception:
            return False

    FOTO_SIM_PARTES = ('llegada', 'militares', 'punto', 'prueba', 'camino', 'inundacion', 'nollego', 'mensaje', 'cnt', 'retiro')

    def _foto_simulada(self, chat, cod, parte):
        """Crea una imagen chiquita «FOTO SIMULADA · MODO PRUEBAS» (así todo lo demás —Excel, avisos— funciona igual)."""
        nombre = f"{time.strftime('%Y-%m-%d')}/{time.strftime('%Y%m%d_%H%M%S')}_{cod}_{parte}_{chat}_SIMULADA.jpg"
        ruta = self.d_fotos / nombre
        ruta.parent.mkdir(parents=True, exist_ok=True)
        try:
            from PIL import Image, ImageDraw
            im = Image.new('RGB', (480, 270), (40, 52, 74))
            dr = ImageDraw.Draw(im)
            for i, t in enumerate(['FOTO SIMULADA', 'MODO PRUEBAS', f'{parte.upper()} - {cod}', time.strftime('%Y-%m-%d %H:%M:%S'), f'chat {chat}']):
                dr.text((24, 30 + i * 42), t, fill=(255, 220, 90) if i < 2 else (255, 255, 255))
            buf = io.BytesIO()
            im.save(buf, 'JPEG', quality=70)
            ruta.write_bytes(buf.getvalue())
        except Exception:
            ruta.write_bytes(base64.b64decode(self._JPEG_GRIS))
        return {'parte': parte, 'foto': nombre, 'hora': time.strftime('%H:%M:%S'), 'origen': 'simulada', 'simulada': True}

    _JPEG_GRIS = '/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDABQODxIPDRQSEBIXFRQYHjIhHhwcHj0sLiQySUBMS0dARkVQWnNiUFVtVkVGZIhlbXd7gYKBTmCNl4x9lnN+gXz/2wBDARUXFx4aHjshITt8U0ZTfHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHz/wAARCABaAKADASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDAooorUgKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigD//Z'

    def _op_pedir_foto(self, chat, s, para):
        s['paso'] = 'foto:sec_' + para            # así funciona la cámara en vivo (mini app)
        s['foto_desde'] = time.time()
        if self.fotos_sim() and para in self.FOTO_SIM_PARTES:      # 🧪 pruebas: se practica el paso, sin mandar la foto
            tit = {'llegada': 'la ENTRADA del recinto', 'militares': 'los MILITARES recibiendo el equipo', 'punto': 'el PUNTO (equipos)', 'cnt': 'el EQUIPO DE CNT',
                   'prueba': f"la PANTALLA de la prueba {s.get('prueba_n') or ''}".strip(), 'camino': 'el PROBLEMA'}.get(para, para)
            return self._op_tarjeta(chat, 'foto_sim', f"🧪 <b>MODO PRUEBAS · FOTO SIMULADA</b>\n\nEn elecciones aquí se toma la foto de <b>{tit}</b>.\n"
                                    "Hoy <b>no</b> se manda la foto: toque el botón para seguir.",
                                    [[{'text': '📷 SIMULAR LA FOTO Y SEGUIR', 'callback_data': 'op:fsim:' + para}]])
        url = self.camara_url(s, para)
        que = {'llegada': 'una foto <b>en la entrada del recinto</b> (que se vea el lugar)',
               'militares': 'una foto <b>con los militares recibiendo el equipo</b>',
               'punto': 'una foto <b>del punto</b> (los equipos prendidos)',
               'prueba': '<b>la pantalla con el mensaje de la prueba</b> (que se lea bien)',
               'camino': '<b>una foto del problema</b> (si puede, sin arriesgarse)',
               'cnt': 'una foto <b>del equipo de CNT</b> (que se vean las luces)'}.get(para, 'la foto')
        tit = {'llegada': '📷 <b>LLEGADA</b>: foto', 'militares': '🪖 <b>LOS MILITARES</b>', 'punto': '📷 <b>FOTO DEL PUNTO</b>',
               'prueba': f"📷 <b>PRUEBA {s.get('prueba_n')}</b>: foto de la pantalla", 'camino': '📷 <b>FOTO (opcional)</b>',
               'cnt': '📡 <b>EQUIPO DE CNT</b>: foto'}.get(para, '📷 <b>FOTO</b>')
        pre = '🪖 Busque a los <b>militares</b> y tome ' if para == 'militares' else 'Tome '
        paso_n = {'llegada': (2, 10), 'militares': (7, 10), 'punto': (10, 10), 'prueba': (3, 3)}.get(para)
        if paso_n:
            tit = self._op_barra(*paso_n) + '\n' + tit
        sin = [[{'text': '⏭️ Sin foto (no puedo)', 'callback_data': 'op:camf:-'}]] if para == 'camino' else []
        if para in ('militares', 'punto', 'llegada', 'prueba'):
            btn = [[{'text': '📷 ABRIR CÁMARA', 'web_app': {'url': url}}], [{'text': '❓ No me abre la cámara', 'callback_data': 'op:clip:' + para}]] if url else None
            return self._op_tarjeta(chat, {'llegada': 'foto_entrada', 'prueba': 'foto_pantalla'}.get(para, para),
                                    f"{tit}\n\n{pre}{que}." + ('' if url else ' Use el <b>clip 📎</b> → <b>Cámara</b> 📷 y envíela.'), btn,
                                    teclado=None if url else {'keyboard': [[{'text': self.OP_VOLVER}]], 'resize_keyboard': True},
                                    corto='' if url else '📎 Toque el clip 📎 → Cámara 📷 y mande la foto')
        if url:
            return self.enviar(chat, f"{tit}\n\n{pre}{que}.\n\n1️⃣ Toque <b>📷 ABRIR CÁMARA</b>\n2️⃣ Apunte y toque el <b>botón redondo</b>\n3️⃣ Toque <b>✅ Enviar</b>\n\n"
                                     "<i>La foto sale con el nombre del recinto, la hora y la ubicación.</i>",
                               inline=[[{'text': '📷 ABRIR CÁMARA', 'web_app': {'url': url}}], [{'text': '❓ No me abre la cámara', 'callback_data': 'op:clip:' + para}]] + sin)
        if sin:
            self.enviar(chat, f"{tit}\n\n{pre}{que} y envíela." + self.como_foto(), inline=sin)
            return None
        return self.enviar(chat, f"{tit}\n\n{pre}{que} y envíela." + self.como_foto(), {'keyboard': [[{'text': self.OP_VOLVER}]], 'resize_keyboard': True})

    def _op_preguntar(self, chat, s, k):
        txt, ops = next((t, o) for kk, t, o in self.OP_CHECK if kk == k)
        s['paso'] = 'op_chk_' + k
        i = [x[0] for x in self.OP_CHECK].index(k) + 1
        filas = [[{'text': t, 'callback_data': f'op:ck:{k}:{v}'}] for v, t in ops]
        if i > 1:
            filas.append([{'text': '↩️ Me equivoqué (pregunta anterior)', 'callback_data': f'op:atras:{k}'}])
        return self._op_tarjeta(chat, k, f"{self._op_barra(2 + i, 10)}\n\n{txt}", filas)

    def _op_check(self, chat, r, s, k, v):
        s['check'][k] = v
        orden = [x[0] for x in self.OP_CHECK]
        if k == 'abierta' and v == 'no':
            s.update(escuela_abierta='no', llegada='si')
            return self._op_terminar(chat, r, s)
        if k != orden[-1]:
            return self._op_preguntar(chat, s, orden[orden.index(k) + 1])
        return self._op_pedir_foto(chat, s, 'militares')

    def _op_equipos(self, chat, s):
        s['paso'] = 'op_equipos'
        return self._op_tarjeta(chat, 'equipos', f"{self._op_barra(8, 10)}\n\n🚶➡️🖥️ Vaya a donde están los <b>equipos</b>.\n¿Están <b>prendidos</b> 🟢 o <b>apagados</b> ⚫?",
                           [[{'text': '🟢 PRENDIDOS', 'callback_data': 'op:eqp:si'}], [{'text': '⚫ APAGADOS', 'callback_data': 'op:eqp:no'}],
                                   [{'text': '↩️ Me equivoqué (volver a empezar las preguntas)', 'callback_data': 'op:atras:equipos'}]])

    def _op_luz(self, chat, s):
        s['paso'] = 'op_luz'
        return self._op_tarjeta(chat, 'luz', f"{self._op_barra(9, 10)}\n\n💡🏫 ¿La <b>institución</b> tiene luz?\n<i>(Aunque el sector no tenga, puede que la escuela sí tenga.)</i>",
                           [[{'text': '💡 SÍ tiene luz', 'callback_data': 'op:luz:si'}], [{'text': '🕯️ NO tiene luz', 'callback_data': 'op:luz:no'}],
                                   [{'text': '↩️ Me equivoqué (pregunta anterior)', 'callback_data': 'op:atras:luz'}]])

    # ---------------------------------------------------------------- ⚠️ problema en el camino (mientras se traslada)
    def op_camino(self, chat, r):
        cods = self._op_cods(r)
        tr = self.recorrido(chat) or {}
        s = self._op_nueva(chat, r, 'camino', tr.get('codigo') or (cods[0] if cods else ''))
        s['paso'] = 'op_cam_tipo'
        return self._op_tarjeta(chat, 'camino', '⚠️ <b>PROBLEMA EN EL CAMINO</b>\n\n¿Qué está pasando?', self._op_inline(self.OP_CAMINO_TIPOS, 'cam'))

    def _op_camino_ubic(self, chat, r, s):
        tr = self.recorrido(chat) or {}
        p_ = (tr.get('puntos') or [None])[-1]
        if p_ and time.time() - p_[0] <= 180:           # ya tenemos dónde está (ubicación en tiempo real)
            s.update(lat=p_[1], lon=p_[2])
            return self._op_camino_siguiente(chat, r, s)
        s['paso'] = 'op_cam_ubic'
        return self.enviar(chat, f"📍 Toque <b>{self.OP_UBIC}</b> para marcar <b>dónde</b> está el problema.",
                           {'keyboard': [[{'text': self.OP_UBIC, 'request_location': True}], [{'text': self.OP_VOLVER}]], 'resize_keyboard': True, 'one_time_keyboard': True})

    def _op_camino_siguiente(self, chat, r, s):
        if s.get('camino_tipo') == 'otro' and not s.get('comentario'):
            s['paso'] = 'op_cam_otro'
            return self.enviar(chat, '✍️ Cuente en pocas palabras qué pasa (escriba o mande un <b>audio</b> 🎤).', {'keyboard': [[{'text': self.OP_VOLVER}]], 'resize_keyboard': True})
        return self._op_pedir_foto(chat, s, 'camino')

    # ---------------------------------------------------------------- 🎤 audio al supervisor en cualquier momento
    def _op_audio(self, chat, r, m):
        cods = self._op_cods(r)
        rec = (self.buscar(cods[0]) or {}) if cods else {}
        cab = f"🎤 <b>Audio de {nombre_propio(r.get('nombre', ''))}</b>" + (f" · {cods[0]} · {rec.get('localidad', '')}" if cods else '') + f" · 📱 {r.get('telefono', '')}"
        n = 0
        for a in self.destinatarios({'grupo': rec.get('grupo', '')}, chat):
            try:
                self._llamar('sendVoice', {'chat_id': a, 'voice': m['voice']['file_id'], 'caption': cab, 'parse_mode': 'HTML'}, 20)
                n += 1
            except Exception:
                pass
        self.log(f"AUDIO del operador {chat} reenviado a {n} supervisor(es)")
        return self.enviar(chat, '📨 <b>Su audio ya le llegó a su supervisor.</b>' if n else '⚠️ No se pudo entregar el audio. Llame a su supervisor.', self._op_teclado(chat, r))

    # ---------------------------------------------------------------- 📶 PRUEBA
    def _aviso_pareja(self, chat, r, est, n):
        """(nombre, hora) si la PAREJA de su equipo ya hizo bien la prueba n; None si no (o si la hizo él mismo)."""
        det = (est.get('pruebas_det') or {}).get(n)
        g = det and det['ganador']
        if not g or g.get('test_msg') not in ('ok', 'ya') or str(g.get('chat_id')) == str(chat) or r.get('demo_op'):
            return None
        cr = credito_prueba(g)
        return cr['nombre'], cr['hora']

    def _avisar_pareja_modo(self):
        """En simulacro y elecciones se avisa antes de repetir lo que ya hizo la pareja; en ensayo (pruebas / casa / fotos) se acepta sin avisar."""
        return not self._ensayo_id() and self._jornada_modo() in ('simulacro', 'elecciones')

    def op_prueba(self, chat, r, n, igual=False):
        est = self._op_hoy(chat, r)
        if n not in est['pruebas'] and not self._op_habilitada(n, est):
            return self.op_menu(chat, r, f'⏳ La <b>prueba {n}</b> todavía no la activa su supervisor. Le llegará un mensaje cuando la active.')
        if not self._op_llego(est):
            return self.op_menu(chat, r, '⚠️ Primero toque <b>📍 LLEGUÉ A MI RECINTO</b>.')
        if n > 3 and n not in est['extra']:
            return self.op_menu(chat, r)
        if not igual and self._avisar_pareja_modo():
            pa = self._aviso_pareja(chat, r, est, n)
            if pa:
                return self.enviar(chat, f"✅ Su compañero(a) <b>{pa[0]}</b> ya hizo la prueba {n} a las {pa[1]}. No hace falta repetirla.",
                                   inline=[[{'text': '🏠 Volver', 'callback_data': 'op:cmp:v'}],
                                           [{'text': '🔁 Hacerla igual (solo si se lo pidió su supervisor)', 'callback_data': f'op:cmp:i:{n}'}]])
        s = self._op_nueva(chat, r, 'prueba', est['codigo'], prueba_n=n, repite=n in est['pruebas'])
        h, _ = self._op_programada(n, est['grupo'])
        return self._op_pedir_ubic(chat, s, f"📶 <b>PRUEBA DE CONEXIÓN {n}</b>" + (' (repetición)' if s['repite'] else '')
                                   + (f" · le tocaba a las {h}" if h else '') + "\n\nPrimero confirme que está <b>en el punto</b>:")

    def _op_pantalla(self, chat, s):
        s['paso'] = 'op_pantalla'
        return self._op_tarjeta(chat, 'pantalla', f"{self._op_barra(2, 3)}\n📶 <b>PRUEBA DE CONEXIÓN {s['prueba_n']}</b>\n\n💻 1️⃣ Haga la prueba de conexión en el equipo.\n"
                                 "2️⃣ Mire qué mensaje salió en la pantalla y toque el mismo aquí abajo 👇", self._op_inline(self.OP_PANTALLA, 'pan'))

    # ---------------------------------------------------------------- guardar y avisar
    def _op_guardar(self, chat, r, s):
        fotos = s.get('fotos', [])
        d = {'codigo': s['codigo'], 'recinto': s['recinto'], 'provincia': s.get('provincia', ''), 'canton': s.get('canton', ''), 'grupo': s.get('grupo', ''),
             'estado_hoja': s.get('estado_hoja', ''), 'chat_id': chat, 'reportante': r.get('nombre', ''), 'cedula': r.get('cedula', ''),
             'telefono': r.get('telefono', ''), 'rol': s.get('rol', ''), 'punto': s.get('punto'), 'origen': 'bot_facil', 'tipo': s['accion'],
             'lat': s.get('lat'), 'lon': s.get('lon'), 'precision_m': s.get('precision_m'), 'distancia_m': s.get('distancia_m'), 'lejos': False,
             'margen_m': self.limite_m(s), 'remoto': False, 'capacitacion': bool(s.get('capacitacion')), 'intentos_fuera': s.get('intentos_fuera', 0),
             'fotos': fotos, 'foto': (fotos[-1].get('foto', '') if fotos else ''), 'comentario': s.get('comentario', ''), 'audio': s.get('audio', ''),
             'problemas': [], 'novedades': [], 'duracion_seg': round(time.time() - s.get('inicio', time.time())),
             'fecha': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(s.get('t_cli') or time.time())), 'estado_reporte': 'completo',
             'terminado': time.strftime('%Y-%m-%d %H:%M:%S'), 'revisado': False,
             'lugar_txt': re.sub('<[^>]+>', '', self.texto_lugar(s)) if s.get('lat') is not None else ''}
        if s.get('contingencia') and s.get('punto_ref'):        # 🛟 contingencia: queda dónde marcó (lugar nuevo o escuela original)
            d['punto_ref'] = s['punto_ref']
            d['lugar_ref'] = etq_ref(s['punto_ref'], s.get('contingencia'))
        if s.get('t_cli'):                       # 📶 se hizo sin señal: hora real + cuándo llegó
            d['sin_senal'] = True
            d['recibido'] = time.strftime('%Y-%m-%d %H:%M:%S')
            d['comentario'] = (re.sub('<[^>]+>', '', self._tcli_txt(s)) + (' ' + d['comentario'] if d['comentario'] else '')).strip()
        pr = d['problemas']
        if s['accion'] == 'camino':
            tr = self.recorrido(chat) or {}
            d.update(camino_tipo=s.get('camino_tipo', ''), camino_txt=re.sub(r'^\S+\s', '', dict(self.OP_CAMINO_TIPOS).get(s.get('camino_tipo'), '')),
                     km_ruta=tr.get('km', 0), traslado_inicio=tr.get('inicio', ''), distancia_m=None,
                     mapa=f"https://maps.google.com/?q={s['lat']},{s['lon']}" if s.get('lat') is not None else '')
        elif s['accion'] == 'llegada':
            ck = s.get('check', {})
            tr = self.recorrido(chat) or {}
            d.update(llegada=s.get('llegada', 'si'), escuela_abierta=ck.get('abierta', ''), ingreso='no' if ck.get('abierta') == 'no' else ck.get('acceso', ''),
                     acceso=ck.get('acceso', ''), inundacion_sn=ck.get('inundacion', ''), corte_sector=ck.get('corte', ''),
                     equipos=s.get('equipos', ''), equipos_prendieron=s.get('equipos_prendieron', ''), luz=s.get('luz', ''),
                     llegada_problemas=s.get('llegada_problemas', []),
                     llegada_problemas_txt=', '.join(re.sub(r'^\S+\s', '', dict(self.OP_PROBLEMAS).get(k, k)) for k in s.get('llegada_problemas', [])),
                     traslado_inicio=tr.get('inicio', ''), traslado_km=tr.get('km', 0), traslado_puntos=len(tr.get('puntos', [])),
                     foto_militares=next((f['foto'] for f in fotos if f.get('parte') == 'militares'), ''),
                     foto_punto=next((f['foto'] for f in fotos if f.get('parte') == 'punto'), ''),
                     foto_cnt=next((f['foto'] for f in fotos if f.get('parte') == 'cnt'), ''),
                     kit=s.get('kit', ''), cnt_equipo=s.get('cnt_equipo', ''), fibra=s.get('fibra', ''), ips=s.get('ips', ''),
                     ip_motivo=s.get('ip_motivo', ''), ip_detalle=s.get('ip_detalle', ''),
                     ip_motivo_txt={'sinip': 'Todo prendido pero sin IP', 'fibra': 'Corte de fibra', 'cnt_apagado': 'Equipos de CNT apagados', 'rojo': 'Equipo sin internet',
                                    'danado': 'Equipo dañado / no prende', 'otro': 'Otro'}.get(s.get('ip_motivo', ''), ''))
            d['punto_operativo'] = (d['llegada'] == 'si' and ck.get('abierta') == 'si' and s.get('luz') == 'si'
                                    and (s.get('equipos') == 'si' or s.get('equipos_prendieron') == 'si')
                                    and s.get('ips', '2') in ('', '2') and s.get('cnt_equipo') != 'no')
            if s.get('kit') == 'no':
                pr.append('kit')
            if s.get('cnt_equipo') == 'no':
                pr.append('cnt')
            if s.get('fibra') in ('roja', 'danada'):
                pr.append('fibra')
            if s.get('ips') in ('0', '1'):
                pr.append('ip')
            if d['llegada'] == 'no':
                pr.append('llegada')
            if ck.get('abierta') == 'no':
                pr.append('acceso')
            if ck.get('acceso') == 'no':
                pr.append('acceso')
            if ck.get('inundacion') == 'si':
                pr.append('inundado')
            if s.get('luz') == 'no':
                pr.append('luz')
            if s.get('equipos_prendieron') == 'no':
                pr.append('equipo')
            d['problemas'] = sorted(set(pr))
        else:
            v = s['test_msg']
            h, m, o = self._op_atraso(s['prueba_n'], s.get('grupo', ''))
            d.update(prueba_n=s['prueba_n'], repeticion=bool(s.get('repite')), test_msg=v, conexion_sec=v,
                     conexion={'ya': 'ok', 'rechazo': 'login'}.get(v, v), hora_programada=h, atraso_min=m, atraso_txt=self._op_atraso_txt(m),
                     pedida_por=(o or {}).get('por', ''), causa_cx=s.get('causa_cx', ''),
                     causa_cx_txt=re.sub(r'^\S+\s', '', dict(self.OP_EQUIPO).get(s.get('causa_cx'), '')) if s.get('causa_cx') else '',
                     foto_test=d['foto'], causa={'noenciende': 'noprende', 'sinluz': 'luz'}.get(s.get('causa_cx'), ''))
            try:                                  # 🕒 llegó DESPUÉS de pedido el test: «hecha tarde» (con minutos), nunca «no hizo»
                o2_ = next((x for x in reversed(self.ordenes_hoy()) if x.get('n') == s['prueba_n'] and x.get('ts') and (not x.get('cods') or s['codigo'] in x['cods'])), None)
                st_ = self._alarma_st(str(o2_['ts'])) if o2_ else None
                tm_ = self._op_tarde_min(self._op_hoy(chat, r, s['codigo']), {'fecha': d['fecha']}, o2_['ts'],
                                         f"{chat}:{s['codigo']}" in ((st_ or {}).get('tarde_av') or {})) if o2_ else 0
                if tm_:
                    d['tarde_min'] = tm_
            except Exception as e_:
                self.log(f'ERROR minutos de llegada tarde: {e_!r}')
            try:        # 👥 la PAREJA ya la había hecho bien: esta queda registrada como repetida (no pisa a la primera, no cuenta dos veces, nunca «falla»)
                det_ = (self._op_hoy(chat, r, s['codigo']).get('pruebas_det') or {}).get(s['prueba_n'])
                g_ = det_ and det_['ganador']
                if g_ and g_.get('test_msg') in ('ok', 'ya') and str(g_.get('chat_id')) != str(chat):
                    cr_ = credito_prueba(g_)
                    d.update(dup_de=g_.get('id'), dup_de_quien=cr_['nombre'], dup_de_rol=cr_['rol'], dup_de_hora=cr_['hora'],
                             dup_tipo='tambien' if (self._ensayo_id() or self._jornada_modo() not in ('simulacro', 'elecciones')) else 'extra')
            except Exception as e_:
                self.log(f'ERROR marcando prueba repetida por la pareja: {e_!r}')
            hoja = (s.get('estado_hoja') or '').upper()
            d['coincide_hoja'] = ((v in ('ok', 'ya', 'rechazo')) == (hoja == 'ACTIVO')) if hoja in ('ACTIVO', 'FALLO') else None
            if v == 'rechazo' and not d.get('dup_de'):
                pr.append('sistema')
            if s.get('causa_cx') == 'noenciende' and not d.get('dup_de'):
                pr.append('equipo')
            if s.get('causa_cx') == 'sinluz' and not d.get('dup_de'):
                pr.append('luz')
            if s.get('causa_cx') == 'sinip' and not d.get('dup_de'):
                pr.append('sinip')
        if r.get('demo_op'):                     # 🧪 prueba del supervisor/admin: no se guarda nada en el sistema
            l = self.__dict__.setdefault('_demo_reps', {}).setdefault(str(chat), [])
            d['id'] = f'PRUEBA-{len(l) + 1}'
            l.append(d)
            if s['accion'] == 'llegada' and d['llegada'] == 'si':
                self._rec_guardar(chat, {'fin': d['fecha']})
            return d['id'], d
        # ⚠️ CONTRADICCIÓN: dice «NO hay luz» pero el monitoreo ve el enlace ACTIVO (el equipo tiene energía) → no se da por cierto:
        # se le pregunta al operador y, mientras no confirme, NO va a ELEC ni marca la causa
        vivo_ = str((self.buscar(s.get('codigo')) or {}).get('estado') or s.get('estado_hoja') or '').upper()
        contra_luz = vivo_ == 'ACTIVO' and (s.get('luz') == 'no' if s['accion'] == 'llegada' else s.get('causa_cx') == 'sinluz')
        if contra_luz:
            d['luz_contradiccion'] = True
        rid = self.agregar_reporte(d, dia=False)
        try:                                   # ⚡ solo LEER el reporte recién guardado (antes se volvía a escribir todo el archivo: lento y, si Windows lo tenía ocupado, «no se pudo guardar»)
            rep = next((x_ for x_ in reversed(self._reportes_sin_memo()) if x_.get('id') == rid), None) or d
        except Exception:
            rep = d
        if s.get('accion') == 'prueba' and not d.get('dup_de') and self.retiro_cancelar_cb:       # 🚪→↩️ hizo un test después de «me retiro»: volvió a trabajar
            try:
                if self.retiro_activo_cb and self.retiro_activo_cb(s['codigo'], chat):
                    self.retiro_cancelar_cb(s['codigo'], chat, nombre_propio(r.get('nombre', '')), auto=True, motivo='hizo un test')
            except Exception as e_:
                self.log(f'ERROR cancelando retiro al hacer un test: {e_!r}')
        if contra_luz and not r.get('demo_op'):
            self._luz_contra_preguntar(chat, rid)
        if (d.get('casa_lat') if d.get('casa_simulada') else d.get('lat')) is not None and self.pruebas_casa() and self.personal:     # 🏠 modo casa: queda dónde vive (en Personal)
            try:
                self.personal.guardar_ubic_casa(r.get('cedula'), r.get('telefono'), d.get('casa_lat', d['lat']), d.get('casa_lon', d['lon']), d.get('precision_m'), d.get('fecha'))
            except Exception as e:
                self.log(f'ERROR guardando ubicación de casa {chat}: {e!r}')
        try:
            self.guardar_dia(rep)
        except Exception:
            pass
        try:                                     # 🏷️ lo que dice el operador también marca la causa de la caída (luz / equipo)
            czs = []
            if s['accion'] == 'llegada':
                ck = s.get('check', {})
                sinluz = s.get('luz') == 'no' or (ck.get('corte') == 'si' and s.get('luz') != 'si')   # 🤝 «la escuela SÍ tiene luz» manda
                if sinluz:
                    czs.append('sin_luz')
                elif s.get('luz') == 'si':
                    czs.append('luz_volvio')          # solo cuenta si antes estaba «sin luz» (lo revisa el servidor)
                if ck.get('inundacion') == 'si':
                    czs.append('inundacion')
                if s.get('equipos_prendieron') == 'no' and not sinluz:
                    czs.append('equipo')
            elif s['accion'] != 'camino':
                czs = [x for x in [{'sinluz': 'sin_luz', 'noenciende': 'equipo', 'sinip': 'sin_ip'}.get(s.get('causa_cx'), '')] if x]
            if contra_luz:
                czs = [x for x in czs if x != 'sin_luz']     # ⚠️ por confirmar: no se marca «sin luz» todavía
            if czs and self.causa_operador:
                quien = nombre_propio(r.get('nombre', '')) or str(chat)
                dets = {'sin_luz': 'el operador reporta que no hay luz' + (' (corte en el sector)' if (s.get('check') or {}).get('corte') == 'si' else ''),
                        'equipo': 'el operador reporta que los equipos no prenden', 'inundacion': 'el operador reporta inundación',
                        'luz_volvio': 'el operador reporta que ya hay luz', 'sin_ip': 'el operador reporta que el equipo NO tiene IP (configuración)'}

                def _marca(lst=czs, q_=quien, cod_=s['codigo']):
                    for cz in lst:
                        self.causa_operador(cod_, cz, dets[cz], q_)
                    if self.incid_crear and not r.get('demo_op'):      # 🤝 sin luz / inundación del operador → también a ELEC (incidencia)
                        for cz in lst:
                            t_ = {'sin_luz': 'luz', 'inundacion': 'inundacion'}.get(cz)
                            if t_:
                                try:
                                    self.incid_crear(cod_, t_, q_, dets[cz], 'app', rol='operador')
                                except Exception as e_:
                                    self.log(f'ERROR incidencia del operador {cod_}: {e_!r}')
                threading.Thread(target=_marca, daemon=True).start()
        except Exception as e:
            self.log(f'ERROR causa desde el operador: {e!r}')
        if s['accion'] == 'prueba' and not r.get('demo_op'):
            self._test_fallido_config(chat, r, s, d)
        if s['accion'] == 'llegada' and d['llegada'] == 'si':
            self._rec_guardar(chat, {'fin': d['fecha'], 'codigo': s['codigo']})
            self._tarde_programar(chat)            # 🚨 si ya habían pedido un test para su escuela: tarjeta de alarma justo después de su llegada
        if s['accion'] == 'llegada' and d['llegada'] == 'no':
            self._rec_guardar(chat, {'destino': '', 'no_llego': d['fecha']})
        self.log(f"OPERADOR FÁCIL #{rid}: {s['codigo']} {s['accion']} {s.get('prueba_n', '')} {s.get('test_msg', s.get('llegada', ''))} por {r.get('nombre', '')}")
        return rid, rep

    def _luz_contra_preguntar(self, chat, rid):
        self.enviar(chat, '⚠️ <b>Por favor, revise de nuevo la luz</b>\n\nUsted puso <b>NO hay luz</b>, pero el monitoreo ve su enlace <b>ACTIVO</b> '
                          '(el equipo tiene energía). Puede ser que la luz se fue hace un ratito, o que el equipo está con batería.\n\n'
                          '👀 Fíjese bien y conteste. Si en los próximos <b>15 minutos</b> se cae el enlace, se toma como que NO hay luz.\n'
                          'Si después cambia, en su panel toque <b>💡 LUZ</b> para corregir.',
                    {'inline_keyboard': [[{'text': '✅ Me equivoqué: SÍ hay luz', 'callback_data': f'cxluz:{rid}:si'}],
                                         [{'text': '⚡ NO hay luz (el equipo está con batería / UPS / generador)', 'callback_data': f'cxluz:{rid}:no'}]]})
        self.log(f'⚠️ CONTRADICCIÓN LUZ {chat} (reporte {rid}): dice sin luz con el enlace ACTIVO → se le pide confirmar')
        try:
            import html
            rep = next((x for x in self.reportes() if str(x.get('id')) == str(rid)), None) or {}
            r = self.registros().get(str(chat)) or {}
            t = (f"⚠️ <b>CONTRADICCIÓN · {rep.get('codigo', '')} · {html.escape(str(rep.get('recinto', '')))}</b>\n"
                 f"👤 {html.escape(nombre_propio(r.get('nombre', '') or rep.get('reportante', '')))} puso <b>NO hay luz</b>, pero el enlace está <b>ACTIVO</b>.\n"
                 f"📞 Llámele: ¿por qué puso eso? {r.get('telefono', '')}\n"
                 '<i>Se le pidió revisar de nuevo. Hasta que confirme (o se caiga el enlace), NO se cuenta como «sin luz» ni se avisa a ELEC.</i>')
            for k in self.destinatarios(rep, chat):
                self.enviar(k, t)
        except Exception as e:
            self.log(f'ERROR aviso de contradicción al supervisor: {e!r}')

    incid_cierra = None         # lo pone servidor.py: incid_cerrar

    CAMBIO_CAMPOS = {'luz': ('💡 Luz', {'si': 'SÍ hay', 'no': 'NO hay'}), 'inundacion': ('🌊 Inundación', {'si': 'SÍ hay', 'no': 'no hay'}),
                     'abierta': ('🏫 Escuela', {'si': 'abierta', 'no': 'CERRADA'}), 'ips': ('🌐 IP', {'2': 'tiene las 2', '1': 'solo 1', '0': 'NINGUNA'}),
                     'equipos': ('💻 Equipos', {'si': 'prenden', 'no': 'NO prenden'})}

    def _mi_llegada(self, chat, cod):
        hoy = time.strftime('%Y-%m-%d')
        return next((x for x in reversed(self.reportes()) if x.get('tipo') == 'llegada' and str(x.get('chat_id')) == str(chat)
                     and x.get('codigo') == cod and str(x.get('fecha', '')).startswith(hoy) and x.get('llegada') == 'si'), None)

    def _mi_reporte(self, chat, cod):
        rp = self._mi_llegada(chat, cod) or {}
        eq = 'no' if rp.get('equipos_prendieron') == 'no' or rp.get('equipos') == 'no/no' else 'si' if rp else ''
        return {'hora': str(rp.get('fecha', ''))[11:16], 'luz': rp.get('luz', ''), 'inundacion': rp.get('inundacion_sn', ''),
                'abierta': rp.get('escuela_abierta', ''), 'ips': rp.get('ips', ''), 'equipos': eq,
                'cambios': [[str(c.get('fecha', ''))[11:16], c.get('campo', ''), c.get('antes', ''), c.get('ahora', ''), c.get('obs', '')] for c in (rp.get('cambios') or [])][-15:]}

    def _cambio_situacion(self, chat, r, cod, campo, valor, obs=''):
        """🔄 Cambió algo después de la llegada: se guarda con la hora (historial «antes → ahora») y alimenta lo mismo que la llegada."""
        import html
        if campo not in self.CAMBIO_CAMPOS or valor not in self.CAMBIO_CAMPOS[campo][1]:
            return '⚠️ No entendí qué cambió. Intente otra vez.'
        rp = self._mi_llegada(chat, cod)
        if not rp:
            return '⚠️ Primero marque su llegada al recinto.'
        clave = {'inundacion': 'inundacion_sn', 'abierta': 'escuela_abierta'}.get(campo, campo)
        antes = self._mi_reporte(chat, cod).get(campo, '') or rp.get(clave, '')
        ahora = time.strftime('%Y-%m-%d %H:%M:%S')
        nom, vals = self.CAMBIO_CAMPOS[campo]
        quien = nombre_propio(r.get('nombre', '')) or str(chat)
        cambios = list(rp.get('cambios') or []) + [{'fecha': ahora, 'campo': campo, 'antes': antes, 'ahora': valor, 'obs': obs}]
        if campo == 'luz':
            self._luz_corregir(chat, r, cod, valor == 'no', obs, avisar=False)
            self.actualizar_reporte(rp['id'], {'cambios': cambios})
        else:
            campos = {clave: valor, 'cambios': cambios}
            if campo == 'equipos':
                campos = {'equipos_prendieron': valor, 'cambios': cambios}
            nuevo = self.actualizar_reporte(rp['id'], campos) or rp
            try:
                self.guardar_dia(nuevo)
            except Exception:
                pass
            try:                                             # 🤝 alimenta lo mismo que la llegada
                if campo == 'inundacion' and valor == 'si':
                    self.causa_operador and self.causa_operador(cod, 'inundacion', f'el operador reporta inundación ({ahora[11:16]})', quien)
                    self.incid_crear and self.incid_crear(cod, 'inundacion', quien, (obs or 'Reportó inundación (cambió la situación)')[:200], 'app', rol='operador')
                elif campo == 'inundacion' and self.incid_cierra:
                    self.incid_cierra(cod=cod, tipo='inundacion', quien=f'{quien} (operador: ya no hay inundación)')
                elif campo == 'ips' and valor in ('0', '1'):
                    self._llegada_sin_ip(chat, r, cod, {'ips': valor, 'ip_motivo': 'sinip', 'luz': rp.get('luz', ''), 'estado_hoja': rp.get('estado_hoja', ''),
                                                        'ip_detalle': f'cambió la situación a las {ahora[11:16]}' + (f' · {obs}' if obs else '')})
                elif campo == 'equipos' and valor == 'no' and self.danio_reporte:
                    self.danio_reporte(cod, 'equipo', f'Los equipos NO prenden (cambió la situación a las {ahora[11:16]})' + (f' · {obs}' if obs else ''), r, chat, 'telegram')
            except Exception as e:
                self.log(f'ERROR cambio de situación {cod}: {e!r}')
        rec = self.buscar(cod) or {}
        hist = ' · '.join(f"{c['fecha'][11:16]} {self.CAMBIO_CAMPOS.get(c['campo'], ('', {}))[0]} {self.CAMBIO_CAMPOS.get(c['campo'], ('', {}))[1].get(c['antes'], c['antes'] or '—')}→{self.CAMBIO_CAMPOS.get(c['campo'], ('', {}))[1].get(c['ahora'], c['ahora'])}" for c in cambios[-5:])
        t = (f"🔄 <b>CAMBIÓ LA SITUACIÓN</b> · {cod} · {html.escape(rec.get('localidad') or rec.get('recinto', ''))}\n"
             f"{nom}: <b>{vals.get(antes, antes or '—')} → {vals[valor]}</b> ({ahora[11:16]}) · 👤 {html.escape(quien)}"
             + (f"\n📝 {html.escape(obs)}" if obs else '') + f"\n🕘 Llegó a las {str(rp.get('fecha', ''))[11:16]} · historial: {html.escape(hist)}")
        for k in self.destinatarios({'grupo': rec.get('grupo', ''), 'codigo': cod}, chat):
            try:
                self.enviar(k, t)
            except Exception:
                pass
        self.log(f"🔄 CAMBIO {chat} ({cod}): {campo} {antes}→{valor}")
        return (f"✅ <b>Anotado a las {ahora[11:16]}</b>: {nom} <b>{vals.get(antes, antes or '—')} → {vals[valor]}</b>.\n"
                f"Su supervisor ya lo sabe. Queda en su historial (llegó a las {str(rp.get('fecha', ''))[11:16]}).")

    def _luz_corregir(self, chat, r, cod, no_hay, obs='', avisar=True):
        """💡 Desde su panel: «NO hay luz» / «SÍ hay luz». Corrige su llegada de hoy y alimenta todo (causa, ELEC, supervisor)."""
        import html
        hoy = time.strftime('%Y-%m-%d')
        rep = next((x for x in reversed(self.reportes()) if x.get('tipo') == 'llegada' and str(x.get('chat_id')) == str(chat)
                    and x.get('codigo') == cod and str(x.get('fecha', '')).startswith(hoy)), None)
        ahora = time.strftime('%Y-%m-%d %H:%M:%S')
        quien = nombre_propio(r.get('nombre', '')) or str(chat)
        if rep:
            campos = {'luz': 'no' if no_hay else 'si', 'luz_contradiccion': False, 'luz_corregida': ahora, 'luz_obs': obs,
                      'problemas': sorted(set(p_ for p_ in (rep.get('problemas') or []) if p_ != 'luz') | ({'luz'} if no_hay else set()))}
            if no_hay:
                campos['luz_confirmada'] = ahora                # lo dice a propósito desde su panel: cuenta
            nuevo = self.actualizar_reporte(rep['id'], campos) or rep
            try:
                self.guardar_dia(nuevo)
            except Exception:
                pass
        try:
            if no_hay:
                if self.causa_operador:
                    self.causa_operador(cod, 'sin_luz', f'el operador corrige: NO hay luz{(" · " + obs) if obs else ""}', quien)
                if self.incid_crear:
                    self.incid_crear(cod, 'luz', quien, ('Corrigió desde su panel: NO hay luz' + (f' · {obs}' if obs else ''))[:200], 'app', rol='operador')
            else:
                if self.causa_operador:
                    self.causa_operador(cod, 'luz_volvio', f'el operador corrige: SÍ hay luz{(" · " + obs) if obs else ""}', quien)
                if self.incid_cierra:
                    self.incid_cierra(cod=cod, tipo='luz', quien=f'{quien} (operador: sí hay luz)')
        except Exception as e:
            self.log(f'ERROR corrección de luz {cod}: {e!r}')
        rec = self.buscar(cod) or {}
        t = (f"💡 <b>{'NO HAY LUZ' if no_hay else 'SÍ HAY LUZ'}</b> · {cod} · {html.escape(rec.get('localidad') or rec.get('recinto', ''))}\n"
             f"👤 {html.escape(quien)} lo marcó desde su panel ({ahora[11:16]})" + (f"\n📝 {html.escape(obs)}" if obs else ''))
        for k in (self.destinatarios({'grupo': rec.get('grupo', ''), 'codigo': cod}, chat) if avisar else []):
            try:
                self.enviar(k, t)
            except Exception:
                pass
        self.log(f"💡 CORRECCIÓN LUZ {chat} ({cod}): {'NO hay' if no_hay else 'SÍ hay'} luz")
        return ('⚡ <b>Anotado: NO hay luz.</b> Se avisó a su supervisor y a ELEC.' if no_hay
                else '✅ <b>Anotado: SÍ hay luz.</b> Se avisó a su supervisor.') + '\nSi vuelve a cambiar, toque otra vez <b>💡 LUZ</b>.'

    def luz_contra_respuesta(self, q):
        """Respuesta del operador a «dice sin luz pero el enlace está ACTIVO»."""
        chat = (q.get('message') or {}).get('chat', {}).get('id') or (q.get('from') or {}).get('id')
        try:
            self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
        except Exception:
            pass
        _, rid, v = (str(q.get('data', '')).split(':') + ['', '', ''])[:3]
        try:
            rid_ = int(rid)
        except ValueError:
            rid_ = rid
        rep = next((x for x in self.reportes() if str(x.get('id')) == str(rid)), None)
        if not rep or str(rep.get('chat_id')) != str(chat):
            return self.enviar(chat, 'ℹ️ Ese reporte ya no está.')
        mid = (q.get('message') or {}).get('message_id')
        if v == 'si':
            campos = {'luz': 'si', 'luz_contradiccion': False, 'luz_corregida': time.strftime('%Y-%m-%d %H:%M:%S')}
            if rep.get('causa_cx') == 'sinluz':
                campos.update(causa_cx='', causa='')
            nuevo = self.actualizar_reporte(rid_, campos) or rep
            txt = '✅ <b>Corregido: SÍ hay luz.</b> Gracias. No se reporta como «sin luz».'
        else:
            nuevo = self.actualizar_reporte(rid_, {'luz_confirmada': time.strftime('%Y-%m-%d %H:%M:%S')}) or rep
            txt = '⚡ <b>Anotado: NO hay luz</b> (el equipo sigue con batería / UPS / generador). Se avisa a ELEC y al supervisor.'
            quien = nombre_propio(rep.get('reportante', '')) or str(chat)
            try:
                if self.incid_crear:
                    self.incid_crear(rep.get('codigo'), 'luz', quien, 'Confirmó: no hay luz; el equipo sigue con batería / UPS / generador', 'app', rol='operador')
            except Exception as e:
                self.log(f'ERROR incidencia luz confirmada {rep.get("codigo")}: {e!r}')
        try:
            self.guardar_dia(nuevo)
        except Exception:
            pass
        self.log(f"CONTRADICCIÓN LUZ {chat} (reporte {rid}): respondió {'SÍ hay luz' if v == 'si' else 'NO hay luz (batería/UPS)'}")
        if mid:
            try:
                return self.editar(chat, mid, txt)
            except Exception:
                pass
        return self.enviar(chat, txt)

    def _test_fallido_config(self, chat, r, s, d):
        """🌐 El test de conexión: si funciona, bien; si NO pasa y el enlace está ARRIBA, es configuración (IP / máquina):
        se pide el ticket por el camino normal (supervisor del grupo → general → OTRS). Una vez por escuela y día."""
        try:
            v, cx = s.get('test_msg'), s.get('causa_cx', '')
            if (d or {}).get('dup_de'):
                return                                      # repetida por la pareja: no cuenta, no pide ticket
            if cx in ('sinluz', 'noenciende') or not (v in ('sin', 'lento') or cx == 'sinip'):
                return
            if (s.get('estado_hoja') or '').upper() != 'ACTIVO' and cx != 'sinip':
                return                                      # enlace caído: no es configuración, ya va por «enlace caído»
            k = (s['codigo'], time.strftime('%Y-%m-%d'))
            hechos = self.__dict__.setdefault('_test_cfg', set())
            if k in hechos or not self.danio_reporte:
                return
            hechos.add(k)
            pant = re.sub(r'^\S+\s', '', dict(self.OP_PANTALLA).get(v, '')).strip('«»')
            cx_t = re.sub(r'^\S+\s', '', dict(self.OP_EQUIPO).get(cx, '')) if cx else ''
            det = (f"Enlace ACTIVO pero NO pasa el test de conexión {s.get('prueba_n', '')}: {pant}"
                   + (f" → {cx_t}" if cx_t else '') + ' (configuración de IP / máquina)')
            threading.Thread(target=lambda: self.danio_reporte(s['codigo'], 'sinip', det[:300], r, chat, 'telegram'), daemon=True).start()
            self.log(f"🌐 TEST FALLIDO con enlace arriba {s['codigo']}: pedido de ticket por configuración")
        except Exception as e:
            self.log(f'ERROR test fallido → configuración: {e!r}')

    # 🛠️ incidencias, 📄 reporte final de actas y 💬 mensajes de la app: también quedan en la PÁGINA (Reportes de campo), no solo en Telegram
    NOMBRE_TIPO.update({'incidencia': '🛠️ Incidencia en el recinto (app)', 'actas': '📄 Reporte final de actas (app)',
                        'mensaje': '💬 Mensaje al supervisor (app)', 'camino': NOMBRE_TIPO.get('camino') or '🚗 Problema en el camino'})
    APP_INCID = [('internet', 'sinsenal'), ('enlace', 'sinsenal'), ('fibra', 'cable'), ('cnt apagad', 'noprende'), ('inundaci', 'inundado'),
                 ('equipo da', 'equipo'), ('no tiene ip', 'sinip'), ('se fue la luz', 'luz'), ('no lo dejan', 'acceso'), ('no me dejan', 'acceso'), ('cerrar', 'acceso'),
                 ('militar', 'seguridad'), ('polic', 'seguridad')]
    incid_crear = None          # lo pone servidor.py: incid_nueva (🪖 seguridad → titila en el mapa de ELEC)

    def _app_incid_armonia(self, chat, r, cod, pr, det):
        """🤝 La incidencia que el operador manda desde la app alimenta TODO, igual que si la marcara en Telegram:
        causa de la caída (si está caído) · incidencia de luz / inundación para ELEC · pedido por IP (sigue el camino del ticket)."""
        quien = nombre_propio(r.get('nombre', '')) or str(chat)
        try:
            for p_ in pr:
                cz = {'luz': 'sin_luz', 'inundado': 'inundacion', 'cable': 'fibra', 'noprende': 'equipo', 'equipo': 'equipo'}.get(p_)
                if cz and self.causa_operador:
                    self.causa_operador(cod, cz, f'el operador reporta desde la app: {det}'[:200], quien)
                t_ = {'luz': 'luz', 'inundado': 'inundacion'}.get(p_)
                if t_ and self.incid_crear:
                    self.incid_crear(cod, t_, quien, det[:200], 'app', rol='operador')
            if 'sinip' in pr and self.danio_reporte:
                self.danio_reporte(cod, 'sinip', f'Reportado desde la app: {det}'[:300], r, chat, 'telegram')
        except Exception as e:
            self.log(f'ERROR incidencia app → monitoreo {cod}: {e!r}')

    def _incid_seguridad(self, cod, cuerpo, quien, detalle, fuente):
        """🪖 Sin militares / policía, o 👮 problema con ellos: queda como INCIDENCIA (sale en el mapa de ELEC hasta «resuelto»)."""
        if not self.incid_crear:
            return
        tipo = 'sinmilitar' if re.search(r'no hay|sin (militar|polic)|falta', cuerpo) else 'policia'
        try:
            self.incid_crear(cod, tipo, quien, str(detalle or '')[:200], fuente, rol='operador' if fuente == 'app' else 'supervisor')
        except Exception as e:
            self.log(f'ERROR incidencia de seguridad {cod}: {e!r}')

    def _app_msg_guardar(self, chat, r, cod, txt, foto, entregado):
        t = txt.upper()
        tipo = 'incidencia' if 'INCIDENCIA' in t else 'actas' if 'ACTAS' in t else 'mensaje'
        rec = self.buscar(cod) or {}
        s = {'facil': True, 'accion': tipo, 'problemas': [], 'fotos': [], 'novedades': []}
        self.fijar_recinto(s, cod, rec, r)
        tcli = getattr(self._tl_cap, 'tcli', None)
        pr = []
        if tipo == 'incidencia':
            cuerpo = (txt.split(':', 1)[1] if ':' in txt else txt).split(' — ')[0].lower()
            pr = sorted({p_ for k_, p_ in self.APP_INCID if k_ in cuerpo}) or ['otro']
        d = {'codigo': cod, 'recinto': s.get('recinto', ''), 'provincia': s.get('provincia', ''), 'canton': s.get('canton', ''), 'grupo': s.get('grupo', ''),
             'estado_hoja': s.get('estado_hoja', ''), 'chat_id': chat, 'reportante': r.get('nombre', ''), 'cedula': r.get('cedula', ''),
             'telefono': r.get('telefono', ''), 'rol': s.get('rol', ''), 'punto': self._op_hoy(chat, r, cod).get('punto'), 'origen': 'app', 'tipo': tipo,
             'fotos': [foto] if foto else [], 'foto': (foto or {}).get('foto', ''), 'comentario': txt, 'problemas': pr, 'novedades': [],
             'fecha': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(tcli or time.time())), 'estado_reporte': 'completo',
             'terminado': time.strftime('%Y-%m-%d %H:%M:%S'), 'revisado': False, 'remoto': False, 'capacitacion': bool(self.en_capacitacion()),
             'entregado_supervisores': entregado}
        if tcli:
            d['sin_senal'] = True
            d['recibido'] = time.strftime('%Y-%m-%d %H:%M:%S')
        rid = self.agregar_reporte(d, dia=False)
        try:
            self.guardar_dia(next((x_ for x_ in reversed(self._reportes_sin_memo()) if x_.get('id') == rid), None) or d)
        except Exception:
            pass
        if tipo == 'incidencia' and 'seguridad' in pr and not r.get('demo_op'):
            self._incid_seguridad(cod, cuerpo, nombre_propio(r.get('nombre', '')), txt.split(':', 1)[-1].strip(), 'app')
        if tipo == 'incidencia' and not r.get('demo_op'):
            threading.Thread(target=self._app_incid_armonia, args=(chat, r, cod, pr, txt.split(':', 1)[-1].strip()), daemon=True).start()
        self.log(f"APP {tipo.upper()} #{rid}: {cod} por {r.get('nombre', '')} · {txt[:80]}")
        return rid

    def _op_aviso_txt(self, r, s, rid, rep):
        quien = f"{s.get('rol', '')} <b>{nombre_propio(r.get('nombre', ''))}</b> · 📱 {r.get('telefono', '')}"
        cab = f"🏫 <b>{s['codigo']} · {s['recinto']}</b>" + (f" · punto {s['punto']}" if s.get('punto') else '') + f"\n{s.get('canton', '')} · {s.get('grupo', '')}"
        sn = lambda v, si, no: si if v == 'si' else no if v == 'no' else '—'
        if s['accion'] == 'camino':
            tit = f"⚠️ <b>PROBLEMA EN EL CAMINO</b> · {rep.get('camino_txt', '')}"
            det = (f"\n🚗 Va hacia su recinto (salió {rep['traslado_inicio'][11:16]})" if rep.get('traslado_inicio') else '') \
                + (f" · km {rep['km_ruta']} de su ruta" if rep.get('km_ruta') else '') \
                + (f"\n📍 Dónde: {rep['mapa']}" if rep.get('mapa') else '') + (f"\n💬 {s['comentario'][:200]}" if s.get('comentario') else '')
        elif s['accion'] == 'llegada':
            if rep.get('llegada') == 'no':
                tit = '⛔ <b>NO PUDO LLEGAR AL RECINTO</b>'
                det = (f"\n⚠️ {rep['llegada_problemas_txt']}" if rep.get('llegada_problemas_txt') else '')
            elif rep.get('escuela_abierta') == 'no':
                tit = '🔒 <b>ESCUELA CERRADA</b> · el operador llegó y NO está abierta'
                det = '\n👉 Comuníquese con el operador y con el encargado de la escuela.'
            else:
                tit = '📍 <b>LLEGÓ AL RECINTO</b> · ' + ('✅ PUNTO OPERATIVO' if rep.get('punto_operativo') else '⚠️ CON NOVEDADES')
                det = (f"\n🚪 Acceso: {sn(rep.get('acceso'), 'fácil', '⛔ DIFÍCIL')} · 🌊 Inundación: {sn(rep.get('inundacion_sn'), '⚠️ SÍ', 'no')}"
                       f"\n💡 Corte en el sector: {sn(rep.get('corte_sector'), '⚠️ SÍ', 'no')} · Luz en la escuela: {sn(rep.get('luz'), 'sí', '⛔ NO')}"
                       f"\n🖥️ Equipos: {sn(rep.get('equipos'), 'prendidos', 'apagados')}"
                       + (f" → {sn(rep.get('equipos_prendieron'), 'ya prendieron', '⛔ NO prenden')}" if rep.get('equipos') == 'no' else '')
                       + f"\n🪖 Foto con militares: {'sí 📷' if rep.get('foto_militares') else '—'}"
                       + ((f"\n📦 Kit: {sn(rep.get('kit'), 'recibido', '⛔ NO lo recibió')}"
                           f" · 📡 CNT: {({'si': 'prendido', 'prendio': 'prendió (estaba apagado)', 'no': '⛔ NO prende'}).get(rep.get('cnt_equipo'), '—')}"
                           f"\n🧵 Fibra: {({'bien': 'PON verde (bien)', 'pon_parpadea': '⚠️ PON parpadea', 'roja': '⛔ LOS roja', 'danada': '⛔ cable dañado', 'nose': 'no sabe'}).get(rep.get('fibra'), '—')}"
                           f" · 🌐 IP: {({'2': '✅ tiene las 2', '1': '⚠️ solo 1', '0': '⛔ ninguna'}).get(rep.get('ips'), '—')}"
                           + (f" → {rep['ip_motivo_txt']}" if rep.get('ip_motivo_txt') else '') + (f" ({rep['ip_detalle']})" if rep.get('ip_detalle') else ''))
                          if rep.get('ips') or rep.get('kit') else ''))
            if rep.get('traslado_inicio'):
                det += f"\n🚗 Salió {rep['traslado_inicio'][11:16]}" + (f" · {rep.get('traslado_km')} km" if rep.get('traslado_km') else '')
            if s.get('comentario'):
                det += f"\n💬 {s['comentario'][:200]}"
        else:
            bien = rep['test_msg'] in ('ok', 'ya')
            tit = f"📶 <b>PRUEBA {rep['prueba_n']}</b>{' (repetición)' if rep.get('repeticion') else ''} · {'✅ BIEN' if bien else '❌ CON PROBLEMA'}"
            if rep.get('dup_de'):
                tit = (f"📶 <b>PRUEBA {rep['prueba_n']}</b> · 🔁 {'también la hizo' if rep.get('dup_tipo') == 'tambien' else 'repetida'} (ya la había hecho "
                       f"{rep.get('dup_de_quien', '')} a las {rep.get('dup_de_hora', '')}) · no cuenta otra vez" + ('' if bien else ' · ℹ️ no se marca como falla'))
            det = (f"\n🖥️ {re.sub(r'^\S+\s', '', dict(self.OP_PANTALLA).get(rep['test_msg'], ''))}"
                   + (f"\n🔎 {rep['causa_cx_txt']}" if rep.get('causa_cx_txt') else '')
                   + (f"\n🕒 Le tocaba {rep['hora_programada']}" + (f" (pedida por {rep['pedida_por']})" if rep.get('pedida_por') else '')
                      + f" · la hizo {rep['fecha'][11:16]} (<b>{rep['atraso_txt']}</b>)" if rep.get('hora_programada') else f"\n🕒 {rep['fecha'][11:16]}")
                   + f" · se demoró {rep['duracion_seg'] // 60} min {rep['duracion_seg'] % 60} s"
                   + ('\n⚠️ El monitoreo decía ' + ('CAÍDO' if (rep.get('estado_hoja') or '').upper() == 'FALLO' else 'ACTIVO') if rep.get('coincide_hoja') is False else ''))
        return f"{tit}\n{cab}\n👤 {quien}{det}\n🧾 Reporte #{rid} · {time.strftime('%H:%M')}"

    def _op_avisar(self, chat, r, s, rid, rep):
        aviso = self._op_aviso_txt(r, s, rid, rep)
        if s.get('t_cli'):
            aviso = self._tcli_txt(s) + '\n' + aviso
        if r.get('demo_op'):
            aviso = '🧪 <b>ASÍ LE LLEGA AL SUPERVISOR</b> (prueba, no se envió a nadie):\n\n' + aviso
            ok = self.enviar_foto(chat, self.d_fotos / rep['foto'], aviso) if rep.get('foto') else self.enviar(chat, aviso) is not None
            return 1 if ok else 0
        dest = self.destinatarios(rep, chat)
        fallo = []
        for a in dest:
            ok = self.enviar_foto(a, self.d_fotos / rep['foto'], aviso) if rep.get('foto') else self.enviar(a, aviso) is not None
            if not ok:
                fallo.append(a)
        if fallo:
            self.encolar_aviso(fallo, aviso, rep.get('foto', ''), rid, chat)
        return len(dest) - len(fallo)

    def _op_terminar(self, chat, r, s):
        try:
            rid, rep = self._op_guardar(chat, r, s)
        except Exception as e:
            self.log(f'ERROR guardando reporte operador fácil {chat}: {e!r}')
            return self.enviar(chat, '⚠️ No se pudo guardar. Espere un momento e intente otra vez. Si se repite, llame a su supervisor.', self._op_teclado(chat, r))
        self.sesiones.pop(chat, None)
        try:
            n = self._op_avisar(chat, r, s, rid, rep)
        except Exception as e:
            self.log(f'ERROR avisando reporte operador fácil #{rid}: {e!r}')
            n = 0
        if s['accion'] == 'camino':
            msg = '📨 <b>Gracias. Su supervisor ya sabe del problema en el camino.</b>\n\n🙏 Cuídese. Si puede seguir, continúe; si no, llame a su supervisor.'
        elif s['accion'] == 'llegada':
            if rep.get('llegada') == 'no':
                msg = '📨 <b>Listo.</b> Su supervisor ya sabe que no pudo llegar.\n\n📞 <b>Por favor comuníquese con su supervisor o administrador.</b>'
            elif rep.get('escuela_abierta') == 'no':
                msg = ('🔒 <b>Escuela cerrada: ya se avisó</b> a su supervisor de grupo y al supervisor general.\n\n'
                       '📞 <b>Por favor comuníquese con su supervisor o administrador.</b>\n\n' + self._op_supervisor_txt(r))
            elif rep.get('punto_operativo'):
                msg = ('✅ <b>¡Listo! Punto operativo.</b> Llegada registrada a las ' + time.strftime('%H:%M', time.localtime(s.get('t_cli') or time.time())) + '.\n\n'
                       '⏸️ Ahora no tiene que hacer nada hasta la <b>prueba de conexión 1</b>.'
                       + ('\n\n📡 Ya puede <b>detener</b> la ubicación en tiempo real.' if (self.recorrido(chat) or {}).get('vivo') else ''))
            else:
                msg = '⚠️ <b>Llegada registrada con novedades.</b> Su supervisor ya fue avisado y le dirá qué hacer.'
        else:
            bien = rep['test_msg'] in ('ok', 'ya')
            msg = (f"✅ <b>¡Listo! Prueba {rep['prueba_n']} guardada</b>" + (f" ({rep['atraso_txt']})" if rep.get('atraso_txt') else '') + '.' if bien else
                   f"📨 <b>Prueba {rep['prueba_n']} guardada.</b> Su supervisor ya fue avisado.\n\n"
                   "💡 Si puede: apague el equipo, espere <b>30 segundos</b>, préndalo otra vez y repita la prueba.")
        msg += '\n📣 ' + ('Su supervisor ya recibió el aviso.' if n else 'El aviso queda guardado en el sistema.')
        if s['accion'] == 'llegada' and rep.get('llegada') == 'si':
            tarjeta = 'llego_bien' if rep.get('punto_operativo') else 'cerrada' if rep.get('escuela_abierta') == 'no' else None
            if tarjeta:
                self._op_tarjeta(chat, tarjeta, msg, corto=re.sub('<[^>]+>', '', self._op_supervisor_txt(r)).replace('\n\n', '\n')[:900] if tarjeta == 'cerrada' else '')
                return self.op_menu(chat, r)
        return self.op_menu(chat, r, msg)

    # ---------------------------------------------------------------- foto (cámara en vivo o clip)
    def _op_foto_lista(self, chat, s, nombre, origen):
        para = s.get('nonce_sec') or s['paso'].split('_', 1)[1]
        s.pop('nonce', None)
        s.setdefault('fotos', []).append({'parte': para, 'foto': nombre, 'hora': time.strftime('%H:%M:%S'), 'origen': origen,
                                          'lat': s.get('lat'), 'lon': s.get('lon'), 'distancia_m': s.get('distancia_m')})
        r = self.registros().get(str(chat), {})
        if para == 'llegada':
            return self._op_preguntar(chat, s, self.OP_CHECK[0][0])
        if para == 'militares':
            return self._op_equipos(chat, s)
        if para in ('punto', 'camino'):
            return self._op_terminar(chat, r, s)
        try:
            self.revisar_foto_test(chat, s, nombre)
        except Exception:
            pass
        if s.get('test_msg') in ('sin', 'lento'):
            s['paso'] = 'op_equipo'
            return self._op_tarjeta(chat, 'falla', '🔎 ¿Cómo está el <b>equipo</b>?', self._op_inline(self.OP_EQUIPO, 'eq'))
        return self._op_terminar(chat, r, s)

    _info_camara_facil = info_camara

    def info_camara(self, init_data, nonce):
        inf, err = self._info_camara_facil(init_data, nonce)
        if inf:
            s = self.sesiones.get(inf['chat']) or {}
            if s.get('facil'):
                inf['seccion'] = {'llegada': 'LLEGADA', 'militares': 'ENTREGA DEL EQUIPO (MILITARES)', 'punto': 'PUNTO OPERATIVO', 'camino': 'PROBLEMA EN EL CAMINO'}.get(
                    s.get('nonce_sec'), f"PRUEBA DE CONEXIÓN {s.get('prueba_n')}")
        return inf, err

    _foto_camara_facil = foto_camara

    def foto_camara(self, init_data, nonce, datos, meta=None):
        inf, err = self.info_camara(init_data, nonce)
        if err:
            return err
        s = self.sesiones.get(inf['chat']) or {}
        if not s.get('facil'):
            return self._foto_camara_facil(init_data, nonce, datos, meta)
        chat = inf['chat']
        if not datos or len(datos) < 15000:
            return 'La foto llegó vacía o muy pequeña. Tómela otra vez.'
        if datos[:3] != b'\xff\xd8\xff':
            return 'Formato de foto no válido.'
        sec = s['nonce_sec']
        nombre = f"{time.strftime('%Y-%m-%d')}/{time.strftime('%Y%m%d_%H%M%S')}_{s['codigo']}_{sec}_{chat}.jpg"
        ruta = self.d_fotos / nombre
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_bytes(datos)
        rep_ = self.foto_repetida({}, nombre, s, chat, parecido=False)
        if rep_:
            return re.sub('<[^>]+>', '', rep_)
        self.log(f"FOTO CÁMARA (operador fácil) {chat} ({s['codigo']}, {sec})")
        threading.Thread(target=self._op_foto_lista, args=(chat, s, nombre, 'camara'), daemon=True).start()
        return None

    # ---------------------------------------------------------------- llamar / ayuda
    def _op_supervisor_txt(self, r):
        cods = self._op_cods(r)
        gr = (self.buscar(cods[0]) or {}).get('grupo', '') if cods else ''
        sup = []
        try:
            for p_ in (self.personal.lista() if self.personal else []):
                if p_.get('rol') in ('supervisor', 'responsable') and gr and p_.get('grupo') == gr and not p_.get('inactivo'):
                    sup.append(f"👤 <b>{nombre_propio(p_.get('nombre', ''))}</b>\n📞 {p_.get('celular', '')}")
        except Exception:
            pass
        return ('📞 <b>Su supervisor</b>' + (f" ({gr})" if gr else '') + ':\n\n' + ('\n\n'.join(sup) if sup else 'No está registrado en la lista. Pregunte en la Delegación.')
                + '\n\n<i>Toque el número para llamar.</i>')

    def _op_ayuda_txt(self):
        h = self.horas_pruebas()
        return ("❓ <b>¿Cómo se usa?</b>\n\nSiempre toque el <b>botón grande de abajo</b>: el bot le dice qué toca.\n\n"
                "1️⃣ Al llegar: <b>📍 YA ESTOY EN MI RECINTO</b> (se revisa la ubicación).\n"
                "2️⃣ Preguntas de Sí o No: escuela abierta, kit (foto con el militar), inundación, energía, equipo de CNT (foto), fibra, y armar los equipos con la foto de las 2 IP.\n"
                "3️⃣ <b>Pruebas de conexión 1, 2 y 3</b>: cuando las <b>activen</b> (le llega un mensaje: «REALICE LA PRUEBA… AHORA»).\n\n"
                "📷 <b>Si no abre la cámara:</b> Ajustes del teléfono › Aplicaciones › Telegram › Permisos › Cámara › Permitir.\n"
                "📍 <b>Si no toma la ubicación:</b> encienda el GPS (Ubicación) del teléfono.\n"
                "⚠️ <b>En el camino</b>, si hay inundación, difícil acceso o corte de luz: toque <b>⚠️ AVISAR PROBLEMA EN EL CAMINO</b>.\n"
                "🎤 En cualquier momento puede mandar un <b>audio</b>: le llega a su supervisor.\n\n"
                "Si tiene dudas, toque <b>📞 Mi supervisor</b>.")

    # ---------------------------------------------------------------- 📢 el supervisor pide una prueba
    def _sup_pedir(self, chat, r):
        hechas = {o['n'] for o in self.ordenes_hoy()}
        sig_extra = max([3] + [o['n'] for o in self.ordenes_hoy()]) + 1
        filas = [[{'text': ('✅ ' if n in hechas else '') + f'📶 Prueba {n}', 'callback_data': f'op:ped:{n}'}] for n in (1, 2, 3)]
        filas.append([{'text': f'➕ Prueba extra ({sig_extra})', 'callback_data': f'op:ped:{sig_extra}'}])
        ab_ = self.test_abierto()
        if ab_:
            filas.insert(0, [{'text': f"🛑 TERMINAR el test {ab_['n']} (abierto desde {ab_.get('hora')})", 'callback_data': 'op:ped:fin'}])
        alc = (f"tu grupo ({r.get('grupo_sup')})" if r.get('grupo_sup') else 'TODOS los operadores de Guayas')
        return self.enviar(chat, f"📢 <b>Pedir prueba de conexión</b>\n\n¿Qué prueba deben hacer AHORA? Le llega un mensaje a {alc}."
                           + (f"\n\n🟢 El <b>test {ab_['n']}</b> está ABIERTO. Si pide otro, el {ab_['n']} se cierra." if ab_ else ''), inline=filas)

    def _sup_enviar_orden(self, chat, r, n):
        grupos = [g for g in str(r.get('grupo_sup') or '').split(' / ') if g]
        hora = time.strftime('%H:%M')
        quien = nombre_propio(r.get('nombre', ''))
        with self.lock:
            d = self.leer_json(self._f_ordenes(), {})
            if d.get('dia') != time.strftime('%Y-%m-%d'):
                d = {'dia': time.strftime('%Y-%m-%d'), 'l': []}
            d['l'].append({'n': n, 'hora': hora, 'por': quien, 'chat': chat, 'grupos': grupos, 'ens': self._ensayo_id()})
            self.guardar_json(self._f_ordenes(), d)
        env = 0
        for k, v in list(self.registros().items()):
            if not self.es_op_facil(v) or v.get('demo_op'):
                continue
            cods = self._op_cods(v)
            gr = (self.buscar(cods[0]) or {}).get('grupo', '') if cods else ''
            if grupos and gr not in grupos:
                continue
            est = self._op_hoy(int(k), v)
            if n in est['pruebas']:
                continue
            self.enviar(int(k), f"📢 <b>Su supervisor {quien} pide:</b>\n\n📶 <b>REALICE LA PRUEBA DE CONEXIÓN {n} AHORA</b> ({hora})\n\n"
                                + ("👇 Toque el botón <b>📶 PRUEBA DE CONEXIÓN " + str(n) + "</b>." if self._op_llego(est) else
                                   "⚠️ Primero registre su llegada: toque <b>📍 LLEGUÉ A MI RECINTO</b>."),
                        self._op_teclado(int(k), v, est) if (self.app_publica() and not self.app_url()) else
                        {'keyboard': [[{'text': self.OP_PRUEBA.format(n=n) if self._op_llego(est) else self.OP_LLEGUE}], [{'text': self.OP_MENU}]],
                         'resize_keyboard': True, 'is_persistent': True})
            env += 1
        self.log(f"ORDEN prueba {n} por {quien} ({', '.join(grupos) or 'todos'}): {env} operador(es)")
        return env

    # ---------------------------------------------------------------- 🧪 probar como operador (supervisor / admin)
    def _demo_entrar(self, chat, r):
        cod = ''
        grs = [g for g in str(r.get('grupo_sup') or '').split(' / ') if g]
        try:
            for p_ in (self.personal.lista() if self.personal else []):
                if p_.get('rol') in ('operador', 'asistente') and p_.get('codigo') and (not grs or p_.get('grupo') in grs) and self.buscar(p_['codigo']):
                    cod = p_['codigo']
                    break
        except Exception:
            pass
        cod = cod or next((c for c in (r.get('recintos') or []) if self.buscar(c)), '')
        if not cod:
            return self.enviar(chat, '⚠️ No encontré una escuela para la prueba.')
        regs = self.registros()
        x = regs.get(str(chat), {})
        x['demo_op'] = cod
        self.guardar_registros(regs)
        self.__dict__.setdefault('_demo_reps', {})[str(chat)] = []
        try:
            f = self._f_rec()
            with self.lock:
                d = self.leer_json(f, {})
                d.pop(str(chat), None)
                self.guardar_json(f, d)
            f = self.d_rep / 'op_guias.json'
            with self.lock:
                d = self.leer_json(f, {})
                d.get('v', {}).pop(str(chat), None)
                self.guardar_json(f, d)
        except Exception:
            pass
        self.log(f"PRUEBA COMO OPERADOR: {chat} ({x.get('nombre', '')}) con la escuela {cod}")
        if self.app_publica() and not self.app_url():
            return self.op_menu(chat, x, f"🧪 <b>Ahora es un OPERADOR</b> de la escuela <b>{cod}</b> (prueba: no se guarda nada).\n"
                                         f"👇 Toque <b>{self.OP_APP}</b>. Para volver a su menú: dentro de la app, <b>🚪 SALIR DE LA PRUEBA</b>.")
        return self.op_menu(chat, x, f"🧪 <b>Ahora ve el bot como un OPERADOR</b> de la escuela <b>{cod}</b>.\n"
                                     "• La ubicación se acepta desde cualquier lugar.\n• No se guarda nada ni se avisa a nadie: los avisos al supervisor le llegan a usted.\n"
                                     f"• Para volver a su menú toque <b>{self.OP_SALIR_PRUEBA}</b>.")

    def _demo_salir(self, chat):
        regs = self.registros()
        x = regs.get(str(chat), {})
        x.pop('demo_op', None)
        x.pop('demo_sup', None)
        self.guardar_registros(regs)
        self.__dict__.setdefault('_sup_cache', {}).pop(chat, None)
        self.sesiones.pop(chat, None)
        self.__dict__.setdefault('_demo_reps', {}).pop(str(chat), None)
        return self.enviar(chat, '✅ <b>Salió de la prueba.</b> Volvió a su menú de siempre.', self.teclado_menu(chat))

    # ---------------------------------------------------------------- el que atiende todo
    _procesar_facil = procesar

    def procesar(self, u):
        if 'edited_message' in u:                       # solo sirve para la ubicación en tiempo real
            try:
                m = u['edited_message']
                chat = (m.get('chat') or {}).get('id')
                r = self.registros().get(str(chat), {})
                if m.get('location') and self.es_op_facil(r) and self._op_viaje_activo(self._op_hoy(chat, r)):
                    self._op_viaje_punto(chat, r, m, vivo=True)
            except Exception as e:
                self.log(f'ERROR ubicación en tiempo real: {e!r}')
            return None
        try:
            return self._op_procesar(u)
        except Exception as e:
            self.log(f'ERROR operador fácil: {e!r}')
            return self._procesar_facil(u)

    def _op_procesar(self, u):
        q = u.get('callback_query')
        m = u.get('message') or {}
        chat = (q['message']['chat']['id'] if q else (m.get('chat') or {}).get('id'))
        if not chat or (not q and (m.get('chat') or {}).get('type', 'private') != 'private'):
            return self._procesar_facil(u)
        r = self.registros().get(str(chat), {})
        try:
            activo = self.jornada_info() if self.jornada_info else True
        except Exception:
            activo = True
        txt0 = str(m.get('text') or '').strip()
        if not q and txt0.lower().lstrip('/').strip() in ('reiniciar', 'actualizar', 'reset', '🔄 reiniciar'):
            # palabra de rescate: borra lo que estaba a medias y manda el teclado nuevo (con las mejoras)
            self.sesiones.pop(chat, None)
            self.log(f'🔄 {chat} pidió REINICIAR (sesión borrada, teclado nuevo)')
            if activo or self._es_autoridad_update(u) or r.get('demo_op') or r.get('demo_sup'):
              self.enviar(chat, "🔄 <b>Listo, se reinició.</b> Ya tiene el menú actualizado 👇\n"
                              "Si tenía la app abierta, ciérrela y vuelva a abrirla con el botón azul.")
            m['text'] = '/start'                # sigue como un /start normal (operador, asistente o supervisor)
            return self._op_procesar(u)
        if self.es_jefe(r) and not r.get('demo_op') and (txt0 == self.BOTON_PROBAR or txt0.lower() == '/probar'):
            return self._demo_entrar(chat, r)
        if (r.get('demo_op') or r.get('demo_sup')) and (txt0 == self.OP_SALIR_PRUEBA or txt0.lower() in ('/salir_prueba', '/fin_prueba', '/salir')):
            return self._demo_salir(chat)
        if (self.es_jefe(r) and not r.get('demo_op') and not getattr(self._tl_cap, 'solo_app', False) and self.app_publica() and self.sup_datos
                and txt0.lower() in ('/start', '/menu', 'menu', 'menú', '🏠 panel', '/panel', 'ayuda', '/ayuda', 'ℹ️ ayuda', 'hola', 'inicio')):
            # supervisores: /start lleva SIEMPRE al panel nuevo (no al panel viejo de mensajes)
            return self.enviar(chat, f"👋 Hola, <b>{nombre_propio(r.get('nombre', '')).split(' ')[0] if r.get('nombre') else ''}</b>.\n"
                                     f"👇 Toque <b>{self.SUP_BOTON}</b>: ahí está todo (escuelas, enlaces caídos, tests, tickets y ☰ más opciones).",
                               self.teclado_menu(chat))
        if r.get('demo_op'):
            activo = True                      # la prueba funciona en cualquier modo
        elif self.es_jefe(r) and activo:
            txt = str(m.get('text') or '').strip()
            s_m = self.sesiones.get(chat) or {}
            if s_m.get('paso') == 'motivo_test' and txt and not txt.startswith('/') and not m.get('contact'):
                self.sesiones.pop(chat, None)                           # ✍️ el texto es el motivo del test
                if self.puede_pedir(r) and self._jornada_modo():
                    return self.enviar(chat, self._orden_prueba(chat, r, int(s_m.get('n') or 1), None, motivo=txt), self.teclado_menu(chat))
            if txt == self.BOTON_PEDIR or txt.lower() == '/pedir':
                if not self.puede_pedir(r):
                    return self.enviar(chat, '⛔ Solo el <b>supervisor general</b> o el <b>administrador</b> pueden pedir las pruebas de conexión.', self.teclado_menu(chat))
                if not self._jornada_modo():
                    return self.enviar(chat, self.SIN_JORNADA_TXT, self.teclado_menu(chat))
                return self._sup_pedir(chat, r)
            if q and str(q.get('data', '')).startswith('op:ped:'):
                try:
                    self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
                except Exception:
                    pass
                if q['data'] == 'op:ped:fin':
                    if not self.puede_pedir(r):
                        return self.editar(chat, q['message']['message_id'], '⛔ Sin permiso.')
                    return self.editar(chat, q['message']['message_id'], self.terminar_test(nombre_propio(r.get('nombre', ''))))
                sm_ = q['data'].split(':')[2] == 'sm'                  # «⏭️ Sin motivo»
                n = int(q['data'].split(':')[3 if sm_ else 2])
                if not self.puede_pedir(r):
                    return self.editar(chat, q['message']['message_id'], '⛔ Solo el <b>supervisor general</b> o el <b>administrador</b> pueden pedir las pruebas de conexión.')
                if self.alarma_activa() and not sm_:                   # ✍️ primero el motivo (opcional)
                    self.sesiones[chat] = {'paso': 'motivo_test', 'n': n, 'inicio': time.time()}
                    return self.editar(chat, q['message']['message_id'], f'✍️ <b>Escriba el motivo</b> del test {n} (máx. 120 letras) o toque <b>⏭️ Sin motivo</b>.',
                                       inline=[[{'text': '⏭️ Sin motivo', 'callback_data': f'op:ped:sm:{n}'}]])
                self.sesiones.pop(chat, None)
                return self.editar(chat, q['message']['message_id'], self._orden_prueba(chat, r, n))
            return self._procesar_facil(u)
        if not self.es_op_facil(r) or not activo:
            return self._procesar_facil(u)          # modo normal: el bot está en pausa (lo responde la cadena de siempre)
        s = self.sesiones.get(chat) or {}
        if q:
            data = q.get('data', '')
            if not data.startswith('op:'):
                return self._procesar_facil(u)
            try:
                self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
            except Exception:
                pass
            self.__dict__.setdefault('actividad', {})[chat] = time.time()
            return self._op_boton(chat, r, s, q['message']['message_id'], data.split(':'))
        txt = str(m.get('text') or '').strip()
        if m.get('contact') or txt.lower() in ('/salir', 'salir', '🚪 salir'):
            return self._procesar_facil(u)
        self.__dict__.setdefault('actividad', {})[chat] = time.time()     # el operador no se desconecta solo entre prueba y prueba
        loc = m.get('location')
        if loc and s.get('paso') not in ('op_ubic', 'op_cam_ubic'):
            est = self._op_hoy(chat, r)
            if self._op_viaje_activo(est):
                return self._op_viaje_punto(chat, r, m, vivo=bool(loc.get('live_period')))
            que, _ = self._op_siguiente(est)
            if que in ('llegada', 'salgo', 'reabrio'):
                return self.op_llegada(chat, r, ubic=m)
            if loc.get('live_period'):
                return None
        tl = txt.lower()
        if txt in (self.OP_MENU, self.OP_VOLVER, self.OP_LISTO) or tl in ('/start', '/menu', 'menu', 'menú', 'inicio', 'cancelar', '/cancelar', '🏠 panel'):
            return self.op_menu(chat, r)
        if txt == self.OP_LLAMAR:
            return self.enviar(chat, self._op_supervisor_txt(r), self._op_teclado(chat, r))
        if txt == self.OP_AYUDA or tl in ('/ayuda', 'ayuda'):
            self._op_guia(chat, 'dia', '🗓️ Su día paso a paso 👆', forzar=True)
            return self.enviar(chat, self._op_ayuda_txt(), self._op_teclado(chat, r))
        if txt in (self.OP_SALGO, '🚗 SALGO PARA MI RECINTO', self.OP_SALGO_REC):   # 🚫 botón viejo que quedó en el teléfono: se cambia el menú
            return self.enviar(chat, "🆕 <b>El menú cambió</b>: ya no hace falta «Iniciar mi día».\n"
                                     "👇 Cuando llegue a su recinto toque <b>📍 YA ESTOY EN MI RECINTO</b> (o abra la app con el botón azul).",
                               self.teclado_menu(chat))
        if txt in (self.OP_LLEGUE, self.OP_YAESTOY, self.OP_REABRIO, '📍 Ya estoy en mi recinto'):
            return self.op_llegada(chat, r)
        if txt == self.OP_CAMINO:
            return self.op_camino(chat, r)
        mm = re.match(r'^(?:📶 PRUEBA DE CONEXIÓN|🔁 REPETIR LA PRUEBA) (\d{1,2})$', txt)
        if mm:
            return self.op_prueba(chat, r, int(mm.group(1)))
        paso = s.get('paso', '')
        if m.get('voice') and paso not in ('op_otro', 'op_cam_otro'):
            return self._op_audio(chat, r, m)
        if not s.get('facil'):
            if loc or m.get('photo') or txt:
                return self.op_menu(chat, r, '👇 <b>Use los botones de abajo.</b>\n🎤 También puede mandar un <b>audio</b> a su supervisor.')
            return None
        if paso == 'op_cam_ubic':
            if not loc:
                return self.enviar(chat, f'👇 Toque el botón <b>{self.OP_UBIC}</b>.')
            s.update(lat=loc['latitude'], lon=loc['longitude'], precision_m=loc.get('horizontal_accuracy'))
            self.enviar(chat, '✅ Lugar marcado.', {'remove_keyboard': True})
            return self._op_camino_siguiente(chat, r, s)
        if paso == 'op_cam_otro':
            if m.get('voice'):
                try:
                    nombre = f"{time.strftime('%Y-%m-%d')}/{time.strftime('%Y%m%d_%H%M%S')}_{s['codigo']}_audio_{chat}.ogg"
                    self.bajar_foto(m['voice']['file_id'], nombre)
                    s.update(audio=nombre, comentario='(mandó un audio)')
                except Exception:
                    s['comentario'] = '(mandó un audio que no se pudo bajar)'
            elif txt:
                s['comentario'] = txt[:400]
            else:
                return self.enviar(chat, '✍️ Escriba en pocas palabras qué pasa, o mande un <b>audio</b> 🎤.')
            return self._op_camino_siguiente(chat, r, s)
        if txt == self.OP_NOLLEGO and s.get('accion') == 'llegada':
            s.update(llegada='no', paso='op_prob_tipo', no_llego=True)
            return self._op_tarjeta(chat, 'nollego', '⛔ ¿Por qué <b>no puede llegar</b>?', self._op_inline(self.OP_PROBLEMAS, 'pt'))
        if paso == 'op_ubic':
            self._tl.op, self._tl.op_llegada = True, s.get('accion') == 'llegada'
            try:
                if not loc:
                    return self.enviar(chat, f'👇 Toque el botón <b>{self.OP_UBIC}</b>.', self.teclado_ubicacion())
                if r.get('demo_op'):           # 🧪 prueba: se acepta la ubicación sin revisar la distancia
                    s.update(lat=loc['latitude'], lon=loc['longitude'], precision_m=loc.get('horizontal_accuracy'), distancia_m=None, capacitacion=False,
                             ubic_ts=time.time())
                    self.enviar(chat, '🧪 <i>Prueba: ubicación aceptada sin revisar la distancia. Al operador real solo le acepta a 300 m o menos.</i>')
                elif not self.validar_ubicacion(chat, r, s, m):
                    return None
            finally:
                self._tl.op = self._tl.op_llegada = False
            d = s.get('distancia_m')
            self.enviar(chat, ('🏠 <b>Modo casa</b>: puede probar desde donde esté (se guardó su ubicación) · 🧰 modo pruebas.' if s.get('capacitacion') and s.get('lugar_pruebas') == 'casa' else
                               '✅ Ubicación correcta: está <b>en el CPE</b> · 🧰 modo pruebas.' if s.get('capacitacion') and s.get('lugar_pruebas') == 'cpe' else
                               f'✅ Ubicación correcta: está <b>en su recinto</b> ({d} m) · 🧰 modo pruebas.' if s.get('capacitacion') else
                               f"✅ Ubicación correcta: está en el recinto ({d} m)." + (f" 📍 Marcó {etq_ref(s.get('punto_ref'), s.get('contingencia'))}." if s.get('contingencia') and s.get('punto_ref') else '') if d is not None else
                               '✅ Ubicación recibida. ⚠️ El recinto no tiene coordenadas: quedará <b>sin verificar</b>.'), {'remove_keyboard': True})
            return self._op_pedir_foto(chat, s, 'llegada') if s['accion'] == 'llegada' else self._op_pantalla(chat, s)
        if paso.startswith('foto:sec_'):
            if not m.get('photo'):
                return self.enviar(chat, '📷 Falta la <b>foto</b>. Siga los pasos de arriba, o toque ↩️ Volver.')
            if m.get('forward_origin') or m.get('forward_date'):
                return self.enviar(chat, self.rechazo('la foto es <b>reenviada</b>.', 'tome una foto <b>nueva</b> ahora con la cámara.'))
            if time.time() - s.get('foto_desde', 0) > max(300, self.foto_max_seg() * 3):
                self.sesiones.pop(chat, None)
                return self.enviar(chat, '⏱️ Pasó mucho tiempo. Toque otra vez el botón para empezar de nuevo.', self._op_teclado(chat, r))
            mejor = m['photo'][-1]
            para = paso.split('_', 1)[1]
            nombre = f"{time.strftime('%Y-%m-%d')}/{time.strftime('%Y%m%d_%H%M%S')}_{s['codigo']}_{para}_{chat}.jpg"
            try:
                self.bajar_foto(mejor['file_id'], nombre)
            except Exception as e:
                self.log(f'ERROR bajando foto operador fácil {chat}: {e!r}')
                return self.enviar(chat, '⚠️ No se pudo recibir la foto. Envíela otra vez.')
            rep_ = self.foto_repetida(mejor, nombre, s, chat)
            if rep_:
                return self.enviar(chat, rep_)
            s['nonce_sec'] = para
            return self._op_foto_lista(chat, s, nombre, 'clip')
        if paso == 'op_otro':
            if m.get('voice'):
                try:
                    nombre = f"{time.strftime('%Y-%m-%d')}/{time.strftime('%Y%m%d_%H%M%S')}_{s['codigo']}_audio_{chat}.ogg"
                    self.bajar_foto(m['voice']['file_id'], nombre)
                    s.update(audio=nombre, comentario='(mandó un audio)')
                except Exception:
                    s['comentario'] = '(mandó un audio que no se pudo bajar)'
            elif txt:
                s['comentario'] = txt[:400]
            else:
                return self.enviar(chat, '✍️ Escriba en pocas palabras qué pasó, o mande un <b>audio</b> 🎤.')
            return self._op_terminar(chat, r, s)
        return self.enviar(chat, '👆 Responda tocando uno de los botones de arriba, o toque ↩️ Volver.', {'keyboard': [[{'text': self.OP_VOLVER}]], 'resize_keyboard': True})

    def _op_boton(self, chat, r, s, msg, p):
        k = p[2] if len(p) > 2 else ''
        if p[1] == 'esc':
            self.editar(chat, msg, f'🏫 Recinto: <b>{k}</b>')
            return self.op_llegada(chat, r, k)
        if p[1] == 'dst':
            return self._op_destino(chat, r, 'cpe' if k == 'cpe' else 'recinto')
        if p[1] in ('cer', 'igual'):
            return self._op_cerca(chat, r, p[1], k)
        if not s.get('facil'):
            self.editar(chat, msg, '⌛ Este botón ya no está activo.')
            return self.op_menu(chat, r)
        if p[1] == 'clip':
            s['clip_ok'] = {k: True}
            self.editar(chat, msg, '📎 Enviará la foto con el clip')
            return self._op_pedir_foto(chat, s, k)
        if p[1] == 'ck' and len(p) == 4 and s.get('paso') == 'op_chk_' + p[2]:
            pregunta = next((t for kk, t, o in self.OP_CHECK if kk == p[2]), '')
            self.editar(chat, msg, re.sub('<[^>]+>', '', pregunta) + ' → <b>' + dict(next(o for kk, t, o in self.OP_CHECK if kk == p[2])).get(p[3], p[3]) + '</b>')
            return self._op_check(chat, r, s, p[2], p[3])
        if p[1] == 'atras':
            orden = [x[0] for x in self.OP_CHECK]
            self.editar(chat, msg, '↩️ Volvemos a la pregunta anterior')
            if k in orden and orden.index(k) > 0:
                return self._op_preguntar(chat, s, orden[orden.index(k) - 1])
            if k == 'equipos':
                return self._op_preguntar(chat, s, orden[1])
            if k == 'luz':
                return self._op_equipos(chat, s)
            return None
        if p[1] == 'cam' and s.get('paso') == 'op_cam_tipo':
            s['camino_tipo'] = k
            self.editar(chat, msg, '⚠️ ' + dict(self.OP_CAMINO_TIPOS).get(k, k))
            return self._op_camino_ubic(chat, r, s)
        if p[1] == 'fsim' and len(p) > 2 and s.get('paso', '') == 'foto:sec_' + p[2] and self.fotos_sim():
            f_ = self._foto_simulada(chat, s.get('codigo', ''), p[2])
            self.log(f"FOTO SIMULADA {chat} ({s.get('codigo', '')}, {p[2]}) · modo pruebas")
            return self._op_foto_lista(chat, s, f_['foto'], 'simulada')
        if p[1] == 'camf' and s.get('paso', '').startswith('foto:sec_camino'):
            self.editar(chat, msg, '⏭️ Sin foto')
            return self._op_terminar(chat, r, s)
        if p[1] == 'eqp' and s.get('paso') == 'op_equipos':
            s['equipos'] = k
            self.editar(chat, msg, '🖥️ Equipos: <b>' + ('PRENDIDOS' if k == 'si' else 'APAGADOS') + '</b>')
            if k == 'no':
                s['paso'] = 'op_prender'
                return self._op_tarjeta(chat, 'prender', '🔌 <b>Préndalos ahora</b> (botón de encendido) y espere un momento.\n\n¿Ya <b>prendieron</b>?',
                                   [[{'text': '🟢 SÍ, ya prendieron', 'callback_data': 'op:pre:si'}], [{'text': '⛔ NO prenden', 'callback_data': 'op:pre:no'}]])
            return self._op_luz(chat, s)
        if p[1] == 'pre' and s.get('paso') == 'op_prender':
            s['equipos_prendieron'] = k
            self.editar(chat, msg, '🔌 ' + ('Ya prendieron' if k == 'si' else '<b>NO prenden</b>'))
            return self._op_luz(chat, s)
        if p[1] == 'luz' and s.get('paso') == 'op_luz':
            s['luz'] = k
            self.editar(chat, msg, '💡 La institución ' + ('<b>SÍ</b> tiene luz' if k == 'si' else '<b>NO</b> tiene luz'))
            return self._op_pedir_foto(chat, s, 'punto')
        if p[1] == 'pt' and s.get('paso') == 'op_prob_tipo':
            s['llegada_problemas'] = [k]
            self.editar(chat, msg, '⚠️ ' + dict(self.OP_PROBLEMAS).get(k, k))
            if k != 'otro':
                return self._op_terminar(chat, r, s)
            s['paso'] = 'op_otro'
            return self.enviar(chat, '✍️ Cuente en pocas palabras qué pasó (escriba o mande un <b>audio</b> 🎤).',
                               {'keyboard': [[{'text': self.OP_VOLVER}]], 'resize_keyboard': True})
        if p[1] == 'pan' and s.get('paso') == 'op_pantalla':
            s['test_msg'] = k
            self.editar(chat, msg, '🖥️ En la pantalla: ' + dict(self.OP_PANTALLA).get(k, k))
            return self._op_pedir_foto(chat, s, 'prueba')
        if p[1] == 'eq' and s.get('paso') == 'op_equipo':
            s['causa_cx'] = k
            self.editar(chat, msg, '🔎 ' + dict(self.OP_EQUIPO).get(k, k))
            return self._op_terminar(chat, r, s)
        self.editar(chat, msg, '⌛ Este botón ya no está activo.')
        return None

    # ---------------------------------------------------------------- ⏰ recordatorios de las pruebas
    _reintentar_facil = reintentar_avisos

    def reintentar_avisos(self):
        try:
            return self._reintentar_facil()
        finally:
            # ⚠️ Los recordatorios van en su PROPIO hilo: antes se mandaban aquí, dentro del ciclo que lee los mensajes,
            #    y con cientos de operadores el bot dejaba de leer a todos durante minutos (16/11 13:25–13:30).
            h = self.__dict__.get('_op_rec_hilo')
            if not (h and h.is_alive()):
                def _rec():
                    try:
                        self._op_recordar()
                    except Exception as e:
                        self.log(f'ERROR recordatorios de pruebas: {e!r}')
                self._op_rec_hilo = threading.Thread(target=_rec, daemon=True, name='recordatorios')
                self._op_rec_hilo.start()

    def _op_recordar(self):
        if time.time() - self.__dict__.get('_op_rec_ts', 0) < 60:
            return
        self._op_rec_ts = time.time()
        try:
            if not (self.jornada_info() if self.jornada_info else None):
                return
        except Exception:
            return
        tol = int(self.cfg().get('pruebas_recordar_min') or 10)
        sup_min = int(self.cfg().get('pruebas_avisar_sup_min') or 30)
        try:
            ini_j = time.mktime(time.strptime(str((self.jornada_info() or {}).get('inicio', ''))[:19], '%Y-%m-%d %H:%M:%S'))
        except Exception:
            ini_j = 0
        enviados = [0]

        def _env(*a, **k):                     # 🐢 a ritmo (máx. ~15 por segundo): Telegram no nos frena y el bot sigue leyendo
            enviados[0] += 1
            if enviados[0] % 15 == 0:
                time.sleep(1.1)
            return self.enviar(*a, **k)
        hoy = time.strftime('%Y-%m-%d')
        f = self.d_rep / 'op_recordatorios.json'
        reg = self.leer_json(f, {})
        if reg.get('dia') != hoy:
            reg = {'dia': hoy, 'op': {}, 'sup': {}}
        faltan = {}
        cambio = False
        for k, r in list(self.registros().items()):
            if not self.es_op_facil(r) or r.get('demo_op'):
                continue
            est = self._op_hoy(k, r)
            if self._op_viaje_activo(est):              # 🚗 en camino: se le pregunta por dónde va (un toque)
                tr = est['traslado']
                cada = float(self.cfg().get('viaje_preguntar_min') or 10) * 60
                if time.time() - max(tr.get('ult_punto_ts', 0), tr.get('ult_pregunta', 0)) >= cada and tr.get('preguntas', 0) < 24:
                    self._rec_guardar(int(k), {'ult_pregunta': time.time(), 'preguntas': tr.get('preguntas', 0) + 1})
                    enviados[0] += 1
                    if enviados[0] % 15 == 0:
                        time.sleep(1.1)
                    if tr.get('esperando_inicio'):
                        self._op_tarjeta(int(k), 'salir', '📍 Falta decir <b>dónde está</b>.\n👇 Toque el <b>botón azul</b> de abajo.',
                                         teclado={'keyboard': [[{'text': self.OP_UBIC_INICIO, 'request_location': True}], [{'text': self.OP_MENU}]], 'resize_keyboard': True})
                    else:
                        self._op_tarjeta(int(k), 'donde', '📍 <b>¿Por dónde va?</b>\n👇 Toque el <b>botón azul</b> de abajo.', teclado=self._teclado_viaje())
                continue
            for n in [1, 2, 3] + est['extra']:
                if n in est['pruebas']:
                    continue
                h, atr, o = self._op_atraso(n, est['grupo'])
                if atr is None or atr < (0 if o else tol):     # si la pidió el supervisor, ya se le avisó en ese momento
                    break
                if ini_j and time.time() - atr * 60 < ini_j - 60:
                    break                                      # 🕐 esa hora fue ANTES de que empezara este modo: no se le reclama a nadie
                clave = f'{k}:{n}:{h}'
                if not o and clave not in reg['op']:
                    reg['op'][clave] = time.strftime('%H:%M')
                    cambio = True
                    _env(int(k), f"⏰ <b>Ya es hora de la PRUEBA DE CONEXIÓN {n}</b> (le tocaba a las {h}).\n\n"
                                        + (f"👇 Toque <b>📶 PRUEBA DE CONEXIÓN {n}</b>." if self._op_llego(est) else "👇 Primero toque <b>📍 LLEGUÉ A MI RECINTO</b>."),
                                self._op_teclado(int(k), r, est))
                if atr >= sup_min:
                    faltan.setdefault((est['grupo'], n, h), []).append(f"{est['codigo']} · {nombre_propio(r.get('nombre', ''))}"
                                                                     + ('' if self._op_llego(est) else ' (sin llegada)'))
                break
        for (gr, n, h), l in faltan.items():
            clave = f'{gr}:{n}:{h}'
            if clave in reg['sup']:
                continue
            reg['sup'][clave] = time.strftime('%H:%M')
            cambio = True
            txt = (f"⏰ <b>PRUEBA {n} ({h}) SIN HACER</b> · {gr}\nYa pasaron {sup_min} min:\n\n" + '\n'.join('• ' + x for x in sorted(l)[:40])
                   + "\n\n<i>Ya se les recordó por Telegram.</i>")
            for a in self.destinatarios({'grupo': gr}, None):
                _env(a, txt)
        if cambio:
            self.guardar_json(f, reg)
        if enviados[0] >= 20:
            self.log(f'RECORDATORIOS: {enviados[0]} mensajes enviados (en segundo plano, sin frenar el bot)')

    # ---------------------------------------------------------------- un punto = el ÚLTIMO test del día (las llegadas no ocupan el punto)
    _hechos_facil = hechos_por_punto

    def hechos_por_punto(self, cod, n):
        out = self._hechos_facil(cod, n)
        hoy = time.strftime('%Y-%m-%d')
        for k in list(out):
            if out[k].get('origen') == 'bot_facil' and out[k].get('tipo') in ('llegada', 'camino'):
                out.pop(k)
        desde = self._desde_jornada()
        reps = sorted([x for x in self.reportes() if x.get('codigo') == cod and x.get('origen') == 'bot_facil' and x.get('tipo') == 'prueba'
                       and str(x.get('fecha', '')).startswith(hoy) and str(x.get('fecha', '')) >= desde
                       and x.get('estado_reporte', 'completo') == 'completo'], key=lambda x: x.get('fecha', ''))
        for x in reps:
            k = x.get('punto') if isinstance(x.get('punto'), int) and 1 <= x['punto'] <= n else 1
            out[k] = x
        return out

    # ====================================================================== 📱 MINI APP DEL OPERADOR (pantalla completa dentro de Telegram)
    # La imagen ES el botón: la app (templates/operador.html) muestra cada paso como tarjeta grande y le habla al servidor por /tg/app/*.
    # Todo se valida aquí (firma de Telegram, distancia, fotos) y se guarda/avisa con lo mismo de siempre (_op_guardar / _op_avisar).
    def app_url(self):
        base = (self.url_publica() if callable(self.url_publica) else '') or ''
        return base.rstrip('/') + '/tg/app' if base.startswith('https://') else ''

    def _app_quien(self, init):
        u = self.validar_init_data(init, self.token_en_uso, 24 * 3600)
        if not u:
            raise ValueError('No se pudo verificar que viene de Telegram. Cierre y vuelva a abrir desde el bot.')
        chat = u.get('id')
        r = self.registros().get(str(chat), {})
        if not self.es_op_facil(r):
            raise ValueError('Esta pantalla es para operadores y asistentes registrados en el bot.')
        try:
            activo = self.jornada_info() if self.jornada_info else True
        except Exception:
            activo = True
        if not activo and not r.get('demo_op'):
            e_ = PantallaVieja('⏸️ El bot está en pausa: todavía no empieza la prueba, el simulacro ni la elección.')
            e_.campos = self.campos_vieja(None)
            raise e_
        if not r.get('demo_op'):                 # 🔄 pantalla abierta ANTES de activar el modo (o de «todos de nuevo» / cambio de modo / encerar) → que entre de nuevo
            try:
                import urllib.parse as _up
                abierta = int((_up.parse_qs(str(init or '')).get('auth_date') or ['0'])[0])
                ini_ = self._ini_pantalla(activo if isinstance(activo, dict) else None)
            except Exception:
                abierta, ini_ = 0, 0
            if abierta and ini_ and abierta < ini_ - 5:
                e_ = PantallaVieja(f"🔄 Esta pantalla está vieja (se abrió antes de las {time.strftime('%H:%M', time.localtime(ini_))}, cuando {self._cambio_txt(activo)} o se pidió entrar de nuevo). "
                                   "Ciérrela con la ✕ de arriba y vuelva a tocar 📱 ABRIR en el chat del bot para entrar al día.")
                e_.campos = self.campos_vieja(activo if isinstance(activo, dict) else None)
                self._rg_interceptado(chat, 'app vieja')
                raise e_
        self.__dict__.setdefault('actividad', {})[chat] = time.time()
        return chat, r

    def _canal_vieja(self, r, d, dia_ok):
        """🔄 ¿La app del operador/asistente se abrió ANTES de que empezara el modo actual (o de que el admin pidiera «todos de nuevo»)?
        Devuelve el texto para la persona, o '' si está al día. Lo que se hizo SIN SEÑAL (offline) nunca se rechaza."""
        try:
            if r.get('demo_op') or d.get('offline') or d.get('accion') in ('luz_datos',):
                return ''
            j = self.jornada_info() if self.jornada_info else None
            j = j if isinstance(j, dict) and j.get('inicio') else None
            ini_ = self._ini_pantalla(j)
            if not ini_:
                return ''
            ab = int(float(d.get('ab') or 0))
            lt = int(float(d.get('lt') or 0))          # 🔗 cuándo se ARMÓ el botón ▶️ ABRIR: un botón viejo (de otro modo) trae datos viejos aunque se abra ahora
            vieja = (ab and ab < ini_ - 5) or (lt and lt < ini_ - 5) or (not ab and j and dia_ok != time.strftime('%Y-%m-%d') and j['inicio'][:10] == time.strftime('%Y-%m-%d'))
            if not vieja:
                return ''
            return (f"🔄 <b>Esta pantalla está vieja</b> (se abrió antes de las {time.strftime('%H:%M', time.localtime(ini_))}, cuando "
                    f"{self._cambio_txt(j)} o se pidió entrar de nuevo).<br>Ciérrela con la ✕ de arriba y vuelva a tocar <b>📱 ABRIR</b> en el chat del bot.")
        except Exception as e:
            self.log(f'ERROR revisando pantalla vieja: {e!r}')
            return ''

    TXT_APP_NORMAL = ('⏸️ <b>El sistema está en MODO NORMAL.</b> No hay ninguna prueba ni jornada activa, así que no se recibe nada.<br>'
                      'No tiene que hacer nada: cuando se active un modo le llegará el aviso por Telegram.')

    def _app_en_normal(self, r, d):
        """⏸️ ¿Llega algo de la app del operador/asistente en MODO NORMAL (sin jornada)? Entonces no se acepta.
        Lo hecho SIN SEÑAL durante una jornada (offline) y la vista de prueba (demo) sí pasan."""
        try:
            if os.environ.get('MONITOR_APP_NORMAL_LIBRE') or r.get('demo_op') or d.get('offline') or not callable(self.jornada_info):
                return False
            j = self.jornada_info()
            return not (isinstance(j, dict) and j.get('inicio'))
        except Exception:
            return False

    def campos_normal(self):
        return {'vieja': 1, 'fin': 1, 'titulo': '⏸️ Modo normal', 'texto': re.sub(r'<[^>]+>', '', self.TXT_APP_NORMAL.replace('<br>', ' ')),
                'modo': '', 'modo_nombre': 'MODO NORMAL', 'prueba_terminada': False, 'boton': 'Cerrar'}

    def _ini_pantalla(self, j):
        """Hora (epoch) a partir de la cual vale una pantalla de la app: el MÁS NUEVO entre el inicio del modo actual, «todos de nuevo» del admin
        (config app_reingreso_desde) y el último cambio de modo / encerar (self.reingreso_desde, lo pone el servidor). 0 si no hay ninguno."""
        c = []
        if isinstance(j, dict) and j.get('inicio'):
            c.append(str(j['inicio'])[:19])
        for v in (self.cfg().get('app_reingreso_desde'), getattr(self, 'reingreso_desde', '')):
            if v:
                c.append(str(v)[:19])
        return max(time.mktime(time.strptime(x, '%Y-%m-%d %H:%M:%S')) for x in c) if c else 0

    def ini_app(self):
        """`ini` de todos los enlaces de las mini apps: hora (epoch, segundos) del último cambio de modo / «todos de nuevo». Las pantallas abiertas antes se muestran como «terminó»."""
        try:
            j = self.jornada_info() if self.jornada_info else None
            return int(self._ini_pantalla(j if isinstance(j, dict) else None))
        except Exception:
            return 0

    def _cambio_txt(self, j):
        """«empezó la PRUEBA» / «cambió el modo» (en modo normal)."""
        return f"empezó {self._modo_nombre(j)}" if isinstance(j, dict) and j.get('modo') else 'se cambió de modo'

    def _modo_nombre(self, j):
        return {'ensayo': 'la PRUEBA', 'prueba': 'la PRUEBA TÉCNICA', 'simulacro': 'el SIMULACRO', 'elecciones': 'la ELECCIÓN'}.get(str((j or {}).get('modo')), 'el modo actual')

    def _app_ses(self, chat):
        return self.__dict__.setdefault('_app', {}).setdefault(chat, {'fotos': {}})

    def app_estado(self, init):
        chat, r = self._app_quien(init)
        self._visto(chat, 'app')
        est = self._op_hoy(chat, r)
        que, n = self._op_siguiente(est)
        rec = (self.buscar(est['codigo']) or {}) if est['codigo'] else {}
        tr = est['traslado']
        lg = est['llegada']
        pruebas = []
        for k in [1, 2, 3] + est['extra']:
            x = est['pruebas'].get(k)
            h, o = self._op_programada(k, est['grupo'])
            pa_ = self._aviso_pareja(chat, r, est, k)
            pruebas.append({'n': k, 'hora': h, 'pedida': bool(o), 'estado': ('' if not x else 'bien' if x.get('test_msg') in ('ok', 'ya') else 'mal'),
                            'hecha': x['fecha'][11:16] if x else '',
                            **({'compa': {'nombre': pa_[0], 'hora': pa_[1], 'avisar': self._avisar_pareja_modo()}} if pa_ else {})})
        sup = []
        try:
            for p_ in (self.personal.lista() if self.personal else []):
                if p_.get('rol') in ('supervisor', 'responsable') and est['grupo'] and p_.get('grupo') == est['grupo'] and not p_.get('inactivo'):
                    sup.append({'nombre': nombre_propio(p_.get('nombre', '')), 'celular': p_.get('celular', '')})
        except Exception:
            pass
        return {'ok': True, 'nombre': (nombre_propio(r.get('nombre', '')).split(' ') or [''])[0], 'demo': bool(r.get('demo_op')),
                'codigo': est['codigo'], 'escuela': rec.get('localidad') or rec.get('recinto', ''), 'punto': est.get('punto'),
                'equipo': est.get('equipo', 1), 'equipos': est.get('equipos', 1), 'que': que, 'n': n, 'pruebas': pruebas, 'capacitacion': self.en_capacitacion(),
                'llegada': ({'hora': lg['fecha'][11:16], 'llego': lg.get('llegada') == 'si', 'abierta': lg.get('escuela_abierta') != 'no',
                             'operativo': bool(lg.get('punto_operativo'))} if lg else None),
                'viaje': {'activo': self._op_viaje_activo(est), 'destino': tr.get('destino', ''), 'falta_m': tr.get('falta_m'),
                          'cerca': bool(tr.get('cerca')), 'llego_cpe': bool(tr.get('llego_cpe'))},
                'supervisores': sup[:3], 'limite_m': self.limite_m({'codigo': est['codigo']}),
                **self._app_contingencia(rec, r),
                'quien': ((r.get('roles') or {}).get(est['codigo'], '') or 'operador').capitalize() + ' ' + nombre_propio(r.get('nombre', ''))}

    def _app_contingencia(self, rec, r):
        """🛟 Recinto con contingencia: la app recibe los DOS puntos válidos (el lugar nuevo y la escuela original) y el aviso para mostrar."""
        if not rec.get('contingencia') or not rec.get('coordenadas_orig') or r.get('demo_op') or self.en_capacitacion():
            return {}
        c, c2 = parse_coord(rec.get('coordenadas', '')), parse_coord(rec.get('coordenadas_orig', ''))
        if not c or not c2:
            return {}
        return {'contingencia': {'destino': str(rec['contingencia'])[:80], 'co': [round(c[0], 6), round(c[1], 6)], 'co2': [round(c2[0], 6), round(c2[1], 6)],
                                 'texto': f"📍 Su recinto tiene contingencia en {str(rec['contingencia'])[:80]}. Puede marcar llegada allí o en su escuela."}}

    def _fotos_sim_app(self, chat, cod, d, ya):
        """🧪 La app (modo pruebas) dice qué fotos «simuló»: se crean aquí, sin que nada viaje por los servidores de paso."""
        if not self.fotos_sim():
            return {}
        out = {}
        for p_ in (d.get('fsim') or [])[:8]:
            if p_ in self.FOTO_SIM_PARTES and p_ not in ya and p_ not in out:
                out[p_] = self._foto_simulada(chat, cod, p_)
        if out:
            self.log(f"FOTOS SIMULADAS app {chat} ({cod}): {', '.join(out)} · modo pruebas")
        return out

    def _app_distancia(self, chat, r, cod, lat, lon, acc):
        """Distancia al lugar que toca (CPE en capacitación, si no la escuela). Devuelve (ok, distancia_m, texto_error)."""
        if r.get('demo_op'):
            return True, None, ''
        if self.en_capacitacion():            # 🧰 pruebas: vale el CPE o su recinto
            ok, lugar, d, _, err = self.lugar_pruebas(r, lat, lon, acc, [cod] if cod else None)
            return ok, d, ('' if ok else re.sub('<[^>]+>', '', err[0].upper() + err[1:]))
        else:
            rec_ = self.buscar(cod) or {}
            c = parse_coord(rec_.get('coordenadas', ''))
            radio, nombre = (self.radio_persona(r, cod) or self.limite_m({'codigo': cod})), 'su recinto'
        if not c:
            return True, None, ''
        d, ref_, _ = dist_ref(c, parse_coord(rec_.get('coordenadas_orig', '')) if not self.en_capacitacion() else None, lat, lon)
        self._tl_cap.ubic_ref = ref_ if rec_.get('contingencia') else ''
        if d - min(float(acc or 0), 50) <= radio:
            return True, d, ''
        return False, d, f'Está a {self._km(d)} de {nombre}. Debe estar a {radio} m o menos.'

    def app_accion(self, init, d):
        chat, r = self._app_quien(init)
        self._visto(chat, 'app')
        a = str(d.get('accion', ''))
        est = self._op_hoy(chat, r)
        cod = est['codigo']
        app = self._app_ses(chat)
        num = lambda k: float(d.get(k)) if d.get(k) not in (None, '') else None
        if a == 'destino':
            dest = 'cpe' if d.get('destino') == 'cpe' else 'recinto'
            self._rec_guardar(chat, {'inicio': est['traslado'].get('inicio') or time.strftime('%Y-%m-%d %H:%M:%S'), 'codigo': cod, 'nombre': r.get('nombre', ''),
                                     'destino': dest, 'fin': '', 'cerca': '', 'esperando_inicio': True, 'preguntas': 0, 'ult_pregunta': time.time(),
                                     'salio_' + dest: time.strftime('%Y-%m-%d %H:%M:%S')})
            return {'ok': True}
        if a == 'punto':                           # un punto del viaje
            lat, lon = num('lat'), num('lon')
            if lat is None or lon is None:
                raise ValueError('Sin ubicación')
            x = self._rec_guardar(chat, {'ult_punto_ts': time.time(), 'esperando_inicio': False}, [int(time.time()), lat, lon])
            c, radio, nombre = self._op_destino_coord(chat, r, x, (lat, lon))
            if not c:
                return {'ok': True, 'falta_m': None}
            dist = distancia_m(c[0], c[1], lat, lon)
            self._rec_guardar(chat, {'falta_m': dist})
            out = {'ok': True, 'falta_m': round(dist), 'nombre': nombre, 'destino': x.get('destino', '')}
            if dist <= radio:
                if x.get('destino') == 'cpe' and not self.en_capacitacion():
                    self._rec_guardar(chat, {'llego_cpe': time.strftime('%Y-%m-%d %H:%M:%S'), 'destino': ''})
                    out['llego_cpe'] = True
                else:
                    out['llego'] = True
            elif dist <= float(self.cfg().get('viaje_cerca_km') or 2) * 1000 and not x.get('cerca') and x.get('destino') != 'cpe':
                self._rec_guardar(chat, {'cerca': time.strftime('%H:%M')})
                out['cerca'] = True
            return out
        if a == 'ubic':                            # ¿está en el punto? (llegada o prueba)
            lat, lon, acc = num('lat'), num('lon'), num('acc')
            if lat is None or lon is None:
                raise ValueError('Sin ubicación')
            ok, dist, err = self._app_distancia(chat, r, cod, lat, lon, acc)
            if ok:
                app['ubic'] = {'lat': lat, 'lon': lon, 'acc': acc, 'dist': dist, 'ts': time.time(), 'para': d.get('para', ''), 'ref': getattr(self._tl_cap, 'ubic_ref', '')}
            else:
                app['intentos_fuera'] = app.get('intentos_fuera', 0) + 1
            return {'ok': ok, 'distancia_m': dist, 'error': err}
        if a in ('llegada', 'prueba', 'camino'):
            return self._app_guardar(chat, r, est, a, d, app)
        raise ValueError('Acción no válida')

    def app_foto(self, init, parte, datos):
        chat, r = self._app_quien(init)
        if parte not in ('llegada', 'militares', 'punto', 'prueba', 'camino'):
            raise ValueError('Foto no válida')
        if not datos or len(datos) < 15000 or datos[:3] != b'\xff\xd8\xff':
            raise ValueError('La foto llegó vacía o no es válida. Tómela otra vez.')
        est = self._op_hoy(chat, r)
        nombre = f"{time.strftime('%Y-%m-%d')}/{time.strftime('%Y%m%d_%H%M%S')}_{est['codigo']}_{parte}_{chat}.jpg"
        ruta = self.d_fotos / nombre
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_bytes(datos)
        rep_ = self.foto_repetida({}, nombre, {'codigo': est['codigo']}, chat, parecido=False)
        if rep_:
            raise ValueError(re.sub('<[^>]+>', '', rep_))
        self._app_ses(chat)['fotos'][parte] = {'foto': nombre, 'hora': time.strftime('%H:%M:%S'), 'ts': time.time()}
        self.log(f"FOTO APP {chat} ({est['codigo']}, {parte})")
        return {'ok': True}

    def _app_guardar(self, chat, r, est, a, d, app):
        cod = est['codigo']
        fotos_app = app.get('fotos', {})
        tomar = lambda parte: {'parte': parte, 'foto': fotos_app[parte]['foto'], 'hora': fotos_app[parte]['hora'], 'origen': 'app'} \
            if parte in fotos_app and time.time() - fotos_app[parte]['ts'] < 3600 else None
        ub = app.get('ubic') or {}
        ub_ok = ub and time.time() - ub.get('ts', 0) < 30 * 60
        if a == 'camino':
            s = self._op_nueva(chat, r, 'camino', cod, camino_tipo=str(d.get('tipo', 'otro')), lat=d.get('lat'), lon=d.get('lon'),
                               comentario=str(d.get('comentario', ''))[:300])
            f = tomar('camino')
            s['fotos'] = [f] if f else []
        elif a == 'llegada':
            no = d.get('llegada') == 'no'
            if not no and not ub_ok:
                raise ValueError('Falta confirmar su ubicación en el recinto. Vuelva a empezar la llegada.')
            ck = {k: str(v) for k, v in (d.get('check') or {}).items() if k in ('abierta', 'acceso', 'inundacion', 'corte') and v in ('si', 'no')}
            s = self._op_nueva(chat, r, 'llegada', cod, check=ck, llegada='no' if no else 'si', no_llego=no,
                               equipos=d.get('equipos', ''), equipos_prendieron=d.get('prendieron', ''), luz=d.get('luz', ''),
                               llegada_problemas=[str(x) for x in (d.get('problemas') or [])][:3], comentario=str(d.get('comentario', ''))[:300])
            if no:
                s.update(lat=d.get('lat'), lon=d.get('lon'))
            else:
                s.update(lat=ub['lat'], lon=ub['lon'], precision_m=ub.get('acc'), distancia_m=ub.get('dist'), intentos_fuera=app.get('intentos_fuera', 0), punto_ref=ub.get('ref', ''))
                if ck.get('abierta') == 'no':
                    s['escuela_abierta'] = 'no'
            s['fotos'] = [f for f in (tomar('llegada'), tomar('militares'), tomar('punto')) if f]
            if not no and ck.get('abierta') == 'si' and len(s['fotos']) < 3:
                raise ValueError('Faltan fotos (entrada, militares y punto). Vuelva a tomarlas.')
        else:
            n = int(d.get('n') or 0)
            if n not in [1, 2, 3] + est['extra']:
                raise ValueError('Prueba no válida')
            if not ub_ok:
                raise ValueError('Falta confirmar que está en el punto. Vuelva a empezar la prueba.')
            f = tomar('prueba')
            if not f:
                raise ValueError('Falta la foto de la pantalla.')
            s = self._op_nueva(chat, r, 'prueba', cod, prueba_n=n, repite=n in est['pruebas'], test_msg=str(d.get('test_msg', '')),
                               causa_cx=str(d.get('causa', '')))
            if s['test_msg'] not in dict(self.OP_PANTALLA):
                raise ValueError('Elija qué salió en la pantalla.')
            s.update(lat=ub['lat'], lon=ub['lon'], precision_m=ub.get('acc'), distancia_m=ub.get('dist'), fotos=[f])
        s['inicio'] = app.get('inicio_' + a, s['inicio'])
        rid, rep = self._op_guardar(chat, r, s)
        try:
            n_av = self._op_avisar(chat, r, s, rid, rep)
        except Exception as e:
            self.log(f'ERROR aviso app {chat}: {e!r}')
            n_av = 0
        self.sesiones.pop(chat, None)
        for k in ('llegada', 'militares', 'punto', 'prueba', 'camino'):
            if k in fotos_app and (a != 'camino' or k == 'camino'):
                fotos_app.pop(k, None)
        if a != 'camino':
            app.pop('ubic', None)
        out = {'ok': True, 'id': rid, 'avisados': n_av}
        if a == 'llegada':
            out['resultado'] = 'nollego' if rep.get('llegada') == 'no' else 'cerrada' if rep.get('escuela_abierta') == 'no' else \
                'operativo' if rep.get('punto_operativo') else 'novedades'
        elif a == 'prueba':
            out.update(resultado='bien' if rep['test_msg'] in ('ok', 'ya') else 'mal', atraso=rep.get('atraso_txt', ''), n=rep['prueba_n'])
        try:
            threading.Thread(target=lambda: self.op_menu(chat, r), daemon=True).start()    # el chat queda al día (resumen + botón)
        except Exception:
            pass
        return out

    # el botón de la app en el teclado y en el menú del chat
    _op_teclado_sin_app = _op_teclado

    def _op_teclado(self, chat, r=None, est=None):
        k = self._op_teclado_sin_app(chat, r, est)
        url = self.app_url()
        if url and isinstance(k, dict) and k.get('keyboard') is not None:
            k = dict(k, keyboard=[[{'text': '📱 ABRIR MI MONITOREO', 'web_app': {'url': url}}]] + k['keyboard'])
            if not self.__dict__.setdefault('_app_menu', {}).get(chat) == url:
                try:
                    self._llamar('setChatMenuButton', {'chat_id': chat, 'menu_button': {'type': 'web_app', 'text': 'Monitoreo', 'web_app': {'url': url}}}, 10)
                    self._app_menu[chat] = url
                except Exception:
                    pass
        return k

    # ====================================================================== 📱 APP EN GITHUB (sin túnel)
    # Si la red bloquea el túnel, la misma app se publica en GitHub Pages (una página fija, sin datos guardados allá).
    # El bot le pasa en la dirección lo mínimo para dibujar las pantallas (escuela, qué toca, cómo va el día) y la app
    # devuelve las respuestas con Telegram.WebApp.sendData → llegan aquí como mensaje «web_app_data» por el mismo Telegram.
    # Las fotos se piden después en el chat (con sus tarjetas), una por una.
    def app_publica(self):
        v = str(self.cfg().get('app_publica_url') or '').strip()
        return v if v.startswith('https://') else ''

    def _app_estado_url(self, chat, r, est, go=None):
        que, n = self._op_siguiente(est)
        rec = (self.buscar(est['codigo']) or {}) if est['codigo'] else {}
        lg = est['llegada']
        cap = self.en_capacitacion()
        c, lim = parse_coord(rec.get('coordenadas', '')), (self.radio_persona(r, est['codigo']) or self.limite_m({'codigo': est['codigo']}))
        c2 = parse_coord(rec.get('coordenadas_orig', '')) if (rec.get('contingencia') and not cap and not r.get('demo_op')) else None     # 🛟 segundo punto válido: la escuela original
        pr = []
        for k in [1, 2, 3] + est['extra']:
            x = est['pruebas'].get(k)
            h, o = self._op_programada(k, est['grupo'])
            pr.append([k, h or '', 1 if o else 0, '' if not x else 'b' if x.get('test_msg') in ('ok', 'ya') else 'm'])
        d = {'v': 1, 't': int(time.time()), 'ini': self.ini_app(), 'nm': (nombre_propio(r.get('nombre', '')).split(' ') or [''])[0][:20], 'dm': 1 if r.get('demo_op') else 0,
             'qn': nombre_propio(r.get('nombre', ''))[:40],
             'c': est['codigo'], 'e': (rec.get('localidad') or rec.get('recinto', ''))[:80], 'q': que, 'k': n, 'p': pr, 'cap': 1 if cap else 0,
             'l': ([lg['fecha'][11:16], 1 if lg.get('llegada') == 'si' else 0, 0 if lg.get('escuela_abierta') == 'no' else 1] if lg else None),
             'co': ([round(c[0], 6), round(c[1], 6)] if c else None), 'lim': lim,
             **({'c2': [round(c2[0], 6), round(c2[1], 6)], 'ct': str(rec.get('contingencia') or '')[:80]} if c2 else {})}
        try:
            cc, rr = self._cpe()
            if cc:
                d['cpe'] = [round(cc[0], 6), round(cc[1], 6), rr]
        except Exception:
            pass
        if self.fotos_sim():
            d['fs'] = 1                                                 # 🧪 pruebas: fotos simuladas
        if self.pruebas_casa():
            d['casa'] = 1
        try:
            if (self.jornada_info() or {}).get('modo') == 'ensayo' and str(self.cfg().get('pruebas_lugar') or '') == 'original':
                d['re'] = 1                                             # 🗳️ simulación REALISTA: sin atajos de prueba
        except Exception:
            pass                                               # 🏠 pruebas desde la casa: no se valida la ubicación
        rel = self.relay_de(chat)
        if rel:
            d['ft'] = self._relay_tema(chat)
            d['ch'] = self.canal_estado(chat)
            d['ci'] = chat
            d['fr'] = rel
            d['frs'] = self._reservas_de(rel, self.relays_casa())      # de reserva, si el de casa está lleno o caído
            d['ff'] = self.foto_de(chat)                                # fotos: solo servidores que aceptan fotos
            d['ffs'] = self._reservas_de(d['ff'], self.relays_foto())
            d['ve'] = 2                                                  # la PC entiende «estado» (aviso automático de la prueba)
        if go:                                                           # 🚨 alarma de test: la app abre DIRECTO en el paso de la prueba
            d.update(go.get('d') or {})
        s = base64.urlsafe_b64encode(json.dumps(d, ensure_ascii=False, separators=(',', ':')).encode()).decode().rstrip('=')
        return self.app_publica() + '?s=' + s

    _op_teclado_sin_pub = _op_teclado

    def _op_teclado(self, chat, r=None, est=None):
        if self.app_url() or not self.app_publica():
            return self._op_teclado_sin_pub(chat, r, est)
        r = r or self.registros().get(str(chat), {})
        est = est or self._op_hoy(chat, r)
        k = self._op_teclado_sin_app(chat, r, est)
        if isinstance(k, dict) and k.get('keyboard') is not None:
            try:
                app = [{'text': self.OP_APP, 'web_app': {'url': self._app_estado_url(chat, r, est)}}]
                if self._op_viaje_activo(est):          # en camino: el chat sigue la ruta (botón azul de ubicación)
                    k = dict(k, keyboard=[app] + k['keyboard'])
                else:                                    # todo se hace en la app: UN solo botón (supervisor y ayuda están adentro)
                    k = {'keyboard': [app] + ([[{'text': self.OP_SALIR_PRUEBA}]] if r.get('demo_op') else []), 'resize_keyboard': True, 'is_persistent': True}
            except Exception as e:
                self.log(f'ERROR botón app pública {chat}: {e!r}')
        return k

    OP_APP = '▶️ INICIAR'
    _op_estado_txt_sin_app = _op_estado_txt

    def _op_estado_txt(self, chat, r, est):
        t = self._op_estado_txt_sin_app(chat, r, est)
        if self.app_url() or not self.app_publica() or self._op_viaje_activo(est):
            return t
        l = t.split('\n')
        que, n = self._op_siguiente(est)
        if que != 'listo' and l and l[-1].startswith(('👇', '⏰')):
            l[-1] = (l[-1] + '\n' if l[-1].startswith('⏰') else '') + f'👇 Toque <b>{self.OP_APP}</b>'
        return '\n'.join(l)

    _op_procesar_sin_pub = _op_procesar

    def _op_procesar(self, u):
        m = u.get('message') or {}
        if m.get('web_app_data'):
            chat = (m.get('chat') or {}).get('id')
            r = self.registros().get(str(chat), {})
            try:
                activo = self.jornada_info() if self.jornada_info else True
            except Exception:
                activo = True
            if not self.es_op_facil(r):
                return self.enviar(chat, '📱 Esta pantalla es para operadores y asistentes.')
            if not activo and not r.get('demo_op'):
                return self.enviar(chat, '⏸️ El bot está en pausa: todavía no empieza la prueba, el simulacro ni la elección.')
            try:
                d = json.loads(m['web_app_data'].get('data') or '{}')
                if not isinstance(d, dict):
                    raise ValueError
            except Exception:
                return self.op_menu(chat, r, '⚠️ No se entendió la respuesta de la app. Ábrala otra vez.')
            self.__dict__.setdefault('actividad', {})[chat] = time.time()
            self.log(f"APP PÚBLICA {chat}: {str(d.get('accion'))[:20]}")
            try:
                return self._app_pub(chat, r, d)
            except Exception as e:
                self.log(f'ERROR app pública {chat}: {e!r}')
                return self.op_menu(chat, r, '⚠️ No se pudo guardar. Intente otra vez. Si se repite, llame a su supervisor.')
        return self._op_procesar_sin_pub(u)

    def _app_ruta(self, chat, r, cod, d):
        """🚗 El viaje que la app siguió sola (puntos y km) → recorrido del día (lo ve el supervisor y la web)."""
        rt = d.get('ruta')
        if not isinstance(rt, dict) or not isinstance(rt.get('pts'), list):
            return
        pts = []
        for x in rt['pts'][:150]:
            try:
                t, la, lo = int(x[0]), float(x[1]), float(x[2])
                if -90 <= la <= 90 and -180 <= lo <= 180 and abs(time.time() - t) < 86400:
                    pts.append([t, la, lo])
            except Exception:
                pass
        if not pts:
            return
        kmr = round(sum(distancia_m(pts[i - 1][1], pts[i - 1][2], pts[i][1], pts[i][2]) for i in range(1, len(pts))) / 1000, 2)
        ini = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(int(rt.get('ini') or pts[0][0])))
        dest = 'cpe' if rt.get('dest') == 'cpe' else 'recinto'
        with self.lock:
            f = self._f_rec()
            dd = self.leer_json(f, {})
            x = dd.setdefault(str(chat), {'puntos': []})
            x.update({'inicio': x.get('inicio') or ini, 'codigo': cod, 'nombre': r.get('nombre', ''), 'destino': dest, 'salio_' + dest: ini,
                      'puntos': (x.get('puntos') or []) + pts, 'km': round((x.get('km') or 0) + kmr, 2), 'app': True, 'ult_punto_ts': pts[-1][0]})
            self.guardar_json(f, dd)
        self.log(f"RUTA APP {chat}: {len(pts)} puntos, {kmr} km")

    def _app_pub(self, chat, r, d):
        # 📶 hecho SIN SEÑAL: la app lo guardó y lo manda después → se registra con la hora en que lo hizo (máx. 2 días atrás)
        tcli = None
        try:
            t_ = float(d.get('t_cli') or 0) / 1000
            if d.get('offline') and time.time() - 2 * 86400 < t_ <= time.time() + 120:
                tcli = min(t_, time.time())
        except Exception:
            tcli = None
        self._tl_cap.tcli = tcli
        try:
            return self._app_pub_x(chat, r, d)
        finally:
            self._tl_cap.tcli = None

    def _tcli_txt(self, s):
        t = s.get('t_cli')
        if not t:
            return ''
        return (f"📶 <b>Hecho SIN SEÑAL</b> a las {time.strftime('%H:%M', time.localtime(t))}"
                + (f" del {time.strftime('%d/%m', time.localtime(t))}" if time.strftime('%Y%m%d', time.localtime(t)) != time.strftime('%Y%m%d') else '')
                + f"; llegó a las {time.strftime('%H:%M')}.")

    def _app_pub_x(self, chat, r, d):
        a = str(d.get('accion', ''))
        est = self._op_hoy(chat, r)
        cod = est['codigo']
        if a in ('llegada', 'camino'):
            try:
                self._app_ruta(chat, r, cod, d)
            except Exception as e:
                self.log(f'ERROR ruta app {chat}: {e!r}')
        num = lambda k: (float(d[k]) if isinstance(d.get(k), (int, float)) and not isinstance(d.get(k), bool) else None)
        lat, lon, acc = num('lat'), num('lon'), num('acc')
        if a == 'supervisor':
            return self.enviar(chat, self._op_supervisor_txt(r), self._op_teclado(chat, r))
        if a == 'cambio_ver':                 # 🔄 «cambió la situación»: lo que reportó hoy (con su hora) y su historial de cambios
            self._tl_cap.extra = {'cv': self._mi_reporte(chat, cod)}
            return None
        if a == 'cambio':                     # 🔄 cambia SOLO lo que cambió (sin repetir la llegada) → historial + alimenta todo
            if r.get('demo_op'):
                return self.enviar(chat, '🧪 Prueba: no se guarda.', self._op_teclado(chat, r))
            return self.enviar(chat, self._cambio_situacion(chat, r, cod, str(d.get('campo', '')), str(d.get('valor', '')), str(d.get('obs', ''))[:200]),
                               self._op_teclado(chat, r))
        if a == 'luz_corr':                   # 💡 el operador corrige o actualiza la luz desde su panel (se fue / volvió / me equivoqué)
            if r.get('demo_op'):
                return self.enviar(chat, '🧪 Prueba: no se guarda.', self._op_teclado(chat, r))
            return self.enviar(chat, self._luz_corregir(chat, r, cod, d.get('luz') == 'no', str(d.get('obs', ''))[:200]), self._op_teclado(chat, r))
        if a == 'retiro':                     # 🚪 se retira del colegio: cómo deja el equipo
            if r.get('demo_op'):
                return self.enviar(chat, '🧪 Prueba: no se guarda.', self._op_teclado(chat, r))
            return self._app_retiro(chat, r, cod, d)
        if a == 'kit':                        # 📦 escaneó su kit (y su carnet) con el celular
            if not self.kit_escaneo:
                return self.enviar(chat, '⚠️ Todavía no está disponible.', self._op_teclado(chat, r))
            if r.get('demo_op'):
                return self.enviar(chat, '🧪 Prueba: el escaneo del kit no se guarda.', self._op_teclado(chat, r))
            try:
                txt = self.kit_escaneo(chat, r, cod, d)
            except Exception as e:
                self.log(f'ERROR kit app {chat}: {e!r}')
                txt = '⚠️ No se pudo registrar el kit. Intente otra vez.'
            t_ = getattr(self._tl_cap, 'tcli', None)
            return self.enviar(chat, txt + (f"\n📶 Escaneado SIN SEÑAL a las {time.strftime('%H:%M', time.localtime(t_))}." if t_ else ''), self._op_teclado(chat, r))
        if a == 'estado':                     # la app pregunta si ya activaron la prueba (contesta solo con el estado nuevo)
            return
        if a == 'mensaje':                    # 💬 mensaje (y foto) al supervisor sin salir de la app
            import html
            txt = re.sub(r'\s+', ' ', str(d.get('texto') or '')).strip()[:500]
            fr = self._relay_bajar(chat, cod, d.get('fotos')) if d.get('fotos') else {}
            fr.update(self._fotos_sim_app(chat, cod, d, fr))
            if not txt and not fr:
                return self.enviar(chat, '✍️ Escriba el mensaje.', self._op_teclado(chat, r))
            rec = self.buscar(cod) or {}
            cab = (f"💬 <b>Mensaje de {html.escape(nombre_propio(r.get('nombre', '')))}</b>" + (' 🧪 PRUEBA' if r.get('demo_op') else '')
                   + f"\n🏫 {cod} · {html.escape(rec.get('localidad') or rec.get('recinto', ''))}\n📱 {r.get('telefono', '')}\n\n" + html.escape(txt))
            dest = [chat] if r.get('demo_op') else self.destinatarios({'grupo': rec.get('grupo', '')}, chat)
            n = 0
            for c in dest:
                try:
                    if fr.get('mensaje'):
                        self._enviar_foto_sin_cap(c, self.d_fotos / fr['mensaje']['foto'], cab)
                    else:
                        self._enviar_sin_cap(c, cab)
                    n += 1
                except Exception:
                    pass
            self.log(f'MENSAJE APP {chat} ({cod}) a {n} supervisor(es)')
            if not r.get('demo_op'):
                try:
                    self._app_msg_guardar(chat, r, cod, txt, fr.get('mensaje'), n)
                except Exception as e:
                    self.log(f'ERROR guardando el mensaje de la app como reporte: {e!r}')
            return self.enviar(chat, ('📨 <b>Su mensaje ya le llegó a su supervisor.</b>' + (' (en la prueba le llega a usted mismo)' if r.get('demo_op') else ''))
                               if n else '⚠️ No se pudo entregar. Llame a su supervisor.', self._op_teclado(chat, r))
        if a == 'ayuda':
            return self.enviar(chat, self._op_ayuda_txt(), self._op_teclado(chat, r))
        if a == 'salir_prueba' and r.get('demo_op'):
            return self._demo_salir(chat)
        if a == 'ubic_chat':                 # el GPS no funcionó en la app: se hace por el chat (botón azul de ubicación)
            return self.op_llegada(chat, r)
        if a == 'prueba_chat':
            n = int(d.get('n') or 0) if str(d.get('n', '')).isdigit() else 0
            return self.op_prueba(chat, r, n) if n else self.op_menu(chat, r)
        if a == 'destino':
            return self._op_destino(chat, r, 'cpe' if d.get('destino') == 'cpe' else 'recinto')
        fotos_rel = self._relay_bajar(chat, cod, d.get('fotos')) if d.get('fotos') else {}
        fotos_rel.update(self._fotos_sim_app(chat, cod, d, fotos_rel))
        if a == 'camino':
            tipo = str(d.get('tipo', 'otro'))
            tipo = tipo if tipo in dict(self.OP_CAMINO_TIPOS) else 'otro'
            s = self._op_nueva(chat, r, 'camino', cod, camino_tipo=tipo, lat=lat, lon=lon)
            det = re.sub(r'\s+', ' ', str(d.get('detalle') or '')).strip()[:300]
            if det:
                s['comentario'] = det
            if 'camino' in fotos_rel:
                s['fotos'] = [fotos_rel['camino']]
                return self._op_terminar(chat, r, s)
            if d.get('sin_foto') and (det or tipo != 'otro'):         # desde la app: «sin foto» → se avisa ya, sin pedir nada en el chat
                return self._op_terminar(chat, r, s)
            if lat is None:
                return self._op_camino_ubic(chat, r, s)
            return self._op_camino_siguiente(chat, r, s)
        if a == 'llegada' and d.get('llegada') == 'no':
            k = str((d.get('problemas') or ['otro'])[0])
            k = k if k in dict(self.OP_PROBLEMAS) else 'otro'
            s = self._op_nueva(chat, r, 'llegada', cod, check={}, llegada='no', no_llego=True, llegada_problemas=[k], lat=lat, lon=lon)
            det = re.sub(r'\s+', ' ', str(d.get('detalle') or '')).strip()[:300]
            if det:
                s['comentario'] = det
            if 'nollego' in fotos_rel:
                s['fotos'] = [fotos_rel['nollego']]
            if k == 'otro' and not det:
                s['paso'] = 'op_otro'
                return self.enviar(chat, '✍️ Cuente en pocas palabras qué pasó (escriba o mande un <b>audio</b> 🎤).',
                                   {'keyboard': [[{'text': self.OP_VOLVER}]], 'resize_keyboard': True})
            return self._op_terminar(chat, r, s)
        if a not in ('llegada', 'prueba'):
            return self.op_menu(chat, r)
        if lat is None or lon is None:
            return self.op_menu(chat, r, '📍 No llegó su ubicación. Abra la app otra vez y toque <b>Permitir</b>.')
        if a == 'prueba':
            n = int(d.get('n') or 0) if str(d.get('n', '')).isdigit() else 0
            if not self._op_llego(est):
                return self.op_menu(chat, r, '⚠️ Primero registre la <b>llegada</b> a su recinto.')
            if n not in [1, 2, 3] + est['extra']:
                return self.op_menu(chat, r, '⚠️ Esa prueba no corresponde.')
            if n not in est['pruebas'] and not self._op_habilitada(n, est):
                return self.op_menu(chat, r, f'⏳ La <b>prueba {n}</b> todavía no la activa su supervisor.')
            if str(d.get('test_msg')) not in dict(self.OP_PANTALLA):
                return self.op_menu(chat, r, '⚠️ Falta elegir qué salió en la pantalla.')
        ok, dist, err = self._app_distancia(chat, r, cod, lat, lon, acc)
        if not ok:
            return self.op_menu(chat, r, f'📍⛔ <b>No está en su recinto.</b>\n{err}')
        if a == 'prueba':
            causa = str(d.get('causa', ''))
            s = self._op_nueva(chat, r, 'prueba', cod, prueba_n=n, repite=n in est['pruebas'], test_msg=str(d['test_msg']),
                               causa_cx=causa if causa in dict(self.OP_EQUIPO) else '')
            s.update(lat=lat, lon=lon, precision_m=acc, distancia_m=dist, app_fotos=['prueba'])
            if 'prueba' in fotos_rel:                     # 📷 la foto vino desde la app: listo, sin salir al chat
                s['fotos'] = [fotos_rel['prueba']]
                s.pop('app_fotos', None)
                try:
                    self.revisar_foto_test(chat, s, fotos_rel['prueba']['foto'])
                except Exception:
                    pass
                return self._op_terminar(chat, r, s)
            self.enviar(chat, '✅ <b>Respuestas recibidas.</b> Falta la foto 👇', {'remove_keyboard': True})
            return self._op_pedir_foto(chat, s, 'prueba')
        ck = {k: str(v) for k, v in (d.get('check') or {}).items() if k in ('abierta', 'acceso', 'inundacion', 'corte') and v in ('si', 'no')}
        lim = lambda v, ops: v if v in ops else ''
        s = self._op_nueva(chat, r, 'llegada', cod, check=ck, llegada='si', equipos=lim(d.get('equipos'), ('si', 'no')),
                           equipos_prendieron=lim(d.get('prendieron'), ('si', 'no')), luz=lim(d.get('luz'), ('si', 'no')))
        s.update(lat=lat, lon=lon, precision_m=acc, distancia_m=dist, ubic_ts=time.time())
        nuevo = 'ips' in d or 'kit' in d                    # 📋 menú nuevo: kit + revisión de equipos (CNT, fibra, 2 IP)
        if nuevo:
            s.update(kit=lim(str(d.get('kit', '')), ('si', 'no')), cnt_equipo=lim(str(d.get('cnt', '')), ('si', 'no', 'prendio')),
                     fibra=lim(str(d.get('fibra', '')), ('bien', 'pon_parpadea', 'roja', 'danada', 'nose')), ips=lim(str(d.get('ips', '')), ('0', '1', '2')),
                     ip_motivo=lim(str(d.get('ip_motivo', '')), ('sinip', 'fibra', 'cnt_apagado', 'rojo', 'danado', 'otro')), ip_detalle=str(d.get('ip_detalle') or '')[:200])
        if ck.get('abierta') == 'no':                      # 🔒 aviso rapidísimo, sin esperar fotos
            s['escuela_abierta'] = 'no'
            if 'llegada' in fotos_rel:
                s['fotos'] = [fotos_rel['llegada']]
            return self._op_terminar(chat, r, s)
        if ck.get('abierta') != 'si':
            return self.op_menu(chat, r, '⚠️ Faltan respuestas. Abra la app otra vez.')
        s['fotos'] = [fotos_rel[p_] for p_ in ('llegada', 'inundacion', 'militares', 'cnt', 'punto') if p_ in fotos_rel]
        if nuevo and s.get('ips') in ('0', '1') and not r.get('demo_op'):
            self._llegada_sin_ip(chat, r, cod, s)
        pide = (['militares'] if s.get('kit') == 'si' else []) + ['cnt', 'punto'] if nuevo else ['llegada', 'militares', 'punto']
        falta = [p_ for p_ in pide if p_ not in fotos_rel]
        if not falta:                                     # 📷 las 3 fotos vinieron desde la app
            return self._op_terminar(chat, r, s)
        s['app_fotos'] = falta
        self.enviar(chat, '✅ <b>Respuestas recibidas.</b>\n📷 ' + ('Ahora <b>3 fotos</b>: ' + ('el militar con el kit, el equipo de CNT y las 2 IP' if nuevo else 'la entrada, los militares y el punto') if len(falta) == 3 else
                          f'Falta{"n" if len(falta) > 1 else ""} {len(falta)} foto{"s" if len(falta) > 1 else ""}') + ' 👇', {'remove_keyboard': True})
        return self._op_pedir_foto(chat, s, falta[0])

    _op_foto_lista_sin_pub = _op_foto_lista

    def _op_foto_lista(self, chat, s, nombre, origen):
        cola = s.get('app_fotos')
        if not cola:
            return self._op_foto_lista_sin_pub(chat, s, nombre, origen)
        para = s.get('nonce_sec') or s['paso'].split('_', 1)[1]
        s.pop('nonce', None)
        s.pop('nonce_sec', None)
        s.setdefault('fotos', []).append({'parte': para, 'foto': nombre, 'hora': time.strftime('%H:%M:%S'), 'origen': origen,
                                          'lat': s.get('lat'), 'lon': s.get('lon'), 'distancia_m': s.get('distancia_m')})
        if para in cola:
            cola.remove(para)
        r = self.registros().get(str(chat), {})
        if cola:
            return self._op_pedir_foto(chat, s, cola[0])
        s.pop('app_fotos', None)
        if s['accion'] == 'prueba':
            try:
                self.revisar_foto_test(chat, s, nombre)
            except Exception:
                pass
        return self._op_terminar(chat, r, s)

    # ====================================================================== 🧑‍✈️ PANEL DEL SUPERVISOR (app en GitHub)
    # Igual que el operador: la página muestra el grupo (los datos van comprimidos en la dirección) y cada acción vuelve
    # por Telegram (sendData). Teléfonos y fotos NO van a GitHub: el bot los manda en el chat cuando se piden.
    sup_datos = None          # lo pone servidor.py: sup_app_datos(chat, registro)
    sup_resuelto = None       # lo pone servidor.py: sup_resuelto(cod, quien)
    SUP_BOTON = '📱 ABRIR MI PANEL'

    def _sup_url(self, chat, r):
        c = self.__dict__.setdefault('_sup_cache', {}).get(chat)
        fi = None
        try:
            fi = self.sup_firma() if getattr(self, 'sup_firma', None) else None
        except Exception:
            pass
        if c and time.time() - c[0] < 20 and (len(c) < 3 or c[2] == fi):      # 🔄 si cambió algo (ticket, causa, reporte) se rehace
            return c[1]
        url = self._sup_url_nueva(chat, r)
        self._sup_cache[chat] = (time.time(), url, fi)
        return url

    def cargo_txt(self, r):
        """👑/🧭 Cómo se presenta quien manda algo: «supervisor general» o «supervisor del grupo X» (o vacío)."""
        try:
            if r.get('avisos') or (r.get('supervisor') and not r.get('grupo_sup')):
                return 'supervisor general'
            if r.get('supervisor') or r.get('grupo_sup'):
                return 'supervisor del ' + str(r.get('grupo_sup') or 'grupo')
        except Exception:
            pass
        return ''

    def _sup_como(self, r):
        """El registro tal como lo ve el panel: si está «viendo como» supervisor de un grupo (o nacional), con ese rol."""
        v = r.get('demo_sup')
        if not v:
            return r
        return dict(r, grupo_sup='' if v == '*' else v, avisos=False, supervisor=True)

    def _sup_url_nueva(self, chat, r):
        r0, r = r, self._sup_como(r)
        d = self.sup_datos(chat, r)
        d['adm'] = 1 if r0.get('avisos') else 0
        d['ini'] = self.ini_app()
        if self.foto_relay():
            d['ch'] = self.canal_estado(chat)
            d['ci'] = chat
            d['fr'] = self.relay_de(chat)
            d['frs'] = self._reservas_de(d['fr'], self.relays_casa())
        if r0.get('demo_sup'):
            d['dv'] = 'supervisor nacional' if r0['demo_sup'] == '*' else 'supervisor de ' + r0['demo_sup']
        d['ord'] = [[o.get('n'), o.get('hora', '')] for o in self.ordenes_hoy() if not o.get('cods') and isinstance(o.get('n'), int)][-8:]
        if self.puede_pedir(r) and self.otrs_envio:
            try:
                d['oe'] = self.otrs_envio()          # 🎫 («om» es el modo de cada GRUPO: no se pisa) cómo se mandan los tickets a OTRS (manual / automático): solo nacional y admin
            except Exception:
                pass
        d.update(pp=1 if self.puede_pedir(r) else 0, jm=self._jornada_modo(), v=1, ts=int(time.time()), nm=(nombre_propio(r.get('nombre', '')).split(' ') or [''])[0][:20],
                 gen=0 if r.get('grupo_sup') else 1, nc=nombre_propio(r0.get('nombre', ''))[:45], cg=self.cargo_txt(r0) or 'supervisor')
        import zlib
        z = zlib.compress(json.dumps(d, ensure_ascii=False, separators=(',', ':')).encode(), 9)
        return self.app_publica() + 'sup.html?z=' + base64.urlsafe_b64encode(z).decode().rstrip('=')

    _teclado_menu_sin_sup = teclado_menu

    aut_datos = None           # lo pone servidor.py: datos del tablero para la Directora / autoridad
    ficha_escuela = None       # lo pone servidor.py: (cod) → ficha completa de la escuela (texto)
    _teclado_autoridad_base = teclado_autoridad

    def aut_url(self):
        """📊 Enlace al tablero de la autoridad (aut.html en GitHub) con los datos de este momento (se renueva cada 60 s)."""
        c = self.__dict__.setdefault('_aut_cache', {})
        try:
            fi = self.sup_firma() if getattr(self, 'sup_firma', None) else None
        except Exception:
            fi = None
        if c.get('t') and time.time() - c['t'] < 60 and c.get('fi') == fi:      # 🔄 si llegó un reporte / ticket / causa nueva, se rehace
            return c['url']
        if not self.aut_datos or not self.app_publica():
            return ''
        import zlib
        d = self.aut_datos()
        d['ini'] = self.ini_app()

        def _arma(d_):
            z_ = zlib.compress(json.dumps(d_, ensure_ascii=False, separators=(',', ':')).encode(), 9)
            return self.app_publica() + 'aut.html?z=' + base64.urlsafe_b64encode(z_).decode().rstrip('=')
        url = _arma(d)
        MAX_ = 3800                     # 📏 Telegram rechaza botones con enlaces muy largos (HTTP 400) y GitHub «URI Too Long»
        if len(url) > MAX_:             #    los cuadros (números) quedan COMPLETOS; se alivian en este orden, para conservar el máximo de escuelas en las listas:
            d = dict(d)                 #    1) sin el detalle ampliado de personas (x) · 2) nombres/detalles más cortos y sin campos opcionales (e)
            tope, paso = None, 'sin detalle ampliado'          #    3) sin datos de escuelas que no están en ninguna lista · 4) recién entonces se recortan las listas
            d['x'] = {}
            url = _arma(d)
            if len(url) > MAX_:
                paso = 'detalles acortados'
                d['e'] = {k_: [str(v_[0])[:40], v_[1], str(v_[2])[:30]] for k_, v_ in (d.get('e') or {}).items()}      # se quita el cantón (opcional)
                url = _arma(d)
            if len(url) > MAX_:
                paso = 'solo escuelas de las listas'
                usados = {c_ for v_ in (d.get('l') or {}).values() for c_ in v_}
                d['e'] = {k_: v_ for k_, v_ in d['e'].items() if k_ in usados}
                url = _arma(d)
            if len(url) > MAX_:                 # aún largo: todavía más cortos los textos de cada escuela (así caben más escuelas en las listas)
                paso = 'detalles mínimos'
                d['e'] = {k_: [str(v_[0])[:26], v_[1], str(v_[2])[:16]] for k_, v_ in d['e'].items()}
                url = _arma(d)
            if len(url) > MAX_:
                paso, tope = 'listas recortadas', 150
                d0 = d

                def _con(t_):
                    d1 = dict(d0)
                    d1['l'] = {k_: v_[:t_] for k_, v_ in (d0.get('l') or {}).items()}
                    us_ = {c_ for v_ in d1['l'].values() for c_ in v_}
                    d1['e'] = {k_: v_ for k_, v_ in d0['e'].items() if k_ in us_}
                    return d1, _arma(d1)
                prev = None
                while True:
                    d, url = _con(tope)
                    if len(url) <= MAX_ or tope < 3:
                        break
                    prev, tope = tope, int(tope * 0.85)
                if prev and len(url) <= MAX_:           # se afina: el tope más alto entre el que cupo y el anterior que no cupió
                    lo, hi = tope, prev - 1
                    while lo < hi:
                        mid = (lo + hi + 1) // 2
                        d_m, u_m = _con(mid)
                        if len(u_m) <= MAX_:
                            lo, d, url = mid, d_m, u_m
                        else:
                            hi = mid - 1
                    tope = lo
            self.log(f'TABLERO AUTORIDAD: enlace aliviado ({len(url)} caracteres; {paso}' + (f', listas de hasta {tope} escuelas' if tope else '') + ')')
        c.update(t=time.time(), url=url, fi=fi)
        self.log(f'TABLERO AUTORIDAD: enlace de {len(url)} caracteres')
        return url

    def teclado_autoridad(self):
        k = self._teclado_autoridad_base()
        try:
            url = self.aut_url()
            if url:
                k = dict(k, keyboard=[[{'text': '📊 VER TABLERO (toque un cuadro para ver el detalle)', 'web_app': {'url': url}}]] + k['keyboard'])
        except Exception as e:
            self.log(f'ERROR tablero autoridad: {e!r}')
        return k

    _txt_usa_menu_sin_sup = txt_usa_menu

    def txt_usa_menu(self, chat, r, que='tu escuela'):
        """Supervisores / admin: no tienen «📝 Nuevo reporte»; todo está en su panel."""
        if r and self.es_jefe(r) and not r.get('demo_op') and self.app_publica() and self.sup_datos:
            return (f"👇 Toque <b>{self.SUP_BOTON}</b>: ahí está todo (escuelas, enlaces caídos, tests, tickets y ☰ más opciones).\n"
                    "Si no ve el botón, escriba <b>reiniciar</b>.")
        return self._txt_usa_menu_sin_sup(chat, r, que)

    def teclado_menu(self, chat=None):
        t = self._teclado_menu_sin_sup(chat)
        if not chat or not self.app_publica() or not self.sup_datos or not isinstance(t, dict) or t.get('keyboard') is None:
            return t
        r = self.registros().get(str(chat), {})
        if not self.es_jefe(r) or r.get('demo_op'):
            return t
        try:
            url = self._sup_url(chat, r)
            self._log_boton(chat, 'panel', len(url))
            if r.get('demo_sup'):
                return {'keyboard': [[{'text': self.SUP_BOTON, 'web_app': {'url': url}}], [{'text': self.OP_SALIR_PRUEBA}]], 'resize_keyboard': True, 'is_persistent': True}
            if self.__dict__.setdefault('_sup_mas', {}).pop(chat, None):      # pidió «más opciones»: una vez el menú de antes
                return dict(t, keyboard=[[{'text': self.SUP_BOTON, 'web_app': {'url': url}}]] + t['keyboard'])
            return {'keyboard': [[{'text': self.SUP_BOTON, 'web_app': {'url': url}}]], 'resize_keyboard': True, 'is_persistent': True}
        except Exception as e:
            self.log(f'ERROR panel supervisor {chat}: {e!r}')
            return t

    def recordar_llegada(self, quien='', solo_ver=False):
        """📣 INSISTIR: a cada operador/asistente que todavía NO marcó su llegada en esta jornada le llega un mensaje con su botón de la app.
        solo_ver=True: solo cuenta cuántos son. Máx. 1 envío cada 5 min."""
        if self._en_normal():
            return {'ok': False, 'n': 0, 'error': 'No hay elección/simulacro activo.'}
        desde = self._desde_jornada()
        llego = {str(x.get('chat_id')) for x in self._reportes_sin_memo()
                 if x.get('tipo') == 'llegada' and x.get('llegada') == 'si' and str(x.get('fecha', '')) >= desde}
        dest = [(k, v) for k, v in self.registros().items()
                if v.get('estado') == 'aprobado' and str(k).lstrip('-').isdigit() and not v.get('demo_op') and self.es_op_facil(v) and str(k) not in llego]
        if solo_ver:
            return {'ok': True, 'n': len(dest)}
        if time.time() - self.__dict__.get('_rec_lleg_ts', 0) < 300:
            return {'ok': False, 'n': len(dest), 'error': 'Ya se mandó hace menos de 5 minutos.'}
        self._rec_lleg_ts = time.time()

        def _hilo():
            n = 0
            for k, v in dest:
                while self._en_cola[0] > 5:
                    time.sleep(0.2)
                try:
                    nom = nombre_propio(v.get('nombre', '')).split(' ')
                    cod = (v.get('recintos') or [''])[0]
                    t = (f"⚠️ <b>{' '.join(nom[2:3] + nom[0:1]) or 'Hola'}</b>: todavía <b>NO ha marcado su LLEGADA</b> al recinto <b>{cod}</b> en el sistema.\n\n"
                         "👇 Toque el botón <b>📱 ABRIR</b> de abajo y luego <b>📍 ESTOY EN EL RECINTO</b>. Si ya lo hizo hace un momento, no tome en cuenta este mensaje.")
                    if self.enviar(int(k), t, self._op_teclado(int(k), v)) is not None:
                        n += 1
                except Exception:
                    pass
                time.sleep(0.25)
            self.log(f'📣 insistencia de LLEGADA enviada a {n} de {len(dest)} personas (pedido por {quien})')
        threading.Thread(target=_hilo, daemon=True, name='insistir llegada').start()
        return {'ok': True, 'n': len(dest)}

    def _log_boton(self, chat, que, largo):
        k = (chat, que)
        ult = self.__dict__.setdefault('_log_btn', {})
        if time.time() - ult.get(k, 0) > 600:
            ult[k] = time.time()
            self.log(f'BOTÓN APP ({que}) enviado a {chat} · {largo} caracteres')

    _op_teclado_sin_log = _op_teclado

    def _op_teclado(self, chat, r=None, est=None):
        k = self._op_teclado_sin_log(chat, r, est)
        try:
            b = k['keyboard'][0][0] if isinstance(k, dict) and k.get('keyboard') else {}
            if b.get('web_app'):
                self._log_boton(chat, 'operador', len(b['web_app']['url']))
        except Exception:
            pass
        return k

    _op_procesar_sin_sup = _op_procesar

    def _op_procesar(self, u):
        m = u.get('message') or {}
        if m.get('web_app_data'):
            chat = (m.get('chat') or {}).get('id')
            r = self.registros().get(str(chat), {})
            if r.get('estado') == 'aprobado' and self.autoridad_de(r):      # 📊 la Directora pidió la ficha de una escuela desde su tablero
                try:
                    d = json.loads(m['web_app_data'].get('data') or '{}')
                    cod = str(d.get('cod', ''))[:10] if isinstance(d, dict) else ''
                    txt = self.ficha_escuela(cod) if (cod and self.ficha_escuela) else '⚠️ No se entendió la escuela.'
                except Exception as e:
                    self.log(f'ERROR ficha autoridad {chat}: {e!r}')
                    txt = '⚠️ No se pudo preparar la ficha. Intente otra vez.'
                return self.enviar(chat, txt, self.teclado_autoridad())
            if self.es_jefe(r) and not r.get('demo_op'):
                try:
                    d = json.loads(m['web_app_data'].get('data') or '{}')
                    if not isinstance(d, dict):
                        raise ValueError
                except Exception:
                    return self.enviar(chat, '⚠️ No se entendió la respuesta del panel. Ábralo otra vez.', self.teclado_menu(chat))
                self.log(f"PANEL SUPERVISOR {chat}: {str(d.get('accion'))[:20]} {str(d.get('cod', ''))[:10]}")
                try:
                    return self._app_sup(chat, r, d)
                except Exception as e:
                    self.log(f'ERROR panel supervisor {chat}: {e!r}')
                    return self.enviar(chat, '⚠️ No se pudo hacer. Intente otra vez.', self.teclado_menu(chat))
        return self._op_procesar_sin_sup(u)

    def _sup_mios(self, r, cod):
        if not cod or not self.buscar(cod):
            return False
        grs = [g for g in str(r.get('grupo_sup') or '').split(' / ') if g]
        return not grs or (self.buscar(cod) or {}).get('grupo', '') in grs

    def _sup_orden_escuelas(self, chat, r, n, cods):
        """📢 Pedir la prueba n solo a unas escuelas (la hora de la orden cuenta solo para ellas)."""
        hora = time.strftime('%H:%M')
        quien = nombre_propio(r.get('nombre', ''))
        with self.lock:
            d = self.leer_json(self._f_ordenes(), {})
            if d.get('dia') != time.strftime('%Y-%m-%d'):
                d = {'dia': time.strftime('%Y-%m-%d'), 'l': []}
            d['l'].append({'n': n, 'hora': hora, 'por': quien, 'chat': chat, 'grupos': [], 'cods': cods, 'ens': self._ensayo_id()})
            self.guardar_json(self._f_ordenes(), d)
        env = 0
        for k, v in list(self.registros().items()):
            if not self.es_op_facil(v) or v.get('demo_op'):
                continue
            mis = [c for c in self._op_cods(v) if c in cods]
            if not mis:
                continue
            est = self._op_hoy(int(k), v, mis[0])
            if n in est['pruebas'] and est['pruebas'][n].get('test_msg') in ('ok', 'ya'):
                continue
            self.enviar(int(k), f"📢 <b>Su supervisor {quien} pide:</b>\n\n📶 <b>REALICE LA PRUEBA DE CONEXIÓN {n} AHORA</b> ({hora})",
                        self._op_teclado(int(k), v))
            env += 1
        self.log(f"ORDEN prueba {n} por {quien} a {', '.join(cods)}: {env} operador(es)")
        return env

    _orden_para_sin_cods = _orden_para

    def _orden_para(self, n, grupo):
        l = [o for o in self.ordenes_hoy() if o.get('n') == n and not o.get('cods') and (not o.get('grupos') or grupo in o['grupos'])]
        return l[-1] if l else None

    def _app_sup(self, chat, r, d):
        self.__dict__.setdefault('_sup_cache', {}).pop(chat, None)
        a = str(d.get('accion', ''))
        cod = re.sub(r'\D', '', str(d.get('cod', '')))[:8]
        menu = lambda txt: self.enviar(chat, txt, self.teclado_menu(chat))
        if a == 'refrescar':          # el panel pide datos nuevos (el botón del teclado puede ser de horas atrás)
            return
        if a in ('mas', 'texto', 'cb') and getattr(self._tl_cap, 'solo_app', False):
            if a == 'mas':
                self.sesiones.pop(chat, None)          # volver a «más opciones» deja de lado lo que estaba a medias
                t = self._teclado_menu_sin_sup(chat)
                return self.enviar(chat, '☰ <b>Más opciones</b>\nToque lo que necesita 👇', t if isinstance(t, dict) else None)
            de = {'id': chat, 'is_bot': False, 'first_name': str(r.get('nombre', ''))[:30] or 'App'}
            if a == 'texto':
                t = str(d.get('t', '')).strip()[:300]
                if t:
                    self.procesar({'message': {'message_id': -1, 'date': int(time.time()), 'chat': {'id': chat, 'type': 'private'}, 'from': de, 'text': t}})
                return
            data = str(d.get('data', ''))[:64]
            if data:
                self.procesar({'callback_query': {'id': 'app', 'data': data, 'from': de,
                                                  'message': {'message_id': -1, 'date': int(time.time()), 'chat': {'id': chat, 'type': 'private'}, 'text': ''}}})
            return
        if a == 'destrabar_at':        # 🔓 desde el panel: SOLO los atascados (tocaron algo viejo)
            if self._en_normal():
                return menu('⏸️ Estamos en <b>modo normal</b>: no hay a quién destrabar.')
            n_ = self.destrabar_grupo(r, True)
            return menu(f'🔓 <b>Destrabando a {n_} atascado(s)</b>: a cada uno se le cierra lo viejo y le llega su menú nuevo.' if n_ else '✅ No hay atascados ahora.')
        if a == 'destrabar':           # 🔓 desde el panel: destraba / recuerda ingresar (supervisor de grupo = su grupo; general / admin = todos)
            if self._en_normal():
                return menu('⏸️ Estamos en <b>modo normal</b>: no hay a quién hacer volver. Úselo cuando haya un modo activo.')
            n_ = self.destrabar_grupo(r)
            return menu(f'🔓 <b>Destrabando a {n_} persona(s)</b> que todavía no volvían a entrar.\nA cada una se le cierra lo viejo y le llega su menú nuevo (ABRIR MENÚ).'
                        if n_ else '✅ No hay nadie pendiente: todos ya volvieron a entrar.')
        if a == 'modo':                # 🎛️ activar / cambiar el modo del día: SOLO supervisor nacional o administrador
            if not self.puede_pedir(r) or not self.jornada_cambiar:
                return menu('⛔ Solo el <b>supervisor nacional</b> o el <b>administrador</b> pueden cambiar el modo.')
            m = str(d.get('m', ''))
            if m not in ('prueba', 'simulacro', 'elecciones', 'normal'):
                return menu('⚠️ Modo no válido.')
            antes = self._jornada_modo()
            quien = nombre_propio(r.get('nombre', '')) or str(chat)
            try:
                self.jornada_cambiar('' if m == 'normal' else m, f'{quien} (Telegram)', True)
            except Exception as e:
                self.log(f'ERROR cambiando modo desde el panel {chat}: {e!r}')
                return menu('⚠️ No se pudo cambiar el modo. Intente otra vez o hágalo en la página web.')
            self.__dict__.setdefault('_sup_cache', {}).clear()
            ahora = self._jornada_modo()
            self.log(f'MODO cambiado desde el panel por {quien}: {antes or "normal"} → {ahora or "normal"}')
            N = {'prueba': '🔧 PRUEBA TÉCNICA', 'simulacro': '🧪 SIMULACRO', 'elecciones': '🗳️ ELECCIONES', '': '⛔ MODO NORMAL'}
            if not ahora:
                return menu(f"⛔ <b>Modo normal</b> desde las {time.strftime('%H:%M')}.\n"
                            + ('Se cerró y se guardó la jornada anterior (informe en la página web → Jornada).\n' if antes else '')
                            + 'Ya no se pueden pedir tests y los operadores no envían reportes.')
            return menu(f"✅ <b>{N.get(ahora, ahora)}</b> activado por {quien} a las {time.strftime('%H:%M')}.\n\n"
                        + '📢 Se avisó a todo el personal.\n📶 Ya se pueden pedir los tests de conexión.'
                        + ('\n🎫 Ojo: en elecciones los tickets se mandan a los 30 minutos de caído.' if ahora == 'elecciones' else ''))
        if a in ('tickets', 'tk_insistir', 'tk_revisar', 'tk_enviar', 'tk_cola', 'tk_buscar', 'tk_pedir_rev', 'tk_reporte', 'tk_reporte_xlsx') or str(a).startswith(('tk_causa_', 'tk_causaobs_')):   # 🎫 tickets desde el panel (sin salir de la app)
            if not self.tickets_panel:
                return menu('⚠️ Esta opción todavía no está disponible.')
            r = self._sup_como(r)          # «ver como» un supervisor de grupo: solo SUS escuelas (no las de todos)
            grs = [g for g in str(r.get('grupo_sup') or '').split(' / ') if g] if (r.get('grupo_sup') and not r.get('avisos')) else None
            if r.get('demo_sup') and a not in ('tickets', 'tk_buscar', 'tk_reporte', 'tk_reporte_xlsx'):
                self._tl_cap.extra = {'tkmsg': '👀 Está «viendo como» otro supervisor: aquí solo se mira, no se cambia nada.'}
                a = 'tickets'
            if a in ('tk_reporte', 'tk_reporte_xlsx'):     # 📊 reporte de tickets: creados, días sin resolver, cuánto demoró, cómo se resolvió
                try:
                    dias_ = max(1, min(int(d.get('dias') or 30), 365))
                except Exception:
                    dias_ = 30
                if not self.tk_reporte_panel:
                    self._tl_cap.extra = {'tkr': {'error': 'No disponible'}, 'noz': 1}
                    return
                try:
                    if a == 'tk_reporte_xlsx':
                        datos_ = self.tk_reporte_xlsx(grs, dias_)
                        self.enviar_documento(chat, f"Reporte_tickets_{dias_}d_{time.strftime('%Y%m%d_%H%M')}.xlsx", datos_,
                                              f'📊 Reporte de tickets · últimos {dias_} días' + (f" · {' / '.join(grs)}" if grs else ''))
                        self._tl_cap.extra = {'tkmsg': '📥 Listo: el Excel le llegó al chat del bot.', 'noz': 1}
                    else:
                        self._tl_cap.extra = {'tkr': self.tk_reporte_panel(grs, dias_), 'noz': 1}
                except Exception as e:
                    self.log(f'ERROR reporte tickets {chat}: {e!r}')
                    self._tl_cap.extra = {'tkr': {'error': str(e)[:120]}, 'tkmsg': '⚠️ No se pudo armar el reporte.', 'noz': 1}
                return
            if a == 'tk_buscar':
                try:
                    self._tl_cap.extra = {'tkb': self.tickets_buscar(str(d.get('q', ''))[:60], grs), 'tkq': str(d.get('q', ''))[:60], 'noz': 1}
                except Exception as e:
                    self.log(f'ERROR buscar tickets {chat}: {e!r}')
                    self._tl_cap.extra = {'tkb': [], 'tkq': str(d.get('q', ''))[:60], 'noz': 1}
                return
            if a != 'tickets':
                quien = nombre_propio(r.get('nombre', '')) or str(chat)
                try:
                    txt = self.tickets_accion(a + ('!' if a.startswith('tk_causa_') and d.get('pe') else '') + ('+' if a.startswith('tk_causa_') and d.get('cf') else ''),
                                              str(d.get('cod', ''))[:12], f'{quien} (Telegram)', grs, self.puede_pedir(r))
                except Exception as e:
                    self.log(f'ERROR tickets panel {chat}: {e!r}')
                    txt = '⚠️ No se pudo. Intente otra vez.'
                self._tl_cap.extra = {'tkmsg': txt}
            try:
                self._tl_cap.extra = {**(getattr(self._tl_cap, 'extra', None) or {}), 'tk': self.tickets_panel(grs, self.puede_pedir(r)), 'noz': 1}
            except Exception as e:
                self.log(f'ERROR tickets panel {chat}: {e!r}')
                return menu('⚠️ No se pudo leer los tickets. Intente otra vez.')
            return
        if a == 'persona':                    # 👤 ficha de una persona / de quien tiene un kit
            grs = [g for g in str(r.get('grupo_sup') or '').split(' / ') if g] if (r.get('grupo_sup') and not r.get('avisos')) else None
            try:
                self._tl_cap.extra = {'pf': self.persona_ficha(str(d.get('ced', ''))[:13], str(d.get('kit', ''))[:20], set(grs) if grs else None), 'noz': 1}
            except Exception as e:
                self._tl_cap.extra = {'pf': {'error': str(e)[:120]}, 'noz': 1}
            return
        if a == 'buscar_todo':                # 🔎 buscar escuela, kit, persona o ticket desde el panel
            if not self.buscar_todo:
                return menu('⚠️ Esta opción todavía no está disponible.')
            grs = [g for g in str(r.get('grupo_sup') or '').split(' / ') if g] if (r.get('grupo_sup') and not r.get('avisos')) else None
            q = str(d.get('q', ''))[:60]
            try:
                self._tl_cap.extra = {'bt': self.buscar_todo(q, grs), 'btq': q, 'noz': 1}
            except Exception as e:
                self.log(f'ERROR buscar panel {chat}: {e!r}')
                self._tl_cap.extra = {'bt': {'e': [], 'k': [], 'p': []}, 'btq': q, 'noz': 1}
            return
        if a in ('kits', 'kit_asignar', 'kit_liberar'):     # 📦 kits desde el panel: ver, asignar y liberar (cada supervisor, su grupo)
            if not self.kits_panel:
                return menu('⚠️ Esta opción todavía no está disponible.')
            grs = [g for g in str(r.get('grupo_sup') or '').split(' / ') if g] if (r.get('grupo_sup') and not r.get('avisos')) else None
            ext = {}
            if a != 'kits':
                quien = nombre_propio(r.get('nombre', '')) or str(chat)
                try:
                    ext['kmsg'] = self.kits_accion(a, str(d.get('kit', ''))[:14], str(d.get('ced', ''))[:13], f'{quien} (Telegram)', grs, str(d.get('m', ''))[:120])
                except Exception as e:
                    self.log(f'ERROR kits panel {chat}: {e!r}')
                    ext['kmsg'] = '⚠️ No se pudo. Intente otra vez.'
            try:
                self._tl_cap.extra = {**ext, 'kt': self.kits_panel(grs, str(d.get('q', ''))[:60]), 'noz': 1}
            except Exception as e:
                self.log(f'ERROR kits panel {chat}: {e!r}')
                return menu('⚠️ No se pudo leer los kits. Intente otra vez.')
            return
        if a == 'otrs_modo':           # 🎫 envío de tickets a OTRS: manual / automático · SOLO supervisor nacional o administrador
            if not self.puede_pedir(r) or not self.otrs_envio_cambiar:
                return menu('⛔ Solo el <b>supervisor nacional</b> o el <b>administrador</b> pueden cambiar cómo se mandan los tickets.')
            m = str(d.get('m', ''))
            if m not in ('manual', 'crear'):
                return menu('⚠️ Opción no válida.')
            quien = nombre_propio(r.get('nombre', '')) or str(chat)
            try:
                txt = self.otrs_envio_cambiar(m, f'{quien} (Telegram)')
            except Exception as e:
                self.log(f'ERROR cambiando envío OTRS desde el panel {chat}: {e!r}')
                return menu('⚠️ No se pudo cambiar. Intente otra vez o hágalo en la página web → Tickets.')
            self.__dict__.setdefault('_sup_cache', {}).clear()
            return menu(txt)
        if a == 'probar':
            return self._demo_entrar(chat, r)
        if a == 'salir':
            return self._demo_salir(chat)
        if a == 'ver_como' and str(d.get('como', '')) in ('autoridad', 'elec'):
            # 🏛️ / 💡 ver lo que reciben la DIRECTORA y ELEC (solo supervisor nacional / admin)
            if not self.puede_pedir(r):
                return menu('⛔ Solo el <b>supervisor nacional</b> o el <b>administrador</b> pueden ver como la Directora o ELEC.')
            if d.get('como') == 'autoridad':
                url_a = self.aut_url() if getattr(self, 'aut_datos', None) else ''
                if not url_a:
                    return menu('⚠️ El tablero de la Directora no está disponible ahora.')
                self._tl_cap.extra = {'au': url_a}
                return menu('🏛️ <b>Así lo ve la Directora</b>: abriendo su tablero…')
            url_e = self.luz_url(chat)
            if url_e:                                 # 🗺️ la misma página de ELEC: mapa + tablero de incidencias
                self._tl_cap.extra = {'eu': url_e}
                return menu('💡 <b>Así lo ve ELEC</b>: abriendo su mapa…')
            return menu('💡 <b>Así lo recibe ELEC por Telegram:</b>\n\n' + (self.luz_resumen_txt() if self.luz_resumen_txt else '📊 Sin datos por ahora.'))
        if a == 'ver_como':
            como = str(d.get('como', ''))
            regs = self.registros()
            x = regs.get(str(chat), {})
            if como == 'nacional' and not x.get('avisos'):
                return menu('⛔ Solo el <b>administrador</b> puede ver como supervisor nacional.')
            if como == 'grupo':
                g = str(d.get('grupo', ''))[:60]
                if not g or not self.sup_datos:
                    return menu('⚠️ Elija un grupo.')
                x['demo_sup'] = g
            elif como == 'nacional':
                x['demo_sup'] = '*'
            else:
                return menu('⚠️ Opción no válida.')
            self.guardar_registros(regs)
            self.__dict__.setdefault('_sup_cache', {}).pop(chat, None)
            return menu(f"🧪 <b>Ahora ve el panel como {'supervisor nacional' if x['demo_sup'] == '*' else 'supervisor de ' + x['demo_sup']}</b>.\n"
                        f"👇 Toque <b>{self.SUP_BOTON}</b>. Para volver: <b>{self.OP_SALIR_PRUEBA}</b>.")
        if r.get('demo_sup') and a in ('pedir', 'terminar_test', 'encerar', 'otrs_gmodo', 'incid', 'autorizar_todos', 'autorizar', 'danio', 'resuelto'):
            # 🧪 «ver como»: es solo para MIRAR cómo lo ve el otro supervisor; no se cambia nada de nadie
            return menu('🧪 <b>Está viendo el panel como otro supervisor.</b>\nAquí solo se <b>mira</b>: no se cambia nada '
                        '(no se crean tickets, no se marcan causas ni se piden pruebas).\n'
                        f'Para hacerlo de verdad, salga con <b>{self.OP_SALIR_PRUEBA}</b> y hágalo desde su panel.')
        r = self._sup_como(r)
        if a == 'mas':
            self.__dict__.setdefault('_sup_mas', {})[chat] = True
            return menu('☰ <b>Más opciones</b> (incidencias, enlaces, evidencias, reportes, QR…) 👇\nPara volver al panel toque <b>📱 ABRIR MI PANEL</b>.')
        if a == 'pedir':
            n = int(d.get('n') or 0) if str(d.get('n', '')).isdigit() else 0
            if not 1 <= n <= 20:
                return menu('⚠️ Prueba no válida.')
            if not self.puede_pedir(r):
                return menu('⛔ Solo el <b>supervisor general</b> o el <b>administrador</b> pueden pedir las pruebas de conexión.')
            cods = [re.sub(r'\D', '', str(c))[:8] for c in (d.get('cods') or [])][:500]
            return menu(self._orden_prueba(chat, r, n, cods or None, motivo=str(d.get('motivo') or '')))
        if a == 'terminar_test':     # 🛑 terminar el test de conexión abierto
            if not self.puede_pedir(r):
                return menu('⛔ Solo el <b>supervisor general</b> o el <b>administrador</b> pueden terminar el test.')
            cods_ = [c_ for c_ in self._todos_cods() if self._sup_mios(r, c_)] if r.get('grupo_sup') else None
            return menu(self.terminar_test(nombre_propio(r.get('nombre', '')), cods_ or None))
        if a == 'encerar':           # 🧹 poner en cero una escuela o todo el grupo (solo pruebas / simulacro)
            if self._jornada_modo() not in self.MODOS_ENCERAR:
                return menu('⛔ <b>Encerar</b> solo se puede en <b>MODO PRUEBAS</b> o <b>SIMULACRO</b>.')
            grs = [g for g in str(r.get('grupo_sup') or '').split(' / ') if g]
            if d.get('todo'):
                cods = [c_ for c_ in self._todos_cods() if self._sup_mios(r, c_)]
            else:
                cods = [re.sub(r'\D', '', str(c))[:8] for c in (d.get('cods') or ([cod] if cod else []))][:500]
                fuera = [c for c in cods if not self._sup_mios(r, c)]
                if fuera:
                    return menu(f"⛔ La escuela {', '.join(fuera[:5])} no es de su grupo.")
            if not cods:
                return menu('⚠️ No hay escuelas para encerar.')
            res = self.encerar_escuelas(cods, nombre_propio(r.get('nombre', '')) or str(chat))
            if not res.get('ok'):
                return menu('⚠️ ' + res.get('error', 'No se pudo.'))
            return menu(f"🧹 <b>Listo: {'todo su grupo' if d.get('todo') else 'escuela ' + ', '.join(cods[:5])} quedó en CERO.</b>\n\n"
                        f"• {res['reportes']} reporte(s) anulado(s) (quedan guardados como «encerado»)\n"
                        f"• {res['personas']} operador(es)/asistente(s) avisados: vuelven a hacer TODO desde el principio.")
        if a == 'otrs_gmodo' and str(d.get('g', '')) == '__general__':     # 👑 modo del SUPERVISOR GENERAL
            m_ = str(d.get('m', ''))
            if not (r.get('avisos') or (r.get('supervisor') and not r.get('grupo_sup'))) or not getattr(self, 'otrs_general_cambiar', None):
                return menu('⛔ Solo el supervisor general cambia su modo.')
            quien = nombre_propio(r.get('nombre', '')) or str(chat)
            try:
                res_ = self.otrs_general_cambiar(m_, f'{quien} (Telegram)')
            except Exception as e:
                self.log(f'ERROR modo general {chat}: {e!r}')
                return menu('⚠️ No se pudo cambiar. Intente otra vez.')
            if m_ == 'auto':
                return menu("👑🤖 Usted queda en <b>AUTOMÁTICO</b>: todo lo técnico que le pasen los grupos (fibra, equipo, caído) <b>se crea solo</b>. "
                            "Las <b>incidencias</b> (sin luz, inundación, lluvia) siguen esperándolo: las guarda o crea ticket cambiando el texto."
                            + (f"\n📤 Se crearon {len(res_['movidos'])} que estaban esperando." if res_.get('movidos') else ''))
            return menu("👑✋ Usted queda en <b>MANUAL</b>: cada pedido de los grupos espera su ✅ (uno por uno o «crear todos»).")
        if a == 'incid':                # 🚨 incidencia: ✅ resuelta (deja de titilar en ELEC) · 💾 guardada
            if not (r.get('avisos') or (r.get('supervisor') and not r.get('grupo_sup'))) or not getattr(self, 'incid_cerrar', None):
                return menu('⛔ Solo el supervisor general.')
            quien = nombre_propio(r.get('nombre', '')) or str(chat)
            n_ = self.incid_cerrar(id_=str(d.get('id', ''))[:30], quien=f'{quien} (Telegram)', como='guardada' if d.get('acc') == 'gu' else 'resuelta')
            return menu(('💾 Guardada como incidencia.' if d.get('acc') == 'gu' else '✅ Marcada como RESUELTA: deja de titilar en ELEC.') if n_ else 'ℹ️ Ya estaba cerrada.')
        if a == 'otrs_gmodo':          # 🎛️ modo de tickets de UN grupo: 🤖 automático / ✋ manual (su grupo; el nacional cualquiera)
            g_, m_ = str(d.get('g', '')), str(d.get('m', ''))
            mios = [x for x in str(r.get('grupo_sup') or '').split(' / ') if x]
            if not getattr(self, 'otrs_gmodo_cambiar', None):
                return menu('⚠️ No disponible.')
            if not (r.get('avisos') or (r.get('supervisor') and not mios)):
                return menu('⛔ El modo de envío (🤖 automático / ✋ manual) lo cambia solo el <b>supervisor general</b> o el <b>administrador</b>.')
            quien = nombre_propio(r.get('nombre', '')) or str(chat)
            try:
                res_ = self.otrs_gmodo_cambiar(g_, m_, f'{quien} (Telegram)')
            except Exception as e:
                self.log(f'ERROR modo de grupo {chat}: {e!r}')
                return menu('⚠️ No se pudo cambiar. Intente otra vez.')
            self.__dict__.setdefault('_sup_cache', {}).clear()
            if m_ == 'auto':
                return menu(f"🤖 <b>{g_}</b> en modo <b>AUTOMÁTICO</b>.\nLas reglas deciden solas (con fibra / equipo / caído mucho tiempo se manda el ticket; "
                            f"con SIN LUZ, lluvia o inundación NO). Le llega un <b>informe</b> de lo que se mandó."
                            + (f"\n📤 Lo que estaba en su bandeja ({len(res_['movidos'])}) se mandó con las reglas." if res_.get('movidos') else ''))
            return menu(f"✋ <b>{g_}</b> en modo <b>MANUAL</b>.\nTodo llega a su <b>📥 Por autorizar</b> y usted manda cada ticket (uno por uno o «crear todos»).")
        if a == 'autorizar_todos':     # 📤 «crear todos» los de su bandeja
            if not getattr(self, 'danio_todos', None):
                return menu('⚠️ No disponible.')
            try:
                ok_ = self.danio_todos(chat, r)
            except Exception as e:
                self.log(f'ERROR crear todos {chat}: {e!r}')
                return menu('⚠️ No se pudo. Intente otra vez.')
            return menu(f"📤 <b>Se mandaron a crear {len(ok_)} ticket(s)</b>: " + ', '.join(ok_[:30]) if ok_ else 'ℹ️ No había nada por autorizar.')
        if not self._sup_mios(r, cod):
            return menu(f'⛔ La escuela {cod} no es de su grupo.')
        rec = self.buscar(cod) or {}
        nom = f"<b>{cod} · {(rec.get('localidad') or rec.get('recinto', ''))}</b>"
        if a == 'llamar':
            l = []
            try:
                for p_ in (self.personal.lista() if self.personal else []):
                    if p_.get('codigo') == cod and not p_.get('inactivo') and p_.get('rol') in ('operador', 'asistente'):
                        l.append(f"👤 {p_.get('rol', '').capitalize()} <b>{nombre_propio(p_.get('nombre', ''))}</b>"
                                 + (f" (punto {p_['punto']})" if p_.get('punto') else '') + f"\n📞 {p_.get('celular', '') or '—'}")
            except Exception:
                pass
            return menu(f"📞 {nom}\n\n" + ('\n\n'.join(l) if l else 'No hay operadores registrados en el distributivo.') + '\n\n<i>Toque el número para llamar.</i>')
        if a == 'fotos':
            hoy = time.strftime('%Y-%m-%d')
            reps = [x for x in self.reportes() if x.get('codigo') == cod and x.get('origen') == 'bot_facil' and str(x.get('fecha', '')).startswith(hoy)
                    and x.get('estado_reporte', 'completo') == 'completo']
            n_ = 0
            cap = getattr(self._tl_cap, 'cap', None)
            for x in reps[-6:]:
                for f in (x.get('fotos') or [])[:4]:
                    tit = {'llegada': '📷 Entrada', 'militares': '🪖 Militares', 'punto': '🖥️ Equipos', 'inundacion': '🌊 Inundación', 'prueba': f"📶 Prueba {x.get('prueba_n', '')}", 'camino': '🚧 Camino'}.get(f.get('parte'), '📷')
                    pie = f"{tit} · {cod} · {f.get('hora', '')[:5]} · {nombre_propio(x.get('reportante', ''))}"
                    if not f.get('foto'):
                        continue
                    if cap is not None:                     # 📱 pedido desde la app: la foto se ve AHÍ MISMO
                        u = self._relay_subir_foto(chat, self.d_fotos / f['foto'])
                        if u:
                            self._tl_cap.imgs.append([u, pie])
                            n_ += 1
                            continue
                    if self.enviar_foto(chat, self.d_fotos / f['foto'], pie):
                        n_ += 1
            return menu(f'📷 {nom}: ' + (f'{n_} foto(s) de hoy.' if n_ else 'todavía no hay fotos de hoy.'))
        if a == 'autorizar':
            val = d.get('val') if d.get('val') in ('si', 'no', 'lu', 'gu') else ''
            if not val or not self.danio_cb:
                return menu('⚠️ No disponible.')
            if self.danio_puede and not r.get('demo_sup') and not self.danio_puede(chat, r, cod):
                return menu(f'⛔ No puede autorizar la escuela {cod}.')
            tx_ = self.danio_cb(cod, val, chat, r, texto=str(d.get('texto', ''))[:900]) if d.get('texto') else self.danio_cb(cod, val, chat, r)
            return menu((tx_ or '✅ Listo.') + (self._ticket_txt(cod) if val == 'si' and '✅' in str(tx_) else ''))
        if a == 'incid_seg':                  # 🪖 supervisor: sin militares / policía o problema de seguridad (no es ticket: es incidencia)
            if self.danio_puede and not r.get('demo_sup') and not self.danio_puede(chat, r, cod):
                return menu(f'⛔ La escuela {cod} no es de su grupo.')
            if r.get('demo_sup'):
                return menu('🧪 Está «viendo como»: aquí solo se mira, no se cambia nada.')
            t_ = 'sinmilitar' if d.get('tipo') == 'sinmilitar' else 'policia'
            if self.incid_crear:
                self.incid_crear(cod, t_, nombre_propio(r.get('nombre', '')), str(d.get('detalle', ''))[:200], 'telegram', rol='supervisor')
            return menu(('🪖 <b>Anotado: sin militares / policía</b>' if t_ == 'sinmilitar' else '👮 <b>Anotado: problema de seguridad</b>')
                        + f' en {cod}. Sale en el mapa de ELEC hasta que lo marquen ✅ resuelto.')
        if a == 'danio':
            tipo = d.get('tipo') if d.get('tipo') in ('fibra', 'equipo', 'enlace', 'otro', 'luz', 'lluvia', 'inundacion', 'mojado', 'sinip', 'apagado') else 'otro'
            if not self.danio_reporte:
                return menu('⚠️ No disponible.')
            if self.danio_puede and not r.get('demo_sup') and not self.danio_puede(chat, r, cod):
                return menu(f'⛔ La escuela {cod} no es de su grupo.')
            res = (self.danio_reporte(cod, tipo, str(d.get('detalle', ''))[:300], r, chat, 'telegram', autorizado=True) if r.get('demo_sup')
                   else self.danio_reporte(cod, tipo, str(d.get('detalle', ''))[:300], r, chat, 'telegram'))
            txt = res.get('mensaje', '✅ Listo.') if isinstance(res, dict) else str(res)
            tt = self._ticket_txt(cod)
            cap = getattr(self._tl_cap, 'cap', None)
            if cap and 'Ticket N.º' in tt:   # ya tiene número: no mostrar la plantilla para crearlo a mano
                cap[1][:] = [x for x in cap[1] if 'responde aquí: /ticket' not in str(x)]
            return menu(txt + tt)
        if a == 'resuelto':
            if self.sup_resuelto:
                self.sup_resuelto(cod, nombre_propio(r.get('nombre', '')))
            self.log(f"RESUELTO por supervisor {chat}: {cod}")
            return menu(f'✅ {nom} marcada como <b>resuelta</b>. Ya no sale en Problemas (hoy).')
        return menu('⚠️ Acción no válida.')

    # el viaje que sigue la app (modo GitHub) no activa el seguimiento por el chat (no le pregunta «¿por dónde va?» ni cambia el menú)
    _op_viaje_activo_chat = _op_viaje_activo

    def _op_viaje_activo(self, est):
        if (est.get('traslado') or {}).get('app'):
            return False
        return self._op_viaje_activo_chat(est)

    # 🧪 En modo prueba, «Mi supervisor» es el superior REAL de quien prueba (no el del grupo de la escuela):
    #    supervisor de grupo → supervisores generales y administradores · supervisor general o admin → administradores.
    _op_supervisor_txt_esc = _op_supervisor_txt

    def _op_supervisor_txt(self, r):
        if not r.get('demo_op'):
            return self._op_supervisor_txt_esc(r)
        yo = (str(r.get('telefono') or ''), str(r.get('nombre') or ''))
        de_grupo = bool(r.get('grupo_sup')) and not r.get('avisos')
        l = []
        for k, v in list(self.registros().items()):
            if (str(v.get('telefono') or ''), str(v.get('nombre') or '')) == yo or v.get('estado') != 'aprobado':
                continue
            if v.get('avisos') or (v.get('supervisor') and not v.get('grupo_sup')):
                cargo = 'Administrador' if v.get('avisos') else 'Supervisor nacional'
                l.append(f"👤 <b>{nombre_propio(v.get('nombre', ''))}</b> · {cargo}\n📞 {v.get('telefono', '') or '—'}")
        return ('📞 <b>Su supervisor</b> (' + ('supervisores nacionales y administradores' if de_grupo else 'administradores y los otros supervisores nacionales') + '):\n\n'
                + ('\n\n'.join(l[:6]) if l else 'Todavía no hay administradores registrados en el bot.')
                + ('' if any('Administrador' in x for x in l) else '\n\n⚠️ El <b>administrador</b> todavía no entró al bot (o no tiene marcado «avisos» en la página → Telegram).')
                + '\n\n<i>Toque el número para llamar.</i>')

    # ====================================================================== 📢 PEDIR LAS PRUEBAS DE CONEXIÓN
    # Solo el supervisor general (sin grupo) o el administrador. Se pide a quienes YA ESTÁN en su recinto; de los demás
    # se le dice al supervisor quiénes no pueden hacerla y por qué (no llegó, va en camino, escuela cerrada, no está en el bot),
    # con su teléfono para que los llame.
    def puede_pedir(self, r):
        return r.get('estado') == 'aprobado' and (bool(r.get('avisos')) or (bool(r.get('supervisor')) and not r.get('grupo_sup')))

    def _jornada_modo(self):
        try:
            j = self.jornada_info() if self.jornada_info else {'modo': 'prueba'}
        except Exception:
            j = None
        return (j or {}).get('modo', '') if isinstance(j, dict) else ('prueba' if j else '')

    SIN_JORNADA_TXT = ('⛔ <b>No hay ningún simulacro, prueba ni elección activado.</b>\n\n'
                       'Las pruebas de conexión solo se pueden pedir cuando el <b>administrador</b> activa el modo '
                       '(🧪 Prueba, 🎯 Simulacro o 🗳️ Elecciones) en la página web → Jornada.\n'
                       'Mientras tanto no se le avisa a ningún operador.')

    # ---------------------------------------------------------------- 🧹 ENCERAR escuelas (solo PRUEBAS y SIMULACRO)
    MODOS_ENCERAR = ('ensayo', 'prueba', 'simulacro')

    def _todos_cods(self):
        """Escuelas con operadores / asistentes (del distributivo y de los registrados en el bot)."""
        c = {p_.get('codigo') for p_ in (self.personal.lista() if self.personal else []) if p_.get('rol') in ('operador', 'asistente') and p_.get('codigo')}
        for v in list(self.registros().values()):
            c.update(self._op_cods(v))
        return sorted(x for x in c if x)

    def encerar_escuelas(self, cods, quien, avisar=True):
        """Pone en CERO lo que hicieron hoy esas escuelas en este modo (llegada, pruebas, viaje): sus operadores y asistentes
        vuelven a hacer TODO desde el principio. Lo anulado no se borra: queda marcado «cancelado» (encerado por …)."""
        modo = self._jornada_modo()
        if modo not in self.MODOS_ENCERAR:
            return {'ok': False, 'error': 'Solo se puede encerar en MODO PRUEBAS o SIMULACRO.'}
        cods = sorted({re.sub(r'\D', '', str(c))[:8] for c in (cods or []) if re.sub(r'\D', '', str(c))})
        if not cods:
            return {'ok': False, 'error': 'No se indicó ninguna escuela.'}
        try:
            j = self.jornada_info() or {}
        except Exception:
            j = {}
        desde = str(j.get('inicio') or time.strftime('%Y-%m-%d 00:00:00'))
        ahora = time.strftime('%Y-%m-%d %H:%M:%S')
        e = self._ensayo_id() if hasattr(self, '_ensayo_id') else ''
        sc = set(cods)
        n_rep = 0
        with self.lock:
            lista = self.leer_json(self.f_rep, [])
            for x in lista:
                if ((x.get('ensayo') or '') == e and x.get('codigo') in sc and str(x.get('fecha', '')) >= desde
                        and x.get('estado_reporte', 'completo') not in ('cancelado', 'reemplazado')):
                    x['estado_antes'] = x.get('estado_reporte', 'completo')
                    x['estado_reporte'] = 'cancelado'
                    x['encerado'] = f'{ahora} por {quien}'
                    n_rep += 1
            if n_rep:
                self.guardar_json(self.f_rep, lista)
        chats = [k for k, v in list(self.registros().items()) if v.get('estado') == 'aprobado' and sc & set(self._op_cods(v))]
        with self.lock:                                    # 🚗 su viaje de hoy también vuelve a cero
            f = self._f_rec()
            d = self.leer_json(f, {})
            quitados = [c for c in chats if d.pop(str(c), None) is not None]
            if quitados:
                self.guardar_json(f, d)
        for c in chats:
            self.sesiones.pop(int(c), None)
            self.__dict__.setdefault('_sup_cache', {}).pop(int(c), None)
            if avisar:
                try:
                    v = self.registros().get(str(c), {})
                    self.enviar(int(c), f"🧹 <b>{quien} puso su escuela en CERO</b> ({ahora[11:16]}).\n\n"
                                        "Lo que había hecho se anuló: <b>vuelva a empezar todo</b> desde el principio "
                                        "(salida, llegada y pruebas de conexión) cuando se lo indiquen. 👇", self._op_teclado(int(c), v))
                except Exception as ex:
                    self.log(f'ERROR avisando encerado a {c}: {ex!r}')
        self.log(f"🧹 ENCERADO ({modo}) por {quien}: {', '.join(cods[:30])}{'…' if len(cods) > 30 else ''} · {n_rep} reporte(s) anulado(s) · {len(chats)} persona(s) avisada(s)")
        return {'ok': True, 'escuelas': len(cods), 'reportes': n_rep, 'personas': len(chats), 'modo': modo}

    # ====================================================================== 📶 TEST DE CONEXIÓN ABIERTO → TERMINAR
    # Se INICIA (llega el aviso), queda ABIERTO el tiempo que haga falta y se TERMINA a mano: los que no lo hicieron quedan como «no hicieron».
    def test_abierto(self, cods=None, d=None):
        if d is None:
            d = self.leer_json(self._f_ordenes(), {})
        if d.get('dia') != time.strftime('%Y-%m-%d'):
            return None
        try:
            ini = str((self.jornada_info() or {}).get('inicio', '')) if self.jornada_info else ''
        except Exception:
            ini = ''
        e_ = self._ensayo_id() if hasattr(self, '_ensayo_id') else ''
        for o in reversed(d.get('l') or []):
            if not o.get('ts') or o.get('cerrada') or (o.get('ens') or '') != e_:     # 🫧 un test abierto de un ensayo no existe fuera de él
                continue
            if ini and time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(o['ts'])) < ini:
                continue                                      # de un modo anterior: ya no cuenta
            if o.get('cods') and cods and not (set(o['cods']) & set(cods)):
                continue
            return o
        return None

    def estado_test(self, o):
        """Quién lo hizo / quién falta (de los inscritos en el bot) y quién ni siquiera está en el bot.
        «hicieron» y «fallaron» cuentan UN equipo una sola vez (operador i + asistente i); «faltan» lista a las personas de los equipos pendientes."""
        n, cods, casa = o['n'], o.get('cods'), o.get('casa')
        hic, fal, nol, mal = {}, [], [], {}
        dentro = set(cods) if cods else None
        for k, v in list(self.registros().items()):
            if not self.es_op_facil(v) or v.get('demo_op'):
                continue
            for c in self._op_cods(v):
                if dentro is not None and c not in dentro:
                    continue
                try:
                    est = self._op_hoy(int(k), v, c)
                except Exception:
                    continue
                x = (est.get('pruebas') or {}).get(n) or (est.get('pruebas') or {}).get(str(n))
                lg = est.get('llegada') or {}
                fila = {'codigo': c, 'nombre': nombre_propio(v.get('nombre', '')), 'telefono': v.get('telefono', ''),
                        'rol': (v.get('roles') or {}).get(c, 'operador'), 'equipo': est.get('equipo', 1), 'equipos': est.get('equipos', 1)}
                clave = (c, fila['equipo'])
                propio = bool(x) and str(x.get('chat_id')) == str(k)
                dt = (est.get('pruebas_det') or {}).get(n) or (est.get('pruebas_det') or {}).get(str(n)) or {}
                if x:
                    cr = credito_prueba(x)
                    fila.update(hizo=cr['nombre'], hizo_rol=cr['rol'], hizo_hora=cr['hora'],
                                tambien=[credito_prueba(y) for y in dt.get('tambien', [])], fallo_previo=[credito_prueba(y) for y in dt.get('fallo_previo', [])])
                if x and x.get('test_msg') in ('ok', 'ya'):
                    try:
                        fila['tarde_min'] = int(x.get('tarde_min') or 0) or self._op_tarde_min(est, x, o.get('ts'))
                    except Exception:
                        fila['tarde_min'] = 0
                    if clave not in hic or (propio and not hic[clave][0]):
                        hic[clave] = (propio, fila)
                elif x and x.get('test_msg'):                 # ❌ lo hizo y FALLÓ (no es «no lo hizo»)
                    f2 = dict(fila, pantalla=re.sub(r'^\S+\s', '', dict(self.OP_PANTALLA).get(x.get('test_msg'), '')).strip('«»'),
                              causa=re.sub(r'^\S+\s', '', dict(self.OP_EQUIPO).get(x.get('causa_cx'), '')) if x.get('causa_cx') else '')
                    if clave not in mal or (propio and not mal[clave][0]):
                        mal[clave] = (propio, f2)
                elif casa or lg.get('llegada') == 'si':
                    fal.append(fila)
                else:
                    nol.append(fila)
        return {'n': n, 'hora': o.get('hora'), 'por': o.get('por'), 'casa': bool(casa), 'hicieron': [f for _, f in hic.values()], 'fallaron': [f for _, f in mal.values()],
                'faltan': fal, 'no_llegaron': nol}

    def _etq_fila(self, y):
        return self.etq_equipo(y['codigo'], y.get('equipo', 1), y.get('equipos', 1))

    def terminar_test(self, quien, cods=None, _interno=False):
        o = self.test_abierto(cods)
        if not o:
            return 'ℹ️ No hay ningún test de conexión abierto.'
        pr_ = (self.__dict__.get('_envio_test') or {}).get(str(o.get('ts')))
        if pr_ and pr_[0] < pr_[1] and not _interno:
            return (f"⏳ <b>Todavía se están enviando los avisos del test {o['n']}</b> ({pr_[0]} de {pr_[1]}).\n"
                    "No se puede terminar todavía: espere unos segundos y vuelva a intentar.")
        e = self.estado_test(o)
        with self.lock:
            d = self.leer_json(self._f_ordenes(), {})
            for x in d.get('l') or []:
                if x.get('ts') == o.get('ts'):
                    x.update(cerrada=time.time(), cerrada_hora=time.strftime('%H:%M'), cerrada_por=quien,
                             resumen={'hicieron': len(e['hicieron']), 'tarde': sum(1 for y in e['hicieron'] if y.get('tarde_min')), 'fallaron': len(e['fallaron']), 'no_hicieron': [f"{self._etq_fila(y)} {y['nombre']}" for y in e['faltan']][:400],
                                      'no_llegaron': len(e['no_llegaron'])})
            self.guardar_json(self._f_ordenes(), d)
        self.log(f"TEST {o['n']} TERMINADO por {quien}: {len(e['hicieron'])} bien, {len(e['fallaron'])} fallaron, {len(e['faltan'])} NO lo hicieron, {len(e['no_llegaron'])} no llegaron")
        t = (f"🛑 <b>Test de conexión {o['n']} TERMINADO</b> ({o.get('hora')} → {time.strftime('%H:%M')}).\n"
             f"✅ Bien: <b>{len(e['hicieron'])}</b>{self._tarde_txt({'tarde': sum(1 for y in e['hicieron'] if y.get('tarde_min'))})} · ❌ Fallaron: <b>{len(e['fallaron'])}</b> · ⏳ NO lo hicieron: <b>{len(e['faltan'])}</b>"
             + ('' if e['casa'] else f" · ⛔ no llegaron: <b>{len(e['no_llegaron'])}</b>"))
        if e['fallaron']:
            t += (f"\n\n❌ <b>Test {o['n']} FALLIDO en {len({y['codigo'] for y in e['fallaron']})} escuela(s)</b> (con enlace arriba = problema de configuración → pedido de ticket):\n"
                  + '\n'.join(f"❌ {self._etq_fila(y)} {y['nombre'][:24]} · {y['pantalla'][:40]}" + (f" → {y['causa'][:30]}" if y.get('causa') else '') for y in e['fallaron'][:20]))
        if e['faltan']:
            t += '\n\n⏳ <b>NO lo hicieron:</b>\n' + '\n'.join(f"⏳ {self._etq_fila(y)} {y['nombre'][:28]}" + (f" 📞 {y['telefono']}" if y['telefono'] else '') for y in e['faltan'][:20])
            if len(e['faltan']) > 20:
                t += f"\n… y {len(e['faltan']) - 20} más (véalos en la web)."
        return t

    def _recordar_test(self, ts_orden):
        """⏰ Si el test sigue abierto: UN recordatorio a los que todavía no lo hacen."""
        try:
            o = self.test_abierto()
            if not o or o.get('ts') != ts_orden:
                return
            e = self.estado_test(o)
            regs = self.registros()
            from concurrent.futures import ThreadPoolExecutor
            def _uno(y):
                k = next((k_ for k_, v_ in regs.items() if nombre_propio(v_.get('nombre', '')) == y['nombre'] and y['codigo'] in self._op_cods(v_)), None)
                if k:
                    try:
                        self._enviar_sin_cap(int(k), f"⏰ <b>Recuerde:</b> el <b>TEST DE CONEXIÓN {o['n']}</b> sigue abierto y usted todavía no lo hace.\n"
                                                     f"👇 Hágalo ahora desde <b>{self.OP_APP if (self.app_publica() and not self.app_url()) else self.OP_PRUEBA.format(n=o['n'])}</b>.")
                    except Exception:
                        pass
            with ThreadPoolExecutor(max(1, min(12, int(self.cfg().get('prueba_envio_hilos') or 10)))) as ex:
                list(ex.map(_uno, e['faltan']))
            self.log(f"⏰ RECORDATORIO test {o['n']}: {len(e['faltan'])} todavía no lo hacen")
        except Exception as e_:
            self.log(f'ERROR recordatorio del test: {e_!r}')

    # ====================================================================== 🚨 ALARMA DE TEST DE CONEXIÓN
    # Cada operador / asistente recibe una tarjeta fuerte (imagen + sonido) con UN botón «▶️ COMENZAR TEST» que abre la app directo en la prueba.
    # El avance se cuenta POR ESCUELA: si el operador O el asistente la hace, esa escuela ya cumplió (el otro no recibe recordatorio).
    def alarma_activa(self):
        return not os.environ.get('MONITOR_SIN_ALARMA')

    def _f_alarmas(self):
        return self.d_rep / 'alarmas_prueba.json'

    def _alarma_imagen(self, ident, cod, escuela, hora, quien, motivo, n):
        """Tarjeta 1080x1080 estilo alarma (una por escuela y pedido; queda en reportes/alarmas/)."""
        d_ = self.d_rep / 'alarmas'
        d_.mkdir(parents=True, exist_ok=True)
        ruta = d_ / f'{ident}_{cod}.jpg'
        if ruta.is_file():
            return ruta
        from PIL import Image, ImageDraw, ImageFont
        W = 1080
        im = Image.new('RGB', (W, W), (200, 20, 20))
        dr = ImageDraw.Draw(im)
        for i in range(0, W, 120):                                   # franjas de peligro arriba y abajo
            dr.polygon([(i, 0), (i + 60, 0), (i + 120, 60), (i + 60, 60)], fill=(255, 190, 0))
            dr.polygon([(i, W - 60), (i + 60, W - 60), (i + 120, W), (i + 60, W)], fill=(255, 190, 0))

        def fuente(tam):
            for f_ in ('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf', 'C:/Windows/Fonts/arialbd.ttf', 'C:/Windows/Fonts/arial.ttf'):
                try:
                    return ImageFont.truetype(f_, tam)
                except Exception:
                    continue
            return ImageFont.load_default()

        def centrado(txt, y, tam, color=(255, 255, 255), ancho=26):
            import textwrap
            f_ = fuente(tam)
            for l_ in textwrap.wrap(str(txt), ancho) or ['']:
                w_ = dr.textlength(l_, font=f_)
                dr.text(((W - w_) / 2, y), l_, font=f_, fill=color)
                y += int(tam * 1.2)
            return y
        dr.polygon([(540, 90), (640, 270), (440, 270)], fill=(255, 190, 0))        # triángulo de alerta
        dr.text((526, 160), '!', font=fuente(110), fill=(150, 0, 0))
        y = centrado('TEST DE CONEXIÓN', 300, 100, ancho=16)
        y = centrado(f'{cod} · {escuela}', y + 20, 56, (255, 235, 150), 28)
        y = centrado(f'Pedido por {quien}  ·  {hora}', y + 20, 50, ancho=30)
        if motivo:
            y = centrado('«' + motivo + '»', y + 20, 46, (255, 235, 150), 34)
        centrado(f'PRUEBA {n}  ·  TOQUE «COMENZAR»', W - 190, 54, ancho=30)
        im.save(ruta, 'JPEG', quality=82)
        return ruta

    def _alarma_boton(self, k, v, est, n, motivo, ident):
        """Botón único: web_app con la app abierta en el paso de la prueba (clave `go`='prueba'). Si no hay app / la URL es larga: callback que inicia la prueba en el chat."""
        try:
            if self.app_publica():
                url = self._app_estado_url(k, v, est, go={'d': {'go': 'prueba', 'gn': n, 'al': 1, 'gm': str(motivo or '')[:60], 'gi': ident}})
                if len(url) < 4900:
                    return [[{'text': '▶️ COMENZAR TEST', 'web_app': {'url': url}}]]
        except Exception as e:
            self.log(f'ERROR url de alarma: {e!r}')
        return [[{'text': '▶️ COMENZAR TEST', 'callback_data': f'op:alm:go:{n}'}]]

    def _enviar_foto_alarma(self, chat, ruta, caption, inline):
        """sendPhoto (multipart) CON sonido (disable_notification=false) y el botón."""
        limite = secrets.token_hex(8)
        campos = {'chat_id': chat, 'caption': caption[:1000], 'parse_mode': 'HTML', 'disable_notification': 'false',
                  'reply_markup': json.dumps({'inline_keyboard': inline}, ensure_ascii=False)}
        partes = [f'--{limite}\r\nContent-Disposition: form-data; name="{k_}"\r\n\r\n{v_}\r\n'.encode('utf-8') for k_, v_ in campos.items()]
        partes += [f'--{limite}\r\nContent-Disposition: form-data; name="photo"; filename="{Path(ruta).name}"\r\nContent-Type: image/jpeg\r\n\r\n'.encode(),
                   Path(ruta).read_bytes(), f'\r\n--{limite}--\r\n'.encode()]
        req = urllib.request.Request(self._tg(f'bot{self.token_en_uso}/sendPhoto'), data=b''.join(partes),
                                     headers={'Content-Type': f'multipart/form-data; boundary={limite}'})
        self.bitacora_act(chat, 'out', '🚨 alarma de test ' + caption)
        self._abrir(req, 40).read()

    def _alarma_crear(self, orden, cods, chat_req):
        ident = orden['id']
        st = {'id': ident, 'n': orden['n'], 'por': orden['por'], 'motivo': orden.get('motivo', ''), 'hora': orden['hora'], 'ts': time.time(),
              'ens': self._ensayo_id(), 'chat_req': chat_req, 'cods': list(cods), 'dest': [], 'prog': {}, 'jid': (self.jornada_info() or {}).get('id', '') if self.jornada_info else ''}
        self.__dict__.setdefault('_alarmas', {})[ident] = st
        try:
            with self.lock:
                d = self.leer_json(self._f_alarmas(), {})
                d[ident] = {k_: v_ for k_, v_ in st.items() if k_ not in ('prog',)}
                for k_ in sorted(d)[:-30]:
                    d.pop(k_, None)
                self.guardar_json(self._f_alarmas(), d)
        except Exception:
            pass
        return st

    def _alarma_st(self, ident):
        st = self.__dict__.get('_alarmas', {}).get(str(ident))
        if st:
            return st
        return self.leer_json(self._f_alarmas(), {}).get(str(ident))

    def alarma_estado(self, ident):
        """⚡ Igual que _alarma_estado_calc pero guardado 10 s (antes se recalculaba TODA la lista de escuelas en cada toque de cada operador).
        Se borra solo cuando entra cualquier reporte nuevo."""
        c_ = self.__dict__.setdefault('_alest_cache', {})
        k_ = str(ident)
        h_ = c_.get(k_)
        if h_ and time.time() - h_[0] < 10:
            return h_[1]
        with self.lock:
            lk_ = self.__dict__.setdefault('_alest_locks', {}).setdefault(k_, threading.Lock())
        if h_ is not None and not lk_.acquire(blocking=False):
            return h_[1]                                  # ⚡ otro hilo ya lo está calculando: se usa el último (segundos de antigüedad), sin hacer fila
        if h_ is None:
            lk_.acquire()                                 # la primera vez: espera al que ya lo calcula (no 16 a la vez)
        try:
            h2_ = c_.get(k_)
            if h2_ and time.time() - h2_[0] < 10:
                return h2_[1]
            self._tl_memo.rep = self._reportes_sin_memo()      # ⚡ una sola lectura de reportes y recorridos para TODO el cálculo (antes 1 por equipo)
            self._tl_memo.rec = {}
            try:
                v_ = self._alarma_estado_calc(ident)
            finally:
                self._tl_memo.rep = None
                self._tl_memo.rec = None
            c_[k_] = (time.time(), v_)
            return v_
        finally:
            lk_.release()

    _tl_memo = threading.local()
    _reportes_sin_memo = reportes
    _recorrido_sin_memo = recorrido

    def reportes(self):
        m_ = getattr(self._tl_memo, 'rep', None)
        if m_ is not None:
            return m_
        return self._reportes_sin_memo()

    def recorrido(self, chat, dia=None):
        m_ = getattr(self._tl_memo, 'rec', None)
        if m_ is not None and dia is None:
            if 'd' not in m_:
                m_['d'] = self.leer_json(self._f_rec(), {})
            return m_['d'].get(str(chat))
        return self._recorrido_sin_memo(chat, dia)

    @staticmethod
    def _nombre_corto(n):
        """«CHIPRE BAJAÑA JOEL ARTURO» → «Joel Chipre» (nombre + primer apellido)."""
        t = nombre_propio(n or '').split()
        return f'{t[2]} {t[0]}' if len(t) >= 3 else ' '.join(t)

    def _equipo_gente(self, cod, n):
        """«Joel Chipre / Lissette Villalobos»: operador i / asistente i del distributivo."""
        try:
            o, a = self.personal.equipo_pares(cod)[n - 1]
            return f"{self._nombre_corto(self.personal.nombre_de(o)) if o is not None else '—'} / {self._nombre_corto(self.personal.nombre_de(a)) if a is not None else '—'}"
        except Exception:
            return '— / —'

    # ---------------------------------------------------------------- 👥 FUENTE ÚNICA del estado por EQUIPOS (web y Telegram)
    def _pruebas_idx(self):
        """{código: [reportes de prueba de hoy (desde que empezó el modo)]} — guardado según la fecha del archivo de reportes (no se recorre todo cada vez)."""
        try:
            st = self.f_rep.stat()
            firma = (st.st_mtime_ns, st.st_size, self._desde_jornada(), self._ensayo_id())
        except Exception:
            firma = None
        c = self.__dict__.get('_pidx_c')
        if c and firma is not None and c[0] == firma:
            return c[1]
        hoy, desde = time.strftime('%Y-%m-%d'), self._desde_jornada()
        idx = {}
        for x in self.reportes():
            if (x.get('tipo') == 'prueba' and x.get('origen') == 'bot_facil' and x.get('estado_reporte', 'completo') == 'completo'
                    and str(x.get('fecha', '')).startswith(hoy) and str(x.get('fecha', '')) >= desde):
                idx.setdefault(x.get('codigo'), []).append(x)
        self.__dict__['_pidx_c'] = (firma, idx)
        return idx

    def equipos_estado(self, cod, n, reps=None):
        """Estado de la prueba n de un recinto POR EQUIPO — la ÚNICA función que usan la web, Telegram y las alarmas.
        {'codigo','n','equipos':K,'hechos':h,'faltan':K-h,'items':[…por equipo…],'faltan_equipos':[…],'resumen','texto'}.
        `reps` = reportes del recinto (por defecto los de hoy)."""
        K = self.equipos_de(cod)
        if reps is None:
            reps = self._pruebas_idx().get(cod, [])
        esc = ((self.buscar(cod) or {}).get('localidad') or (self.buscar(cod) or {}).get('recinto', ''))
        items = []
        for i in range(1, K + 1):
            l = [y for y in reps if y.get('tipo') == 'prueba' and y.get('prueba_n') == n and (y.get('punto') == i or (y.get('punto') is None and i == 1))]
            rs = resolver_prueba(l) if l else None
            it = {'equipo': i, 'equipos': K, 'gente': self._equipo_gente(cod, i), 'hecho': False, 'estado': 'falta', 'etiqueta': self.etq_equipo(cod, i, K)}
            if rs:
                g = rs['ganador']
                cr = credito_prueba(g)
                it.update(hecho=cr['ok'], estado='bien' if cr['ok'] else 'mal', hizo=cr['nombre'], hizo_rol=cr['rol'], hizo_hora=cr['hora'],
                          tambien=[credito_prueba(y) for y in rs['tambien']], fallo_previo=[credito_prueba(y) for y in rs['fallo_previo']],
                          credito=f"hecho por {cr['nombre']} ({cr['rol']}) {cr['hora']}" if cr['ok'] else f"falló {cr['nombre']} ({cr['rol']}) {cr['hora']}")
                if cr['ok'] and it['fallo_previo']:
                    it['credito'] += f" · falló {it['fallo_previo'][0]['nombre']} · luego OK por {cr['nombre']}"
                if it['tambien']:
                    it['credito'] += ' · también lo hizo ' + ', '.join(f"{y['nombre']} {y['hora']}" for y in it['tambien'])
            items.append(it)
        h = sum(1 for it in items if it['hecho'])
        pend = [{'equipo': it['equipo'], 'gente': it['gente']} for it in items if not it['hecho']]
        if K > 1:
            texto = (f"⚠️ {cod} · {esc}: faltan {K - h} de {K} equipos (prueba {n}) — " + ', '.join(f"equipo {x['equipo']} ({x['gente']})" for x in pend)) if pend \
                else f"✅ {cod} · {esc}: tests de conexión: {K} de {K} equipos"
        else:
            texto = f"{'✅' if h else '⏳'} {cod} · {esc}: test {n} {'hecho' if h else 'pendiente'}"
        return {'codigo': cod, 'escuela': esc, 'n': n, 'equipos': K, 'hechos': h, 'faltan': K - h, 'items': items, 'faltan_equipos': pend,
                'resumen': f"tests de conexión: {h} de {K} equipos", 'texto': texto}

    def equipos_ficha(self, cod, ns=(1, 2, 3)):
        """Para la ficha del recinto en la web: cuántos equipos tiene y cómo va cada prueba."""
        K = self.equipos_de(cod)
        extra = sorted({int(o['n']) for o in self.ordenes_hoy() if isinstance(o.get('n'), int) and o['n'] > 3})
        return {'equipos': K, 'pares': [{'equipo': i, 'gente': self._equipo_gente(cod, i)} for i in range(1, K + 1)],
                'pruebas': [self.equipos_estado(cod, n) for n in list(ns) + extra]}

    def _alarma_estado_calc(self, ident):
        """Avance POR EQUIPO de un pedido de test (lo usa Telegram y la web: GET /api/prueba_estado?id=…).
        Equipo = operador i + asistente i del recinto (casi todos tienen 1; 63 tienen 2 o 3): cuenta UNA prueba por equipo,
        la primera que salió bien, la mande el operador O el asistente DE ESE equipo."""
        st = self._alarma_st(ident)
        if not st:
            return None
        n = st['n']
        porcod = {}
        for k, v in list(self.registros().items()):
            if self.es_op_facil(v) and not v.get('demo_op'):
                for c in self._op_cods(v):
                    porcod.setdefault(c, []).append((int(k), v))
        esc = []
        multi = False
        for c in st['cods']:
            rec = self.buscar(c) or {}
            K = self.equipos_de(c)
            multi = multi or K > 1
            eqs = {i: {'op': '', 'asis': '', 'det': None, 'ks': [], 'est': None} for i in range(1, K + 1)}
            for k, v in porcod.get(c, []):
                nom = nombre_propio(v.get('nombre', ''))
                rol = (v.get('roles') or {}).get(c, 'operador')
                try:
                    est_ = self._op_hoy(k, v, c)
                    i = est_.get('equipo', 1)
                except Exception:
                    est_, i = None, 1
                g = eqs.get(i) or eqs[1]
                g['ks'].append(k)
                if rol == 'asistente':
                    g['asis'] = g['asis'] or nom
                else:
                    g['op'] = g['op'] or nom
                dt = ((est_ or {}).get('pruebas_det') or {}).get(n)
                if dt and not g['det']:
                    g['det'], g['est'] = dt, est_
            for i in range(1, K + 1):
                g = eqs[i]
                dt = g['det']
                x = dt['ganador'] if dt else None
                hecha = bool(x and x.get('test_msg') in ('ok', 'ya'))
                tarde, cr = 0, None
                if hecha:
                    cr = credito_prueba(x)
                    tarde = int(x.get('tarde_min') or 0) or self._op_tarde_min(g['est'], x, ident, any(f'{k_}:{c}' in (st.get('tarde_av') or {}) for k_ in g['ks']))
                it = {'codigo': c, 'escuela': (rec.get('localidad') or rec.get('recinto', ''))[:120], 'hecho': hecha, 'operador': g['op'], 'asistente': g['asis'],
                      'hizo': cr['nombre'] if cr else '', 'hizo_rol': cr['rol'] if cr else '', 'hizo_hora': cr['hora'] if cr else '', 'hizo_chat': str(x.get('chat_id')) if hecha else '',
                      'tarde_min': tarde, 'equipo': i, 'equipos': K, 'etiqueta': self.etq_equipo(c, i, K),
                      'tambien': [credito_prueba(y) for y in (dt['tambien'] if dt else [])],
                      'fallo_previo': [credito_prueba(y) for y in (dt['fallo_previo'] if dt else [])]}
                if cr:
                    it['credito'] = f"hecho por {cr['nombre']} ({cr['rol']}) {cr['hora']}"
                    if it['fallo_previo']:
                        f0 = it['fallo_previo'][0]
                        it['credito'] += f" · falló {f0['nombre']} · luego OK por {cr['nombre']}"
                    if it['tambien']:
                        it['credito'] += ' · también lo hizo ' + ', '.join(f"{y['nombre']} {y['hora']}" for y in it['tambien'])
                esc.append(it)
        # 🏫 por recinto: «tests de conexión: 3 de 5 equipos»
        pr_c = {}
        for x in esc:
            d_ = pr_c.setdefault(x['codigo'], [0, 0])
            d_[0] += 1
            d_[1] += x['hecho']
        for x in esc:
            x['recinto_equipos'], x['recinto_hechos'] = pr_c[x['codigo']]
            x['recinto_faltan'] = x['recinto_equipos'] - x['recinto_hechos']
        recintos = []
        for c, (K_, h_) in pr_c.items():
            if K_ < 2:
                continue
            q = self.equipos_estado(c, n)
            recintos.append({'codigo': c, 'escuela': q['escuela'], 'grupo': (self.buscar(c) or {}).get('grupo', ''), 'equipos': K_, 'hechos': q['hechos'], 'faltan': q['faltan'],
                             'faltan_equipos': q['faltan_equipos'], 'resumen': q['resumen'], 'texto': q['texto']})
        faltan = [{k_: e[k_] for k_ in ('codigo', 'escuela', 'operador', 'asistente', 'equipo', 'equipos', 'etiqueta')} for e in esc if not e['hecho']]
        return {'id': st['id'], 'n': n, 'pedido_por': st['por'], 'motivo': st.get('motivo', ''), 'hora': st['hora'], 'total': len(esc),
                'hechos': len(esc) - len(faltan), 'tarde': sum(1 for x in esc if x['hecho'] and x.get('tarde_min')), 'faltan': faltan, 'escuelas': esc,
                'por_equipo': multi, 'unidad': 'equipos' if multi else 'escuelas', 'escuelas_n': len(pr_c),
                'recintos': recintos, 'recintos_faltan': sum(1 for x in recintos if x['faltan'])}

    def _alarma_avisar_sups(self, st, e, cuando):
        """Al supervisor de grupo de cada recinto con varios equipos: UN aviso con los recintos a los que les faltan equipos (solo en el recordatorio y en el resumen final)."""
        try:
            rc = [x for x in (e.get('recintos') or []) if x['faltan']]
            if not rc:
                return 0
            enviados = 0
            for k, v in list(self.registros().items()):
                if v.get('estado') != 'aprobado' or not v.get('supervisor') or not v.get('grupo_sup'):
                    continue
                grs = set(str(v['grupo_sup']).split(' / '))
                mis = [x for x in rc if x['grupo'] in grs]
                if not mis:
                    continue
                import html as _h
                t = (f"🚨 <b>Test {st['n']} · {cuando}:</b> recintos de su grupo a los que les faltan equipos\n"
                     + '\n'.join(_h.escape(x['texto']) for x in mis[:15]) + (f"\n… y {len(mis) - 15} más" if len(mis) > 15 else ''))
                try:
                    self.enviar(int(k), t)
                    enviados += 1
                except Exception:
                    pass
            self.log(f"🚨 test {st['n']} ({cuando}): {len(rc)} recinto(s) con equipos pendientes → {enviados} supervisor(es) de grupo avisados")
            return enviados
        except Exception as ex:
            self.log(f'ERROR aviso de equipos pendientes a supervisores: {ex!r}')
            return 0

    def _alarma_enviar(self, k, v, est, orden, cod, cap=None):
        """La tarjeta de alarma a UNA persona (operador / asistente)."""
        rec = self.buscar(cod) or {}
        esc = (rec.get('localidad') or rec.get('recinto', ''))[:120]
        import html as _h
        quien, motivo, n = orden['por'], orden.get('motivo', ''), orden['n']
        cap = cap or (f"🚨 <b>TEST DE CONEXIÓN</b> pedido por <b>{_h.escape(quien)}</b> · {orden['hora']}\n"
                      + (f"📝 {_h.escape(motivo)}\n" if motivo else '') + "👇 Toque <b>▶️ COMENZAR</b>")
        btn = self._alarma_boton(k, v, est, n, motivo, orden['id'])
        try:
            ruta = self._alarma_imagen(orden['id'], cod, esc, orden['hora'], quien, motivo, n)
            self._enviar_foto_alarma(k, ruta, cap, btn)
        except Exception as e:
            self.log(f'ERROR alarma con imagen a {k}: {e!r} → va como texto')
            self.enviar(k, cap, inline=btn)
        st = self._alarma_st(orden['id'])
        if st is not None:
            with self.lock:
                st.setdefault('dest', []).append([k, cod, (est or {}).get('equipo', 1)])

    @staticmethod
    def _alarma_unidad(e):
        """«505 equipos (496 escuelas)» si algún recinto tiene varios equipos; «496 escuelas» si no."""
        return f"{e['total']} equipos ({e.get('escuelas_n', e['total'])} escuelas)" if e.get('por_equipo') else f"{e['total']} escuelas"

    @staticmethod
    def _alarma_rec_txt(e):
        n_ = e.get('recintos_faltan') or 0
        return f"\n🏫 {n_} recinto(s) con equipos pendientes" if e.get('por_equipo') and n_ else ''

    def _alarma_ver_faltan(self, ident, tope=40):
        e = self.alarma_estado(ident)
        if not e:
            return 'ℹ️ Ese pedido ya no está disponible.'
        import html as _h
        if not e['faltan']:
            return f"✅ <b>Test {e['n']}: los {e['total']} equipos ya lo hicieron.</b>" if e.get('por_equipo') else f"✅ <b>Test {e['n']}: las {e['total']} escuelas ya lo hicieron.</b>"
        multi_c = {x['codigo'] for x in (e.get('recintos') or [])}
        l = [f"⏳ <b>Faltan {len(e['faltan'])} de {e['total']}{' equipos' if e.get('por_equipo') else ''}</b> · test {e['n']} ({e['hora']})"]
        for f in [x for x in e['faltan'] if x['codigo'] not in multi_c][:tope]:
            gente = ' · '.join(x for x in ((f"Op: {f['operador']}" if f['operador'] else ''), (f"Asis: {f['asistente']}" if f['asistente'] else '')) if x) or 'nadie entró al bot'
            l.append(f"• <b>{f.get('etiqueta') or f['codigo']}</b> {_h.escape(f['escuela'])} — {_h.escape(gente)}")
        rc = sorted([x for x in (e.get('recintos') or []) if x['faltan']], key=lambda x: (x['hechos'] == 0, x['codigo']))   # primero los que ya tienen algún equipo hecho
        if rc:
            l.append('\n🏫 <b>Recintos con varios equipos</b> (faltan X de K equipos):')
            for x in rc[:25]:
                l.append(_h.escape(x['texto']))
            if len(rc) > 25:
                l.append(f"… y {len(rc) - 25} recintos más")
        return '\n'.join(l)[:4000]

    def _alarma_chats_progreso(self, st):
        c = set()
        if st.get('chat_req'):
            c.add(int(st['chat_req']))
        for k, v in list(self.registros().items()):
            if v.get('estado') == 'aprobado' and v.get('avisos') and not v.get('demo_op'):
                c.add(int(k))                                  # administradores
        try:
            c.update(int(x) for x in self.chats_generales())    # supervisores generales
        except Exception:
            pass
        return sorted(c)

    def _alarma_hilo(self, ident):
        """Sigue el pedido: avisa «su compañero ya lo hizo», UN recordatorio (3 min), avance en vivo (≤1 edición / 30 s) y el resultado final."""
        try:
            c = self.cfg()
            tick = max(0.2, float(c.get('alarma_tick_s') or 15))
            rec_s = float(c.get('alarma_recordar_s') or 180)
            fin_s = float(c.get('alarma_final_min') or 15) * 60
            edit_s = float(c.get('alarma_edit_s') or 30)
            st = self._alarma_st(ident)
            if not st:
                return
            import html as _h
            t0 = time.time()
            rec_ok, comp_ok, ult_edit, ult_txt = False, set(), 0.0, ''
            chats = self._alarma_chats_progreso(st)
            e0 = self.alarma_estado(ident)
            msgs = {}
            for ch in chats:
                r_ = self.enviar(ch, f"🚨 <b>Test {st['n']} pedido a {self._alarma_unidad(e0)}</b>\n👤 {_h.escape(st['por'])} · {st['hora']}"
                                      + (f"\n📝 {_h.escape(st['motivo'])}" if st.get('motivo') else '') + f"\n\n✅ hechos <b>{e0['hechos']}/{e0['total']}</b>{self._tarde_txt(e0)} · ⏳ faltan <b>{len(e0['faltan'])}</b>{self._alarma_rec_txt(e0)}",
                                 inline=[[{'text': '📋 Ver quién falta', 'callback_data': f'op:alm:falta:{ident}'}]])
                if isinstance(r_, dict) and r_.get('message_id'):
                    msgs[ch] = r_['message_id']
            ult_txt = f"{e0['hechos']}/{e0['total']}/{e0.get('tarde', 0)}"
            while True:
                time.sleep(tick)
                if (self.jornada_info() or {}).get('id', '') != st.get('jid', ''):
                    return                                      # cambió el modo: se acabó este pedido
                e = self.alarma_estado(ident)
                hechas = {(x['codigo'], x.get('equipo', 1)) for x in e['escuelas'] if x['hecho']}
                hizo = {(x['codigo'], x.get('equipo', 1)): x for x in e['escuelas'] if x['hecho']}
                for d_ in list(st.get('dest') or []):       # ✅ su compañero(a) (la pareja de SU equipo) ya lo hizo
                    k, cod = d_[0], d_[1]
                    v = self.registros().get(str(k)) or {}
                    ke = (cod, d_[2] if len(d_) > 2 else self.equipo_persona(v, cod)[0])
                    if ke in hechas and (k, cod) not in comp_ok:
                        comp_ok.add((k, cod))
                        h_ = hizo.get(ke) or {}
                        if str(k) != h_.get('hizo_chat'):         # solo a la PAREJA (no al que la hizo ni a los otros equipos del recinto)
                            try:
                                self.enviar(k, f"✅ Su compañero(a) <b>{_h.escape(h_.get('hizo', ''))}</b> ya hizo el test de {'su equipo' if self.equipos_de(cod) > 1 else 'esta escuela'}"
                                               f"{' a las ' + h_['hizo_hora'] if h_.get('hizo_hora') else ''}: <b>no hace falta que lo haga</b>.")
                            except Exception:
                                pass
                if not rec_ok and time.time() - t0 >= rec_s:      # ⏰ UN recordatorio (con sonido) a los que su escuela todavía no cumplió
                    rec_ok = True
                    self._alarma_avisar_sups(st, e, 'recordatorio')
                    for d_ in list(st.get('dest') or []):
                        k, cod = d_[0], d_[1]
                        try:
                            v = self.registros().get(str(k)) or {}
                            est = self._op_hoy(k, v, cod)
                            if (cod, est.get('equipo', 1)) in hechas:
                                continue
                            self.enviar(k, f"⏰ <b>Recuerde: test de conexión pendiente</b> (pedido por {_h.escape(st['por'])} · {st['hora']})", inline=self._alarma_boton(k, v, est, st['n'], st.get('motivo', ''), ident))
                        except Exception as ex:
                            self.log(f'ERROR recordatorio de alarma {k}: {ex!r}')
                nuevo = f"{e['hechos']}/{e['total']}/{e.get('tarde', 0)}"
                if nuevo != ult_txt and time.time() - ult_edit >= edit_s:
                    ult_txt, ult_edit = nuevo, time.time()
                    for ch, mid in msgs.items():
                        self.editar(ch, mid, f"🚨 <b>Test {st['n']}</b> · pedido a {self._alarma_unidad(e)}\n✅ hechos <b>{e['hechos']}/{e['total']}</b>{self._tarde_txt(e)} · ⏳ faltan <b>{len(e['faltan'])}</b>{self._alarma_rec_txt(e)}",
                                    inline=[[{'text': '📋 Ver quién falta', 'callback_data': f'op:alm:falta:{ident}'}]])
                if not e['faltan'] or time.time() - t0 >= fin_s:
                    if e['faltan']:
                        fin = f"⏱️ <b>Resultado a los {int(fin_s // 60)} min:</b> {e['hechos']}/{e['total']}{self._tarde_txt(e)}; faltan: " + ', '.join(f"{x.get('etiqueta') or x['codigo']}" for x in e['faltan'][:40]) + ('…' if len(e['faltan']) > 40 else '')
                    else:
                        fin = f"✅ <b>Test {st['n']} completo:</b> {'los' if e.get('por_equipo') else 'las'} {e['total']} {e.get('unidad', 'escuelas')} lo hicieron{self._tarde_txt(e)}."
                    for ch in chats:
                        self.enviar(ch, fin)
                    if e['faltan']:
                        self._alarma_avisar_sups(st, e, 'resumen final')
                    return
        except Exception as e_:
            self.log(f'ERROR seguimiento de la alarma: {e_!r}')

    retiro_activo_cb = None        # lo pone servidor.py: (cod, chat) → el retiro de hoy que no se canceló, o None
    retiro_cancelar_cb = None      # lo pone servidor.py: (cod, chat, quien, auto=False, motivo='') → el retiro anulado, o None

    def _app_retiro(self, chat, r, cod, d):
        """🚪 «Me retiro»: (1) si YA registró su retiro hoy, no se repite: se le dice la hora y puede «↩️ Me equivoqué»; (2) si todavía no marcó su
        llegada, se pide confirmar; (3) si no, se registra."""
        try:
            act = self.retiro_activo_cb(cod, chat) if self.retiro_activo_cb else None
        except Exception:
            act = None
        if act and not d.get('forzar'):
            return self.enviar(chat, f"ℹ️ <b>Usted ya registró su retiro</b> a las {str(act.get('fecha', ''))[11:16]} "
                                     f"({'dejó el equipo APAGADO' if act.get('equipo') == 'apagado' else 'dejó el equipo PRENDIDO'}).\n\n"
                                     "Si se equivocó y sigue trabajando, toque <b>↩️ Me equivoqué</b>.",
                               inline=[[{'text': '↩️ Me equivoqué, sigo trabajando', 'callback_data': f'op:ret:c:{cod}'}],
                                       [{'text': '🏠 Volver', 'callback_data': 'op:ret:v'}]])
        try:
            sin_llegada = self._op_hoy(chat, r, cod).get('llegada') is None
        except Exception:
            sin_llegada = False
        if sin_llegada and not d.get('confirmado'):
            self.__dict__.setdefault('_retiro_pend', {})[chat] = (cod, dict(d), time.time())
            return self.enviar(chat, "⚠️ <b>Todavía no marcó su llegada</b> al recinto.\n¿Seguro que se retira?",
                               inline=[[{'text': '✅ Sí, me retiro', 'callback_data': f'op:ret:s:{cod}'}], [{'text': '🏠 Volver', 'callback_data': 'op:ret:v'}]])
        return self._app_retiro_hacer(chat, r, cod, d)

    def _app_retiro_hacer(self, chat, r, cod, d):
        fr = self._relay_bajar(chat, cod, d.get('fotos')) if d.get('fotos') else {}
        if fr.get('retiro'):
            import html
            rec = self.buscar(cod) or {}
            cab = (f"🚪📦 <b>SE RETIRÓ · todo guardado en el kit</b>\n🏫 {cod} · {html.escape(rec.get('localidad') or rec.get('recinto', ''))}"
                   f"\n👤 {html.escape(nombre_propio(r.get('nombre', '')))} · 📱 {r.get('telefono', '')}")
            for c in self.destinatarios({'grupo': rec.get('grupo', '')}, chat):
                try:
                    self._enviar_foto_sin_cap(c, self.d_fotos / fr['retiro']['foto'], cab)
                except Exception:
                    pass
            d['foto_retiro'] = fr['retiro']['foto']
        try:
            txt = self.retiro_cb(chat, r, cod, d) if self.retiro_cb else '⚠️ Todavía no está disponible.'
        except Exception as e:
            self.log(f'ERROR retiro app {chat}: {e!r}')
            txt = '⚠️ No se pudo registrar. Intente otra vez.'
        return self.enviar(chat, txt, self._op_teclado(chat, r))

    def _retiro_cb(self, q):
        """Botones del retiro: «↩️ Me equivoqué» (op:ret:c), «✅ Sí, me retiro» (op:ret:s), «🏠 Volver» (op:ret:v)."""
        d = str(q.get('data', '')).split(':')
        chat = (q.get('message') or {}).get('chat', {}).get('id')
        try:
            self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
        except Exception:
            pass
        r = self.registros().get(str(chat), {})
        acc, cod = (d[2] if len(d) > 2 else 'v'), (d[3] if len(d) > 3 else '')
        if acc == 'c' and cod and self.retiro_cancelar_cb:
            ev = self.retiro_cancelar_cb(cod, chat, nombre_propio(r.get('nombre', '')))
            if ev:
                return self.enviar(chat, f"↩️ Listo: se anuló su retiro de las {str(ev.get('fecha', ''))[11:16]}. Su supervisor ya fue avisado. Siga trabajando.",
                                   self._op_teclado(chat, r))
            return self.enviar(chat, 'ℹ️ No tiene ningún retiro activo.', self._op_teclado(chat, r))
        if acc == 's':
            p_ = (self.__dict__.get('_retiro_pend') or {}).pop(chat, None)
            if p_ and time.time() - p_[2] < 1800:
                return self._app_retiro_hacer(chat, r, p_[0], dict(p_[1], confirmado=True))
            return self.op_menu(chat, r)
        (self.__dict__.get('_retiro_pend') or {}).pop(chat, None)
        return self.op_menu(chat, r)

    def _pareja_cb(self, q):
        """«🏠 Volver» / «🔁 Hacerla igual» del aviso «su compañero ya hizo la prueba»."""
        d = str(q.get('data', '')).split(':')
        chat = (q.get('message') or {}).get('chat', {}).get('id')
        try:
            self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
        except Exception:
            pass
        r = self.registros().get(str(chat), {})
        if len(d) >= 4 and d[2] == 'i' and d[3].isdigit():
            return self.op_prueba(chat, r, int(d[3]), igual=True)
        return self.op_menu(chat, r)

    def _alarma_cb(self, q):
        """Botones de la alarma: «📋 Ver quién falta» y (sin app) «▶️ COMENZAR TEST» que inicia la prueba en el chat."""
        d = str(q.get('data', '')).split(':')
        chat = (q.get('message') or {}).get('chat', {}).get('id')
        try:
            self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
        except Exception:
            pass
        if len(d) >= 4 and d[2] == 'falta':
            return self.enviar(chat, self._alarma_ver_faltan(d[3]))
        if len(d) >= 4 and d[2] == 'go' and d[3].isdigit():
            return self.procesar({'update_id': 0, 'message': {'message_id': 0, 'date': int(time.time()), 'chat': {'id': chat, 'type': 'private'},
                                                               'from': q.get('from') or {'id': chat}, 'text': self.OP_PRUEBA.format(n=int(d[3]))}})
        return None

    def _orden_prueba(self, chat, r, n, cods=None, cerrar_anterior=True, motivo=''):
        if not self._jornada_modo():
            self.log(f'ORDEN prueba {n} RECHAZADA (sin jornada activa) · {chat}')
            return self.SIN_JORNADA_TXT
        hora = time.strftime('%H:%M')
        quien = nombre_propio(r.get('nombre', '')) + (f" ({self.cargo_txt(r)})" if self.cargo_txt(r) else '')
        espera_min = max(0.0, float(self.cfg().get('prueba_espera_min', 5) or 0))
        with self.lock:
            d = self.leer_json(self._f_ordenes(), {})
            if d.get('dia') != time.strftime('%Y-%m-%d'):
                d = {'dia': time.strftime('%Y-%m-%d'), 'l': []}
            # ⏳ anti-spam: si hace menos de 5 min ya se mandó una orden a las MISMAS escuelas, hay que esperar
            # (Telegram puede tomar como spam muchos mensajes seguidos a la misma gente y restringir el bot)
            for o in reversed(d['l']):
                pasado = time.time() - float(o.get('ts') or 0)
                if not o.get('ts') or pasado >= espera_min * 60 or (o.get('ens') or '') != self._ensayo_id():
                    continue
                if o.get('cods') and cods and not (set(o['cods']) & set(cods)):
                    continue                          # otras escuelas: no se cruzan
                falta_s = int(espera_min * 60 - pasado) + 1
                self.log(f'ORDEN prueba {n} EN ESPERA ({falta_s} s) · pedida por {quien} · la anterior fue a las {o.get("hora")}')
                return (f"⏳ <b>Espere {falta_s // 60} min {falta_s % 60:02d} s</b> para volver a mandar la orden.\n\n"
                        f"Hace menos de {int(espera_min)} minutos ({o.get('hora')}, {o.get('por', '')}) ya se envió la prueba {o.get('n')} a estas escuelas. "
                        "Si se mandan muchos mensajes seguidos a las mismas personas, Telegram puede tomarlo como SPAM y bloquear el bot.\n\n"
                        "💡 Los test de conexión se dejan activos un buen rato: a los que YA la hicieron no se les vuelve a mandar nada.")
            ab_ = self.test_abierto(cods, d)
            if ab_:
                pr_ = (self.__dict__.get('_envio_test') or {}).get(str(ab_.get('ts')))
                if pr_ and pr_[0] < pr_[1]:
                    return (f"⏳ <b>Todavía se están enviando los avisos del test {ab_['n']}</b> ({pr_[0]} de {pr_[1]}).\n"
                            "Espere a que terminen de salir y vuelva a intentar.")
                if not cerrar_anterior:
                    return f"❓ El <b>test {ab_['n']}</b> sigue abierto. Termínelo primero."
        cerrado_txt = ''
        if ab_:
            cerrado_txt = self.terminar_test(quien, cods, _interno=True) + '\n\n'
        with self.lock:
            d = self.leer_json(self._f_ordenes(), {})
            if d.get('dia') != time.strftime('%Y-%m-%d'):
                d = {'dia': time.strftime('%Y-%m-%d'), 'l': []}
            motivo = re.sub(r'\s+', ' ', str(motivo or '')).strip()[:120]
            d['l'].append({'n': n, 'hora': hora, 'ts': time.time(), 'por': quien, 'chat': chat, 'grupos': [], 'casa': self.pruebas_casa(), 'ens': self._ensayo_id(),
                           **({'cods': cods} if cods else {}), **({'motivo': motivo} if motivo else {})})
            self.guardar_json(self._f_ordenes(), d)
            ts_orden = d['l'][-1]['ts']
        orden_al = {'id': str(ts_orden), 'n': n, 'por': quien, 'motivo': motivo, 'hora': hora}
        self._tl.ult_alarma = orden_al['id']
        casa = self.pruebas_casa()
        ya_av = self.__dict__.setdefault('_aviso_llegada', {})      # a quien no llegó: máx. 1 recordatorio cada 20 min (no llenarle el chat)
        porcod = {}
        for k, v in list(self.registros().items()):
            if self.es_op_facil(v) and not v.get('demo_op'):
                for c in self._op_cods(v):
                    porcod.setdefault(c, []).append((int(k), v))
        gente = {}
        try:
            for p_ in (self.personal.lista() if self.personal else []):
                if p_.get('rol') in ('operador', 'asistente') and p_.get('codigo') and not p_.get('inactivo'):
                    gente.setdefault(p_['codigo'], []).append(p_)
        except Exception:
            pass
        objetivo = cods or sorted(set(gente) | set(porcod))
        env, hechas, falta, cola = 0, 0, [], []
        hechas_eq = set()       # cola: los mensajes salen en segundo plano (con 500 operadores tardaba 2 min y el panel daba error)
        for c in objetivo:
            nom = ((self.buscar(c) or {}).get('localidad') or (self.buscar(c) or {}).get('recinto', ''))
            if c not in porcod:
                tel = ', '.join(f"{nombre_propio(p_.get('nombre', '')).split(' ')[0]} {p_.get('celular', '')}".strip() for p_ in gente.get(c, [])[:2])
                falta.append(('📵', c, nom, 'nadie de esta escuela entró al bot' + (f' · 📞 {tel}' if tel else '')))
                continue
            for k, v in porcod[c]:
                est = self._op_hoy(k, v, c)
                x = est['pruebas'].get(n)
                if x and x.get('test_msg') in ('ok', 'ya'):
                    hechas_eq.add((c, est.get('equipo', 1)))
                    hechas = len(hechas_eq)
                    continue
                lg = est['llegada']
                nombre = nombre_propio(v.get('nombre', '')).split(' ')[0]
                tel = v.get('telefono', '')
                if (casa or (lg and lg.get('llegada') == 'si' and lg.get('escuela_abierta') != 'no')) and self.alarma_activa():
                    cola.append((k, v, est, '', ('alarma', c)))      # 🚨 tarjeta de alarma (imagen + botón COMENZAR) en vez de un texto
                    env += 1
                    continue
                if casa or (lg and lg.get('llegada') == 'si' and lg.get('escuela_abierta') != 'no'):
                    cola.append((k, v, est, f"📢 <b>Su supervisor {quien} pide:</b>\n\n📶 <b>REALICE LA PRUEBA DE CONEXIÓN {n} AHORA</b> ({hora})\n\n"
                                        + ("🏠 <b>Modo casa:</b> puede hacerla desde donde esté" + (" (primero registre su llegada en la app)" if not (lg and lg.get('llegada') == 'si') else '') + ".\n\n" if casa else '')
                                        + f"👇 Toque <b>{self.OP_APP if (self.app_publica() and not self.app_url()) else self.OP_PRUEBA.format(n=n)}</b>."))
                    env += 1
                    continue
                if self._op_viaje_activo(est) or (est.get('traslado') or {}).get('app'):
                    por = 'va en camino, todavía no llega'
                elif lg and lg.get('llegada') == 'no':
                    por = 'avisó que NO pudo llegar'
                elif lg and lg.get('escuela_abierta') == 'no':
                    por = 'la escuela está CERRADA'
                else:
                    por = 'NO ha llegado al recinto (no inició su día)'
                falta.append(('⛔', self.etq_equipo(c, est.get('equipo', 1), est.get('equipos', 1)), nom, f"{nombre}: {por}" + (f' · 📞 {tel}' if tel else '')))
                if time.time() - ya_av.get(k, 0) < 20 * 60:
                    continue                          # ya se le recordó hace poco: no se le repite
                ya_av[k] = time.time()
                cola.append((k, v, est, f"📢 Su supervisor pidió la <b>prueba de conexión {n}</b>, pero usted <b>todavía no registra su llegada</b>"
                                        + (".\n🏠 <b>Modo casa:</b> puede hacerlo desde donde esté.\n" if casa else " al recinto.\n")
                                        + f"👇 Toque <b>{self.OP_APP if (self.app_publica() and not self.app_url()) else self.OP_LLEGUE}</b>" + (" y siga los pasos." if casa else " cuando llegue.")))

        def _mandar(cola=cola):
            """⚡ Envío RÁPIDO: varios a la vez (Telegram admite ~25 por segundo), primero los OPERADORES y,
            después de una pausa corta, los ASISTENTES. Queda registrado cuánto tardó (Configuración → Estado de la PC)."""
            from concurrent.futures import ThreadPoolExecutor
            es_asis = lambda v: all((v.get('roles') or {}).get(c_) == 'asistente' for c_ in self._op_cods(v)) if self._op_cods(v) else False
            ya_ = lambda x: 'todavía no registra su llegada' in x[3]      # primero los que YA están en el recinto (son los que hacen la prueba)
            ops = sorted([x for x in cola if not es_asis(x[1])], key=ya_)
            asis = sorted([x for x in cola if es_asis(x[1])], key=ya_)
            res = {'n': n, 'por': quien, 'inicio': time.strftime('%Y-%m-%d %H:%M:%S'), 'operadores': len(ops), 'asistentes': len(asis), 'errores': 0}
            t0 = time.time()
            pr_ = self.__dict__.setdefault('_envio_test', {}).setdefault(str(ts_orden), [0, len(cola)])
            lk_ = threading.Lock()

            def _uno(x):
                k, v, est, txt = x[:4]
                try:
                    if len(x) > 4 and x[4] and x[4][0] == 'alarma':
                        self._alarma_enviar(k, v, est, orden_al, x[4][1])
                    else:
                        self._enviar_sin_cap(k, txt, self._op_teclado(k, v, est))
                except Exception as e:
                    res['errores'] += 1
                    self.log(f'ERROR aviso de prueba a {k}: {e!r}')
                finally:
                    with lk_:
                        pr_[0] += 1
            hilos = max(1, min(12, int(self.cfg().get('prueba_envio_hilos') or 10)))
            with ThreadPoolExecutor(hilos) as ex:
                list(ex.map(_uno, ops))
            res['seg_operadores'] = round(time.time() - t0, 1)
            if asis:
                time.sleep(max(0, float(self.cfg().get('prueba_espera_asistentes_seg') or 15)))
                t1 = time.time()
                with ThreadPoolExecutor(hilos) as ex:
                    list(ex.map(_uno, asis))
                res['seg_asistentes'] = round(time.time() - t1, 1)
            res['seg_total'] = round(time.time() - t0, 1)
            res['fin'] = time.strftime('%Y-%m-%d %H:%M:%S')
            pr_[0] = pr_[1]
            self.log(f"⏱️ AVISO prueba {n}: {len(ops)} operadores en {res['seg_operadores']} s"
                     + (f", {len(asis)} asistentes en {res.get('seg_asistentes')} s (después de la pausa)" if asis else '')
                     + f" · total {res['seg_total']} s · {res['errores']} error(es)")
            try:
                with self.lock:
                    f_ = self.d_rep / 'pruebas_envios.json'
                    l_ = self.leer_json(f_, [])
                    l_.append(res)
                    self.guardar_json(f_, l_[-60:])
            except Exception:
                pass
        if self.alarma_activa():
            self._alarma_crear(orden_al, objetivo, chat)
            threading.Thread(target=self._alarma_hilo, args=(orden_al['id'],), daemon=True, name='alarma_prueba').start()
        if getattr(self, '_orden_en_linea', False):
            _mandar()
        else:
            threading.Thread(target=_mandar, daemon=True, name='aviso_prueba').start()
            rmin = float(self.cfg().get('prueba_recordar_min', 10) or 0)
            if rmin > 0:                                # ⏰ un recordatorio a los que aún no la hacen (si el test sigue abierto)
                tm_ = threading.Timer(rmin * 60, self._recordar_test, args=(ts_orden,))
                tm_.daemon = True
                tm_.start()
        self.log(f"ORDEN prueba {n} por {quien}: {env} avisados, {len(falta)} no pueden, {hechas} ya la hicieron")
        t = cerrado_txt + (f"📢 <b>Prueba {n} pedida</b> a las {hora}" + (f" a {len(objetivo)} escuela(s)" if cods else '') + ".\n\n"
             f"✅ Se avisó a <b>{env}</b> operador(es)" + (" (🏠 modo casa: a todos los inscritos)" if casa else " que están en su recinto") + ".\n"
             + (f"👍 {hechas} ya la habían hecho.\n" if hechas else '') + "🟢 <b>El test queda ABIERTO</b> hasta que lo termine (🛑 Terminar test).\n")
        if falta:
            t += f"\n⚠️ <b>NO se pudo pedir a {len(falta)}</b> (comuníquese con ellos):\n"
            falta.sort(key=lambda x: x[0] != '⛔')       # primero los que están en el bot pero no llegaron
            t += '\n'.join(f"{i} <b>{c}</b> {nom} — {por}" for i, c, nom, por in falta[:25])
            if len(falta) > 25:
                t += f"\n… y {len(falta) - 25} más (véalos en 📱 ABRIR MI PANEL → 🏫 Mis escuelas → ⬜ Sin llegar)."
        return t + '\n\nLe llegará cada resultado.'

    # ====================================================================== 📞 ANTES DEL TICKET: PREGUNTAR AL OPERADOR
    # Fuera de elecciones, si el enlace se cae y hay un operador YA en el recinto, primero se le pregunta (¿equipo prendido? ¿hay luz?).
    op_consulta_resp = None       # lo pone servidor.py

    def op_presentes(self, cod):
        l = []
        for k, v in list(self.registros().items()):
            if not self.es_op_facil(v) or v.get('demo_op') or cod not in self._op_cods(v):
                continue
            lg = self._op_hoy(int(k), v, cod)['llegada']
            if lg and lg.get('llegada') == 'si' and lg.get('escuela_abierta') != 'no':
                l.append((int(k), v))
        return l

    def op_consulta(self, cod):
        rec = self.buscar(cod) or {}
        for k, v in self.op_presentes(cod):
            self.enviar(k, f"🔴 <b>Su enlace aparece SIN CONEXIÓN</b> ({cod} · {(rec.get('localidad') or rec.get('recinto', ''))})\n\n"
                           "Vaya al equipo y díganos cómo está 👇",
                        inline=[[{'text': '🟢 Prendido y con luz, pero sin internet', 'callback_data': f'op:cx:{cod}:on'}],
                                [{'text': '⚫ Estaba APAGADO (lo prendo)', 'callback_data': f'op:cx:{cod}:off'}],
                                [{'text': '🕯️ NO hay luz en el recinto', 'callback_data': f'op:cx:{cod}:luz'}]])
        self.log(f"CONSULTA AL OPERADOR {cod}: {len(self.op_presentes(cod))} operador(es)")

    _op_procesar_sin_cx = _op_procesar

    def _op_procesar(self, u):
        q = u.get('callback_query') or {}
        if str(q.get('data', '')).startswith('op:cx:'):
            chat = ((q.get('message') or {}).get('chat') or {}).get('id')
            r = self.registros().get(str(chat), {})
            try:
                self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
            except Exception:
                pass
            _, _, cod, val = (q['data'].split(':') + ['', ''])[:4]
            if cod not in self._op_cods(r):
                return self.enviar(chat, '⚠️ Esa escuela no es la suya.')
            txt = self.op_consulta_resp(cod, val, chat, r) if self.op_consulta_resp else '👍 Gracias.'
            try:
                return self.editar(chat, q['message']['message_id'], txt)
            except Exception:
                return self.enviar(chat, txt)
        return self._op_procesar_sin_cx(u)

    # ====================================================================== 📷 FOTOS DESDE LA APP (servidor de paso gratuito)
    # La app sube la foto a ntfy.sh (gratis, sin cuenta, se borra sola a las 3 h) a un «tema» secreto de cada operador y día.
    # Con las respuestas llega el enlace; la PC la BAJA, la revisa (que sea JPG, de hoy, no repetida), la GUARDA y la BORRA del servidor.
    # 6 servidores gratis de paso (probados desde la red del CNE): 5 «de casa» repartidos entre la gente + 1 de contingencia.
    RELAYS_DEF = ['https://ntfy.envs.net', 'https://ntfy.adminforge.de', 'https://ntfy.hostux.net', 'https://ntfy.mzte.de', 'https://ntfy.projectsegfau.lt']
    RELAYS_RESERVA = ['https://ntfy.sh']
    RELAYS_SIN_FOTOS = {'https://ntfy.projectsegfau.lt'}          # ese no acepta fotos: solo mensajes
    # 🛰️ candidatos públicos para elecciones (se PRUEBAN desde la PC en Configuración y se activan solo los que funcionan)
    RELAYS_CANDIDATOS = ['https://ntfy.envs.net', 'https://ntfy.adminforge.de', 'https://ntfy.hostux.net', 'https://ntfy.mzte.de',
                         'https://push.tchncs.de', 'https://ntfy.tedomum.fr', 'https://ntfy.fossman.de', 'https://ntfy.4d2.org',
                         'https://ntfy.projectsegfau.lt', 'https://ntfy.sh', 'https://unifiedpush.kde.org']
    RELAYS_MAX = 20

    def _relays_cfg(self):
        c = self.cfg()
        l = c.get('foto_relays')
        if isinstance(l, str):
            l = [x for x in re.split(r'[\s,;]+', l) if x]
        if not l and c.get('foto_relay'):
            l = [c['foto_relay']]
        out = []
        for v in (l or []):
            v = str(v or '').strip().rstrip('/')
            if v.startswith(('https://', 'http://127.0.0.1')) and v not in out:
                out.append(v)
        return out

    def relays_casa(self):
        return self._relays_cfg() or list(self.RELAYS_DEF)

    def relays_reserva(self):
        return [] if self._relays_cfg() else [x for x in self.RELAYS_RESERVA if x not in self.RELAYS_DEF]

    def relays(self):
        """Todos los servidores de paso (la PC escucha en todos)."""
        return (self.relays_casa() + self.relays_reserva())[:self.RELAYS_MAX]

    def relays_sin_fotos(self):
        l = self.cfg().get('relays_sin_fotos')
        return set(self.RELAYS_SIN_FOTOS) | {str(x).rstrip('/') for x in (l if isinstance(l, list) else [])}

    def relays_foto(self):
        sf = self.relays_sin_fotos()
        return [x for x in self.relays_casa() if x not in sf] or self.relays_casa()

    def foto_relay(self):
        l = self.relays()
        return l[0] if l else ''

    @staticmethod
    def _hash_lista(chat, l):
        import hashlib
        return l[int(hashlib.md5(str(chat).encode()).hexdigest(), 16) % len(l)] if l else ''

    def _sin_caidos(self, l):
        """🛰️ Sin los servidores de paso que el vigía marcó CAÍDOS (si se cayeron todos, se usan igual)."""
        try:
            f = getattr(self, 'relays_caidos', None)
            c = set(f()) if callable(f) else set()
        except Exception:
            c = set()
        v = [x for x in l if x.rstrip('/') not in c and x not in c]
        return v or l

    def relay_de(self, chat):
        """Servidor «de casa» de cada persona para los mensajes (siempre el mismo mientras no se caiga)."""
        return self._hash_lista(chat, self._sin_caidos(self.relays_casa()))

    def foto_de(self, chat):
        """Servidor «de casa» para las fotos (solo los que aceptan fotos y no están caídos)."""
        return self._hash_lista(chat, self._sin_caidos(self.relays_foto()))

    def _reservas_de(self, casa, lista):
        """Orden de reserva: los otros de casa (empezando por el siguiente) y al final la contingencia."""
        if casa in lista:
            i = lista.index(casa)
            otros = lista[i + 1:] + lista[:i]
        else:
            otros = [x for x in lista if x != casa]
        return otros + [x for x in self.relays_reserva() if x != casa]

    def _relay_tema(self, chat):
        import hmac, hashlib
        k = hashlib.sha256(('relay|' + str(self.token_en_uso)).encode()).digest()
        return 'cne' + hmac.new(k, f"{chat}|{time.strftime('%Y-%m-%d')}".encode(), hashlib.sha256).hexdigest()[:30]

    def _relay_cuenta(self, rel, que):
        """Cuenta por servidor: pedidos OK y veces que pidió calma (429). Se ve en Configuración → Estado de la PC."""
        try:
            c = self.__dict__.setdefault('_relay_stats', {}).setdefault(rel, {'ok': 0, '429': 0, 'ult429': ''})
            c[que] = c.get(que, 0) + 1
            if que == '429':
                c['ult429'] = time.strftime('%H:%M:%S')
                c['t429'] = time.time()
        except Exception:
            pass

    def _relay_borrar_luego(self, rel, url):
        """Los borrados van a una fila aparte, a paso lento y SOLO cuando el servidor está tranquilo (sin «429» en los últimos 2 min):
        así no le quitan turno a bajar fotos ni a contestar a la app. Si la fila se atrasa no pasa nada: el servidor de paso borra todo solo a las 3 horas."""
        import queue
        filas = self.__dict__.setdefault('_borrar_filas', {})
        q = filas.get(rel)
        if q is None:
            q = filas[rel] = queue.Queue(maxsize=6000)

            def _fondo(q=q, rel=rel):
                while True:
                    t0, u = q.get()
                    if time.time() - t0 > 2.5 * 3600:
                        continue                                    # ya se borró solo
                    paso = float(self.cfg().get('relay_borrar_seg') or 6)
                    while time.time() - ((getattr(self, '_relay_stats', {}) or {}).get(rel) or {}).get('t429', 0) < 120:
                        time.sleep(paso)                            # el servidor está ocupado: primero lo importante
                    try:
                        urllib.request.urlopen(urllib.request.Request(u, method='DELETE', headers={'User-Agent': 'MonitoreoCNE'}), timeout=15).read()
                    except urllib.error.HTTPError as e:
                        if e.code == 429:
                            time.sleep(15)
                    except Exception:
                        pass
                    time.sleep(paso)
            threading.Thread(target=_fondo, daemon=True, name='borrar ' + rel).start()
        try:
            q.put_nowait((time.time(), url))
        except Exception:
            pass

    def _relay_bajar(self, chat, cod, fotos):
        import urllib.request
        rels = self.relays()
        out = {}
        if not rels or not isinstance(fotos, dict):
            return out
        tema = self._relay_tema(chat)
        for parte, url in list(fotos.items())[:6]:
            if parte not in ('llegada', 'militares', 'punto', 'cnt', 'retiro', 'prueba', 'camino', 'inundacion', 'nollego', 'mensaje') or not isinstance(url, str):
                continue
            url, _, mid = url.partition('#')
            rel = next((x for x in rels if url.startswith(x + '/file/')), '')
            if not rel or not re.fullmatch(r'[A-Za-z0-9]{6,20}', mid or ''):
                self.log(f'FOTO APP rechazada {chat} ({parte}): enlace no válido')
                continue
            datos, err_, fallas, calma = None, None, 0, 0
            while fallas < 6 and calma < 24:                 # 🔁 errores: 6 intentos (1, 2, 4, 8, 15 s) · «429 pida calma»: hasta ~4 min esperando turno
                try:
                    with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'MonitoreoCNE'}), timeout=40) as f:
                        datos = f.read(9_000_001)
                    self._relay_cuenta(rel, 'ok')
                    break
                except urllib.error.HTTPError as e:
                    err_ = e
                    if e.code == 404:
                        break                                # ya no existe (se borró o venció): no tiene caso insistir
                    if e.code == 429:                        # el servidor limita a la PC (1 pedido cada ~5 s tras 60 seguidos): esperar turno, NO es error
                        calma += 1
                        self._relay_cuenta(rel, '429')
                        time.sleep(min(12, 3 + calma) + secrets.randbelow(2000) / 1000)
                        continue
                except Exception as e:
                    err_ = e
                time.sleep((1, 2, 4, 8, 15, 0)[min(fallas, 5)])
                fallas += 1
            if datos is None:
                self.log(f'ERROR bajando foto {chat} ({parte}) tras {fallas} fallas y {calma} esperas: {err_!r}')
                continue
            if not 15000 <= len(datos) <= 9_000_000 or datos[:3] != b'\xff\xd8\xff':
                self.log(f'FOTO APP no válida {chat} ({parte}): {len(datos)} bytes')
                continue
            nombre = f"{time.strftime('%Y-%m-%d')}/{time.strftime('%Y%m%d_%H%M%S')}_{cod}_{parte}_{chat}.jpg"
            ruta = self.d_fotos / nombre
            ruta.parent.mkdir(parents=True, exist_ok=True)
            ruta.write_bytes(datos)
            self._relay_borrar_luego(rel, f'{rel}/{tema}/{mid}')      # 🧹 ya está en la PC: se borra del servidor de paso (sin quitarle turno a las bajadas)
            rep_ = self.foto_repetida({}, nombre, {'codigo': cod}, chat, parecido=False)
            if rep_:
                self.enviar(chat, f'⚠️ La foto de <b>{parte}</b> ya se había usado. ' + re.sub('<[^>]+>', '', rep_)[:200])
                continue
            out[parte] = {'parte': parte, 'foto': nombre, 'hora': time.strftime('%H:%M:%S'), 'origen': 'app'}
            self.log(f"FOTO APP {chat} ({cod}, {parte}) bajada y borrada del servidor de paso · {len(datos) // 1024} KB")
        return out

    # ====================================================================== ⏳ LAS PRUEBAS SE HABILITAN CUANDO EL SUPERVISOR LAS ACTIVA
    # (Configuración «pruebas_solo_con_orden», por defecto sí). Antes de la orden el operador ve «Espere: su supervisor le avisará».
    def _solo_con_orden(self):
        # ⏱️ no hay horas fijas: cada prueba empieza cuando la ACTIVAN (nunca a las 08:00 / 12:00 de Configuración).
        #    (solo las pruebas automáticas viejas del programa usan horas: variable MONITOR_PRUEBAS_CON_HORAS)
        import os as _os
        return not (_os.environ.get('MONITOR_PRUEBAS_CON_HORAS') and self.cfg().get('pruebas_solo_con_orden') is False)

    def orden_hora(self, n, grupo, cod):
        """Hora de la orden del supervisor para la prueba n de esa escuela ('' si no la han activado)."""
        h = ''
        for o in self.ordenes_hoy():
            if o.get('n') != n:
                continue
            if (o.get('cods') and cod in o['cods']) or (not o.get('cods') and (not o.get('grupos') or grupo in o['grupos'])):
                h = o.get('hora', '') or h
        return h

    def _op_habilitada(self, n, est):
        if not self._solo_con_orden():
            return True
        return bool(self.orden_hora(n, est['grupo'], est['codigo']))

    _op_siguiente_sin_orden = _op_siguiente

    def _op_siguiente(self, est):
        que, n = self._op_siguiente_sin_orden(est)
        if que == 'prueba' and not est.get('demo') and not self._op_habilitada(n, est):
            return 'espera', n
        return que, n

    # ====================================================================== 🕒 LLEGADAS TARDÍAS durante un test de conexión ya pedido
    # Si alguien marca su llegada (o se registra / reingresa) DESPUÉS de que pidieron el test a su escuela y su escuela todavía no lo hizo:
    # justo después se le muestra la tarjeta de alarma («Ya se pidió la prueba…»). Lo que haga cuenta como «hecha tarde» (con minutos), nunca como «no hizo».
    @staticmethod
    def _tarde_txt(e):
        return f" ({e['tarde']} tarde)" if (e or {}).get('tarde') else ''

    @staticmethod
    def _fecha_ts(x):
        try:
            return time.mktime(time.strptime(str(x)[:19], '%Y-%m-%d %H:%M:%S'))
        except Exception:
            return 0.0

    def _op_tarde_min(self, est, x, ts_orden, avisado=False):
        """Minutos desde que se pidió el test hasta que se hizo, SOLO si quien lo hizo llegó después del pedido (llegada tardía); si no, 0."""
        try:
            t0 = float(ts_orden)
            t_ll = self._fecha_ts(((est or {}).get('llegada') or {}).get('fecha'))
            t_x = self._fecha_ts((x or {}).get('fecha'))
            if t0 and t_x and (t_ll > t0 or avisado):
                return max(1, int(round((t_x - t0) / 60)))
        except Exception:
            pass
        return 0

    def _tarde_orden(self, cod, eq=None):
        """(orden, pedido de alarma) del test ABIERTO que incluye a la escuela y que ella todavía no hizo; None si no hay."""
        if not self.alarma_activa() or not cod:
            return None
        o = self.test_abierto([cod])
        if not o or (o.get('cods') and cod not in o['cods']):
            return None
        st = self._alarma_st(str(o['ts']))
        if not st:
            return None
        if cod not in (st.get('cods') or []):
            if o.get('cods'):
                return None
            st.setdefault('cods', []).append(cod)             # pedido a TODAS las escuelas y esta entró después
            self.__dict__.setdefault('_alarmas', {})[str(o['ts'])] = st
        e = self.alarma_estado(st['id'])
        esc_l = [x for x in (e or {}).get('escuelas', []) if x['codigo'] == cod and (eq is None or x.get('equipo', 1) == eq)]
        if not esc_l or all(x['hecho'] for x in esc_l):
            return None
        return o, st

    def _tarde_programar(self, chat, seg=1.5):
        try:
            if not self.alarma_activa():
                return
            tm = threading.Timer(seg, self._tarde_avisar, args=(chat,))
            tm.daemon = True
            tm.start()
        except Exception as e:
            self.log(f'ERROR programando aviso de llegada tardía: {e!r}')

    def _tarde_avisar(self, chat):
        try:
            r = self.registros().get(str(chat)) or {}
            if r.get('estado') != 'aprobado' or not self.es_op_facil(r) or r.get('demo_op'):
                return
            for cod in self._op_cods(r):
                est = self._op_hoy(chat, r, cod)
                p = self._tarde_orden(cod, est.get('equipo'))
                if not p:
                    continue
                o, st = p
                if (est['pruebas'].get(o['n']) or {}).get('test_msg') in ('ok', 'ya'):
                    continue
                import html as _h
                ya = st.setdefault('tarde_av', {})
                clave = f'{chat}:{cod}'
                llego_ = self._op_llego(est)
                clave = ('' if llego_ else 'g') + clave          # la guía de «primero la llegada» y la tarjeta del test llevan cuentas separadas
                if time.time() - ya.get(clave, 0) < 300:
                    return
                ya[clave] = time.time()
                orden = {'id': st['id'], 'n': st['n'], 'por': st['por'], 'motivo': st.get('motivo', ''), 'hora': st['hora']}
                if llego_:
                    self._alarma_enviar(chat, r, est, orden, cod,
                                        cap=f"🚨 <b>Ya se pidió la prueba de conexión {st['n']}</b> a las {st['hora']} (pedida por <b>{_h.escape(st['por'])}</b>). Hágala ahora 👇")
                    self.log(f"🕒 LLEGADA TARDÍA {chat} ({cod}): test {st['n']} ya pedido a las {st['hora']} → tarjeta de alarma")
                else:
                    self.enviar(chat, f"🚨 <b>Ya se pidió la prueba de conexión {st['n']}</b> a las {st['hora']} (pedida por <b>{_h.escape(st['por'])}</b>).\n"
                                      f"1️⃣ Primero registre su llegada: toque <b>{self.OP_YAESTOY}</b> 👇\n2️⃣ Enseguida le saldrá el test para hacerlo.", self._op_teclado(chat, r, est))
                    self.log(f"🕒 {chat} ({cod}): hay un test pedido y no ha marcado llegada → se le guía a la llegada y luego al test")
                return
        except Exception as e:
            self.log(f'ERROR aviso de llegada tardía {chat}: {e!r}')

    def _tarde_u(self, u):
        """/start, reinicio o contacto de un operador/asistente mientras hay un test pedido a su escuela: mira (en 2 s) si hay que avisarle."""
        try:
            m = u.get('message') or {}
            q = u.get('callback_query')
            chat = (q['message']['chat']['id'] if q else (m.get('chat') or {}).get('id'))
            if not chat or (not q and (m.get('chat') or {}).get('type', 'private') != 'private'):
                return
            t0 = str(m.get('text') or '').strip().lower().split('@')[0].split(' ')[0]
            if m.get('contact') or t0 == '/start' or (q and str(q.get('data', '')) == 'reini'):
                self._tarde_programar(chat, 2.5)
        except Exception:
            pass

    _op_siguiente_sin_tarde = _op_siguiente

    def _op_siguiente(self, est):
        """Con un test ya pedido a su escuela que todavía no hizo, lo que sigue (después de la llegada) es ESE test."""
        que, n = self._op_siguiente_sin_tarde(est)
        try:
            if que in ('prueba', 'espera', 'repetir', 'listo') and not est.get('demo') and est.get('codigo') and self._op_llego(est):
                p = self._tarde_orden(est['codigo'], est.get('equipo'))
                if p and not est['pruebas'].get(p[0]['n']):
                    return 'prueba', p[0]['n']           # primero el que se pidió AHORA; después la app le pide solo el que le faltó antes
        except Exception:
            pass
        return que, n

    _op_programada_sin_orden = _op_programada

    def _op_programada(self, n, grupo):
        h, o = self._op_programada_sin_orden(n, grupo)
        if self._solo_con_orden() and not o:
            return '', None          # sin orden no hay hora (no se le reclama atraso a nadie)
        return h, o

    # ====================================================================== 🔌 «FUERA DE LÍNEA» SOLO SI DE VERDAD LO ESTUVO
    # Si el programa siguió latiendo (el reloj interno marca cada 30 s) y solo el bot estuvo ocupado (p. ej. cerrando la jornada a medianoche),
    # NO es una caída: no se avisa a nadie ni se guarda como «fuera de línea».
    latidos_srv = None

    _revisar_fuera_real = revisar_fuera_de_linea

    def revisar_fuera_de_linea(self):
        try:                                   # 🔁 el canal de la app escucha DESDE QUE ARRANCA el programa (antes esperaba al primer botón)
            if self.foto_relay():
                self._canal_arrancar()
        except Exception as e:
            self.log(f'canal app: no arrancó: {e!r}')
        try:                                   # 📊 cupo del servidor gratis (ntfy.sh): mensajes y fotos que le quedan hoy a esta PC
            if self.foto_relay().startswith('https://') and time.time() - getattr(self, '_ntfy_ts', 0) > 1800:
                self._ntfy_ts = time.time()
                threading.Thread(target=self._ntfy_cupo, daemon=True).start()
        except Exception:
            pass
        prev = getattr(self, '_latido', None)
        ahora = time.time()
        if prev and ahora - prev >= self.MIN_FUERA_SEG and self.latidos_srv:
            try:
                vivos = [t for t in self.latidos_srv() if prev + 45 < t < ahora - 5]
            except Exception:
                vivos = []
            if vivos:                                  # el programa estuvo funcionando: el bot solo estuvo ocupado
                self._latido = ahora
                self.log(f"bot ocupado {round((ahora - prev) / 60)} min ({time.strftime('%H:%M', time.localtime(prev))}–"
                         f"{time.strftime('%H:%M', time.localtime(ahora))}): NO fue caída, no se avisa")
                return None
        return self._revisar_fuera_real()

    # ====================================================================== 🔁 CANAL DE IDA Y VUELTA (la app NO se cierra)
    # La app manda el pedido por el servidor de paso (ntfy.sh) a un tema secreto del día; esta PC lo escucha (una sola conexión),
    # lo hace igual que si viniera por Telegram, y le contesta a la app en el tema secreto de esa persona. Todo firmado (HMAC).
    def _canal_clave(self, que, chat='', dia=None):
        import hmac, hashlib
        tok = self.token_en_uso or (self.cfg().get('telegram_token') or '').strip()   # 🔌 la app funciona aunque Telegram no conecte
        k = hashlib.sha256(('canal|' + str(tok)).encode()).digest()
        return hmac.new(k, f"{que}|{chat}|{dia or time.strftime('%Y-%m-%d')}".encode(), hashlib.sha256).hexdigest()

    @staticmethod
    def _canal_dias():
        """Hoy y ayer: un panel abierto antes de la medianoche sigue funcionando al día siguiente (antes se quedaba «Enviando…»)."""
        return [time.strftime('%Y-%m-%d'), time.strftime('%Y-%m-%d', time.localtime(time.time() - 86400))]

    def _canal_temas(self):
        return ','.join('cne' + self._canal_clave('cmd', dia=d)[:30] for d in self._canal_dias())

    def canal_estado(self, chat):
        if not self.foto_relay():
            return None
        self._canal_arrancar()
        return {'c': 'cne' + self._canal_clave('cmd')[:30], 'r': 'cne' + self._canal_clave('resp', chat)[:30], 'k': self._canal_clave('tk', chat)[:24],
                'l': 'cne' + self._canal_clave('latido')[:30]}

    def _canal_arrancar(self):
        hs = self.__dict__.setdefault('_canal_hilos', {})
        for rel in self.relays():
            h = hs.get(rel)
            if h and h.is_alive():
                continue
            hs[rel] = threading.Thread(target=self._canal_fondo, args=(rel,), daemon=True, name='canal ' + rel)
            hs[rel].start()
        self._canal_hilo = next(iter(hs.values()), None)
        h = hs.get('_latido')
        if not (h and h.is_alive()):
            hs['_latido'] = threading.Thread(target=self._canal_latido, daemon=True, name='canal latido')
            hs['_latido'].start()
        h = hs.get('_perfil')
        if not (h and h.is_alive()):
            hs['_perfil'] = threading.Thread(target=self._perfil_cpu, daemon=True, name='perfil cpu')
            hs['_perfil'].start()
        h = hs.get('_vigia')
        if not (h and h.is_alive()):
            hs['_vigia'] = threading.Thread(target=self._vigia_trabas, daemon=True, name='vigia trabas')
            hs['_vigia'].start()

    def _perfil_cpu(self):
        """📊 Medidor: cada 2 min mira 25 s (10 veces por segundo) qué está haciendo cada hilo que NO está esperando, y deja el
        ranking en reportes/perfil_cpu.txt (qué funciones gastan el procesador). Solo mide, no cambia nada."""
        import sys, traceback, collections
        espera = ('sleep', 'wait', '.get(', 'select', 'recv', 'accept', 'readinto', 'readline', 'urlopen', 'read(', 'getresponse', 'serve_forever',
                  '_worker', 'acquire', 'join(', 'connect', 'sendall', 'getUpdates', 'for linea in f')
        time.sleep(self.__dict__.get('_perfil_ini', 60))
        while True:
            try:
                hoja, pila, n = collections.Counter(), collections.Counter(), 0
                yo = threading.get_ident()
                fin = time.time() + 25
                while time.time() < fin:
                    for tid, fr in sys._current_frames().items():
                        if tid == yo:
                            continue
                        st = traceback.extract_stack(fr)
                        if not st or any(f.name in ('_perfil_cpu', '_vigia_trabas') for f in st[-6:]):
                            continue
                        ult = st[-1]
                        if any(w in (ult.line or '') for w in espera) or ult.name in ('wait', 'select', 'accept', '_wait_for_tstate_lock'):
                            continue
                        prop = [f for f in st if (f.filename or '').replace(chr(92), '/').split('/')[-1] in ('telegram_bot.py', 'servidor.py', 'personal.py', 'reubicaciones.py', 'cne_pdf.py')]
                        h_ = prop[-1] if prop else ult
                        hoja[f"{h_.filename.replace(chr(92), '/').split('/')[-1]}:{h_.lineno} {h_.name}"] += 1
                        pila[' > '.join(f"{f.name}" for f in (prop or st)[-5:])] += 1
                        n += 1
                    time.sleep(0.1)
                txt = [f"===== {time.strftime('%Y-%m-%d %H:%M:%S')} · {n} muestras de hilos trabajando (25 s)", '--- funciones (dónde está el procesador)']
                txt += [f'{v:5d}  {k}' for k, v in hoja.most_common(30)]
                txt += ['--- caminos', *[f'{v:5d}  {k}' for k, v in pila.most_common(25)]]
                (Path(self.d_rep) / 'perfil_cpu.txt').write_text('\n'.join(txt) + '\n', encoding='utf-8')
            except Exception as e:
                try:
                    self.log(f'perfil cpu: {e!r}')
                except Exception:
                    pass
            time.sleep(95)

    def _vigia_trabas(self):
        """🩺 Cada 30 s: si el candado general no se puede tomar en 20 s, o la fila de la app está llena y no avanza, deja en
        reportes/hilos_trabados.txt qué estaba haciendo CADA hilo (para saber exactamente dónde se traba). No cambia nada."""
        import sys, traceback
        ult = 0
        while True:
            time.sleep(30)
            try:
                motivo = ''
                if self.lock.acquire(timeout=20):
                    self.lock.release()
                else:
                    motivo = 'el candado general lleva más de 20 s tomado'
                ex_ = self.__dict__.get('_canal_ex')
                q_ = getattr(getattr(ex_, '_work_queue', None), 'qsize', lambda: 0)() if ex_ else 0
                if q_ > 30:
                    motivo = (motivo + ' · ' if motivo else '') + f'{q_} pedidos de la app esperando en fila'
                if motivo and time.time() - ult > 120:
                    ult = time.time()
                    nombres = {t.ident: t.name for t in threading.enumerate()}
                    txt = [f"===== {time.strftime('%Y-%m-%d %H:%M:%S')} · {motivo}"]
                    for tid, fr in sys._current_frames().items():
                        txt.append(f'--- hilo {nombres.get(tid, tid)}')
                        txt.extend(l.rstrip() for l in traceback.format_stack(fr)[-8:])
                    f_ = Path(self.d_rep) / 'hilos_trabados.txt'
                    if f_:
                        with open(f_, 'a', encoding='utf-8') as fh:
                            fh.write('\n'.join(txt) + '\n')
                    self.log(f'🩺 TRABA: {motivo} → detalle en reportes/hilos_trabados.txt')
                    if time.time() - self.__dict__.get('_vigia_aviso', 0) > 600:          # 📣 a los supervisores generales, máx. 1 cada 10 min
                        self._vigia_aviso = time.time()
                        for k_, v_ in list(self.registros().items()):
                            if v_.get('estado') == 'aprobado' and v_.get('supervisor') and not v_.get('grupo_sup') and str(k_).lstrip('-').isdigit():
                                try:
                                    self.enviar(int(k_), f"🩺 <b>AVISO DEL SISTEMA</b> ({time.strftime('%H:%M')}): el bot está LENTO o trabado — {motivo}. "
                                                         'Si en 5 minutos no se normaliza, reinicie el programa en la PC.')
                                except Exception:
                                    pass
            except Exception as e:
                try:
                    self.log(f'vigía trabas: {e!r}')
                except Exception:
                    pass

    def _canal_latido(self):
        """💓 Cada minuto la PC deja un «estoy viva» en cada servidor de paso. La app lo mira antes de mandar algo:
        si la PC no late, avisa al instante (muñequito) en vez de esperar 2–3 minutos, y deja el reporte guardado igual."""
        import urllib.request
        while True:
            try:
                temas = ['cne' + self._canal_clave('latido', '', dd)[:30] for dd in self._canal_dias()]

                def _late(rel):
                    for tema in temas:
                        try:
                            urllib.request.urlopen(urllib.request.Request(f'{rel}/{tema}', data=str(int(time.time())).encode(), method='POST',
                                                                          headers={'User-Agent': 'MonitoreoCNE', 'Cache': 'yes'}), timeout=12).read()
                        except Exception:
                            pass
                for rel in self.relays():                      # a TODOS a la vez (antes uno tras otro: un servidor lento atrasaba el latido de los demás)
                    if 'ntfy.sh' in rel:                       # ese tiene poco cupo diario: no se gasta en latidos
                        continue
                    threading.Thread(target=_late, args=(rel,), daemon=True).start()
            except Exception as e:
                self.log(f'canal latido: {e!r}')
            time.sleep(60)

    def _ntfy_cupo(self):
        import urllib.request
        try:
            self.ntfy_cupo = {}
            for rel in self.relays():
                if not rel.startswith('https://'):
                    continue
                try:
                    with urllib.request.urlopen(urllib.request.Request(f'{rel}/v1/account', headers={'User-Agent': 'MonitoreoCNE'}), timeout=20) as f:
                        d = json.loads(f.read())
                    st, li = d.get('stats') or {}, d.get('limits') or {}
                    self.ntfy_cupo[rel] = {'mensajes_quedan': st.get('messages_remaining'), 'mensajes': li.get('messages'), 'hora': time.strftime('%H:%M')}
                    self.log(f"CUPO APP ({rel.split('//')[1]}): quedan {st.get('messages_remaining')} de {li.get('messages')} mensajes hoy para esta PC")
                    if (st.get('messages_remaining') or 0) < 40:
                        self.log(f"⚠️ CUPO APP casi agotado en {rel}: la app usará los otros servidores o Telegram")
                except Exception as e:
                    self.log(f"cupo app ({rel.split('//')[1]}): no responde: {e!r}")
        except Exception as e:
            self.log(f'cupo app: no se pudo consultar: {e!r}')

    def _canal_fondo(self, rel=None):
        import urllib.request
        vistos, vistos_s = [], set()
        rel = rel or self.foto_relay()
        ult = self._canal_memoria().get('ult', {}).get(rel)          # 🔌 si la PC estuvo apagada: recupera TODO lo que quedó en el servidor de paso (hasta 12 h)
        desde = str(max(int(ult) - 60, int(time.time()) - 12 * 3600)) if ult else '2m'
        if ult and time.time() - ult > 180:
            self.log(f'CANAL APP {rel}: la PC estuvo sin escuchar {int((time.time() - ult) / 60)} min → recuperando lo pendiente')
        self.log(f'CANAL APP escuchando en {rel} (la app del operador y el panel ya pueden mandar pedidos)')
        while True:
            if rel not in self.relays():
                return                                      # se quitó de la configuración
            if not (self.token_en_uso or (self.cfg().get('telegram_token') or '').strip()):
                time.sleep(20)
                continue
            tema = self._canal_temas()
            try:
                req = urllib.request.Request(f'{rel}/{tema}/json?since={desde}', headers={'User-Agent': 'MonitoreoCNE'})
                with urllib.request.urlopen(req, timeout=90) as f:
                    for linea in f:
                        if tema != self._canal_temas():
                            break                                   # cambió el día: temas nuevos (hoy y ayer)
                        try:
                            ev = json.loads(linea)
                        except Exception:
                            continue
                        if ev.get('event') != 'message' or ev.get('id') in vistos_s:
                            continue
                        vistos.append(ev.get('id')); vistos_s.add(ev.get('id'))       # con 900 operadores: recordar bastantes para no repetir
                        if len(vistos) > 6000:
                            vistos_s.difference_update(vistos[:1000]); del vistos[:1000]
                        self._canal_pool().submit(self._canal_atender, rel, ev.get('message', ''), ev.get('time'))   # fila ordenada: 12 a la vez, sin ahogar la PC
                        if ev.get('time'):
                            self._canal_marcar(rel, ev['time'])
            except Exception as e:
                if 'timed out' not in repr(e):
                    self.log(f'canal app: {e!r}')
                time.sleep(3)
            u2 = self._canal_memoria().get('ult', {}).get(rel)
            desde = str(int(u2) - 30) if u2 else '2m'

    _tl_cap = threading.local()
    _enviar_sin_cap = enviar

    def enviar(self, chat, texto, teclado=None, inline=None):
        cap = getattr(self._tl_cap, 'cap', None)
        if cap is not None and cap[0] == chat and texto:
            cap[1].append(texto)
            self._cap_msg(texto, teclado, inline)
            if getattr(self._tl_cap, 'solo_app', False):      # «más opciones» dentro de la app: no se repite en el chat
                return {'message_id': -1}
        return self._enviar_sin_cap(chat, texto, teclado, inline)

    def _cap_msg(self, texto, teclado=None, inline=None, editado=False):
        """Guarda el mensaje con sus botones para mostrarlo en la app (botones del mensaje y del menú de abajo)."""
        l = getattr(self._tl_cap, 'msgs', None)
        if l is None or re.match(r'(⏳ <b>Un momento|💬 (⏳|✅ Recibido))', str(texto)):
            return
        b = []
        for fila in (inline or []):
            f = []
            for x in fila:
                if x.get('callback_data'):
                    f.append([x.get('text', ''), 'c', x['callback_data']])
                elif x.get('url'):
                    f.append([x.get('text', ''), 'u', x['url']])
            if f:
                b.append(f)
        for fila in ((teclado or {}).get('keyboard') or []) if isinstance(teclado, dict) else []:
            f = [[x.get('text', ''), 't', x.get('text', '')] for x in fila
                 if isinstance(x, dict) and set(x) == {'text'} and x.get('text') not in (self.SUP_BOTON, getattr(self, 'OP_APP', ''))]
            if f:
                b.append(f)
        if editado and l:
            l[-1] = {'t': self._html_seguro(texto), 'b': b}
        else:
            l.append({'t': self._html_seguro(texto), 'b': b})

    _editar_real_sin_cap = _editar_real

    def _editar_real(self, chat, msg_id, texto, inline=None):
        cap = getattr(self._tl_cap, 'cap', None)
        if cap is not None and cap[0] == chat and getattr(self._tl_cap, 'solo_app', False):
            self._cap_msg(texto, None, inline, editado=(msg_id == -1))
            return
        return self._editar_real_sin_cap(chat, msg_id, texto, inline)

    _llamar_sin_cap = _llamar

    def _llamar(self, metodo, datos=None, timeout=40, intento=0):
        if getattr(self._tl_cap, 'solo_app', False):
            if metodo == 'answerCallbackQuery':
                if (datos or {}).get('text'):
                    self._cap_msg('💬 ' + datos['text'])
                return {}
            if metodo == 'editMessageText' and (datos or {}).get('text'):          # el panel de mensajes «cambia de sección»
                self._cap_msg(datos['text'], None, ((datos.get('reply_markup') or {}).get('inline_keyboard')), editado=True)
                return {}
            if metodo in ('editMessageReplyMarkup', 'deleteMessage', 'editMessageText', 'sendChatAction'):
                return {}
            if metodo == 'sendPhoto' and isinstance((datos or {}).get('photo'), str):      # QR, evidencias: la foto se ve en la app
                foto, pie = datos['photo'], re.sub(r'<[^>]+>', '', str(datos.get('caption', '')))
                try:
                    if not foto.startswith('http'):
                        info = self._llamar_sin_cap('getFile', {'file_id': foto}, 20)
                        import urllib.request
                        with self._abrir(self._tg(f"file/bot{self.token_en_uso}/{info['file_path']}"), 60) as f:
                            foto = self._relay_subir_datos(datos.get('chat_id'), 'foto.jpg', f.read())
                    if foto:
                        self._tl_cap.imgs.append([foto, pie[:600]])
                        return {'message_id': -1}
                except Exception as e:
                    self.log(f'ERROR foto para la app: {e!r}')
        return self._llamar_sin_cap(metodo, datos, timeout, intento)

    _enviar_foto_sin_cap = enviar_foto

    def enviar_foto(self, chat, ruta, texto):
        cap = getattr(self._tl_cap, 'cap', None)
        if cap is not None and cap[0] == chat and getattr(self._tl_cap, 'solo_app', False):
            u = self._relay_subir_foto(chat, ruta)
            if u:
                self._tl_cap.imgs.append([u, re.sub(r'<[^>]+>', '', texto or '')[:200]])
                return True
        return self._enviar_foto_sin_cap(chat, ruta, texto)

    _enviar_documento_sin_cap = enviar_documento

    def enviar_documento(self, chat, nombre, datos, texto=''):
        cap = getattr(self._tl_cap, 'cap', None)
        if cap is not None and cap[0] == chat and getattr(self._tl_cap, 'solo_app', False):
            u = self._relay_subir_datos(chat, nombre, datos)
            if u:
                self._tl_cap.docs.append([u, nombre, re.sub(r'<[^>]+>', '', texto or '')[:200]])
                return True
        return self._enviar_documento_sin_cap(chat, nombre, datos, texto)

    def _relay_subir_datos(self, chat, nombre, datos):
        import urllib.request
        try:
            casa = self.foto_de(chat)
            for rel in [casa] + self._reservas_de(casa, self.relays_foto()):
                try:
                    req = urllib.request.Request(f"{rel}/cne{self._canal_clave('img', chat)[:30]}", data=datos, method='PUT',
                                                 headers={'User-Agent': 'MonitoreoCNE', 'Filename': re.sub(r'[^\w.\- ]', '_', nombre)[:80]})
                    with urllib.request.urlopen(req, timeout=40) as f:
                        u = (json.loads(f.read()).get('attachment') or {}).get('url', '')
                    if u:
                        return u
                except Exception as e:
                    self.log(f'ERROR subiendo archivo para la app a {rel}: {e!r}')
            return ''
        except Exception as e:
            self.log(f'ERROR subiendo archivo para la app {chat}: {e!r}')
            return ''

    @staticmethod
    def _html_seguro(t):
        import html as _h
        t = _h.escape(re.sub(r'<(?!/?(b|i)>)[^>]*>', '', str(t)), quote=False)
        t = re.sub(r'&lt;(/?)(b|i)&gt;', r'<\1\2>', t)
        return t.replace('\n', '<br>')

    def _canal_pool(self):
        ex_ = self.__dict__.get('_canal_ex')
        if ex_ is not None:
            return ex_                                        # ⚡ sin esperar el candado general: si otro hilo lo tiene (guardando), la escucha de la app NO se traba
        with self.lock:
            if not getattr(self, '_canal_ex', None):
                from concurrent.futures import ThreadPoolExecutor
                try:                                          # 🗳️ elecciones: más pedidos a la vez (configurable)
                    n_ = int(self.cfg().get('canal_hilos') or 0) or 16
                except Exception:
                    n_ = 16
                self._canal_ex = ThreadPoolExecutor(max_workers=max(4, min(n_, 48)), thread_name_prefix='canal')
            return self._canal_ex

    def _llegada_sin_ip(self, chat, r, cod, s):
        """🌐 Llegó y NO tiene las 2 IP: se reporta solo como incidencia al supervisor (sigue el camino normal del ticket: grupo → general)."""
        if not self.danio_reporte:
            return
        mot = s.get('ip_motivo', '')
        contra = s.get('luz') == 'no' and str((self.buscar(cod) or {}).get('estado') or s.get('estado_hoja') or '').upper() == 'ACTIVO'
        tipo = ('luz' if s.get('luz') == 'no' and not contra else 'fibra' if mot == 'fibra' or s.get('fibra') in ('roja', 'danada')
                else 'equipo' if mot in ('cnt_apagado', 'danado') else 'sinip' if mot == 'sinip' else 'enlace' if mot == 'rojo' else 'otro')
        det = (f"Al llegar: {'solo 1 IP' if s.get('ips') == '1' else 'SIN IP'} · "
               + {'sinip': 'todo prendido pero sin IP', 'fibra': 'corte de fibra', 'cnt_apagado': 'equipos de CNT apagados', 'rojo': 'equipo prende pero sin internet',
                  'danado': 'computadora dañada / no prende', 'otro': 'otro'}.get(mot, 'sin motivo')
               + f" · CNT: {({'si': 'prendido', 'prendio': 'prendió', 'no': 'NO prende'}).get(s.get('cnt_equipo'), '—')}"
               + f" · fibra: {({'bien': 'PON verde', 'pon_parpadea': 'PON parpadea', 'roja': 'LOS roja', 'danada': 'cable dañado', 'nose': 'no sabe'}).get(s.get('fibra'), '—')}"
               + (f" · {s['ip_detalle']}" if s.get('ip_detalle') else '') + ' (con foto en la llegada)')
        try:
            self.danio_reporte(cod, tipo, det, r, chat, 'telegram')
            self.log(f'LLEGADA SIN IP {chat} ({cod}): reportado como {tipo}')
        except Exception as e:
            self.log(f'ERROR llegada sin IP {chat} ({cod}): {e!r}')

    def _canal_memoria(self):
        """🔌 Lo último que escuchó la PC en cada servidor de paso y los pedidos ya atendidos (sobrevive a un apagón de la PC)."""
        m = getattr(self, '_canal_mem', None)
        if m is None:
            try:
                with open(str(self.base / 'canal_memoria.json'), encoding='utf-8') as f:
                    m = json.load(f)
            except Exception:
                m = {}
            m.setdefault('ult', {}); m.setdefault('pids', {})
            self._canal_mem = m
        return m

    def _canal_guardar_memoria(self, ya=False):
        if not ya and time.time() - getattr(self, '_canal_mem_ts', 0) < 15:
            return
        self._canal_mem_ts = time.time()
        m = self._canal_memoria()
        with self.lock:
            lim = time.time() - 13 * 3600
            m['pids'] = {k: v for k, v in m['pids'].items() if v[0] > lim}
            txt = json.dumps(m, ensure_ascii=False)
        try:
            ruta = str(self.base / 'canal_memoria.json')
            import os as _os
            with open(ruta + '.tmp', 'w', encoding='utf-8') as f:
                f.write(txt)
            _os.replace(ruta + '.tmp', ruta)
        except Exception as e:
            self.log(f'canal memoria: {e!r}')

    def _canal_marcar(self, rel, t):
        m = self._canal_memoria()
        if t > (m['ult'].get(rel) or 0):
            m['ult'][rel] = t
        self._canal_guardar_memoria()

    def _canal_atender(self, rel, cuerpo, ev_t=None):
        import urllib.request
        try:
            p = json.loads(cuerpo)
            chat, k, pid, d = int(p.get('chat')), str(p.get('k', '')), str(p.get('id', ''))[:20], p.get('d')
        except Exception:
            return
        mem = self._canal_memoria()
        with self.lock:                     # el mismo pedido pudo llegar por 2 servidores o el teléfono lo reintentó: se atiende 1 sola vez
            clave_p = f'{chat}:{pid}'
            ya = mem['pids'].get(clave_p)
            if not ya:
                mem['pids'][clave_p] = [time.time(), rel, '']
                if len(mem['pids']) > 30000:
                    for x in sorted(mem['pids'], key=lambda k_: mem['pids'][k_][0])[:6000]:
                        mem['pids'].pop(x, None)
        if ya:
            if ya[2]:                       # ya se atendió: se le vuelve a mandar la MISMA respuesta (no se duplica nada)
                threading.Thread(target=self._canal_publicar, args=(ya[2], json.dumps(ya[3] if len(ya) > 3 else {'id': pid, 'ok': True, 'txt': '✅ Ya estaba recibido.'}, ensure_ascii=False).encode(), pid, chat, rel), daemon=True).start()
            return
        if isinstance(p.get('d'), dict) and ev_t and time.time() - ev_t > 120:   # 🔌 llegó tarde (la PC estuvo apagada): vale la hora en que lo hizo
            p['d'].setdefault('t_cli', int(ev_t * 1000))
            p['d'].setdefault('offline', 1)
            d = p['d']
        import hmac
        dia_ok = next((dd for dd in self._canal_dias() if hmac.compare_digest(k, self._canal_clave('tk', chat, dd)[:24])), None)
        if not isinstance(d, dict) or not re.fullmatch(r'[A-Za-z0-9]{6,20}', pid) or not dia_ok:
            self.log(f'canal app: pedido rechazado (firma) de {chat}')
            return
        r = self.registros().get(str(chat), {})
        self._tl_cap.cap = (chat, [])
        self._tl_cap.imgs = []
        self._tl_cap.docs = []
        self._tl_cap.msgs = []
        self._tl_cap.extra = None
        self._tl_cap.solo_app = d.get('accion') in ('mas', 'texto', 'cb')
        res = {'id': pid, 'ok': True}
        try:
            self.log(f"CANAL APP {chat}: {str(d.get('accion'))[:20]} {str(d.get('cod', ''))[:10]}")
            self.bitacora_act(chat, 'app', ' '.join(str(x) for x in (d.get('accion'), d.get('cod', ''), d.get('paso', '') or d.get('p', ''),
                                                                     '📷' if d.get('foto') or d.get('f') else '') if x)[:200])
            if str(d.get('accion', '')).startswith('luz_') and ((r.get('luz_avisos') and r.get('estado') == 'aprobado') or self.es_jefe(r)):
                self._app_luz(chat, r, d)                             # 🗺️ página de ELEC: datos en vivo, detalle de la escuela, ✅ resuelto
            elif self.es_jefe(r) and not r.get('demo_op') and d.get('accion') not in ('refrescar', 'modo', 'estado') and self._canal_vieja(r, d, dia_ok):
                res.update(ok=False, **self.campos_vieja())            # 🔄 panel del supervisor abierto ANTES del cambio de modo: misma pantalla que al operador
                self._tl_cap.cap[1].append(self._canal_vieja(r, d, dia_ok))
            elif self.es_jefe(r) and not r.get('demo_op'):
                self._rg_app_al_dia(chat)
                self._app_sup(chat, r, d)
            elif self.es_op_facil(r) and self._app_en_normal(r, d):
                self._rg_interceptado(chat, 'app (modo normal)')
                res.update(ok=False, **self.campos_normal())           # ⏸️ modo normal: la app no recibe nada, solo dice que no hay jornada activa
                self._tl_cap.cap[1].append(self.TXT_APP_NORMAL)
            elif self.es_op_facil(r) and self._canal_vieja(r, d, dia_ok):
                self._rg_interceptado(chat, 'app vieja')
                res.update(ok=False, **self.campos_vieja())            # 🔄 pantalla abierta antes del modo / del «todos de nuevo»: vieja=1, fin=1, titulo, texto, modo…
                self._tl_cap.cap[1].append(self._canal_vieja(r, d, dia_ok))
            elif self.es_op_facil(r):
                self._rg_app_al_dia(chat)
                self._app_pub(chat, r, d)
            else:
                res.update(ok=False)
            r = self.registros().get(str(chat), {})
            ex = getattr(self._tl_cap, 'extra', None) or {}
            if ex:
                res.update({k: v for k, v in ex.items() if k != 'noz'})
            if ex.get('noz'):
                pass                                                  # pantalla de tickets: no hace falta mandar todo el panel otra vez
            elif self.es_jefe(r) and not r.get('demo_op'):             # su pantalla: el panel
                u = self._sup_url_nueva(chat, r)
                res['z'] = u.split('?z=', 1)[1] if '?z=' in u else ''
            elif self.es_op_facil(r):                                 # su pantalla: la del operador (también «ver como operador»)
                u = self._app_estado_url(chat, r, self._op_hoy(chat, r))
                res['s'] = u.split('?s=', 1)[1] if '?s=' in u else ''
        except Exception as e:
            self.log(f'ERROR canal app {chat}: {e!r}')
            self.bitacora_act(chat, 'error', f'app: {e!r}')
            res['ok'] = False
        finally:
            textos = self._tl_cap.cap[1]
            self._tl_cap.cap = None
            msgs, self._tl_cap.msgs = self._tl_cap.msgs, None
            solo, self._tl_cap.solo_app = self._tl_cap.solo_app, False
        if solo:
            res['msgs'] = msgs[-6:]
        if self._tl_cap.docs:
            res['docs'] = self._tl_cap.docs[:6]
        if self._tl_cap.imgs:
            res['imgs'] = self._tl_cap.imgs[:12]
        res['txt'] = '<br><br>'.join(self._html_seguro(t) for t in textos[-4:])[:3000] or ('✅ Listo.' if res['ok'] else '⚠️ No se pudo. Intente otra vez.')
        url_r = f"{rel}/cne{self._canal_clave('resp', chat, dia_ok)[:30]}"
        with self.lock:
            corto = {k_: v_ for k_, v_ in res.items() if k_ in ('id', 'ok', 's', 'z', 'txt')}
            mem['pids'][f'{chat}:{pid}'] = [time.time(), rel, url_r, corto]
        self._canal_guardar_memoria()
        self._canal_publicar(url_r, json.dumps(res, ensure_ascii=False).encode(), pid, chat, rel)

    def _canal_publicar(self, url, cuerpo_r, pid, chat, rel):
        """Publica la respuesta para la app. Si el servidor de paso pide calma (429: muchos pedidos de la PC), espera su turno y reintenta."""
        esperas = (3, 5, 8, 12, 15, 15, 15, 15, 15)       # hasta ~1:45 min: la app espera la respuesta ~2:40 min
        for intento in range(len(esperas) + 1):
            try:
                urllib.request.urlopen(urllib.request.Request(url, data=cuerpo_r, method='POST',
                                                              headers={'User-Agent': 'MonitoreoCNE', 'Content-Type': 'application/json', 'Title': pid}), timeout=20).read()
                self._relay_cuenta(rel, 'ok')
                return True
            except urllib.error.HTTPError as e:
                if (e.code == 429 or e.code >= 500) and intento < len(esperas):
                    self._relay_cuenta(rel, '429' if e.code == 429 else 'error')
                    time.sleep(esperas[intento] + secrets.randbelow(1500) / 1000)
                    continue
                self.log(f'ERROR respondiendo a la app {chat}: {e!r}')
                return False
            except Exception as e:                   # 🔁 corte de red / SSL / servidor lento: se reintenta (la app sigue esperando la respuesta)
                if intento < 4:
                    time.sleep((2, 4, 8, 12)[intento] + secrets.randbelow(1000) / 1000)
                    continue
                self.log(f'ERROR respondiendo a la app {chat} (tras 5 intentos): {e!r}')
                return False
        self.log(f'ERROR respondiendo a la app {chat}: el servidor de paso siguió pidiendo calma (429)')
        return False

    otrs_info = otrs_sync = otrs_como = None
    otrs_envio = None          # lo pone servidor.py: estado del envío a OTRS {m: manual/crear, k: hay clave, n: pendientes, sim: modo prueba}
    otrs_envio_cambiar = None  # lo pone servidor.py: (modo, quien) → texto
    retiro_cb = None           # lo pone servidor.py: (chat, r, cod, d) → texto (se retira del colegio: equipo apagado / prendido)
    persona_ficha = None       # lo pone servidor.py: (cedula, kit, grupos|None) → ficha de la persona
    buscar_todo = None         # lo pone servidor.py: (q, grupos|None) → escuelas, kits y personas
    kit_escaneo = None         # lo pone servidor.py: (chat, r, cod, d) → texto (el operador escaneó su kit)
    kits_panel = None          # lo pone servidor.py: (grupos|None, q) → kits del grupo para el panel
    kits_accion = None         # lo pone servidor.py: (accion, kit, cedula, quien, grupos|None, motivo) → texto
    tickets_panel = None       # lo pone servidor.py: (grupos|None) → datos compactos de tickets para el panel
    causa_operador = None      # lo pone servidor.py: (cod, causa, detalle, quien) → marca la causa con rol «operador»
    tickets_buscar = None      # lo pone servidor.py: (texto, grupos|None) → escuelas con sus tickets
    tk_reporte_panel = None    # lo pone servidor.py: (grupos|None, días) → 📊 reporte de tickets para el panel
    tk_reporte_xlsx = None     # lo pone servidor.py: (grupos|None, días) → bytes del Excel
    tickets_accion = None      # lo pone servidor.py: (accion, cod, quien, grupos|None, es_nacional) → texto

    def _ticket_txt(self, cod):
        """🎫 Después de pedir el ticket: se intenta crear YA (unos segundos) y se dice el número, cómo y a quién se mandó."""
        if not self.otrs_info:
            return ''
        if self.otrs_sync:
            h = threading.Thread(target=lambda: self.otrs_sync(), daemon=True)
            h.start()
            h.join(10)
        t = self.otrs_info(cod)
        num, est = t.get('ticket', ''), t.get('estado', '')
        l = ['', '━━━━━━━━━━']
        if num:
            l.append(f"🎫 <b>Ticket N.º {num}</b>" + (' (🧪 simulado, modo prueba)' if str(num).startswith('SIM') else '') + f" · {est}")
        elif est:
            l.append(f"🎫 Ticket: <b>{est.replace('_', ' ')}</b> (el número aparece en 🔴 Enlaces caídos cuando se cree)")
        if self.otrs_como:
            try:
                l.append(self.otrs_como())
            except Exception:
                pass
        return '\n'.join(l)

    def _relay_subir_foto(self, chat, ruta):
        """Sube una foto de la PC al servidor de paso para verla en la app (tema secreto de esa persona; se borra sola en 3 h)."""
        import urllib.request
        casa = self.foto_de(chat)
        try:
            datos = Path(ruta).read_bytes()
        except Exception as e:
            self.log(f'ERROR leyendo foto {ruta}: {e!r}')
            return ''
        for rel in [casa] + self._reservas_de(casa, self.relays_foto()):     # si el de casa no responde, el siguiente
            try:
                req = urllib.request.Request(f"{rel}/cne{self._canal_clave('img', chat)[:30]}", data=datos, method='PUT',
                                             headers={'User-Agent': 'MonitoreoCNE', 'Filename': Path(ruta).name})
                with urllib.request.urlopen(req, timeout=25) as f:
                    u = (json.loads(f.read()).get('attachment') or {}).get('url', '')
                if u:
                    return u
            except Exception as e:
                self.log(f'ERROR subiendo foto para la app {chat} a {rel}: {e!r}')
        return ''

    # ====================================================================== 📲 AVISOS DE LUZ / CLIMA (los 2 números del usuario ELEC)
    luz_resumen_txt = None      # lo pone servidor.py
    luz_24h_txt = None
    luz_enviar_mapa = None
    LUZ_B1, LUZ_B2 = '📊 Resumen ahora', '🕘 Últimas 24 h'
    LUZ_B3 = '📤 Informe: Excel / mensaje / copiar'
    luz_informe_txt = None      # lo pone servidor.py (el mismo informe de la página de ELEC, con el total de caídos)
    luz_xlsx_bytes = None       # lo pone servidor.py (el mismo Excel de la página de Luz + hoja «Caídos ahora»)

    @staticmethod
    def _wa_a_html(t):
        """El informe viene con formato de WhatsApp (*negrita*, _cursiva_): en Telegram se muestra con HTML."""
        import html as _h
        t = _h.escape(t, quote=False)
        t = re.sub(r'\*([^*\n]+)\*', r'<b>\1</b>', t)
        return re.sub(r'(?<![\w])_([^_\n]+)_(?![\w])', r'<i>\1</i>', t)

    @staticmethod
    def _trozos(t, n=3500):
        out, cur = [], ''
        for lin in t.split('\n'):
            if len(cur) + len(lin) + 1 > n and cur:
                out.append(cur)
                cur = ''
            cur += (lin + '\n')
        if cur.strip():
            out.append(cur)
        return out

    def _luz_informe_menu(self, chat):
        return self.enviar(chat, '📤 <b>Informe de ELEC</b>\nIncluye: sin luz, inundadas, incidencias abiertas y el <b>total de enlaces caídos ahora</b> '
                                 '(las escuelas a las que ya volvió la luz no van). ¿Cómo lo quiere?',
                           inline=[[{'text': '📊 Excel', 'callback_data': 'luzinf:x'}, {'text': '💬 En mensaje', 'callback_data': 'luzinf:m'}],
                                   [{'text': '📋 Para copiar y pegar (WhatsApp, correo…)', 'callback_data': 'luzinf:c'}]])

    def _luz_informe_enviar(self, chat, modo):
        try:
            if modo == 'x':
                if not self.luz_xlsx_bytes:
                    return self.enviar(chat, '⚠️ El Excel no está disponible ahora.', self.teclado_luz(chat))
                ok = self.enviar_documento(chat, f"Informe_ELEC_{time.strftime('%Y%m%d_%H%M')}.xlsx", self.luz_xlsx_bytes(),
                                           '📊 <b>Informe ELEC</b> · hojas: luz/clima/contingencias, últimas 24 h y <b>caídos ahora</b>.')
                self.bitacora_act(chat, 'luz', 'ELEC descargó el informe en Excel')
                return self.enviar(chat, '✅ Ahí está el Excel. Lo puede reenviar o abrir en el teléfono.' if ok else '⚠️ No se pudo mandar el Excel, intente de nuevo.',
                                   self.teclado_luz(chat))
            if not self.luz_informe_txt:
                return self.enviar(chat, '⚠️ El informe no está disponible ahora.', self.teclado_luz(chat))
            t = self.luz_informe_txt()
            if modo == 'm':
                for tr in self._trozos(t):
                    self.enviar(chat, self._wa_a_html(tr.rstrip()))
                self.bitacora_act(chat, 'luz', 'ELEC pidió el informe en mensaje')
                return self.enviar(chat, '↗️ Para mandarlo: mantenga presionado el mensaje → <b>Reenviar</b>.', self.teclado_luz(chat))
            import html as _h
            for tr in self._trozos(t, 3300):
                self.enviar(chat, '<pre>' + _h.escape(tr.rstrip(), quote=False) + '</pre>')
            self.bitacora_act(chat, 'luz', 'ELEC pidió el informe para copiar')
            return self.enviar(chat, '📋 <b>Toque el recuadro</b> y se copia. Luego péguelo en WhatsApp o en el correo (las *negritas* salen bien en WhatsApp).',
                               self.teclado_luz(chat))
        except Exception as e:
            self.log(f'ERROR informe ELEC por Telegram: {e!r}')
            return self.enviar(chat, f'⚠️ No se pudo armar el informe: {e}', self.teclado_luz(chat))

    def es_tel_luz(self, tel):
        from personal import norm_tel
        t = norm_tel(tel)
        return bool(t) and t in {norm_tel(x) for x in (self.cfg().get('luz_avisos_tels') or [])[:2]}

    luz_app_datos = None       # lo pone servidor.py: datos de la página ELEC (mapa + incidencias)
    luz_detalle = None         # lo pone servidor.py: escuela, quién está y sus teléfonos (solo por el canal, nunca en el enlace)
    luz_resolver = None        # lo pone servidor.py: ✅ resuelto (la incidencia pasa al historial)

    def _app_luz(self, chat, r, d):
        """🗺️ Pedidos de la página de ELEC: datos en vivo · detalle de una escuela (quién está y sus teléfonos) · ✅ resuelto (pasa al historial)."""
        a = str(d.get('accion', ''))
        jefe = self.es_jefe(r) and not r.get('luz_avisos')
        ex = {'noz': 1}
        try:
            if a == 'luz_det':
                ex['det'] = self.luz_detalle(d.get('cod'))
            elif a == 'luz_res':
                if jefe:
                    ex.update(det=self.luz_detalle(d.get('cod')), msg='🧪 Está «viendo como ELEC»: aquí solo se mira, no se cambia nada.')
                else:
                    quien = (r.get('nombre') or 'ELEC') + ' (ELEC)'
                    n = self.luz_resolver(d.get('cod'), d.get('id'), quien, str(d.get('obs', ''))[:200])
                    ex.update(det=self.luz_detalle(d.get('cod')), msg=f"✅ Listo: {n} incidencia(s) marcada(s) como RESUELTA(S). Ya no titila; queda en el historial." if n else 'ℹ️ Ya estaba resuelta.')
                    self.bitacora_act(chat, 'app', f"ELEC resolvió incidencia {d.get('cod', '')}")
            ex['luz'] = self.luz_app_datos()
        except ValueError as e:
            ex['msg'] = '⚠️ ' + str(e)
        self._tl_cap.extra = ex

    def _luz_canal_q(self, chat):
        """Lo que la página de ELEC necesita para hablar con la PC (sin teléfonos ni datos: solo las claves del día de ESTE chat)."""
        try:
            ch = self.canal_estado(chat) if chat else None
            if not ch:
                return ''
            fr = self.relay_de(chat)
            q = {'ch': ch, 'ci': chat, 'fr': fr, 'frs': self._reservas_de(fr, self.relays_casa())}
            return '&c=' + base64.urlsafe_b64encode(json.dumps(q, separators=(',', ':')).encode()).decode().rstrip('=')
        except Exception as e:
            self.log(f'ERROR canal ELEC: {e!r}')
            return ''

    def luz_url(self, chat=None):
        """🗺️ Enlace a la página de ELEC (elec.html en GitHub) con el mapa y el tablero de incidencias de este momento (se rehace cada 60 s).
        Con el chat, la página además se actualiza EN VIVO, muestra el detalle de la escuela y permite marcar ✅ resuelto."""
        b = self._luz_url_base()
        return b + self._luz_canal_q(chat) if b and chat else b

    def _luz_url_base(self):
        c = self.__dict__.setdefault('_luz_cache', {})
        if c.get('t') and time.time() - c['t'] < 60:
            return c['url']
        if not self.luz_app_datos or not self.app_publica():
            return ''
        try:
            import zlib
            d_ = self.luz_app_datos()
            d_['ini'] = self.ini_app()

            def _arma(d__):
                z_ = zlib.compress(json.dumps(d__, ensure_ascii=False, separators=(',', ':')).encode(), 9)
                return self.app_publica() + 'elec.html?z=' + base64.urlsafe_b64encode(z_).decode().rstrip('=')
            url = _arma(d_)
            # 📏 GitHub rechaza enlaces muy largos («URI Too Long», ~8 000 caracteres). Si no entra, se aliviana por pasos
            #    (primero los puntos de «riesgo de lluvia», luego textos largos, luego se recorta): la página se completa EN VIVO por el canal.
            MAX_ = 6800
            if len(url) > MAX_:
                d_ = dict(d_)
                pasos = [lambda d: d.update(p=[p for p in d.get('p', []) if p[5] != 'ri']),
                         lambda d: d.update(s=[]),
                         lambda d: d.update(p=[p[:6] + [''] + p[7:] for p in d.get('p', [])]),
                         lambda d: d.update(i=[i[:9] + [''] + i[10:] for i in d.get('i', [])]),
                         lambda d: d.update(p=[p for p in d.get('p', []) if p[5] != 'vo'])]
                for f_ in pasos:
                    f_(d_)
                    url = _arma(d_)
                    if len(url) <= MAX_:
                        break
                n_ = len(d_.get('p', []))
                while len(url) > MAX_ and (d_.get('p') or d_.get('i')):
                    n_ = int(n_ * 0.8)
                    d_['p'] = d_.get('p', [])[:n_]
                    if len(url) > MAX_ * 1.3 or not d_['p']:
                        d_['i'] = d_.get('i', [])[:int(len(d_.get('i', [])) * 0.8)]
                    url = _arma(d_)
                self.log(f'PÁGINA ELEC: enlace aliviado para que entre en GitHub ({len(url)} caracteres, {len(d_.get("p", []))} puntos)')
        except Exception as e:
            self.log(f'ERROR página ELEC: {e!r}')
            return ''
        c.update(t=time.time(), url=url)
        self.log(f'PÁGINA ELEC: enlace de {len(url)} caracteres')
        return url

    def teclado_luz(self, chat=None):
        k = {'keyboard': [[{'text': self.LUZ_B1}, {'text': self.LUZ_B2}], [{'text': self.LUZ_B3}]], 'resize_keyboard': True, 'is_persistent': True}
        try:
            u_ = self.luz_url(chat)
            if u_:
                k['keyboard'] = [[{'text': '🗺️ VER MAPA E INCIDENCIAS', 'web_app': {'url': u_}}]] + k['keyboard']
        except Exception as e:
            self.log(f'ERROR botón mapa ELEC: {e!r}')
        return k

    _procesar_antes_luz = procesar

    # 📶 ¿Quién está CONECTADO? Se anota la última vez que cada persona usó el bot o la app (sirve para el tablero de conectados)
    def _visto(self, chat, donde='bot'):
        try:
            if not chat:
                return
            v = self.__dict__.get('_vistos')
            if v is None:
                v = self.leer_json(self._f_visto(), {}) or {}
                self._vistos = v
            v[str(chat)] = [time.strftime('%Y-%m-%d %H:%M:%S'), donde]
            if time.time() - self.__dict__.get('_visto_g', 0) > 60:
                self._visto_g = time.time()
                self.guardar_json(self._f_visto(), dict(v))
        except Exception:
            pass

    def _f_visto(self):
        return self.d_rep / 'visto.json' if hasattr(self, 'd_rep') else Path(str(self.f_reg)).parent.parent / 'reportes' / 'visto.json'

    def vistos(self):
        v = self.__dict__.get('_vistos')
        return dict(v) if v is not None else (self.leer_json(self._f_visto(), {}) or {})

    def exigir_start(self, motivo='', desde='', modo=''):
        """🔄 Cambió el modo (activar / encerar / terminar): TODOS los usuarios aprobados deben tocar /start para volver a entrar.
        Hasta entonces lo único que reciben es «El modo cambió. Toque /start…» (una sola vez por persona). No manda nada por su cuenta.
        Además se anota (y se guarda en jornadas/reingreso.json) quién estaba pendiente, para saber después quién volvió y quién quedó atascado."""
        with self.lock:
            regs_ = self.registros()
            self._reingreso_pend = {int(k) for k, v in regs_.items() if isinstance(v, dict) and v.get('estado') == 'aprobado' and str(k).lstrip('-').isdigit()}
            self._reingreso_avisado = set()
            try:
                self._rg_iniciar(regs_, motivo, desde, modo)
            except Exception as e:
                self.log(f'ERROR anotando el reingreso: {e!r}')
        self.sesiones.clear()                                  # flujos a medias (esperando foto / ubicación / código…)
        for k_ in ('_sup_cache', '_sup_mas', '_app_menu', '_aut_cache', '_app', 'actividad', '_op_bienv', '_luz_cache'):
            try:                                               # menús y pantallas guardadas por persona
                v_ = self.__dict__.get(k_)
                if isinstance(v_, dict):
                    v_.clear()
            except Exception:
                pass

    # ═══════════ 🔄 ¿QUIÉN YA VOLVIÓ A ENTRAR? (se guarda en jornadas/reingreso.json: sobrevive a un reinicio) ═══════════
    def _f_reingreso(self):
        f = self.__dict__.get('f_reingreso')
        return Path(f) if f else self.d_rep / 'jornadas' / 'reingreso.json'

    def _rg_lock(self):
        return self.__dict__.setdefault('_rg_lk', threading.RLock())

    def _rg(self):
        s_ = self.__dict__.get('_rg_est')
        if s_ is None:
            s_ = self._rg_est = {'desde': '', 'motivo': '', 'modo': '', 'total': 0, 'pendientes': {}, 'volvieron': {}, 'salieron': {},
                                 'interceptados': {}, 'previos': {}, 'recordados': {}}
        return s_

    @staticmethod
    def _rg_meta(r):
        """nombre / rol / código de un registro (sin teléfonos)."""
        r = r if isinstance(r, dict) else {}
        roles = [x for x in (r.get('roles') or {}).values() if x]
        recs = [x for x in (r.get('recintos') or []) if x]
        rol = r.get('rol') or ('supervisor' if r.get('supervisor') else '') or ('administrador' if r.get('avisos') else '') or (roles[0] if roles else '')
        return {'nombre': str(r.get('nombre') or '')[:60], 'rol': str(rol or ''), 'codigo': str(r.get('codigo') or (recs[0] if recs else ''))}

    def _rg_iniciar(self, regs, motivo='', desde='', modo=''):
        ahora = time.time()
        previos = {}
        for c_, t_ in list((self.__dict__.get('actividad') or {}).items()):      # quién usó el bot en la jornada que se acaba
            previos[str(c_)] = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(t_))
        try:
            for c_, v_ in (self.vistos() or {}).items():
                t_ = time.mktime(time.strptime(v_[0], '%Y-%m-%d %H:%M:%S'))
                if ahora - t_ < 12 * 3600 and str(c_) not in previos:
                    previos[str(c_)] = v_[0]
        except Exception:
            pass
        try:                                                      # encerar = cerrar + abrir seguidos: la 2.ª llamada hereda lo que anotó la 1.ª
            ant = self.__dict__.get('_rg_est') or {}
            if ant.get('desde') and ahora - time.mktime(time.strptime(ant['desde'], '%Y-%m-%d %H:%M:%S')) < 30:
                for c_, h_ in (ant.get('previos') or {}).items():
                    previos.setdefault(c_, h_)
        except Exception:
            pass
        pend = {str(k): self._rg_meta(v) for k, v in regs.items() if isinstance(v, dict) and v.get('estado') == 'aprobado' and str(k).lstrip('-').isdigit()}
        with self._rg_lock():
            self._rg_est = {'desde': desde or time.strftime('%Y-%m-%d %H:%M:%S'), 'motivo': motivo, 'modo': modo, 'total': len(pend), 'pendientes': pend,
                            'volvieron': {}, 'salieron': {}, 'interceptados': {}, 'previos': {c_: h_ for c_, h_ in previos.items() if c_ in pend}, 'recordados': {}}
            self._rg_guardar(ya=True)

    def _rg_guardar(self, ya=False):
        """Guarda el estado. Con muchos usuarios se junta en un solo guardado cada ~2 s (ya=True: al momento)."""
        if not ya:
            if self.__dict__.get('_rg_timer'):
                return
            def _t():
                self._rg_timer = None
                self._rg_guardar(ya=True)
            self._rg_timer = threading.Timer(2.0, _t)
            self._rg_timer.daemon = True
            self._rg_timer.start()
            return
        try:
            with self._rg_lock():
                f = self._f_reingreso()
                f.parent.mkdir(parents=True, exist_ok=True)
                self.guardar_json(f, json.loads(json.dumps(self._rg())))
        except Exception as e:
            self.log(f'ERROR guardando el reingreso: {e!r}')

    def reingreso_cargar(self):
        """Al arrancar: recupera de jornadas/reingreso.json a los que seguían pendientes (la puerta de reingreso sigue valiendo tras reiniciar)."""
        try:
            d = self.leer_json(self._f_reingreso(), {}) or {}
            if not isinstance(d, dict) or not isinstance(d.get('pendientes'), dict):
                return 0
            with self._rg_lock():
                e = self._rg()
                e.update({k: d.get(k, e[k]) for k in e})
                self._rg_est = e
                self._reingreso_pend = {int(k) for k in e['pendientes'] if str(k).lstrip('-').isdigit()}
                self._reingreso_avisado = set()
            return len(self._reingreso_pend)
        except Exception as e:
            self.log(f'ERROR cargando el reingreso: {e!r}')
            return 0

    def _en_normal(self):
        """⏸️ True si NO hay jornada activa (modo normal)."""
        try:
            if not callable(self.jornada_info):                 # (sin servidor conectado no se sabe el modo: no se asume «normal»)
                return False
            j = self.jornada_info()
            return not (isinstance(j, dict) and j.get('inicio'))
        except Exception:
            return False

    def _avisar_normal(self, chat):
        """⏸️ Modo normal: a quien seguía pendiente se le dice que el sistema está en pausa (sin botón para «entrar») y se le quita el teclado viejo."""
        pend = self.__dict__.get('_reingreso_pend')
        if pend:
            pend.discard(chat)
        self.__dict__.setdefault('_reingreso_avisado', set()).add(chat)
        self._rg_volvio(chat, 'normal')
        try:
            self.sesiones.pop(chat, None)
        except Exception:
            pass
        self.enviar(chat, self.MSG_NORMAL, {'remove_keyboard': True})

    def _rg_sesion_nueva(self, chat):
        """¿Tiene una conversación del bot que empezó DESPUÉS de activar el modo? (p. ej. llegó por la app y el bot le pide las fotos en el chat)"""
        try:
            ss = self.sesiones.get(chat) or {}
            t = float(ss.get('inicio') or ss.get('t') or 0)
            d = str(self._rg().get('desde') or '')
            return bool(t and d and t >= time.mktime(time.strptime(d[:19], '%Y-%m-%d %H:%M:%S')))
        except Exception:
            return False

    def _rg_app_al_dia(self, chat):
        """📱 Usó la app NUEVA (abierta después de activar el modo): ya está dentro del día → sale de «pendientes», para que lo que mande
        después por el chat (fotos, texto, ubicación) no se tome como algo viejo ni le reinicie la pantalla."""
        try:
            pend = self.__dict__.get('_reingreso_pend')
            if not pend:
                return
            for k in (chat, str(chat)) + ((int(chat),) if str(chat).lstrip('-').isdigit() else ()):
                if k in pend:
                    pend.discard(k)
                    self._rg_volvio(k, 'app')
        except Exception as e:
            self.log(f'ERROR reingreso app al día {chat}: {e!r}')

    def _rg_volvio(self, chat, como):
        if como != 'salir+registro' and self._en_normal() and not self.es_jefe(self.registros().get(str(chat)) or {}):
            como = 'normal'                                    # ⏸️ en modo normal nadie «vuelve a entrar»: solo queda avisado
        with self._rg_lock():
            e = self._rg()
            meta = e['pendientes'].pop(str(chat), None)
            if meta is None:
                return
            e['volvieron'][str(chat)] = {'hora': time.strftime('%H:%M:%S'), 'como': como, **meta}
        self._rg_guardar()

    def _rg_salio(self, chat):
        with self._rg_lock():
            e = self._rg()
            meta = e['pendientes'].pop(str(chat), None)
            if meta is None:
                return
            e['salieron'][str(chat)] = {'hora': time.strftime('%H:%M:%S'), **meta}
        self._rg_guardar()

    def _rg_contacto(self, chat):
        """Compartió su contacto después de «salir»: cuando quede aprobado cuenta como «volvió (salir+registro)»."""
        with self._rg_lock():
            x = self._rg()['salieron'].get(str(chat))
            if x is not None and not x.get('contacto'):
                x['contacto'] = time.strftime('%H:%M:%S')
        self._rg_guardar()

    def _rg_reconciliar(self):
        """Los que escribieron «salir» y ya volvieron a registrarse (aprobados otra vez) pasan a «volvieron»."""
        try:
            regs = self.registros()
            with self._rg_lock():
                e = self._rg()
                for k, x in list(e['salieron'].items()):
                    if (regs.get(k) or {}).get('estado') == 'aprobado' and x.get('contacto'):
                        e['salieron'].pop(k)
                        e['volvieron'][k] = {'hora': x['contacto'], 'como': 'salir+registro', **{z: x.get(z, '') for z in ('nombre', 'rol', 'codigo')}}
                        self._reingreso_pend.discard(int(k)) if k.lstrip('-').isdigit() else None
        except Exception as e_:
            self.log(f'ERROR conciliando el reingreso: {e_!r}')

    def _rg_interceptado(self, chat, que):
        """Una persona que aún no volvió tocó algo viejo (botón, texto, foto, ubicación, pantalla de la app): queda anotada como «atascada»."""
        try:
            with self._rg_lock():
                e = self._rg()
                if not e.get('desde'):
                    return
                e['interceptados'][str(chat)] = {'hora': time.strftime('%H:%M:%S'), 'que': que}
            self._rg_guardar()
        except Exception:
            pass

    def reingreso_estado(self):
        """Copia del estado para el panel / la API (sin teléfonos)."""
        self._rg_reconciliar()
        with self._rg_lock():
            return json.loads(json.dumps(self._rg()))

    def reingreso_recordar(self, quien=''):
        """📣 UN mensaje a cada persona que sigue pendiente: «El sistema cambió. Toque el botón para volver a entrar.» con el botón 🔄.
        Va en segundo plano y cede el paso a lo demás (como el aviso de modo). Devuelve cuántas personas se avisarán."""
        st = self.reingreso_estado()
        destino = [int(k) for k in st['pendientes'] if str(k).lstrip('-').isdigit() and (self.registros().get(str(k)) or {}).get('estado') == 'aprobado']
        if not destino:
            return 0
        for c_ in destino:
            self.__dict__.setdefault('_reingreso_avisado', set()).add(c_)       # la puerta no les repite el aviso
        def _hilo():
            n = 0
            for c_ in destino:
                while self._en_cola[0] > 5:
                    time.sleep(0.2)
                try:
                    if self._en_normal() and not self.es_jefe(self.registros().get(str(c_)) or {}):
                        self._avisar_normal(c_)
                        with self._rg_lock():
                            self._rg()['recordados'][str(c_)] = time.strftime('%H:%M:%S')
                        n += 1
                        time.sleep(0.1)
                        continue
                    self.destrabar(c_, quien, self.TXT_REINICIO_AUTO, 'recordado')      # 🔄 sale de lo viejo y le llega el inicio nuevo con su menú
                    with self._rg_lock():
                        self._rg()['recordados'][str(c_)] = time.strftime('%H:%M:%S')
                    n += 1
                except Exception:
                    pass
                time.sleep(0.1)
            self._rg_guardar(ya=True)
            self.log(f'🔄 recordatorio de reingreso enviado a {n} personas (pedido por {quien})')
        threading.Thread(target=_hilo, daemon=True).start()
        return len(destino)

    BTN_SACAR = '🚪 SALIR Y VOLVER A ENTRAR'
    TXT_RECORDAR = ('🔄 <b>El sistema cambió de modo.</b> Para que todo le funcione bien:\n'
                    '1️⃣ Toque <b>🚪 SALIR</b> (cierra lo viejo).\n2️⃣ Luego toque <b>▶️ INICIAR</b> y después <b>«ABRIR MENÚ»</b>.\n'
                    'No tiene que registrarse otra vez.')
    TXT_REINICIO_AUTO = ('🔄 <b>El sistema cambió de modo.</b> Ya se cerró su pantalla anterior.\n'
                         '👇 Abajo le llega el inicio nuevo: toque <b>«ABRIR MENÚ»</b>. No tiene que registrarse otra vez.')
    TEC_RECORDAR = {'inline_keyboard': [[{'text': '🚪 SALIR', 'callback_data': 'rg:salir'}], [{'text': '▶️ INICIAR', 'callback_data': 'reini'}]]}

    def destrabar(self, chat, quien='', texto=None, como='destrabado'):
        """🔓 El administrador DESTRABA a una persona desde la web: se borra lo que la tenía trabada (sesión a medias, marca de reingreso,
        contador de intentos) y se le hace un /start limpio (menú o, si no se ha vinculado, el pedido de su número).
        En MODO NORMAL solo se puede con supervisores / administradores (los demás no deben entrar). Devuelve (ok, texto)."""
        chat = int(chat)
        r = self.registros().get(str(chat)) or {}
        if self.esta_bloqueado(chat, r.get('telefono', '')):
            return False, 'está BLOQUEADO: use «🔓 Desbloquear»'
        fake = {'message': {'chat': {'id': chat, 'type': 'private'}, 'from': {'id': chat}, 'text': '/start'}}
        jefe = self.es_jefe(r) or self._es_supervisor_update(fake)
        if self._en_normal() and not jefe:
            return False, 'modo normal: solo se destraba a supervisores (los demás entran cuando se active un modo)'
        try:
            self.sesiones.pop(chat, None)
        except Exception:
            pass
        for k_ in ('_reingreso_avisado', '_reingreso_pend'):
            x_ = self.__dict__.get(k_)
            if x_:
                x_.discard(chat)
        for k_ in ('_aviso_normal', '_aviso_normal_c'):
            x_ = self.__dict__.get(k_)
            if isinstance(x_, dict):
                x_.pop(chat, None)
        try:
            with self.lock:
                d = self.rechazos()
                if str(chat) in d:
                    d[str(chat)]['motivos'] = {}               # el contador de intentos vuelve a cero (nunca se bloquea por lo de antes)
                    self.guardar_json(self.d_rep / 'telegram_rechazos.json', d)
        except Exception:
            pass
        with self._rg_lock():
            meta = self._rg()['pendientes'].pop(str(chat), None)
            if meta is not None:
                self._rg()['volvieron'][str(chat)] = {'hora': time.strftime('%H:%M:%S'), 'como': como, **meta}
        self._rg_guardar()
        self.enviar(chat, texto or '🔓 <b>El administrador le destrabó.</b> Siga las indicaciones de abajo.', {'remove_keyboard': True})
        u2 = {'update_id': 0, 'message': {'message_id': 0, 'date': int(time.time()), 'chat': {'id': chat, 'type': 'private'}, 'from': {'id': chat}, 'text': '/start'}}
        try:
            self.procesar(u2)
        except Exception as e:
            self.log(f'ERROR destrabando {chat}: {e!r}')
        self.log(f'🔓 DESTRABADO {chat} por {quien}')
        return True, 'destrabado'

    def reingreso_sacar_atascados(self, quien=''):
        """🚪 A los ATASCADOS (siguen pendientes y tocaron algo viejo): se les quita el teclado viejo, se borra su sesión vieja y les llega
        una ventana con UN botón «🚪 SALIR Y VOLVER A ENTRAR» (= /start, no tienen que registrarse otra vez). Devuelve cuántos."""
        st = self.reingreso_estado()
        regs = self.registros()
        icp = st.get('interceptados') or {}
        destino = [int(k) for k in st['pendientes'] if k in icp and str(k).lstrip('-').isdigit() and (regs.get(str(k)) or {}).get('estado') == 'aprobado']
        if not destino:
            return 0
        def _hilo():
            n = 0
            for c_ in destino:
                while self._en_cola[0] > 5:
                    time.sleep(0.2)
                try:
                    if self._en_normal() and not self.es_jefe(self.registros().get(str(c_)) or {}):                              # ⏸️ modo normal: solo se le avisa que está en pausa (sin botón de entrar)
                        self._avisar_normal(c_)
                        with self._rg_lock():
                            self._rg().setdefault('sacados', {})[str(c_)] = time.strftime('%H:%M:%S')
                        n += 1
                        time.sleep(0.1)
                        continue
                    try:
                        self.sesiones.pop(c_, None)                   # sesión vieja fuera: entra limpio
                    except Exception:
                        pass
                    self.__dict__.setdefault('_reingreso_avisado', set()).add(c_)
                    self.enviar(c_, '⚠️ <b>Su pantalla quedó vieja.</b> Ciérrela si la tiene abierta.', {'remove_keyboard': True})
                    self.destrabar(c_, quien, self.TXT_REINICIO_AUTO, 'sacado')
                    with self._rg_lock():
                        self._rg().setdefault('sacados', {})[str(c_)] = time.strftime('%H:%M:%S')
                    n += 1
                except Exception:
                    pass
                time.sleep(0.1)
            self._rg_guardar(ya=True)
            self.log(f'🚪 «salir y volver a entrar» enviado a {n} atascados (pedido por {quien})')
        threading.Thread(target=_hilo, daemon=True).start()
        return len(destino)

    BTN_QUIEN_VOLVIO = '🔄 ¿Quién volvió?'

    def reingreso_texto_tg(self):
        """Resumen para Telegram (administrador / supervisor general): cuentas y los primeros 30 que faltan por grupo."""
        import html
        f = self.__dict__.get('reingreso_api')
        d = f({'rol': 'admin'}) if callable(f) else None
        if not d or not d.get('desde'):
            return '🔄 Todavía no hubo ningún cambio de modo desde que se anotó esto.'
        pen = d['siguen_activos'] + d['sin_volver']
        l = [f"🔄 <b>Después del último cambio</b> ({d.get('motivo') or 'cambio de modo'} a las {str(d['desde'])[11:16]})",
             f"✅ Volvieron a entrar: <b>{d['volvieron']}/{d['total']}</b>",
             f"⚠️ Atascados (tocaron algo viejo y no volvieron): <b>{len(d['siguen_activos'])}</b>",
             f"⏳ Todavía no vuelven: <b>{len(d['sin_volver'])}</b>"]
        if d.get('salieron'):
            l.append(f"🚪 Escribieron «salir» y no se registraron: <b>{d['salieron']}</b>")
        por = {}
        for x in pen:
            por.setdefault(x.get('grupo') or 'Sin grupo', []).append(x)
        for g in sorted(por):
            xs = por[g]
            l.append(f"\n<b>{html.escape(g)}</b> ({len(xs)})")
            for x in xs[:30]:
                l.append(f"• {html.escape(nombre_propio(x.get('nombre', '')))} · {x.get('rol', '')} {x.get('codigo', '')}" + (' ⚠️' if x.get('accion') else ''))
            if len(xs) > 30:
                l.append(f"… y {len(xs) - 30} más (vea la lista completa en la página: 📶 Conectados)")
        return '\n'.join(l)[:3900]

    def _rg_tg(self, u):
        """Comando «🔄 ¿Quién volvió?» y su botón «📣 Recordar» (solo administrador / supervisor general). True si lo atendió."""
        q = u.get('callback_query')
        m = u.get('message') or {}
        chat = (q.get('message') if q else m or {}).get('chat', {}).get('id')
        if not chat:
            return False
        if q:
            if str(q.get('data', '')) != 'rg:rec':
                return False
        else:
            t_ = str(m.get('text') or '').strip().lower()
            if t_ not in (self.BTN_QUIEN_VOLVIO.lower(), '/quienvolvio', '/quien_volvio', '/volvio', '¿quién volvió?', 'quién volvió'):
                return False
        r = self.registros().get(str(chat)) or {}
        if not self.puede_pedir(r):
            if q:
                try:
                    self._llamar('answerCallbackQuery', {'callback_query_id': q['id'], 'text': '⛔ Solo el administrador o el supervisor general.', 'show_alert': True}, 10)
                except Exception:
                    pass
                return True
            return False
        if q:
            try:
                self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
            except Exception:
                pass
            n = self.reingreso_recordar(nombre_propio(r.get('nombre', '')))
            self.enviar(chat, f'📣 Se está avisando a <b>{n}</b> persona(s) que no volvieron. Un solo mensaje a cada una.' if n else '✅ No queda nadie pendiente.')
            return True
        self.enviar(chat, self.reingreso_texto_tg(), inline=[[{'text': '📣 Recordar ingresar (SALIR + INICIAR)', 'callback_data': 'rg:rec'}]])
        return True

    BTN_MI_GRUPO = '📶 Mi grupo: conectados'
    BTN_POR_SUP = '📶 Conectados por supervisor'
    BTN_RECORDAR = '📣 Recordar a los que faltan entrar'

    def destrabar_grupo(self, r, solo_atascados=False):
        """🔓 Desde Telegram: el supervisor de grupo destraba a los SUYOS que todavía no vuelven a entrar; el general / admin, a todos.
        A cada uno se le cierra lo viejo y le llega el inicio nuevo con su menú. Devuelve cuántos."""
        if self._en_normal():
            return 0
        st = self.reingreso_estado()
        regs = self.registros()
        de_grupo = bool(r.get('grupo_sup')) and not r.get('avisos')
        dest = []
        icp_ = st.get('interceptados') or {}
        for k in st['pendientes']:
            if solo_atascados and str(k) not in icp_:          # 🔓 solo los ATASCADOS (tocaron algo viejo)
                continue
            v = regs.get(str(k)) or {}
            if v.get('estado') != 'aprobado' or not str(k).lstrip('-').isdigit():
                continue
            if de_grupo and not any(self._sup_mios(r, c_) for c_ in (v.get('recintos') or [])):
                continue
            dest.append(int(k))
        quien = nombre_propio(r.get('nombre', '')) + ' (Telegram)'

        def _hilo():
            for c_ in dest:
                while self._en_cola[0] > 5:
                    time.sleep(0.2)
                try:
                    self.destrabar(c_, quien, self.TXT_REINICIO_AUTO, 'destrabado')
                except Exception:
                    pass
                time.sleep(0.15)
            self.log(f'🔓 destrabar desde Telegram por {quien}: {len(dest)} personas')
        threading.Thread(target=_hilo, daemon=True).start()
        return len(dest)

    def _ps_info(self, r):
        """(info para el servidor, es_de_grupo). Supervisor de grupo: solo SUS grupos · administrador / supervisor general: todo."""
        if r.get('estado') != 'aprobado' or not (r.get('supervisor') or r.get('avisos')) or self.autoridad_de(r):
            return None, False
        grs = [g for g in str(r.get('grupo_sup') or '').split(' / ') if g]
        if grs and not r.get('avisos'):
            return {'rol': 'supervisor', 'grupos': grs}, True
        return {'rol': 'admin', 'grupos': []}, False

    def por_sup_texto(self, r):
        """📶 Texto de Telegram: supervisor de grupo = su grupo y quién NO se conectó · administrador / general = ranking por supervisor (menor % primero)."""
        import html
        f = self.__dict__.get('por_sup_api')
        info, de_grupo = self._ps_info(r)
        if not callable(f) or info is None:
            return '📶 Esta información no está disponible.'
        filas = f(info) or []
        if not filas:
            return '📶 No hay grupos con gente para mostrar.'
        sem = lambda p: '🟢' if p >= 90 else '🔵' if p >= 60 else '🟠'
        if not de_grupo:
            fo_, fa_ = sum(x['faltan_op'] for x in filas), sum(x['faltan_asis'] for x in filas)
            l = [f'📶 <b>Conectados por supervisor</b> (los que más faltan, primero)\n❗ Faltan por conectar: <b>{fo_}</b> operadores · <b>{fa_}</b> asistentes']
            for i, x in enumerate(filas, 1):
                l.append(f"{i}. {sem(x['pct'])} <b>{html.escape(x['grupo'])}</b> · faltan <b>{x['faltan']}</b> ({x['pct']}% conectado)\n    👷 {x['op']['con']}/{x['op']['tot']} · 👥 {x['asis']['con']}/{x['asis']['tot']} · 🏫 {x['recintos']['con']}/{x['recintos']['tot']} · 🟢 {x['activos_hora']} activos 1 h")
            return '\n'.join(l)[:3900]
        l = []
        for x in filas:
            d = f(info, x['grupo']) or {}
            nc = d.get('no_conectados') or []
            l.append(f"📶 <b>Mi grupo: {html.escape(x['grupo'])}</b> {sem(x['pct'])} · faltan por conectar <b>{x['faltan']}</b>\n"
                     f"👷 Operadores {x['op']['con']}/{x['op']['tot']} · 👥 Asistentes {x['asis']['con']}/{x['asis']['tot']} · 🏫 Recintos {x['recintos']['con']}/{x['recintos']['tot']}\n"
                     f"🟢 Activos en la última hora: {x['activos_hora']}")
            if nc:
                l.append(f'\n❌ <b>Todavía NO se conectan ({len(nc)})</b>')
                for p in nc[:40]:
                    l.append(f"• {html.escape(p['nombre'])} · {p['rol']} · {html.escape(p['codigo'])}")
                if len(nc) > 40:
                    l.append(f'… y {len(nc) - 40} más (vea la lista completa en la página: 📶 Conectados)')
            else:
                l.append('\n✅ Todos conectados.')
        return '\n'.join(l)[:3900]

    def _ps_tg(self, u):
        """Botón «📶 Mi grupo: conectados» (supervisor de grupo) / «📶 Conectados por supervisor» (administrador y general) y su 🔄 Actualizar. True si lo atendió."""
        q = u.get('callback_query')
        m = u.get('message') or {}
        chat = (q.get('message') if q else m or {}).get('chat', {}).get('id')
        if not chat:
            return False
        if q:
            if str(q.get('data', '')) not in ('ps:r', 'ps:dtr', 'ps:dta'):
                return False
        else:
            t_ = str(m.get('text') or '').strip().lower()
            if t_ == self.BTN_RECORDAR.lower() or t_ in ('/recordar',):
                r0_ = self.registros().get(str(chat)) or {}
                if self._ps_info(r0_)[0] is None:
                    return False
                n_ = self.destrabar_grupo(r0_)
                self.enviar(chat, (f'📣 Se está avisando a <b>{n_}</b> persona(s) que todavía no entran'
                                   + (' de su grupo' if r0_.get('grupo_sup') and not r0_.get('avisos') else '')
                                   + ': se les cierra lo viejo y les llega su menú nuevo (un mensaje a cada una).') if n_ else
                           '✅ No queda nadie pendiente de entrar' + (' en su grupo.' if r0_.get('grupo_sup') else '.'))
                return True
            if t_ not in (self.BTN_MI_GRUPO.lower(), self.BTN_POR_SUP.lower(), '/migrupo', '/mi_grupo', '/conectados'):
                return False
        r = self.registros().get(str(chat)) or {}
        if self._ps_info(r)[0] is None:
            if q:
                try:
                    self._llamar('answerCallbackQuery', {'callback_query_id': q['id'], 'text': '⛔ Solo para supervisores.', 'show_alert': True}, 10)
                except Exception:
                    pass
                return True
            return False
        inline = [[{'text': '🔄 Actualizar', 'callback_data': 'ps:r'}], [{'text': '🔓 Destrabar SOLO a los atascados', 'callback_data': 'ps:dta'}],
                  [{'text': '📣 Recordar ingresar a TODOS los que faltan', 'callback_data': 'ps:dtr'}]]
        if q and str(q.get('data', '')) in ('ps:dtr', 'ps:dta'):
            n_ = self.destrabar_grupo(r, str(q.get('data', '')) == 'ps:dta')
            try:
                self._llamar('answerCallbackQuery', {'callback_query_id': q['id'], 'text': f'🔓 Destrabando a {n_} persona(s): les llega el inicio nuevo con su menú.', 'show_alert': True}, 10)
            except Exception:
                pass
            return True
        txt = self.por_sup_texto(r)
        if q:
            try:
                self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
            except Exception:
                pass
            self.editar(chat, q['message']['message_id'], txt + f"\n\n<i>Actualizado {time.strftime('%H:%M:%S')}</i>", inline)
            return True
        self.enviar(chat, txt, inline=inline)
        return True

    BTN_REINI = '🔄 Cerrar y volver a iniciar'
    FRASES_INICIO = ('cerrar', 'reiniciar', 'inicio', 'empezar')          # equivalen a /start (NO cierran la sesión: «salir» sigue igual)

    def texto_reingreso(self):
        """Texto plano del cambio de modo (lo pone el servidor: «✅ La prueba terminó…» / «🔄 El modo cambió a …»)."""
        return str(getattr(self, 'reingreso_texto', '') or '🔄 El modo cambió.')

    def campos_vieja(self, j=None):
        """Campos para que la app muestre una página final con un solo botón «Cerrar» (se suman a ok=False / error)."""
        try:
            j = j if isinstance(j, dict) else (self.jornada_info() if self.jornada_info else None)
        except Exception:
            j = None
        fin = bool(getattr(self, 'reingreso_fin', False))
        return {'vieja': 1, 'fin': 1, 'titulo': '✅ La prueba terminó' if fin else '🔄 El modo cambió', 'texto': self.texto_reingreso(),
                'modo': (j or {}).get('modo', '') if isinstance(j, dict) else '', 'modo_nombre': (j or {}).get('nombre', '') if isinstance(j, dict) else 'MODO NORMAL',
                'prueba_terminada': fin, 'boton': 'Cerrar'}

    @staticmethod
    def _plano(t):
        import unicodedata
        return ''.join(c for c in unicodedata.normalize('NFD', str(t or '').strip().lower()) if unicodedata.category(c) != 'Mn')

    def _puerta_reingreso(self, u):
        """True si el mensaje se atendió aquí. Tras un cambio de modo, lo primero que haga la persona (botón VIEJO, ubicación, foto, texto…)
        se ignora y recibe UNA vez el aviso con el botón «🔄 Cerrar y volver a iniciar» (= /start). /start, «cerrar», «reiniciar», «inicio»,
        «empezar», «salir» y compartir el contacto siempre pasan; los botones viejos se contestan para que no queden girando."""
        q = u.get('callback_query')
        m = u.get('message') or u.get('edited_message') or {}
        chat = (q.get('message') if q else m or {}).get('chat', {}).get('id')
        if not chat:
            return False
        pend = self.__dict__.get('_reingreso_pend')
        if q and str(q.get('data', '')) == 'rg:salir':                # 🚪 botón SALIR del recordatorio: = escribir «Salir» (cierra lo viejo)
            try:
                self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
            except Exception:
                pass
            u2 = {'update_id': u.get('update_id', 0), 'message': {'message_id': (q.get('message') or {}).get('message_id', 0), 'date': int(time.time()),
                                                                  'chat': {'id': chat, 'type': 'private'}, 'from': q.get('from') or {'id': chat}, 'text': 'Salir'}}
            self.procesar(u2)
            return True
        if q and str(q.get('data', '')) == 'reini':                    # 🔄 el botón grande: hace lo mismo que /start
            if pend:
                pend.discard(chat)
            self._rg_volvio(chat, 'reini')
            try:
                self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
            except Exception:
                pass
            u2 = {'update_id': u.get('update_id', 0), 'message': {'message_id': (q.get('message') or {}).get('message_id', 0), 'date': int(time.time()),
                                                                  'chat': {'id': chat, 'type': 'private'}, 'from': q.get('from') or {'id': chat}, 'text': '/start'}}
            self.procesar(u2)
            return True
        frase = False
        if not q and m.get('chat', {}).get('type', 'private') == 'private' and not self.sesiones.get(chat) or (pend and chat in pend):
            t_ = self._plano(m.get('text'))
            if not q and t_ in self.FRASES_INICIO and str((self.registros().get(str(chat)) or {}).get('estado')) == 'aprobado':
                m['text'] = '/start'                                   # «cerrar / reiniciar / inicio / empezar» = /start
                frase = True
        if m.get('contact'):
            self._rg_contacto(chat)                                    # (si había escrito «salir», cuenta cuando quede registrado otra vez)
        if not pend or os.environ.get('MONITOR_SIN_REINGRESO') or chat not in pend:
            return False
        if self._rg_sesion_nueva(chat):                                # 📱 ya está trabajando en el día (entró por la app nueva): no se le reinicia
            pend.discard(chat)
            self._rg_volvio(chat, 'app')
            return False
        if not q:
            t0 = str(m.get('text') or '').strip().lower().split('@')[0].split(' ')[0]
            if t0 == '/start' or m.get('contact') or t0 in ('salir', '/salir', '🚪'):
                if t0 == '/start' or m.get('contact'):
                    pend.discard(chat)                                 # volvió a ingresar: sigue el flujo normal
                    self._rg_volvio(chat, 'frase' if (frase or m.get('_kw')) else 'start')
                elif str(m.get('text') or '').strip().lower() in ('salir', '/salir', '🚪 salir'):
                    pend.discard(chat)                                 # «salir» siempre funciona (cierra la sesión como siempre)
                    self._rg_salio(chat)
                else:
                    pass
                return False
        if self._en_normal() and not self.es_jefe(self.registros().get(str(chat)) or {}):   # ⏸️ modo normal (los supervisores sí entran)
            if q:
                try:
                    self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
                except Exception:
                    pass
            self._avisar_normal(chat)
            return True
        av = self.__dict__.setdefault('_reingreso_avisado', set())
        txt = self.texto_reingreso()
        self._rg_interceptado(chat, 'botón viejo' if q else 'foto' if m.get('photo') else 'ubicación' if m.get('location') else 'texto')
        if q:
            try:
                self._llamar('answerCallbackQuery', {'callback_query_id': q['id'], 'text': txt[:190], 'show_alert': True}, 10)
            except Exception:
                pass
        if chat not in av:
            av.add(chat)
            r_ = self.registros().get(str(chat)) or {}
            if r_.get('estado') == 'aprobado':                 # 🔓 ATASCADO → se le arregla SOLO: se cierra lo viejo y le llega su menú nuevo
                try:
                    self.destrabar(chat, 'automático', self.TXT_REINICIO_AUTO, 'auto')
                    return True
                except Exception as e:
                    self.log(f'ERROR destrabando solo a {chat}: {e!r}')
            self.enviar(chat, f"{txt}\n\nToque el botón para volver a empezar.",
                        {'inline_keyboard': [[{'text': self.BTN_REINI, 'callback_data': 'reini'}]]})
        return True

    # ═══════════ 🪪 AUTOSERVICIO: «mi número no está en la lista» → escribe su cédula → lo aprueba su supervisor ═══════════
    # Antes: 2 contactos con número malo en la lista = bloqueo automático y el admin lo arreglaba a mano por WhatsApp.
    # Ahora: se le pide la cédula, se busca en Personal y se manda un pedido de aprobación (admins + supervisor general + supervisor de su grupo).
    telefono_cambiar_cb = None     # lo pone servidor.py: (nombre_de_quien_aprueba, id_persona, número_nuevo) → (status, dict) con la misma lógica de «Corregir número»
    cambio_log_cb = None           # lo pone servidor.py: texto → log_sistema('CAMBIO', texto)
    AUTOCED_TTL = 24 * 3600
    AUTOCED_INTENTOS = 3
    MSG_PIDE_CED = '📇 Su número no está en la lista. Escriba su número de CÉDULA (10 dígitos) para buscarlo.'
    MSG_CED_NO = 'No encontramos esa cédula. Revísela o pida a su supervisor que lo agregue.'
    MSG_CED_TEL = '📱 Ese parece un número de celular. Escriba su número de CÉDULA (10 dígitos).'
    MSG_CED_FORMATO = '📇 Escriba solo los 10 dígitos de su CÉDULA (sin letras ni guiones).'
    MSG_AC_ESPERA = '⏳ Su pedido fue enviado a su supervisor. Le avisaremos aquí.'

    def _ac_ruta(self):
        return self.base / 'telegram_autoced.json'

    def _ac_todo(self):
        d = self.leer_json(self._ac_ruta(), {})
        return d if isinstance(d, dict) else {}

    def _ac_set(self, chat, st):
        with self.lock:
            d = self._ac_todo()
            if st is None:
                d.pop(str(chat), None)
            else:
                d[str(chat)] = st
            self.guardar_json(self._ac_ruta(), d)

    def _ac_estado(self, chat):
        st = self._ac_todo().get(str(chat))
        if st and time.time() - float(st.get('ts', 0) or 0) > self.AUTOCED_TTL:
            self._ac_vencer(chat, st)
            return None
        return st

    def _ac_vencer(self, chat, st):
        self._ac_set(chat, None)
        for c_, mid in st.get('msgs') or []:
            self.editar(c_, mid, (st.get('txt') or '🔐 Pedido de ingreso') + '\n\n⌛ El pedido venció (24 h) sin respuesta.')
        try:
            self.enviar(int(chat), '⌛ Su pedido venció sin respuesta. Si aún necesita entrar, escriba /start y comparta su número otra vez.')
        except Exception:
            pass
        self.log(f'AUTOCED {chat}: pedido vencido (24 h)')

    def _ac_barrer(self):
        """Cada 10 min revisa los pedidos que pasaron de 24 h."""
        if time.time() - self.__dict__.get('_ac_barrido', 0) < 600:
            return
        self._ac_barrido = time.time()
        for k in list(self._ac_todo()):
            self._ac_estado(k)

    @staticmethod
    def _ac_u3(x):
        d = ''.join(ch for ch in str(x or '') if ch.isdigit())
        return '***' + d[-3:] if d else '***'

    @staticmethod
    def _ac_rol(p):
        from personal import ROLES
        return str(ROLES.get(p.get('rol'), p.get('rol') or '')).split(' · ')[0].split(' (')[0]

    def _ac_aprobadores(self, pers, chat=None):
        grupos = {str(p.get('grupo', '')) for p in pers if p.get('grupo')}
        out = []
        for k, v in list(self.registros().items()):
            if v.get('estado') != 'aprobado' or not str(k).lstrip('-').isdigit() or str(k) == str(chat):
                continue
            if v.get('avisos') or self.puede_pedir(v) or (v.get('supervisor') and grupos & set(str(v.get('grupo_sup', '')).split(' / '))):
                out.append(int(k))
        return out

    def _ac_cambio(self, txt):
        try:
            if self.cambio_log_cb:
                self.cambio_log_cb(txt)
        except Exception as e:
            self.log(f'ERROR log CAMBIO autoced: {e!r}')
        self.log('AUTOCED ' + txt)

    def _ac_iniciar(self, chat, m, tel, st):
        if st and st.get('estado') == 'pendiente':
            return self._ac_espera(chat)
        regs = self.registros()
        if str(chat) in regs and regs[str(chat)].get('estado') in ('registrando', 'pendiente'):
            regs.pop(str(chat), None)
            self.guardar_registros(regs)
        frm = m.get('from') or {}
        if not st:
            self.registrar_intento(chat, tel, frm)                      # queda en «intentos» (tablero → Corregir número) y avisa al admin
            self.registrar_rechazo(m, 'pide_cedula', chat, tel)         # (este motivo NO cuenta para el bloqueo automático)
        self._ac_set(chat, {'estado': 'pide_ced', 'tel': tel, 'tries': (st or {}).get('tries', 0), 'ts': time.time(),
                            'nombre_tg': ' '.join(x for x in (frm.get('first_name'), frm.get('last_name')) if x), 'usuario_tg': frm.get('username', '')})
        self.log(f'AUTOCED {chat}: número {self._ac_u3(tel)} no está en la lista → se le pide la cédula')
        return self.enviar(chat, self.MSG_PIDE_CED, {'remove_keyboard': True})

    def _ac_espera(self, chat):
        ult = self.__dict__.setdefault('_ac_ult', {})
        if time.time() - ult.get(chat, 0) < 20:
            return None
        ult[chat] = time.time()
        return self.enviar(chat, self.MSG_AC_ESPERA, {'remove_keyboard': True})

    def _ac_cedula(self, chat, m, st, txt):
        from personal import norm_ced, norm_tel
        d = ''.join(ch for ch in txt if ch.isdigit())
        if len(d) not in (9, 10) or len(re.sub(r'[\d\s\-.]', '', txt.lstrip('+'))) > 0:
            if txt.startswith('+') or (len(d) >= 11 and d.startswith('593')):
                return self.enviar(chat, self.MSG_CED_TEL, {'remove_keyboard': True})
            return self.enviar(chat, self.MSG_CED_FORMATO, {'remove_keyboard': True})
        pers = [p for p in (self.personal.por_cedula(norm_ced(d)) if self.personal else []) if not p.get('inactivo')]
        if not pers:
            es_tel = bool(self.personal and self.personal.por_telefono(d)) or norm_tel(d) == norm_tel(st.get('tel'))
            if es_tel:
                return self.enviar(chat, self.MSG_CED_TEL, {'remove_keyboard': True})
            st['tries'] = int(st.get('tries', 0)) + 1
            mm = {'chat': {'id': chat, 'type': 'private'}, 'from': m.get('from') or {}, 'text': '🪪 cédula ' + self._ac_u3(d) + ' (no está en la lista)'}
            self.registrar_rechazo(mm, 'cedula_no_existe', chat, st.get('tel', ''))
            if st['tries'] >= self.AUTOCED_INTENTOS:
                e = self.registrar_rechazo(mm, 'numero_no_esta', chat, st.get('tel', '')) or {}
                self._ac_set(chat, None)
                return self._bloqueo_auto(chat, e, st.get('tel', ''), 'cedula_no_existe', st['tries'], ocultar_tel=True)
            self._ac_set(chat, st)
            return self.enviar(chat, self.MSG_CED_NO, {'remove_keyboard': True})
        p0 = pers[0]
        apr = self._ac_aprobadores(pers, chat)
        if not apr:
            return self.enviar(chat, '⛔ Ahora no hay un supervisor disponible en el bot para aprobar su pedido. Comuníquese con su supervisor.', {'remove_keyboard': True})
        cods = sorted({str(p.get('codigo')) for p in pers if p.get('codigo')})
        donde = ', '.join(cods) or str(p0.get('grupo', '')).split(' - ')[0] or '—'
        txt_ap = (f"🔐 <b>Pide entrar:</b> {nombre_propio(p0.get('nombre', ''))} · {self._ac_rol(p0)} · {donde} · cédula {self._ac_u3(p0.get('cedula'))} · "
                  f"número de Telegram {self._ac_u3(st.get('tel'))} (en la lista: {self._ac_u3(p0.get('celular'))})")
        # 🪪 la cédula SÍ está en la lista: se le pregunta a la PERSONA si quiere actualizar su número (sin esperar a un aprobador)
        st.update(estado='pendiente', pid=p0.get('id'), ced=norm_ced(d), ts=time.time(), msgs=[], txt=txt_ap, tries=0)
        self._ac_set(chat, st)
        self.log(f"AUTOCED {chat}: cédula {self._ac_u3(d)} = {nombre_propio(p0.get('nombre', ''))} → se le pregunta si actualiza su número")
        kb = [[{'text': '✅ Sí, soy yo: actualizar mi número', 'callback_data': f'aced:yo:{chat}'}],
              [{'text': '❌ No soy yo', 'callback_data': f'aced:noyo:{chat}'}]]
        return self.enviar(chat, f"🪪 Su cédula está en la lista como <b>{nombre_propio(p0.get('nombre', ''))}</b> · {self._ac_rol(p0)} · {donde}.\n\n"
                                 f"Su número de Telegram no es el que está en la lista. ¿Quiere <b>actualizar su número</b> a este para poder entrar?", inline=kb)

    def _ac_boton(self, q):
        partes = str(q.get('data', '')).split(':')
        quien = (q.get('message') or {}).get('chat', {}).get('id') or (q.get('from') or {}).get('id')
        mid = (q.get('message') or {}).get('message_id')

        def resp(t, alerta=True):
            try:
                self._llamar('answerCallbackQuery', {'callback_query_id': q['id'], 'text': t[:190], 'show_alert': alerta}, 10)
            except Exception:
                pass
        if len(partes) < 3 or not partes[2].lstrip('-').isdigit():
            return resp('Pedido no válido.')
        acc, chat = partes[1], int(partes[2])
        st = self._ac_estado(chat)
        if not st or st.get('estado') != 'pendiente':
            if mid:
                self.editar(quien, mid, (st or {}).get('txt', '🔐 Pedido de ingreso') + '\n\nℹ️ Este pedido ya fue resuelto o venció.')
            return resp('Este pedido ya fue resuelto o venció.')
        pers = [p for p in (self.personal.por_ids([st.get('pid')]) if self.personal else [])]
        if acc in ('yo', 'noyo'):                        # 🪪 la propia persona confirma que es ella
            if quien != chat:
                return resp('Este botón es solo para la persona que pidió entrar.')
            if acc == 'noyo':
                self._ac_set(chat, None)
                resp('Entendido.', False)
                return self.enviar(chat, '❌ Entonces no podemos dejarlo entrar con esa cédula. Comuníquese con su supervisor.', {'remove_keyboard': True})
            acc = 'ok'
            autoserv = True
        else:
            autoserv = False
            if quien not in self._ac_aprobadores(pers, chat):
                return resp('Solo un administrador o el supervisor de su grupo puede responder.')
        with self.lock:                                  # el primero que toca gana
            st = self._ac_todo().get(str(chat)) or {}
            if st.get('estado') != 'pendiente':
                return resp('Otra persona ya respondió este pedido.')
            st['estado'] = 'resolviendo'
            self._ac_set(chat, st)
        p0 = pers[0] if pers else {}
        nom = (nombre_propio(p0.get('nombre', '')) + ' (él mismo, con su cédula)') if autoserv else (nombre_propio((self.registros().get(str(quien)) or {}).get('nombre', '')) or str(quien))
        nombre_p = nombre_propio(p0.get('nombre', ''))
        if acc == 'ok':
            cb = self.telefono_cambiar_cb
            if not cb:
                st['estado'] = 'pendiente'; self._ac_set(chat, st)
                return resp('Todavía no está disponible.')
            try:
                status, res = cb(nom, st.get('pid'), st.get('tel'))
            except Exception as e:
                status, res = 500, {'error': f'error interno ({e!r})'[:150]}
            if status != 200:
                st['estado'] = 'pendiente'; self._ac_set(chat, st)
                self.log(f'AUTOCED {chat}: no se pudo actualizar el número ({status})')
                return resp('No se pudo actualizar: ' + str((res or {}).get('error', 'error')))
            viejo3 = self._ac_u3(p0.get('celular'))
            tel = st.get('tel', '')
            if self.esta_bloqueado(chat, tel):
                self.desbloquear([str(chat)] + ([tel] if tel else []), f'{nom} (Telegram · autoservicio)')
            with self.lock:                              # contadores de intentos de vuelta a cero
                dr = self.rechazos()
                if str(chat) in dr:
                    dr[str(chat)]['motivos'] = {a: v for a, v in dr[str(chat)].get('motivos', {}).items() if a not in self.INTENTO_NO_AUT and a != 'cedula_no_existe'}
                    self.guardar_json(self.d_rep / 'telegram_rechazos.json', dr)
            self.quitar_intento(tel)
            self._ac_set(chat, None)
            for c_, mid_ in st.get('msgs') or []:
                self.editar(c_, mid_, st.get('txt', '') + f'\n\n✅ aprobado por {nom}')
            resp('✅ Número actualizado. Ya puede entrar.', False)
            self._ac_cambio(f"CAMBIO 🪪 autoservicio: {nombre_p} ({', '.join(sorted({str(p.get('codigo')) for p in pers if p.get('codigo')})) or '—'}) número ***{''.join(c for c in viejo3 if c.isdigit())[-3:]} → {self._ac_u3(tel)} · aprobado por {nom} (Telegram)")
            self.enviar(chat, '✅ Listo, ya puede usar el bot.', {'remove_keyboard': True})
            fake = {'message_id': 0, 'date': int(time.time()), 'chat': {'id': chat, 'type': 'private'},
                    'from': {'id': chat, 'username': st.get('usuario_tg', '')}, 'contact': {'phone_number': tel, 'user_id': chat}}
            regs = self.registros()
            regs.pop(str(chat), None) if (regs.get(str(chat)) or {}).get('estado') in ('registrando', 'pendiente') else None
            return self.registro(chat, fake, '', regs)
        # ❌ no es
        self._ac_set(chat, None)
        for c_, mid_ in st.get('msgs') or []:
            self.editar(c_, mid_, st.get('txt', '') + f'\n\n❌ rechazado por {nom}')
        resp('❌ Pedido rechazado.', False)
        self._ac_cambio(f"CAMBIO 🪪 autoservicio: pedido de ingreso como {nombre_p} RECHAZADO por {nom} (Telegram) · número de Telegram {self._ac_u3(st.get('tel'))}")
        self.enviar(chat, '❌ Su supervisor no lo reconoció. Comuníquese con él.', {'remove_keyboard': True})
        mm = {'chat': {'id': chat, 'type': 'private'}, 'from': {'id': chat, 'username': st.get('usuario_tg', '')}, 'text': '❌ el supervisor no lo reconoció'}
        e = self.registrar_rechazo(mm, 'numero_no_esta', chat, st.get('tel', '')) or {}
        n = sum(v for k, v in (e.get('motivos') or {}).items() if k in self.INTENTO_NO_AUT)
        if n >= self.max_intentos():
            e.setdefault('nombre_tg', st.get('nombre_tg', ''))
            return self._bloqueo_auto(chat, e, st.get('tel', ''), 'supervisor no lo reconoció', n, ocultar_tel=True)
        return None

    def _autoced_u(self, u):
        """Gancho de procesar(): True si el mensaje ya se atendió aquí."""
        self._ac_barrer()
        q = u.get('callback_query')
        if q:
            if str(q.get('data', '')).startswith('aced:'):
                self._ac_boton(q)
                return True
            return False
        m = u.get('message') or {}
        chat = (m.get('chat') or {}).get('id')
        if not chat or (m.get('chat') or {}).get('type', 'private') != 'private':
            return False
        txt = str(m.get('text') or '').strip()
        r = self.registros().get(str(chat))
        if r and r.get('estado') == 'aprobado':
            sol = re.sub(r'[\s\-]', '', txt)
            try:
                activo = self.jornada_info() if self.jornada_info else True
            except Exception:
                activo = True
            if activo and re.fullmatch(r'\d{10}', sol) and not self.sesiones.get(chat) and not r.get('luz_avisos') and not r.get('demo_op'):
                cods = [c for c in (r.get('recintos') or []) if c]
                rol = ''
                try:
                    from personal import ROLES
                    rr = (r.get('roles') or {}).get(cods[0]) if cods else ('supervisor' if r.get('supervisor') else '')
                    rol = str(ROLES.get(rr, rr or '')).split(' · ')[0].split(' (')[0]
                except Exception:
                    pass
                det = ' · '.join(x for x in (rol, ', '.join(cods[:3])) if x)
                self.enviar(chat, f"✅ Usted ya está registrado(a) como {nombre_propio(r.get('nombre', ''))}" + (f' ({det})' if det else '') +
                            '. No hace falta mandar su cédula ni su número. Toque ▶️ INICIAR.', self.teclado_menu(chat))
                return True
            return False
        if r and r.get('estado') not in ('registrando',):
            return False
        ct = m.get('contact') or {}
        tel = ct.get('phone_number', '') if ct else ''
        if self.esta_bloqueado(chat, tel or (r or {}).get('telefono', '')):
            return False
        st = self._ac_estado(chat)
        if ct:
            if ct.get('user_id') != (m.get('from') or {}).get('id') or not tel:
                return False
            if self.es_tel_luz(tel) or (self.personal and self.personal.por_telefono(tel)):
                if st:
                    self._ac_set(chat, None)
                return False
            return self._ac_iniciar(chat, m, tel, st) or True
        if not st:
            return False
        if st.get('estado') == 'pendiente':
            self._ac_espera(chat)
            return True
        if st.get('estado') == 'resolviendo':
            return True
        if not txt or txt.startswith('/'):
            self.enviar(chat, self.MSG_PIDE_CED, {'remove_keyboard': True})
            return True
        self._ac_cedula(chat, m, st, txt)
        return True

    # ═══════════ 🔤 PALABRAS CLAVE: INICIAR / SALIR en cualquier forma (mayúsculas, tildes, emoji, puntos, «/», «@bot», errores de 1 letra) ═══════════
    KW_INICIO = ('start', 'iniciar', 'inicio', 'inicia', 'empezar', 'comenzar', 'menu', 'hola', 'buenas', 'buenos dias', 'buenas tardes',
                 'buenas noches', 'buen dia', 'cerrar')
    KW_REINICIO = ('reiniciar', 'reini', 'reset', 'actualizar', 'reinicio')           # = «reiniciar»: borra lo a medias, avisa y manda el menú (rescate de siempre)
    KW_SALIDA = ('salir', 'exit', 'logout', 'log out', 'cerrar sesion', 'cerrar la sesion', 'finalizar', 'finalizar sesion', 'fin', 'end', 'stop',
                 'quit', 'terminar sesion')

    @staticmethod
    def _kw_norm(t):
        """Minúsculas, sin tildes, sin emoji/puntuación, sin «/» inicial ni «@bot» final, espacios simples."""
        import unicodedata
        t = unicodedata.normalize('NFD', str(t or '').lower())
        t = ''.join(c for c in t if unicodedata.category(c) != 'Mn')
        t = re.sub(r'@\w+', ' ', t)
        t = ''.join(c if (c.isalnum() and c.isascii()) or c == ' ' else ' ' for c in t)
        return ' '.join(t.split())

    def _kw_libre(self, chat):
        """True si el bot espera un texto libre de esa persona (motivo, descripción, cédula, nota, ticket…)."""
        try:
            s = self.sesiones.get(chat)
            if s:
                p = str(s.get('paso') or '')
                if not (p in ('op_ubic', 'op_cam_ubic', 'op_pantalla', 'ubic_auto', 'op_equipos', 'op_luz', 'op_cam_tipo', 'op_menu')
                        or p.startswith('op_chk_') or p.startswith('foto:')):
                    return True
            if chat in (self.__dict__.get('_tk') or {}):
                return True
            if self._ac_estado(chat):
                return True
        except Exception:
            return True
        return False

    def _kw_clase(self, texto, libre):
        """'inicio' | 'salida' | 'cancelar' | '' — SOLO si el mensaje ENTERO es una palabra clave (sin tolerar errores ni buscar dentro de frases).
        En un paso de texto libre solo cuentan «salir» y «cancelar» exactos."""
        n = self._kw_norm(texto)
        if not n:
            return ''
        if n == 'salir':
            return 'salida'
        if n == 'cancelar':
            return 'cancelar'
        if libre:
            return ''
        if n in self.KW_REINICIO:
            return 'reinicio'
        if n in self.KW_SALIDA:
            return 'salida'
        if n in self.KW_INICIO:
            return 'inicio'
        return ''

    def _palabras_u(self, u):
        """Reescribe el texto de un mensaje privado que es una palabra clave de INICIO → «/start» o de SALIDA → «salir». Los botones propios
        («Salir de la prueba», «🚪 Salir», «/start»…) quedan tal cual."""
        m = u.get('message')
        if not m or u.get('callback_query') or m.get('contact') or m.get('location') or m.get('photo'):
            return
        if (m.get('chat') or {}).get('type', 'private') != 'private':
            return
        raw = m.get('text')
        if not isinstance(raw, str) or not raw.strip():
            return
        rl = raw.strip().lower()
        if rl in ('/start', 'salir', '/salir', '🚪 salir', '/salir_prueba', '/fin_prueba', 'hola', 'menu', 'menú', '/menu', 'inicio', 'ayuda', '/ayuda'):
            return                       # ya los entiende el bot tal cual (no se toca lo que ya funcionaba)
        chat = (m.get('chat') or {}).get('id')
        if not chat:
            return
        try:
            if raw.strip() in (self.OP_SALIR_PRUEBA, self.BTN_REINI, self.OP_MENU, self.OP_VOLVER, self.OP_LISTO):
                return
        except Exception:
            pass
        clase = self._kw_clase(raw, self._kw_libre(chat))
        if clase == 'inicio':
            m['text'] = '/start'
            m['_kw'] = 'frase'
        elif clase == 'salida':
            m['text'] = 'salir'
            m['_kw'] = 'salir'
        elif clase == 'cancelar':
            m['text'] = 'cancelar'
        elif clase == 'reinicio':
            m['text'] = 'actualizar'                 # el rescate de siempre («Listo, se reinició» + menú nuevo); 'reiniciar' a secas lo toma la puerta de reingreso
            m['_kw'] = 'frase'

    def procesar(self, u):
        """Los números de avisos de luz solo reciben novedades y pueden pedir el resumen (en cualquier modo, 24 h). Nada técnico."""
        try:
            self._palabras_u(u)
        except Exception as e:
            self.log(f'ERROR palabras clave: {e!r}')
        try:
            if self._puerta_reingreso(u):
                return None
        except Exception as e:
            self.log(f'ERROR puerta de reingreso: {e!r}')
        self._tarde_u(u)
        try:
            if self._autoced_u(u):                                 # 🪪 «mi número no está en la lista» → cédula → aprobación del supervisor
                return None
        except Exception as e:
            self.log(f'ERROR autoservicio de cédula: {e!r}')
        try:
            if self._rg_tg(u):                                     # 🔄 «¿Quién volvió?» / 📣 Recordar (administrador y supervisor general)
                return None
        except Exception as e:
            self.log(f'ERROR ¿quién volvió?: {e!r}')
        try:
            if self._ps_tg(u):                                     # 📶 conectados de mi grupo / por supervisor (supervisores y administrador)
                return None
        except Exception as e:
            self.log(f'ERROR conectados por supervisor: {e!r}')
        q0 = u.get('callback_query')
        if q0 and str(q0.get('data', '')).startswith('op:cmp:'):       # 👥 «su compañero ya hizo la prueba»: volver / hacerla igual
            try:
                return self._pareja_cb(q0)
            except Exception as e:
                self.log(f'ERROR aviso de pareja: {e!r}')
                return None
        if q0 and str(q0.get('data', '')).startswith('op:ret:'):       # 🚪 «ya registró su retiro» / «me equivoqué» / «¿seguro que se retira?»
            try:
                return self._retiro_cb(q0)
            except Exception as e:
                self.log(f'ERROR retiro: {e!r}')
                return None
        if q0 and str(q0.get('data', '')).startswith('op:alm:'):       # 🚨 botones de la alarma de test
            try:
                return self._alarma_cb(q0)
            except Exception as e:
                self.log(f'ERROR alarma: {e!r}')
                return None
        if q0 and str(q0.get('data', '')).startswith('consent:'):      # 📝 «¿acepta enviar sus datos?» de un NO inscrito
            try:
                return self.consentimiento(q0)
            except Exception as e:
                self.log(f'ERROR consentimiento: {e!r}')
                return None
        if q0 and str(q0.get('data', '')).startswith('cxluz:'):        # ⚠️ «dice sin luz pero el enlace está ACTIVO»
            try:
                return self.luz_contra_respuesta(q0)
            except Exception as e:
                self.log(f'ERROR contradicción luz: {e!r}')
                return None
        if q0 and str(q0.get('data', '')).startswith('desbloq:'):      # 🔓 botón del aviso de bloqueo automático (en cualquier modo)
            try:
                return self.desbloquear_desde_tg(q0)
            except Exception as e:
                self.log(f'ERROR desbloqueando desde Telegram: {e!r}')
                return None
        try:
            q = u.get('callback_query')
            m = u.get('message') or {}
            chat = (q.get('message') if q else m or {}).get('chat', {}).get('id')
            self._visto(chat, 'bot')
            r = self.registros().get(str(chat)) if chat else None
            if r and r.get('luz_avisos') and r.get('estado') == 'aprobado':
                if not self.es_tel_luz(r.get('telefono', '')):          # lo quitaron de la lista: ya no recibe nada
                    return self.enviar(chat, '⛔ Este número ya no está configurado para recibir los avisos de luz.', {'remove_keyboard': True})
                t = (m.get('text') or '').strip()
                if q and str(q.get('data', '')).startswith('luzinf:'):      # 📤 informe: Excel / mensaje / para copiar
                    try:
                        self._llamar('answerCallbackQuery', {'callback_query_id': q['id'], 'text': '⏳ Armando el informe…'}, 10)
                    except Exception:
                        pass
                    return self._luz_informe_enviar(chat, str(q['data']).split(':', 1)[1])
                if t == self.LUZ_B3 or t.lower().lstrip('/') in ('informe', 'reporte', 'excel'):
                    return self._luz_informe_menu(chat)
                if t == self.LUZ_B2 and self.luz_24h_txt:
                    return self.enviar(chat, self.luz_24h_txt(), self.teclado_luz(chat))
                if self.luz_enviar_mapa:                 # 🗺️ primero la imagen (como la página) y luego el detalle
                    self.luz_enviar_mapa(chat, '🗺️ Guayas por cantón: ¿el pronóstico coincide con lo que pasa en las escuelas?')
                return self.enviar(chat, self.luz_resumen_txt() if self.luz_resumen_txt else '📊 Sin datos por ahora.', self.teclado_luz(chat))
            if chat and not r and not q and not m.get('contact') and (self.cfg().get('luz_avisos_tels') or []) and m.get('chat', {}).get('type', 'private') == 'private':
                try:
                    pausa = not (self.jornada_info() if self.jornada_info else True)
                except Exception:
                    pausa = False
                if pausa and (m.get('text') or '').strip().lower().lstrip('/') not in ('luz', 'avisos', 'avisos de luz', 'start luz'):
                    # 🕵️ desconocido con el bot en pausa: NO se le contesta (queda anotado para el administrador).
                    # Los 2 números de avisos de luz entran escribiendo «luz» (o compartiendo su contacto).
                    return self._procesar_antes_luz(u)
                if pausa:                                   # bot en pausa: igual se ofrece entrar a los de avisos de luz
                    ult = self.__dict__.setdefault('_aviso_normal', {})
                    if time.time() - ult.get(chat, 0) < 300:
                        return None
                    ult[chat] = time.time()
                    return self.enviar(chat, "📲 Si usted recibe los <b>avisos de luz y clima</b>, toque el botón de abajo.",
                                       {'keyboard': [[{'text': '📱 Recibir avisos de luz (compartir mi número)', 'request_contact': True}]], 'resize_keyboard': True, 'one_time_keyboard': True})
            if chat and not r and (m.get('contact') or {}).get('phone_number') and self.es_tel_luz(m['contact']['phone_number']) \
                    and (m.get('contact') or {}).get('user_id') == m.get('from', {}).get('id'):
                return self.registro(chat, m, '', self.registros())     # se registra aunque el bot esté en pausa (modo normal)
        except Exception as e:
            self.log(f'ERROR avisos de luz: {e!r}')
        return self._procesar_antes_luz(u)

    # ═══════════ 🏠 MODO CASA SIMULADO ═══════════
    # Prueban desde su casa: se GUARDA dónde está cada uno (su casa, en Personal y en el reporte),
    # pero para el sistema el reporte cuenta COMO SI estuviera en su recinto (punto del recinto, 0 m, no «lejos»).
    _agregar_reporte_sin_casa = agregar_reporte

    def _casa_simular(self, rep):
        try:
            if rep.get('casa_simulada') or rep.get('lat') in (None, '') or rep.get('lon') in (None, '') or not rep.get('codigo') or not self.pruebas_casa():
                return rep
            c = parse_coord((self.buscar(rep['codigo']) or {}).get('coordenadas', ''))
            if not c:
                return rep
            rl, ro = float(rep['lat']), float(rep['lon'])
            rep.update(casa_lat=rl, casa_lon=ro, casa_dist_m=round(distancia_m(c[0], c[1], rl, ro)), casa_simulada=True,
                       lat=c[0], lon=c[1], distancia_m=0, lejos=False)
        except Exception as e:
            self.log(f'ERROR modo casa simulado: {e!r}')
        return rep

    def agregar_reporte(self, rep, dia=True):
        c0_ = self.__dict__.get('_alest_cache') or {}     # ⚡ un reporte nuevo puede cambiar el avance del test: se marca VIEJO (se recalcula en el
        for k0_ in list(c0_):                             #    próximo toque, UNO solo; mientras tanto los demás usan el último, no hacen fila)
            c0_[k0_] = (0, c0_[k0_][1])
        return self._agregar_reporte_sin_casa(self._casa_simular(rep), dia)

    _app_accion_sin_casa = app_accion

    def app_accion(self, init, d):
        """🏠 modo casa: el viaje se simula (llega enseguida a su destino) y la ubicación «está en el punto»."""
        if self.pruebas_casa() and str(d.get('accion', '')) == 'punto':
            try:
                chat, r = self._app_quien(init)
                c, _, _ = self._op_destino_coord(chat, r)
                if c and d.get('lat') not in (None, '') and d.get('lon') not in (None, ''):
                    self._rec_guardar(chat, {'casa_ult': [float(d['lat']), float(d['lon'])]})
                    d = dict(d, lat=c[0], lon=c[1])
            except Exception as e:
                self.log(f'ERROR viaje modo casa: {e!r}')
        return self._app_accion_sin_casa(init, d)

    # ====================================================================== 🛠️ MIS NOVEDADES (el operador dice «✅ ya se arregló»)
    OP_NOVEDADES = '🛠️ Mis novedades: ¿ya se arregló?'
    NOV_TXT = {'acceso': '🚪 No se pudo ingresar', 'llegada': '🛣️ No se pudo llegar', 'seguridad': '🚓 Seguridad (policía / militares)',
               'luz': '💡 Sin luz', 'inundado': '🌊 Inundación', 'equipo': '🔧 Equipo'}
    op_problemas = None        # lo pone servidor.py: op_problemas(cod) → {'acceso', 'luz', …} abiertos en esa escuela
    op_resuelto = None         # lo pone servidor.py: op_resuelto(cod, problema, quien)

    _op_teclado_sin_nov = _op_teclado

    def _op_teclado(self, chat, r=None, est=None):
        k = self._op_teclado_sin_nov(chat, r, est)
        try:
            if self.op_problemas and isinstance(k, dict) and k.get('keyboard') is not None and not any(
                    b.get('text') == self.OP_NOVEDADES for f in k['keyboard'] for b in f):
                k = dict(k, keyboard=list(k['keyboard']) + [[{'text': self.OP_NOVEDADES}]])      # ⬇️ al FINAL del menú
        except Exception as e:
            self.log(f'ERROR botón mis novedades: {e!r}')
        return k

    def _nov_abiertas(self, r):
        out = []
        for cod in self._op_cods(r):
            try:
                for p_ in sorted(self.op_problemas(cod) or ()):
                    if p_ in self.NOV_TXT:
                        out.append((cod, p_))
            except Exception as e:
                self.log(f'ERROR novedades de {cod}: {e!r}')
        return out

    def _nov_u(self, u):
        if not self.op_problemas or not self.op_resuelto:
            return False
        m = u.get('message') or {}
        q = u.get('callback_query')
        if q and str(q.get('data', '')).startswith('nv:'):
            chat = (q.get('from') or {}).get('id') or ((q.get('message') or {}).get('chat') or {}).get('id')
            try:
                self._llamar('answerCallbackQuery', {'callback_query_id': q['id']}, 10)
            except Exception:
                pass
            r = self.registros().get(str(chat), {})
            mid = (q.get('message') or {}).get('message_id')
            p = str(q['data']).split(':')
            if p[1] == 'no':
                return self.editar(chat, mid, '👍 Entendido: <b>sigue igual</b>. Su supervisor ya lo tiene en la lista.') or True
            cod, prob = (p[2] if len(p) > 2 else ''), (p[3] if len(p) > 3 else '')
            if not self.es_op_facil(r) or cod not in self._op_cods(r) or prob not in self.NOV_TXT:
                return self.editar(chat, mid, '⚠️ Esa escuela no es suya.') or True
            quien = nombre_propio(r.get('nombre', ''))
            self.op_resuelto(cod, prob, f'{quien} (operador)')
            self.log(f'NOVEDAD RESUELTA por operador {chat}: {cod} {prob}')
            nom = (self.buscar(cod) or {}).get('recinto', '') or cod
            self.editar(chat, mid, f'✅ Listo: <b>{self.NOV_TXT[prob]}</b> en {cod} quedó como <b>arreglado</b>. Ya le avisé a su supervisor. Gracias.')
            gr = (self.buscar(cod) or {}).get('grupo', '')
            for k_, v_ in list(self.registros().items()):          # 📣 a los supervisores de ese grupo
                try:
                    if v_.get('estado') == 'aprobado' and gr and gr in [x for x in str(v_.get('grupo_sup') or '').split(' / ') if x] and not v_.get('avisos'):
                        self.enviar(int(k_), f'✅ <b>{cod} · {nom}</b>\nEl operador <b>{quien}</b> dice que <b>ya se arregló</b>: {self.NOV_TXT[prob]}.\n'
                                             f'<i>Ya salió de la lista. Si no es así, pídale que lo reporte otra vez.</i>')
                except Exception as e:
                    self.log(f'ERROR aviso novedad al supervisor {k_}: {e!r}')
            return True
        if str(m.get('text') or '').strip() != self.OP_NOVEDADES:
            return False
        chat = (m.get('chat') or {}).get('id')
        r = self.registros().get(str(chat), {})
        if not self.es_op_facil(r):
            return False
        ab = self._nov_abiertas(r)
        if not ab:
            self.enviar(chat, '✅ <b>No tiene novedades abiertas.</b>\nSi algo pasa (no puede entrar, sin luz, inundación…), repórtelo con el menú.', self._op_teclado(chat, r))
            return True
        inl = [[{'text': f'✅ Ya se arregló: {self.NOV_TXT[p_]}' + (f' ({c_})' if len({c for c, _ in ab}) > 1 else ''), 'callback_data': f'nv:ok:{c_}:{p_}'}] for c_, p_ in ab]
        inl.append([{'text': '❌ Sigue igual', 'callback_data': 'nv:no'}])
        self.enviar(chat, '🛠️ <b>Sus novedades abiertas</b>\n\n' + '\n'.join(f'• {c_}: {self.NOV_TXT[p_]}' for c_, p_ in ab)
                    + '\n\n👇 Si <b>ya se arregló</b>, tóquelo. Sale de la lista y se avisa a su supervisor.', inline=inl)
        return True

    _procesar_sin_nov = procesar

    def procesar(self, u):
        try:
            if self._nov_u(u):
                return None
        except Exception as e:
            self.log(f'ERROR mis novedades: {e!r}')
        return self._procesar_sin_nov(u)

    # ====================================================================== 🔒 una sola orden de test a la vez (toques repetidos)
    _orden_prueba_sin_uno = _orden_prueba
    _terminar_test_sin_uno = terminar_test

    def _test_uno(self):
        return self.__dict__.setdefault('_test_uno_lk', threading.Lock())

    def _orden_prueba(self, chat, r, n, cods=None, cerrar_anterior=True, motivo=''):
        lk = self._test_uno()
        if not lk.acquire(blocking=False):
            self.log(f'ORDEN prueba {n} IGNORADA: ya se está procesando otra (toque repetido) · {chat}')
            return '⏳ <b>Ya se está procesando otra orden del test</b> (iniciar o terminar). Espere a que termine; no vuelva a tocar.'
        try:
            return self._orden_prueba_sin_uno(chat, r, n, cods, cerrar_anterior, motivo)
        finally:
            lk.release()

    def terminar_test(self, quien, cods=None, _interno=False):
        if _interno:                                   # lo llama _orden_prueba, que ya tiene el candado
            return self._terminar_test_sin_uno(quien, cods, _interno=True)
        lk = self._test_uno()
        if not lk.acquire(blocking=False):
            self.log(f'TERMINAR test IGNORADO: ya se está procesando otra orden (toque repetido) · {quien}')
            return '⏳ Ya se está procesando otra orden del test (iniciar o terminar). Espere a que termine; no vuelva a tocar.'
        try:
            return self._terminar_test_sin_uno(quien, cods, _interno)
        finally:
            lk.release()

    # ====================================================================== 📣 recordar el test CON LA VENTANA (tarjeta con «▶️ COMENZAR TEST»)
    def recordar_test_ventana(self, quien='', solo_ver=False):
        """A los que YA llegaron y su equipo todavía no hizo el test abierto: la tarjeta con el botón que abre la app en la prueba."""
        o = self.test_abierto()
        if not o:
            return {'ok': False, 'error': 'No hay ningún test abierto.'}
        n, ident = o['n'], str(o.get('ts'))
        casa = o.get('casa')
        hechas, dest = set(), []
        for k, v in list(self.registros().items()):
            if not self.es_op_facil(v) or v.get('demo_op'):
                continue
            for c in self._op_cods(v):
                try:
                    est = self._op_hoy(int(k), v, c)
                except Exception:
                    continue
                x = (est.get('pruebas') or {}).get(n) or (est.get('pruebas') or {}).get(str(n))
                if x and x.get('test_msg') in ('ok', 'ya'):
                    hechas.add((c, est.get('equipo', 1)))
                    continue
                lg = est.get('llegada') or {}
                if casa or (lg.get('llegada') == 'si' and lg.get('escuela_abierta') != 'no'):
                    dest.append((int(k), v, est, c))
        dest = [d_ for d_ in dest if (d_[3], d_[2].get('equipo', 1)) not in hechas]
        if solo_ver:
            return {'ok': True, 'n': len(dest), 'test': n}
        ult = self.__dict__.get('_rec_vent_t', 0)
        if time.time() - ult < 180:
            return {'ok': False, 'error': f'Ya se recordó hace {int(time.time() - ult)} s. Espere 3 minutos (Telegram lo puede tomar como spam).'}
        self._rec_vent_t = time.time()

        def _env():
            from concurrent.futures import ThreadPoolExecutor
            def _uno(d_):
                k, v, est, c = d_
                try:
                    self.enviar(k, f"⏰ <b>RECUERDE: TEST DE CONEXIÓN {n} PENDIENTE</b>\nSu equipo todavía no lo hace. 👇 Toque <b>▶️ COMENZAR TEST</b> ahora.",
                                inline=self._alarma_boton(k, v, est, n, '', ident))
                except Exception as e:
                    self.log(f'ERROR recordar test (ventana) a {k}: {e!r}')
            with ThreadPoolExecutor(max(1, min(8, int(self.cfg().get('prueba_envio_hilos') or 8)))) as ex:
                list(ex.map(_uno, dest))
            self.log(f'📣 RECORDAR TEST {n} (ventana) por {quien}: {len(dest)} personas')
        threading.Thread(target=_env, daemon=True, name='recordar_test_ventana').start()
        return {'ok': True, 'n': len(dest), 'test': n}

    # ====================================================================== ✂️ mensajes largos (nombres completos): se parten en trozos < 4096
    _enviar_sin_partir = enviar

    def enviar(self, chat, texto, teclado=None, inline=None):
        t = str(texto or '')
        if len(t) <= 3900:
            return self._enviar_sin_partir(chat, texto, teclado, inline)
        partes, cur = [], ''
        for ln in t.split('\n'):
            while len(ln) > 3800:                     # (una sola línea gigante: se corta a la fuerza)
                if cur:
                    partes.append(cur)
                    cur = ''
                partes.append(ln[:3800])
                ln = ln[3800:]
            if cur and len(cur) + len(ln) + 1 > 3800:
                partes.append(cur)
                cur = ln
            else:
                cur = cur + '\n' + ln if cur else ln
        if cur:
            partes.append(cur)
        r = None
        for i, p in enumerate(partes):
            ult = i == len(partes) - 1
            r = self._enviar_sin_partir(chat, p, teclado if ult else None, inline if ult else None)
        return r
