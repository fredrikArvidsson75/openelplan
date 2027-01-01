#!/usr/bin/env python3
"""Regler med nivå och källa: höjder och utplaceringsmått ur regler.json, kundens och projektets meta.regler och rummets post.

En post: {"id", "vad": "hojd"|"matt", "varde", "niva", "kalla"} och för höjder "typ" och valfritt "rumstyp".
En post på högre nivå med samma id vinner. Saknas regler.json gäller ingenting här, och anroparen har egna grundvärden.
"""
import csv
import json
import re
import sys
from pathlib import Path

import egna_regler
import utplacering

HERE = Path(__file__).resolve().parent
NIVAER = ("standard", "firma", "verksamhet", "kund", "projekt", "rum")


def _grund():
    try:
        inbyggda = json.loads((HERE / "regler.json").read_text(encoding="utf-8")).get("regler") or []
    except (OSError, ValueError):
        inbyggda = []
    egna = egna_regler.regelposter()
    kanda = {p.get("id") for p in inbyggda} | set(utplacering.MATT)
    for p in egna:
        if p.get("id") not in kanda and not (p.get("vad") == "hojd" and p.get("typ")):
            egna_regler._varna(f"regeln «{p.get('id')}» styr ingenting: id:t finns inte (se regler.json), och en höjdregel med eget id kräver \"vad\": \"hojd\" och \"typ\".")
    return inbyggda + egna


def _verksamhet(meta):
    """Projektets verksamhet (förskola, restaurang …): ur meta, annars ur projektfilen som elplan har läst in."""
    e = next((m for m in (sys.modules.get("elplan"), sys.modules.get("__main__")) if hasattr(m, "CFG")), None)
    return (meta or {}).get("verksamhet") or (e.CFG.get("verksamhet") if e else None)


def poster(meta=None, rum_post=None):
    """{id: gällande post}. En post i meta.regler eller rummets regler behöver bara id och värde: resten ärvs."""
    egna = [dict(p, niva=p.get("niva") or "projekt") for p in ((meta or {}).get("regler") or [])]
    egna += [dict(p, niva="rum") for p in ((rum_post or {}).get("regler") or [])]
    ut = {}
    v = _verksamhet(meta)
    grund = [p for p in _grund() + egna if p.get("niva") != "verksamhet" or (v and p.get("verksamhet") == v)]
    for p in sorted(grund, key=lambda p: NIVAER.index(p["niva"]) if p.get("niva") in NIVAER else 0):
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


def _json(namn):
    return json.loads((HERE / namn).read_text(encoding="utf-8-sig"))


def kopplingar():
    """[(koppling, antal, [brutna])]: varje hänvisning mellan datafilerna följd till sitt mål.  En fil som saknas hoppas över."""
    import elplan
    def las(namn, nyckel, tomt):
        try:
            return _json(namn).get(nyckel) or tomt
        except (OSError, ValueError):
            return tomt
    typer = las("rumschecklistor.json", "rumstyper", {})
    alla = las("rumschecklistor.json", "alla_rum", [])
    alla = alla.get("punkter", []) if isinstance(alla, dict) else alla
    koder = {k for t in typer.values() for k in t.get("klasskod") or []}
    punkter = [p for t in typer.values() for p in t.get("punkter") or []]
    prod, regl = las("produkter.json", "produkter", []), las("regler.json", "regler", [])
    inne, recept = las("rumsinnehall.json", "typer", []), las("rumsrecept.json", "recept", {})
    rr_regler, rr_typer = las("rumsregler.json", "regler", []), las("rumsregler.json", "rumstyper", {})
    symboler = {s["id"] for s in las("symboler.json", "symboler", [])}
    lista = lambda x: x if isinstance(x, list) else [x]
    rader = [("produkt → symbol", [s for p in prod for s in lista(p.get("symbol")) if s], symboler),
             ("produkt → rumstyp", [x for p in prod for x in p.get("rum") or []], set(typer)),
             ("produkt → checkpunkt", [p["punkt"] for p in prod if p.get("punkt")], {p["id"] for p in punkter + alla}),
             ("regel → symbol", [x for r in regl for x in r.get("typ") or []], symboler),
             ("regel → rumstyp", [x for r in regl for x in r.get("rumstyp") or []], set(typer)),
             ("checkpunkt → ljusregel", [p["ur_regel"] for p in punkter if p.get("ur_regel")], {r["id"] for r in rr_regler}),
             ("rumsinnehåll → klasskod", [k for t in inne for k in t.get("klasskod") or [""]], koder),
             ("rumsinnehåll → symbol", [o["typ"] for t in inne for o in t.get("innehall") or []], symboler),
             ("rumsrecept → klasskod", [r.get("klasskod") for r in recept.values()], koder),
             ("ljusregler → klasskod", [k for k in rr_typer if not k.startswith("_")], koder),
             ("rumsnamn → klasskod", [k for k, _ in elplan.KLASSKOD_ORD], koder)]
    import ifc_arbetsmodell          # en felstavad klass är lika bruten som en saknad
    utan_ifc = [s["id"] for s in las("symboler.json", "symboler", [])
                if "ifc" not in s or (s["ifc"] and s["ifc"].partition(".")[0] not in ifc_arbetsmodell.IFC2X3)]
    ut = [(n, len(v), sorted({str(x) or "(saknar klasskod)" for x in v if x not in mal})) for n, v, mal in rader]
    ut.append(("symbol → IFC-klass", len(symboler), sorted(utan_ifc)))
    fil = HERE.parent.parent / "el-bibliotek" / "koder" / "bip.csv"          # byråns kodregister, finns inte överallt
    if not fil.exists():
        fil = HERE / "koddata" / "koder" / "bip.csv"                  # den öppna versionens kodutdrag
    if fil.exists():
        with fil.open(encoding="utf-8-sig", newline="") as fh:
            familjer = [r["kod"].split("-")[0] for r in csv.DictReader(fh, delimiter=";") if r.get("kod")]
        monster = [re.compile(re.sub("x", r"\\d", k) + "$") for k in familjer]          # registret skriver familjer: EA2xx
        bip = [s["bip"] for s in las("symboler.json", "symboler", []) if s.get("bip")]
        ut.append(("symbol → BIP-registret", len(bip), sorted({x for x in bip if not any(m.match(x) for m in monster)})))
    return ut


def kopplingar_text():
    ut = []
    for namn, antal, brutna in kopplingar():
        ut.append(f"{namn}: {antal} st, " + ("alla hänger ihop" if not brutna else f"{len(brutna)} mål saknas: " + ", ".join(brutna)))
    return "\n".join(ut)


def avvikelser(meta=None):
    """En rad per mått eller höjd som går emot en post på nivån standard."""
    grund = {p["id"]: p["varde"] for p in _grund() if p.get("niva") == "standard"}
    return [f"Regel: {i} är {p['varde']:g} mm ({p.get('niva')}), standarden anger {grund[i]:g} mm."
            for i, p in poster(meta).items() if i in grund and p["varde"] != grund[i]]
