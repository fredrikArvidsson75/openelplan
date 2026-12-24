#!/usr/bin/env python3
"""Belysningsberäkning av fasadarmaturer: lux på marken runt en byggnad ur armaturernas LDT-filer, med planbild i färgade punkter.

Samma beräkning som ljus_ute.py (direktljus, E = I(C, gamma) * cos(gamma) / d^2 per armatur, summerat och multiplicerat med
underhållsfaktorn, i ljusberakning.lux()), men för armaturer som sitter på en vägg: läge, riktning och höjd läses ur planens
objekt (typ, x, y, rot, h), inte ur en rad master med gemensam höjd.

Vad den räknar
  Horisontell belysningsstyrka på marknivå (z = 0) i ett rutnät runt byggnaden. Ljuspunkten sitter på objektets h över marken, i
  planens symbolläge. Varje (armaturtyp, höjd) räknas för sig med sin ljusfil och summeras.
  Riktning: planens rot ger riktningen ut från väggen, 90 + rot grader från +x (rot 0 = norrvägg, ut mot +y; 180 = södervägg, ut mot -y;
  90 = västvägg, ut mot -x). Ljusfilens C-plan --c-ut pekar ut från väggen (grundvärde 0). Armaturen är horisontell.
  Byggnaderna (--byggnad) är skuggzoner i planen: ett ljus som skulle passera genom dem räknas som 0, och inga punkter läggs inne i dem.
  De antas vara högre än armaturernas ljuspunkt.

Vad den inte räknar
  Reflexer mot väggar och mark, ljuset mot väggen, öppna portar, fordon, träd, belysning på andra byggnader, vertikal belysningsstyrka på fasaden.

Användning
  python ljus_fasad.py --placering placering_plan1.json --bakgrund bakgrund_plan1.json \\
         --ldt armatur_vagg=ljusdata/fagerhult/fagerhult_65709_vik_led_840_clear.ldt \\
         --ldt armatur_vagg_dorr=ljusdata/plejd/plejd_dialux_out-02-w.ldt \\
         --byggnad Tillbyggnad=0,0,30.251,30.413 --byggnad "Befintlig byggnad=30.251,0,72.529,30.413" \\
         --fonster -12,-12,42,42.4 --pdf ut.pdf --png ut.png
  Mått i m i planens koordinater. Rör ingen fil utom de som anges med --pdf och --png.
"""
import firma
import argparse
import datetime
import json
import math
import os
import sys
from pathlib import Path

import numpy as np

HER = os.path.dirname(os.path.abspath(__file__))
if HER not in sys.path:
    sys.path.insert(0, HER)
import ljusberakning as lj  # noqa: E402
import ljus_reflexer as lr  # noqa: E402  (färgskala, papper och formatering delas med hallens rapport)

PAR_FASAD = {"arbetsplan_mm": 0, "underhallsfaktor": 0.80, "rutnat_mm": 500, "langdaxel_c": 0}
BAND_LX = (0.5, 1.0, 2.0, 5.0, 10.0, 20.0, 50.0)      # undre gräns per färgband; under 0,5 lx ritas ingen färg
TYPER_FASAD = ("armatur_vagg", "armatur_vagg_dorr")
LITTERA_STANDARD = {}      # littera per typ kommer från projektet (--littera typ=L3V); utan den står typens id i rapporten
SYMBOLAVSTAND_MM = 350                                  # planens symbol sitter 350 mm från väggens utsida


def _f(v, d=0):
    return lj._f(v, d)


def fasadarmaturer(pl, typer=TYPER_FASAD):
    """[{id, typ, x, y, rot, h}] ur placeringens objekt av givna typer. Saknas h på en armatur gissas ingen höjd: ValueError."""
    ut = []
    for o in pl["objekt"]:
        if o["typ"] in typer:
            if not o.get("h"):
                raise ValueError(f"{o.get('id', o['typ'])} saknar höjd (h) i placeringen")
            ut.append({"id": o.get("id", ""), "typ": o["typ"], "x": float(o["x"]), "y": float(o["y"]), "rot": float(o.get("rot", 0)), "h": float(o["h"])})
    return ut


def rutnat(fonster_mm, steg):
    """Cellmittpunkter över fönstret [x0, y0, x1, y1] (mm). Returnerar px, py som platta arrayer."""
    x0, y0, x1, y1 = fonster_mm
    nx, ny = max(1, round((x1 - x0) / steg)), max(1, round((y1 - y0) / steg))
    xs = x0 + (np.arange(nx) + 0.5) * (x1 - x0) / nx
    ys = y0 + (np.arange(ny) + 0.5) * (y1 - y0) / ny
    px, py = (a.ravel() for a in np.meshgrid(xs, ys))
    return px, py


def utanfor_byggnader(px, py, byggnader):
    """Sant för punkter som inte ligger inne i någon byggnadsyta [x0, y0, x1, y1] (mm)."""
    ute = np.ones(px.shape, dtype=bool)
    for b in byggnader:
        ute &= ~((px > b[0]) & (px < b[2]) & (py > b[1]) & (py < b[3]))
    return ute


def lux_fasad(armaturer, foton, px, py, zoner, par=None, c_ut=None):
    """Underhållen belysningsstyrka (lx) i punkterna px, py (mm) från alla armaturer. foton = {typ: Fotometri}; c_ut = {typ: C-plan ut från väggen}."""
    c_ut = c_ut or {}
    e = np.zeros(px.shape)
    for typ, h in sorted({(a["typ"], a["h"]) for a in armaturer}):
        p = {**lj.PARAMETRAR, **PAR_FASAD, **(par or {}), "montagehojd_mm": h}
        p["langdaxel_c"] = 0                       # C0 längs +x: lux() räknar vinkeln från +x
        lampor = [(a["x"], a["y"], 90 + a["rot"] - c_ut.get(typ, 0.0)) for a in armaturer if a["typ"] == typ and a["h"] == h]
        e += lj.lux(foton[typ], lampor, px, py, zoner, p)
    return e


def berakna(armaturer, foton, byggnader, fonster_mm, par=None, c_ut=None):
    """Lux i rutnätet runt byggnaderna. byggnader = [(namn, [x0, y0, x1, y1])] i mm. Rör ingen fil."""
    p = {**lj.PARAMETRAR, **PAR_FASAD, **(par or {})}
    px, py = rutnat(fonster_mm, p["rutnat_mm"])
    ute = utanfor_byggnader(px, py, [b for _, b in byggnader])
    px, py = px[ute], py[ute]
    e = lux_fasad(armaturer, foton, px, py, [b for _, b in byggnader], p, c_ut)
    return {"punkter": [[float(a), float(b), float(c)] for a, b, c in zip(px, py, e)], "armaturer": armaturer, "byggnader": byggnader,
            "fonster_mm": list(fonster_mm), "parametrar": p, "c_ut": dict(c_ut or {}), "fotometrier": dict(foton),
            "foton": {t: {"namn": f.namn, "kalla": f.kalla, "lumen_lampor": f.lumen_lampor} for t, f in foton.items()}}


def spegelvand(foto):
    """Samma ljusfil med C-planens vridningsriktning vänd: I'(C) = I(360 - C)."""
    n = len(foto.c) - 1
    return lj.Fotometri(foto.namn, foto.c[:-1], foto.g, foto.tabell[:-1][(-np.arange(n)) % n], foto.lumen_lampor, foto.platshallare, foto.kalla)


def kanslighet(armaturer, foton, byggnader, fonster_mm, par=None, c_ut=None, vrid90=()):
    """Största skillnad i lux i en enskild punkt, per armaturtyp, mot grundberäkningen: {typ: (vänd vridningsriktning, C-planet ut från väggen
    vridet 90 grader eller None)}. C-vridningen räknas bara för typerna i vrid90: de vars ljusfil inte själv visar vilken sida som är väggsidan."""
    c_ut = dict(c_ut or {})
    e0 = np.array([q[2] for q in berakna(armaturer, foton, byggnader, fonster_mm, par, c_ut)["punkter"]])
    ut = {}
    for typ in foton:
        e1 = np.array([q[2] for q in berakna(armaturer, {**foton, typ: spegelvand(foton[typ])}, byggnader, fonster_mm, par, c_ut)["punkter"]])
        d2 = None
        if typ in vrid90:
            e2 = np.array([q[2] for q in berakna(armaturer, foton, byggnader, fonster_mm, par, {**c_ut, typ: c_ut.get(typ, 0.0) + 90.0})["punkter"]])
            d2 = float(np.abs(e2 - e0).max())
        ut[typ] = (float(np.abs(e1 - e0).max()), d2)
    return ut


AVSTAND_UT_MM = (1000, 2000, 3000, 5000, 8000, 12000)


def enskild_rakt_ut(foto, h_mm, par=None, c_ut=0.0):
    """En ensam armatur på en norrvägg (väggens utsida i y = 0, ut mot +y, symbolen 350 mm ut). Lux rakt under armaturen och rakt ut från
    väggen på AVSTAND_UT_MM. Avstånden mäts från väggens utsida. Returnerar (under, [lux per avstånd])."""
    a = [{"id": "", "typ": "t", "x": 0.0, "y": float(SYMBOLAVSTAND_MM), "rot": 0.0, "h": float(h_mm)}]
    px = np.zeros(1 + len(AVSTAND_UT_MM))
    py = np.array([SYMBOLAVSTAND_MM] + [float(d) for d in AVSTAND_UT_MM])
    e = lux_fasad(a, {"t": foto}, px, py, [], par, {"t": c_ut})
    return float(e[0]), [float(v) for v in e[1:]]


def _band(e):
    """Färgbandets index per värde, -1 under den lägsta gränsen."""
    return np.searchsorted(np.array(BAND_LX), e, side="right") - 1


def _band_text(i):
    lo = BAND_LX[i]
    if i == len(BAND_LX) - 1:
        return f">{_f(lo)}"
    return f"{_f(lo, 1) if lo < 1 else _f(lo)}-{_f(BAND_LX[i + 1])}"


# --------------------------------------------------------------------------------------------------------------------
# Rapport
# --------------------------------------------------------------------------------------------------------------------
def rapport_pdf(res, info, mal, bakgrund=None, png=None, littera=None, extra_rader=None):
    """Två sidor, A4 liggande: förutsättningar och en ensam armaturs värden, samt planbilden i färgade punkter.
    res = berakna(...); info = {projekt, status, ritad_av, ljusfiler: {typ: filnamn}, katalog_lm: {typ: lm}}; bakgrund = bakgrundens JSON (väggar)."""
    import pymupdf as fitz
    littera = littera or LITTERA_STANDARD
    PW, PH = lr.A4L
    MARG, GRA = lr.MARG, lr.GRA
    doc = fitz.open()

    def ny_sida(n):
        s = doc.new_page(width=PW, height=PH)

        def tx(x, y, txt, pt=9, font="helv", color=(0, 0, 0)):
            s.insert_text(fitz.Point(x, y), str(txt).replace("–", "-").replace("—", "-").replace("×", "x").replace("Ē", "E").replace("≥", ">="),
                          fontsize=pt, fontname=font, color=color)

        s.draw_rect(fitz.Rect(MARG, MARG, PW - MARG, PH - MARG), width=1.0)
        tx(MARG + 8, MARG + 26, firma.KORT, 18, "hebo")
        tx(MARG + 8, MARG + 40, firma.BYRA, 8)
        tx(MARG + 200, MARG + 14, "UPPDRAG", 5.5, "helv", GRA)
        tx(MARG + 200, MARG + 30, info.get("projekt", ""), 11, "hebo")
        tx(MARG + 200, MARG + 54, "BELYSNINGSBERÄKNING, FASADARMATURER", 12, "hebo")
        for i, (e, v) in enumerate((("DATUM", datetime.date.today().isoformat()), ("STATUS", info.get("status", "")),
                                    ("RITAD AV", info.get("ritad_av", "")), ("BLAD", f"{n} / 2"))):
            x = PW - MARG - 4 * 90 + i * 90
            s.draw_rect(fitz.Rect(x, MARG, x + 90, MARG + 40), width=0.5)
            tx(x + 3, MARG + 8, e, 5.5, "helv", GRA)
            tx(x + 3, MARG + 24, v, 9)
        return s, tx

    arm, foton, par = res["armaturer"], res["foton"], res["parametrar"]
    namn_vis = {t: info.get("namn", {}).get(t, foton[t]["namn"]) for t in foton}
    typer = sorted({a["typ"] for a in arm})
    fx = res["fonster_mm"]

    # ---------------- sida 1
    s, tx = ny_sida(1)
    y = MARG + 72
    tx(MARG + 8, y, "ARMATURER", 9, "hebo")
    kol = [("Bet", MARG + 8), ("Armatur", MARG + 46), ("Antal", MARG + 250), ("Id", MARG + 285), ("Ljuspunkt", MARG + 480), ("Ljusflöde i filen", MARG + 540),
           ("Ljusfil", MARG + 640)]
    y += 14
    for t, x in kol:
        tx(x, y, t, 8, "hebo")
    s.draw_line(fitz.Point(MARG + 8, y + 4), fitz.Point(MARG + PW - 2 * MARG - 16, y + 4), width=0.5)
    for t in typer:
        a_t = [a for a in arm if a["typ"] == t]
        hs = sorted({a["h"] for a in a_t})
        y += 13
        ids = ", ".join(a["id"] for a in a_t)
        vals = (littera.get(t, t), namn_vis[t], str(len(a_t)), ids, " / ".join(_f(h / 1000, 1) + " m" for h in hs), _f(foton[t]["lumen_lampor"]) + " lm",
                info.get("ljusfiler", {}).get(t, foton[t]["kalla"]))
        for (_, x), v in zip(kol, vals):
            tx(x, y, v, 7.5 if x in (MARG + 285, MARG + 640) else 8.5)
    y += 24
    rader = [f"Beräkningsplan: marknivå, horisontell belysningsstyrka. Ljuspunkten sitter på angiven höjd över marken, i planens symbolläge ({_f(SYMBOLAVSTAND_MM)} mm från väggens utsida).",
             "Koordinater: plan 1, meter, x åt höger och y uppåt; origo vid tillbyggnadens sydvästra ytterhörn.",
             "Riktning: ut från väggen, horisontell armatur. C-planens vridningsriktning är antagen: moturs sett ovanifrån (C90 mot +y när C0 pekar mot +x). C-planet i ljusfilen som pekar ut från väggen (antaget): "
             + ", ".join(f"{littera.get(k, k)} C{_f(res['c_ut'].get(k, 0.0))}" for k in typer) + ".",
             f"Underhållsfaktor {_f(par['underhallsfaktor'], 2)} (antagen). Rutnät {_f(par['rutnat_mm'])} mm, {_f(len(res['punkter']))} beräkningspunkter utanför byggnaderna.",
             f"Beräknat fönster: x {_f(fx[0] / 1000)} till {_f(fx[2] / 1000)} m, y {_f(fx[1] / 1000)} till {_f(fx[3] / 1000, 1)} m. "
             + " ".join(f"{n}: x {_f(b[0] / 1000, 1)} till {_f(b[2] / 1000, 1)} m, y {_f(b[1] / 1000, 1)} till {_f(b[3] / 1000, 1)} m." for n, b in res["byggnader"]),
             "Byggnaderna skuggar: ljus som skulle passera genom dem räknas som noll. Inga punkter läggs inne i dem. De antas vara högre än armaturernas ljuspunkt."]
    rader += list(extra_rader or [])
    rader += ["Direktljus. Ljuset mot väggen, reflexer mot väggar och mark, öppna portar, fordon, träd, belysning på andra byggnader och masten vid bussparkeringen ingår inte."]
    for r in rader:
        for del_ in _bryt(r, 150):
            y += 12
            tx(MARG + 8, y, del_, 8.5)
    y += 22
    tx(MARG + 8, y, "BELYSNINGSSTYRKA PÅ MARKEN RAKT UT FRÅN VÄGGEN, EN ENSAM ARMATUR (lx, underhållen)", 9, "hebo")
    y += 14
    kol2 = [("Bet", MARG + 8), ("Rakt under", MARG + 60)] + [(f"{_f(d / 1000)} m ut", MARG + 130 + i * 62) for i, d in enumerate(AVSTAND_UT_MM)]
    for t, x in kol2:
        tx(x, y, t, 8, "hebo")
    s.draw_line(fitz.Point(MARG + 8, y + 4), fitz.Point(MARG + 130 + len(AVSTAND_UT_MM) * 62, y + 4), width=0.5)
    for t in typer:
        a_t = [a for a in arm if a["typ"] == t]
        for h in sorted({a["h"] for a in a_t}):
            under, rakt = enskild_rakt_ut(res["fotometrier"][t], h, par, res["c_ut"].get(t, 0.0))
            y += 13
            tx(kol2[0][1], y, f"{littera.get(t, t)} ({_f(h / 1000, 1)} m)", 8.5)
            tx(kol2[1][1], y, _f(under, 1), 8.5)
            for (_, x), v in zip(kol2[2:], rakt):
                tx(x, y, _f(v, 2), 8.5)
    y += 12
    tx(MARG + 8, y, f"Avstånden mäts från väggens utsida; rakt under armaturen är {_f(SYMBOLAVSTAND_MM)} mm från väggen. Ensam armatur på en vägg, utan grannar.", 7, "helv", GRA)
    for k, lm in (info.get("katalog_lm") or {}).items():
        if abs(lm - foton[k]["lumen_lampor"]) > 0.5:
            y += 11
            tx(MARG + 8, y, f"{littera.get(k, k)}: ljusfilen anger {_f(foton[k]['lumen_lampor'])} lm, förteckningen {_f(lm)} lm. Räknat med ljusfilen.", 7.5, "helv", (0.1, 0.1, 0.1))

    # ---------------- sida 2: planbilden
    s, tx = ny_sida(2)
    panel = 196.0
    X0, Y0 = fx[0], fx[1]
    X1, Y1 = fx[2], fx[3]
    dispW, dispH = PW - 2 * MARG - 36.0 - panel, PH - MARG - (MARG + 86) - 34
    skala = min(dispW / (X1 - X0), dispH / (Y1 - Y0))
    ox, oy = MARG + 24, MARG + 86

    def pa(x, y_):
        return ox + (x - X0) * skala, oy + (Y1 - y_) * skala

    s.draw_rect(fitz.Rect(*pa(X0, Y1), *pa(X1, Y0)), width=0.6, color=GRA)
    for n, b in res["byggnader"]:                                           # byggnadsytor (ej beräknade)
        x0, y0, x1, y1 = max(b[0], X0), max(b[1], Y0), min(b[2], X1), min(b[3], Y1)
        if x1 > x0 and y1 > y0:
            fyll = (1, 1, 1) if n.lower().startswith("tillbygg") else (0.86, 0.86, 0.86)
            s.draw_rect(fitz.Rect(*pa(x0, y1), *pa(x1, y0)), width=0.5, color=GRA, fill=fyll)
            ex, ey = pa((x0 + x1) / 2, (y0 + y1) / 2)
            for k, txt in enumerate((n, "(ej beräknad)")):
                tx(ex - 2.1 * len(txt), ey + k * 10, txt, 8, "helv", GRA)
    steg = par["rutnat_mm"]
    for x, y_, e in res["punkter"]:
        b = int(_band(np.array([e]))[0])
        if b < 0:
            continue
        a1, b1 = pa(x - steg / 2, y_ + steg / 2)
        a2, b2 = pa(x + steg / 2, y_ - steg / 2)
        s.draw_rect(fitz.Rect(a1, b1, a2, b2), width=0, fill=lr._farg((b + 0.5) / len(BAND_LX)))
    for f in (bakgrund or {}).get("figurer", []):                           # väggar ur plan 1
        if f.get("k") != "vagg":
            continue
        xs = [p[0] for p in f["p"]]
        ys = [p[1] for p in f["p"]]
        if max(xs) < X0 or min(xs) > X1 or max(ys) < Y0 or min(ys) > Y1:
            continue
        s.draw_polyline([fitz.Point(*pa(*p)) for p in f["p"] + [f["p"][0]]], color=(0.2, 0.2, 0.2), fill=(0.25, 0.25, 0.25), width=0.2, closePath=True)
    for a in arm:                                                           # armaturer: cirkel med kryss, littera bredvid
        cx, cy = pa(a["x"], a["y"])
        r = 3.4
        s.draw_circle(fitz.Point(cx, cy), r, color=(0, 0, 0), fill=(1, 1, 1), width=0.9)
        for dx, dy in ((-1, -1), (-1, 1)):
            q = r * 0.7071
            s.draw_line(fitz.Point(cx + dx * q, cy + dy * q), fitz.Point(cx - dx * q, cy - dy * q), width=0.6)
        ut = math.radians(90 + a["rot"])
        lx, ly = cx + math.cos(ut) * 9, cy - math.sin(ut) * 9
        tx(lx - 7, ly + 2.5, littera.get(a["typ"], a["typ"]), 6.5, "hebo")
    xb = pa(X0, Y0)[1]                                                      # koordinatstreck var 5:e m
    for k in range(math.ceil(X0 / 5000), math.floor(X1 / 5000) + 1):
        xx = pa(k * 5000, 0)[0]
        s.draw_line(fitz.Point(xx, xb), fitz.Point(xx, xb + 3), width=0.5)
        tx(xx - 3 * len(str(k * 5)), xb + 10, str(k * 5), 6.5)
    for k in range(math.ceil(Y0 / 5000), math.floor(Y1 / 5000) + 1):
        yy = pa(0, k * 5000)[1]
        s.draw_line(fitz.Point(ox - 3, yy), fitz.Point(ox, yy), width=0.5)
        tx(ox - 6 - 3.3 * len(str(k * 5)), yy + 2.3, str(k * 5), 6.5)
    tx(pa(X1, Y0)[0] - 12, xb + 20, "x, m", 6.5, "helv", GRA)
    tx(ox - 6, oy - 4, "y, m", 6.5, "helv", GRA)
    tx(ox, oy - 12, f"Fasadarmaturer, lux på marken (underhållen). Fönster x {_f(X0 / 1000)} till {_f(X1 / 1000)} m, y {_f(Y0 / 1000)} till {_f(Y1 / 1000, 1)} m.", 8)
    # teckenförklaring i panelen till höger
    px0 = PW - MARG - panel + 6
    py0 = oy + 4
    tx(px0, py0, "Lux på marken, underhållen", 9, "hebo")
    for i in range(len(BAND_LX)):
        yy = py0 + 12 + i * 17
        s.draw_rect(fitz.Rect(px0, yy, px0 + 26, yy + 12), width=0.3, fill=lr._farg((i + 0.5) / len(BAND_LX)))
        tx(px0 + 32, yy + 9.5, _band_text(i) + " lx", 8)
    yy = py0 + 12 + len(BAND_LX) * 17
    s.draw_rect(fitz.Rect(px0, yy, px0 + 26, yy + 12), width=0.3)
    tx(px0 + 32, yy + 9.5, f"under {_f(BAND_LX[0], 1)} lx: ingen färg", 8)
    yy += 28
    s.draw_circle(fitz.Point(px0 + 8, yy), 3.4, color=(0, 0, 0), fill=(1, 1, 1), width=0.9)
    for dx, dy in ((-1, -1), (-1, 1)):
        q = 3.4 * 0.7071
        s.draw_line(fitz.Point(px0 + 8 + dx * q, yy + dy * q), fitz.Point(px0 + 8 - dx * q, yy - dy * q), width=0.6)
    tx(px0 + 20, yy + 3, "Väggarmatur", 8)
    for t in typer:
        a_t = [a for a in arm if a["typ"] == t]
        yy += 12
        hs = " / ".join(_f(h / 1000, 1) + " m" for h in sorted({a["h"] for a in a_t}))
        tx(px0, yy + 3, f"{littera.get(t, t)}: {namn_vis[t]}, {len(a_t)} st, h {hs}", 7.5)
    yy += 24
    s.draw_line(fitz.Point(px0, yy), fitz.Point(px0 + 5000 * skala, yy), width=1.0)
    tx(px0 + 5000 * skala + 4, yy + 3, "5 m", 7.5)
    yy += 18
    for r in ("Direktljus. Ljuset mot väggen, reflexer, öppna portar, fordon,", "träd och belysning på andra byggnader ingår inte.",
              "Ytor inne i byggnaderna är inte beräknade."):
        tx(px0, yy, r, 6.8, "helv", GRA)
        yy += 9
    mal = Path(mal)
    mal.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(mal))
    if png:
        doc[1].get_pixmap(dpi=150).save(str(png))
    return mal


def _bryt(text, bredd):
    """Delar en rad vid mellanrum så ingen del är längre än bredd tecken."""
    ut, rad = [], ""
    for ord_ in str(text).split(" "):
        if rad and len(rad) + 1 + len(ord_) > bredd:
            ut.append(rad)
            rad = ord_
        else:
            rad = (rad + " " + ord_) if rad else ord_
    ut.append(rad)
    return ut


def _tal(s):
    return float(str(s).strip().replace(",", "."))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--placering", required=True)
    ap.add_argument("--bakgrund")
    ap.add_argument("--ldt", action="append", required=True, help="typ=sökväg till ljusfil, en per armaturtyp (armatur_vagg, armatur_vagg_dorr)")
    ap.add_argument("--c-ut", action="append", default=[], help="typ=grader: C-planet som pekar ut från väggen (grundvärde 0)")
    ap.add_argument("--byggnad", action="append", required=True, help="namn=x0,y0,x1,y1 i m; byggnadsyta som skuggar och inte beräknas")
    ap.add_argument("--fonster", required=True, help="x0,y0,x1,y1 i m: beräknat fönster")
    ap.add_argument("--underhall", default="0,80")
    ap.add_argument("--rutnat", default="500", help="punktavstånd i mm")
    ap.add_argument("--katalog-lm", action="append", default=[], help="typ=lm: ljusflöde enligt förteckningen, redovisas om det skiljer sig från filens")
    ap.add_argument("--namn", action="append", default=[], help="typ=text: armaturens namn i rapporten (grundvärde: namnet i ljusfilen)")
    ap.add_argument("--anm", action="append", default=[], help="en extra rad under förutsättningarna på blad 1; kan anges flera gånger")
    ap.add_argument("--littera", action="append", default=[], help="typ=littera: armaturens littera ur projektets elplan_projekt.json (elplan.littera_alla), en per armaturtyp")
    ap.add_argument("--projekt", default="")
    ap.add_argument("--status", default="", help="grundvärde: status i placeringens meta")
    ap.add_argument("--ritad-av", default="", help="grundvärde: ritad_av i placeringens meta")
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--png")
    a = ap.parse_args()
    pl = json.loads(Path(a.placering).read_text(encoding="utf-8"))
    bak = json.loads(Path(a.bakgrund).read_text(encoding="utf-8")) if a.bakgrund else None
    arm = fasadarmaturer(pl)
    foton, filer = {}, {}
    for t in a.ldt:
        typ, _, sok = t.partition("=")
        foton[typ] = lj.las_ldt(sok)
        filer[typ] = os.path.basename(sok)
    saknas = sorted({x["typ"] for x in arm} - set(foton))
    if saknas:
        ap.error("ljusfil saknas för: " + ", ".join(saknas))
    c_ut = {t.partition("=")[0]: _tal(t.partition("=")[2]) for t in a.c_ut}
    byggnader = []
    for t in a.byggnad:
        n, _, v = t.partition("=")
        byggnader.append((n, [_tal(q) * 1000 for q in v.split(",")]))
    fonster = [_tal(q) * 1000 for q in a.fonster.split(",")]
    par = {"underhallsfaktor": _tal(a.underhall), "rutnat_mm": _tal(a.rutnat)}
    res = berakna(arm, foton, byggnader, fonster, par, c_ut)
    e = np.array([p[2] for p in res["punkter"]])
    print(f"{len(arm)} armaturer, {len(e)} punkter; högsta {e.max():.1f} lx; över 0,5 lx: {int((e >= 0.5).sum())} punkter")
    meta = pl.get("meta", {})
    info = {"projekt": a.projekt, "status": a.status or meta.get("status", ""), "ritad_av": a.ritad_av or meta.get("ritad_av", ""), "ljusfiler": filer,
            "katalog_lm": {t.partition("=")[0]: _tal(t.partition("=")[2]) for t in a.katalog_lm}}
    i30 = {t: (float(f.intensitet(c_ut.get(t, 0.0), 30.0)), float(f.intensitet(c_ut.get(t, 0.0) + 180.0, 30.0))) for t, f in foton.items()}
    vrid90 = [t for t, (i_ut, i_vagg) in i30.items() if i_vagg > 0.5 * i_ut]     # ingen tydlig väggsida i ljusfilen
    k = kanslighet(arm, foton, byggnader, fonster, par, c_ut, vrid90)
    lit = {**LITTERA_STANDARD, **{t.partition("=")[0]: t.partition("=")[2] for t in a.littera}}
    extra = list(a.anm)
    extra.append("Ljusstyrka 30 grader från lodlinjen, ut från väggen / mot väggen: "
                 + "; ".join(f"{lit.get(t, t)} {_f(v[0])} / {_f(v[1], 1 if v[1] < 100 else 0)} cd" for t, v in sorted(i30.items())) + ".")
    extra.append("Känslighet, största skillnad i lux i en enskild punkt: vänd vridningsriktning på C-planen "
                 + ", ".join(f"{lit.get(t, t)} {_f(v[0], 1)} lx" for t, v in sorted(k.items()))
                 + "".join(f"; {lit.get(t, t)} med C{_f(c_ut.get(t, 0.0) + 90)} i stället för C{_f(c_ut.get(t, 0.0))} ut från väggen {_f(v[1], 1)} lx"
                           for t, v in sorted(k.items()) if v[1] is not None) + ".")
    for r in extra:
        print(r)
    info["namn"] = {t.partition("=")[0]: t.partition("=")[2] for t in a.namn}
    ut = rapport_pdf(res, info, a.pdf, bak, a.png, lit, extra)
    print("PDF:", ut)


if __name__ == "__main__":
    main()
