# -*- coding: utf-8 -*-
"""Motorn (ljusberakning.berakna_rum, ljus_reflexer.berakna_rum) ger tal och behöver ingen PDF; det här är bara ritningslagret, och körs när något ska
levereras eller granskas. Regeln (ELPLAN_REGLER.md → Ljusberäkning levereras med planbild): färgade punkter med lux per punkt, armaturerna inritade,
teckenförklaring och måttstock, och vad som inte ingår. Sida 1 är förutsättningar och resultat, därefter en plansida per rum och takhöjd.
Med reflexer (Radiance) ritas de; annars direktljuset. Inget värde hittas på: tomma fält lämnas tomma.

    import ljus_rum_bild; ljus_rum_bild.skriv_pdf(poster, "fil.pdf", {"projekt": "...", "status": "...", "ritad_av": "..."})"""
import firma
import datetime
import math
import os
import sys
import textwrap

import numpy as np

HER = os.path.dirname(os.path.abspath(__file__))
if HER not in sys.path:
    sys.path.insert(0, HER)
from ljus_reflexer import _farg

A4L = (841.9, 595.3)
MARG = 28.0
GRA = (0.35, 0.35, 0.35)


def _f(v, d=0):
    return f"{v:,.{d}f}".replace(",", " ").replace(".", ",")


def _text(t):
    return str(t).replace("–", "-").replace("—", "-").replace("×", "x").replace("≥", ">=").replace("µ", "u")


def _steg(lo, hi, antal=6):
    """Ett jämnt bandsteg (1, 2, 5, 10, 20, 50 ... lx) som ger ungefär `antal` band över spannet."""
    rå = max(1e-9, (hi - lo) / antal)
    dek = 10 ** math.floor(math.log10(rå))
    for m in (1, 2, 5, 10):
        if rå <= m * dek:
            return m * dek
    return 10 * dek


class _Pdf:
    def __init__(self, info, datum):
        import pymupdf as fitz
        self.fitz = fitz
        self.doc = fitz.open()
        self.info = info
        self.datum = datum
        self.n = 0
        self.sidor = []

    def sida(self):
        fitz = self.fitz
        PW, PH = A4L
        s = self.doc.new_page(width=PW, height=PH)
        self.n += 1
        self.sidor.append(s)
        s.draw_rect(fitz.Rect(MARG, MARG, PW - MARG, PH - MARG), width=1.0)
        self.tx(s, MARG + 8, MARG + 26, firma.KORT, 18, "hebo")
        self.tx(s, MARG + 8, MARG + 40, firma.BYRA, 8)
        self.tx(s, MARG + 200, MARG + 14, "UPPDRAG", 5.5, "helv", GRA)
        self.tx(s, MARG + 200, MARG + 30, self.info.get("projekt", ""), 11, "hebo")
        self.tx(s, MARG + 200, MARG + 54, self.info.get("titel", "BELYSNINGSBERÄKNING, BOSTADSRUM"), 12, "hebo")
        for i, (e, v) in enumerate((("DATUM", self.datum), ("STATUS", self.info.get("status", "")), ("RITAD AV", self.info.get("ritad_av", "")), ("BLAD", "{BLAD}"))):
            x = PW - MARG - 4 * 90 + i * 90
            s.draw_rect(fitz.Rect(x, MARG, x + 90, MARG + 40), width=0.5)
            self.tx(s, x + 3, MARG + 8, e, 5.5, "helv", GRA)
            if v != "{BLAD}":
                self.tx(s, x + 3, MARG + 24, v, 9)
        return s

    def tx(self, s, x, y, t, pt=9, font="helv", color=(0, 0, 0)):
        s.insert_text(self.fitz.Point(x, y), _text(t), fontsize=pt, fontname=font, color=color)

    def spara(self, fil):
        tot = len(self.doc)
        for i in range(tot):
            self.tx(self.doc[i], A4L[0] - MARG - 90 + 3, MARG + 24, f"{i + 1} / {tot}", 9)
        self.doc.save(fil)
        self.doc.close()
        return fil


def _rader_sida1(p, poster):
    """Förutsättningar och resultatrader som texter (rubrik, [kolumner]) för sida 1."""
    res = [r for q in poster if not q.get("fel") for r in q["resultat"]]
    par = res[0]["parametrar"] if res else {}
    plats = any(r["fotometri"]["platshallare"] for r in res)
    refl = next((r["refl"]["reflexer"] for r in res if r.get("refl")), None)
    return res, par, plats, refl


def skriv_pdf(poster, fil, info=None):
    """Skriver PDF:en och ger sökvägen. `poster` är resultatet av elplan.ljus_rum(...). Rum med fel redovisas som fel, inte som tomma sidor."""
    info = info or {}
    pdf = _Pdf(info, datetime.date.today().isoformat())
    fitz = pdf.fitz
    PW, PH = A4L
    res, par, plats, refl = _rader_sida1(pdf, poster)
    s = pdf.sida()
    y = MARG + 72
    tx = lambda x, yy, t, pt=8.5, font="helv", col=(0, 0, 0): pdf.tx(s, x, yy, t, pt, font, col)  # noqa: E731

    def ny_sida_om(behov):
        nonlocal s, y
        if y + behov > PH - MARG - 14:
            s = pdf.sida()
            y = MARG + 72

    tx(MARG + 8, y, "FÖRUTSÄTTNINGAR", 9, "hebo")
    rad = []
    if res:
        f0 = res[0]["fotometri"]
        rad.append(f"Armatur: {_f(f0['lumen_lampor'])} lm per armatur" + (" (PLATSHÅLLARARMATUR, lambertfördelning: talen gäller ingen verklig armatur, fabrikat är inte valt)" if plats else f", {f0['namn']}"))
        rad.append(f"Arbetsplan {_f(par.get('arbetsplan_mm', 850))} mm över golv, underhållsfaktor {_f(par.get('underhallsfaktor', 0.8), 2)}, rummets rutnät {_f(par.get('rutnat_mm', 500))} mm "
                   f"med randzon {_f(par.get('randzon_mm', 500))} mm, utvärderingsytorna (funktionerna) {_f(min(par.get('rutnat_mm', 500), par.get('yta_rutnat_mm', 250)))} mm utan randzon")
        rad.append("Armaturen sitter i taket (underkant = takhöjd; med reflexer högst 20 mm under taket).")
    for q in poster:
        if q.get("fel"):
            rad.append(f"{q['rum']}: kan inte räknas ({q['fel']})")
        else:
            rad.append(f"{q['rum']}: takhöjd " + (" eller ".join(f"{_f(h)} mm" for h in q["takhojd_mm"])) + f" ({q['takhojd_kalla'] or 'källa ej angiven'})")
    if refl:
        rad.append(f"Reflexer ({refl['program']}, {refl['studsar']} studsar): tak {_f(refl['tak'], 2)}, väggar {_f(refl['vagg'], 2)}, golv {_f(refl['golv'], 2)}. Reflexfaktorerna är antaganden som ingen källa anger. "
                   "Rummet är en tom låda.")
    else:
        rad.append("Bara direktljus: reflexer från tak, väggar och golv ingår inte, så talen ligger under vad ett program med reflexer ger, särskilt i ett litet rum.")
    rad.append("Ingår inte: dörrar, fönster, möbler och inredning, belysning som inte är beräknad (lamputtag, spegelskåpets belysning), dagsljus. Slutna utrymmen (WC/D) räknas som tomma lådor och släpper inte igenom ljus.")
    for r in rad:
        for del_ in textwrap.wrap(r, 178) or [""]:
            y += 12.5
            ny_sida_om(14)
            tx(MARG + 8, y, del_)
    y += 22
    ny_sida_om(60)
    tx(MARG + 8, y, "RESULTAT, UNDERHÅLLEN BELYSNINGSSTYRKA PÅ ARBETSPLANET", 9, "hebo")
    kol = [("", MARG + 8), ("Em lx", MARG + 262), ("Emin lx", MARG + 312), ("Uo", MARG + 368), ("lm/armatur för 1 lx", MARG + 410), ("Luxmål lx", MARG + 520), ("lm/armatur för målet", MARG + 580)]
    for q in poster:
        if q.get("fel"):
            continue
        for r in q["resultat"]:
            serier = [("direktljus", r)] + ([("med reflexer", r["refl"])] if r.get("refl") else [])
            for namn, d in serier:
                y += 18
                ny_sida_om(80)
                tx(MARG + 8, y, f"{q['rum']}, takhöjd {_f(r['takhojd_mm'])} mm, {namn}", 8.5, "hebo")
                y += 12
                for t, x in kol:
                    tx(x, y, t, 7.5, "hebo")
                pdf.sidor[-1].draw_line(fitz.Point(MARG + 8, y + 3), fitz.Point(MARG + 680, y + 3), width=0.4)
                rader = [("Hela rummet", d["totalt"], d["lm_per_lx"], d["mal_lx"], d["lm_for_mal"])] + [(y_["namn"], y_, y_["lm_per_lx"], y_["mal_lx"], y_["lm_for_mal"]) for y_ in d["ytor"]]
                for nm, st, lmx, mal, lmm in rader:
                    y += 11.5
                    ny_sida_om(14)
                    vals = (nm, _f(st["em"]), _f(st["emin"]), _f(st["uo"], 2), _f(lmx, 1) if lmx else "", _f(mal) if mal else "ej valt", _f(lmm) if lmm else "")
                    for (_, x), v in zip(kol, vals):
                        tx(x, y, v, 8)
    y += 22
    ny_sida_om(40)
    for t in ("Luxmålet är inget standardkrav: SS-EN 12464-1:2021 tabell 37 (Restauranger och hotell) har ingen rad för gästrum eller bostad, bara bland annat kök (37.2, 500/1 000 lx) och korridor (37.7, 100/150 lx).",
              "Em skalar linjärt med armaturens ljusflöde: «lm/armatur för 1 lx» multiplicerat med ett luxmål är flödet per armatur som ger målet, när alla armaturer i rummet får samma flöde."):
        for del_ in textwrap.wrap(t, 205):
            tx(MARG + 8, y, del_, 7.5, "helv", GRA)
            y += 10

    # ---------------- en plansida per rum och takhöjd
    for q in poster:
        if q.get("fel"):
            continue
        for r in q["resultat"]:
            d = r.get("refl") or r
            _plansida(pdf, q, r, d, bool(r.get("refl")))
    return pdf.spara(fil)


def _plansida(pdf, q, r, d, med_refl):
    fitz = pdf.fitz
    PW, PH = A4L
    s = pdf.sida()
    tx = lambda x, y, t, pt=8.5, font="helv", col=(0, 0, 0): pdf.tx(s, x, y, t, pt, font, col)  # noqa: E731
    kx0, ky0, kx1, ky1 = d["kontur"]
    dispW, dispH = PW - 2 * MARG - 250.0, PH - MARG - (MARG + 70) - 30
    skala = min(dispW / (kx1 - kx0), dispH / (ky1 - ky0))
    ox, oy = MARG + 12, MARG + 84

    def pa(x, y_):
        return ox + (x - kx0) * skala, oy + (ky1 - y_) * skala

    tx(MARG + 8, MARG + 72, f"{q['rum']}, takhöjd {_f(r['takhojd_mm'])} mm, " + ("med reflexer" if med_refl else "direktljus"), 10, "hebo")
    alla = [p[2] for p in d["punkter"]] + [p[2] for y_ in d["ytor"] for p in y_["punkter"]]
    lo_v, hi_v = min(alla), max(alla)
    steg = _steg(lo_v, hi_v)
    lo = math.floor(lo_v / steg) * steg
    antal = max(1, int(math.ceil((hi_v - lo) / steg)))
    if lo + antal * steg <= hi_v:
        antal += 1

    def farg(e):
        return _farg((min(antal - 1, int((e - lo) // steg)) + 0.5) / antal)

    ax, ay = pa(kx0, ky1)
    br, ho = (kx1 - kx0) * skala, (ky1 - ky0) * skala
    s.draw_rect(fitz.Rect(ax, ay, ax + br, ay + ho), width=0.8, fill=(0.93, 0.93, 0.93))

    def rutor(pts):
        xs, ys = np.unique([p[0] for p in pts]), np.unique([p[1] for p in pts])
        cw = float(np.median(np.diff(xs))) if xs.size > 1 else 500.0
        ch = float(np.median(np.diff(ys))) if ys.size > 1 else 500.0
        for x, y_, e in pts:
            a1, b1 = pa(x - cw / 2, y_ + ch / 2)
            a2, b2 = pa(x + cw / 2, y_ - ch / 2)
            s.draw_rect(fitz.Rect(a1, b1, a2, b2), width=0, fill=farg(e))

    rutor(d["punkter"])
    for y_ in d["ytor"]:           # funktionerna ligger över rummets rutnät, med eget finare rutnät
        rutor(y_["punkter"])
    for z in d["zoner"]:
        a1, b1 = pa(z[0], z[3])
        a2, b2 = pa(z[2], z[1])
        s.draw_rect(fitz.Rect(a1, b1, a2, b2), width=0.8, fill=(0.62, 0.62, 0.62))
        tx((a1 + a2) / 2 - 12, (b1 + b2) / 2, "WC/D", 9, "hebo", (1, 1, 1))
    for y_ in d["ytor"]:
        a1, b1 = pa(y_["rekt"][0], y_["rekt"][3])
        a2, b2 = pa(y_["rekt"][2], y_["rekt"][1])
        s.draw_rect(fitz.Rect(a1, b1, a2, b2), width=0.9, color=(0, 0, 0), dashes="[3 2] 0")
        tx(a1 + 3, b1 + 9, y_["namn"], 7.5, "hebo")
    s.draw_rect(fitz.Rect(ax, ay, ax + br, ay + ho), width=1.0)
    for l in q["lampor"]:
        cx, cy = pa(l["x"], l["y"])
        s.draw_circle(fitz.Point(cx, cy), 3.2, color=(0, 0, 0), fill=(1, 1, 1), width=0.8)
        tx(cx + 5, cy - 4, l["littera"] or l["id"], 8, "hebo")
    mx, my = ax, ay + ho + 11                                 # måttstock 1 m
    s.draw_line(fitz.Point(mx, my), fitz.Point(mx + 1000 * skala, my), width=1.0)
    s.draw_line(fitz.Point(mx, my - 2), fitz.Point(mx, my + 2), width=1.0)
    s.draw_line(fitz.Point(mx + 1000 * skala, my - 2), fitz.Point(mx + 1000 * skala, my + 2), width=1.0)
    tx(mx + 1000 * skala + 4, my + 3, "1 m", 7.5)
    lx0 = PW - MARG - 230
    tx(lx0, MARG + 82, "Lux på arbetsplanet" + (", med reflexer" if med_refl else ", direktljus"), 9, "hebo")
    for i in range(antal):
        k = antal - 1 - i
        yy = MARG + 94 + i * 15
        s.draw_rect(fitz.Rect(lx0, yy, lx0 + 22, yy + 12), width=0.3, fill=_farg((k + 0.5) / antal))
        tx(lx0 + 30, yy + 9.5, f"{_f(lo + k * steg)} - {_f(lo + (k + 1) * steg)} lx")
    yy = MARG + 94 + antal * 15 + 14
    rader = [f"Rummet: Em {_f(d['totalt']['em'])} lx, Emin {_f(d['totalt']['emin'])} lx, Uo {_f(d['totalt']['uo'], 2)}"]
    rader += [f"{y_['namn']}: Em {_f(y_['em'])} lx, Emin {_f(y_['emin'])} lx" for y_ in d["ytor"]]
    rader += [f"{len(q['lampor'])} armaturer (cirklar, littera)", f"{_f(r['fotometri']['lumen_lampor'])} lm per armatur" + (" (platshållare)" if r["fotometri"]["platshallare"] else ""),
              "Streckad ram: utvärderingsyta (funktion)", "Ljust grått: randzon utan punkter", "Mörkgrått: slutet utrymme"]
    for t in rader:
        tx(lx0, yy, t[:44], 8.5)
        yy += 12
    tx(MARG + 8, PH - MARG - 10, "Ingår inte: dörrar, fönster, möbler, inredning, lamputtag och dagsljus. " + ("Reflexfaktorerna är antaganden som ingen källa anger." if med_refl else "Reflexer ingår inte."), 7, "helv", GRA)
