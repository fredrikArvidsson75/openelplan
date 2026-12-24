# -*- coding: utf-8 -*-
"""pdf_jamfor.py - jämför två PDF:er (eller två mappar med PDF:er) på pixlar, med datumraden maskad.

Varför pixlar och inte text: pilar, linjer, symboler och glapp i en ritning har ingen text.


 

Användning:
  python -I -X utf8 mallar/pdf_jamfor.py ny.pdf gammal.pdf
  python -I -X utf8 mallar/pdf_jamfor.py <mapp med nya> <mapp med gamla>     (samma filnamn)

Utgångskod 0 = alla lika, 1 = minst en skiljer eller saknas."""
import os
import sys

import fitz

DPI = 100


def _bild(sida, dpi=DPI):
    pm = sida.get_pixmap(dpi=dpi)
    sc = dpi / 72
    for b in sida.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            if "".join(s["text"] for s in l["spans"]).startswith("PLO:"):
                r = fitz.Rect(l["bbox"]) * sc
                pm.set_rect(fitz.IRect(int(r.x0) - 2, int(r.y0) - 2, int(r.x1) + 2, int(r.y1) + 2), (255, 255, 255))
    return pm


def jamfor_sida(sida_a, sida_b, dpi=DPI):
    """Ger None om sidorna är lika, annars (antal pixlar, (x0, y0, x1, y1) i mm på papperet)."""
    a, b = _bild(sida_a, dpi), _bild(sida_b, dpi)
    if (a.width, a.height) != (b.width, b.height):
        return (-1, None)
    sa, sb = a.samples, b.samples
    if sa == sb:
        return None
    rad = a.width * a.n
    antal, x0, y0, x1, y1 = 0, a.width, a.height, -1, -1
    for y in range(a.height):
        ra, rb = sa[y * rad:(y + 1) * rad], sb[y * rad:(y + 1) * rad]
        if ra == rb:
            continue
        for x in range(a.width):
            if ra[x * a.n:(x + 1) * a.n] != rb[x * a.n:(x + 1) * a.n]:
                antal += 1
                x0, x1 = min(x0, x), max(x1, x)
                y0, y1 = min(y0, y), max(y1, y)
    mm = 25.4 / dpi
    return (antal, (round(x0 * mm), round(y0 * mm), round(x1 * mm), round(y1 * mm)))


def jamfor_fil(ny, gammal, dpi=DPI):
    """Returnerar en lista med en rad text per avvikelse; tom lista = lika."""
    rader = []
    with fitz.open(ny) as a, fitz.open(gammal) as b:
        if len(a) != len(b):
            rader.append(f"sidantal {len(b)} -> {len(a)}")
        for i in range(min(len(a), len(b))):
            r = jamfor_sida(a[i], b[i], dpi)
            if r is None:
                continue
            if r[0] < 0:
                rader.append(f"sida {i + 1}: olika sidstorlek")
            else:
                rader.append(f"sida {i + 1}: {r[0]} pixlar vid {dpi} dpi, område (mm på papperet) {r[1]}")
    return rader


def main(argv):
    if len(argv) != 3:
        print(__doc__)
        return 2
    ny, gammal = argv[1], argv[2]
    fel = 0
    if os.path.isdir(ny) and os.path.isdir(gammal):
        par = [(os.path.join(ny, n), os.path.join(gammal, n), n) for n in sorted(os.listdir(ny)) if n.lower().endswith(".pdf")]
    else:
        par = [(ny, gammal, os.path.basename(gammal))]
    for p_ny, p_gammal, namn in par:
        if not os.path.exists(p_gammal):
            print(f"SAKNAS   {namn}: finns inte i den gamla mappen")
            fel += 1
            continue
        rader = jamfor_fil(p_ny, p_gammal)
        if rader:
            fel += 1
            print(f"SKILJER  {namn}")
            for r in rader:
                print("           " + r)
        else:
            print(f"lika     {namn}")
    return 1 if fel else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
