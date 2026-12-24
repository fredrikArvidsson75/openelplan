"""Symbolbibliotek för enlinjeschemat (enlinje.py).

 En ny symbol läggs till genom
att lägga till en post där: kod, geometri i pt kring ankaret (0, 0) = symbolens mitt på ledningen, och hur raden slutar. Den här modulen
ritar symbolerna och apparatraderna (ledning från skenan, symboler i följd, radens slut) och ritar en katalogsida med alla koder.

Importerar inte enlinje eller elplan."""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
H = 14.17                    # halv cell: en symbolcell är 28,35 pt (1 cm) bred
V = 7.09                     # halv ruta: rutan är 14,2 pt (5 mm)
SLINGA_DY = 11.39            # serieapparatens återledning ligger så här långt under ledningen
RING_D = 5.7                 # utgående cirkel
LINJE = 0.7                  # linjebredd i pt
_BIB = None
_FONTER = {}


def bibliotek():
    """{kod: symbol} ur enlinje_symboler.json."""
    global _BIB
    if _BIB is None:
        _BIB = json.loads((HERE / "enlinje_symboler.json").read_text(encoding="utf-8"))["symboler"]
    return _BIB


def symbol(kod):
    """Symbolposten för kod. Okänd kod är ett fel som säger vilka som finns."""
    b = bibliotek()
    if kod not in b:
        raise ValueError(f"Okänd symbolkod «{kod}» i enlinjeschemat. Koderna är: " + ", ".join(k for k, s in b.items() if not s.get("bit")))
    return b[kod]


def _tbredd(txt, pt, fet=True):
    import pymupdf as fitz
    f = "hebo" if fet else "helv"
    if f not in _FONTER:
        _FONTER[f] = fitz.Font(f)
    return _FONTER[f].text_length(str(txt), fontsize=pt)


def cellbredd(kod, text=None):
    """Hur mycket plats symbolen tar på raden: en cell, eller bredare när rutan med text inte ryms i en."""
    s = symbol(kod)
    if s.get("bredd_text") and text:
        return max(2 * H, _tbredd(text, 5.0) + 2 * 5.0)
    return 2 * H


def rutbredd(kod, text=None):
    """Rutans egen bredd i pt (A med text blir bredare än 14,2 pt)."""
    s = symbol(kod)
    lbl = text if text is not None else (s["text"][0] if s.get("text") else None)
    if s.get("bredd_text") and lbl:
        return 2 * max(V, _tbredd(lbl, 5.0) / 2 + 2.5)
    return 2 * V


def rita_symbol(sida, kod, x, y, text=None, farg=(0, 0, 0), bredd=LINJE):
    """Ritar symbolen kod med ankaret i (x, y). text byter ut symbolens egen text; en ruta med bredd_text (A) görs bredare så att texten ryms.
    Returnerar symbolens cellbredd."""
    import pymupdf as fitz
    s = symbol(kod)
    lbl = text if text is not None else (s["text"][0] if s.get("text") else None)
    halv = V
    if s.get("bredd_text") and lbl:
        halv = max(V, _tbredd(lbl, 5.0) / 2 + 2.5)

    def X(px):                                        # ruttens kant (±V) följer med när rutan görs bredare
        return x + (px / V * halv if abs(abs(px) - V) < 0.1 else px)

    sh = sida.new_shape()
    for p in s["prim"]:
        t = p[0]
        if t == "l":
            sh.draw_line(fitz.Point(X(p[1]), y + p[2]), fitz.Point(X(p[3]), y + p[4]))
            sh.finish(color=farg, width=bredd)
        elif t in ("r", "f"):
            sh.draw_rect(fitz.Rect(X(p[1]), y + p[2], X(p[3]), y + p[4]))
            sh.finish(color=farg, width=bredd, fill=farg if t == "f" else None)
        elif t == "o":
            sh.draw_circle(fitz.Point(x + p[1], y + p[2]), p[3])
            sh.finish(color=farg, width=bredd)
        elif t in ("p", "q"):
            sh.draw_polyline([fitz.Point(x + p[i], y + p[i + 1]) for i in range(1, len(p), 2)])
            sh.finish(color=farg, width=bredd, closePath=t == "p")
    sh.commit()
    if lbl and s.get("text"):
        _, tx, base, pt, fet = s["text"]
        sida.insert_text(fitz.Point(x + tx - _tbredd(lbl, pt, fet) / 2, y + base), lbl, fontsize=pt, fontname="hebo" if fet else "helv", color=farg)
    elif lbl:
        sida.insert_text(fitz.Point(x - _tbredd(lbl, 5.0) / 2, y + 1.8), lbl, fontsize=5.0, fontname="hebo", color=farg)
    return max(2 * H, 2 * halv)


def linje(sida, x0, y0, x1, y1, farg=(0, 0, 0), bredd=0.8):
    import pymupdf as fitz
    sida.draw_line(fitz.Point(x0, y0), fitz.Point(x1, y1), width=bredd, color=farg)


def cirkel(sida, x, y, farg=(0, 0, 0), bredd=0.8):
    import pymupdf as fitz
    sida.draw_circle(fitz.Point(x, y), RING_D / 2, color=farg, width=bredd)


def pil(sida, x, y, farg=(0, 0, 0), bredd=0.8):
    """Inkommande pil: spetsen åt vänster i (x - 14, y), skaftet slutar i (x, y)."""
    import pymupdf as fitz
    sida.draw_line(fitz.Point(x - 14.2, y), fitz.Point(x, y), width=bredd, color=farg)
    sida.draw_polyline([fitz.Point(x - 14.2, y), fitz.Point(x - 9.2, y - 2.6), fitz.Point(x - 9.2, y + 2.6), fitz.Point(x - 14.2, y)],
                       width=bredd, color=farg, fill=farg)


def kopplingsbit(sida, x, y, riktningar, halv_cell, halv_rad, halv_ruta=V, farg=(0, 0, 0), bredd=0.8):
    """Linjebitarna runt en symbol: enlinje.se:s fyra kryssrutor (upp, ner, vänster, höger) som kopplar apparaten till raden över eller under
    och till grannen i raden. riktningar är en sträng med u (upp), n (ner), v (vänster) och h (höger). Upp och ner går från rutans kant (halva rutan
    är V, rutan är alltid 5 mm hög) till radens gräns (halv_rad), vänster och höger från rutans kant (halv_ruta, bredare för en ruta med text)
    till cellens gräns (halv_cell): grannens bit möts där. Utan
    riktningar ritas ingenting."""
    for r in riktningar or "":
        if r == "u":
            linje(sida, x, y - V, x, y - halv_rad, farg, bredd)
        elif r == "n":
            linje(sida, x, y + V, x, y + halv_rad, farg, bredd)
        elif r == "v":
            linje(sida, x - halv_cell, y, x - halv_ruta, y, farg, bredd)
        elif r == "h":
            linje(sida, x + halv_ruta, y, x + halv_cell, y, farg, bredd)


def apparatrad(sida, cy, skena_x, enheter, xc, farg=(0, 0, 0), forsta_x=None, slut_over=None, slinga_x=None, halv_rad=None):
    """En apparatrad på höjden cy: ledning från skenan (skena_x), symbolerna i följd från vänster och radens slut vid xc.

    enheter är [(kod, text eller None), ...]. En enhet kan ha två poster till: (kod, text, riktningar, cellbredd). riktningar är u/n/v/h
    (kopplingsbit, se kopplingsbit; halv_rad = halva radhöjden, krävs för u och n) och cellbredd tvingar cellens bredd så att två rader ovanpå
    varandra får symbolerna i samma kolumn. Utan de två posterna ritas raden som förut. Första symbolens beteende (tap, slut) styr ledningen från skenan och radens slut; fler symboler
    i raden ligger i serie på ledningen. Raden slutar enligt sista symbolens slut: ring (utgående cirkel i xc), pil (inkommande pil i xc),
    oppen (ledningen slutar 8 pt före xc), slinga (ledningen viks tillbaka under raden och en ny skenasektion börjar) eller ingen.
    slut_over byter radens slut (det inkommande: symbolen sitter i matningen och raden slutar med en pil).
    Returnerar {"slut": slutets sort, "x_slut": x där raden slutar, "centrum": [x per symbol], "slinga_y": y för återledningen eller None}."""
    cx = forsta_x if forsta_x is not None else skena_x + 8 + H
    s0 = symbol(enheter[0][0])
    x_vanster = cx - H
    centrum, bit, bredder = [], [], []
    for e in enheter:
        b = (e[3] if len(e) > 3 and e[3] else None) or cellbredd(e[0], e[1])
        centrum.append(cx + (b / 2 - H))
        bit.append((cx - H, cx - H + b))
        bredder.append(b)
        cx += b
    if s0.get("tap"):
        linje(sida, skena_x, cy, x_vanster, cy, farg)
    for e, c, b in zip(enheter, centrum, bredder):
        rita_symbol(sida, e[0], c, cy, e[1], farg)
        if len(e) > 2 and e[2]:
            kopplingsbit(sida, c, cy, e[2], b / 2, halv_rad, rutbredd(e[0], e[1]) / 2, farg)
    slut = slut_over or symbol(enheter[-1][0]).get("slut", "ingen")
    x_hoger = bit[-1][1]
    ut = {"slut": slut, "centrum": centrum, "x_slut": x_hoger, "slinga_y": None}
    if slut == "ring":
        linje(sida, x_hoger, cy, xc - RING_D / 2, cy, farg)
        cirkel(sida, xc, cy, farg)
        ut["x_slut"] = xc
    elif slut == "pil":
        linje(sida, x_hoger, cy, xc - 14.2, cy, farg)
        pil(sida, xc, cy, farg)
        ut["x_slut"] = xc
    elif slut == "oppen":
        linje(sida, x_hoger, cy, xc - 8, cy, farg)
        ut["x_slut"] = xc - 8
    elif slut == "slinga":
        xe = xc + 4
        linje(sida, x_hoger, cy, xe, cy, farg)
        linje(sida, xe, cy, xe, cy + SLINGA_DY, farg)
        linje(sida, xe, cy + SLINGA_DY, (skena_x if slinga_x is None else slinga_x) - 1.5, cy + SLINGA_DY, farg)      # slinga_x: delskenan
        ut["x_slut"] = xe
        ut["slinga_y"] = cy + SLINGA_DY
    return ut


def katalog(mal, skena_x=60.0, xc=150.0):
    """Katalogsida (A4, stående): alla symbolkoder i bibliotekets ordning, var och en som en apparatrad med skena, kod och namn. Används för att
    jämföra biblioteket med enlinje.se:s symboler och för att se vad som finns att bygga schemat av."""
    import pymupdf as fitz
    koder = [k for k, s in bibliotek().items() if not s.get("bit")]
    doc = fitz.open()
    per_sida = 17
    for sid in range(0, len(koder), per_sida):
        sida = doc.new_page(width=595.3, height=841.9)
        sida.insert_text(fitz.Point(40, 40), "Symbolbibliotek, enlinjeschema", fontsize=12, fontname="hebo")
        sida.insert_text(fitz.Point(40, 54), "Kod, namn och källa står till höger om varje rad. Geometrin är avläst ur enlinje.se:s exempel (2026-11-28).",
                         fontsize=7, fontname="helv", color=(0.35, 0.35, 0.35))
        y = 90.0
        for kod in koder[sid:sid + per_sida]:
            s = symbol(kod)
            linje(sida, skena_x, y - 18, skena_x, y + 30, bredd=3.0)
            apparatrad(sida, y, skena_x, [(kod, None)], xc)
            sida.insert_text(fitz.Point(210, y - 2), kod + (f"  ({s['visa']})" if s.get("visa") else ""), fontsize=9, fontname="hebo")
            sida.insert_text(fitz.Point(210, y + 9), (s.get("namn") or "namn anges inte i källan") + "  ·  " + s.get("namn_kalla", ""), fontsize=6.5,
                             fontname="helv", color=(0.35, 0.35, 0.35))
            sida.insert_text(fitz.Point(210, y + 18), f"tap {'ja' if s.get('tap') else 'nej'}, slut {s.get('slut')}", fontsize=6.5, fontname="helv",
                             color=(0.35, 0.35, 0.35))
            y += 44.0
    mal = Path(mal)
    mal.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(mal))
    return mal


if __name__ == "__main__":
    import sys
    print(katalog(sys.argv[1] if len(sys.argv) > 1 else HERE / "enlinje_symboler_katalog.pdf"))
