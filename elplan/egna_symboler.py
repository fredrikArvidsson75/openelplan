# -*- coding: utf-8 -*-
"""Användarens egna symboler, lagda ovanpå symboler.json så att de finns kvar när programmet uppdateras.

Filen: mitt_trad/egna_symboler.json bredvid programmappen (eller sökvägen i miljövariabeln ELPLAN_EGNA_SYMBOLER), på formen
{"kategorier": [...], "symboler": [...]} med samma fält som i symboler.json. Samma id ersätter den inbyggda symbolen, nytt id
läggs sist. En trasig fil eller post hoppas över med ett meddelande, så att programmet startar ändå."""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def fil():
    return Path(os.environ.get("ELPLAN_EGNA_SYMBOLER") or HERE.parent / "mitt_trad" / "egna_symboler.json")


def stampel():
    try:
        return fil().stat().st_mtime_ns
    except OSError:
        return 0


def lagg_pa(d):
    """d är den inlästa symboler.json. Returnerar samma ordbok med de egna symbolerna och kategorierna ovanpå."""
    if not fil().exists():
        return d
    try:
        egna = json.loads(fil().read_text(encoding="utf-8-sig"))
        kategorier, symboler = egna.get("kategorier", []), egna.get("symboler", [])
    except (OSError, ValueError, AttributeError) as e:
        print(f"Egna symboler hoppas över, {fil()} går inte att läsa: {e}", file=sys.stderr)
        return d
    kat = {k["id"] for k in d.get("kategorier", [])}
    for k in kategorier:
        if isinstance(k, dict) and k.get("id") and k.get("namn") and k["id"] not in kat:
            d.setdefault("kategorier", []).append(k)
            kat.add(k["id"])
    plats = {s["id"]: i for i, s in enumerate(d["symboler"])}
    for s in symboler:
        if not (isinstance(s, dict) and s.get("id") and s.get("namn") and s.get("kategori") in kat and s.get("lager")
                and isinstance(s.get("geom"), list) and s["geom"]):
            print(f"Egen symbol hoppas över (kräver id, namn, kategori, lager och geom): {s!r:.120}", file=sys.stderr)
            continue
        if s["id"] in plats:
            d["symboler"][plats[s["id"]]] = s
        else:
            plats[s["id"]] = len(d["symboler"])
            d["symboler"].append(s)
    return d
