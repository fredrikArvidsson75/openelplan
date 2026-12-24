#!/usr/bin/env python3
"""Belysningsberäkning inomhus, direktljus: hallen och elrummet var för sig, med höjd per armatur ur placeringen, plus PDF med planbild.

Samma formel som ljusberakning.py (E = I(C, gamma) * cos(gamma) / d^2 per armatur, summerat och multiplicerat med underhållsfaktorn), men:
  - armaturens höjd läses per armatur: objektets h, annars typens standard i placeringens meta.hojder. Saknas båda är det ett fel (ValueError),
    ingen höjd gissas. Armaturer med olika höjd räknas i grupper.
  - elrummet (meta.rum i placeringen) är ett eget rum. Hallens yta är hallen utan elrummet, och elrummets väggar skuggar: hallens armaturer
    lyser inte in i elrummet och elrummets armaturer inte ut i hallen. Elrummet räknas för sig, med bara sina egna armaturer.
  - hallen räknas vid flera höjder (alla hallarmaturer på samma höjd) så att det syns vad ett svar om höjden flyttar.
  - elrummets höjdreferens är oavgjord (undergolv 500 mm: h mätt från plattan eller från färdigt golv), så båda redovisas.

Vad den inte räknar: reflexer (det gör ljus_reflexer.py i Radiance, en höjd för alla armaturer), portar, dörrar, fönster, kabelstegar eller något annat som
skuggar. Ljusflödet följer ljusfilen; armaturen är inte vald.


  Rumsmodellen (hallens kontur och lackbox) läses ur ljusberakning.STANDARD_MODELL. Rör ingen fil utom de som anges med --pdf och --png."""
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
import ljus_reflexer as lr  # noqa: E402  (färgskala, papper och formatering delas med hallens reflexrapport)
from ljus_fasad import _bryt  # noqa: E402

HALL_HOJDER = (5000, 6000, 6678)
BAND_LX = tuple(range(50, 451, 50))    # undre gräns per färgband; under 50 lx ritas ingen färg, 450 och över är ett band (grundskala, se bandgrans)
BAND_TAK_LX = 800                      # högsta undre bandgräns som bandgrans väljer; över den är allt ett band


def _f(v, d=0):
    return lj._f(v, d)


def lampor_med_hojd(pl, typer=lj.LAMPTYPER):
    """[{id, typ, x, y, rot, h, kalla}] för allmänarmaturerna i placeringen. h = objektets h ('objekt'), annars typens standard i
    meta.hojder ('standard'). Saknas båda: ValueError. Ingen höjd gissas."""
    std = pl.get("meta", {}).get("hojder", {})
    ut = []
    for o in pl["objekt"]:
        if o.get("typ") not in typer:
            continue
        if o.get("h"):
            h, kalla = float(o["h"]), "objekt"
        elif std.get(o["typ"]):
            h, kalla = float(std[o["typ"]]), "standard"
        else:
            raise ValueError(f"{o.get('id', o['typ'])} saknar höjd: varken h på objektet eller meta.hojder.{o['typ']}")
        ut.append({"id": o.get("id", ""), "typ": o["typ"], "x": float(o["x"]), "y": float(o["y"]), "rot": float(o.get("rot", 0)), "h": h, "kalla": kalla})
    return ut


def elrum_ur_placering(pl):
    """Elrummets meta.rum-post (kontur, undergolv, fri_hojd, hojd_anm) eller None om placeringen inget elrum har."""
    for r in pl.get("meta", {}).get("rum", []):
        if r.get("kontur") and r.get("undergolv") is not None:
            return r
    return None


def i_rum(lampa, kontur):
    return kontur[0] <= lampa["x"] <= kontur[2] and kontur[1] <= lampa["y"] <= kontur[3]


def lux_per_hojd(foto, lampor, px, py, zoner, par, arbetsplan_mm=None):
    """Underhållen belysningsstyrka (lx) i punkterna från lampor med egen höjd. Grupperar per höjd och summerar. arbetsplan_mm ersätter
    par['arbetsplan_mm'] (elrummet: arbetsplanet över plattan = arbetsplanet över färdigt golv + undergolvet)."""
    e = np.zeros(px.shape)
    for h in sorted({a["h"] for a in lampor}):
        p = {**par, "montagehojd_mm": h}
        if arbetsplan_mm is not None:
            p["arbetsplan_mm"] = arbetsplan_mm
        e += lj.lux(foto, [(a["x"], a["y"], a["rot"]) for a in lampor if a["h"] == h], px, py, zoner, p)
    return e


def _punkter(kontur, zoner, par):
    ytor = lj._fria_ytor(kontur, zoner, 0)
    px, py, yta = lj.utvarderingspunkter(kontur, zoner, ytor, par["randzon_mm"], par["rutnat_mm"])
    return px, py, ytor


def berakna(pl, modell, foto, par=None, hall_hojder=HALL_HOJDER):
    """Hallen (utan elrummet) och elrummet. Rör ingen fil. modell = rumsmodellens dict (hallens kontur och lackbox)."""
    par = {**lj.PARAMETRAR, **(par or {})}
    alla = lampor_med_hojd(pl)
    rum = elrum_ur_placering(pl)
    if rum is None:
        raise ValueError("placeringen har inget elrum i meta.rum (kontur och undergolv)")
    el = [float(v) for v in rum["kontur"]]
    ug = float(rum["undergolv"])
    hall_l = [a for a in alla if not i_rum(a, el)]
    el_l = [a for a in alla if i_rum(a, el)]
    r0 = modell["rum"][0]
    lb = [list(map(float, z["rekt"])) for z in r0.get("zoner", [])]
    zoner = lb + [el]
    px, py, ytor = _punkter(r0["kontur"], zoner, par)
    e = lux_per_hojd(foto, hall_l, px, py, zoner, par)
    hall = {"punkter": [[float(a), float(b), float(c)] for a, b, c in zip(px, py, e)], "stat": lj._stat(e), "yta_m2": px.size * par["rutnat_mm"] ** 2 / 1e6,
            "kontur": [float(v) for v in r0["kontur"]], "lackboxar": lb, "ytor": [[round(v) for v in y] for y in ytor]}
    tabell = []
    for h in hall_hojder:
        s = lj._stat(lux_per_hojd(foto, [{**a, "h": float(h)} for a in hall_l], px, py, zoner, par))
        tabell.append({"h": float(h), **s})
    ex, ey, _ = _punkter(el, [], par)
    elrum = {"kontur": el, "undergolv": ug, "antal": len(el_l), "yta_m2": ex.size * par["rutnat_mm"] ** 2 / 1e6, "ref": {}}
    for ref, arb in (("platta", par["arbetsplan_mm"] + ug), ("golv", par["arbetsplan_mm"])):
        ee = lux_per_hojd(foto, el_l, ex, ey, [], par, arb)
        elrum["ref"][ref] = {"arbetsplan_mm": arb, "stat": lj._stat(ee), "punkter": [[float(a), float(b), float(c)] for a, b, c in zip(ex, ey, ee)]}
    sym = bool(np.allclose(foto.tabell, foto.tabell[0:1], rtol=1e-6, atol=1e-6))
    return {"parametrar": par, "hall": hall, "hall_hojder": tabell, "hall_lampor": hall_l, "elrum": elrum, "elrum_lampor": el_l,
            "foto": {"namn": foto.namn, "kalla": foto.kalla, "lumen_lampor": foto.lumen_lampor, "symmetrisk": sym},
            "hojd_kalla": {"hall": sorted({a["kalla"] for a in hall_l}), "elrum": sorted({a["kalla"] for a in el_l})}}


def bandgrans(res):
    """Undre gräns per färgband för planbilden: 50 lx-steg från 50 lx. Översta bandet börjar vid högsta hela 50 lx-gränsen under det högsta
    värdet i resultatet, lägst 450 lx och högst BAND_TAK_LX, så att en nivå över 450 lx inte hamnar i ett enda band och en fördelning syns."""
    emax = max([res["hall"]["stat"]["emax"]] + [v["stat"]["emax"] for v in res["elrum"]["ref"].values()])
    return tuple(range(50, max(450, min(BAND_TAK_LX, int(emax // 50) * 50)) + 1, 50))


def _band(e, band=BAND_LX):
    """Färgbandets index: -1 under 50 lx, 0 för 50-100, ..., sista indexet för bandets övre gräns och över."""
    return np.searchsorted(np.array(band), e, side="right") - 1


def _band_text(i, band=BAND_LX):
    return f">{band[i]}" if i == len(band) - 1 else f"{band[i]}-{band[i + 1]}"


def _niva_rad(v):
    """Raden om vald luxnivå ur rumsregler.json (belysningsnivaer.vald och dess kandidatrad)."""
    return (f"Luxnivå ({v['status']}), {v['avser']}: SS-EN 12464-1:2021 rad {v['ref']} {v['benamning']}, underhållen belysningsstyrka Em "
            f"erforderlig {_f(v['em_lx_erforderlig'])} lx / anpassad {_f(v['em_lx_anpassad'])} lx, Uo {_f(v['uo'], 2)}, Ra {_f(v['ra'])}.")


def rapport_pdf(res, info, mal, png=None, extra_rader=None, littera=None):
    """Två sidor, A4 liggande: förutsättningar, höjd per armatur och resultat; planbild i färgade rutor. info = {projekt, status, ritad_av, ljusfil,
    hojd_anm: [rader om takhöjd och höjdreferens ur trädet]}. littera = {typ: littera} (Elplans littera_for), annars typens namn."""
    import pymupdf as fitz
    littera = littera or {}
    PW, PH = lr.A4L
    MARG, GRA = lr.MARG, lr.GRA
    doc = fitz.open()
    par, hall, elrum, foto = res["parametrar"], res["hall"], res["elrum"], res["foto"]
    band = bandgrans(res)

    def ny_sida(n):
        s = doc.new_page(width=PW, height=PH)

        def tx(x, y, txt, pt=9, font="helv", color=(0, 0, 0)):
            s.insert_text(fitz.Point(x, y), str(txt).replace("–", "-").replace("—", "-").replace("×", "x").replace("≥", ">="), fontsize=pt, fontname=font, color=color)

        s.draw_rect(fitz.Rect(MARG, MARG, PW - MARG, PH - MARG), width=1.0)
        tx(MARG + 8, MARG + 26, firma.KORT, 18, "hebo")
        tx(MARG + 8, MARG + 40, firma.BYRA, 8)
        tx(MARG + 200, MARG + 14, "UPPDRAG", 5.5, "helv", GRA)
        tx(MARG + 200, MARG + 30, info.get("projekt", ""), 11, "hebo")
        tx(MARG + 200, MARG + 54, "BELYSNINGSBERÄKNING INNE, HALLEN OCH ELRUMMET", 12, "hebo")
        for i, (e, v) in enumerate((("DATUM", datetime.date.today().isoformat()), ("STATUS", info.get("status", "")),
                                    ("RITAD AV", info.get("ritad_av", "")), ("BLAD", f"{n} / 2"))):
            x = PW - MARG - 4 * 90 + i * 90
            s.draw_rect(fitz.Rect(x, MARG, x + 90, MARG + 40), width=0.5)
            tx(x + 3, MARG + 8, e, 5.5, "helv", GRA)
            tx(x + 3, MARG + 24, v, 9)
        return s, tx

    # ---------------- sida 1
    s, tx = ny_sida(1)
    y = MARG + 72
    tx(MARG + 8, y, "ARMATURER OCH HÖJD", 9, "hebo")
    kol = [("Rum", MARG + 8), ("Antal", MARG + 120), ("Armaturer", MARG + 160), ("Höjd (underkant)", MARG + 470), ("Höjden kommer från", MARG + 570)]
    y += 14
    for t, x in kol:
        tx(x, y, t, 8, "hebo")
    s.draw_line(fitz.Point(MARG + 8, y + 4), fitz.Point(PW - MARG - 8, y + 4), width=0.5)
    kallor = {"standard": "standard per typ i placeringen (meta.hojder)", "objekt": "satt på armaturen (h)"}

    def lamprad(rum_namn, lampor):
        nonlocal y
        for h in sorted({a["h"] for a in lampor}):
            g = [a for a in lampor if a["h"] == h]
            for typ in sorted({a["typ"] for a in g}):
                gt = [a for a in g if a["typ"] == typ]
                y += 13
                ids = ", ".join(a["id"] for a in gt)
                tx(kol[0][1], y, rum_namn, 8.5)
                tx(kol[1][1], y, str(len(gt)), 8.5)
                tx(kol[3][1], y, f"{_f(h)} mm", 8.5)
                tx(kol[4][1], y, kallor[gt[0]["kalla"]], 7.5)
                for k, d in enumerate(_bryt(f"{littera.get(typ, typ)}: {ids}", 80)):
                    if k:
                        y += 9
                    tx(kol[2][1], y, d, 7.5)

    lamprad("Hallen", res["hall_lampor"])
    lamprad("Elrummet", res["elrum_lampor"])
    y += 22
    rader = [info["armatur_rad"] if info.get("armatur_rad")
             else f"Armatur: {foto['namn']}, {_f(foto['lumen_lampor'])} lm per armatur, fotometri ur {foto['kalla']}. Ingen armatur är vald: ljusfilen är en platshållare.",
             "Armaturens riktning påverkar inte direktljuset: fördelningen är lika i alla C-plan." if foto["symmetrisk"]
             else "Armaturens riktning: C-planet för längdaxeln antas vara C" + _f(par["langdaxel_c"]) + " (inte kontrollerat mot filen).",
             f"Beräkningsplan {_f(par['arbetsplan_mm'])} mm över golv, underhållsfaktor {_f(par['underhallsfaktor'], 2)}, rutnät {_f(par['rutnat_mm'])} mm, "
             f"randzon {_f(par['randzon_mm'])} mm mot väggar, lackbox och elrum. Direktljus: reflexer ingår inte.",
             f"Hallen: {_f(hall['yta_m2'], 1)} m2, {_f(len(hall['punkter']))} punkter, utan lackboxen (x {_f(hall['lackboxar'][0][0] / 1000, 1)} till "
             f"{_f(hall['lackboxar'][0][2] / 1000, 1)} m, y {_f(hall['lackboxar'][0][1] / 1000, 1)} till {_f(hall['lackboxar'][0][3] / 1000, 1)} m) och utan elrummet.",
             f"Elrummet: x {_f(elrum['kontur'][0] / 1000, 1)} till {_f(elrum['kontur'][2] / 1000, 1)} m, y {_f(elrum['kontur'][1] / 1000, 1)} till "
             f"{_f(elrum['kontur'][3] / 1000, 1)} m (mått antagna), {_f(elrum['yta_m2'], 1)} m2 inom randzonen. Undergolv {_f(elrum['undergolv'])} mm.",
             "Lackboxen och elrummet skuggar: ljus som skulle passera genom dem räknas som noll, och hallens armaturer lyser inte in i elrummet.",
             "Portar, dörrar, fönster, kabelstegar och fordon ingår inte. Kravrader (SS-EN 12464-1) är inte med: ingen luxnivå är vald."
             if not info.get("vald_niva") else "Portar, dörrar, fönster, kabelstegar och fordon ingår inte.",
             _niva_rad(info["vald_niva"]) if info.get("vald_niva") else ""]
    rader = [r for r in rader if r]
    rader += list(info.get("hojd_anm", [])) + list(extra_rader or [])
    for r in rader:
        for d in _bryt(r, 150):
            y += 12
            tx(MARG + 8, y, d, 8.5)
    y += 20
    tx(MARG + 8, y, "RESULTAT, UNDERHÅLLEN BELYSNINGSSTYRKA PÅ BERÄKNINGSPLANET", 9, "hebo")
    kol2 = [("", MARG + 8), ("Em lx", MARG + 430), ("Emin lx", MARG + 490), ("Emax lx", MARG + 560), ("Uo", MARG + 630), ("Yta m2", MARG + 680)]
    y += 14
    for t, x in kol2:
        tx(x, y, t, 8, "hebo")
    s.draw_line(fitz.Point(MARG + 8, y + 4), fitz.Point(PW - MARG - 8, y + 4), width=0.5)

    def rad_tal(namn, st, yta, fet=False):
        nonlocal y
        y += 13
        for (_, x), v in zip(kol2, (namn, _f(st["em"]), _f(st["emin"]), _f(st["emax"]), _f(st["uo"], 2), _f(yta, 1))):
            tx(x, y, v, 8.5, "hebo" if fet else "helv")

    plan_h = sorted({a["h"] for a in res["hall_lampor"]})
    plan_txt = " / ".join(_f(h) for h in plan_h)
    n_h = len(res["hall_lampor"])
    i_tab = len(plan_h) == 1 and any(t["h"] == plan_h[0] for t in res["hall_hojder"])
    if not i_tab:
        rad_tal(f"Hallen, {n_h} armaturer, höjd enligt planen ({plan_txt} mm)", hall["stat"], hall["yta_m2"], True)
    for t in res["hall_hojder"]:
        planens = i_tab and t["h"] == plan_h[0]
        rad_tal(f"Hallen, alla {n_h} armaturer på {_f(t['h'])} mm" + (" (höjd enligt planen)" if planens else ""), t, hall["yta_m2"], planens)
    for ref, txt in (("platta", f"höjden mätt från plattan (beräkningsplan {_f(elrum['ref']['platta']['arbetsplan_mm'])} mm över plattan)"),
                     ("golv", f"höjden mätt från färdigt golv (beräkningsplan {_f(elrum['ref']['golv']['arbetsplan_mm'])} mm)")):
        rad_tal(f"Elrummet, {elrum['antal']} armaturer, {txt}", elrum["ref"][ref]["stat"], elrum["yta_m2"], ref == "platta")
    tx(MARG + 8, PH - MARG - 10, "Em = medelvärde, Emin = lägsta punkten, Emax = högsta punkten, Uo = Emin / Em, över beräkningsytan. Planbilden på blad 2 visar elrummet mätt från plattan.", 7, "helv", GRA)

    # ---------------- sida 2: planbild
    s, tx = ny_sida(2)
    kx0, ky0, kx1, ky1 = hall["kontur"]
    panel = 250.0
    dispW, dispH = PW - 2 * MARG - panel - 24.0, PH - MARG - (MARG + 78) - 28
    skala = min(dispW / (kx1 - kx0), dispH / (ky1 - ky0))
    ox, oy = MARG + 14, MARG + 78

    def pa(x, y_):
        return ox + (x - kx0) * skala, oy + (ky1 - y_) * skala

    ax, ay = pa(kx0, ky1)
    s.draw_rect(fitz.Rect(ax, ay, ax + (kx1 - kx0) * skala, ay + (ky1 - ky0) * skala), width=0.8, fill=(0.93, 0.93, 0.93))
    steg = par["rutnat_mm"]

    def rutor(punkter):
        for x, y_, e in punkter:
            b = int(_band(np.array([e]), band)[0])
            if b < 0:
                continue
            a1, b1 = pa(x - steg / 2, y_ + steg / 2)
            a2, b2 = pa(x + steg / 2, y_ - steg / 2)
            s.draw_rect(fitz.Rect(a1, b1, a2, b2), width=0, fill=lr._farg((b + 0.5) / len(band)))

    rutor(hall["punkter"])
    rutor(elrum["ref"]["platta"]["punkter"])
    for z in hall["lackboxar"]:
        a1, b1 = pa(z[0], z[3])
        a2, b2 = pa(z[2], z[1])
        s.draw_rect(fitz.Rect(a1, b1, a2, b2), width=0.8, fill=(0.62, 0.62, 0.62))
        tx((a1 + a2) / 2 - 28, (b1 + b2) / 2, "Lackbox", 9, "hebo", (1, 1, 1))
    el = elrum["kontur"]
    a1, b1 = pa(el[0], el[3])
    a2, b2 = pa(el[2], el[1])
    s.draw_rect(fitz.Rect(a1, b1, a2, b2), width=1.3, color=(0.1, 0.1, 0.1))
    tx(a2 + 4, (b1 + b2) / 2, "Elrum", 8.5, "hebo")
    for a in res["hall_lampor"]:
        cx, cy = pa(a["x"], a["y"])
        s.draw_circle(fitz.Point(cx, cy), 2.8, color=(0, 0, 0), fill=(1, 1, 1), width=0.6)
    for a in res["elrum_lampor"]:
        cx, cy = pa(a["x"], a["y"])
        s.draw_circle(fitz.Point(cx, cy), 3.6, color=(0, 0, 0), fill=(1, 1, 1), width=0.9)
        s.draw_circle(fitz.Point(cx, cy), 1.4, color=(0, 0, 0), fill=(0, 0, 0), width=0.3)
    s.draw_rect(fitz.Rect(ax, ay, ax + (kx1 - kx0) * skala, ay + (ky1 - ky0) * skala), width=1.0)
    mx, my = ax, ay + (ky1 - ky0) * skala + 11
    s.draw_line(fitz.Point(mx, my), fitz.Point(mx + 5000 * skala, my), width=1.0)
    tx(mx + 5000 * skala + 4, my + 3, "5 m", 7.5)
    tx(ox, oy - 9, "Hallen och elrummet, lux på beräkningsplanet (underhållen), direktljus.", 8)
    lx0 = PW - MARG - panel + 4
    tx(lx0, MARG + 82, "Lux på beräkningsplanet, underhållen", 9, "hebo")
    yy = MARG + 94
    for i in range(len(band) - 1, -1, -1):
        s.draw_rect(fitz.Rect(lx0, yy, lx0 + 22, yy + 12), width=0.3, fill=lr._farg((i + 0.5) / len(band)))
        tx(lx0 + 30, yy + 9.5, f"{_band_text(i, band)} lx", 8.5)
        yy += 15
    s.draw_rect(fitz.Rect(lx0, yy, lx0 + 22, yy + 12), width=0.3, fill=(0.93, 0.93, 0.93))
    tx(lx0 + 30, yy + 9.5, f"under {band[0]} lx: ingen färg", 8.5)
    yy += 26
    s.draw_circle(fitz.Point(lx0 + 8, yy), 2.8, color=(0, 0, 0), fill=(1, 1, 1), width=0.6)
    tx(lx0 + 20, yy + 3, f"Hallen: {len(res['hall_lampor'])} armaturer, {plan_txt} mm", 8)
    yy += 13
    s.draw_circle(fitz.Point(lx0 + 8, yy), 3.6, color=(0, 0, 0), fill=(1, 1, 1), width=0.9)
    s.draw_circle(fitz.Point(lx0 + 8, yy), 1.4, color=(0, 0, 0), fill=(0, 0, 0), width=0.3)
    el_h = " / ".join(_f(h) for h in sorted({a["h"] for a in res["elrum_lampor"]}))
    tx(lx0 + 20, yy + 3, f"Elrummet: {len(res['elrum_lampor'])} armaturer, {el_h} mm", 8)
    yy += 22
    for t in (f"Hallen: Em {_f(hall['stat']['em'])} lx, Emin {_f(hall['stat']['emin'])} lx, Uo {_f(hall['stat']['uo'], 2)}",
              f"Elrummet (från plattan): Em {_f(elrum['ref']['platta']['stat']['em'])} lx, Emin {_f(elrum['ref']['platta']['stat']['emin'])} lx, "
              f"Uo {_f(elrum['ref']['platta']['stat']['uo'], 2)}",
              "Ljust grått: randzon och ytor utan beräkningspunkter", "Reflexer, portar, dörrar, fönster och kabelstegar ingår inte."):
        for d in _bryt(t, 44):
            tx(lx0, yy, d, 7.8)
            yy += 11
    mal = Path(mal)
    mal.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(mal))
    if png:
        doc[1].get_pixmap(dpi=150).save(str(png))
    return mal


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--placering", required=True)
    ap.add_argument("--ldt", required=True, help="armaturens ljusfil (Eulumdat)")
    ap.add_argument("--modell", default=lj.STANDARD_MODELL, help="rumsmodellen (hallens kontur och lackbox)")
    ap.add_argument("--regler", default=lj.STANDARD_REGLER, help="rumsregler.json: vald luxnivå (belysningsnivaer.vald) skrivs på blad 1")
    ap.add_argument("--hall-hojder", default=",".join(str(h) for h in HALL_HOJDER), help="höjder i mm för hallens känslighetstabell")
    ap.add_argument("--anm", action="append", default=[], help="en extra rad under förutsättningarna på blad 1")
    ap.add_argument("--armatur-rad", default="", help="ersätter raden om armaturen på blad 1 (annars: ljusfilens namn och *Ingen armatur är vald: ljusfilen är en platshållare*)")
    ap.add_argument("--projekt", default="")
    ap.add_argument("--status", default="", help="grundvärde: status i placeringens meta")
    ap.add_argument("--ritad-av", default="", help="grundvärde: ritad_av i placeringens meta")
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--png")
    a = ap.parse_args()
    pl = json.loads(Path(a.placering).read_text(encoding="utf-8"))
    modell = json.loads(Path(a.modell).read_text(encoding="utf-8"))
    foto = lj.las_ldt(a.ldt)
    res = berakna(pl, modell, foto, None, tuple(int(v) for v in a.hall_hojder.split(",")))
    meta = pl.get("meta", {})
    rum = elrum_ur_placering(pl)
    info = {"projekt": a.projekt, "status": a.status or meta.get("status", ""), "ritad_av": a.ritad_av or meta.get("ritad_av", ""),
            "armatur_rad": a.armatur_rad,
            "hojd_anm": ([f"Elrummet, ur placeringen: {rum['hojd_anm']}"] if rum.get("hojd_anm") else [])}
    nv = json.loads(Path(a.regler).read_text(encoding="utf-8"))["belysningsnivaer"]
    if nv.get("vald"):
        k = next(k for k in nv["kandidater"] if k["ref"] == nv["vald"]["ref"])
        info["vald_niva"] = {**k, "status": nv["vald"]["status"], "avser": nv["vald"]["avser"]}
    try:
        import elplan
        littera = elplan.littera_alla(pl)
    except Exception:
        littera = {}
    ut = rapport_pdf(res, info, a.pdf, a.png, a.anm, littera)
    h = res["hall"]["stat"]
    print(f"Hallen {len(res['hall_lampor'])} armaturer: Em {h['em']:.0f} lx, Emin {h['emin']:.0f} lx, Uo {h['uo']:.2f}")
    for ref, v in res["elrum"]["ref"].items():
        print(f"Elrummet {res['elrum']['antal']} armaturer, h från {ref}: Em {v['stat']['em']:.0f} lx, Emin {v['stat']['emin']:.0f} lx, Uo {v['stat']['uo']:.2f}")
    print("PDF:", ut)


if __name__ == "__main__":
    main()
