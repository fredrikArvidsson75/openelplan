#!/usr/bin/env python3
"""Tester för DWG/DXF-läsaren mot egenritade testritningar (inga kundritningar).

    python test_cad_import.py                  kör testerna
    python test_cad_import.py --skriv <mapp>   skriver testritningarna som DXF-filer

Varje testritning återger något som ställt till det i riktiga underlag.
"""
import sys
import tempfile
from pathlib import Path

import provkor_ritningar as prov

# Ett påhittat hus, 12 x 8 m, i millimeter: (x0, y0, x1, y1) per vägg.
VAGGAR = [(0, 0, 12000, 0), (12000, 0, 12000, 8000), (12000, 8000, 0, 8000), (0, 8000, 0, 0),
          (5000, 0, 5000, 8000), (5000, 4000, 12000, 4000), (8500, 0, 8500, 4000)]
RUM = [(1500, 4000, "VARDAGSRUM"), (6200, 2000, "KÖK"), (9500, 2000, "BAD"), (7500, 6000, "SOVRUM")]


def par(*p):
    return [str(x) for x in p]


def linje(x0, y0, x1, y1, lager="A-VAGG"):
    return par(0, "LINE", 8, lager, 10, x0, 20, y0, 11, x1, 21, y1)


def text(x, y, h, t, lager="A-TEXT"):
    return par(0, "TEXT", 8, lager, 10, x, 20, y, 40, h, 1, t)


def block(namn, rader, flagga=0, sokvag=""):
    return par(0, "BLOCK", 2, namn, 70, flagga, 10, 0, 20, 0) + (par(1, sokvag) if sokvag else []) + \
        [x for rad in rader for x in rad] + par(0, "ENDBLK")


def insert(namn, x, y, rot=0, sx=1, sy=1):
    return par(0, "INSERT", 8, "A-INRED", 2, namn, 10, x, 20, y, 41, sx, 42, sy, 50, rot)


def dxf(enheter, objekt, blocks=()):
    r = par(0, "SECTION", 2, "HEADER", 9, "$ACADVER", 1, "AC1021", 9, "$INSUNITS", 70, enheter, 0, "ENDSEC")
    r += par(0, "SECTION", 2, "BLOCKS") + [x for b in blocks for x in b] + par(0, "ENDSEC")
    r += par(0, "SECTION", 2, "ENTITIES") + [x for o in objekt for x in o] + par(0, "ENDSEC", 0, "EOF")
    return "\n".join(r) + "\n"


def hus(dx=0.0, dy=0.0, skala=1.0):
    ut = [linje((a + dx) * skala, (b + dy) * skala, (c + dx) * skala, (d + dy) * skala) for a, b, c, d in VAGGAR]
    return ut + [text((x + dx) * skala, (y + dy) * skala, 250 * skala, t) for x, y, t in RUM]


def testritningar():
    """{filnamn: innehåll}"""
    # Namnrutans texter ligger vid nollpunkten, huset i kartkoordinater (SWEREF, mm).
    namnruta = [text(100 + 900 * (i % 2), 100 + 300 * i, 100, f"NAMNRUTA {i}", "P-NAMNRUTA") for i in range(14)]
    dorr = block("DORR", [linje(0, 0, 900, 0, "0"), par(0, "ARC", 8, "0", 10, 0, 20, 0, 40, 900, 50, 0, 51, 90)])
    dubbel = block("DUBBELDORR", [insert("DORR", 0, 0), insert("DORR", 1800, 0, sx=-1)])
    return {
        "kartkoordinater.dxf": dxf(4, hus(153_000_000, 6_840_000_000) + namnruta),
        "meter.dxf": dxf(6, hus(skala=0.001)),
        "block.dxf": dxf(4, hus() + [insert("DORR", 5000, 1000, rot=90), insert("DUBBELDORR", 1000, 0)],
                         [dorr, dubbel]),
        # Bladet har bara en hänvisning till modellfilen, som inte följde med.
        "referens-saknas.dxf": dxf(4, [insert("MODELL", 0, 0)], [block("MODELL", [], 4, "modell.dwg")]),
    }


def skriv(mapp):
    mapp = Path(mapp)
    mapp.mkdir(parents=True, exist_ok=True)
    for namn, innehall in testritningar().items():
        (mapp / namn).write_text(innehall, encoding="utf-8")


def main():
    with tempfile.TemporaryDirectory() as t:
        skriv(t)
        r = {x["fil"]: x for x in prov.kor(t, Path(t) / "ut")}
    fel = []

    def krav(villkor, vad):
        print("  ok " if villkor else "  FEL", vad)
        if not villkor:
            fel.append(vad)

    k = r["kartkoordinater.dxf"]
    krav(k["status"] == "ok" and 12 <= k["bredd_m"] < 15 and 8 <= k["hojd_m"] < 11,
         f"huset i kartkoordinater fyller planytan, inte sträckan till nollpunkten ({k.get('bredd_m')} x {k.get('hojd_m')} m)")
    m = r["meter.dxf"]
    krav(m["status"] == "ok" and m["enhet"].startswith("m ") and 12 <= m["bredd_m"] < 15, "ritning i meter blir 12 m bred")
    b = r["block.dxf"]
    krav(b["status"] == "ok" and b["linjer"] == len(VAGGAR) + 6, f"block i block läses ({b.get('linjer')} linjer)")
    x = r["referens-saknas.dxf"]
    krav(x["status"] == "fel" and x["refererar"] == "modell.dwg", "saknad referensfil redovisas med namn")
    print("Alla tester klarade" if not fel else f"{len(fel)} FEL")
    return 1 if fel else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--skriv"]:
        skriv(sys.argv[2])
    else:
        sys.exit(main())
