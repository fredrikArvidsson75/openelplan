#!/usr/bin/env python3
"""Lagernamn enligt SB 11 i DXF-exporten: programmets lager översätts efter sb11_lager.json.

Texter och grafik hamnar på skilda lager (presentationsfältet). Ett lager utan elementkod får bindestreck i fältet
(generellt objekt). Underlagets lager (A-*) får arkitektens ansvarsbokstav."""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def tabell():
    return json.loads((HERE / "sb11_lager.json").read_text(encoding="utf-8-sig"))


def namn(lager, text, t):
    """SB 11-namnet (11 tecken) för ett av programmets lager; text=True för textobjekt."""
    if lager == "0":      # blockens geometri: ärver insättningens lager
        return "0"
    if lager.startswith("A-"):
        return "A-------" + (t["presentation"]["text"] if text else t["presentation"]["grafik"]) + "-"
    pres = t["presentation"]["text"] if text else t["presentation"]["lager"].get(lager, t["presentation"]["grafik"])
    return t["ansvarig"] + t["element"].get(lager, "------") + pres + t["status"]["lager"].get(lager, t["status"]["ovriga"])


def oversatt(rader, lager_def):
    """"""
    t, ut, nya, typ = tabell(), [], {}, ""
    for rad in rader:
        kod, varde = rad.split("\r\n", 1)
        if kod == "0" and varde not in ("VERTEX", "SEQEND"):
            typ = varde
        elif kod == "8":
            nytt = namn(varde, typ in ("TEXT", "ATTRIB", "ATTDEF"), t)
            if nytt != "0":
                nya.setdefault(nytt, lager_def.get(varde, (7, (0.0, 0.0, 0.0))))
            rad = f"8\r\n{nytt}"
        ut.append(rad)
    return ut, nya
