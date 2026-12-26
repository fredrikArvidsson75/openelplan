#!/usr/bin/env python3
"""BIP-, BSAB- och ATL-koder för symboler och materialrader (material, objektlista, IFC).

BIP kommer ur symboler.json. poster() ger en post per objekt med fasta fält (schema elplan-metadata/1); samma post
skrivs som JSON vid export och används i objektlistan.  Inga BSAB- eller ATL-koder skrivs in i den här filen.

 Inga tider räknas."""
import copy
import csv
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
EL = HERE.parent.parent / "el-bibliotek"
if not (EL / "koder" / "lank_bip_bsab.csv").exists():
    EL = HERE / "koddata"      # den öppna versionen: bara koder och kopplingar, se koddata/KALLOR.txt

# BIP-koder som bara används i listorna. De får INTE in i symboler.json: där styr bip objektens id, och befintliga
# ritningar skulle byta beteckning.
EXTRA_BIP = {
    "lamputtag": "XD301", "lamputtag_vagg": "XD301", "trappbrytare": "QA101", "tryckknapp": "QA101", "tryckknapp4": "QA101",
    "tomdosa": "UC101", "modbus_imd": "UC101", "matare_el_imd": "PG101", "gateway": "D0K601", "drivdon": "TA601",
    "nodsignal_lampa": "H5P201", "nodsignal_aterstall": "H5S101", "nodsignal_knapp": "H5S201", "nodsignal_parontryck": "H5S201",
}
# materialrader som inte är en symbol: början på postens namn -> BIP-kod
RADER_BIP = [("Kabelstege", "UB201"), ("Armaturskena", "UB801"), ("Markrör", "UC801"), ("Gruppledning", "WD101"),
             ("Kabel till utanpåliggande", "WD101"), ("Apparatdosa", "UC101"), ("Takdosa", "UC101")]

_cache = {}


def _csv(fil):
    if fil not in _cache:
        p = EL / fil
        _cache[fil] = list(csv.DictReader(p.open(encoding="utf-8-sig", newline=""), delimiter=";")) if p.exists() else []
    return _cache[fil]


symbolkalla = None      # elplan.symboler när programmet är laddat (tar med användarens egna symboler)
SCHEMA = "elplan-metadata/1"
CSV_RUBRIK = ["BIP", "BSAB", "ATL", "ATL-kandidater", "ATL-status"]      # alltid samma kolumner, tomma när uppgiften saknas


def _symboler():
    if symbolkalla:
        return symbolkalla()
    return json.loads((HERE / "symboler.json").read_text(encoding="utf-8-sig"))["symboler"]


def symbol_bip():
    ut = {s["id"]: s["bip"] for s in _symboler() if s.get("bip") and s["bip"] != "ANSL"}      # ANSL är ingen BIP-kod
    return {**EXTRA_BIP, **ut}


def har_register():
    return bool(_csv("koder/bip.csv"))


def _traffar(bip):
    """BIP-registrets id för en symbolkod (XD102 passar XD1xx)."""
    ut = []
    for r in _csv("koder/bip.csv"):
        m = re.sub(r"-i$", "", r["kod"])
        if (r["ar_lov"] == "ja" and r["huvudgrupp"] in ("El", "Tele", "Styr") and len(m) == len(bip)
                and all(a == b or (a in "xyz" and b.isdigit()) for a, b in zip(m, bip))):
            ut.append(r["id"])
    return ut


def _lankat(fil, ids):
    return sorted({r["till"] for r in _csv(fil) if r["fran"] in ids and r["till"]})


def _atl(symbol, bip, montage):
    """(valda rader, kandidater, status). Valda = raderna i atl_koppling.csv för symbolen och montaget."""
    rader = [r for r in _csv("atl/atl_koppling.csv") if r["symbol"] == symbol and re.match(r"\d", r["atl_kod"] or "")
             and r["variant"] in ("", montage)]
    if rader:
        valda = []
        for r in rader:
            p = {"kod": r["atl_kod"], "antal": int(r["antal"] or 1), "delmoment": r["delmoment"]}
            if p not in valda:
                valda.append(p)
        return valda, [], ", ".join(sorted({r["status"] for r in rader}))
    grupper = _lankat("koder/lank_bip_atl.csv", _traffar(bip)) if bip else []
    return [], grupper, ("kandidater" if grupper else "")


def har_montagevarianter(symbol):
    return any(r["symbol"] == symbol and r["variant"] for r in _csv("atl/atl_koppling.csv"))


def koder(symbol="", bip="", montage="infälld"):
    """{bip, bip_status, bsab: [], atl: [{kod, antal, delmoment}], atl_kandidater: [], atl_status}."""
    status = ""
    if not bip and symbol:
        bip = symbol_bip().get(symbol, "")
        status = ("förslag" if symbol in EXTRA_BIP else "symbol") if bip else ""
    elif bip:
        status = "förslag"
    bsab = _lankat("koder/lank_bip_bsab.csv", _traffar(bip)) if bip else []
    valda, kand, atl_status = _atl(symbol, bip, montage)
    return {"bip": bip, "bip_status": status, "bsab": bsab, "atl": valda, "atl_kandidater": kand, "atl_status": atl_status}


def for_rad(post, symbol="", montage="infälld"):
    """Koder för en rad i materialförteckningen."""
    if symbol:
        return koder(symbol, montage=montage)
    return koder(bip=next((b for start, b in RADER_BIP if post.startswith(start)), ""))


def csv_varden(r):
    """Kolumnerna i CSV_RUBRIK."""
    return [r.get("bip", ""), "|".join(r.get("bsab") or []), "|".join(f"{a['kod']}*{a['antal']}" for a in r.get("atl") or []),
            "|".join(r.get("atl_kandidater") or []), r.get("atl_status", "")]


def kort(r):
    """"""
    v = csv_varden(r)
    atl = ", ".join(a["kod"] for a in r.get("atl") or [])
    return " · ".join(f"{n} {x}" for n, x in (("BIP", v[0]), ("BSAB", v[1].replace("|", ", ")), ("ATL", atl)) if x)


def poster(E, pl):
    """En post per objekt, alltid med samma fält. Det är det här som ska kunna läsas av andra program och jämföras mellan projekt."""
    pl = copy.deepcopy(pl)
    E.tilldela_id(pl)
    rader = {r["id"]: r for r in E.objektlista(pl)}
    projekt = str(E.CFG.get("namn") or "")
    ut = []
    for o in pl.get("objekt", []):
        r = rader.get(o.get("id"))
        if r is None:
            continue
        montage = "utanpåliggande" if E.monteras_utanpa(o, pl) else "infälld"
        h = E.hojd_for_export(pl, o)[0] if "x" in o else None
        ut.append({"nyckel": f"{projekt}/{o['id']}", "id": o["id"], "typ": o["typ"], "namn": r["post"],
                   "rum": "" if r["rum"] == "ej angivet" else r["rum"], "x_mm": r["x"], "y_mm": r["y"], "hojd_mm": h, "montage": montage,
                   "grupp": "" if r["grupp"] == "ingen grupp" else r["grupp"],
                   "sakring": "" if r["sakring"] == "ej angiven" else r["sakring"],
                   "kabel": "" if r["kabel"] == "ej angiven" else r["kabel"], "e_nr": r["e_nr"],
                   **{k: r[k] for k in ("bip", "bip_status", "bsab", "atl", "atl_kandidater", "atl_status")}})
    return ut


def skriv_json(E, pl, mal):
    mal.parent.mkdir(parents=True, exist_ok=True)
    mal.write_text(json.dumps({"schema": SCHEMA, "projekt": str(E.CFG.get("namn") or ""), "objekt": poster(E, pl)},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    return mal
