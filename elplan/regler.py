#!/usr/bin/env python3
"""Regler med nivå och källa: höjder och utplaceringsmått ur regler.json, kundens och projektets meta.regler och rummets post.

En post: {"id", "vad": "hojd"|"matt", "varde", "niva", "kalla"} och för höjder "typ" och valfritt "rumstyp".
En post på högre nivå med samma id vinner. Saknas regler.json gäller ingenting här, och anroparen har egna grundvärden.
"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
NIVAER = ("standard", "firma", "kund", "projekt", "rum")


def _grund():
    try:
        return json.loads((HERE / "regler.json").read_text(encoding="utf-8")).get("regler") or []
    except (OSError, ValueError):
        return []


def poster(meta=None, rum_post=None):
    """{id: gällande post}. En post i meta.regler eller rummets regler behöver bara id och värde: resten ärvs."""
    egna = [dict(p, niva=p.get("niva") or "projekt") for p in ((meta or {}).get("regler") or [])]
    egna += [dict(p, niva="rum") for p in ((rum_post or {}).get("regler") or [])]
    ut = {}
    for p in sorted(_grund() + egna, key=lambda p: NIVAER.index(p["niva"]) if p.get("niva") in NIVAER else 0):
        if p.get("id") and isinstance(p.get("varde"), (int, float)):
            ut[p["id"]] = {**ut.get(p["id"], {}), **p}
    return ut


def matt(meta=None):
    """{id: mm} för utplaceringens mått."""
    return {i: p["varde"] for i, p in poster(meta).items() if p.get("vad") == "matt"}


def hojdregel(meta, rum_post, typ, rumstyper):
    """Höjdposten för en symboltyp i ett rum med de rumstyperna, eller None. Ett badrum räknas aldrig som bostadsrum."""
    basta = None
    for p in poster(meta, rum_post).values():
        if p.get("vad") != "hojd" or typ not in (p.get("typ") or []):
            continue
        krav = set(p.get("rumstyp") or [])
        if krav and (not krav & set(rumstyper) or "BAD" in rumstyper):
            continue
        rang = (NIVAER.index(p["niva"]) if p.get("niva") in NIVAER else 0, bool(krav))
        if basta is None or rang > basta[0]:
            basta = (rang, p)
    return basta[1] if basta else None


def produkter():
    """{id: produkt} ur produkter.json, tomt när filen saknas."""
    try:
        return {p["id"]: p for p in json.loads((HERE / "produkter.json").read_text(encoding="utf-8")).get("produkter") or []}
    except (OSError, ValueError, KeyError):
        return {}


def avvikelser(meta=None):
    """En rad per mått eller höjd som går emot en post på nivån standard."""
    grund = {p["id"]: p["varde"] for p in _grund() if p.get("niva") == "standard"}
    return [f"Regel: {i} är {p['varde']:g} mm ({p.get('niva')}), standarden anger {grund[i]:g} mm."
            for i, p in poster(meta).items() if i in grund and p["varde"] != grund[i]]
