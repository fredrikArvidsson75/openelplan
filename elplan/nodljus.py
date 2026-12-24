# -*- coding: utf-8 -*-
"""Nödbelysning på utrymningsväg, platser som ska belysas och utrymningsskyltar (SS-EN 1838:2025, BFS 2024:7).

Motorn ger tal och behöver ingen PDF; planbilden (`nodljus_bild.py`) är en renderare ovanpå. Samma fotometri och formel som
`ljusberakning.lux` (direktljus, underhållsfaktor, skuggning mot rektanglar), men på golvnivå och med utrymningsvägens
utvärderingsyta enligt kl. 5.1.1.

 Talen ur standarden står i `rumsregler.json` → `nodljus`, på ett ställe.

    from nodljus import berakna, text
    res = berakna(placering, projektfilens_nodljus)
    print(text(res))

Vad som räknas (varje punkt har källa i rumsregler.json):
  - stråk: belysningsstyrka på golvet i utvärderingsytan (mittersta halvan av en väg som är högst 2 m bred, annars utan 0,5 m kant), lägsta
    värde, Emax/Emin, andel under 1 lx (5.1.1, 5.1.2);
  - bortfall: samma sak med varje armatur bortkopplad för sig, för 5.1.8. 

Räknas inte (redovisas i varje rapport): reflexer, trappors gånglinje (5 lx), vertikal belysning (brandutrustning, centraler, första hjälpen),
skyltens egen belysning, armaturer utan ljusfil (varnas, bidrar noll), skyltens riktning (enkel- eller dubbelsidig), dörrar och öppningar som skuggor."""
import json
import math
import os
import sys

import numpy as np

HER = os.path.dirname(os.path.abspath(__file__))
if HER not in sys.path:
    sys.path.insert(0, HER)
import ljusberakning as lj  # noqa: E402

REGLER_FIL = os.path.join(HER, "rumsregler.json")
STEG_MM = 100.0                 # punktavstånd i utvärderingsytan
AXEL_STEG_MM = 250.0            # provtagning längs stråkets mittlinje för skyltarnas sikt
NOD_TYPER = ("nodbel", "nodbel_vagg")
SKYLT_TYP = "skylt"
_CACHE_FOTO = {}


# --------------------------------------------------------------------------------------------------------------------
# Regler och fotometri
# --------------------------------------------------------------------------------------------------------------------
def las_regler(fil=None):
    """Talen ur rumsregler.json → nodljus som en platt ordbok {nyckel: värde} plus källor."""
    with open(fil or REGLER_FIL, encoding="utf-8") as f:
        r = json.load(f)["nodljus"]
    v = {k: (x["varde"] if isinstance(x, dict) and "varde" in x else x) for k, x in r.items() if not k.startswith("_")}
    v["_kallor"] = {k: x.get("kalla", "") for k, x in r.items() if isinstance(x, dict)}
    v["_status"] = {k: x.get("status", "") for k, x in r.items() if isinstance(x, dict)}
    return v


def _sok_fil(sokvag, extra=()):
    for bas in (*extra, HER):
        k = os.path.join(str(bas), sokvag)
        if os.path.exists(k):
            return k
    return None


def _foto(typ_cfg, extra=()):
    """Fotometrin för en armaturtyp ur `typer[typ]` i projektets nodljus-post, eller None när ljusfil saknas."""
    sokvag = (typ_cfg or {}).get("ldt")
    if not sokvag:
        return None
    k = _sok_fil(sokvag, extra)
    if k is None:
        return None
    nyckel = (k, os.path.getmtime(k))
    if nyckel not in _CACHE_FOTO:
        _CACHE_FOTO[nyckel] = lj.las_ies(k) if k.lower().endswith(".ies") else lj.las_ldt(k)
    return _CACHE_FOTO[nyckel]


def imax_60_90(foto):
    """Största ljusstyrka (cd) i zonen 60°-90° från lodlinjen, alla C-plan (kl. 5.1.3)."""
    return float(foto.tabell[:, foto.g >= 60.0].max())


def blandningsgrans(h_mm, regler):
    """Gränsen i tabell 3 (cd) för montagehöjden h (mm): h < 2 500 → 500, 2 500 ≤ h < 3 000 → 900 osv."""
    for r in regler["blandning_tabell3"]["rader"]:
        if h_mm < r["h_under_mm"]:
            return r["cd"]
    return regler["blandning_tabell3"]["rader"][-1]["cd"]


# --------------------------------------------------------------------------------------------------------------------
# Geometri
# --------------------------------------------------------------------------------------------------------------------
def utvarderingsband_mm(bredd_mm, regler):
    """Bredden på den yta som utvärderas (kl. 5.1.1): mittersta halvan av en väg som är högst 2 m bred, annars bredden minus 0,5 m kant på var sida."""
    if bredd_mm <= regler["smal_vag_mm"]:
        return bredd_mm * regler["smal_vag_andel"]
    return bredd_mm - 2 * regler["kant_mm"]


def _delar(axel):
    """Axelns sträckor (p, q) och deras riktning 'x' eller 'y'. Sneda sträckor stöds inte."""
    ut = []
    for p, q in zip(axel, axel[1:]):
        dx, dy = q[0] - p[0], q[1] - p[1]
        if abs(dy) < 0.5 and abs(dx) >= 0.5:
            ut.append((p, q, "x"))
        elif abs(dx) < 0.5 and abs(dy) >= 0.5:
            ut.append((p, q, "y"))
        else:
            raise ValueError(f"stråkets axel måste vara vågrät eller lodrät (sträckan {p} till {q})")
    return ut


def band_rutor(axel, bredd_mm, regler):
    """Rektanglarna [x0, y0, x1, y1] som utgör utvärderingsytan längs axeln."""
    band = utvarderingsband_mm(bredd_mm, regler)
    rutor = []
    for p, q, rikt in _delar(axel):
        if rikt == "x":
            rutor.append([min(p[0], q[0]), p[1] - band / 2, max(p[0], q[0]), p[1] + band / 2])
        else:
            rutor.append([p[0] - band / 2, min(p[1], q[1]), p[0] + band / 2, max(p[1], q[1])])
    return rutor, band


def rutnat(rutor, steg=STEG_MM):
    """Punkter (x, y) mitt i rutor på `steg` mm över rektanglarna; en punkt som ligger i flera rektanglar räknas en gång."""
    pts = {}
    for r in rutor:
        nx, ny = max(1, round((r[2] - r[0]) / steg)), max(1, round((r[3] - r[1]) / steg))
        xs = r[0] + (np.arange(nx) + 0.5) * (r[2] - r[0]) / nx
        ys = r[1] + (np.arange(ny) + 0.5) * (r[3] - r[1]) / ny
        for x in xs:
            for y in ys:
                pts[(round(float(x), 1), round(float(y), 1))] = True
    if not pts:
        return np.zeros(0), np.zeros(0)
    a = np.array(list(pts.keys()))
    return a[:, 0], a[:, 1]


def _avstand_sträcka(x, y, p, q):
    """Kortaste avstånd (mm) från (x, y) till sträckan p-q."""
    vx, vy = q[0] - p[0], q[1] - p[1]
    l2 = vx * vx + vy * vy
    t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((x - p[0]) * vx + (y - p[1]) * vy) / l2))
    return math.hypot(x - (p[0] + t * vx), y - (p[1] + t * vy))


# --------------------------------------------------------------------------------------------------------------------
# Armaturer
# --------------------------------------------------------------------------------------------------------------------
def optik_rot(optik):
    """Optikens riktning som rot i ljusberakning.lux (langdaxel_c 0): 'x' = längs x-axeln, 'y' = längs y-axeln, eller ett tal i grader."""
    if optik in ("x", "X"):
        return 0.0
    if optik in ("y", "Y"):
        return 90.0
    return float(optik)


def armaturer(pl, cfg, extra=(), over=None, littera=None):
    """Nödbelysningsarmaturerna ur placeringen som {id, littera, typ, x, y, h, optik, optik_kalla, foto, fak, fabrikat}. Armaturer utan ljusfil får foto None.
    `over` = {"lumen": lm per armatur, "flytta": {id: (x, y)}, "lagg_till": [{"x", "y", "optik", "typ"}]} för vad-händer-om.
    `littera` = {typ: littera} (Elplans `littera_alla`)."""
    over = over or {}
    littera = littera or {}
    typer = cfg.get("typer", {})
    axlar = [(d, s["bredd_mm"]) for s in cfg.get("straak", []) for d in _delar(s["axel"])]
    valda = cfg.get("optik", {}) or {}
    ut = []
    objekt = [o for o in pl.get("objekt", []) if o.get("typ") in NOD_TYPER and not o.get("dold")]
    for k, t in enumerate(over.get("lagg_till", []), 1):
        objekt.append({"typ": t.get("typ", "nodbel"), "id": f"NY-{k}", "x": t["x"], "y": t["y"], "optik": t.get("optik")})
    for o in objekt:
        tc = typer.get(o["typ"], {})
        x, y = (over.get("flytta", {}).get(o["id"]) or (o["x"], o["y"]))
        foto = _foto(tc, extra)
        h = o.get("h") or tc.get("montagehojd_mm") or cfg.get("montagehojd_mm")
        if o.get("optik") is not None:
            optik, kalla = o["optik"], "tillagd i vad-händer-om"
        elif o["id"] in valda:
            optik, kalla = valda[o["id"]], "angiven i projektfilen"
        else:                                                                       # längs närmaste sträcka av ett stråk
            best = min(((_avstand_sträcka(x, y, p, q), rikt) for (p, q, rikt), _b in axlar), default=(0, "x"))
            optik, kalla = best[1], "antagen: längs närmaste stråk"
        lumen = over.get("lumen") or tc.get("lumen_nod")
        ut.append({"id": o["id"], "littera": littera.get(o["typ"], o.get("littera", "")), "typ": o["typ"], "x": float(x), "y": float(y), "h": h, "optik": optik, "optik_kalla": kalla,
                   "foto": foto, "fak": (lumen / foto.lumen_lampor) if (foto and lumen) else 1.0, "lumen": lumen or (foto.lumen_lampor if foto else None),
                   "fabrikat": tc.get("fabrikat", "")})
    return ut


def belysning(lampor, px, py, zoner, uf, utan=None):
    """Belysningsstyrka (lx) på golvet i punkterna från alla armaturer med ljusfil utom indexet `utan`. Armaturer utan ljusfil bidrar noll."""
    e = np.zeros(px.shape)
    for i, l in enumerate(lampor):
        if i == utan or l["foto"] is None or not l["h"]:
            continue
        par = {"montagehojd_mm": l["h"], "arbetsplan_mm": 0.0, "underhallsfaktor": uf, "langdaxel_c": 0.0}
        e += l["fak"] * lj.lux(l["foto"], [(l["x"], l["y"], optik_rot(l["optik"]))], px, py, zoner, par)
    return e


# --------------------------------------------------------------------------------------------------------------------
# Delberäkningar
# --------------------------------------------------------------------------------------------------------------------
def _stat(e):
    if e.size == 0:
        return {"punkter": 0, "emin": 0.0, "emax": 0.0, "em": 0.0, "ud": float("inf"), "under_1": 0.0}
    emin, emax = float(e.min()), float(e.max())
    return {"punkter": int(e.size), "emin": emin, "emax": emax, "em": float(e.mean()), "ud": (emax / emin) if emin > 0 else float("inf"),
            "under_1": float((e < 1.0).mean())}


def straak_resultat(s, lampor, zoner, uf, regler):
    rutor, band = band_rutor(s["axel"], s["bredd_mm"], regler)
    px, py = rutnat(rutor)
    e = belysning(lampor, px, py, zoner, uf)
    st = _stat(e)
    i = int(np.argmin(e)) if e.size else 0
    bortfall = []
    for j, l in enumerate(lampor):
        if l["foto"] is None:
            continue
        ej = belysning(lampor, px, py, zoner, uf, utan=j)
        sj = _stat(ej)
        bortfall.append({"id": l["id"], "littera": l["littera"], "emin": sj["emin"], "under_1": sj["under_1"],
                         "pos": [float(px[int(np.argmin(ej))]), float(py[int(np.argmin(ej))])] if ej.size else None})
    langd = sum(math.hypot(q[0] - p[0], q[1] - p[1]) for p, q, _r in _delar(s["axel"]))
    return {"namn": s["namn"], "anm": s.get("anm", ""), "bredd_mm": s["bredd_mm"], "band_mm": band, "axel": s["axel"], "rutor": rutor, "langd_mm": langd,
            "px": px, "py": py, "e": e, **st, "emin_pos": [float(px[i]), float(py[i])] if e.size else None, "bortfall": bortfall,
            "ok_lx": st["emin"] >= regler["vag_lx_min"], "ok_ud": st["ud"] <= regler["ud_max"]}


def punkt_resultat(p, lampor_alla, regler):
    """Närmaste nödbelysningsarmatur (med eller utan ljusfil) och avståndet horisontellt mot gränsen i kl. 4.2."""
    b = min(((math.hypot(l["x"] - p["x"], l["y"] - p["y"]), l) for l in lampor_alla), key=lambda t: t[0], default=(None, None))
    d = b[0]
    return {"id": p.get("id", ""), "namn": p["namn"], "typ": p["typ"], "x": p["x"], "y": p["y"], "narmaste": b[1]["id"] if b[1] else None,
            "littera": b[1]["littera"] if b[1] else "", "avstand_mm": d, "ok": d is not None and d <= regler["nara_mm"],
            "klausul": KLAUSUL.get(p["typ"], "4.2"), "anm": p.get("anm", "")}


KLAUSUL = {"utgang": "4.2 a", "trappa": "4.2 b", "nivaskillnad": "4.2 c", "riktningsandring": "4.2 d", "korsning": "4.2 e", "utomhus": "4.2 f",
           "forstahjalp": "4.2 g", "brandutrustning": "4.2 h", "hiss": "4.2 j, k"}


def _skuggar(x0, y0, x1, y1, zoner):
    """Sant om sträckan (x0, y0)-(x1, y1) går genom någon av rektanglarna."""
    a, b = np.array([x0]), np.array([y0])
    c, d = np.array([x1]), np.array([y1])
    return any(bool(lj._korsar(a, b, c, d, [z[0] + 1, z[1] + 1, z[2] - 1, z[3] - 1])[0]) for z in zoner)


def skylt_resultat(cfg, pl, zoner, regler, over=None, littera=None):
    """Skyltarnas sikt: varje provpunkt på stråkens mittlinjer ska ses från minst en skylt inom läsavståndet utan en vägg emellan."""
    over = over or {}
    littera = littera or {}
    tc = cfg.get("typer", {}).get(SKYLT_TYP, {})
    las = tc.get("lasavstand_mm")
    skyltar = []
    for o in pl.get("objekt", []):
        if o.get("typ") == SKYLT_TYP and not o.get("dold"):
            x, y = over.get("flytta", {}).get(o["id"]) or (o["x"], o["y"])
            skyltar.append({"id": o["id"], "littera": littera.get(SKYLT_TYP, o.get("littera", "")), "x": float(x), "y": float(y), "h": o.get("h") or tc.get("montagehojd_mm")})
    lo, hi = regler["skylt_hojd_mm"]
    for s in skyltar:
        s["hojd_ok"] = None if s["h"] is None else (lo <= s["h"] <= hi)
    straak = []
    for st in cfg.get("straak", []):
        if not las or not skyltar:
            straak.append({"namn": st["namn"], "provtagna": 0, "osedda": [], "kontrollerad": False})
            continue
        pos, osedda, kum = [], [], 0.0
        for p, q, _r in _delar(st["axel"]):
            n = max(1, int(round(math.hypot(q[0] - p[0], q[1] - p[1]) / AXEL_STEG_MM)))
            for k in range(n + 1):
                pos.append((p[0] + (q[0] - p[0]) * k / n, p[1] + (q[1] - p[1]) * k / n, kum + math.hypot(q[0] - p[0], q[1] - p[1]) * k / n))
            kum += math.hypot(q[0] - p[0], q[1] - p[1])
        for x, y, s_ in pos:
            ses = any(math.hypot(s["x"] - x, s["y"] - y) <= las and not _skuggar(x, y, s["x"], s["y"], zoner) for s in skyltar)
            if not ses:
                osedda.append((x, y, s_))
        # sammanhängande intervall längs axeln
        iv, start, sista = [], None, None
        for x, y, s_ in osedda:
            if start is None:
                start = sista = (x, y, s_)
            elif s_ - sista[2] <= AXEL_STEG_MM * 1.6:
                sista = (x, y, s_)
            else:
                iv.append((start, sista))
                start = sista = (x, y, s_)
        if start is not None:
            iv.append((start, sista))
        straak.append({"namn": st["namn"], "provtagna": len(pos), "osedda": [{"fran": [a[0], a[1]], "till": [b[0], b[1]], "langd_mm": b[2] - a[2] + AXEL_STEG_MM} for a, b in iv],
                       "kontrollerad": True})
    return {"skyltar": skyltar, "lasavstand_mm": las, "straak": straak}


def yta_resultat(y, lampor, zoner, uf, regler):
    """Elrum eller öppen yta: lägsta belysningsstyrka på golvet, 0,5 m kant utesluten (kl. 5.4.3 och 5.2.1)."""
    r = y["rekt"]
    k = regler["kant_mm"]
    px, py = rutnat([[r[0] + k, r[1] + k, r[2] - k, r[3] - k]], 250.0)
    e = belysning(lampor, px, py, zoner, uf)
    krav = regler["elrum_lx_min"] if y.get("typ", "elrum") == "elrum" else regler["oppen_yta_lx_min"]
    st = _stat(e)
    return {"namn": y["namn"], "typ": y.get("typ", "elrum"), "rekt": r, "krav_lx": krav, "klausul": "5.4.3" if y.get("typ", "elrum") == "elrum" else "5.2.1",
            "px": px, "py": py, "e": e, **st, "ok": st["emin"] >= krav, "anm": y.get("anm", "")}


# --------------------------------------------------------------------------------------------------------------------
# Behov: hur många armaturer krävs på en rak sträcka
# --------------------------------------------------------------------------------------------------------------------
def behov_rak(foto, h_mm, fak, langd_mm, bredd_mm, regler, uf, max_n=60):
    """Minsta antal armaturer av typen på en rak sträcka (längd, bredd) med optiken längs sträckan, jämnt fördelade med halv delning mot
    ändarna, så att 5.1.1 och 5.1.2 uppfylls. Ger även lägsta värde efter bortfall av en armatur som upplysning (5.1.8 anger inget tal). Hörn och korsningar där annan belysning hjälper
    till räknas inte, och armaturen antas sitta på mittlinjen."""
    band = utvarderingsband_mm(bredd_mm, regler)
    px, py = rutnat([[0.0, -band / 2, langd_mm, band / 2]])
    par = {"montagehojd_mm": h_mm, "arbetsplan_mm": 0.0, "underhallsfaktor": uf, "langdaxel_c": 0.0}

    def e_med(xs, utan=None):
        e = np.zeros(px.shape)
        for i, x in enumerate(xs):
            if i != utan:
                e += fak * lj.lux(foto, [(x, 0.0, 0.0)], px, py, [], par)
        return e
    for n in range(1, max_n + 1):
        xs = [(i + 0.5) * langd_mm / n for i in range(n)]
        e = e_med(xs)
        st = _stat(e)
        if not (st["emin"] >= regler["vag_lx_min"] and st["ud"] <= regler["ud_max"]):
            continue
        bmin = min(float(e_med(xs, utan=j).min()) for j in range(n)) if n > 1 else 0.0
        return {"antal": n, "delning_mm": langd_mm / n, "emin": st["emin"], "ud": st["ud"], "bortfall_emin": bmin}
    return {"antal": None, "delning_mm": None, "emin": None, "ud": None, "bortfall_emin": None}


# --------------------------------------------------------------------------------------------------------------------
# Hela beräkningen
# --------------------------------------------------------------------------------------------------------------------
def berakna(pl, cfg, over=None, med_behov=True, extra=(), regler=None, littera=None):
    """Hela nödljusberäkningen för en placering. Ger ett resultatträd (se `text`) och en lista `varningar` med fynd. Rör ingen fil."""
    regler = regler or las_regler()
    over = over or {}
    uf = float(cfg.get("underhallsfaktor", 0.8))
    zoner = [list(z) for z in cfg.get("skuggor", [])]
    lampor = armaturer(pl, cfg, extra, over, littera)
    saknar = sorted({(l["typ"], l["littera"]) for l in lampor if l["foto"] is None})
    res = {"underhallsfaktor": uf, "regler": {k: v for k, v in regler.items() if not k.startswith("_")}, "kallor": regler["_kallor"], "status": regler["_status"],
           "lampor": [{k: v for k, v in l.items() if k != "foto"} | {"fotometri": l["foto"].namn if l["foto"] else None} for l in lampor],
           "straak": [straak_resultat(s, lampor, zoner, uf, regler) for s in cfg.get("straak", [])],
           "punkter": [punkt_resultat(p, lampor, regler) for p in cfg.get("punkter", [])],
           "ytor": [yta_resultat(y, lampor, zoner, uf, regler) for y in cfg.get("ytor", [])],
           "skyltar": skylt_resultat(cfg, pl, zoner, regler, over, littera), "skuggor": zoner, "oppet": cfg.get("oppet", []), "saknar_ljusfil": [list(t) for t in saknar], "bländning": [], "behov": []}
    for typ in {l["typ"] for l in lampor if l["foto"] is not None}:
        l0 = next(l for l in lampor if l["typ"] == typ and l["foto"] is not None)
        i = imax_60_90(l0["foto"]) * l0["fak"]
        res["bländning"].append({"typ": typ, "fabrikat": l0["fabrikat"], "imax_cd": i, "h_mm": l0["h"], "grans_cd": blandningsgrans(l0["h"], regler) if l0["h"] else None,
                                 "ok": (l0["h"] is not None and i <= blandningsgrans(l0["h"], regler))})
    if med_behov:
        typ = next((t for t in ("nodbel",) if any(l["typ"] == t and l["foto"] for l in lampor)), None)
        if typ:
            l0 = next(l for l in lampor if l["typ"] == typ and l["foto"] is not None)
            for s in cfg.get("straak", []):
                for p, q, rikt in _delar(s["axel"]):
                    langd = math.hypot(q[0] - p[0], q[1] - p[1])
                    b = behov_rak(l0["foto"], l0["h"], l0["fak"], langd, s["bredd_mm"], regler, uf)
                    placerade = sum(1 for l in lampor if l["typ"] == typ and l["foto"] is not None and _avstand_sträcka(l["x"], l["y"], p, q) <= s["bredd_mm"] / 2)
                    res["behov"].append({"straak": s["namn"], "fran": p, "till": q, "langd_mm": langd, "bredd_mm": s["bredd_mm"], "typ": typ, "fabrikat": l0["fabrikat"], "placerade": placerade, **b})
    res["varningar"] = _varningar(res, cfg, regler)
    return res


def _fm(v, d=2):
    return f"{v:.{d}f}".replace(".", ",")


def _varningar(res, cfg, regler):
    v = []
    for t, lit in res["saknar_ljusfil"]:
        v.append(f"Nödljus: {lit or t} har ingen ljusfil och bidrar inte till beräkningen")
    for s in res["straak"]:
        if not s["ok_lx"]:
            v.append(f"Nödljus {s['namn']}: lägsta belysningsstyrka {_fm(s['emin'])} lx, minst {_fm(regler['vag_lx_min'], 0)} lx (SS-EN 1838 5.1.1); {s['under_1'] * 100:.0f} % av ytan under 1 lx")
        if not s["ok_ud"] and s["emin"] > 0:
            v.append(f"Nödljus {s['namn']}: Emax/Emin {s['ud']:.0f}, högst {regler['ud_max']} (SS-EN 1838 5.1.2)")
    for p in res["punkter"]:
        if not p["ok"]:
            d = "ingen nödbelysning" if p["avstand_mm"] is None else f"närmaste {p['narmaste']} på {p['avstand_mm']:.0f} mm"
            v.append(f"Nödljus {p['namn']}: {d}, högst {regler['nara_mm']} mm (SS-EN 1838 {p['klausul']})")
    for y in res["ytor"]:
        if not y["ok"]:
            v.append(f"Nödljus {y['namn']}: lägsta värde på golvet {_fm(y['emin'])} lx, minst {_fm(y['krav_lx'], 1)} lx (SS-EN 1838 {y['klausul']})")
    for st in res["skyltar"]["straak"]:
        if st["osedda"]:
            tot = sum(i["langd_mm"] for i in st["osedda"])
            v.append(f"Nödljus {st['namn']}: ingen skylt syns från {tot:.0f} mm av mittlinjen (SS-EN 1838 6.1)")
    for s in res["skyltar"]["skyltar"]:
        if s["hojd_ok"] is None:
            v.append(f"Nödljus: skylt {s['id']} saknar montagehöjd (SS-EN 1838 6.4: 2 000-3 000 mm över golv)")
        elif not s["hojd_ok"]:
            v.append(f"Nödljus: skylt {s['id']} sitter på {s['h']:.0f} mm, bör sitta 2 000-3 000 mm (SS-EN 1838 6.4)")
    for b in res["bländning"]:
        if not b["ok"]:
            v.append(f"Nödljus: {b['fabrikat'] or b['typ']} har {b['imax_cd']:.0f} cd i zonen 60-90 grader, gränsen vid {b['h_mm']} mm är {b['grans_cd']} cd (SS-EN 1838 tabell 3)")
    return v


# --------------------------------------------------------------------------------------------------------------------
# Text
# --------------------------------------------------------------------------------------------------------------------
def text(res, rubrik="Nödbelysning"):
    r = res["regler"]
    rad = [f"{rubrik}", "=" * len(rubrik), ""]
    rad.append(f"Underhållsfaktor {_fm(res['underhallsfaktor'], 2)}, golvnivå, direktljus (reflexer ingår inte). Kravtalen ur rumsregler.json: {_fm(r['vag_lx_min'], 1)} lx, Emax/Emin högst {r['ud_max']}, "
               f"närhet {r['nara_mm']} mm. Bortfall av en armatur (5.1.8) redovisas som upplysning, standarden anger inget tal.")
    rad.append("")
    rad.append("ARMATURER")
    for l in res["lampor"]:
        rad.append(f"  {l['id']:<9} {l['littera']:<4} ({l['x']:.0f}; {l['y']:.0f}) h {l['h']} mm, optik längs {l['optik']} ({l['optik_kalla']}); "
                   f"{l['fabrikat'] or l['typ']}; {l['fotometri'] or 'INGEN LJUSFIL'}" + (f"; {l['lumen']:.0f} lm" if l.get("lumen") else ""))
    rad.append("")
    rad.append("STRÅK (utvärderingsyta enligt 5.1.1)")
    for s in res["straak"]:
        rad.append(f"  {s['namn']}: bredd {s['bredd_mm']} mm, utvärderat band {s['band_mm']:.0f} mm, {s['punkter']} punkter" + (f" ({s['anm']})" if s["anm"] else ""))
        rad.append(f"    lägsta {_fm(s['emin'])} lx vid ({s['emin_pos'][0]:.0f}; {s['emin_pos'][1]:.0f}) {'OK' if s['ok_lx'] else 'UNDER KRAVET'}; Emax {_fm(s['emax'])} lx; "
                   f"Emax/Emin {_fm(s['ud'], 1)} {'OK' if s['ok_ud'] else 'ÖVER ' + str(r['ud_max'])}; under 1 lx: {s['under_1'] * 100:.0f} % av ytan")
        if s["bortfall"]:
            sv = min(s["bortfall"], key=lambda b: b["emin"])
            rad.append(f"    bortfall av en armatur (5.1.8, upplysning): sämst vid bortfall av {sv['id']}, lägsta {_fm(sv['emin'])} lx, {sv['under_1'] * 100:.0f} % under 1 lx")
            for b in s["bortfall"]:
                rad.append(f"      utan {b['id']}: lägsta {_fm(b['emin'])} lx, {b['under_1'] * 100:.0f} % under 1 lx")
    if res["punkter"]:
        rad.append("")
        rad.append("PLATSER SOM SKA BELYSAS (inom 2 m horisontellt, 4.2)")
        for p in res["punkter"]:
            d = "ingen armatur" if p["avstand_mm"] is None else f"{p['avstand_mm']:.0f} mm till {p['narmaste']}"
            rad.append(f"  {p['namn']} ({p['klausul']}): {d} {'OK' if p['ok'] else 'LÅNGT'}" + (f" ({p['anm']})" if p["anm"] else ""))
    if res["ytor"]:
        rad.append("")
        rad.append("ELRUM OCH ÖPPNA YTOR")
        for y in res["ytor"]:
            rad.append(f"  {y['namn']} ({y['klausul']}): lägsta {_fm(y['emin'])} lx på golvet (krav {_fm(y['krav_lx'], 1)} lx) {'OK' if y['ok'] else 'UNDER KRAVET'}" + (f" ({y['anm']})" if y["anm"] else ""))
    sk = res["skyltar"]
    rad.append("")
    rad.append("SKYLTAR (6.1, 6.4)")
    for s in sk["skyltar"]:
        rad.append(f"  {s['id']} {s['id']} ({s['x']:.0f}; {s['y']:.0f}) höjd {s['h'] if s['h'] else 'ej angiven'}")
    if sk["lasavstand_mm"]:
        rad.append(f"  läsavstånd {sk['lasavstand_mm'] / 1000:.0f} m (tillverkaren); väggar skuggar; skyltens riktning (enkel- eller dubbelsidig) prövas inte")
    for st in sk["straak"]:
        if not st["kontrollerad"]:
            rad.append(f"  {st['namn']}: inte kontrollerad (läsavstånd eller skyltar saknas)")
        elif not st["osedda"]:
            rad.append(f"  {st['namn']}: en skylt syns från hela mittlinjen")
        else:
            for i in st["osedda"]:
                rad.append(f"  {st['namn']}: ingen skylt syns från ({i['fran'][0]:.0f}; {i['fran'][1]:.0f}) till ({i['till'][0]:.0f}; {i['till'][1]:.0f}), {i['langd_mm']:.0f} mm")
    rad.append("")
    rad.append("BLÄNDNING (5.1.3, tabell 3)")
    for b in res["bländning"]:
        rad.append(f"  {b['fabrikat'] or b['typ']}: {b['imax_cd']:.0f} cd i 60-90 grader, gräns {b['grans_cd']} cd vid {b['h_mm']} mm {'OK' if b['ok'] else 'ÖVER'}")
    if res["behov"]:
        rad.append("")
        rad.append("BEHOV PÅ EN RAK STRÄCKA MED DENNA ARMATUR (alla krav uppfyllda, oberoende av placeringen)")
        for b in res["behov"]:
            if b["antal"] is None:
                rad.append(f"  {b['straak']}, {b['langd_mm'] / 1000:.1f} m x {b['bredd_mm'] / 1000:.1f} m: krav uppfylls inte med upp till 60 armaturer")
            else:
                rad.append(f"  {b['straak']}, {b['langd_mm'] / 1000:.1f} m x {b['bredd_mm'] / 1000:.1f} m: {b['antal']} st, delning {b['delning_mm'] / 1000:.1f} m "
                           f"(lägsta {_fm(b['emin'])} lx, Emax/Emin {_fm(b['ud'], 1)}, vid bortfall av en armatur {_fm(b['bortfall_emin'])} lx); placerade vid sträckan {b['placerade']} st")
    if res["oppet"]:
        rad.append("")
        rad.append("ÖPPET")
        rad += [f"  - {x}" for x in res["oppet"]]
    rad.append("")
    rad.append("INGÅR INTE: reflexer från tak och väggar; trappans gånglinje (5 lx, BFS 2024:7 7 kap. 31 §); vertikal belysning (brandutrustning, central, första hjälpen); skyltens egen luminans; "
               "dörrar och öppningar som skuggor; armaturer utan ljusfil bidrar noll.")
    if res["varningar"]:
        rad.append("")
        rad.append("FYND")
        rad += [f"  - {x}" for x in res["varningar"]]
    return "\n".join(rad)


def varningar(pl, cfg, extra=(), littera=None):
    """Bara fynden, utan behovsberäkningen (snabbare; används av Elplans varningslista)."""
    return berakna(pl, cfg, med_behov=False, extra=extra, littera=littera)["varningar"]


if __name__ == "__main__":
    ap_args = sys.argv[1:]
    if len(ap_args) != 1:
        sys.exit("python nodljus.py ELPLAN_PROJEKT.json  (skriver nödljusrapporten för projektets placering)")
    sys.path.insert(0, HER)
    import elplan
    elplan.oppna_projekt(ap_args[0], spara_senaste=False)
    _cfg = elplan.CFG.get("nodljus")
    if not _cfg:
        sys.exit("Projektfilen har ingen post nodljus")
    print(text(berakna(elplan.las_placering(), _cfg, extra=(elplan.MODELL,))))
