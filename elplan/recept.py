#!/usr/bin/env python3
"""Rumsrecept: vad ett rum av en viss typ innehåller, lärt ur ett färdigt rum och utlagt i andra rum.

Ett recept är objektens lägen i mm från rummets hörn, i förebildens riktning, plus en hållpunkt: en beteckning på
arkitektens plan (till exempel KM) som visar hur ett annat rum är vänt och speglat. Passar ingen av de åtta
riktningarna säger programmet det och lägger inget.

Dörrarna: beteckningen vid rummet (D9) slås upp i projektets dörrtyper, så att bredd, höjd och fritt mått över
dörren är kända.
"""
RIKT = ((0, -1), (1, 0), (0, 1), (-1, 0))     # mot väggen vid rot 0, 90, 180, 270 (som _RIKT_VAGG i elplan.py)
FALT = ("typ", "h", "h_ovre", "montage", "produkt", "bredd", "littera", "forbrukare", "effekt_kw", "effekt_kalla", "tillval", "egenskaper")
STORLEK_TOL = 120        # mm: så mycket får två rum av samma sort skilja
ANKARE_TOL = 200         # mm: så nära ska hållpunkten hamna


def _ruta(rum):
    x0, y0, x1, y1 = rum["kontur"]
    return min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0)


def _i(rum, o):
    """Objektet, också en linje, ligger helt inne i rummet."""
    x, y, w, d = _ruta(rum)
    punkter = o.get("pts") or ([[o["x"], o["y"]]] if "x" in o else [])
    return bool(punkter) and all(x <= q[0] <= x + w and y <= q[1] <= y + d for q in punkter)


def vriden(u, v, B, D, byt, fx, fy):
    """Punkten (u, v) i ett rum B × D: axlarna bytta och sedan speglade. Returnerar punkten i målrummets mått."""
    if byt:
        u, v, B, D = v, u, D, B
    return (B - u if fx else u), (D - v if fy else v)


def vridning(rot, byt, fx, fy):
    a, b = RIKT[round((rot or 0) / 90) % 4]
    if byt:
        a, b = b, a
    return RIKT.index((-a if fx else a, -b if fy else b)) * 90


def lar(pl, rum, ankare, bet, namn):
    """Receptet ur ett färdigt rum. ankare = hållpunktens (x, y) i ritningens mm, bet = dess beteckning."""
    x, y, w, d = _ruta(rum)
    objekt = []
    for o in pl.get("objekt", []):
        if o.get("bef") or o.get("dold") or not _i(rum, o):
            continue
        p = {k: o[k] for k in FALT if o.get(k) not in (None, "")}
        if o.get("id"):
            p["nr"] = o["id"]
        if o.get("pts"):                            # linje, till exempel givarröret i golvet
            p["linje"] = [[round(q[0] - x, 1), round(q[1] - y, 1)] for q in o["pts"]]
        else:
            p.update(u=round(o["x"] - x, 1), v=round(o["y"] - y, 1), rot=o.get("rot", 0))
        objekt.append(p)
    return {"namn": namn, "klasskod": rum.get("klasskod"), "bredd": round(w, 1), "djup": round(d, 1),
            "ankare": {"bet": bet, "u": round(ankare[0] - x, 1), "v": round(ankare[1] - y, 1)}, "objekt": objekt}


def riktning(recept, rum, ankare):
    """(byt, fx, fy) som lägger receptets hållpunkt närmast rummets, eller None när inget av de åtta lägena passar."""
    x, y, w, d = _ruta(rum)
    B, D, a = recept["bredd"], recept["djup"], recept["ankare"]
    bast = None
    for byt in (False, True):
        b, dj = (D, B) if byt else (B, D)
        if abs(b - w) > STORLEK_TOL or abs(dj - d) > STORLEK_TOL:
            continue
        for fx in (False, True):
            for fy in (False, True):
                u, v = vriden(a["u"], a["v"], B, D, byt, fx, fy)
                fel = ((x + u - ankare[0]) ** 2 + (y + v - ankare[1]) ** 2) ** .5
                if bast is None or fel < bast[0]:
                    bast = (fel, (byt, fx, fy))
    return bast[1] if bast and bast[0] <= ANKARE_TOL else None


def fyll(pl, rum, recept, ankare):
    """Lägger receptets objekt i rummet. En typ som redan finns i rätt antal får inget mer. Returnerar antalet nya,
    eller None när riktningen inte går att avgöra."""
    r = riktning(recept, rum, ankare) if ankare else None
    if r is None:
        return None
    x, y, _, _ = _ruta(rum)
    finns = {}
    for o in pl.get("objekt", []):
        if not o.get("bef") and not o.get("dold") and _i(rum, o):
            finns[o.get("typ")] = finns.get(o.get("typ"), 0) + 1
    n = 0
    for p in recept["objekt"]:
        if finns.get(p["typ"], 0) > 0:
            finns[p["typ"]] -= 1
            continue
        o = {k: (dict(p[k]) if isinstance(p[k], dict) else p[k]) for k in FALT if k in p}
        o.update(typ=p["typ"], forslag=True, anm=f"Ur rumsreceptet {recept['namn']}.")
        if p.get("nr"):
            o["_nr"] = p["nr"]
        if p.get("linje"):
            q = [vriden(a, b, recept["bredd"], recept["djup"], *r) for a, b in p["linje"]]
            o["pts"] = [[round(x + a, 1), round(y + b, 1)] for a, b in q]
        else:
            u, v = vriden(p["u"], p["v"], recept["bredd"], recept["djup"], *r)
            o.update(x=round(x + u, 1), y=round(y + v, 1), rot=vridning(p["rot"], *r))
        o["_rum"] = rum.get("namn") or "?"
        pl["objekt"].append(o)
        n += 1
    return n


def koppla(pl):
    """"""
    grupper = {}
    for o in pl.get("objekt", []):
        if o.get("_rum"):
            grupper.setdefault(o["_rum"], []).append(o)
    for nya in grupper.values():
        karta = {o["_nr"]: o.get("id") for o in nya if o.get("_nr")}
        for o in nya:
            styr = (o.get("egenskaper") or {}).get("styr")
            if styr:
                delar = [karta.get(s.strip()) for s in str(styr).split(",")]
                o["egenskaper"]["styr"] = ", ".join(s for s in delar if s)
    for o in pl.get("objekt", []):
        o.pop("_rum", None)
        o.pop("_nr", None)


def dorr_for_rum(rum, dorrar, nara=700, marginal=200):
    """Rummets dörrbeteckning, eller None när ingen finns inom `nara` mm eller när en annan sort är nästan lika nära."""
    """Dörrbeteckningen närmast rummets ruta (inne i den, eller högst `nara` mm utanför), eller None."""
    x, y, w, d = _ruta(rum)
    kand = [(((max(x - s["x"], 0, s["x"] - x - w)) ** 2 + (max(y - s["y"], 0, s["y"] - y - d)) ** 2) ** .5, s["bet"]) for s in dorrar]
    kand = sorted(k for k in kand if k[0] <= nara)
    if not kand or {b for a, b in kand if a <= kand[0][0] + marginal} != {kand[0][1]}:
        return None
    return kand[0][1]


def dorruppgift(rum, bet, typer):
    """{typ, bredd, hojd, fritt_over, kalla} för rummets dörr; fritt_over kräver rummets takhöjd."""
    t = typer.get(bet) or {}
    ut = {"typ": bet, **{k: t[k] for k in ("bredd", "hojd", "kalla") if k in t}}
    if t.get("hojd") and rum.get("takhojd"):
        ut["fritt_over"] = rum["takhojd"] - t["hojd"]
    return ut
