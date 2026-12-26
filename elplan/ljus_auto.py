#!/usr/bin/env python3
"""Ljuskontroll på ritade rum med PÅHITTADE armaturer, för projekt utan `ljusrum` i projektfilen.

Rummen ur placeringens meta.rum, armaturerna ur ritningen. Varje armaturtyp har ett påhittat ljusflöde och en enkel
ljusfördelning (lambert), så talen säger något om upplägget men inget om en verklig armatur. Direktljus utan reflexer.
Byt ljusflödena här, eller lägg in riktiga ljusfiler i projektfilens `ljusrum` (se ljusberakning.py)."""
import numpy as np

import ljusberakning as lj

# typ -> (namn, lumen, montagehöjd mm eller None = takhöjden)
PAHITTADE = {
    "armatur": ("takarmatur", 2000, None), "armatur_pir": ("takarmatur med givare", 2000, None),
    "armatur_wcd": ("badrumsplafond", 1500, None), "armatur_spegel": ("spegelarmatur", 800, 1950),
    "armatur_hall": ("hallarmatur", 1500, None), "armatur_kok": ("köksarmatur", 3000, None),
    "armatur_bank": ("bänkbelysning", 1000, 1500), "armpanel": ("panel 600×600", 3600, None),
    "armpanel_ip65": ("panel IP65", 3600, None), "armpanel_ip65_dali": ("panel IP65", 3600, None),
    "armpanel_pir": ("panel med givare", 3600, None), "armlin": ("linjär armatur", 4000, None),
    "armlin_elrum": ("linjär armatur", 4000, None), "armlin_nod": ("linjär armatur", 4000, None),
}
TAKHOJD_MM = 2500      # antagen när rummet saknar takhöjd


def berakna(pl):
    """[{rum, takhojd_mm, armaturer: {namn: antal}, em, emin, uo} eller {rum, fel}] för rum med armaturer."""
    ut = []
    par0 = {**lj.PARAMETRAR, "randzon_mm": 300, "rutnat_mm": 250}
    for r in (pl.get("meta") or {}).get("rum") or []:
        k = r.get("kontur")
        if not k:
            continue
        kontur = [min(k[0], k[2]), min(k[1], k[3]), max(k[0], k[2]), max(k[1], k[3])]
        inne = [o for o in pl.get("objekt", []) if o.get("typ") in PAHITTADE and not o.get("dold") and not o.get("bef")
                and kontur[0] <= o.get("x", 0) <= kontur[2] and kontur[1] <= o.get("y", 0) <= kontur[3]]
        if not inne:
            continue
        hojd = float(r.get("takhojd") or TAKHOJD_MM)
        post = {"rum": r.get("namn"), "takhojd_mm": hojd, "takhojd_antagen": not r.get("takhojd"), "armaturer": {}}
        try:
            px, py, _ = lj.rum_punkter(kontur, [], [], par0)
            e = np.zeros(px.shape)
            for typ in sorted({o["typ"] for o in inne}):
                namn, lumen, montage = PAHITTADE[typ]
                lampor = [(o["x"], o["y"], o.get("rot", 0)) for o in inne if o["typ"] == typ]
                par = {**par0, "montagehojd_mm": montage or hojd}
                e += lj.lux(lj.plats_fotometri(lumen), lampor, px, py, [], par)
                post["armaturer"][f"{namn} {lumen} lm"] = len(lampor)
            post.update(em=float(e.mean()), emin=float(e.min()), uo=float(e.min() / e.mean()) if e.mean() else 0.0)
        except ValueError as ex:
            post["fel"] = str(ex)
        ut.append(post)
    return ut


def text(pl):
    res = berakna(pl)
    if not res:
        return "Ljus: inga rum med armaturer. Rita rum (meta.rum) och placera armaturer; lamputtag räknas inte."
    rader = ["Ljus per rum med PÅHITTADE armaturer. Talen gäller ingen verklig armatur. Direktljus utan reflexer, arbetsplan 850 mm."]
    for p in res:
        arm = ", ".join(f"{n} st {a}" for a, n in p["armaturer"].items())
        h = f"takhöjd {p['takhojd_mm']:.0f} mm" + (" (antagen)" if p["takhojd_antagen"] else "")
        tal = p.get("fel") or f"Em {p['em']:.0f} lx, Emin {p['emin']:.0f} lx, Uo {p['uo']:.2f}".replace(".", ",")
        rader.append(f"  {p['rum']}: {tal}  [{arm}; {h}]")
    return "\n".join(rader)
