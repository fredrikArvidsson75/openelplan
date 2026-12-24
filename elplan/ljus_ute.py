#!/usr/bin/env python3
"""Belysningsberäkning utomhus: lux på marken punkt för punkt ur armaturens LDT-fil, med planbild i färgade punkter.

Samma bild som ljusrapportens sida 2 för hallen (ljus_reflexer.py), men för en markyta med master: planen ritas som färgade
rutor per luxband, med masterna som cirklar och en teckenförklaring. Rapporten är en A4-PDF (liggande): sida 1 förutsättningar och
resultat, därefter en planbild per variant. Varje bild kan också sparas som PNG.

Vad den räknar
  Direktljus från varje mast till varje punkt på marknivå: E = I(C, gamma) * cos(gamma) / d^2, summerat över armaturerna och
  multiplicerat med underhållsfaktorn. Samma beräkning som ljusberakning.py (lux()). Ingen reflex, ingen skuggning: fordon,
  byggnader och träd ingår inte.
  Koordinater: x längs raden av armaturer, y från ytans nederkant (y = 0) in över ytan. Armaturens C0-plan ligger längs x,
  C90 pekar mot +y (Eulumdat-vägkonventionen), armaturen är horisontell.

Kontroll mot Swelux (EN 13201), Thorn R2L2 S 24L35 740 EWS CL1 GY (96268427), yta 12,0 m bred, ljuspunkt 8,0 m, underhållsfaktor 0,80,
ett spann mellan två master i en oändlig rad (--spann, rutnät enligt SS-EN 13201-3):
  mastavstånd 12,2 m: Swelux Ē 15,8 lx, Emin 11,6 lx. Här, lampan 2,0 m in från ytans nederkant: Ē 15,77 lx, Emin 11,40 lx.
  mastavstånd 18,3 m: Swelux Ē 10,5 lx, Emin 6,83 lx.  Här: Ē 10,52 lx, Emin 6,82 lx.
  Lampan 1,0 m in ger 15,52 / 10,09 respektive 10,35 / 6,43 lx. Swelux-talen återges alltså när lampan sitter 2,0 m in, vilket är
  ett läge som utlästs ur talen, inte ur Swelux dokumentation av hur ytan placeras mot stolpen.

Referenser i bilden (--referenser): en JSON med mått i m i ytans koordinater, till exempel laddare, linjer och byggnadsvägg ur en
situationsplan. Formatet står i rapport_pdf. Ytorna och linjerna ritas av det som står i filen, inget hämtas ur underlaget.

Rör ingen fil utom de som anges med --pdf och --png.

Användning
  python ljus_ute.py --ldt armatur.ldt --langd 36,6 --bredd 12 --hojd 8 --lampa-in 2 \\
         --variant 6,1;18,3;30,5 --variant 9,15;27,45 --platser 10 --pdf ut.pdf --png ut_
  python ljus_ute.py --ldt armatur.ldt --bredd 12 --hojd 8 --lampa-in 2 --spann 12,2     # kontroll mot Swelux
"""
import firma
import argparse
import datetime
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

PAR_UTE = {"montagehojd_mm": 8000, "arbetsplan_mm": 0, "underhallsfaktor": 0.80, "rutnat_mm": 500, "langdaxel_c": 0}
STEG_LX_UTE = 2.0


def _par(par):
    p = {**lj.PARAMETRAR, **PAR_UTE, **(par or {})}
    p["langdaxel_c"] = 0                      # C0 längs x: se modulens text
    return p


def _punkter(langd_mm, bredd_mm, steg):
    nx, ny = max(1, round(langd_mm / steg)), max(1, round(bredd_mm / steg))
    xs = (np.arange(nx) + 0.5) * langd_mm / nx
    ys = (np.arange(ny) + 0.5) * bredd_mm / ny
    px, py = (a.ravel() for a in np.meshgrid(xs, ys))
    return px, py


def _klipp(poly, x0, x1, y0, y1):
    """Klipper en polygon mot rektangeln [x0, x1] x [y0, y1] (Sutherland-Hodgman). Tom lista om inget återstår."""
    def mot(pts, inne, skar):
        ut = []
        for i, a in enumerate(pts):
            b = pts[(i + 1) % len(pts)]
            if inne(a):
                ut.append(a)
                if not inne(b):
                    ut.append(skar(a, b))
            elif inne(b):
                ut.append(skar(a, b))
        return ut
    pts = list(poly)
    for inne, skar in (
            (lambda q: q[0] >= x0, lambda a, b: (x0, a[1] + (b[1] - a[1]) * (x0 - a[0]) / (b[0] - a[0]))),
            (lambda q: q[0] <= x1, lambda a, b: (x1, a[1] + (b[1] - a[1]) * (x1 - a[0]) / (b[0] - a[0]))),
            (lambda q: q[1] >= y0, lambda a, b: (a[0] + (b[0] - a[0]) * (y0 - a[1]) / (b[1] - a[1]), y0)),
            (lambda q: q[1] <= y1, lambda a, b: (a[0] + (b[0] - a[0]) * (y1 - a[1]) / (b[1] - a[1]), y1))):
        if not pts:
            return []
        pts = mot(pts, inne, skar)
    return pts


def berakna(foto, langd_mm, bredd_mm, master_x_mm, lampa_in_mm, par=None, bild_y_mm=None, vridningar=None):
    """Lux på marken över ytan [0, langd] x [0, bredd], med en mast per x i master_x_mm. Rör ingen fil.
    bild_y_mm = (y0, y1): räknar även en bredare remsa [0, langd] x [y0, y1] med samma rutnät, bara för planbilden
    (Em, Emin och Emax gäller alltid ytan [0, bredd]).
    vridningar = armaturernas vridning i grader (rot, 0 = C90 tvärs mot +y, -90 = C90 längs raden mot +x), en armatur per värde på varje mast;
    utelämnad = en armatur per mast med vridning 0."""
    par = _par(par)
    px, py = _punkter(langd_mm, bredd_mm, par["rutnat_mm"])
    vr = [float(r) for r in vridningar] if vridningar else [0.0]
    lampor = [(x, lampa_in_mm, r) for x in master_x_mm for r in vr]
    e = lj.lux(foto, lampor, px, py, [], par)
    bild = None
    if bild_y_mm:
        st_ = par["rutnat_mm"]
        nx, ny = max(1, round(langd_mm / st_)), max(1, round((bild_y_mm[1] - bild_y_mm[0]) / st_))
        bx, by = np.meshgrid((np.arange(nx) + 0.5) * langd_mm / nx, bild_y_mm[0] + (np.arange(ny) + 0.5) * (bild_y_mm[1] - bild_y_mm[0]) / ny)
        bx, by = bx.ravel(), by.ravel()
        be = lj.lux(foto, lampor, bx, by, [], par)
        bild = [[float(a), float(b), float(c)] for a, b, c in zip(bx, by, be)]
    return {"bild_punkter": bild, "parametrar": par, "langd_mm": langd_mm, "bredd_mm": bredd_mm, "lampa_in_mm": lampa_in_mm,
            "master_x_mm": [float(x) for x in master_x_mm], "antal_master": len(master_x_mm), "vridningar": vr, "antal_armaturer": len(lampor),
            "totalt": lj._stat(e), "punkter": [[float(a), float(b), float(c)] for a, b, c in zip(px, py, e)],
            "fotometri": {"namn": foto.namn, "kalla": foto.kalla, "lumen_lampor": foto.lumen_lampor, "platshallare": foto.platshallare}}


def berakna_spann(foto, avstand_mm, bredd_mm, lampa_in_mm, par=None, antal_grannar=8):
    """Ett spann mellan två master i en lång rad (inga ändar): kontrollen mot Swelux. Rutnätet följer SS-EN 13201-3:
    längs raden N punkter där N är det minsta heltal >= 3 som ger högst 3 m mellan punkterna, tvärs över ytan lika många
    punkter n >= 3 att avståndet blir högst 1,5 m. Punkterna ligger mitt i sina celler."""
    par = _par(par)
    nx = max(3, math.ceil(avstand_mm / 3000.0 - 1e-9))
    ny = max(3, math.ceil(bredd_mm / 1500.0 - 1e-9))
    xs = (np.arange(nx) + 0.5) * avstand_mm / nx
    ys = (np.arange(ny) + 0.5) * bredd_mm / ny
    px, py = (a.ravel() for a in np.meshgrid(xs, ys))
    lampor = [(k * avstand_mm, lampa_in_mm, 0) for k in range(-antal_grannar, antal_grannar + 2)]
    e = lj.lux(foto, lampor, px, py, [], par)
    return {**lj._stat(e), "nx": nx, "ny": ny}


# --------------------------------------------------------------------------------------------------------------------
# Rapport
# --------------------------------------------------------------------------------------------------------------------
def _f(v, d=0):
    return lj._f(v, d)


def rapport_pdf(varianter, info, mal, platser=None, png_prefix=None, referenser=None):
    """varianter = [{'namn': ..., 'res': berakna(...)}]. info = {projekt, yta, status, ritad_av, armatur_rad}.
    platser = antal bussplatser (delningen ritas för orientering, de skuggar inte). referenser = {ram, bild_y, bussplatser_y, ytor, linjer,
    etiketter, kalla} med mått i m i ytans koordinater (se ljus_referenser_*.json i uppdragsmappen). Tomma fält lämnas tomma."""
    import pymupdf as fitz
    PW, PH = lr.A4L
    MARG, GRA = lr.MARG, lr.GRA
    doc = fitz.open()
    antal_blad = 1 + len(varianter)
    res0 = varianter[0]["res"]
    foto, par = res0["fotometri"], res0["parametrar"]

    def ny_sida(n):
        s = doc.new_page(width=PW, height=PH)

        def tx(x, y, txt, pt=9, font="helv", color=(0, 0, 0)):
            s.insert_text(fitz.Point(x, y), str(txt).replace("–", "-").replace("—", "-").replace("×", "x").replace("Ē", "E"),
                          fontsize=pt, fontname=font, color=color)

        s.draw_rect(fitz.Rect(MARG, MARG, PW - MARG, PH - MARG), width=1.0)
        tx(MARG + 8, MARG + 26, firma.KORT, 18, "hebo")
        tx(MARG + 8, MARG + 40, firma.BYRA, 8)
        tx(MARG + 200, MARG + 14, "UPPDRAG", 5.5, "helv", GRA)
        tx(MARG + 200, MARG + 30, info.get("projekt", ""), 11, "hebo")
        tx(MARG + 200, MARG + 54, f"BELYSNINGSBERÄKNING, {info.get('yta', 'MARKYTA').upper()}", 12, "hebo")
        for i, (e, v) in enumerate((("DATUM", datetime.date.today().isoformat()), ("STATUS", info.get("status", "")),
                                    ("RITAD AV", info.get("ritad_av", "")), ("BLAD", f"{n} / {antal_blad}"))):
            x = PW - MARG - 4 * 90 + i * 90
            s.draw_rect(fitz.Rect(x, MARG, x + 90, MARG + 40), width=0.5)
            tx(x + 3, MARG + 8, e, 5.5, "helv", GRA)
            tx(x + 3, MARG + 24, v, 9)
        return s, tx

    # ---------------- sida 1: förutsättningar och resultat
    s, tx = ny_sida(1)
    y = MARG + 72
    tx(MARG + 8, y, "FÖRUTSÄTTNINGAR", 9, "hebo")
    for v in varianter[1:]:                       # blad 1 har en gemensam rad för dessa; olika värden får inte redovisas som ett
        for k in ("underhallsfaktor", "rutnat_mm"):
            if v["res"]["parametrar"][k] != par[k]:
                raise ValueError(f"varianterna har olika {k}: blad 1 redovisar en gemensam rad")
        if v["res"]["lampa_in_mm"] != res0["lampa_in_mm"] or v["res"]["fotometri"]["namn"] != foto["namn"]:
            raise ValueError("varianterna har olika armatur eller armaturläge: blad 1 redovisar en gemensam rad")
    hojder = {v["res"]["parametrar"]["montagehojd_mm"] for v in varianter}
    hojd_txt = f"Ljuspunktshöjd {_f(par['montagehojd_mm'] / 1000, 1)} m" if len(hojder) == 1 else "Ljuspunktshöjd: se varje variant nedan"
    rader = [f"Yta: {_f(res0['langd_mm'] / 1000, 1)} x {_f(res0['bredd_mm'] / 1000, 1)} m"
             + (f", {platser} bussplatser, delning {_f(res0['langd_mm'] / platser / 1000, 2)} m" if platser else ""),
             "Beräkningsplan: marknivå. Koordinater: x längs raden, y från ytans nederkant. Armaturerna sitter i en rad längs x.",
             f"Armatur: {foto['namn']}, {_f(foto['lumen_lampor'])} lm"
             + (" (PLATSHÅLLARARMATUR, talen gäller ingen verklig armatur)" if foto["platshallare"] else ""),
             f"Fotometri: {foto['kalla']}",
             f"{hojd_txt}, armaturen {_f(res0['lampa_in_mm'] / 1000, 1)} m in från y = 0, horisontell",
             f"Underhållsfaktor {_f(par['underhallsfaktor'], 2)}",
             f"Rutnät {_f(par['rutnat_mm'])} mm, {_f(res0['totalt']['punkter'])} beräkningspunkter",
             "Direktljus. Reflexer, fordon, byggnader, träd och omgivande belysning ingår inte."]
    for r in rader:
        y += 13
        tx(MARG + 8, y, r, 8.5)
    y += 26
    tx(MARG + 8, y, "RESULTAT, UNDERHÅLLEN BELYSNINGSSTYRKA PÅ MARKEN", 9, "hebo")
    kol = [("Variant", MARG + 8), ("Master", MARG + 300), ("Em lx", MARG + 360), ("Emin lx", MARG + 420), ("Emax lx", MARG + 490),
           ("Emin/Em", MARG + 560)]
    y += 14
    for t, x in kol:
        tx(x, y, t, 8, "hebo")
    s.draw_line(fitz.Point(MARG + 8, y + 4), fitz.Point(MARG + 620, y + 4), width=0.5)
    for v in varianter:
        r = v["res"]
        y += 13
        st = r["totalt"]
        for (_, x), val in zip(kol, (v["namn"], str(r["antal_master"]), _f(st["em"], 1), _f(st["emin"], 1), _f(st["emax"], 1),
                                     _f(st["uo"], 2))):
            tx(x, y, val, 8.5)
    y += 22
    for v in varianter:
        xs = ", ".join(_f(x / 1000, 2) for x in v["res"]["master_x_mm"])
        y += 12
        vr = v["res"].get("vridningar") or [0.0]
        extra = "" if vr == [0.0] else (f"; {len(vr)} {'armatur' if len(vr) == 1 else 'armaturer'} per mast, vridning (rot) {', '.join(_f(r) for r in vr)} grader "
                                       "(0 = C90 tvärs mot +y, -90 = C90 längs raden)")
        hojd = _f(v["res"]["parametrar"]["montagehojd_mm"] / 1000, 1)
        tx(MARG + 8, y, f"{v['namn']}: ljuspunkt {hojd} m, masternas läge längs raden (x) {xs} m{extra}", 8.5)
    tx(MARG + 8, PH - MARG - 10, "Emin/Em är lägsta punkten delad med medelvärdet över alla punkter. Ytans ändar ingår.", 7, "helv", GRA)

    # ---------------- en planbild per variant
    ref = referenser or {}
    for n, v in enumerate(varianter, start=2):
        res = v["res"]
        s, tx = ny_sida(n)
        L, B = res["langd_mm"], res["bredd_mm"]
        pts = np.array(res.get("bild_punkter") or res["punkter"], dtype=float)
        ram = ref.get("ram")                                          # [[x0, x1], [y0, y1]] i m, annars själva ytan
        cx0, cx1 = (ram[0][0] * 1000, ram[0][1] * 1000) if ram else (0.0, L)
        cy0, cy1 = (ram[1][0] * 1000, ram[1][1] * 1000) if ram else (0.0, B)
        dispW, dispH = PW - 2 * MARG - 36.0, PH - MARG - (MARG + 70) - 150
        skala = min(dispW / (cx1 - cx0), dispH / (cy1 - cy0))
        ox, oy = MARG + 24, MARG + 84

        def pa(x, y_):
            return ox + (x - cx0) * skala, oy + (cy1 - y_) * skala    # y växer uppåt i bilden; y = 0 är ytans nederkant

        s.draw_rect(fitz.Rect(*pa(cx0, cy1), *pa(cx1, cy0)), width=0.6, color=GRA)
        lo = math.floor(pts[:, 2].min() / STEG_LX_UTE) * STEG_LX_UTE
        hi = max(lo + STEG_LX_UTE, math.ceil(pts[:, 2].max() / STEG_LX_UTE) * STEG_LX_UTE)
        band = [(lo + k * STEG_LX_UTE, lo + (k + 1) * STEG_LX_UTE) for k in range(int(round((hi - lo) / STEG_LX_UTE)))]
        steg = res["parametrar"]["rutnat_mm"]
        for x, y_, e in pts:
            b = min(len(band) - 1, int((e - lo) // STEG_LX_UTE))
            a1, b1 = pa(x - steg / 2, y_ + steg / 2)
            a2, b2 = pa(x + steg / 2, y_ - steg / 2)
            s.draw_rect(fitz.Rect(a1, b1, a2, b2), width=0, fill=lr._farg((b + 0.5) / len(band)))
        # beräknade ytan (den som Em och Emin gäller) och bussplatsernas delning
        ax, ay = pa(0, B)
        s.draw_rect(fitz.Rect(ax, ay, ax + L * skala, ay + B * skala), width=0.9)
        if platser:
            py0, py1 = [t * 1000 for t in ref.get("bussplatser_y", [0, B / 1000])]
            for k in range(platser + 1):
                xx, _ = pa(k * L / platser, 0)
                s.draw_line(fitz.Point(xx, pa(0, py1)[1]), fitz.Point(xx, pa(0, py0)[1]), color=(1, 1, 1), width=0.5, dashes="[2 2] 0")
        # referenser ur underlaget (situationsplan m.m.): ytor, linjer och etiketter, mått i m
        for yta in ref.get("ytor", []):
            poly = _klipp([(px * 1000, py * 1000) for px, py in yta["p"]], cx0, cx1, cy0, cy1)
            if len(poly) >= 3:
                s.draw_polyline([fitz.Point(*pa(*q)) for q in poly + [poly[0]]], color=(0, 0, 0), fill=tuple(yta.get("fyll", (0.8, 0.8, 0.8))),
                                width=0.4, closePath=True)
        for lin in ref.get("linjer", []):
            q = [fitz.Point(*pa(px * 1000, py * 1000)) for px, py in lin["p"]]
            kw = {"dashes": "[4 3] 0"} if lin.get("stil") == "streckad" else {}
            s.draw_polyline(q, color=tuple(lin.get("farg", (0, 0, 0))), width=lin.get("bredd", 1.0), **kw)
        for e in ref.get("etiketter", []):
            ex, ey = pa(e["x"] * 1000, e["y"] * 1000)
            txt = str(e["text"])
            bw_ = 0.5 * e.get("pt", 6.5) * len(txt) + 3
            s.draw_rect(fitz.Rect(ex - 1, ey - e.get("pt", 6.5), ex - 1 + bw_, ey + 2), width=0, fill=(1, 1, 1), fill_opacity=0.8)
            tx(ex, ey, txt, e.get("pt", 6.5))
        for mx in res["master_x_mm"]:
            cx, cy = pa(mx, res["lampa_in_mm"])
            s.draw_circle(fitz.Point(cx, cy), 3.4, color=(0, 0, 0), fill=(1, 1, 1), width=0.9)
        # koordinatstreck: x var 5:e m längs nederkanten, y var 5:e m längs vänsterkanten
        xb = pa(cx0, cy0)[1]
        for k in range(math.ceil(cx0 / 5000), math.floor(cx1 / 5000) + 1):
            xx = pa(k * 5000, 0)[0]
            s.draw_line(fitz.Point(xx, xb), fitz.Point(xx, xb + 3), width=0.5)
            tx(xx - 3 * len(str(k * 5)), xb + 10, str(k * 5), 6.5)
        for k in range(math.ceil(cy0 / 5000), math.floor(cy1 / 5000) + 1):
            yy = pa(0, k * 5000)[1]
            s.draw_line(fitz.Point(ox - 3, yy), fitz.Point(ox, yy), width=0.5)
            tx(ox - 6 - 3.3 * len(str(k * 5)), yy + 2.3, str(k * 5), 6.5)
        tx(pa(cx1, cy0)[0] - 28, xb + 10, "x, m", 6.5, "helv", GRA)
        tx(ox - 6, oy - 4, "y, m", 6.5, "helv", GRA)
        mx0, my0 = ox, xb + 22                                        # måttstock 5 m
        s.draw_line(fitz.Point(mx0, my0), fitz.Point(mx0 + 5000 * skala, my0), width=1.0)
        tx(mx0 + 5000 * skala + 4, my0 + 3, "5 m", 7.5)
        tx(ox, oy - 12, f"{v['namn']}, beräknad yta {_f(L / 1000, 1)} x {_f(B / 1000, 1)} m (svart ram). x längs raden, y från ytans nederkant. "
                        f"Armaturerna sitter {_f(res['lampa_in_mm'] / 1000, 1)} m in från y = 0.", 8)
        # teckenförklaring under planen
        ly0 = my0 + 20
        tx(ox, ly0, "Lux på marken, underhållen", 9, "hebo")
        bw = min(46.0, (PW - 2 * MARG - 24) / max(1, len(band)))
        for i, (a, b) in enumerate(band):
            xx = ox + i * bw
            s.draw_rect(fitz.Rect(xx, ly0 + 6, xx + bw - 2, ly0 + 18), width=0.3, fill=lr._farg((i + 0.5) / len(band)))
            tx(xx, ly0 + 30, f"{_f(a)}-{_f(b)}", 6.5)
        tx(ox + len(band) * bw + 6, ly0 + 16, "lx", 7.5)
        st = res["totalt"]
        tx(ox, ly0 + 46, f"Em {_f(st['em'], 1)} lx, Emin {_f(st['emin'], 1)} lx, Emax {_f(st['emax'], 1)} lx, Emin/Em {_f(st['uo'], 2)}, räknat över den svarta ramen. "
                         f"Cirklar: " + (f"armaturer ({res['antal_master']} st)" if res.get('antal_armaturer', res['antal_master']) == res['antal_master']
                                  else f"master ({res['antal_master']} st, {res['antal_armaturer']} armaturer)") + ". Streckade vita linjer: bussplatsernas delning.", 8)
        if ref.get("kalla"):
            tx(ox, ly0 + 58, "Referenser: " + str(ref["kalla"]), 7, "helv", GRA)
    mal = Path(mal)
    mal.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(mal))
    if png_prefix:
        for i in range(1, len(doc)):
            doc[i].get_pixmap(dpi=150).save(f"{png_prefix}{varianter[i - 1]['namn']}.png")
    return mal


def _tal(s):
    return float(str(s).strip().replace(",", "."))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ldt", required=True)
    ap.add_argument("--bredd", required=True, help="ytans djup i m (y från 0 till bredd)")
    ap.add_argument("--hojd", required=True, help="ljuspunktens höjd i m")
    ap.add_argument("--lampa-in", required=True, help="armaturens avstånd in från ytans nederkant (y = 0) i m")
    ap.add_argument("--langd", help="ytans längd i m (längs mastraden)")
    ap.add_argument("--variant", action="append", help="masternas x-lägen i m, skilda med semikolon; kan anges flera gånger")
    ap.add_argument("--spann", help="mastavstånd i m: ett spann i en lång rad, kontroll mot Swelux")
    ap.add_argument("--underhall", default="0,80")
    ap.add_argument("--rutnat", default="500", help="punktavstånd i mm")
    ap.add_argument("--platser", type=int)
    ap.add_argument("--projekt", default="")
    ap.add_argument("--yta", default="Markyta")
    ap.add_argument("--status", default="")
    ap.add_argument("--ritad-av", default="")
    ap.add_argument("--pdf")
    ap.add_argument("--png", help="prefix för PNG-bilderna, variantens namn läggs till (en per variant)")
    ap.add_argument("--referenser", help="JSON med referenser som ritas in i planbilden (mått i m), se rapport_pdf")
    a = ap.parse_args()
    foto = lj.las_ldt(a.ldt)
    par = {"montagehojd_mm": _tal(a.hojd) * 1000, "underhallsfaktor": _tal(a.underhall), "rutnat_mm": _tal(a.rutnat)}
    lampa_in = _tal(a.lampa_in) * 1000
    if a.spann:
        st = berakna_spann(foto, _tal(a.spann) * 1000, _tal(a.bredd) * 1000, lampa_in, par)
        print(f"Spann {a.spann} m, bredd {a.bredd} m, lampan {a.lampa_in} m in, rutnät {st['nx']} x {st['ny']} (EN 13201-3): "
              f"Em {st['em']:.2f} lx, Emin {st['emin']:.2f} lx, Emax {st['emax']:.2f} lx, Emin/Em {st['uo']:.3f}")
        return
    if not (a.langd and a.variant and a.pdf):
        ap.error("--langd, --variant och --pdf krävs utom med --spann")
    ref = None
    if a.referenser:
        import json
        ref = json.loads(Path(a.referenser).read_text(encoding="utf-8"))
    bild_y = tuple(t * 1000 for t in ref["bild_y"]) if ref and ref.get("bild_y") else None
    varianter = []
    for v in a.variant:
        xs = [_tal(t) * 1000 for t in v.split(";")]
        res = berakna(foto, _tal(a.langd) * 1000, _tal(a.bredd) * 1000, xs, lampa_in, par, bild_y)
        varianter.append({"namn": f"{len(xs)} master", "res": res})
        st = res["totalt"]
        print(f"{len(xs)} master: Em {st['em']:.2f} lx, Emin {st['emin']:.2f} lx, Emax {st['emax']:.2f} lx, Emin/Em {st['uo']:.3f}")
    ut = rapport_pdf(varianter, {"projekt": a.projekt, "yta": a.yta, "status": a.status, "ritad_av": a.ritad_av}, a.pdf, a.platser, a.png, ref)
    print("PDF:", ut)


if __name__ == "__main__":
    main()
