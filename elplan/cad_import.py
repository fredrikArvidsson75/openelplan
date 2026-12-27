"""cad_import - läser DWG och DXF till linjer och text för elplan.

DWG görs om till DXF av LibreDWG (separat program, GPL, körs som egen process: dwg2dxf).
DXF läses av tolken här, som bara använder standardbiblioteket (PyMuPDF för förhandsbilden).

Stöd: LINE, LWPOLYLINE, POLYLINE/VERTEX (med bulge), ARC, CIRCLE, ELLIPSE, SPLINE (förenklad till
punkterna), TEXT, MTEXT, ATTRIB, INSERT (nästlade block, skala, rotation, spegling, rader/kolumner)
och DIMENSION via sitt block. Hoppas över och redovisas: HATCH, SOLID, IMAGE m.fl. (se HOPPAS_SILENT
för det som inte redovisas). Pappersrum (67=1), frusna och avstängda lager och Defpoints döljs som
förval.

Koordinater lämnas som i filen (omräknade till mm), origo flyttas inte, så att elplans DXF hamnar
exakt över originalet.
"""
import math
import os
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path

MAX_PUNKTER = 3_000_000
MAX_DJUP = 8
STEG = math.radians(10)         # grader per segment i bågar och cirklar
HOPPAS_SILENT = {"VIEWPORT", "ATTDEF", "SEQEND", "POINT", "ENDBLK", "BLOCK", "ENDSEC", "SECTION", "EOF",
                 "LAYER", "LTYPE", "STYLE", "VPORT", "VIEW", "UCS", "APPID", "DIMSTYLE", "BLOCK_RECORD", "TABLE",
                 "ENDTAB"}
ENHETER_TILL_MM = {1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0, 14: 100.0}     # $INSUNITS
PSEUDO_SKALOR = (100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000)
FLIP = (-1.0, 0.0, 0.0, 1.0, 0.0, 0.0)          # OCS med extrusion (0,0,-1): x speglas
IDENT = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


# ----------------------------------------------------------------- DWG -> DXF
def hitta_libredwg():
    """Sökväg till dwg2dxf: miljövariabeln ELPLAN_LIBREDWG (mapp eller exe), annars nyaste mappen i
    ~/verktyg/libredwg/, annars PATH."""
    namn = "dwg2dxf.exe" if os.name == "nt" else "dwg2dxf"
    kand = []
    env = os.environ.get("ELPLAN_LIBREDWG")
    if env:
        p = Path(env)
        kand.append(p if p.is_file() else p / namn)
    rot = Path.home() / "verktyg" / "libredwg"
    if rot.is_dir():
        kand += [d / namn for d in sorted((d for d in rot.iterdir() if d.is_dir()), reverse=True)]
    for p in kand:
        if p.is_file():
            return p
    w = shutil.which("dwg2dxf")
    return Path(w) if w else None


def dwg_till_dxf(dwg, dxf, tidsgrans=90):
    exe = hitta_libredwg()
    if not exe:
        raise ValueError("DWG-läsaren LibreDWG hittas inte. Lägg den i ~/verktyg/libredwg/<version>/ eller ange "
                         "mappen i miljövariabeln ELPLAN_LIBREDWG. Alternativt: spara DWG-filen som DXF i ritprogrammet "
                         "och ladda den.")
    dwg, dxf = Path(dwg), Path(dxf)
    try:
        subprocess.run([str(exe), "-y", "-o", str(dxf), str(dwg)], capture_output=True, timeout=tidsgrans,
                       cwd=str(dwg.parent), check=False)
    except subprocess.TimeoutExpired:
        raise ValueError(f"DWG-läsaren tog över {tidsgrans} s på sig. Spara filen som DXF i ritprogrammet och ladda den.")
    if not dxf.exists() or dxf.stat().st_size < 1000:
        raise ValueError("DWG-filen gick inte att läsa (kan vara en version LibreDWG inte klarar). Spara den som DXF "
                         "i ritprogrammet och ladda den.")


def filtyp(data):
    """'dwg', 'dxf' eller None, ur filens första byte."""
    if data[:6] in (b"AC1009", b"AC1012", b"AC1014", b"AC1015", b"AC1018", b"AC1021", b"AC1024", b"AC1027",
                    b"AC1032") or (data[:4] == b"AC10" and b"\n" not in data[:8]):
        return "dwg"
    if data[:22] == b"AutoCAD Binary DXF\r\n\x1a\x00" or data[:18] == b"AutoCAD Binary DX":
        return "dxf"
    if re.match(rb"(\s*999\r?\n[^\r\n]*\r?\n)*\s*0\s*\r?\n\s*SECTION", data[:600].lstrip(b"\xef\xbb\xbf")):
        return "dxf"
    return None


# ----------------------------------------------------------------- DXF -> poster
def _las_poster(sok):
    raw = Path(sok).read_bytes()
    if raw[:18] == b"AutoCAD Binary DX":
        raise ValueError("Binär DXF stöds inte. Spara som ASCII-DXF i ritprogrammet.")
    m = re.search(rb"\$ACADVER\r?\n\s*1\r?\n(AC\d+)", raw[:50000])
    ver = m.group(1).decode() if m else "AC1009"
    text = raw.decode("utf-8" if ver >= "AC1021" else "cp1252", errors="replace")
    rader = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    poster, cur = [], None
    for i in range(0, len(rader) - 1, 2):
        try:
            k = int(rader[i])
        except ValueError:
            try:
                k = int(rader[i].strip())
            except ValueError:
                break
        v = rader[i + 1].strip()
        if k == 0:
            cur = (v, [])
            poster.append(cur)
        elif cur is not None:
            cur[1].append((k, v))
    return ver, poster


def _d(par):
    """Första förekomsten per gruppkod."""
    d = {}
    for k, v in par:
        d.setdefault(k, v)
    return d


def _f(d, k, standard=0.0):
    try:
        return float(d[k])
    except (KeyError, ValueError):
        return standard


def _mul(M, N):
    return (M[0] * N[0] + M[2] * N[1], M[1] * N[0] + M[3] * N[1],
            M[0] * N[2] + M[2] * N[3], M[1] * N[2] + M[3] * N[3],
            M[0] * N[4] + M[2] * N[5] + M[4], M[1] * N[4] + M[3] * N[5] + M[5])


def _tp(M, x, y):
    return (M[0] * x + M[2] * y + M[4], M[1] * x + M[3] * y + M[5])


def _insmat(ix, iy, bx, by, rot, sx, sy):
    c, s = math.cos(math.radians(rot)), math.sin(math.radians(rot))
    a, b, cc, dd = c * sx, s * sx, -s * sy, c * sy
    return (a, b, cc, dd, ix - (a * bx + cc * by), iy - (b * bx + dd * by))


def _rensa_text(t):
    t = re.sub(r"\\U\+([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), t)
    t = t.replace("%%c", "Ø").replace("%%C", "Ø").replace("%%d", "°").replace("%%D", "°").replace("%%p", "±") \
         .replace("%%P", "±")
    t = t.replace("\\P", " ").replace("\\X", " ").replace("\\~", " ")
    t = re.sub(r"\\S([^;]*);", lambda m: re.sub(r"[\^#]", "/", m.group(1)), t)
    t = re.sub(r"\\[LlOoKk]", "", t)
    t = re.sub(r"\\[A-Za-z][^;\\{}]*;", "", t)
    t = t.replace("\\\\", "\\").replace("\\{", "{").replace("\\}", "}")
    t = t.replace("{", "").replace("}", "")
    return re.sub(r"\s+", " ", t).strip()


def _bage(p1, p2, b):
    """Mellanpunkter (utan ändpunkterna) för en bulge-båge."""
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    d = math.hypot(dx, dy)
    if d < 1e-9 or abs(b) < 1e-9:
        return []
    th = 4 * math.atan(b)
    a = d / 2 * (1 - b * b) / (2 * b)
    cx, cy = (p1[0] + p2[0]) / 2 - dy / d * a, (p1[1] + p2[1]) / 2 + dx / d * a
    r = math.hypot(p1[0] - cx, p1[1] - cy)
    a1 = math.atan2(p1[1] - cy, p1[0] - cx)
    n = max(2, math.ceil(abs(th) / STEG))
    return [(cx + r * math.cos(a1 + th * i / n), cy + r * math.sin(a1 + th * i / n)) for i in range(1, n)]


def _verts_med_bage(v, sluten):
    """v: [(x, y, bulge)] -> punktlista, med bågar utsamplade."""
    ut = []
    n = len(v)
    for i, (x, y, b) in enumerate(v):
        ut.append((x, y))
        if b and (i < n - 1 or sluten):
            nxt = v[(i + 1) % n]
            ut += _bage((x, y), (nxt[0], nxt[1]), b)
    return ut


class _Ut:
    def __init__(self):
        self.pl, self.tx, self.hopp, self.antal = [], [], Counter(), 0

    def lagg_pl(self, lager, pts, sluten):
        if len(pts) >= 2:
            self.antal += len(pts)
            if self.antal > MAX_PUNKTER:
                raise ValueError("Ritningen är för stor för att läsas in. Spara ett utdrag som DXF och ladda det.")
            self.pl.append([lager, [[round(x, 3), round(y, 3)] for x, y in pts], bool(sluten)])


def _text_ut(ut, lager, M, par, typ):
    d = _d(par)
    if typ == "MTEXT":
        txt = "".join(v for k, v in par if k == 3) + d.get(1, "")
    else:
        txt = d.get(1, "")
    txt = _rensa_text(txt)
    if not txt:
        return
    h = _f(d, 40)
    if h <= 0:
        return
    x, y = _f(d, 10), _f(d, 20)
    if typ == "MTEXT":
        if 11 in d:
            rot = math.degrees(math.atan2(_f(d, 21), _f(d, 11)))
        else:
            rot = _f(d, 50)
        att = int(_f(d, 71, 1))
        horis = (att - 1) % 3                    # 0 vänster, 1 mitt, 2 höger
        vert = (att - 1) // 3                    # 0 överkant, 1 mitt, 2 underkant
        bredd = 0.7 * h * len(txt)
        dx = -bredd * horis / 2.0
        dy = -h * (1 - vert * 0.5) if vert < 2 else 0.0
    else:
        rot = _f(d, 50)
        h72, h73 = int(_f(d, 72)), int(_f(d, 73))
        if (h72 or h73) and 11 in d:
            x, y = _f(d, 11), _f(d, 21)
        dx = -0.7 * h * len(txt) * (0.5 if h72 in (1, 4) else 1.0 if h72 in (2,) else 0.0)
        dy = 0.0
    c, s = math.cos(math.radians(rot)), math.sin(math.radians(rot))
    X, Y = _tp(M, x + dx * c - dy * s, y + dx * s + dy * c)
    skala = math.hypot(M[2], M[3]) or 1.0
    vinkel = rot + math.degrees(math.atan2(M[1], M[0]))
    ut.tx.append([lager, round(X, 3), round(Y, 3), round(h * skala, 3), round(vinkel % 360, 1), txt])


def _extr(d):
    return _f(d, 230, 1.0) < 0


def _samla(poster, ut, blocks, M, arvt, djup, i0=0, i1=None):
    """Läser entiteter ur en postlista till ut. blocks: namn -> (bp, poster)."""
    i1 = len(poster) if i1 is None else i1
    i = i0
    while i < i1:
        typ, par = poster[i]
        i += 1
        d = _d(par)
        if d.get(67) == "1":
            continue
        lg = d.get(8, "0")
        lager = arvt if (lg == "0" and arvt) else lg
        Me = _mul(M, FLIP) if _extr(d) and typ in ("LWPOLYLINE", "CIRCLE", "ARC", "INSERT", "TEXT", "MTEXT",
                                                    "POLYLINE", "ATTRIB") else M
        if typ == "LINE":
            ut.lagg_pl(lager, [_tp(M, _f(d, 10), _f(d, 20)), _tp(M, _f(d, 11), _f(d, 21))], False)
        elif typ == "LWPOLYLINE":
            v, flaggor = [], int(_f(d, 70))
            for k, val in par:
                try:
                    if k == 10:
                        v.append([float(val), 0.0, 0.0])
                    elif k == 20 and v:
                        v[-1][1] = float(val)
                    elif k == 42 and v:
                        v[-1][2] = float(val)
                except ValueError:
                    pass
            sl = bool(flaggor & 1)
            ut.lagg_pl(lager, [_tp(Me, x, y) for x, y in _verts_med_bage(v, sl)], sl)
        elif typ == "POLYLINE":
            fl = int(_f(d, 70))
            v = []
            while i < i1 and poster[i][0] != "SEQEND":
                if poster[i][0] == "VERTEX":
                    vd = _d(poster[i][1])
                    if not (int(_f(vd, 70)) & 16):
                        v.append([_f(vd, 10), _f(vd, 20), _f(vd, 42)])
                i += 1
            i += 1                                  # SEQEND
            if fl & (16 | 64):
                ut.hopp["POLYLINE (nät)"] += 1
                continue
            sl = bool(fl & 1)
            ut.lagg_pl(lager, [_tp(Me, x, y) for x, y in _verts_med_bage(v, sl)], sl)
        elif typ == "CIRCLE":
            cx, cy, r = _f(d, 10), _f(d, 20), _f(d, 40)
            n = max(12, math.ceil(2 * math.pi / STEG))
            ut.lagg_pl(lager, [_tp(Me, cx + r * math.cos(2 * math.pi * k / n), cy + r * math.sin(2 * math.pi * k / n))
                               for k in range(n)], True)
        elif typ == "ARC":
            cx, cy, r = _f(d, 10), _f(d, 20), _f(d, 40)
            a1, a2 = _f(d, 50), _f(d, 51)
            sv = (a2 - a1) % 360 or 360
            n = max(2, math.ceil(math.radians(sv) / STEG))
            ut.lagg_pl(lager, [_tp(Me, cx + r * math.cos(math.radians(a1 + sv * k / n)),
                                   cy + r * math.sin(math.radians(a1 + sv * k / n))) for k in range(n + 1)], False)
        elif typ == "ELLIPSE":
            cx, cy = _f(d, 10), _f(d, 20)
            mx, my = _f(d, 11), _f(d, 21)
            q = _f(d, 40, 1.0)
            t0, t1 = _f(d, 41, 0.0), _f(d, 42, 2 * math.pi)
            sv = (t1 - t0) % (2 * math.pi) or 2 * math.pi
            n = max(8, math.ceil(sv / STEG))
            pts = [_tp(M, cx + math.cos(t0 + sv * k / n) * mx - math.sin(t0 + sv * k / n) * my * q,
                       cy + math.cos(t0 + sv * k / n) * my + math.sin(t0 + sv * k / n) * mx * q) for k in range(n + 1)]
            ut.lagg_pl(lager, pts, False)
        elif typ == "SPLINE":
            fit = [(float(v), 0.0) for k, v in par if k == 11]
            if fit:                                  # passpunkter: x i kod 11, y i kod 21
                ys = [float(v) for k, v in par if k == 21]
                fit = [(x, ys[j] if j < len(ys) else 0.0) for j, (x, _) in enumerate(fit)]
                pts = fit
            else:
                xs = [float(v) for k, v in par if k == 10]
                ys = [float(v) for k, v in par if k == 20]
                pts = list(zip(xs, ys))
            ut.lagg_pl(lager, [_tp(M, x, y) for x, y in pts], bool(int(_f(d, 70)) & 1))
            ut.hopp["SPLINE (förenklad)"] += 1
        elif typ in ("TEXT", "MTEXT"):
            _text_ut(ut, lager, Me, par, typ)
        elif typ == "ATTRIB":
            if not (int(_f(d, 70)) & 1):
                _text_ut(ut, lager, Me, par, "TEXT")
        elif typ == "INSERT":
            namn = d.get(2, "")
            attr_slut = i
            if int(_f(d, 66)) == 1:                  # ATTRIB-poster följer, till SEQEND
                while attr_slut < i1 and poster[attr_slut][0] != "SEQEND":
                    attr_slut += 1
                _samla(poster, ut, blocks, M, lager, djup, i, attr_slut)     # ATTRIB ligger i världskoordinater
                i = attr_slut + 1
            blk = blocks.get(namn)
            if blk is None or djup >= MAX_DJUP or namn.upper().startswith(("*MODEL_SPACE", "*PAPER_SPACE")):
                continue
            bp, bposter = blk
            kol, rad = max(1, int(_f(d, 70, 1))), max(1, int(_f(d, 71, 1)))
            dk, dr = _f(d, 44), _f(d, 45)
            rot = _f(d, 50)
            c, s = math.cos(math.radians(rot)), math.sin(math.radians(rot))
            for rr in range(min(rad, 200)):
                for kk in range(min(kol, 200)):
                    ox, oy = kk * dk * c - rr * dr * s, kk * dk * s + rr * dr * c
                    N = _insmat(_f(d, 10) + ox, _f(d, 20) + oy, bp[0], bp[1], rot,
                                _f(d, 41, 1.0), _f(d, 42, _f(d, 41, 1.0)))
                    _samla(bposter, ut, blocks, _mul(Me, N), lager, djup + 1)
        elif typ == "DIMENSION":
            namn = d.get(2, "")
            blk = blocks.get(namn)
            if blk is not None and djup < MAX_DJUP:
                _samla(blk[1], ut, blocks, M, lager, djup + 1)
            else:
                ut.hopp["DIMENSION (utan block)"] += 1
        elif typ not in HOPPAS_SILENT and not typ.startswith("*"):
            ut.hopp[typ] += 1


def tolka(dxf):
    """DXF -> {'ver', 'insunits', 'lager': {namn: {antal, av}}, 'pl': [[lager, pts, sluten]], 'tx': [...],
    'hoppade': {typ: antal}}. Koordinater i filens egen enhet."""
    ver, poster = _las_poster(dxf)
    sek, hdr, lagerdef = None, {}, {}
    blocks, ents = {}, []
    cur_blk = None
    for idx, (typ, par) in enumerate(poster):
        if typ == "SECTION":
            sek = _d(par).get(2)
            if sek == "HEADER":
                namn = None
                for k, v in par:
                    if k == 9:
                        namn = v
                        hdr[namn] = []
                    elif namn:
                        hdr[namn].append((k, v))
            continue
        if typ == "ENDSEC":
            sek = None
            continue
        if sek == "TABLES" and typ == "LAYER":
            d = _d(par)
            lagerdef[d.get(2, "0")] = (int(_f(d, 70)) & 1) or _f(d, 62, 7) < 0
        elif sek == "BLOCKS":
            if typ == "BLOCK":
                d = _d(par)
                cur_blk = d.get(2, "")
                blocks[cur_blk] = [(_f(d, 10), _f(d, 20)), []]
            elif typ == "ENDBLK":
                cur_blk = None
            elif cur_blk is not None:
                blocks[cur_blk][1].append((typ, par))
        elif sek == "ENTITIES":
            ents.append((typ, par))
    blocks = {n: (b[0], b[1]) for n, b in blocks.items()}
    ut = _Ut()
    _samla(ents, ut, blocks, IDENT, None, 0)
    lager = {}
    for l, pts, c in ut.pl:
        lager.setdefault(l, {"antal": 0, "av": False})["antal"] += 1
    for t in ut.tx:
        lager.setdefault(t[0], {"antal": 0, "av": False})["antal"] += 1
    for n, info in lager.items():
        info["av"] = bool(lagerdef.get(n)) or n.lower() == "defpoints"
    ins = None
    if "$INSUNITS" in hdr:
        for k, v in hdr["$INSUNITS"]:
            if k == 70:
                try:
                    ins = int(v)
                except ValueError:
                    pass
    return {"ver": ver, "insunits": ins, "lager": lager, "pl": ut.pl, "tx": ut.tx, "hoppade": dict(ut.hopp)}


# ----------------------------------------------------------------- enhet, fönster, förhandsbild
def _text_slut(t):
    """Uppskattad slutpunkt (filens enhet) för en text [lager, x, y, höjd, rot, text]: versalhöjd x 0,9 per tecken."""
    w = 0.9 * t[3] * min(len(t[5]), 120)
    r = math.radians(t[4])
    return (t[1] + w * math.cos(r), t[2] + w * math.sin(r))


def _punkter(m, ej):
    for l, pts, c in m["pl"]:
        if l not in ej:
            yield from pts
    for t in m["tx"]:
        if t[0] not in ej:
            yield (t[1], t[2])
            yield _text_slut(t)


_VERSALER = str.maketrans("åäöüé", "ÅÄÖÜÉ")
_TECKEN = str.maketrans({"≤": "<=", "≥": ">=", "≠": "<>", "∅": "Ø", "⌀": "Ø", "→": "->", "×": "x", "−": "-"})


def text_ut(t):
    """Text som skrivs till bakgrunden: tecken som typsnittet (cp1252) saknar byts mot nära tecken, och å/ä/ö i en text
    som annars bara har versaler blir versaler (konstruktörens versala CAD-typsnitt visar dem så)."""
    t = t.translate(_TECKEN).strip()
    if re.search(r"[A-Z]{2}", t) and not re.search(r"[a-z]", t):
        t = t.translate(_VERSALER)
    return t[:80].encode("cp1252", "replace").decode("cp1252")


def enhetsfaktor(m, enhet, ej):
    """(faktor till mm, text som säger varifrån enheten kommer)."""
    if enhet in ("mm", "cm", "m"):
        return {"mm": 1.0, "cm": 10.0, "m": 1000.0}[enhet], f"{enhet} (vald för hand)"
    iu = m.get("insunits")
    if iu in ENHETER_TILL_MM:
        namn = {1: "tum", 2: "fot", 4: "mm", 5: "cm", 6: "m", 14: "dm"}[iu]
        return ENHETER_TILL_MM[iu], f"{namn} (enligt filen)"
    xs, ys = [], []
    for x, y in _punkter(m, ej):
        xs.append(x)
        ys.append(y)
    if not xs:
        return 1.0, "mm (gissat)"
    xs.sort()
    ys.sort()
    n = len(xs)
    spann = max(xs[min(n - 1, int(n * .995))] - xs[int(n * .005)], ys[min(n - 1, int(n * .995))] - ys[int(n * .005)])
    return (1000.0, "m (gissat ur storleken, filen anger ingen enhet)") if spann < 400 else \
        (1.0, "mm (gissat ur storleken, filen anger ingen enhet)")


def _storsta_klungan(punkter, max_spann=2_000_000.0, lucka=500_000.0):
    """Punkterna i mm utan det som ligger för sig långt bort. Ingen planritning är 2 km: då finns skräp vid nollpunkten
    (namnrutans texter) medan byggnaden ligger i kartkoordinater, eller tvärtom. Delar vid luckor på minst 500 m och
    behåller klungan med mest linjer (texter avgör bara lika fall);
    en ritning under 2 km lämnas orörd. punkter: (x, y, 1 för en linjepunkt, 0 för en textpunkt)."""
    for axel in (0, 1):
        if not punkter:
            break
        punkter = sorted(punkter, key=lambda p: p[axel])
        if punkter[-1][axel] - punkter[0][axel] <= max_spann:
            continue
        klungor = [[punkter[0]]]
        for p in punkter[1:]:
            if p[axel] - klungor[-1][-1][axel] > lucka:
                klungor.append([])
            klungor[-1].append(p)
        punkter = max(klungor, key=lambda k: (sum(p[2] for p in k), len(k)))
    return punkter


def refererade(dxf):
    """Filer ritningen hänvisar till (xref): block med flagga 4."""
    ut = []
    for typ, par in _las_poster(dxf)[1]:
        d = _d(par)
        if typ == "BLOCK" and int(_f(d, 70)) & 4:
            ut.append(d.get(1) or d.get(2, ""))
    return ut


def fonster(m, ej, faktor):
    """(x0, y0, x1, y1) i mm som förhandsbilden och planytan väljs i. Avvikande enstaka objekt långt bort
    (rubrikfält, förlorade punkter) får inte krympa planen: percentilfönster om det är mycket mindre än
    hela spannet."""
    linjer = [(x * faktor, y * faktor, 1) for l, pts, c in m["pl"] if l not in ej for x, y in pts]
    texter = [(x * faktor, y * faktor, 0) for x, y in _punkter({"pl": [], "tx": m["tx"]}, ej)]
    punkter = _storsta_klungan(linjer + texter)
    xs, ys = [p[0] for p in punkter], [p[1] for p in punkter]
    if not xs:
        if not m["pl"] and not m["tx"]:
            raise ValueError("Filen innehåller inga linjer eller texter som gick att läsa. Spara den som DXF i ritprogrammet och försök igen.")
        raise ValueError("Inga synliga linjer att visa. Slå på fler lager.")
    full = [min(xs), min(ys), max(xs), max(ys)]
    xs.sort()
    ys.sort()
    n = len(xs)
    lo_x, hi_x = xs[int(n * .005)], xs[min(n - 1, int(n * .995))]
    lo_y, hi_y = ys[int(n * .005)], ys[min(n - 1, int(n * .995))]
    bx, by = max(hi_x - lo_x, 1.0), max(hi_y - lo_y, 1.0)
    rob = [lo_x - .15 * bx, lo_y - .15 * by, hi_x + .15 * bx, hi_y + .15 * by]
    if (full[2] - full[0]) > 1.5 * (rob[2] - rob[0]) or (full[3] - full[1]) > 1.5 * (rob[3] - rob[1]):
        f = [max(rob[0], full[0]), max(rob[1], full[1]), min(rob[2], full[2]), min(rob[3], full[3])]
    else:
        f = full
    pad_x, pad_y = max((f[2] - f[0]) * .02, 50), max((f[3] - f[1]) * .02, 50)
    return (f[0] - pad_x, f[1] - pad_y, f[2] + pad_x, f[3] + pad_y)


def pseudosida(fw):
    """(pseudoskala, K pt/mm, w_pt, h_pt): förhandsbilden som en virtuell sida så att dialogens planyteväljare
    fungerar som för en PDF."""
    b, h = fw[2] - fw[0], fw[3] - fw[1]
    for ps in PSEUDO_SKALOR:
        K = 72 / 25.4 / ps
        if max(b, h) * K <= 6000:
            break
    return ps, K, b * K, h * K


def forhandsbild(m, ej, faktor, fw, bredd_px=2400):
    import pymupdf as fitz
    ps, K, w, h = pseudosida(fw)
    x0, y0, x1, y1 = fw
    sida = fitz.open().new_page(width=w, height=h)
    zoom = min(bredd_px / w, 5000 / h)
    sh = sida.new_shape()
    for l, pts, c in m["pl"]:
        if l in ej:
            continue
        P = [fitz.Point((x * faktor - x0) * K, (y1 - y * faktor) * K) for x, y in pts]
        if c:
            P.append(P[0])
        sh.draw_polyline(P)
    sh.finish(color=(0.1, 0.1, 0.1), width=1.6 / zoom, closePath=False)
    sh.commit()
    return sida.get_pixmap(matrix=fitz.Matrix(zoom, zoom)).tobytes("png")


# ----------------------------------------------------------------- bakgrunden
def bygg_bakgrund(m, ej, faktor, box, ritskala, kalla, enhet_text, klipp, max_figurer=80000, max_texter=3000):
    """Bakgrunds-JSON i elplans format (verklig mm, världskoordinater), beskuren till box."""
    x0, y0, x1, y1 = box

    def inne(p):
        return x0 <= p[0] <= x1 and y0 <= p[1] <= y1

    figurer = []
    for l, pts, c in m["pl"]:
        if l in ej:
            continue
        P = [(x * faktor, y * faktor) for x, y in pts]
        if all(inne(p) for p in P):
            hel = P
            if sum(math.dist(a, b) for a, b in zip(hel, hel[1:])) >= 0.5:
                figurer.append({"k": "bak", "f": False, "c": c, "p": [[round(x, 1), round(y, 1)] for x, y in hel]})
        else:
            seq = P + ([P[0]] if c else [])
            bit = []
            for a, b in zip(seq, seq[1:]):
                k = klipp(a, b, box)
                if k is None:
                    if len(bit) > 1:
                        figurer.append({"k": "bak", "f": False, "c": False, "p": [[round(x, 1), round(y, 1)] for x, y in bit]})
                    bit = []
                    continue
                if bit and math.dist(bit[-1], k[0]) < 0.05:
                    bit.append(k[1])
                else:
                    if len(bit) > 1:
                        figurer.append({"k": "bak", "f": False, "c": False, "p": [[round(x, 1), round(y, 1)] for x, y in bit]})
                    bit = [k[0], k[1]]
            if len(bit) > 1:
                figurer.append({"k": "bak", "f": False, "c": False, "p": [[round(x, 1), round(y, 1)] for x, y in bit]})
        if len(figurer) > max_figurer:
            raise ValueError(f"Planytan innehåller över {max_figurer} linjer. Dölj lager (möbler, skraffering, "
                             "terräng) eller markera en mindre yta.")
    texter, bortfiltrerade = [], 0
    for tx in m["tx"]:
        l, x, y, hcap, rot, t = tx
        if l in ej:
            continue
        X, Y = x * faktor, y * faktor
        sx, sy = _text_slut(tx)
        if not (inne((X, Y)) and inne((sx * faktor, sy * faktor))):     # hela texten ska ligga innanför planytan
            continue
        em = hcap * faktor / 0.72                     # em-höjd: elplan skriver ut 0,72 av den som versalhöjd
        if em * 72 / 25.4 / ritskala < 5.0:           # samma regel som PDF-vägen: minst 5 pt på papper
            bortfiltrerade += 1
            continue
        t = text_ut(t)
        texter.append({"t": t, "x": round(X, 1), "y": round(Y, 1), "h": round(em, 1), "r": round(rot)})
        if len(texter) >= max_texter:
            break
    if not figurer:
        raise ValueError("Planytan innehåller inga linjer från de lager som är på. Markera en annan yta eller slå på lager.")
    hopp = dict(m.get("hoppade") or {})
    return {"enhet": "mm", "visa": [round(v, 1) for v in box], "ark_skala": 100, "figurer": figurer, "texter": texter,
            "kontroll": {"kalla": kalla, "enhet": enhet_text, "hoppade": hopp, "smatext_bort": bortfiltrerade},
            "kalla": kalla, "forvantat": {}, "varld": True}
