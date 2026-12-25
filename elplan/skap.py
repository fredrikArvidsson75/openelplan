#!/usr/bin/env python3
"""Kompisar: arkitektens skåpbeteckningar i underlagets PDF, och uttagen som hör till dem.

Planritningen har beteckningar (DM, K/F …) med läge. Varje beteckning i BETECKNINGAR har en produkt (produkter.json),
och uttaget för produkten läggs vid beteckningen, mot närmaste vägg. Ett uttag som redan finns där märks i stället.
Vilka beteckningar som betyder vad kan ett projekt ändra i meta.skap_beteckningar ({"BET": "produkt" eller null}).
"""
BETECKNINGAR = {"DM": "dm", "K/F": "kylfrys", "VS/M": "mikro", "KM": "km"}
SAMMA_SKAP_MM = 900      # ett uttag så nära beteckningen hör till skåpet
VAGG_SOK_MM = 700        # så långt från beteckningen får väggen ligga


GRANNE_MM = 1000         # så nära ska grannskåpet stå


def las(pdf, cfg, sida=0, meta=None, ocksa=()):
    """[{bet, produkt, x, y}] i ritningens mm ur PDF:ens ord. Samma origo och skala som bakgrunden (visa_pt, skala_ark)."""
    import pymupdf
    karta = {**BETECKNINGAR, **((meta or {}).get("skap_beteckningar") or {})}
    k = 72 / 25.4 / float(cfg["skala_ark"])
    x0, y0, x1, y1 = cfg["visa_pt"]
    ut = []
    for w in pymupdf.open(str(pdf))[sida].get_text("words"):
        if (karta.get(w[4]) or w[4] in ocksa) and x0 <= (w[0] + w[2]) / 2 <= x1 and y0 <= (w[1] + w[3]) / 2 <= y1:
            ut.append({"bet": w[4], "produkt": karta.get(w[4]),
                       "x": round(((w[0] + w[2]) / 2 - x0) / k, 1), "y": round((y1 - (w[1] + w[3]) / 2) / k, 1)})
    return ut


def vid_vagg(x, y, H, V, avstand):
    """(x, y, rot) mot närmaste väggyta inom VAGG_SOK_MM, eller None. H är vågräta (y, x0, x1), V lodräta (x, y0, y1)."""
    k = [(abs(y - c), "H", c) for c, lo, hi in H if lo <= x <= hi and abs(y - c) <= VAGG_SOK_MM]
    k += [(abs(x - c), "V", c) for c, lo, hi in V if lo <= y <= hi and abs(x - c) <= VAGG_SOK_MM]
    if not k:
        return None
    _, sort, c = min(k)
    if sort == "H":
        upp = c > y
        return x, round(c - (avstand if upp else -avstand), 1), 180 if upp else 0
    hoger = c > x
    return round(c - (avstand if hoger else -avstand), 1), y, 90 if hoger else 270


def uttag(pl, skapen, produkter, H, V, avstand):
    """Lägger in eller märker ett uttag per skåp. Ändrar pl. Returnerar {nya, markta, fanns, utan_vagg} med skåpbeteckning och läge."""
    ut = {"nya": [], "markta": [], "fanns": [], "utan_vagg": []}
    tagna = set()
    for s in skapen:
        d = produkter.get(s.get("produkt"))
        if not d:
            continue
        symboler = d["symbol"] if isinstance(d["symbol"], list) else [d["symbol"]]
        nara = sorted((((o["x"] - s["x"]) ** 2 + (o["y"] - s["y"]) ** 2) ** .5, i) for i, o in enumerate(pl["objekt"])
                      if o.get("typ") in symboler and not o.get("bef") and "x" in o and i not in tagna
                      and o.get("produkt") in (None, s["produkt"])
                      and (o.get("produkt") or o.get("h") in (None, "", d.get("hojd_mm"))))       # annan egen höjd = annat uttag
        nara = [(a, i) for a, i in nara if a <= SAMMA_SKAP_MM]
        post = {"bet": s["bet"], "x": s["x"], "y": s["y"]}
        if nara:
            a, i = min(nara, key=lambda t: (pl["objekt"][t[1]].get("produkt") != s["produkt"], t[0]))
            o = pl["objekt"][i]
            tagna.add(i)
            ut["fanns" if o.get("produkt") else "markta"].append({**post, "avstand": round(a)})
            o["produkt"] = s["produkt"]
            continue
        g = [(((t["x"] - s["x"]) ** 2 + (t["y"] - s["y"]) ** 2) ** .5, t["x"], t["y"]) for t in skapen if t["bet"] == d.get("granne")]
        g = [t for t in g if t[0] <= GRANNE_MM]
        lx, ly = min(g)[1:] if g else (s["x"], s["y"])
        lage = vid_vagg(lx, ly, H, V, avstand)
        if lage is None:
            ut["utan_vagg"].append(post)
            continue
        pl["objekt"].append({"typ": symboler[0], "x": lage[0], "y": lage[1], "rot": lage[2], "produkt": s["produkt"],
                             "forslag": True, "anm": f"{d['namn']}: lagt vid skåpbeteckningen {s['bet']} på arkitektens plan."})
        tagna.add(len(pl["objekt"]) - 1)
        ut["nya"].append(post)
    return ut
