"""Conexión con la Mesa de Servicios / Soporte Electoral (OTRS 3/5, interfaz de agente «agente.pl»).

Hace lo mismo que una persona en el navegador, con el usuario y la clave que el administrador escribe en Configuración:
  - iniciar sesión (formulario Action=Login)
  - crear un ticket telefónico (Action=AgentTicketPhone · Subaction=StoreNew), eligiendo Tipo, Cliente, Cola, Servicio, SLA,
    Propietario, Asunto y Texto POR NOMBRE (los números internos se leen del propio formulario)
  - consultar el estado de un ticket con la búsqueda exportada a CSV (Estado, Cerrado, Cola, Propietario…)
  - leer la nota «Solución» de un ticket (cómo lo cerraron)

Solo usa la biblioteca estándar de Python. Respeta el proxy de Windows.
"""
import csv
import html
import io
import json
import re
import time
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar


class ErrorOTRS(Exception):
    pass


def _norm(t):
    t = str(t or '').lower()
    for a, b in zip('áéíóúüñ', 'aeiouun'):
        t = t.replace(a, b)
    return re.sub(r'\s+', ' ', t).strip()


def _opciones(html_txt, nombre):
    """<select name=nombre> → [(valor, texto)]"""
    m = re.search(r'<select[^>]*name="%s"[^>]*>(.*?)</select>' % re.escape(nombre), html_txt, re.S | re.I)
    if not m:
        return []
    return [(html.unescape(v), html.unescape(re.sub(r'<[^>]+>', '', t)).strip())
            for v, t in re.findall(r'<option[^>]*value="([^"]*)"[^>]*>(.*?)</option>', m.group(1), re.S | re.I)]


def _oculto(html_txt, nombre):
    m = re.search(r'name="%s"[^>]*value="([^"]*)"' % re.escape(nombre), html_txt) or \
        re.search(r'value="([^"]*)"[^>]*name="%s"' % re.escape(nombre), html_txt)
    return html.unescape(m.group(1)) if m else ''


def _elegir(opciones, buscado, nombre_campo):
    """Elige la opción cuyo texto coincide con lo configurado (exacto, o que lo contenga)."""
    b = _norm(buscado)
    ops = [(v, t) for v, t in opciones if v not in ('', '-', '||-')]
    for v, t in ops:
        if _norm(t) == b:
            return v
    for v, t in ops:
        if b and b in _norm(t):
            return v
    raise ErrorOTRS(f'No encontré «{buscado}» en {nombre_campo}. Opciones: ' + ' | '.join(t for _, t in ops[:15]))


import socket as _socket
_gai_original = _socket.getaddrinfo


def _ipv4_primero(*a, **k):
    """Algunas redes anuncian IPv6 pero no lo dejan pasar: el navegador se da cuenta solo, Python se queda esperando.
    Se prueba primero por IPv4 (lo mismo que hace el navegador)."""
    r = _gai_original(*a, **k)
    return sorted(r, key=lambda x: x[0] != _socket.AF_INET)


_socket.getaddrinfo = _ipv4_primero


class ClienteOTRS:
    def __init__(self, url, usuario, clave, timeout=40, log=None):
        url = str(url or '').strip()
        if not url.startswith('http'):
            url = 'https://' + url
        u = urllib.parse.urlparse(url)
        ruta = u.path if u.path.endswith('.pl') else (u.path.rstrip('/') or '/otrs') + '/agente.pl'
        self.base = f'{u.scheme}://{u.netloc}{ruta}'
        self.usuario, self.clave, self.timeout = usuario, clave, timeout
        self.log = log or (lambda *_: None)
        self.jar = CookieJar()
        cab = [('User-Agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) MonitoreoCNE/2027'), ('Accept-Language', 'es-EC,es;q=0.9')]
        # dos caminos: con el proxy de Windows y directo (OTRS es interno del CNE: a veces el proxy no lo deja pasar)
        self.ops = []
        for ph in (urllib.request.ProxyHandler(), urllib.request.ProxyHandler({})):
            o = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), ph)
            o.addheaders = cab
            self.ops.append(o)
        self.op = self.ops[0]
        self.sesion = False
        self.paso = ''
        self.espera = None        # tiempo de espera especial para la siguiente petición (búsquedas: OTRS puede tardar)

    # ------------------------------------------------------------------ HTTP
    def _pedir(self, params=None, datos=None, crudo=False):
        url = self.base + ('?' + ';'.join(f'{k}={urllib.parse.quote(str(v), safe="*")}' for k, v in params.items()) if params else '')
        body = urllib.parse.urlencode(datos).encode('utf-8') if datos is not None else None
        req = urllib.request.Request(url, data=body)
        if body is not None:
            req.add_header('Content-Type', 'application/x-www-form-urlencoded; charset=utf-8')
        host = urllib.parse.urlparse(self.base).netloc
        r, errores = None, []
        espera, self.espera = self.espera, None
        caminos = [self.op] if (espera and self.sesion) else [self.op] + [x for x in self.ops if x is not self.op]
        for o in caminos:
            try:
                r = o.open(urllib.request.Request(url, data=body, headers=dict(req.header_items())), timeout=espera or min(self.timeout, 25))
                if o is not self.op:
                    self.log(f"OTRS: se conecta {'DIRECTO (sin proxy)' if o is self.ops[1] else 'por el proxy de Windows'}")
                    self.op = o
                break
            except urllib.error.HTTPError as e:
                raise ErrorOTRS(f'La página respondió {e.code}' + (f' ({self.paso})' if self.paso else ''))
            except Exception as e:
                errores.append(('directo' if o is self.ops[1] else 'con proxy') + f': {e}')
        if r is None:
            txt = ' · '.join(errores)
            if self.sesion:      # ya entró: el servidor SÍ se alcanza, lo que tarda es esta consulta
                raise ErrorOTRS(f"OTRS tardó demasiado en responder ({self.paso or 'consulta'}): {txt}. La sesión SÍ se inició: la red está bien, "
                                "el servidor de OTRS está lento en esta consulta. Se reintenta solo en el próximo ciclo.")
            pista = (' La PC no llega al servidor de OTRS: ¿está conectada a la red del CNE / VPN? Desde el navegador de esta PC sí abre'
                     ' la página de OTRS? Si el navegador abre y el programa no, pedir a Sistemas que permitan a esta PC salir a ' + host + '.')
            raise ErrorOTRS(f"No se pudo conectar con {host}{' (' + self.paso + ')' if self.paso else ''}: {txt}." + pista)
        t = r.read().decode('utf-8', 'replace')
        if 'Request Rejected' in t[:400]:
            raise ErrorOTRS('El filtro de seguridad de la red rechazó la petición (Request Rejected). Pedir a Sistemas que permita esta PC.')
        return (r.geturl(), t) if crudo else t

    def _es_login(self, t):
        return 'name="Password"' in t and 'Action" value="Login"' in t.replace("'", '"')

    def entrar(self):
        if not self.usuario or not self.clave:
            raise ErrorOTRS('Falta el usuario o la clave de OTRS (Configuración → Tickets OTRS)')
        self.paso = 'abriendo la página de OTRS'
        self._pedir()                                    # cookies iniciales (filtro de seguridad)
        self.paso = 'iniciando sesión'
        t = self._pedir(datos={'Action': 'Login', 'RequestedURL': '', 'Lang': 'es', 'TimeOffset': str(time.timezone // 60),
                               'User': self.usuario, 'Password': self.clave})
        self.paso = ''
        if self._es_login(t) or 'Inicio de sesión fallido' in t or 'Login failed' in t:
            raise ErrorOTRS('Inicio de sesión fallido: usuario o clave incorrectos')
        self.sesion = True
        self.log('OTRS: sesión iniciada')
        return True

    def _seguro(self, params=None, datos=None, crudo=False):
        if not self.sesion:
            self.entrar()
        r = self._pedir(params, datos, crudo)
        t = r[1] if crudo else r
        if self._es_login(t):                            # la sesión venció: entrar otra vez
            self.sesion = False
            self.entrar()
            r = self._pedir(params, datos, crudo)
        return r

    # ------------------------------------------------------------------ LEER
    def buscar(self, **filtros):
        """Búsqueda exportada a CSV → lista de dicts (Número de Ticket, Estado, Cerrado, Cola, Asunto, …)."""
        p = {'Action': 'AgentTicketSearch', 'Subaction': 'Search', 'ResultForm': 'CSV', **filtros}
        if not self.sesion:
            self.entrar()
        self.espera = 120                                # la búsqueda en OTRS puede tardar bastante más que abrir una página
        t = self._seguro(p).lstrip('﻿')
        if t.lstrip().startswith('<'):
            raise ErrorOTRS('La búsqueda no devolvió una tabla (¿permisos?)')
        primera = t.split('\n', 1)[0]
        sep = ';' if primera.count(';') >= primera.count(',') else ','
        return list(csv.DictReader(io.StringIO(t), delimiter=sep))

    def buscar_periodo(self, desde, hasta, **extra):
        """Todos los tickets CREADOS entre dos fechas (datetime.date), para el barrido. Devuelve filas normalizadas."""
        f = self.buscar(TimeSearchType='TimeSlot',
                        TicketCreateTimeStartDay=desde.day, TicketCreateTimeStartMonth=desde.month, TicketCreateTimeStartYear=desde.year,
                        TicketCreateTimeStopDay=hasta.day, TicketCreateTimeStopMonth=hasta.month, TicketCreateTimeStopYear=hasta.year, **extra)
        out = []
        for x in f:
            est = x.get('Estado') or x.get('State') or ''
            num = str(x.get('Número de Ticket') or x.get('Ticket#') or x.get('TicketNumber') or '').strip()
            if num:
                out.append({'numero': num, 'estado': est, 'asunto': str(x.get('Asunto') or x.get('Title') or '').strip(),
                            'creado': str(x.get('Creado') or x.get('Created') or '')[:19],
                            'cerrado': str(x.get('Cerrado') or x.get('Closed') or x.get('Fecha de cierre') or '')[:19],
                            'cola': x.get('Cola') or x.get('Queue') or '',
                            'esta_cerrado': _norm(est).startswith(('cerrado', 'closed', 'resuelto', 'fusionado', 'merged'))})
        return out

    def estado_zoom(self, numero):
        """Rápido: abre el ticket por su número (como al hacer clic en él) y lee «Estado». None si no se pudo leer."""
        t = self._seguro({'Action': 'AgentTicketZoom', 'TicketNumber': str(numero).strip()})
        if 'Derechos insuficientes' in t or 'No tiene permiso' in t or 'No such ticket' in t or 'No existe' in t:
            return None
        txt = re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', t)))
        m = re.search(r'\b(?:Estado|State)\s*:\s*([A-Za-zÁÉÍÓÚáéíóúñÑ][\wÁÉÍÓÚáéíóúñÑ ()-]{1,40}?)\s+(?:Bloqueo|Lock|Prioridad|Priority|Cola|Queue)\b', txt)
        if not m:
            return None
        est = m.group(1).strip()
        return {'numero': str(numero), 'estado': est, 'cerrado': '', 'cola': '', 'propietario': '', 'asunto': '',
                'esta_cerrado': _norm(est).startswith(('cerrado', 'closed', 'resuelto', 'fusionado', 'merged')), 'fila': {}, 'via': 'ticket'}

    def historial_de(self, codigo, dias=365):
        """TODOS los tickets (abiertos y cerrados) cuyo asunto empieza con el código del enlace, del último año.
        Sirve para no duplicar y para saber qué reparaciones se hicieron antes."""
        f = self.buscar(Title=f'{codigo} *', TimeSearchType='TimePoint', TicketCreateTimePointStart='Last',
                        TicketCreateTimePoint=str(dias), TicketCreateTimePointFormat='day')
        out = []
        for x in f:
            asunto = str(x.get('Asunto') or x.get('Title') or '').strip()
            est = x.get('Estado') or x.get('State') or ''
            num = str(x.get('Número de Ticket') or x.get('Ticket#') or x.get('TicketNumber') or '').strip()
            if num and re.match(r'%s\b' % re.escape(str(codigo)), asunto):
                out.append({'numero': num, 'estado': est, 'asunto': asunto,
                            'creado': str(x.get('Creado') or x.get('Created') or '')[:19],
                            'cerrado': str(x.get('Cerrado') or x.get('Closed') or x.get('Fecha de cierre') or '')[:19],
                            'esta_cerrado': _norm(est).startswith(('cerrado', 'closed', 'resuelto', 'fusionado', 'merged'))})
        return out

    def abiertos_de(self, codigo, dias=60):
        """Tickets ABIERTOS en OTRS cuyo asunto empieza con el código del enlace (creados por el programa o a mano). Evita duplicados."""
        return [x for x in self.historial_de(codigo, dias) if not x['esta_cerrado']]

    def estado(self, numero):
        """Estado de un ticket por su número. None si no aparece (no existe o no hay permiso)."""
        try:
            z = self.estado_zoom(numero)
            if z:
                return z
        except ErrorOTRS:
            pass
        f = self.buscar(TicketNumber=str(numero).strip())
        f = [x for x in f if str(x.get('Número de Ticket') or x.get('Ticket#') or x.get('TicketNumber') or '').strip() == str(numero).strip()] or f
        if not f:
            return None
        x = f[0]
        est = x.get('Estado') or x.get('State') or ''
        return {'numero': str(numero), 'estado': est, 'cerrado': x.get('Cerrado') or x.get('Closed') or '',
                'cola': x.get('Cola') or x.get('Queue') or '', 'propietario': x.get('Propietario') or x.get('Owner') or '',
                'asunto': x.get('Asunto') or x.get('Title') or '', 'esta_cerrado': _norm(est).startswith(('cerrado', 'closed', 'resuelto')),
                'fila': x}

    def ticket_id(self, numero):
        url, t = self._seguro({'Action': 'AgentTicketZoom', 'TicketNumber': str(numero)}, crudo=True)
        m = re.search(r'TicketID[=:]\s*[\'"]?(\d+)', url) or re.search(r'TicketID=(\d+)', t)
        return m.group(1) if m else ''

    def solucion(self, ticket_id):
        """Texto de la última nota «Solución» (o del último artículo) del ticket."""
        t = self._seguro({'Action': 'AgentTicketZoom', 'TicketID': ticket_id, 'ZoomExpand': 1})
        if 'Derechos insuficientes' in t or 'No tiene permiso' in t:
            return ''
        bloques = re.findall(r'(Soluci[oó]n.{0,3000}?)(?:</div>\s*</div>|<h2)', t, re.S | re.I)
        tx = re.sub(r'<[^>]+>', ' ', bloques[-1] if bloques else '')
        return re.sub(r'\s+', ' ', html.unescape(tx)).strip()[:500]

    # ------------------------------------------------------------------ CREAR
    def cliente(self, cliente, token=''):
        """El «Usuario cliente» se elige por su LOGIN (ej. cdaguayas), no por el correo: se busca como lo hace el autocompletar."""
        cliente = str(cliente or '').strip()
        termino = cliente.split('@')[0] or cliente
        try:
            t = self._seguro({'Action': 'AgentCustomerSearch', 'Term': termino, 'MaxResults': 20, **({'ChallengeToken': token} if token else {})})
            l = json.loads(t) if t.strip().startswith('[') else []
        except (ValueError, ErrorOTRS):
            l = []
        for x in l:
            k, v = str(x.get('CustomerKey', '')), str(x.get('CustomerValue', ''))
            if _norm(k) == _norm(cliente) or _norm(cliente) in _norm(v) or _norm(k) == _norm(termino):
                return k, v
        if l:
            return str(l[0].get('CustomerKey', '')), str(l[0].get('CustomerValue', ''))
        return termino, cliente

    def crear(self, tipo, cliente, cola, servicio, sla, asunto, texto, propietario='', prioridad='3', estado='Abierto'):
        """Crea un ticket telefónico. Devuelve {'ticket_id', 'numero'}."""
        f = self._seguro({'Action': 'AgentTicketPhone'})
        if 'NewPhoneTicket' not in f and 'StoreNew' not in f:
            raise ErrorOTRS('No se pudo abrir el formulario de ticket telefónico (¿permisos?)')
        token, form_id = _oculto(f, 'ChallengeToken'), _oculto(f, 'FormID')
        type_id = _elegir(_opciones(f, 'TypeID'), tipo, 'Tipo')
        dest = _elegir(_opciones(f, 'Dest'), cola, 'Cola')
        estado_id = _elegir(_opciones(f, 'NextStateID'), estado, 'Estado') if _opciones(f, 'NextStateID') else ''
        prio = next((v for v, t in _opciones(f, 'PriorityID') if t.startswith(str(prioridad))), '3')
        clave_cli, texto_cli = self.cliente(cliente, token)
        base = {'Action': 'AgentTicketPhone', 'ChallengeToken': token, 'FormID': form_id, 'TypeID': type_id, 'Dest': dest,
                'CustomerUser': clave_cli, 'SelectedCustomerUser': clave_cli, 'CustomerTicketText_1': texto_cli, 'CustomerKey_1': clave_cli,
                'CustomerSelected': '1', 'CustomerTicketCounterFromCustomer': '1', 'PriorityID': prio}
        j = json.loads(self._seguro(datos={**base, 'Subaction': 'AJAXUpdate', 'ElementChanged': 'CustomerUser'}) or '{}')
        lista = lambda k: [(str(x[0]), html.unescape(str(x[1])).replace('\xa0', ' ').strip()) for x in (j.get(k) or []) if isinstance(x, (list, tuple)) and len(x) >= 2]
        service_id = _elegir(lista('ServiceID'), servicio, 'Servicio') if servicio else ''
        j2 = json.loads(self._seguro(datos={**base, 'ServiceID': service_id, 'Subaction': 'AJAXUpdate', 'ElementChanged': 'ServiceID'}) or '{}')
        lista2 = lambda k: [(str(x[0]), html.unescape(str(x[1])).replace('\xa0', ' ').strip()) for x in (j2.get(k) or []) if isinstance(x, (list, tuple)) and len(x) >= 2]
        sla_id = _elegir(lista2('SLAID'), sla, 'SLA') if sla else ''
        dueños = lista('NewUserID') or _opciones(f, 'NewUserID')
        owner = _elegir(dueños, propietario, 'Propietario') if propietario and dueños else ''
        cuerpo = html.escape(texto).replace('\n', '<br/>\n')
        url, t = self._seguro(datos={**base, 'Subaction': 'StoreNew', 'ServiceID': service_id, 'SLAID': sla_id, 'NewUserID': owner,
                                     'Subject': asunto[:250], 'Body': cuerpo, 'NextStateID': estado_id, 'TimeUnits': ''}, crudo=True)
        m = re.search(r'Subaction=Created;TicketID=(\d+)', url) or re.search(r'Subaction=Created;TicketID=(\d+)', t)
        if not m:
            err = re.search(r'class="(?:Error|MessageBox Error)[^"]*"[^>]*>(.*?)</', t, re.S)
            raise ErrorOTRS('OTRS no confirmó la creación' + (': ' + re.sub(r'<[^>]+>', ' ', err.group(1)).strip()[:200] if err else ''))
        tid = m.group(1)
        z = self._seguro({'Action': 'AgentTicketZoom', 'TicketID': tid})
        n = re.search(r'Ticket#\s*(\d{6,})', z) or re.search(r'TicketNumber[^0-9]{0,20}(\d{6,})', z)
        return {'ticket_id': tid, 'numero': n.group(1) if n else tid}

    def nota(self, numero, asunto, texto):
        """🔁 INSISTENCIA: agrega una nota al ticket que YA existe (no crea otro). Visible para el cliente si OTRS lo permite."""
        tid = self.ticket_id(numero)
        if not tid:
            raise ErrorOTRS(f'No se encontró el ticket N.º {numero} en OTRS')
        f = self._seguro({'Action': 'AgentTicketNote', 'TicketID': tid})
        if 'Derechos insuficientes' in f or 'No tiene permiso' in f or 'ChallengeToken' not in f:
            raise ErrorOTRS('OTRS no deja agregar notas a ese ticket con este usuario (¿permisos?)')
        ocultos = dict(re.findall(r'<input[^>]*type="hidden"[^>]*name="([^"]+)"[^>]*value="([^"]*)"', f))
        ocultos.update(dict((n, v) for v, n in re.findall(r'<input[^>]*type="hidden"[^>]*value="([^"]*)"[^>]*name="([^"]+)"', f)))
        datos = {**ocultos, 'Action': 'AgentTicketNote', 'Subaction': 'Store', 'TicketID': tid,
                 'ChallengeToken': _oculto(f, 'ChallengeToken'), 'FormID': _oculto(f, 'FormID') or ocultos.get('FormID', ''),
                 'Subject': asunto[:250], 'Body': html.escape(texto).replace('\n', '<br/>\n'), 'TimeUnits': ''}
        if 'IsVisibleForCustomer' in f:
            datos['IsVisibleForCustomer'] = '1'
        tipos = _opciones(f, 'ArticleTypeID')
        if tipos:
            datos['ArticleTypeID'] = next((v for v, t in tipos if 'external' in t.lower() or 'extern' in t.lower()), tipos[0][0])
        url, t = self._seguro(datos=datos, crudo=True)
        err = re.search(r'class="(?:Error|MessageBox Error)[^"]*"[^>]*>(.*?)</', t, re.S)
        if err:
            raise ErrorOTRS('OTRS no guardó la nota: ' + re.sub(r'<[^>]+>', ' ', err.group(1)).strip()[:200])
        z = self._seguro({'Action': 'AgentTicketZoom', 'TicketID': tid, 'ZoomExpand': 1})
        if asunto[:40] not in html.unescape(z):
            raise ErrorOTRS('OTRS no confirmó la nota (no aparece en el ticket): revisarlo a mano')
        return {'ticket_id': tid, 'numero': str(numero)}

    def probar(self):
        t0 = time.time()
        self.entrar()
        self.paso = 'abriendo el formulario de ticket nuevo'
        f = self._seguro({'Action': 'AgentTicketPhone'})
        if 'NewPhoneTicket' not in f and 'StoreNew' not in f:
            raise ErrorOTRS('Entró, pero no abre el formulario de ticket telefónico: ¿el usuario tiene permiso para crear tickets?')
        t1 = time.time()
        self.paso = 'buscando tickets (consulta de prueba)'
        try:
            self.buscar(TimeSearchType='TimePoint', TicketCreateTimePointStart='Last', TicketCreateTimePoint='1', TicketCreateTimePointFormat='day',
                        StateType='Open', Title='zzzz-prueba-monitoreo *')
            busqueda = f'OK ({round(time.time() - t1, 1)} s)'
        except ErrorOTRS as e:
            busqueda = 'LENTA: ' + str(e)[:160]
        self.paso = ''
        return {'colas': [t for v, t in _opciones(f, 'Dest') if v not in ('', '||-')], 'tipos': [t for _, t in _opciones(f, 'TypeID')],
                'usuario': self.usuario, 'busqueda': busqueda, 'segundos': round(time.time() - t0, 1),
                'camino': 'directo (sin proxy)' if self.op is self.ops[1] else 'normal'}
