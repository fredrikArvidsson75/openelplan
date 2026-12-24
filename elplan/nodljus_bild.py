# -*- coding: utf-8 -*-
"""Planbild och förutsättningar för nödljusberäkningen: renderare som läser resultatet ur nodljus.berakna(...) och skriver en A4-PDF.

Motorn (nodljus.berakna) ger tal och behöver ingen PDF; det här är ritningslagret, och körs när något ska levereras eller granskas. Regeln
(ELPLAN_REGLER.md → Ljusberäkning levereras med planbild): färgade punkter med lux per punkt, armaturerna inritade, teckenförklaring och måttstock,
och vad som inte ingår. Sida 1 är förutsättningar och resultat, sida 2 planbilden. Inget värde hittas på: tomma fält lämnas tomma.

    import nodljus_bild; nodljus_bild.skriv_pdf(res, "fil.pdf", {"projekt": "...", "status": "...", "ritad_av": "...", "rubrik": "..."})
"""
import datetime
import math
import os
import sys
import textwrap

import numpy as np

HER = os.path.dirname(os.path.abspath(__file__))
if HER not in sys.path:
    sys.path.insert(0, HER)
import ljus_rum_bild as lrb  # noqa: E402  (samma sidhuvud, färgskala och hjälpare som bostadsrummens rapport)
from ljus_reflexer import _farg  # noqa: E402

A4L, MARG, GRA = lrb.A4L, lrb.MARG, lrb.GRA
_f, _text = lrb._f, lrb._text
# Klassgränser (lx) för färgbanden: under 0,1, 0,1-0,5, 0,5-1, 1-2, 2-5, 5-10, över 10. Gränsen 1 lx är kravet (5.1.1).
BAND = [0.0, 0.1, 0.5, 1.0, 2.0, 5.0, 10.0, 1e9]


def _klass(e):
    for k in range(len(BAND) - 1):
        if e < BAND[k + 1]:
            return k
    return len(BAND) - 2


def _farg_klass(k):
    return _farg((k + 0.5) / (len(BAND) - 1))


def skriv_pdf(res, fil, info=None):
    """Skriver PDF:en och ger sökvägen. `res` är resultatet av nodljus.berakna(...)."""
    info = dict(info or {})
    info.setdefault("titel", "NÖDBELYSNING, UTRYMNINGSVÄG OCH SKYLTAR")
    pdf = lrb._Pdf(info, datetime.date.today().isoformat())
    _sida1(pdf, res, info)
    _plansida(pdf, res, info)
    return pdf.spara(fil)


def _fm(v, d=2):
    return _f(v, d)


def _sida1(pdf, res, info):
    PW, PH = A4L
    s = pdf.sida()
    y = MARG + 72
    r = res["regler"]

    def tx(x, yy, t, pt=8, font="helv", col=(0, 0, 0)):
        pdf.tx(s, x, yy, t, pt, font, col)

    def skriv(rader, bredd=190, pt=8, font="helv", col=(0, 0, 0), steg=11.0):
        nonlocal s, y
        for t in rader:
            for d in textwrap.wrap(t, bredd) or [""]:
                if y > PH - MARG - 16:
                    s = pdf.sida()
                    y = MARG + 72
                y += steg
                tx(MARG + 8, y, d, pt, font, col)

    if info.get("rubrik"):
        tx(MARG + 8, y, info["rubrik"], 10, "hebo")
        y += 6
    skriv(["FÖRUTSÄTTNINGAR"], font="hebo", pt=9)
    skriv([f"Belysningsstyrka på golvet från nödljusarmaturerna med ljusfil (direktljus), underhållsfaktor {_fm(res['underhallsfaktor'], 2)}. "
           "Reflexer från tak och väggar ingår inte, så talen ligger under vad en beräkning med reflexer ger.",
           f"Utvärderingsyta (SS-EN 1838:2025 5.1.1): mittersta halvan av en väg som är högst {r['smal_vag_mm']} mm bred, annars bredden minus {r['kant_mm']} mm kant på var sida. "
           f"Krav: lägst {_fm(r['vag_lx_min'], 0)} lx (5.1.1), Emax/Emin högst {r['ud_max']} (5.1.2), armaturer inom {r['nara_mm']} mm från de platser 4.2 anger.",
           "Bortfall av en armatur (5.1.8): standarden kräver ljus från två eller fler armaturer, så att bortfall av en inte gör vägen helt mörk, men anger inget tal. "
           "Lägsta värde efter bortfall av en armatur redovisas som upplysning och prövas inte mot något tal."])
    skriv(["Armaturer:"], font="hebo")
    for l in res["lampor"]:
        skriv([f"{l['id']} ({l['littera']}) ({_f(l['x'], 0)}; {_f(l['y'], 0)}), montagehöjd {l['h'] if l['h'] else 'ej angiven'} mm, optik längs {l['optik']} ({l['optik_kalla']}), "
               f"{l['fabrikat'] or l['typ']}" + (f", {_f(l['lumen'], 0)} lm" if l.get("lumen") else "") + ("" if l["fotometri"] else "; INGEN LJUSFIL, bidrar noll")])
    y += 6
    skriv(["RESULTAT"], font="hebo", pt=9)
    kol = [("Stråk", MARG + 8), ("Lägsta lx", MARG + 250), ("Emax/Emin", MARG + 305), ("Under 1 lx", MARG + 365), ("Vid bortfall, lx", MARG + 425), ("Krav", MARG + 520)]
    y += 12
    for t, x in kol:
        tx(x, y, t, 7.5, "hebo")
    pdf.sidor[-1].draw_line(pdf.fitz.Point(MARG + 8, y + 3), pdf.fitz.Point(MARG + 640, y + 3), width=0.4)
    for st in res["straak"]:
        y += 12
        sv = min(st["bortfall"], key=lambda b: b["emin"]) if st["bortfall"] else None
        brist = [k for k, ok_ in (("5.1.1", st["ok_lx"]), ("5.1.2", st["ok_ud"])) if not ok_]
        vals = (st["namn"], _fm(st["emin"]), _fm(st["ud"], 1) if st["ud"] != float("inf") else "-", f"{st['under_1'] * 100:.0f} %", _fm(sv["emin"]) if sv else "-",
                "uppfyllt" if not brist else "inte uppfyllt: " + ", ".join(brist))
        for (_, x), v in zip(kol, vals):
            tx(x, y, v[:44], 8)
    y += 8
    if res["punkter"]:
        skriv(["PLATSER SOM SKA BELYSAS (inom 2 m horisontellt, 4.2)"], font="hebo", pt=9)
        for p in res["punkter"]:
            d = "ingen armatur" if p["avstand_mm"] is None else f"{_f(p['avstand_mm'], 0)} mm till {p['narmaste']}"
            skriv([f"{p['namn']} ({p['klausul']}): {d}, {'uppfyllt' if p['ok'] else 'inte uppfyllt'}"])
    if res["ytor"]:
        skriv(["ELRUM OCH ÖPPNA YTOR"], font="hebo", pt=9)
        for q in res["ytor"]:
            skriv([f"{q['namn']} ({q['klausul']}): lägsta {_fm(q['emin'])} lx på golvet, krav {_fm(q['krav_lx'], 1)} lx, {'uppfyllt' if q['ok'] else 'inte uppfyllt'}"])
    sk = res["skyltar"]
    skriv(["SKYLTAR (6.1, 6.4)"], font="hebo", pt=9)
    for q in sk["skyltar"]:
        skriv([f"{q['id']} ({q['littera']}) ({_f(q['x'], 0)}; {_f(q['y'], 0)}), montagehöjd {_f(q['h'], 0) + ' mm' if q['h'] else 'ej angiven'}"])
    if sk["lasavstand_mm"]:
        skriv([f"Läsavstånd {sk['lasavstand_mm'] / 1000:.0f} m enligt tillverkaren. Sikten prövas från varje provpunkt på stråkets mittlinje, väggarna skuggar, skyltens riktning (enkel- eller dubbelsidig) prövas inte."])
    for st in sk["straak"]:
        if not st["kontrollerad"]:
            skriv([f"{st['namn']}: inte kontrollerad"])
        elif not st["osedda"]:
            skriv([f"{st['namn']}: en skylt syns från hela mittlinjen"])
        else:
            skriv([f"{st['namn']}: ingen skylt syns från " + "; ".join(f"({_f(i['fran'][0], 0)}; {_f(i['fran'][1], 0)}) till ({_f(i['till'][0], 0)}; {_f(i['till'][1], 0)})" for i in st["osedda"])])
    skriv(["BLÄNDNING (5.1.3, tabell 3)"], font="hebo", pt=9)
    for b in res["bländning"]:
        skriv([f"{b['fabrikat'] or b['typ']}: {_f(b['imax_cd'], 0)} cd i zonen 60-90 grader, gräns {b['grans_cd']} cd vid {b['h_mm']} mm: {'uppfyllt' if b['ok'] else 'inte uppfyllt'}. "
               "Kraven för LED-armaturer är under övervägande i standarden."])
    if res["behov"]:
        skriv(["BEHOV PÅ EN RAK STRÄCKA MED ARMATUREN (alla krav uppfyllda, oberoende av placeringen; armaturen på mittlinjen, optiken längs sträckan, halv delning mot ändarna)"], font="hebo", pt=9)
        for b in res["behov"]:
            if b["antal"] is None:
                skriv([f"{b['straak']}, {_f(b['langd_mm'] / 1000, 1)} m x {_f(b['bredd_mm'] / 1000, 1)} m: uppfylls inte med upp till 60 armaturer"])
            else:
                skriv([f"{b['straak']}, {_f(b['langd_mm'] / 1000, 1)} m x {_f(b['bredd_mm'] / 1000, 1)} m: {b['antal']} st, delning {_f(b['delning_mm'] / 1000, 1)} m "
                       f"(lägsta {_fm(b['emin'])} lx, vid bortfall av en armatur {_fm(b['bortfall_emin'])} lx); placerade vid sträckan {b['placerade']} st"])
    if res["oppet"]:
        skriv(["ÖPPET"], font="hebo", pt=9)
        skriv([f"- {t}" for t in res["oppet"]])
    skriv(["INGÅR INTE"], font="hebo", pt=9)
    skriv(["Reflexer från tak och väggar; trappans gånglinje (5 lx, BFS 2024:7 7 kap. 31 §); vertikal belysning (brandutrustning, central, första hjälpen); skyltens egen luminans; "
           "dörrar och öppningar som skuggor; armaturer utan ljusfil (de bidrar noll). Källor och status för varje tal: rumsregler.json → nodljus."], col=GRA)


def _plansida(pdf, res, info):
    fitz = pdf.fitz
    PW, PH = A4L
    s = pdf.sida()
    tx = lambda x, y, t, pt=8.5, font="helv", col=(0, 0, 0): pdf.tx(s, x, y, t, pt, font, col)  # noqa: E731
    xs, ys = [], []
    for st in res["straak"]:
        xs += [st["px"].min(), st["px"].max()]
        ys += [st["py"].min(), st["py"].max()]
    for y_ in res["ytor"]:
        xs += [y_["rekt"][0], y_["rekt"][2]]
        ys += [y_["rekt"][1], y_["rekt"][3]]
    for l in res["lampor"]:
        xs.append(l["x"])
        ys.append(l["y"])
    for p in res["punkter"]:
        xs.append(p["x"])
        ys.append(p["y"])
    mg = 700.0
    x0, x1, y0, y1 = min(xs) - mg, max(xs) + mg, min(ys) - mg, max(ys) + mg      # skyltar utanför utsnittet ritas inte (de står på sida 1)
    dispW, dispH = PW - 2 * MARG - 250.0, PH - MARG - (MARG + 70) - 34
    skala = min(dispW / (x1 - x0), dispH / (y1 - y0))
    ox, oy = MARG + 12, MARG + 84
    ram = fitz.Rect(ox, oy, ox + (x1 - x0) * skala, oy + (y1 - y0) * skala)

    def pa(x, y_):
        return ox + (x - x0) * skala, oy + (y1 - y_) * skala

    tx(MARG + 8, MARG + 72, (info.get("rubrik") or "Nödbelysning") + ": belysningsstyrka på golvet i utvärderingsytan", 10, "hebo")
    for y_ in res["ytor"]:
        a1, b1 = pa(y_["rekt"][0], y_["rekt"][3])
        a2, b2 = pa(y_["rekt"][2], y_["rekt"][1])
        s.draw_rect(fitz.Rect(a1, b1, a2, b2), width=0.6, fill=(0.93, 0.93, 0.93))
        for px_, py_, e in zip(y_["px"], y_["py"], y_["e"]):
            c1, d1 = pa(px_ - 125, py_ + 125)
            c2, d2 = pa(px_ + 125, py_ - 125)
            s.draw_rect(fitz.Rect(c1, d1, c2, d2), width=0, fill=_farg_klass(_klass(e)))
    for z in res["skuggor"]:                                                    # väggar som skuggar
        a1, b1 = pa(z[0], z[3])
        a2, b2 = pa(z[2], z[1])
        s.draw_rect(fitz.Rect(a1, b1, a2, b2), width=0.4, fill=(0.62, 0.62, 0.62))
    for st in res["straak"]:
        for px_, py_, e in zip(st["px"], st["py"], st["e"]):
            a1, b1 = pa(px_ - 50, py_ + 50)
            a2, b2 = pa(px_ + 50, py_ - 50)
            s.draw_rect(fitz.Rect(a1, b1, a2, b2), width=0, fill=_farg_klass(_klass(e)))
        for r_ in st["rutor"]:                                                   # utvärderingsytans kant
            a1, b1 = pa(r_[0], r_[3])
            a2, b2 = pa(r_[2], r_[1])
            s.draw_rect(fitz.Rect(a1, b1, a2, b2), width=0.5, color=(0, 0, 0), dashes="[3 2] 0")
        pts = [pa(*p) for p in st["axel"]]
        for p, q in zip(pts, pts[1:]):
            s.draw_line(fitz.Point(*p), fitz.Point(*q), width=0.5, color=(0.3, 0.3, 0.3), dashes="[1 2] 0")
    s.draw_rect(ram, width=0.8)
    hinder, namn = [], []                                                       # symbolernas rutor, och texterna som ska placeras utan att täcka dem
    for l in res["lampor"]:
        cx, cy = pa(l["x"], l["y"])
        if not ram.contains(fitz.Point(cx, cy)):
            continue
        fylld = l["fotometri"] is not None
        s.draw_circle(fitz.Point(cx, cy), 3.4, color=(0, 0, 0), fill=(1, 1, 1) if fylld else (0.8, 0.8, 0.8), width=0.9)
        if fylld:                                                               # optikens riktning
            dx, dy = (5.5, 0) if str(l["optik"]).lower() == "x" else (0, 5.5)
            s.draw_line(fitz.Point(cx - dx, cy - dy), fitz.Point(cx + dx, cy + dy), width=1.1)
        hinder.append(fitz.Rect(cx - 6, cy - 6, cx + 6, cy + 6))
        namn.append((cx, cy, l["id"], "hebo"))
    for q in res["skyltar"]["skyltar"]:
        cx, cy = pa(q["x"], q["y"])
        if not ram.contains(fitz.Point(cx, cy)):
            continue
        s.draw_rect(fitz.Rect(cx - 3.2, cy - 3.2, cx + 3.2, cy + 3.2), width=0.9, color=(0, 0, 0), fill=(1, 1, 1))
        hinder.append(fitz.Rect(cx - 5, cy - 5, cx + 5, cy + 5))
        namn.append((cx, cy, q["id"], "hebo"))
    for n_, p in enumerate(res["punkter"], 1):
        cx, cy = pa(p["x"], p["y"])
        s.draw_polyline([fitz.Point(cx, cy - 4), fitz.Point(cx + 3.6, cy + 2.6), fitz.Point(cx - 3.6, cy + 2.6), fitz.Point(cx, cy - 4)], width=0.9, color=(0, 0, 0),
                        fill=(1, 1, 1) if p["ok"] else (0.55, 0.55, 0.55))
        hinder.append(fitz.Rect(cx - 5, cy - 5, cx + 5, cy + 4))
        namn.append((cx, cy, f"P{n_}", "helv"))
    placerade = list(hinder)
    for cx, cy, t, font in namn:                                                # varje text på första lediga plats runt sin symbol
        pt = 7.0
        w = fitz.get_text_length(t, fontname=font, fontsize=pt)
        for dx, dy in [(6, -5), (6, 11), (-w - 6, -5), (-w - 6, 11), (-w / 2, -11), (-w / 2, 17), (6, -16), (6, 22), (-w - 6, -16), (-w - 6, 22), (-w / 2, -22), (-w / 2, 28)]:
            r = fitz.Rect(cx + dx, cy + dy - pt, cx + dx + w, cy + dy + 2)
            if ram.contains(r) and not any(r.intersects(q) for q in placerade):
                placerade.append(r)
                tx(cx + dx, cy + dy, t, pt, font)
                break
        else:
            tx(cx + 6, cy - 5, t, pt, font)
    for st in res["straak"]:                                                    # stråkets namn vid axelns början
        px0, py0 = pa(*st["axel"][0])
        t = st["namn"]
        w = fitz.get_text_length(t, fontname="hebo", fontsize=7.5)
        for dx, dy in [(0, -12), (0, 22), (8, -12), (8, 22), (0, -24), (0, 34), (w * -0.5, -12), (w * -0.5, 22)]:
            r = fitz.Rect(px0 + dx, py0 + dy - 7.5, px0 + dx + w, py0 + dy + 2)
            if ram.contains(r) and not any(r.intersects(q) for q in placerade):
                placerade.append(r)
                tx(px0 + dx, py0 + dy, t, 7.5, "hebo")
                break
    mx, my = ram.x0, ram.y1 + 11                                                # måttstock 1 m
    s.draw_line(fitz.Point(mx, my), fitz.Point(mx + 1000 * skala, my), width=1.0)
    s.draw_line(fitz.Point(mx, my - 2), fitz.Point(mx, my + 2), width=1.0)
    s.draw_line(fitz.Point(mx + 1000 * skala, my - 2), fitz.Point(mx + 1000 * skala, my + 2), width=1.0)
    tx(mx + 1000 * skala + 4, my + 3, "1 m", 7.5)
    lx0 = PW - MARG - 230
    tx(lx0, MARG + 82, "Lux på golvet, direktljus", 9, "hebo")
    antal = len(BAND) - 1
    for i in range(antal):
        k = antal - 1 - i
        yy = MARG + 92 + i * 12
        s.draw_rect(fitz.Rect(lx0, yy, lx0 + 22, yy + 10), width=0.3, fill=_farg_klass(k))
        d1 = 1 if BAND[k] < 1 else 0
        tx(lx0 + 30, yy + 8, f"över {_f(BAND[k], d1)} lx" if k == antal - 1 else f"{_f(BAND[k], d1)} - {_f(BAND[k + 1], 1 if BAND[k + 1] < 1 else 0)} lx", 7.5)
    yy = MARG + 92 + antal * 12 + 10
    rader = ["Svart streckad ram: utvärderingsytan (5.1.1)", "Prickad linje: stråkets mittlinje", "Cirkel: nödljusarmatur, streck = optikens riktning", "Grå cirkel: armatur utan ljusfil",
             "Fyrkant: utrymningsskylt", "Triangel P1, P2: plats som ska belysas (grå = ingen armatur inom 2 m)", "Mörkgrått: vägg som skuggar"]
    for t in rader:
        for d in textwrap.wrap(t, 58):
            tx(lx0, yy, d, 7.5)
            yy += 9
    yy += 5
    for n_, p in enumerate(res["punkter"], 1):
        d_ = "ingen armatur" if p["avstand_mm"] is None else f"{_f(p['avstand_mm'], 0)} mm till {p['narmaste']}"
        for k_, d in enumerate(textwrap.wrap(f"P{n_} {p['namn']}: {d_}", 58)):
            tx(lx0, yy, d, 7.5)
            yy += 9
    yy += 5
    for st in res["straak"]:
        sv = min(st["bortfall"], key=lambda b: b["emin"]) if st["bortfall"] else None
        for d in textwrap.wrap(st["namn"], 52):
            tx(lx0, yy, d, 7.5, "hebo")
            yy += 9
        t_ = f"lägsta {_f(st['emin'], 2)} lx, Emax/Emin {_f(st['ud'], 1) if st['ud'] != float('inf') else '-'}" + (f"; vid bortfall av {sv['id']} {_f(sv['emin'], 2)} lx" if sv else "")
        for d in textwrap.wrap(t_, 58):
            tx(lx0, yy, d, 7.5)
            yy += 9
        yy += 3
    nota = ("Ingår inte: reflexer, trappans gånglinje, vertikal belysning, skyltens egen luminans, dörrar som skuggar. Armaturer utan ljusfil bidrar noll. "
            "Skyltar utanför utsnittet står på sida 1.")
    for k_, d in enumerate(textwrap.wrap(nota, 150)):
        tx(MARG + 8, PH - MARG - 4 + k_ * 9 - 9 * (len(textwrap.wrap(nota, 150)) - 1), d, 7.5, "helv", GRA)
