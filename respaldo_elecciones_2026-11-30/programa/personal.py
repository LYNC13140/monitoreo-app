# -*- coding: utf-8 -*-
"""Lista de personal de los recintos (operadores, asistentes, responsables).

Se carga desde el Excel del Distributivo (una hoja por grupo) y se puede
editar desde el Monitoreo (menu Campo -> Personal).
"""
import json, threading, time, io
from pathlib import Path

ROLES = {'operador': 'Operador', 'asistente': 'Asistente', 'responsable': 'Responsable', 'supervisor': 'Supervisor / técnico',
         'cpe': 'Personal del CPE (digitación) · sin acceso al bot',
         'autoridad': 'Autoridad (Director/a de la Delegación) · solo resúmenes',
         'contacto': 'Contacto de la escuela (rector / conserje)'}


def es_cpe(p):
    """Los «SUPERVISOR DIGITACIÓN ACTAS» del CPE: se llaman supervisores pero son un rol del CPE, no supervisores de recintos."""
    return str(p.get('grupo', '')).upper().startswith('CPE')


def norm_tel(t):
    d = ''.join(ch for ch in str(t or '') if ch.isdigit())
    if d.startswith('593'):
        d = d[3:]
    d = d.lstrip('0')
    return d[-9:] if len(d) >= 9 else d


def norm_ced(c):
    d = ''.join(ch for ch in str(c or '') if ch.isdigit())
    if len(d) == 9:
        d = '0' + d
    return d


# Correcciones confirmadas de nombres de grupo / supervisor
SUPERVISORES_DATOS = [  # supervisores / técnicos de grupo (hoja SUPERVISORES del monitoreo, 03/11/2026)
    {'grupo': 'G1 - LUIS GALLEGOS', 'usuario_web': 'luis.gallegos', 'nombre': 'LUIS ANTONIO GALLEGOS REYES', 'cedula': '', 'celular': ''},
    {'grupo': 'G2 - KEILA MORANTE', 'usuario_web': 'keila.morante', 'nombre': 'KEILA NICOLLE MORANTE MURILLO', 'cedula': '', 'celular': ''},
    {'grupo': 'G3 - MIGUEL SOLORZANO', 'usuario_web': 'miguel.solorzano', 'nombre': 'ANGEL MIGUEL SOLORZANO ALAVA', 'cedula': '', 'celular': ''},
    {'grupo': 'G4 - IVAN VILLEGAS', 'usuario_web': 'ivan.villegas', 'nombre': 'STEVEN IVAN VILLEGAS PEÑAFIEL', 'cedula': '', 'celular': ''},
    {'grupo': 'G5 - LEIDY COLLANTES', 'usuario_web': 'leidy.collantes', 'nombre': 'LEIDY BRIGITTE COLLANTES ZAMBRANO', 'cedula': '', 'celular': ''},
    {'grupo': 'G6 - YADIRA NUÑEZ', 'usuario_web': 'yadira.nunez', 'nombre': 'YADIRA JAZMIN NUÑEZ NOBOA', 'cedula': '', 'celular': ''},
    {'grupo': 'G7 - KATTYA ORRALA', 'usuario_web': 'kattya.orrala', 'nombre': 'KATTYA DE LOS ANGELES ORRALA CAJAS', 'cedula': '', 'celular': ''},
    {'grupo': 'G8 - ALBERTO CRUZ', 'usuario_web': 'alberto.cruz', 'nombre': 'ALBERTO ANTONIO CRUZ ESPINOZA', 'cedula': '', 'celular': ''},
    {'grupo': 'G10 - MARCOS ESPINOZA', 'usuario_web': 'marcos.espinoza', 'nombre': 'MARCOS ERNESTO ESPINOZA QUEZADA', 'cedula': '', 'celular': ''},
    {'grupo': 'G11 - JHON PARRAGA', 'usuario_web': 'jhon.parraga', 'nombre': 'JHON MICHAEL PARRAGA DONAIRA', 'cedula': '', 'celular': ''},
    {'grupo': 'G13 - JONATHAN RUBIO', 'usuario_web': 'jonathan.rubio', 'nombre': 'JONATHAN FRANCISCO RUBIO ZURITA', 'cedula': '', 'celular': ''},
    {'grupo': 'G12 - JORDAN VALENCIA', 'usuario_web': 'jordan.valencia', 'nombre': 'JORDAN ESTUARDO VALENCIA TOMALA', 'cedula': '', 'celular': ''},
    {'grupo': 'G9-1 - ALBERTO ACUÑA', 'usuario_web': 'alberto.acuna', 'nombre': 'ALBERTO EFRAIN ACUÑA VILLAGOMEZ', 'cedula': '', 'celular': ''},
    {'grupo': 'G9-2 XIMENA ZONAS - JEFFREY', 'usuario_web': 'jeffrey.povea', 'nombre': 'JEFFREY RONALDO POVEA MARTILLO', 'cedula': '', 'celular': ''},
]
SUPERVISORES = [(x['grupo'], x['nombre']) for x in SUPERVISORES_DATOS]


def nombre_grupo(t):
    t = ' '.join(str(t or '').split())
    if t.upper().startswith('G9-1'):
        return 'G9-1 - ALBERTO ACUÑA'   # supervisor: Alberto Efraín Acuña Villagómez (antes "XIMENA - ACUÑA")
    return t


def texto(v):
    if v is None:
        return ''
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


class Personal:
    def __init__(self, base, leer_json, guardar_json, f_tickets=None):
        self.f = Path(base) / 'personal.json'
        self.f_tickets = Path(f_tickets) if f_tickets else self.f.with_name('tickets_cnt.json')
        self.leer_json, self.guardar_json = leer_json, guardar_json
        self.lock = threading.Lock()

    def lista(self):
        lc = getattr(self, 'leer_cache', None)
        l = [dict(p) for p in lc(self.f, [])] if lc else self.leer_json(self.f, [])
        if any(p.get('rol') == 'supervisor' and es_cpe(p) for p in l):      # pasar los del CPE a su propio rol (una vez)
            for p in l:
                if p.get('rol') == 'supervisor' and es_cpe(p):
                    p['rol'] = 'cpe'
            self.guardar(l)
        try:                                   # 🔀 recintos reubicados: operador y asistente se van con su recinto (solo la vista)
            import reubicaciones
            return reubicaciones.aplicar_personas(l)
        except Exception:
            return l

    def guardar(self, lista):
        with self.lock:
            self.guardar_json(self.f, lista)
        self.__dict__.pop('_ft', None)                 # ⚡ lo recién guardado se ve al instante
        self.__dict__.pop('_pid_idx', None)

    def _firma_rapida(self):
        """Fecha+tamaño de personal.json (y versión de las reubicaciones), mirada como mucho 1 vez por segundo (en Windows mirarla miles de veces pesa)."""
        import time as _t
        ft = self.__dict__.get('_ft')
        if ft and _t.monotonic() - ft[0] < 1.0:
            return ft[1]
        try:
            st = self.f.stat()
            firma = (st.st_mtime_ns, st.st_size)
        except Exception:
            firma = None
        try:
            import reubicaciones
            firma = (firma, reubicaciones.version())
        except Exception:
            pass
        self.__dict__['_ft'] = (_t.monotonic(), firma)
        return firma

    def por_telefono(self, tel):
        t = norm_tel(tel)
        return [p for p in self.lista() if t and not p.get('inactivo') and norm_tel(p.get('celular')) == t] if len(t) >= 8 else []

    MAX_GENERALES = 3     # supervisores sin grupo (pueden ver y reportar todo)

    def generales(self, lista=None):
        return [p for p in (self.lista() if lista is None else lista) if p.get('rol') == 'supervisor' and not p.get('grupo') and not p.get('inactivo')]

    def validar_supervisor(self, campos, pid, lista):
        """Máximo 3 supervisores generales activos y 1 supervisor activo por grupo."""
        if campos.get('rol') != 'supervisor' or campos.get('inactivo'):
            return None
        otros = [p for p in lista if p.get('id') != pid and p.get('rol') == 'supervisor' and not p.get('inactivo')]
        if not campos.get('grupo'):
            g = [p for p in otros if not p.get('grupo')]
            if len(g) >= self.MAX_GENERALES:
                return (f"Ya hay {self.MAX_GENERALES} supervisores generales (sin grupo) activos: " + ', '.join(p.get('nombre', '') for p in g)
                        + ". Desactiva uno antes de agregar otro.")
            return None
        for gr in str(campos['grupo']).split(' / '):
            ya = [p for p in otros if gr and gr in str(p.get('grupo', '')).split(' / ')]
            if ya:
                return f"El grupo {gr} ya tiene supervisor activo: {ya[0].get('nombre', '')}. Desactívalo o cámbialo primero (solo puede haber uno por grupo)."
        return None

    def activar(self, pid, activo):
        lista = self.lista()
        p = next((x for x in lista if x.get('id') == pid), None)
        if not p:
            return 'No encontrado'
        if activo:
            err = self.validar_supervisor({**p, 'inactivo': False}, pid, lista)
            if err:
                return err
            p.pop('inactivo', None)
        else:
            p['inactivo'] = True
        p['editado'] = time.strftime('%Y-%m-%d %H:%M:%S')
        self.guardar(lista)
        return None

    def por_cedula(self, ced):
        c = norm_ced(ced)
        return [p for p in self.lista() if c and norm_ced(p.get('cedula')) == c] if len(c) == 10 else []

    # ------------------------------------------------------------------ 👥 EQUIPOS (operador i + asistente i = 1 conexión)
    def _eq_indice(self):
        """Índice de equipos por recinto, guardado según la fecha del personal.json (no se recalcula en cada consulta).
        El i-ésimo operador (id ascendente, activos) va con el i-ésimo asistente. Si sobran de un lado, cada uno forma su propio equipo."""
        firma = self._firma_rapida()
        c = self.__dict__.get('_eq_c')
        if c and c[0] == firma and firma is not None:
            return c[1]
        por, nom = {}, {}
        for p in self.lista():
            if p.get('rol') in ('operador', 'asistente') and p.get('codigo') and not p.get('inactivo'):
                por.setdefault(str(p['codigo']), {'operador': [], 'asistente': []})[p['rol']].append(p.get('id'))
                nom[p.get('id')] = p.get('nombre', '')
        k, de, pares = {}, {}, {}
        for cod, d in por.items():
            ops, asi = sorted(d['operador'], key=lambda x: (x is None, x)), sorted(d['asistente'], key=lambda x: (x is None, x))
            n = max(1, len(ops), len(asi))
            k[cod] = n
            pares[cod] = [(ops[i] if i < len(ops) else None, asi[i] if i < len(asi) else None) for i in range(n)]
            for i, (o, a) in enumerate(pares[cod], 1):
                for x in (o, a):
                    if x is not None:
                        de[x] = (cod, i)
        v = {'k': k, 'de': de, 'pares': pares, 'nom': nom}
        self.__dict__['_eq_c'] = (firma, v)
        return v

    def equipos_de(self, codigo):
        """Cantidad de equipos (conexiones) del recinto: 1 en casi todos."""
        return self._eq_indice()['k'].get(str(codigo), 1)

    def equipo_de(self, persona, codigo=None):
        """(codigo, n) con n = 1..K. `persona` = dict del personal o su id. Sin datos: (codigo, 1)."""
        pid = persona.get('id') if isinstance(persona, dict) else persona
        r = self._eq_indice()['de'].get(pid)
        if r and (codigo is None or r[0] == str(codigo)):
            return r
        cod = codigo if codigo is not None else (persona.get('codigo') if isinstance(persona, dict) else '')
        return (str(cod or ''), 1)

    def equipo_de_ids(self, ids, codigo):
        """n del equipo (1..K) de quien tenga alguno de esos ids de personal en ese recinto; 1 si no se sabe."""
        de = self._eq_indice()['de']
        for i in ids or []:
            r = de.get(i)
            if r and r[0] == str(codigo):
                return r[1]
        return 1

    def nombre_de(self, pid):
        return self._eq_indice()['nom'].get(pid, '')

    def equipo_pares(self, codigo):
        """[(id_operador|None, id_asistente|None), ...] uno por equipo."""
        return list(self._eq_indice()['pares'].get(str(codigo), [(None, None)]))

    def por_ids(self, ids):
        """⚡ Con un índice por id (se rehace solo si cambió el personal): antes se copiaba la lista entera (≈1000 personas) en cada consulta."""
        s = set(ids or [])
        if not s:
            return []
        firma = self._firma_rapida()
        ix = self.__dict__.get('_pid_idx')
        if not ix or ix[0] != firma or firma is None:
            l_ = self.lista()
            ix = (firma, {p.get('id'): p for p in l_}, l_)
            self.__dict__['_pid_idx'] = ix
        orden = {id(p): i for i, p in enumerate(ix[2])} if len(s) > 1 else {}
        hall = [ix[1][i] for i in s if i in ix[1]]
        hall.sort(key=lambda p: orden.get(id(p), 0))
        return [dict(p) for p in hall]

    def actualizar_telefono_cedula(self, ced, tel):
        lista = self.lista()
        c = norm_ced(ced)
        n = 0
        for p in lista:
            if norm_ced(p.get('cedula')) == c:
                p['celular'] = '0' + norm_tel(tel)
                p['editado'] = p['cel_mano'] = time.strftime('%Y-%m-%d %H:%M:%S')
                n += 1
        if n:
            self.guardar(lista)
        return n

    def guardar_ubic_casa(self, ced, tel, lat, lon, acc=None, cuando=None):
        """🏠 MODO CASA: guarda dónde está la persona cuando hace las pruebas desde su casa (dónde vive). Se queda la más precisa del día."""
        try:
            lat, lon = round(float(lat), 6), round(float(lon), 6)
        except Exception:
            return 0
        c, t = norm_ced(ced or ''), norm_tel(tel or '')
        lista = self.lista()
        n = 0
        for p in lista:
            if (c and len(c) == 10 and norm_ced(p.get('cedula')) == c) or (t and norm_tel(p.get('celular')) == t):
                prev_acc = p.get('casa_acc')
                hoy = time.strftime('%Y-%m-%d')
                if str(p.get('casa_fecha', ''))[:10] == hoy and prev_acc is not None and acc is not None and float(acc) > float(prev_acc):
                    continue                                    # ya hay una más precisa de hoy
                p['casa_lat'], p['casa_lon'] = lat, lon
                p['casa_acc'] = round(float(acc), 1) if acc not in (None, '') else None
                p['casa_fecha'] = cuando or time.strftime('%Y-%m-%d %H:%M:%S')
                n += 1
        if n:
            self.guardar(lista)
        return n

    def guardar_persona(self, d):
        lista = self.lista()
        pid = d.get('id')
        campos = {k: texto(d.get(k)) for k in ('rol', 'cedula', 'nombre', 'celular', 'correo', 'codigo', 'recinto', 'grupo')}
        campos['cargo'] = texto(d.get('cargo'))[:120]
        campos['direccion'] = texto(d.get('direccion'))[:200]          # 🏠 dónde vive (domicilio)
        campos['trato'] = texto(d.get('trato'))[:12]
        if campos['rol'] == 'autoridad':
            campos.update(grupo='', codigo='', recinto='')
        pt = ''.join(ch for ch in texto(d.get('punto')) if ch.isdigit())
        campos['punto'] = pt[:2]            # N° de punto (pareja operador/asistente); vacío = según el orden
        rd = ''.join(ch for ch in texto(d.get('radio_m')) if ch.isdigit())
        campos['radio_m'] = str(max(20, min(20000, int(rd)))) if rd else ''   # distancia GPS propia de esta persona (vacío = la general)
        if campos['rol'] == 'supervisor_general':      # supervisor general / admin: sin grupo ni escuela
            campos.update(rol='supervisor', grupo='', codigo='', recinto='')
        if campos['rol'] not in ROLES:
            campos['rol'] = 'responsable'
        campos['cedula'] = norm_ced(campos['cedula']) or campos['cedula']
        actual = next((p for p in lista if pid and p.get('id') == pid), {})
        for k in ('cargo', 'trato', 'direccion'):
            if k not in d:
                campos[k] = actual.get(k, '')
        err = self.validar_supervisor({**campos, 'inactivo': actual.get('inactivo')}, pid, lista)
        if err:
            return err
        if pid:
            for p in lista:
                if p.get('id') == pid:
                    if norm_tel(campos.get('celular')) != norm_tel(p.get('celular')):
                        p['cel_mano'] = time.strftime('%Y-%m-%d %H:%M:%S')     # 📱 celular corregido a mano: el Excel viejo no lo vuelve a pisar
                    p.update(campos)
                    p['editado'] = time.strftime('%Y-%m-%d %H:%M:%S')
                    break
        else:
            campos['id'] = (max([p.get('id', 0) for p in lista]) + 1) if lista else 1
            campos['origen'] = 'manual'
            campos['editado'] = time.strftime('%Y-%m-%d %H:%M:%S')
            lista.append(campos)
        self.guardar(lista)
        return None

    def borrar(self, pid):
        self.guardar([p for p in self.lista() if p.get('id') != pid])

    # ---------------------------------------------------------- importar Excel
    def importar_excel(self, datos, quitar=True):
        """Lee el Distributivo: cada hoja = grupo; columnas OPERADORES / ASISTENTES."""
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(datos), read_only=True, data_only=True)
        nuevos = []
        for ws in wb.worksheets:
            filas = list(ws.iter_rows(values_only=True))
            cab = None
            for i, r in enumerate(filas[:10]):
                vals = [texto(x).upper() for x in r]
                if any(v.startswith('COD REC') or v == 'CODIGO' or v.startswith('CÓDIGO') for v in vals):
                    cab = i
                    break
            if cab is None:
                continue
            h = [texto(x).upper() for x in filas[cab]]
            arriba = [texto(x).upper() for x in filas[cab - 1]] if cab > 0 else []
            ic = next(j for j, v in enumerate(h) if v.startswith('COD REC') or v in ('CODIGO', 'CÓDIGO'))
            ir = next((j for j, v in enumerate(h) if v.startswith('NOMBRE RECINTO')), None)
            bloques = []
            for j, v in enumerate(arriba):
                if v.startswith('OPERADOR'):
                    bloques.append(('operador', j))
                elif v.startswith('ASISTENTE'):
                    bloques.append(('asistente', j))
                elif v.startswith('RESPONSABLE'):
                    bloques.append(('responsable', j))
                elif v.startswith('CONTACTO'):          # rector / conserje (plantilla del sistema)
                    bloques.append(('contacto', j))
            for n_b, (rol, j) in enumerate(bloques):
                # dentro del bloque: CEDULA, APELLIDOS Y NOMBRES, CELULAR, CORREO
                fin = bloques[n_b + 1][1] if n_b + 1 < len(bloques) else min(j + 4, len(h))
                col = {}
                for k in range(j, fin):
                    v = h[k]
                    if v.startswith('CED') and 'ced' not in col:
                        col['ced'] = k
                    elif ('NOMBRE' in v or 'APELLIDO' in v) and 'nom' not in col:
                        col['nom'] = k
                    elif ('CELULAR' in v or 'TELEF' in v) and 'cel' not in col:
                        col['cel'] = k
                    elif 'CORREO' in v and 'mail' not in col:
                        col['mail'] = k
                    elif v.startswith('CARGO') and 'cargo' not in col:
                        col['cargo'] = k
                for r in filas[cab + 1:]:
                    g = lambda k: texto(r[k]) if k is not None and k < len(r) else ''
                    cod = g(ic)
                    nom = g(col.get('nom'))
                    if not cod.isdigit() or not nom:
                        continue
                    nuevos.append({'rol': rol, 'cedula': norm_ced(g(col.get('ced'))), 'nombre': nom, 'celular': g(col.get('cel')),
                                   'correo': g(col.get('mail')), 'codigo': cod, 'recinto': g(ir), 'grupo': nombre_grupo(ws.title), 'origen': 'excel',
                                   **({'cargo': g(col.get('cargo'))} if rol == 'contacto' else {})})
        sup_cel = self._importar_hoja_supervisores(wb)
        extra = self._importar_base_usuarios(wb)
        if sup_cel:
            extra = {**(extra or {}), 'supervisores_actualizados': sup_cel}
        tk = self._importar_tickets(wb)
        if tk:
            extra = {**(extra or {}), **tk}
        if not nuevos:
            if extra:
                return extra
            raise ValueError('No se encontraron operadores/asistentes (columnas COD REC, OPERADORES, ASISTENTES) ni la hoja TODOS EN BASE.')
        lista = self.lista()
        for p in lista:  # normalizar nombres de grupo viejos
            if p.get('grupo'):
                p['grupo'] = nombre_grupo(p['grupo'])
        clave = lambda p: (p['rol'], p.get('codigo'), norm_ced(p.get('cedula')) or p.get('nombre', '').upper())
        actuales = {clave(p): p for p in lista}
        por_ced = {}
        for p in lista:
            if p.get('rol') in ('operador', 'asistente', 'responsable') and len(norm_ced(p.get('cedula'))) == 10:
                por_ced.setdefault(norm_ced(p['cedula']), []).append(p)
        agregados = actualizados = cel_cambiados = movidos = 0
        cel_detalle = []
        sig = (max([p.get('id', 0) for p in lista]) + 1) if lista else 1
        for n in nuevos:
            p = actuales.get(clave(n))
            if p is None and n['rol'] in ('operador', 'asistente', 'responsable') and len(por_ced.get(n['cedula']) or []) == 1:
                p = por_ced[n['cedula']][0]                 # misma persona que cambió de escuela o de función: se actualiza (no se duplica)
                movidos += 1
            if p:
                # 📱 CELULAR: manda el Excel cuando el Excel trae un número NUEVO (distinto al que traía antes).
                #    Si el Excel trae el mismo de siempre y alguien lo corrigió a mano, se respeta la corrección.
                xc = n.get('celular', '')
                antes_x = p.get('cel_excel')
                if antes_x is not None:
                    poner = bool(norm_tel(xc)) and norm_tel(xc) != norm_tel(antes_x)
                else:
                    poner = bool(norm_tel(xc)) and not p.get('cel_mano')
                if poner and norm_tel(xc) != norm_tel(p.get('celular')):
                    cel_cambiados += 1
                    cel_detalle.append(f"{p.get('nombre', '')}: ***{norm_tel(p.get('celular'))[-3:] or '—'} → ***{norm_tel(xc)[-3:]}")
                p.update({k: v for k, v in n.items() if v and k != 'celular'})
                if poner:
                    p['celular'] = xc
                if norm_tel(xc):
                    p['cel_excel'] = xc
                actualizados += 1
            else:
                n['id'] = sig
                n['cel_excel'] = n.get('celular', '')
                sig += 1
                lista.append(n)
                actuales[clave(n)] = n
                agregados += 1
        # Quien ya no está en el distributivo nuevo (reemplazos) sale de la lista,
        # salvo lo agregado o corregido a mano.
        claves_nuevas = {clave(n) for n in nuevos}
        grupos_nuevos = {n['grupo'] for n in nuevos}
        quitados = [] if not quitar else [p for p in lista if p.get('origen') == 'excel' and p.get('grupo') in grupos_nuevos
                    and clave(p) not in claves_nuevas and not p.get('editado')]
        ids_q = {p['id'] for p in quitados}
        lista = [p for p in lista if p.get('id') not in ids_q]
        # supervisores de cada grupo con sus datos completos
        sup_agregados = self.sembrar_supervisores(lista, guardar=False)
        if sup_cel:
            self._importar_hoja_supervisores(wb, lista)       # lo que se escribió en la hoja SUPERVISORES manda
        self.guardar(lista)
        self._aplicar_base(lista)
        res = {'agregados': agregados, 'actualizados': actualizados, 'quitados': len(quitados),
               'celulares_cambiados': cel_cambiados, 'celulares_detalle': cel_detalle[:60], 'cambiaron_escuela_o_rol': movidos,
               'quitados_nombres': [f"{p.get('nombre')} ({p.get('codigo')})" for p in quitados][:30],
               'supervisores_agregados': sup_agregados, 'total': len(self.lista())}
        if extra:
            res.update(extra)
        return res

    AUTORIDADES = [{'rol': 'autoridad', 'trato': 'Dra.', 'nombre': 'ROSA PIEDAD TAPIA ANDINO', 'celular': '',
                    'cargo': 'Directora de la Delegación Provincial Electoral del Guayas'}]

    def sembrar_autoridades(self):
        """Agrega a la Directora de la Delegación UNA sola vez. Después el admin la cambia en Configuración → Autoridad
        (nombre, trato, cargo, celular) y el sistema ya no la vuelve a poner."""
        lista = self.lista()
        marca = Path(self.f).with_name('autoridad_sembrada.txt')
        if marca.exists() or any(p.get('rol') == 'autoridad' and p.get('origen') != 'sistema' for p in lista):
            return 0
        if any(p.get('rol') == 'autoridad' for p in lista):
            marca.write_text(time.strftime('%Y-%m-%d %H:%M:%S'), encoding='utf-8')
            return 0
        n = 0
        for a in self.AUTORIDADES:
            if not any(norm_tel(p.get('celular')) == norm_tel(a['celular']) for p in lista):
                lista.append({**a, 'cedula': '', 'correo': '', 'codigo': '', 'recinto': '', 'grupo': '', 'punto': '', 'radio_m': '',
                              'id': (max([p.get('id', 0) for p in lista]) + 1) if lista else 1, 'origen': 'sistema', 'editado': time.strftime('%Y-%m-%d %H:%M:%S')})
                n += 1
        if n:
            self.guardar(lista)
        marca.write_text(time.strftime('%Y-%m-%d %H:%M:%S'), encoding='utf-8')
        return n

    def _importar_hoja_supervisores(self, wb, lista=None):
        """Hoja SUPERVISORES de la plantilla: GRUPO · CEDULA · APELLIDOS Y NOMBRES · CELULAR · CORREO. Actualiza celular/correo del supervisor del grupo."""
        ws = next((w for w in wb.worksheets if w.title.strip().upper() == 'SUPERVISORES'), None)
        if ws is None:
            return 0
        filas = list(ws.iter_rows(values_only=True))
        cab = next((i for i, r in enumerate(filas[:6]) if any(texto(x).upper() == 'GRUPO' for x in r)), None)
        if cab is None:
            return 0
        h = [texto(x).upper() for x in filas[cab]]
        ix = lambda pref: next((j for j, v in enumerate(h) if v.startswith(pref)), None)
        ig, ice, ino, icl, ico = ix('GRUPO'), ix('CED'), ix('APELLIDOS'), ix('CELULAR'), ix('CORREO')
        guardar_ = lista is None
        lista = self.lista() if lista is None else lista
        n = 0
        for r in filas[cab + 1:]:
            g = lambda k: texto(r[k]) if k is not None and k < len(r) else ''
            gr_, cel = nombre_grupo(g(ig)), g(icl)
            if not gr_ or len(norm_tel(cel)) != 9:
                continue
            p = next((p for p in lista if p.get('rol') == 'supervisor' and gr_ in str(p.get('grupo', '')).split(' / ')), None)
            if p is None:
                continue
            if norm_tel(p.get('celular')) != norm_tel(cel) or (g(ico) and g(ico) != p.get('correo')):
                p['celular'] = '0' + norm_tel(cel)
                if g(ico):
                    p['correo'] = g(ico)
                p['editado'] = time.strftime('%Y-%m-%d %H:%M:%S')
                n += 1
        if guardar_ and n:
            self.guardar(lista)
        return n

    def sembrar_contactos(self, fichas):
        """Pone a los contactos de cada escuela (rector, conserje, docente…) de la ficha de instalación como personal de la escuela.
        No duplica (mismo celular en la misma escuela) y no pisa cambios hechos a mano."""
        lista = self.lista()
        ya = {(p.get('codigo'), norm_tel(p.get('celular'))) for p in lista}
        sig = (max([p.get('id', 0) for p in lista]) + 1) if lista else 1
        n = 0
        for cod, f in (fichas or {}).items():
            for c in f.get('contactos') or []:
                t = norm_tel(c.get('telefono'))
                if len(t) != 9 or (cod, t) in ya:
                    continue
                ya.add((cod, t))
                lista.append({'id': sig, 'rol': 'contacto', 'cargo': c.get('cargo', ''), 'trato': '', 'nombre': str(c.get('nombre', '')).upper(),
                              'celular': '0' + t, 'cedula': '', 'correo': '', 'codigo': cod, 'recinto': f.get('recinto', ''), 'grupo': f.get('grupo', ''),
                              'punto': '', 'radio_m': '', 'origen': 'ficha_escuela', 'editado': time.strftime('%Y-%m-%d %H:%M:%S')})
                sig += 1
                n += 1
        if n:
            self.guardar(lista)
        return n

    def sembrar_supervisores(self, lista=None, guardar=True):
        """Pone/actualiza a los 14 supervisores de grupo (nombre, cédula, celular, grupo).
        Reemplaza los registros provisionales sin cédula; no pisa un celular corregido a mano."""
        lista = self.lista() if lista is None else lista
        sig = (max([p.get('id', 0) for p in lista]) + 1) if lista else 1
        n = 0
        for x in SUPERVISORES_DATOS:
            p = next((p for p in lista if p.get('rol') == 'supervisor' and norm_ced(p.get('cedula')) == x['cedula']), None)
            if p is None:  # registro provisional del mismo grupo (sin cédula)
                p = next((p for p in lista if p.get('rol') == 'supervisor' and not p.get('cedula') and x['grupo'] in str(p.get('grupo', '')).split(' / ')), None)
            if p is None:
                p = {'id': sig, 'rol': 'supervisor', 'codigo': '', 'recinto': '', 'correo': '', 'origen': 'supervisores'}
                sig += 1
                lista.append(p)
                n += 1
            cel_editado = p.get('editado') and p.get('celular') and p.get('cedula')
            p.update(nombre=x['nombre'], cedula=x['cedula'], grupo=x['grupo'], usuario_web=x['usuario_web'])
            if not cel_editado:
                p['celular'] = x['celular']
        # quitar provisionales que quedaron sin cédula y cuyo grupo ya tiene supervisor
        con = {x['grupo'] for x in SUPERVISORES_DATOS}
        lista[:] = [p for p in lista if not (p.get('rol') == 'supervisor' and not p.get('cedula') and p.get('origen') == 'supervisores'
                                             and all(g in con for g in str(p.get('grupo', '')).split(' / ')))]
        for p in lista:
            if p.get('grupo'):
                p['grupo'] = ' / '.join(nombre_grupo(g) for g in str(p['grupo']).split(' / '))
        if guardar:
            self.guardar(lista)
        return n

    # ---------------------------------------------------------- base de usuarios CNE
    def _importar_base_usuarios(self, wb):
        """Hoja 'TODOS EN BASE' del consolidado de Usuarios CNE: usuario y rol CNE por cédula."""
        hoja = next((ws for ws in wb.worksheets if ws.title.strip().upper() in ('TODOS EN BASE', 'BASE', 'BASE USUARIOS')), None)
        if hoja is None:
            return None
        filas = list(hoja.iter_rows(values_only=True))
        h = [texto(x).upper() for x in filas[0]]
        def col(*nombres):
            return next((h.index(n) for n in nombres if n in h), None)
        ic, iu, ir, ip, icel = col('CÉDULA', 'CEDULA'), col('USUARIO'), col('NOMBRE ROL'), col('PUESTO'), col('CELULAR')
        base = {}
        for r in filas[1:]:
            ced = norm_ced(r[ic]) if ic is not None and ic < len(r) else ''
            if len(ced) == 10:
                base[ced] = {'usuario_cne': texto(r[iu]) if iu is not None else '', 'rol_cne': texto(r[ir]) if ir is not None else '',
                             'puesto_cne': texto(r[ip]) if ip is not None else '', 'cel_base': texto(r[icel]) if icel is not None else ''}
        f = self.f.with_name('usuarios_cne.json')
        self.guardar_json(f, base)
        lista = self.lista()
        # usuarios con rol SUPERVISOR (ej. SUPERVISOR DIGITACIÓN ACTAS del CPE): pasan a la lista como supervisores
        inom, imail, icpe, igr = col('NOMBRE'), col('MAIL', 'CORREO'), col('CDA/CPE'), col('GRUPO')
        por_ced = {norm_ced(p.get('cedula')): p for p in lista if p.get('rol') in ('supervisor', 'cpe') and p.get('cedula')}
        sig = (max([p.get('id', 0) for p in lista]) + 1) if lista else 1
        sup_n = 0
        for r in filas[1:]:
            g = lambda j: texto(r[j]) if j is not None and j < len(r) else ''
            if 'SUPERVISOR' not in g(ir).upper():
                continue
            ced = norm_ced(g(ic))
            if len(ced) != 10:
                continue
            datos = {'rol': 'supervisor', 'cedula': ced, 'nombre': g(inom), 'correo': g(imail), 'codigo': '', 'recinto': '',
                     'grupo': ' - '.join(x for x in (g(icpe), g(ip)) if x) or g(igr), 'origen': 'base_supervisores'}
            if es_cpe(datos):
                datos['rol'] = 'cpe'
            p = por_ced.get(ced)
            if p:
                cel_editado = p.get('editado') and p.get('celular')
                p.update({k: v for k, v in datos.items() if v})
                if not cel_editado and g(icel):
                    p['celular'] = g(icel)
            else:
                datos.update(id=sig, celular=g(icel))
                sig += 1
                lista.append(datos)
                por_ced[ced] = datos
                sup_n += 1
        n = self._aplicar_base(lista, base)
        self.guardar(lista)
        return {'usuarios_cne': len(base), 'con_usuario': n, 'supervisores_cne': sup_n}

    def _importar_tickets(self, wb):
        """Hoja 'TICKETS CNT' (o similar): número de ticket por código de recinto."""
        hoja = next((ws for ws in wb.worksheets if 'TICKET' in ws.title.upper()), None)
        if hoja is None:
            return None
        filas = list(hoja.iter_rows(values_only=True))
        h = [texto(x).upper() for x in filas[0]]
        def col(*nombres):
            for n in nombres:
                for j, v in enumerate(h):
                    if v.startswith(n):
                        return j
            return None
        it, ic, iint, iobs, isol = col('NÚMERO DE TICKET', 'NUMERO DE TICKET', 'TICKET'), col('CÓDIGO', 'CODIGO'), col('INTERPRETA'), col('OBSERVACI'), col('SOLUCI')
        ultimos = [j for j, v in enumerate(h) if v.startswith('CNT ')]
        tickets = {}
        for r in filas[1:]:
            g = lambda j: texto(r[j]) if j is not None and j < len(r) else ''
            cod, num = g(ic), g(it)
            if not cod.isdigit() or not num:
                continue
            estados = [g(j) for j in ultimos if g(j) and g(j).lower() != 'no aparece']
            tickets.setdefault(cod, []).append({'ticket': num, 'estado_cnt': estados[-1] if estados else '', 'observacion': g(iobs)[:200],
                                                'solucion': g(isol)[:120], 'interpretacion': g(iint)[:220],
                                                'reportes': ' · '.join(f"{h[j].title()}: {g(j)}" for j in ultimos if g(j))})
        self.guardar_json(self.f_tickets, {'fecha': time.strftime('%Y-%m-%d %H:%M:%S'), 'tickets': tickets})
        return {'tickets_cnt': sum(len(v) for v in tickets.values())}

    def _aplicar_base(self, lista, base=None):
        base = base if base is not None else self.leer_json(self.f.with_name('usuarios_cne.json'), {})
        n = 0
        for p in lista:
            b = base.get(norm_ced(p.get('cedula')))
            if b:
                p['usuario_cne'] = b['usuario_cne']; p['rol_cne'] = b['rol_cne']
                if not p.get('celular') and b.get('cel_base'):
                    p['celular'] = b['cel_base']
                n += 1
        if base:
            self.guardar(lista)
        return n
