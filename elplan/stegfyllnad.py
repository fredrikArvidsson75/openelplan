# -*- coding: utf-8 -*-
"""Räknar bara de kablar som står i projektfilens `stege_innehall` (antal, ytterdiameter, källa). Kablar som inte är objekt i placeringen, till
exempel de 13 matarna till lägenheterna, räknas alltså av den som skriver in dem; modulen hittar dem inte själv. Resultatet är tal:
bredden i ett lager, antal lager, tvärsnittsarea och, när stegens sidhöjd är angiven, andelen av facket.  Anhopningsfaktorn för matarna kommer ur `kabelmotor.py`
(tabell 52B.17, ett lager på stege).

`stege_innehall` i projektfilen:
  {"bredd_mm": 600, "teledel_mm": 100, "sidhojd_mm": null,
   "kraft": {"5G2,5": [{"namn": ..., "antal": 13, "diameter_mm": 12.1, "kalla": ...}, ...], "5G6": [...]},
   "tele": [{"namn": ..., "antal": 26, "diameter_mm": 6.4, "kalla": ...}]}

Kör: python stegfyllnad.py --projekt <elplan_projekt.json>"""
import argparse
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
RESERV_PROCENT = 20          # TB-mallen kapitel 61: minst 20 % reservutrymme i respektive fack


def fack(bredd_mm, kablar, sidhojd_mm=None):
    """kablar: [(antal, diameter_mm)]. Alla kablar tätt i ett lager: bredd och andel; ligger de i flera lager: antal lager, högsta kabeln
    gånger antal lager som hög, och med sidhojd_mm även andelen av facket (bredd x sidhöjd) som tvärsnittsarea."""
    rad = sum(n * d for n, d in kablar)
    area = sum(n * math.pi * d * d / 4.0 for n, d in kablar)
    dmax = max((d for n, d in kablar if n), default=0.0)
    lager = max(1, math.ceil(rad / bredd_mm)) if rad else 0
    ut = {"bredd_mm": bredd_mm, "rad_mm": round(rad, 1), "rad_pct": round(100.0 * rad / bredd_mm, 1), "lager": lager,
          "hojd_mm": round(lager * dmax, 1), "area_mm2": round(area, 1)}
    if sidhojd_mm:
        ut["area_pct"] = round(100.0 * area / (bredd_mm * sidhojd_mm), 1)
    ut["reserv_rad_ok"] = ut["rad_pct"] <= 100 - RESERV_PROCENT
    return ut


def rapport(inn):
    """Dict med kraftdelens och teledelens fyllnad per matningsalternativ, och anhopningsfaktorn för matarna."""
    bredd, tele = float(inn["bredd_mm"]), float(inn["teledel_mm"])
    sh = inn.get("sidhojd_mm")
    ut = {"kraftdel_mm": bredd - tele, "teledel_mm": tele, "kraft": {}, "tele": None, "anhopning": None}
    for alt, rader in inn["kraft"].items():
        ut["kraft"][alt] = fack(bredd - tele, [(r["antal"], r["diameter_mm"]) for r in rader], sh)
    ut["tele"] = fack(tele, [(r["antal"], r["diameter_mm"]) for r in inn["tele"]], sh)
    try:
        sys.path.insert(0, os.path.join(HERE, "..", "..", "el-bibliotek"))
        import kabelmotor as K
        n = max(r["antal"] for r in next(iter(inn["kraft"].values())))
        ut["anhopning"] = {"antal": n, "faktor": K.k_grupp("E-stege", n, None)[0]}
    except Exception as e:                       # anhopningen är en bonus; saknas motorn redovisas det
        ut["anhopning"] = {"fel": str(e)}
    return ut


def main():
    ap = argparse.ArgumentParser(description="fyllnad per fack på kabelstegen")
    ap.add_argument("--projekt", required=True)
    a = ap.parse_args()
    p = json.load(open(a.projekt, encoding="utf-8"))
    inn = p.get("stege_innehall")
    if not inn:
        print("projektfilen har ingen stege_innehall")
        return 2
    r = rapport(inn)
    print(f"Stege {inn['bredd_mm']} mm: kraftdel {r['kraftdel_mm']:g} mm, teledel {r['teledel_mm']:g} mm (reservkrav {RESERV_PROCENT} % per fack)")
    for alt, f in r["kraft"].items():
        print(f"  Kraft med {alt}: {f['rad_mm']} mm i ett lager av {f['bredd_mm']:g} mm ({f['rad_pct']} %), {f['lager']} lager")
    t = r["tele"]
    print(f"  Tele: {t['rad_mm']} mm om alla ligger i ett lager; {t['lager']} lager, {t['hojd_mm']} mm hög, tvärsnitt {t['area_mm2']} mm²"
          + (f", {t['area_pct']} % av facket" if "area_pct" in t else ", stegens sidhöjd är inte angiven"))
    print(f"  Anhopning matare: {r['anhopning']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
