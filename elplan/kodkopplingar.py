#!/usr/bin/env python3
"""BIP-, BSAB- och ATL-koder för symboler och materialrader (material, objektlista, IFC).

BIP kommer ur symboler.json. poster() ger en post per objekt med fasta fält (schema elplan-metadata/1); samma post
skrivs som JSON vid export och används i objektlistan.  Inga BSAB- eller ATL-koder skrivs in i den här filen.

 Inga tider räknas."""
import copy
import csv
import json
import math
import re
import uuid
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
# BIP-koder i symboler.json som är vårt förslag, inte kontrollerade mot beställare eller BIP-registrets mening
FORSLAG_BIP = {"uttag_perilex", "armatur_pir", "armatur_spegel", "armatur_spegel_enkel", "armatur_kok", "armatur_hall", "armatur_vagg",
               "armatur_vagg_dorr", "nodbel_vagg", "armlin_elrum", "armpanel", "armpanel_ip65", "armpanel_ip65_dali", "armpanel_pir",
               "golvvarme", "termostat"}
# när koden passar flera BIP-klasser (GT101: kanal, rum och rör): vilken symbolen menar
BIP_KLASS = {"termostat": "GT1xy"}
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
SCHEMA = "elplan-metadata/2"
CSV_RUBRIK = ["BIP", "BIP-status", "BSAB", "BSAB-kandidater", "ATL", "ATL-kandidater", "ATL-status"]      # alltid samma kolumner, tomma när uppgiften saknas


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


def _klasser(symbol, bip):
    ids = _traffar(bip)
    val = BIP_KLASS.get(symbol)
    return [i for i in ids if i.endswith("/" + val)] if val and any(i.endswith("/" + val) for i in ids) else ids


def rensa():
    """Töm uppslagsminnet (symbolerna kan ha ändrats). Registren läses om bara när _cache töms helt."""
    _cache.pop("_minne", None)


def koder(symbol="", bip="", montage="infälld"):
    """{bip, bip_klass, bip_status, bsab, bsab_kandidater, atl: [{kod, antal, delmoment}], atl_kandidater, atl_status}.
    bsab är ifylld bara när koden pekar på en enda BIP-klass; annars ligger möjligheterna i bsab_kandidater."""
    minne = _cache.setdefault("_minne", {})
    nyckel = (symbol, bip, montage)
    if nyckel not in minne:
        status = ""
        if not bip and symbol:
            bip = symbol_bip().get(symbol, "")
            status = ("förslag" if symbol in EXTRA_BIP or symbol in FORSLAG_BIP else "symbol") if bip else ""
        elif bip:
            status = "förslag"
        klasser = _klasser(symbol, bip) if bip else []
        bsab = _lankat("koder/lank_bip_bsab.csv", klasser)
        valda, kand, atl_status = _atl(symbol, bip, montage)
        en = len(klasser) == 1
        minne[nyckel] = {"bip": bip, "bip_klass": klasser[0].rsplit("/", 1)[-1] if en else "", "bip_status": status,
                         "bsab": bsab if en else [], "bsab_kandidater": [] if en else bsab,
                         "atl": valda, "atl_kandidater": kand, "atl_status": atl_status}
    return json.loads(json.dumps(minne[nyckel]))      # egen kopia: anroparen får ändra utan att minnet påverkas


def for_rad(post, symbol="", montage="infälld"):
    """Koder för en rad i materialförteckningen."""
    if symbol:
        return koder(symbol, montage=montage)
    return koder(bip=next((b for start, b in RADER_BIP if post.startswith(start)), ""))


def csv_varden(r):
    """Kolumnerna i CSV_RUBRIK."""
    return [r.get("bip", ""), r.get("bip_status", ""), "|".join(r.get("bsab") or []), "|".join(r.get("bsab_kandidater") or []),
            "|".join(f"{a['kod']}*{a['antal']}" for a in r.get("atl") or []), "|".join(r.get("atl_kandidater") or []),
            r.get("atl_status", "")]


def kort(r):
    """"""
    return " · ".join(f"{n} {x}" for n, x in (("BIP", r.get("bip")), ("BSAB", ", ".join(r.get("bsab") or [])),
                                              ("ATL", ", ".join(a["kod"] for a in r.get("atl") or []))) if x)


def projekt_id(E, skapa=False):
    """Fast id för projektet, i filen projekt_id.txt bredvid placeringen: följer med mappen och ändras inte om namnet gör det."""
    fil = Path(E.PLACERING_FIL).with_name("projekt_id.txt")
    if fil.exists():
        return fil.read_text(encoding="utf-8").strip()
    if not skapa:
        return ""
    ny = uuid.uuid4().hex
    fil.parent.mkdir(parents=True, exist_ok=True)
    fil.write_text(ny + "\n", encoding="utf-8")
    return ny


PRODUKTFALT = ("tillverkare", "artikelnr", "e_nr")
PRODUKT_RUBRIK = ["Tillverkare", "Artikelnummer"]


def produkt(pl, o, prefix):
    """{tillverkare, artikelnr, e_nr} för ett objekt: objektets eget värde går före typens (meta.typer[prefix])."""
    typ = ((pl.get("meta") or {}).get("typer") or {}).get(prefix) or {}
    return {f: str(o.get(f) or typ.get(f) or "").strip() for f in PRODUKTFALT}


def _tom(v):
    return None if v in ("", "ej angiven", "ej angivet", "ingen grupp", None) else v


def _linje(E, o):
    """Uppgifterna för ett linjeobjekt (stege, ränna, rör, kabel)."""
    p = [[round(a), round(b)] for a, b in o["pts"]]
    ut = {"punkter_mm": p, "langd_plan_mm": round(sum(math.dist(a, b) for a, b in zip(p, p[1:])))}
    if o["typ"] == "armranna":
        ut["bredd_mm"] = E.armranna_bredd(o)
    elif o.get("bredd"):
        ut["bredd_mm"] = o["bredd"]
    if o["typ"] == "markror":
        ut.update(dim_mm=o.get("dim"), antal_ror=E.markror_antal(o))
    if o.get("lodrat"):
        ut.update(lodrat=True, h_ovre_mm=o.get("h_ovre"))
    if o.get("till"):
        ut["till"] = o["till"]
    return ut


def dokument(E, pl, pid=""):
    """Metadata för hela projektet, schema elplan-metadata/2 (se metadata_schema.json). Varje uppgift står på ett ställe:
    typ+montage bär koderna, gruppen bär säkring och kabel, objektet bär det egna och pekar på de andra."""
    rensa()
    pl = copy.deepcopy(pl)
    E.tilldela_id(pl)
    syms = {s["id"]: s for s in E.symboler()}
    meta = pl.get("meta") or {}
    typer, grupper, objekt = {}, {}, []
    for g, info in (pl.get("grupper") or {}).items():
        sak = str(info.get("sakring", "")).strip()
        grupper[g] = {"sakring": _tom(sak), "sakring_a": E._sak_ampere(sak), "kabel": _tom(E.grupp_kabeltext(info)),
                      "matar": _tom(str(info.get("matar", "")).strip())}
    for o in pl.get("objekt", []):
        t = o.get("typ")
        if t in ("moln", "text") or t in E.VANING_TYPER or o.get("koppling"):      # anteckningar och pilar är inga saker
            continue
        linje = "pts" in o and "x" not in o
        montage = "utanpåliggande" if E.monteras_utanpa(o, pl) else "infälld"
        tn = f"{t}/{montage}"
        sym = syms.get(t)
        if tn not in typer:
            typer[tn] = {"typ": t, "montage": montage, "namn": sym["namn"] if sym else t, **koder(t, montage=montage)}
        x, y = o["pts"][0] if linje else (o.get("x", 0), o.get("y", 0))
        h, kalla = (None, "") if linje else E.hojd_for_export(pl, o)
        if linje and o.get("h") is not None:
            h, kalla = o["h"], "objektet"
        oid = o.get("id")
        prefix = E.id_prefix(t, syms)
        egna = dict(o.get("egenskaper") or {})
        styr = [s.strip() for s in str(egna.pop("styr", "")).split(",") if s.strip()]
        g = o.get("grupp") or ""
        if g and g not in grupper:
            grupper[g] = {"sakring": None, "sakring_a": None, "kabel": None, "matar": None}
        post = {"nyckel": f"{pid}/{oid}" if pid and oid else None, "id": oid, "typ_nyckel": tn, "status": "befintlig" if o.get("bef") else "ny",
                "grupp": g or None, "rum": _tom(E.rum_for(pl, x, y)), "x_mm": round(x), "y_mm": round(y), "rot_grader": o.get("rot", 0),
                "hojd_mm": h, "hojd_kalla": kalla or None,
                **{f: _tom(v) for f, v in produkt(pl, o, prefix).items()},
                "styr": styr, "egenskaper": egna}
        if linje:
            post.update(_linje(E, o))
        objekt.append(post)
    objekt.sort(key=lambda p: (p["id"] or "~", p["typ_nyckel"], p["x_mm"], p["y_mm"]))
    return {"schema": SCHEMA,
            "projekt": {"id": pid or None, "namn": str(E.CFG.get("namn") or ""), "plan": _tom((E.CFG.get("ifc") or {}).get("plan")),
                        "enhet_langd": "mm", "koordinater": "programmets ritningskoordinater; en DXF med omräknat koordinatsystem avviker, koppla på id"},
            "typer": dict(sorted(typer.items())), "grupper": dict(sorted(grupper.items())),
            "rum": [{"namn": r.get("namn"), "kontur_mm": r.get("kontur")} for r in meta.get("rum") or []],
            "objekt": objekt}


def objektpost(E, pl, i):
    """Metadatan för objektet pl['objekt'][i], för sidan: {objekt, typ, grupp} ur samma dokument som skrivs till fil,
    eller {} för anteckningar och pilar."""
    o = pl["objekt"][i]
    d = dokument(E, {**pl, "objekt": [o]}, projekt_id(E))
    if not d["objekt"]:
        return {}
    post = d["objekt"][0]
    if not o.get("id"):      # inget id än: hitta inte på ett nummer
        post["id"] = post["nyckel"] = None
    return {"schema": d["schema"], "objekt": post, "typ": d["typer"][post["typ_nyckel"]], "grupp": d["grupper"].get(post["grupp"])}


def skriv_json(E, pl, mal):
    mal.parent.mkdir(parents=True, exist_ok=True)
    mal.write_text(json.dumps(dokument(E, pl, projekt_id(E, skapa=True)), ensure_ascii=False, indent=1), encoding="utf-8")
    return mal
