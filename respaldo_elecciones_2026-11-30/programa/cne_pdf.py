"""📄 Lee el «Reporte Seguimiento General CPE/CDA» del CNE (PDF de DevExpress) SIN librerías externas: zlib + los mapas ToUnicode del PDF."""
import re, zlib


def _objetos(b):
    return {int(n): cuerpo for n, cuerpo in re.findall(rb'(\d+) 0 obj(.*?)endobj', b, re.S)}


def _stream(cuerpo):
    m = re.search(rb'stream\r?\n(.*?)\r?\nendstream', cuerpo, re.S)
    if not m:
        return b''
    d = m.group(1)
    return zlib.decompress(d) if b'/FlateDecode' in cuerpo[:m.start()] else d


def _cmap(texto):
    mp = {}
    for bloque in re.findall(rb'beginbfchar(.*?)endbfchar', texto, re.S):
        for a, u in re.findall(rb'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>', bloque):
            mp[int(a, 16)] = bytes.fromhex(u.decode()).decode('utf-16-be', 'ignore')
    for bloque in re.findall(rb'beginbfrange(.*?)endbfrange', texto, re.S):
        for a, z, resto in re.findall(rb'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(\[[^\]]*\]|<[0-9A-Fa-f]+>)', bloque):
            a, z = int(a, 16), int(z, 16)
            if resto.startswith(b'['):
                for i, u in enumerate(re.findall(rb'<([0-9A-Fa-f]+)>', resto)):
                    mp[a + i] = bytes.fromhex(u.decode()).decode('utf-16-be', 'ignore')
            else:
                u0 = int(resto[1:-1], 16)
                for i in range(z - a + 1):
                    mp[a + i] = chr(u0 + i)
    return mp


def _ref(cuerpo, clave):
    m = re.search(rb'/' + clave + rb'\s+(\d+) 0 R', cuerpo)
    return int(m.group(1)) if m else None


def textos(b):
    """[(pagina, x, y, texto)]"""
    ob = _objetos(b)
    cmaps = {}
    out = []
    pags = [n for n, c in sorted(ob.items()) if re.search(rb'/Type\s*/Page\b', c)]
    for ip, n in enumerate(pags):
        c = ob[n]
        res = c
        r_ = _ref(c, rb'Resources')
        if r_:
            res = ob.get(r_, b'')
        fuentes = {}
        mf = re.search(rb'/Font\s*<<(.*?)>>', res, re.S)
        if not mf:
            rf = _ref(res, rb'Font')
            mf = re.search(rb'<<(.*?)>>', ob.get(rf, b''), re.S) if rf else None
        if mf:
            for nom, num in re.findall(rb'/(\w+)\s+(\d+) 0 R', mf.group(1)):
                num = int(num)
                if num not in cmaps:
                    tu = _ref(ob.get(num, b''), rb'ToUnicode')
                    cmaps[num] = _cmap(_stream(ob[tu])) if tu in ob else {}
                fuentes[nom] = cmaps[num]
        conts = []
        mc = re.search(rb'/Contents\s*\[([^\]]*)\]', c)
        if mc:
            conts = [int(x) for x in re.findall(rb'(\d+) 0 R', mc.group(1))]
        else:
            r_ = _ref(c, rb'Contents')
            conts = [r_] if r_ else []
        data = b''.join(_stream(ob[x]) for x in conts if x in ob)
        fnt = {}
        x = y = 0.0
        for m in re.finditer(rb'/(\w+)\s+[\d.]+\s+Tf|(-?[\d.]+)\s+(-?[\d.]+)\s+Td|<([0-9A-Fa-f]*)>\s*Tj|\[([^\]]*)\]\s*TJ|BT', data, re.S):
            if m.group(1):
                fnt = fuentes.get(m.group(1), {})
            elif m.group(2):
                x, y = x + float(m.group(2)), y + float(m.group(3))      # Td es RELATIVO al inicio de la línea anterior (BT lo pone en 0,0)
            elif m.group(4) is not None or m.group(5) is not None:
                hx = m.group(4) if m.group(4) is not None else b''.join(re.findall(rb'<([0-9A-Fa-f]*)>', m.group(5)))
                h = hx.decode()
                t = ''.join(fnt.get(int(h[i:i + 4], 16), '') for i in range(0, len(h) - 3, 4))
                if t.strip():
                    out.append((ip, x, y, t))
            elif m.group(0) == b'BT':
                x = y = 0.0
    return out


def filas(b):
    """Personas del reporte: [{cod, recinto, usuario, nombre, fecha, probo, estado}]."""
    tx = textos(b)
    cols = None
    rec = None
    res = []
    paginas = {}
    for p, x, y, t in tx:
        paginas.setdefault(p, []).append((x, y, t.strip()))
    for p in sorted(paginas):
        its = sorted(paginas[p], key=lambda k: (-k[1], k[0]))
        hdr = [it for it in its if it[2].startswith('Log Usuario')]
        if hdr:
            fila_h = [it for it in its if abs(it[1] - hdr[0][1]) < 4]
            cols = sorted(it[0] for it in fila_h)
        if not cols:
            continue
        def col(xx):
            k = 0
            for j, c in enumerate(cols):
                if xx >= c - 4:
                    k = j
            return k
        eventos = []                       # encabezados CDA y anclas (usuario) en orden de arriba a abajo
        for it in its:
            m = re.match(r'(CDA|CPE)\s+(.+?)\s+(\d+)$', it[2])
            if m:
                eventos.append(('rec', it[1], {'recinto': m.group(2).strip(), 'cod': m.group(3)}))
            elif col(it[0]) == 0 and re.match(r'09\w{3,}$', it[2]):
                eventos.append(('fila', it[1], it))
        anclas = [e for e in eventos if e[0] == 'fila']
        if not anclas:
            for e in eventos:
                if e[0] == 'rec':
                    rec = e[2]
            continue
        grupos_ = {id(a[2]): [] for a in anclas}
        for it in its:
            if it[0] < cols[0] - 4 or re.match(r'(CDA|CPE)\s', it[2]) or it[2].startswith(('Log Usuario', 'Nombre', 'Fecha Test', 'Probó', 'Estado Actual')):
                continue
            if any(it is a[2] for a in anclas):
                continue
            arriba = [a for a in anclas if a[1] >= it[1] - 2]          # la fila es la del usuario que está a la misma altura o ARRIBA (la 2.ª línea del nombre va debajo)
            if not arriba:
                continue
            a = min(arriba, key=lambda a: a[1] - it[1])
            if a[1] - it[1] <= 14:
                grupos_[id(a[2])].append(it)
        for e in eventos:
            if e[0] == 'rec':
                rec = e[2]
                continue
            if not rec:
                continue
            a = e[2]
            campos = ['', '', '', '', '']
            for it in sorted(grupos_[id(a)], key=lambda k: (-k[1], k[0])):
                k = col(it[0])
                if k == 0:
                    campos[0] += it[2]
                else:
                    campos[k] = (campos[k] + ' ' + it[2]).strip()
            probo = campos[3].upper()
            if not probo.startswith(('SI', 'SÍ', 'NO')):
                continue
            res.append({'cod': rec['cod'], 'recinto': rec['recinto'], 'usuario': a[2] + campos[0], 'nombre': campos[1], 'fecha': campos[2],
                        'probo': 'NO' if probo.startswith('NO') else 'SI', 'estado': campos[4]})
    return res
