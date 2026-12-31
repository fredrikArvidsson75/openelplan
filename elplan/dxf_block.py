#!/usr/bin/env python3
"""Symboler som block med attribut i DXF-exporten (R12).

Symbolen ritas som förut med DXF-skrivarens linjer, cirklar och texter. Block.symbol() fångar raderna, räknar tillbaka dem
till symbolens egna koordinater (insättningspunkten i origo, utan vridning) och skriver en INSERT med osynliga attribut.
Lika geometri delar blockdefinition. Grafiken i blocket ligger på lager 0 och får färg och släckning av insättningens lager."""
import math
import re
from contextlib import contextmanager

# Attributen heter som egenskaperna i IFC-filens uppsättning BIP, så att värdena går att jämföra rad för rad
TAGGAR = ("ObjectID", "TypeID", "TypeDescription", "BSABe", "BSABwr", "StoreyName", "SpaceName", "SpaceNumber", "Central",
          "Gruppnamn", "SystemCode", "SystemID", "SystemName", "StatusConstruction", "ArticleNumber", "Manufacturer",
          "IPClass", "BPD")
PUNKTKODER = ((10, 20), (11, 21), (12, 22), (13, 23))


def _f(v):
    v = round(v, 3)
    return f"{v + 0.0:.3f}"


def _entiteter(rader):
    """"""
    ut = []
    for rad in rader:
        kod, varde = rad.split("\r\n", 1)
        if kod == "0":
            ut.append([])
        ut[-1].append((int(kod), varde))
    return ut


def _rader(par):
    return [f"{k}\r\n{v}" for k, v in par]


class Block:
    def __init__(self):
        self.definitioner = {}      # signatur -> namn
        self.rader = []             # BLOCKS-sektionens innehåll
        self._antal = {}

    def _lokal(self, entitet, c, grader):
        """Entiteten i blockets koordinater. Grafik läggs på lager 0."""
        a = math.radians(-grader)
        co, si = math.cos(a), math.sin(a)
        d = dict(entitet)
        ut = {}
        for kx, ky in PUNKTKODER:
            if kx in d and ky in d and not (d[0] == "POLYLINE" and kx == 10):
                x, y = float(d[kx]) - c[0], float(d[ky]) - c[1]
                ut[kx], ut[ky] = _f(x * co - y * si), _f(x * si + y * co)
        if d[0] == "TEXT":
            ut[50] = _f((float(d.get(50, 0)) - grader) % 360.0)
        lager0 = d[0] != "TEXT"      # text behåller sitt lager: SB 11 skiljer text från grafik
        return [(k, "0" if k == 8 and lager0 else ut.get(k, v)) for k, v in entitet]

    def _definiera(self, typ, entiteter, taggar):
        nyckel = tuple((k, round(float(v), 1) + 0.0 if k in (10, 20, 11, 21, 12, 22, 13, 23, 40, 50) else v)
                       for e in entiteter for k, v in e)
        namn = self.definitioner.get((typ, nyckel))
        if namn:
            return namn
        bas = re.sub(r"[^A-Z0-9_-]", "_", typ.upper().translate(str.maketrans("ÅÄÖåäö", "AAOAAO")))[:24] or "SYMBOL"
        self._antal[bas] = n = self._antal.get(bas, 0) + 1
        namn = self.definitioner[(typ, nyckel)] = f"EP_{bas}" + (f"_{n}" if n > 1 else "")
        self.rader += _rader([(0, "BLOCK"), (8, "0"), (2, namn), (70, "2"), (10, "0.0"), (20, "0.0"), (30, "0.0"), (3, namn)])
        for e in entiteter:
            self.rader += _rader(e)
        for tagg in taggar:
            self.rader += _rader([(0, "ATTDEF"), (8, "0"), (10, "0.0"), (20, "0.0"), (30, "0.0"), (40, "50.0"), (1, ""),
                                  (3, tagg), (2, tagg), (70, "1")])
        self.rader += _rader([(0, "ENDBLK"), (8, "0")])
        return namn

    @contextmanager
    def symbol(self, dxf, typ, lager, punkt, grader, varden):
        """Allt som ritas med dxf inom with-satsen blir ett block, insatt i punkt (ritningens koordinater före dxf.T)."""
        fore, objekt, T = dxf.rader, dxf.objekt, dxf.T
        dxf.rader, dxf.objekt, dxf.T = [], None, None
        try:
            yield
            inne = dxf.rader
        finally:
            dxf.rader, dxf.objekt, dxf.T = fore, objekt, T
        if not inne:
            return
        namn = self._definiera(typ, [self._lokal(e, punkt, grader) for e in _entiteter(inne)], TAGGAR)
        x, y = dxf._p(punkt)
        vrid, faktor = grader, 1.0
        if T:
            vrid += math.degrees(math.atan2(T["b"], T["a"]))
            faktor = math.hypot(T["a"], T["b"])
        skalning = [(41, _f(faktor)), (42, _f(faktor)), (43, _f(faktor))] if abs(faktor - 1) > 1e-9 else []
        dxf.rader += _rader([(0, "INSERT"), (8, lager), (66, "1"), (2, namn), (10, _f(x)), (20, _f(y)), (30, "0.0"),
                             *skalning, (50, _f(vrid % 360.0))])
        dxf.x()
        for tagg in TAGGAR:
            varde = " ".join(str(varden.get(tagg, "")).split())[:250]
            dxf.rader += _rader([(0, "ATTRIB"), (8, lager), (10, _f(x)), (20, _f(y)), (30, "0.0"), (40, "50.0"), (1, varde),
                                 (2, tagg), (70, "1")])
        dxf.rader += _rader([(0, "SEQEND"), (8, lager)])
