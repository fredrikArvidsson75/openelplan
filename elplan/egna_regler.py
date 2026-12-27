# -*- coding: utf-8 -*-
"""Dina egna regler: filerna i mappen mina_regler läggs ovanpå det som följer med programmet.

En fil per källa (till exempel ss437.json eller byran.json):
  {"punkter": [{"id": "KOK-2", "text": "...", "hojd_mm": 300}], "regler": [{"id": "...", "vad": "matt", "varde": 200, "niva": "firma"}]}
En punkt med ett id som redan finns skriver över de fält du anger. Ett nytt id läggs till i rumstypen i fältet "rumstyp"
("ALLA" gäller alla rum). Filerna läses i namnordning, så den sista vinner. Mappen skrivs inte över när du uppdaterar och
kommer aldrig med till GitHub."""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
_VARNAT = set()


def mapp():
    return Path(os.environ.get("OPENELPLAN_MINA_REGLER") or HERE.parent / "mina_regler")


def _varna(text):
    if text not in _VARNAT:
        _VARNAT.add(text)
        print("mina_regler: " + text, file=sys.stderr)


def filer():
    """[(filnamn, innehåll)] i namnordning. En fil som inte går att läsa hoppas över med en varning."""
    ut = []
    for f in sorted(mapp().glob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8-sig"))
            if not isinstance(d, dict):
                raise ValueError("filen ska börja med { och sluta med }")
        except (OSError, ValueError) as e:
            _varna(f"{f.name} läses inte: {e}")
            continue
        for k in ("punkter", "regler"):      # fel form (en text i stället för en lista med poster) varnas och hoppas över
            v = d.get(k) or []
            bra = [p for p in v if isinstance(p, dict)] if isinstance(v, list) else []
            if not isinstance(v, list) or len(bra) != len(v):
                _varna(f"{f.name}: «{k}» ska vara en lista med poster i {{}}. Resten hoppas över.")
            d[k] = bra
        ut.append((f.name, d))
    return ut


def checklistor(fil=None):
    """Rumschecklistorna med dina punkter ovanpå. En annan fil än den inbyggda läses som den är."""
    inbyggd = HERE / "rumschecklistor.json"
    fil = Path(fil or inbyggd)
    cl = json.loads(fil.read_text(encoding="utf-8-sig"))
    if fil.resolve() != inbyggd:
        return cl
    typer = cl.setdefault("rumstyper", {})
    alla = cl.setdefault("alla_rum", {})
    finns = {p["id"]: p for blk in [alla, *typer.values()] for p in blk.get("punkter", [])}
    for namn, d in filer():
        for ny in d.get("punkter") or []:
            i, typ = ny.get("id"), ny.get("rumstyp")
            if "antal" in ny and not (isinstance(ny["antal"], dict) and ("fast" in ny["antal"] or "formel" in ny["antal"])):
                _varna(f"{namn}: punkten {i}: antal skrivs {{\"fast\": 4}} eller {{\"formel\": \"vagglangd_m / 3.75\"}}. Punkten prövas inte.")
            if i in finns:
                finns[i].update({k: v for k, v in ny.items() if k != "rumstyp"})
                continue
            blk = alla if typ == "ALLA" else typer.get(typ)
            if not i or blk is None:
                _varna(f"{namn}: punkten {i or '(utan id)'} läggs inte till. Ange \"rumstyp\": \"ALLA\" eller en av {', '.join(typer)}.")
                continue
            finns[i] = {k: v for k, v in ny.items() if k != "rumstyp"}
            blk.setdefault("punkter", []).append(finns[i])
    return cl


def regelposter():
    """Dina poster till regler.py (höjder och mått). Utan "niva" räknas en post som din byrås."""
    return [dict(p, niva=p.get("niva") or "firma") for _, d in filer() for p in d.get("regler") or []]
