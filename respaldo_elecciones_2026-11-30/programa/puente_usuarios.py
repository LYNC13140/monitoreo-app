# -*- coding: utf-8 -*-
"""Puente con USUARIOS CNE (sistema de creación de usuarios) — en los DOS sentidos.

Cada sistema tiene SU botón y empuja hacia el otro (los dos piden la misma clave y se congelan mientras dura):
  - Monitoreo «🔄 Actualizar usuarios»  → Usuarios CNE queda igual al Monitoreo (TICs): escuela, grupo y celular.
    El Monitoreo deja su lista en  usuarios\\hacia_usuarios_cne\\  y se lo pide a Usuarios CNE (pedido_a_usuarios.json).
  - Usuarios CNE «🔄 ACTUALIZAR MONITOREO» → el Monitoreo toma lo de Usuarios CNE (pedido_a_monitoreo.json).
  - Nadie actualiza solo por su cuenta.
Buzones (los dos dentro de la carpeta  usuarios\\  del Monitoreo):
    desde_usuarios_cne\\   lo deja Usuarios CNE (usuarios_cne.json, distributivo.xlsx, estado.json)
    hacia_usuarios_cne\\   lo deja el Monitoreo (monitoreo.json, diferencias.json, estado.json)
    puente\\               congelado.json (mientras se sincroniza NADIE edita en ninguno de los dos),
                          pedido_a_usuarios.json / respuesta_usuarios.json  y  pedido_a_monitoreo.json
Seguridad: copia de personal.json antes de aplicar, «Deshacer», y protección si el buzón trae muy poca gente."""
import hashlib, json, os, shutil, tempfile, threading, time
from datetime import datetime
from pathlib import Path

_lock = threading.Lock()
CONGELA_MAX_S = 180          # un congelado más viejo que esto se considera abandonado


def _leer(p, defecto):
    try:
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return defecto


def _escribir(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = str(p) + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def _ced(c):
    d = ''.join(ch for ch in str(c or '') if ch.isdigit())
    return '0' + d if len(d) == 9 else d


def _d_puente(d_usr):
    return Path(d_usr) / 'puente'


# ---------------------------------------------------------------- congelado (los dos sistemas)
def congelado(d_usr):
    """Devuelve el congelado vigente (dict) o None."""
    c = _leer(_d_puente(d_usr) / 'congelado.json', None)
    if c and time.time() - float(c.get('ts', 0)) < CONGELA_MAX_S:
        return c
    return None


def _congelar(d_usr, quien, motivo):
    _escribir(_d_puente(d_usr) / 'congelado.json', {'ts': time.time(), 'desde': datetime.now().strftime('%d/%m/%Y %H:%M:%S'),
                                                     'quien': quien, 'motivo': motivo, 'por': 'monitoreo'})


def _descongelar(d_usr):
    try:
        (_d_puente(d_usr) / 'congelado.json').unlink()
    except OSError:
        pass


# ---------------------------------------------------------------- Monitoreo → Usuarios CNE
def escribir_hacia(PERSONAL, d_usr, diferencias=None, motivo=''):
    """Deja la lista del Monitoreo (TICs) para que Usuarios CNE se corrija."""
    lista = PERSONAL.lista()
    out = {}
    for p in lista:
        c = _ced(p.get('cedula'))
        if len(c) != 10 or p.get('rol') not in ('operador', 'asistente'):
            continue
        out[c] = {'nombre': p.get('nombre', ''), 'celular': p.get('celular', ''), 'codigo': str(p.get('codigo', '')),
                  'recinto': p.get('recinto', ''), 'grupo': p.get('grupo', ''), 'rol': p.get('rol', '')}
    d = Path(d_usr) / 'hacia_usuarios_cne'
    h = hashlib.sha256(json.dumps(out, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
    _escribir(d / 'monitoreo.json', out)
    if diferencias is not None:
        _escribir(d / 'diferencias.json', diferencias)
    _escribir(d / 'estado.json', {'huella': h, 'fecha': datetime.now().strftime('%d/%m/%Y %H:%M:%S'), 'personas': len(out),
                                  'motivo': motivo, 'regla': 'el Monitoreo (TICs) manda en escuela, grupo y celular'})
    return {'personas': len(out), 'huella': h}


def pedir_a_usuarios(d_usr, quien, espera_s=45):
    """Le pide a Usuarios CNE que tome la lista del Monitoreo y vuelva a dejar su buzón. Espera su respuesta."""
    dp = _d_puente(d_usr)
    pid = f"{int(time.time() * 1000)}"
    try:
        (dp / 'respuesta_usuarios.json').unlink()
    except OSError:
        pass
    _escribir(dp / 'pedido_a_usuarios.json', {'id': pid, 'quien': quien, 'fecha': datetime.now().strftime('%d/%m/%Y %H:%M:%S')})
    fin = time.time() + espera_s
    while time.time() < fin:
        r = _leer(dp / 'respuesta_usuarios.json', None)
        if r and str(r.get('id')) == pid:
            return r
        time.sleep(1)
    return {'ok': False, 'sin_respuesta': True,          # el pedido queda: Usuarios CNE lo toma apenas se abra
            'error': 'Usuarios CNE no respondió (¿está abierto?). El pedido quedó guardado: se igualará apenas se abra Usuarios CNE.'}


# ---------------------------------------------------------------- Usuarios CNE → Monitoreo
def estado(d_usr):
    buzon = Path(d_usr) / 'desde_usuarios_cne'
    nuevo = _leer(buzon / 'estado.json', None)
    aplicado = _leer(Path(d_usr) / 'puente_aplicado.json', None)
    hay = bool(nuevo) and (not aplicado or aplicado.get('huella') != nuevo.get('huella'))
    return {'buzon': nuevo, 'aplicado': aplicado, 'hay_cambios': hay, 'congelado': congelado(d_usr),
            'hacia': _leer(Path(d_usr) / 'hacia_usuarios_cne' / 'estado.json', None),
            'regla': 'El Monitoreo (TICs) manda: de Usuarios CNE solo se traen usuario/rol CNE y personas nuevas.'}


def _simular(PERSONAL, xlsx):
    """Importa el distributivo de Usuarios CNE en una COPIA (no toca nada real). Devuelve la lista resultante."""
    tmp = Path(tempfile.mkdtemp(prefix='puente_'))
    try:
        shutil.copy2(PERSONAL.f, tmp / 'personal.json')
        for extra in ('autoridad_sembrada.txt',):
            if (Path(PERSONAL.f).with_name(extra)).exists():
                shutil.copy2(Path(PERSONAL.f).with_name(extra), tmp / extra)
        t = type(PERSONAL)(tmp, PERSONAL.leer_json, PERSONAL.guardar_json, f_tickets=tmp / 'tickets_cnt.json')
        if xlsx.exists():
            t.importar_excel(xlsx.read_bytes(), quitar=False)
        return t.lista()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _comparar(actuales, simulada):
    """Qué personas serían NUEVAS y en qué difiere Usuarios CNE de lo del Monitoreo (sin aplicarlo)."""
    por_ced = {_ced(p.get('cedula')): p for p in actuales if _ced(p.get('cedula'))}
    ids = {p.get('id') for p in actuales}
    nuevos, difs = [], []
    for p in simulada:
        c = _ced(p.get('cedula'))
        a = por_ced.get(c)
        if a is None and p.get('id') not in ids:
            if len(c) == 10:
                nuevos.append(p)
            continue
        if a is None:
            continue
        d = {}
        for k in ('codigo', 'grupo', 'celular'):
            if str(a.get(k) or '') != str(p.get(k) or ''):
                d[k] = {'monitoreo': a.get(k, ''), 'usuarios_cne': p.get(k, '')}
        if d:
            difs.append({'cedula': c, 'nombre': a.get('nombre', ''), 'recinto_monitoreo': a.get('recinto', ''), **d})
    return nuevos, difs


def _proteccion(base, nuevo, actuales):
    if len(base) < 100 or (actuales and (nuevo or {}).get('personas', 0) < 0.5 * len([p for p in actuales if p.get('origen') == 'excel'])):
        return 'El buzón de Usuarios CNE trae muy poca gente comparado con lo que hay: no se aplicó para no dañar nada.'
    return ''


def actualizar_usuarios(PERSONAL, d_usr, quien=''):
    """🔄 Botón «Actualizar usuarios» del MONITOREO: Usuarios CNE se iguala al Monitoreo (TICs).
    Los dos quedan congelados mientras dura. El Monitoreo NO cambia nada suyo."""
    with _lock:
        d_usr = Path(d_usr)
        _congelar(d_usr, quien, 'El Monitoreo está actualizando Usuarios CNE')
        try:
            h = escribir_hacia(PERSONAL, d_usr, motivo=f'Actualizar usuarios ({quien})')
            r = pedir_a_usuarios(d_usr, quien)
            return {'ok': bool(r.get('ok')), 'enviados': h['personas'], 'usuarios_cne': r, 'sin_respuesta': bool(r.get('sin_respuesta')),
                    'mensaje': r.get('mensaje') or r.get('error') or '', 'error': None if r.get('ok') else (r.get('error') or 'Usuarios CNE no pudo actualizarse'),
                    'fecha': datetime.now().strftime('%d/%m/%Y %H:%M:%S'), 'quien': quien}
        except Exception as e:
            return {'ok': False, 'error': 'No se pudo actualizar Usuarios CNE: ' + str(e)[:200]}
        finally:
            _descongelar(d_usr)


def aplicar(PERSONAL, d_usr, d_respaldos, quien='automático', quitar=False, forzar=False):
    """🔄 Botón «ACTUALIZAR MONITOREO» de USUARIOS CNE: el Monitoreo toma lo que dejó Usuarios CNE
    (usuarios, roles, escuelas, grupos y celulares). Congelado mientras dura, copia antes y «Deshacer». Nunca lanza error."""
    with _lock:
        d_usr, d_respaldos = Path(d_usr), Path(d_respaldos)
        _congelar(d_usr, quien, 'Usuarios CNE está actualizando el Monitoreo')
        try:
            buzon = d_usr / 'desde_usuarios_cne'
            nuevo = _leer(buzon / 'estado.json', None)
            if not nuevo:
                return {'ok': False, 'error': 'Usuarios CNE todavía no dejó información.'}
            ap = _leer(d_usr / 'puente_aplicado.json', {})
            if not forzar and ap.get('huella') == nuevo.get('huella'):
                return {'ok': True, 'cambio': False, 'mensaje': 'Sin cambios: el Monitoreo ya tiene lo último de Usuarios CNE.'}
            base = _leer(buzon / 'usuarios_cne.json', {})
            xlsx = buzon / 'distributivo.xlsx'
            actuales = PERSONAL.lista()
            err = _proteccion(base, nuevo, actuales)
            if err:
                return {'ok': False, 'error': err}
            d_respaldos.mkdir(parents=True, exist_ok=True)
            sello = datetime.now().strftime('%Y%m%d_%H%M%S')
            shutil.copy2(PERSONAL.f, d_respaldos / f'personal_antes_puente_{sello}.json')
            f_cne = d_usr / 'usuarios_cne.json'
            if f_cne.exists():
                shutil.copy2(f_cne, d_respaldos / f'usuarios_cne_antes_puente_{sello}.json')
            for viejo in sorted(d_respaldos.glob('*_antes_puente_*.json'))[:-20]:      # solo se guardan los últimos 20
                try:
                    viejo.unlink()
                except OSError:
                    pass
            cel_x = {p.get('id'): p.get('cel_excel') for p in actuales}
            res = PERSONAL.importar_excel(xlsx.read_bytes(), quitar=bool(quitar)) if xlsx.exists() else {}
            _escribir(f_cne, base)
            lista_ = PERSONAL.lista()
            for p in lista_:                     # «cel_excel» es lo que trajo el Excel de TICs: lo de Usuarios CNE no lo reemplaza
                if p.get('id') in cel_x:         # (así un celular corregido a mano no lo pisa la próxima carga del Excel)
                    if cel_x[p['id']] is None:
                        p.pop('cel_excel', None)
                    else:
                        p['cel_excel'] = cel_x[p['id']]
            n_base = PERSONAL._aplicar_base(lista_, base)
            out = {'ok': True, 'cambio': True, 'fecha': datetime.now().strftime('%d/%m/%Y %H:%M:%S'), 'quien': quien,
                   'huella': nuevo.get('huella'), 'agregados': res.get('agregados', 0), 'actualizados': res.get('actualizados', 0),
                   'quitados': res.get('quitados', 0), 'cambiaron_escuela_o_rol': res.get('cambiaron_escuela_o_rol', 0),
                   'celulares_cambiados': res.get('celulares_cambiados', 0), 'con_usuario_cne': n_base, 'total': len(PERSONAL.lista())}
            _escribir(d_usr / 'puente_aplicado.json', out)
            return out
        except Exception as e:
            return {'ok': False, 'error': 'No se pudo actualizar: ' + str(e)[:200]}
        finally:
            _descongelar(d_usr)


def previa(PERSONAL, d_usr):
    """VISTA PREVIA: qué traería de Usuarios CNE, SIN tocar nada real."""
    with _lock:
        try:
            d_usr = Path(d_usr)
            buzon = d_usr / 'desde_usuarios_cne'
            nuevo = _leer(buzon / 'estado.json', None)
            if not nuevo:
                return {'ok': False, 'error': 'Usuarios CNE todavía no dejó información (en Usuarios CNE → Proceso → «Enviar al Monitoreo ahora»).'}
            base = _leer(buzon / 'usuarios_cne.json', {})
            actuales = PERSONAL.lista()
            err = _proteccion(base, nuevo, actuales)
            if err:
                return {'ok': False, 'error': err}
            simulada = _simular(PERSONAL, buzon / 'distributivo.xlsx')
            nuevos, difs = _comparar(actuales, simulada)
            usuarios = sum(1 for p in actuales if (base.get(_ced(p.get('cedula'))) or {}).get('usuario_cne', p.get('usuario_cne')) != p.get('usuario_cne'))
            return {'ok': True, 'agregados': len(nuevos), 'cambiaron_escuela_o_rol': 0, 'usuarios_cne_distintos': usuarios,
                    'celulares_cambiados': 0, 'actualizados': usuarios, 'total_despues': len(actuales) + len(nuevos), 'total_antes': len(actuales),
                    'diferencias_usuarios_cne': len(difs),
                    'ejemplos_nuevos': [f"{p.get('nombre', '')} → {p.get('recinto', '')} ({p.get('grupo', '')})" for p in nuevos[:12]],
                    'ejemplos_movidos': [f"{d['nombre']}: el Monitoreo lo tiene en {d.get('codigo', {}).get('monitoreo', '') or d['recinto_monitoreo']}, "
                                         f"Usuarios CNE dice {d.get('codigo', {}).get('usuarios_cne', '')}" for d in difs if 'codigo' in d][:12],
                    'fecha_buzon': nuevo.get('fecha', ''),
                    'regla': 'El Monitoreo (TICs) manda: estas diferencias NO se aplican aquí; se le mandan a Usuarios CNE para que se corrija.'}
        except Exception as e:
            return {'ok': False, 'error': 'No se pudo calcular la vista previa: ' + str(e)[:200]}


def deshacer(PERSONAL, d_usr, d_respaldos, quien=''):
    """Vuelve al personal.json y usuarios_cne.json que había justo antes de la última actualización del puente."""
    with _lock:
        try:
            d_usr, d_respaldos = Path(d_usr), Path(d_respaldos)
            ps = sorted(d_respaldos.glob('personal_antes_puente_*.json'))
            if not ps:
                return {'ok': False, 'error': 'No hay ninguna copia anterior para deshacer.'}
            ult = ps[-1]
            sello = ult.stem.replace('personal_antes_puente_', '')
            sello_nuevo = datetime.now().strftime('%Y%m%d_%H%M%S')
            shutil.copy2(PERSONAL.f, d_respaldos / f'personal_antes_deshacer_{sello_nuevo}.json')      # por si te arrepientes
            f_cne = d_usr / 'usuarios_cne.json'
            if f_cne.exists():
                shutil.copy2(f_cne, d_respaldos / f'usuarios_cne_antes_deshacer_{sello_nuevo}.json')
            lista = _leer(ult, None)
            if not isinstance(lista, list) or len(lista) < 50:
                return {'ok': False, 'error': 'La copia anterior parece dañada; no se restauró nada.'}
            PERSONAL.guardar(lista)
            cne = d_respaldos / f'usuarios_cne_antes_puente_{sello}.json'
            if cne.exists():
                shutil.copy2(cne, f_cne)
            nuevo = _leer(d_usr / 'desde_usuarios_cne' / 'estado.json', {})
            out = {'ok': True, 'cambio': True, 'deshecho': True, 'fecha': datetime.now().strftime('%d/%m/%Y %H:%M:%S'), 'quien': quien,
                   'huella': nuevo.get('huella'), 'restaurado_de': ult.name, 'total': len(lista)}
            _escribir(d_usr / 'puente_aplicado.json', out)       # misma huella: no se vuelve a aplicar solo hasta que Usuarios CNE cambie algo
            return out
        except Exception as e:
            return {'ok': False, 'error': 'No se pudo deshacer: ' + str(e)[:200]}


def atender_pedido(PERSONAL, d_usr, d_respaldos):
    """Si Usuarios CNE pidió «actualizar el Monitoreo» (su botón), se hace la parte segura. Devuelve el resultado o None."""
    dp = _d_puente(d_usr)
    ped = _leer(dp / 'pedido_a_monitoreo.json', None)
    if not ped:
        return None
    try:
        (dp / 'pedido_a_monitoreo.json').unlink()
    except OSError:
        pass
    r = aplicar(PERSONAL, d_usr, d_respaldos, quien=f"Usuarios CNE ({ped.get('quien', '')})", forzar=True)
    _escribir(dp / 'respuesta_monitoreo.json', {'id': ped.get('id'), 'fecha': datetime.now().strftime('%d/%m/%Y %H:%M:%S'),
                                               **{k: v for k, v in r.items() if k in ('ok', 'error', 'agregados', 'actualizados', 'cambiaron_escuela_o_rol', 'celulares_cambiados', 'con_usuario_cne', 'total', 'mensaje')}})
    return r
