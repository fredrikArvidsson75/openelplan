# -*- coding: utf-8 -*-
"""STF-fil ur Elplans placering och rumsmodell, för en avstämning i DIALux evo (Arkiv → Importera → STF-fil).

 Den här filen gör DIALux-körningen snabb: rummet och armaturerna kommer in med en import i stället för
att ritas och placeras för hand. Klicksekvensen i DIALux efter importen står i RUTINER.md → fönsterstyrning (DIALux via STF),
och hjälparna i dialux_styr.py.

Vad filen innehåller
  - ett rum: rumsmodellens kontur minus zonerna (lackboxen) minus elrummet i placeringens meta.rum, som en polygon i meter
    med origo i konturens inre hörn;
  - armaturerna i placeringen (ljus_hall.lampor_med_hojd) som ligger i polygonen, som platshållare med tillverkare,
    artikelnummer, ljusflöde och effekt ur ljusfilen. I DIALux byts platshållarna mot katalogarmaturen;
  - underhållsfaktor och beräkningsplanets höjd ur ljusberakning.PARAMETRAR.

 Elplans h är ljuspunkten. z = h + kroppens höjd / 2
          (ljusfilens rad 15). 
Rotation  DIALux Rot z = Elplans rot − 90°.  
Rummet    Ett rum utan hål. En zon som inte når konturen ger ValueError: STF-rummet är en enda polygon.
Rumshöjd  rumsmodellens hojd_mm.vid_langsidor, annars --rumshojd (mm). Krävs, ingen höjd gissas.
Inte med  elrummet och dess armaturer, portar, dörrar, reflektanser (DIALux förval tak 70 %, väggar 50 %, golv 20 %) och
          beräkningsytor. Rummets eget beräkningsplan kommer in med gränsyta 0,000 m och sätts till 0,5 m i DIALux.




 Skriver bara filen i --ut."""
import argparse
import datetime
import json
import os
import sys

from shapely.geometry import Point, box
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

HER = os.path.dirname(os.path.abspath(__file__))
if HER not in sys.path:
    sys.path.insert(0, HER)
import ljusberakning as lj  # noqa: E402
import ljus_hall as lh  # noqa: E402

PROVAD_ROTATION = {90.0}       # Elplans rot som är prövad mot DIALux (2026-12-03)
ROT_FORSKJUTNING = 90.0        # DIALux Rot z = Elplans rot − ROT_FORSKJUTNING


def _n(v):
    """Meter med högst fyra decimaler, utan avslutande nollor (6.0515, 0.85, 7)."""
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def ldt_huvud(sokvag):
    """Tillverkare, artikelnummer, namn, ljusflöde (lm), effekt (W) och kroppens höjd (mm) ur en Eulumdat-fil."""
    data = open(sokvag, "rb").read()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    r = text.splitlines()
    n_satser = int(lj._tal(r[25]))
    effekt = sum(lj._tal(r[26 + 6 * k + 5]) for k in range(n_satser))
    return {"tillverkare": r[0].strip(), "artikel": r[9].strip(), "namn": r[8].strip(),
            "flode": lj.las_ldt(sokvag).lumen_lampor, "effekt": effekt, "hojd_mm": lj._tal(r[14])}


def rumspolygon(kontur, zoner):
    """Konturen minus zonerna som en polygon i mm, moturs, från hörnet med minst x (sedan minst y). Hål ger ValueError."""
    yta = box(*kontur).difference(unary_union([box(*z) for z in zoner])) if zoner else box(*kontur)
    if yta.geom_type != "Polygon":
        raise ValueError(f"rummet blir {yta.geom_type} (flera delar) när zonerna dras bort; STF-rummet ska vara en polygon")
    if yta.interiors:
        raise ValueError(f"{len(yta.interiors)} zon(er) ligger inne i rummet utan att nå konturen; STF-rummet kan inte ha hål")
    yta = orient(yta.simplify(0), 1.0)
    pts = [(float(x), float(y)) for x, y in yta.exterior.coords[:-1]]
    i = pts.index(min(pts))
    return yta, pts[i:] + pts[:i]


def stf_text(pl, modell, ldt, par=None, rumshojd_mm=None, namn="OpenElplan", datum=None, rumsnamn="Hall"):
    """(text, info). text = STF 1.0.5 med CRLF, att skrivas som latin-1. info = vad som togs med och inte."""
    par = {**lj.PARAMETRAR, **(par or {})}
    r0 = modell["rum"][0]
    if rumshojd_mm is None:
        rumshojd_mm = (r0.get("hojd_mm") or {}).get("vid_langsidor")
    if not rumshojd_mm:
        raise ValueError("rumshöjd saknas: varken hojd_mm.vid_langsidor i rumsmodellen eller --rumshojd")
    kontur = [float(v) for v in r0["kontur"]]
    zoner = [[float(v) for v in z["rekt"]] for z in r0.get("zoner", [])]
    elrum = lh.elrum_ur_placering(pl)
    if elrum:
        zoner.append([float(v) for v in elrum["kontur"]])
    yta, pts = rumspolygon(kontur, zoner)
    x0, y0 = kontur[0], kontur[1]
    a = ldt_huvud(ldt)
    lampor = lh.lampor_med_hojd(pl)
    med = [l for l in lampor if yta.contains(Point(l["x"], l["y"]))]
    utan = [l["id"] for l in lampor if l not in med]
    L = ["[VERSION]", "STFF=1.0.5", "Progname=OpenElplan", "Progvers=0.1", "",
         "[Project]", f"Name={namn}", f"Date={datum or datetime.date.today().isoformat()}", "Operator=OpenElplan",
         "NrRooms=1", "Room1=ROOM.R1", "",
         "[ROOM.R1]", f"Name={rumsnamn}", f"Height={_n(rumshojd_mm / 1000)}", f"WorkingPlane={_n(par['arbetsplan_mm'] / 1000)}",
         f"NrPoints={len(pts)}"]
    L += [f"Point{i}={_n((x - x0) / 1000)} {_n((y - y0) / 1000)}" for i, (x, y) in enumerate(pts, 1)]
    L += [f"MF={_n(par['underhallsfaktor'])}", f"NrLums={len(med)}"]
    for i, l in enumerate(med, 1):
        z = (l["h"] + a["hojd_mm"] / 2) / 1000
        rot = (l["rot"] - ROT_FORSKJUTNING) % 360
        L += [f"Lum{i}=LUMINAIRE.L1", f"Lum{i}.Pos={_n((l['x'] - x0) / 1000)} {_n((l['y'] - y0) / 1000)} {_n(z)}",
              f"Lum{i}.Rot=0 0 {_n(rot)}"]
    L += ["NrStruct=0", "NrFurns=0", "",
          "[LUMINAIRE.L1]", f"Manufacturer={a['tillverkare']}", f"OrderNr={a['artikel']}", f"Name={a['namn']}",
          f"Flux={_n(a['flode'])}", f"Load={_n(a['effekt'])}"]
    info = {"armaturer": len(med), "utanfor_rummet": utan, "polygon_m": [((x - x0) / 1000, (y - y0) / 1000) for x, y in pts],
            "z_m": sorted({round((l["h"] + a["hojd_mm"] / 2) / 1000, 4) for l in med}), "armatur": a,
            "ej_provad_rotation": sorted({l["rot"] for l in med} - PROVAD_ROTATION), "rumshojd_mm": rumshojd_mm}
    return "\r\n".join(L) + "\r\n", info


def skriv(text, ut):
    with open(ut, "w", encoding="latin-1", newline="") as f:
        f.write(text)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--placering", required=True)
    ap.add_argument("--ldt", required=True, help="armaturens ljusfil (Eulumdat), samma som ljus_hall.py räknar med")
    ap.add_argument("--ut", required=True)
    ap.add_argument("--modell", default=lj.STANDARD_MODELL)
    ap.add_argument("--rumshojd", type=float, help="mm; annars rumsmodellens hojd_mm.vid_langsidor")
    ap.add_argument("--namn", default="OpenElplan")
    ap.add_argument("--datum")
    ap.add_argument("--rumsnamn", default="Hall")
    a = ap.parse_args(argv)
    pl = json.load(open(a.placering, encoding="utf-8"))
    modell = json.load(open(a.modell, encoding="utf-8"))
    text, info = stf_text(pl, modell, a.ldt, rumshojd_mm=a.rumshojd, namn=a.namn, datum=a.datum, rumsnamn=a.rumsnamn)
    skriv(text, a.ut)
    print(f"{a.ut}: {info['armaturer']} armaturer, polygon {len(info['polygon_m'])} hörn, z {info['z_m']} m, "
          f"rumshöjd {_n(info['rumshojd_mm'] / 1000)} m")
    if info["utanfor_rummet"]:
        print("utanför rummet, inte med:", ", ".join(info["utanfor_rummet"]))
    if info["ej_provad_rotation"]:
        print("OBS rotation ej prövad mot DIALux:", info["ej_provad_rotation"])


if __name__ == "__main__":
    main()
