# -*- coding: utf-8 -*-
"""🔀 Reubicaciones de recintos (por inundación, invierno, seguridad, daños…).

Módulo aparte: lo que se decide aquí NO toca el distributivo, ni el personal, ni la hoja de enlaces.
Se guarda en configuracion/reubicaciones.json y el resto del sistema lo ve «por encima»:
  • el recinto conserva su CÓDIGO (su operador y su asistente se van con él, sus reportes siguen siendo de ese punto),
  • pero su nombre, dirección y punto del mapa pasan a ser los del NUEVO lugar,
  • el enlace del recinto viejo deja de contar como caído (el equipo quedó allá) hasta que se marque «enlace trasladado»,
  • los contactos del recinto viejo (rector, conserje) dejan de recibir preguntas de ese punto (no se borran).
Al «↩️ Devolver» todo vuelve a ser como antes, sin haber cambiado nada de lo demás.
"""
import json
import threading
import time
from pathlib import Path

MOTIVOS = {'inundacion': '🌊 Inundación', 'invierno': '🌧️ Lluvias / invierno', 'deslave': '⛰️ Deslave / derrumbe',
           'seguridad': '🛡️ Seguridad', 'danos': '🏚️ Daños en la infraestructura', 'sin_luz': '⚡ Sin energía eléctrica',
           'disposicion': '📄 Disposición de la Delegación', 'otro': '📝 Otro motivo'}

TIPOS = {'contingencia': '🛟 Contingencia (valen los dos lugares)', 'reubicacion': '🔀 Reubicación (solo el lugar nuevo)'}


def tipo(r):
    """'contingencia' (vale marcar llegada en el lugar nuevo O en la escuela original) o 'reubicacion' (solo el lugar nuevo). Sin dato = contingencia."""
    t = (r or {}).get('tipo_cambio')
    return t if t in TIPOS else 'contingencia'


_LOCK = threading.Lock()
_ST = {'f': None, 'leer': None, 'guardar': None, 'ver': 0}


def configurar(d_conf, leer_json, guardar_json):
    _ST.update(f=Path(d_conf) / 'reubicaciones.json', leer=leer_json, guardar=guardar_json)


_FT = {'t': 0.0, 'k': None}


def _firma():
    import time as _t
    if _t.monotonic() - _FT['t'] < 1.0:               # ⚡ se mira la fecha del archivo como mucho 1 vez por segundo
        return _FT['k']
    try:
        st = _ST['f'].stat()
        k = (st.st_mtime_ns, st.st_size)
    except Exception:
        k = None
    _FT.update(t=_t.monotonic(), k=k)
    return k


_C = {'k': 'x', 'd': None}


def datos():
    """{'activas': {codigo: {...}}, 'historial': [...]} — se relee solo si el archivo cambió."""
    if not _ST['f']:
        return {'activas': {}, 'historial': []}
    k = _firma()
    if _C['k'] == k and _C['d'] is not None:
        return _C['d']
    d = _ST['leer'](_ST['f'], {}) if k else {}
    d = {'activas': d.get('activas') or {}, 'historial': d.get('historial') or []}
    _C.update(k=k, d=d)
    return d


def version():
    return _firma()


def activas():
    return datos()['activas']


def _guardar(d):
    _ST['guardar'](_ST['f'], d)
    _FT.update(t=0.0)
    _C.update(k='x', d=None)
    _ST['ver'] += 1


def nombre_nuevo(r):
    de = r.get('destino') or {}
    n = str(de.get('nombre') or '').strip().upper()
    det = str(de.get('detalle') or '').strip().upper()
    return f"{n} – {det}" if det and det not in n else n


def motivo_txt(r):
    m = MOTIVOS.get(r.get('motivo'), r.get('motivo') or '')
    t = str(r.get('motivo_txt') or '').strip()
    return f"{m}: {t}" if t and r.get('motivo') != 'otro' else (t or m)


def maps(r):
    de = r.get('destino') or {}
    if de.get('lat') not in (None, '') and de.get('lon') not in (None, ''):
        return f"https://maps.google.com/?q={float(de['lat']):.6f},{float(de['lon']):.6f}"
    return ''


# ───────────── lo que el resto del sistema ve «por encima» ─────────────

def aplicar_grupos(gs):
    """grupos() del servidor: el recinto reubicado toma el nombre, dirección y cantón del nuevo lugar (el código no cambia)."""
    act = activas()
    if not act:
        return gs
    for g in gs:
        rs = []
        for s in g['recintos']:
            r = act.get(str(s.get('codigo')))
            if r:
                de = r.get('destino') or {}
                s = {**s, 'recinto': nombre_nuevo(r) or s.get('recinto', ''), 'direccion': de.get('direccion') or s.get('direccion', ''),
                     'canton': de.get('canton') or s.get('canton', ''), 'parroquia': de.get('parroquia') or s.get('parroquia', ''),
                     'reubicado': {'tipo': tipo(r), 'de': (r.get('original') or {}).get('recinto', ''), 'motivo': motivo_txt(r), 'desde': r.get('corte') or r.get('creado', ''),
                                   'enlace': bool(r.get('enlace_trasladado'))}}
            rs.append(s)
        g['recintos'] = rs
    return gs


def aplicar_indice(idx):
    """Índice de enlaces: nombre y punto del nuevo lugar; el enlace del recinto viejo NO cuenta como caído mientras no se traslade."""
    act = activas()
    if not act:
        return idx
    for cod, r in act.items():
        o = idx.get(cod)
        if not o:
            continue
        de = r.get('destino') or {}
        o = dict(o)
        o['localidad'] = o['recinto_inf'] = nombre_nuevo(r) or o.get('localidad', '')
        if de.get('direccion'):
            o['direccion_b'] = de['direccion']
        ro = r.get('original') or {}
        orig = o.get('coordenadas') or ''               # 📍 el punto ORIGINAL de la escuela (hoja de enlaces) ANTES de moverlo al lugar nuevo
        if ro.get('lat') not in (None, '') and ro.get('lon') not in (None, ''):
            orig = f"{float(ro['lat']):.6f};{float(ro['lon']):.6f}"
        coords = ''
        if de.get('lat') not in (None, '') and de.get('lon') not in (None, ''):
            coords = f"{float(de['lat']):.6f};{float(de['lon']):.6f}"
        elif de.get('codigo_ref') and (idx.get(str(de['codigo_ref'])) or {}).get('coordenadas'):
            coords = idx[str(de['codigo_ref'])]['coordenadas']
        if coords:
            o['coordenadas'] = coords
        o['tipo_cambio'] = tipo(r)
        if tipo(r) == 'contingencia':
            if orig and coords and orig != coords:      # contingencia: vale marcar llegada en el lugar NUEVO o en la escuela ORIGINAL
                o['coordenadas_orig'] = orig
            o['contingencia'] = nombre_nuevo(r)
        o['reubicado'] = (r.get('original') or {}).get('recinto', '') or True
        if not r.get('enlace_trasladado'):
            if o.get('estado') == 'FALLO':
                o['estado'] = 'SIN DATOS'          # el equipo quedó en el recinto viejo: no es una caída del punto nuevo
                o['desde'] = ''
            o['enlace_pendiente'] = True
        idx[cod] = o
    return idx


def aplicar_personas(lista):
    """Personal (vista): el operador y el asistente se van con el recinto, con el nombre del lugar nuevo."""
    act = activas()
    if not act:
        return lista
    for p in lista:
        r = act.get(str(p.get('codigo') or ''))
        if r and p.get('rol') in ('operador', 'asistente'):
            p['recinto'] = nombre_nuevo(r) or p.get('recinto', '')
    return lista


def sin_contactos(cod):
    """Los contactos (rector, conserje) del recinto viejo no son del lugar nuevo: no se les pregunta ni se los muestra."""
    return str(cod) in activas()


def restaurar_personas(lista, cod, original):
    """Al devolver: si alguien guardó la lista con el nombre nuevo, vuelve el nombre original."""
    cambio = False
    for p in lista:
        if str(p.get('codigo') or '') == cod and p.get('rol') in ('operador', 'asistente') and original and p.get('recinto') != original:
            p['recinto'] = original
            cambio = True
    return cambio


# ───────────── altas, cambios y devoluciones ─────────────

def crear(codigo, original, destino, motivo, motivo_txt_='', comunicado='', corte='', quien='', grupo='', tipo_cambio=''):
    codigo = str(codigo).strip()
    if tipo_cambio not in ('', None) and tipo_cambio not in TIPOS:
        raise ValueError('Elija si es contingencia o reubicación.')
    if not codigo:
        raise ValueError('Falta el recinto que se reubica.')
    if motivo not in MOTIVOS:
        raise ValueError('Elija el motivo de la reubicación.')
    if motivo == 'otro' and not str(motivo_txt_ or '').strip():
        raise ValueError('Escriba cuál es el motivo.')
    de = {k: destino.get(k) for k in ('tipo', 'codigo_ref', 'nombre', 'detalle', 'direccion', 'canton', 'parroquia', 'lat', 'lon')}
    if de.get('tipo') not in ('recinto', 'direccion'):
        raise ValueError('Diga a dónde va: a otro recinto o a otra dirección.')
    de['nombre'] = str(de.get('nombre') or '').strip()
    if not de['nombre']:
        raise ValueError('Falta el nombre del lugar nuevo.')
    if de.get('codigo_ref') and str(de['codigo_ref']) == codigo:
        raise ValueError('El lugar nuevo no puede ser el mismo recinto.')
    for k in ('lat', 'lon'):
        if de.get(k) in ('', None):
            de[k] = None
        else:
            de[k] = float(de[k])
    if (de['lat'] is None) != (de['lon'] is None) or (de['lat'] is not None and not (-6 < de['lat'] < 2 and -92 < de['lon'] < -75)):
        raise ValueError('El punto del mapa no está en Ecuador: márquelo de nuevo.')
    ahora = time.strftime('%Y-%m-%d %H:%M:%S')
    with _LOCK:
        d = json.loads(json.dumps(datos()))
        ya = d['activas'].get(codigo)
        r = {'id': (ya or {}).get('id') or f"R{int(time.time() * 1000)}", 'codigo': codigo, 'grupo': grupo,
             'original': (ya or {}).get('original') or original, 'destino': de, 'motivo': motivo, 'motivo_txt': str(motivo_txt_ or '').strip(),
             'comunicado': str(comunicado or '').strip(), 'corte': str(corte or '').strip() or ahora,
             'creado': (ya or {}).get('creado') or ahora, 'por': (ya or {}).get('por') or quien,
             'enlace_trasladado': bool((ya or {}).get('enlace_trasladado')), 'avisos': (ya or {}).get('avisos') or [],
             'tipo_cambio': tipo_cambio or tipo(ya)}
        if ya:
            r['cambios'] = (ya.get('cambios') or []) + [{'fecha': ahora, 'quien': quien, 'antes': nombre_nuevo(ya), 'ahora': nombre_nuevo(r)}]
        d['activas'][codigo] = r
        d['historial'].append({'fecha': ahora, 'accion': ('cambió el destino' if ya else 'puso en contingencia' if r['tipo_cambio'] == 'contingencia' else 'reubicó'), 'codigo': codigo, 'quien': quien,
                               'de': r['original'].get('recinto', ''), 'a': nombre_nuevo(r), 'motivo': motivo_txt(r)})
        d['historial'] = d['historial'][-2000:]
        _guardar(d)
    return r, bool(ya)


def cambiar_tipo(codigo, nuevo, quien=''):
    """Pasa un recinto de contingencia a reubicación (o al revés) sin tocar nada más."""
    if nuevo not in TIPOS:
        raise ValueError('Elija si es contingencia o reubicación.')
    with _LOCK:
        d = json.loads(json.dumps(datos()))
        r = d['activas'].get(str(codigo))
        if not r:
            raise ValueError('Ese recinto no está reubicado.')
        antes = tipo(r)
        r['tipo_cambio'] = nuevo
        d['historial'].append({'fecha': time.strftime('%Y-%m-%d %H:%M:%S'), 'accion': f"cambió de {antes} a {nuevo}", 'codigo': str(codigo), 'quien': quien,
                               'de': '', 'a': nombre_nuevo(r), 'motivo': ''})
        _guardar(d)
    return r


def devolver(codigo, quien=''):
    codigo = str(codigo)
    with _LOCK:
        d = json.loads(json.dumps(datos()))
        r = d['activas'].pop(codigo, None)
        if not r:
            raise ValueError('Ese recinto no está reubicado.')
        ahora = time.strftime('%Y-%m-%d %H:%M:%S')
        r.update(devuelto=ahora, devuelto_por=quien)
        d['historial'].append({'fecha': ahora, 'accion': 'devolvió a su recinto', 'codigo': codigo, 'quien': quien,
                               'de': nombre_nuevo(r), 'a': (r.get('original') or {}).get('recinto', ''), 'motivo': motivo_txt(r), 'registro': r})
        _guardar(d)
    return r


def marcar(codigo, **campos):
    with _LOCK:
        d = json.loads(json.dumps(datos()))
        r = d['activas'].get(str(codigo))
        if not r:
            raise ValueError('Ese recinto no está reubicado.')
        aviso = campos.pop('aviso', None)
        r.update(campos)
        if aviso:
            r['avisos'] = (r.get('avisos') or [])[-30:] + [aviso]
        if 'enlace_trasladado' in campos:
            d['historial'].append({'fecha': time.strftime('%Y-%m-%d %H:%M:%S'), 'codigo': str(codigo), 'quien': campos.get('_quien', ''),
                                   'accion': '📡 enlace trasladado (se vigila otra vez)' if campos['enlace_trasladado'] else '📡 enlace sin trasladar',
                                   'de': '', 'a': nombre_nuevo(r), 'motivo': ''})
        r.pop('_quien', None)
        _guardar(d)
        return r


def texto_aviso(r):
    o = r.get('original') or {}
    de = r.get('destino') or {}
    cont = tipo(r) == 'contingencia'
    t = [f"{'🛟 <b>RECINTO CON CONTINGENCIA</b>' if cont else '🔀 <b>RECINTO REUBICADO</b>'} · {r['codigo']}",
         f"Motivo: <b>{motivo_txt(r)}</b>",
         *([f"📍 Su recinto tiene contingencia en <b>{nombre_nuevo(r)}</b>. Puede marcar llegada allí o en su escuela ({o.get('recinto', '')})."]
           if cont else [f"❌ Ya NO se trabaja en: {o.get('recinto', '')}", f"✅ Ahora vaya a: <b>{nombre_nuevo(r)}</b>"])]
    if de.get('direccion'):
        t.append(f"📍 {de['direccion']}" + (f" ({de.get('canton')})" if de.get('canton') else ''))
    if maps(r):
        t.append(f"🗺️ {maps(r)}")
    if r.get('corte'):
        t.append(f"🕙 Desde: {r['corte']}")
    if r.get('comunicado'):
        t.append(f"📄 {r['comunicado']}")
    t.append("Lo que reporte desde ahora (luz, internet, pruebas) es del recinto con su código; la llegada vale en cualquiera de los dos lugares." if cont
             else "Todo lo que reporte desde ahora (llegada, luz, internet, pruebas) es del lugar NUEVO.")
    return '\n'.join(t)
