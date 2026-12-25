#!/usr/bin/env python3
"""Rumsinnehåll: jämför det som ligger i ett rum med posten för rumstypen (rumsinnehall.json). Ritar inget."""
import collections
import json
from pathlib import Path

FIL = Path(__file__).resolve().parent / "rumsinnehall.json"
UTANFOR = ("nodsignal_lampa",)          # sitter utanför dörren men hör till rummet
MARGINAL = 450
KANT = 120          # väggapparater sitter på rutans kant


def poster():
    return json.loads(FIL.read_text(encoding="utf-8"))["typer"] if FIL.exists() else []          # filen följer inte den öppna versionen


def post_for(rum, alla, verksamhet=None):
    """Posten för rummets klasskod eller namn, bara inom samma verksamhet (rummets eller projektets): ett bostadskök är inte ett
    restaurangkök. Utan verksamhet ingen post."""
    namn = str(rum.get("namn") or "").lower()
    v = rum.get("verksamhet") or verksamhet
    kand = [p for p in alla if p["verksamhet"] == v and (rum.get("klasskod") in p["klasskod"] or (p.get("namnord") and p["namnord"] in namn))]
    med_ord = [p for p in kand if p.get("namnord") and p["namnord"] in namn]
    return med_ord[0] if med_ord else kand[0] if len(kand) == 1 else None


def i_rummet(rum, objekt):
    x0, y0, x1, y1 = rum["kontur"]
    x0, x1, y0, y1 = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
    ut = []
    for o in objekt:
        if "x" not in o or o.get("bef") or o.get("dold"):
            continue
        m = MARGINAL if o["typ"] in UTANFOR else KANT
        if x0 - m <= o["x"] <= x1 + m and y0 - m <= o["y"] <= y1 + m:
            ut.append(o)
    return ut


def jamfor(pl, verksamhet=None):
    """[{rum, post, saknas: {typ: antal}}] och [rum utan post]. Poster vars antal följer ytan jämförs bara på vilka typer som finns."""
    alla, ut, utan = poster(), [], []
    for r in (pl.get("meta") or {}).get("rum") or []:
        if not r.get("kontur") or len(r["kontur"]) != 4 or not all(isinstance(v, (int, float)) for v in r["kontur"]):
            continue
        p = post_for(r, alla, verksamhet)
        if p is None:
            utan.append(r.get("namn") or "?")
            continue
        har = collections.Counter(o["typ"] for o in i_rummet(r, pl.get("objekt") or []))
        saknas = {}
        for i in p["innehall"]:
            behov = 1 if p.get("beror_pa") else i["antal"]
            if har[i["typ"]] < behov:
                saknas[i["typ"]] = behov - har[i["typ"]]
        ut.append({"rum": r.get("namn") or "?", "post": p["namn"], "saknas": saknas, "underlag": p["underlag"]})
    return ut, utan
