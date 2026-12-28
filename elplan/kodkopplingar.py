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
             ("Kabel till utanpåliggande", "WD101"),
             ("Kabel Cat", "WG301"),      # BIP för datakabel och huvudbrytare är förslag, inte bekräftade
              ("Kabel 3G", "WD101"), ("Gruppsäkring", "FC101"), ("Jordfelsbrytare", "FB201"), ("Huvudbrytare", "QB201"),
             ("Överspänningsskydd", "FA101"), ("PUS-plint", "XE201"), ("Färdigdragen slang", "UB101"), ("Rör ", "UB101"), ("Apparatdosa", "UC101"), ("Takdosa", "UC101")]

_cache = {}


def _csv(fil):
    if fil not in _cache:
        p = EL / fil
        _cache[fil] = list(csv.DictReader(p.open(encoding="utf-8-sig", newline=""), delimiter=";")) if p.exists() else []
    return _cache[fil]


symbolkalla = None      # elplan.symboler när programmet är laddat (tar med användarens egna symboler)
SCHEMA = "elplan-metadata/3"
KODSYSTEM = {"BIP": "ej angiven", "BSAB": "BSAB 96", "ATL": "2019"}      # utgåva per kodsystem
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


_ROR = [("6.508.100", "rör i regelvägg"), ("6.515.100", "tillägg flexibel slang med kabel")]
RADER_ATL = [("Kabel Cat", [("7.537.100", "datakabel")]), ("Kabel 3G", [("7.510.100", "installationskabel")]),
             ("Kabel till utanpåliggande", [("7.510.100", "installationskabel")]), ("PUS-plint", [("7.531.150", "jordningsskena")]),
             ("Färdigdragen slang", _ROR), ("Rör ", _ROR), ("Apparatdosa", [("6.538.100", "dosa i regelvägg")]),
             ("Takdosa", [("6.538.120", "dosa i tak")]), ("Gruppsäkring", []), ("Jordfelsbrytare", []), ("Huvudbrytare", [])]


def for_rad(post, symbol="", montage="infälld"):
    """Koder för en rad i materialförteckningen."""
    if symbol:
        return koder(symbol, montage=montage)
    ut = koder(bip=next((b for start, b in RADER_BIP if post.startswith(start)), ""))
    valda = next((v for start, v in RADER_ATL if post.startswith(start)), None)
    if valda is not None:
        ut.update(atl=[{"kod": k, "antal": 1, "delmoment": d} for k, d in valda], atl_kandidater=[], atl_status="förslag" if valda else "")
    return ut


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


def serier():
    """serier.json: brytarserier och sortiment. Egna kataloger i serier_egna.json går före (samma id ersätter)."""
    if "_serier" not in _cache:
        d = json.loads((HERE / "serier.json").read_text(encoding="utf-8"))
        egna = HERE / "serier_egna.json"
        if egna.exists():
            e = json.loads(egna.read_text(encoding="utf-8"))
            nya = {s["id"]: s for s in e.get("serier") or []}
            d["serier"] = [nya.pop(s["id"], s) for s in d["serier"]] + list(nya.values())
        _cache["_serier"] = d
    return _cache["_serier"]


def vald_serie(pl, slag="brytarserie"):
    """Projektets valda serie av ett slag (meta.serier: brytarserie, centralserie) eller None."""
    vald = ((pl.get("meta") or {}).get("serier") or {}).get(slag)
    return next((s for s in serier()["serier"] if s["id"] == vald and s["slag"] == slag), None) if vald else None


def serie_for(pl, roll):
    """Den valda serien som rollen hör till: en roll är en brytarserie om den inte säger annat."""
    return vald_serie(pl, serier()["roller"][roll].get("slag", "brytarserie")) if roll else None


def serieroll(typ_id):
    return next((r for r, d in serier()["roller"].items() if typ_id in d["symboler"]), None)


def serieprodukt(pl, o, utanpa=False):
    """{tillverkare, artikelnr, e_nr} ur den valda serien, eller {} när serien saknar rollen. Befintligt får ingen produkt,
    och det som monteras utanpå får ingen infälld apparat (hörnboxen är själv utanpåliggande)."""
    roll = serieroll(o.get("typ"))
    s = serie_for(pl, roll)
    art = s and roll and not o.get("bef") and not (utanpa and roll != "hornbox") and s["roller"].get(roll)
    if not art:
        return {}
    return {"tillverkare": s["tillverkare"], **{f: " + ".join(x[f] for x in art if x.get(f)) for f in ("artikelnr", "e_nr")}}


def serienot(pl, typ_id, montage, produktfalt):
    """Anmärkningen på en materialrad: lucka i serien, eget val som avviker, eller ram som köps separat."""
    roll = serieroll(typ_id)
    s = serie_for(pl, roll)
    if not s or not roll or (montage == "utanpåliggande" and roll != "hornbox"):
        return ""
    art = s["roller"].get(roll)
    egen = any(produktfalt.values())
    ur_serien = bool(art) and all(produktfalt.get(f) == " + ".join(x[f] for x in art if x.get(f)) for f in ("artikelnr", "e_nr"))
    if egen and not ur_serien:
        return f"eget val, inte ur serien {s['namn']}"
    if not art:
        return f"saknas i serien {s['namn']} (!)"
    return "ramen räknas på egen rad" if any(x.get("ram") == "separat" for x in art) else ""


def dosor(pl, o):
    """Antal apparatdosor för en apparat: serien kan bygga en apparat av flera (två enkeluttag i 2-ram). Egen produkt: en."""
    s = serie_for(pl, serieroll(o.get("typ")))
    if not s or any(o.get(f) for f in PRODUKTFALT) or not serieprodukt(pl, o):
        return 1
    return (s.get("dosor") or {}).get(serieroll(o.get("typ")), 1)


def produkt(pl, o, prefix, utanpa=False):
    """{tillverkare, artikelnr, e_nr} för ett objekt: objektets eget värde går före typens (meta.typer[prefix]), som går före
    den valda serien. Har objektet eller typen något eget blandas seriens nummer inte in."""
    typ = ((pl.get("meta") or {}).get("typer") or {}).get(prefix) or {}
    eget = {f: str(o.get(f) or typ.get(f) or "").strip() for f in PRODUKTFALT}
    return eget if any(eget.values()) else {**eget, **serieprodukt(pl, o, utanpa)}


OVRIGA_FALT = ("systemkod", "systemnamn", "ip_klass", "bpd")      # matas in som produktfälten, per objekt eller typ


def falt():
    """metadata_falt.json: egenskapernas förklaringar och beställarnas kravprofiler."""
    if "_falt" not in _cache:
        _cache["_falt"] = json.loads((HERE / "metadata_falt.json").read_text(encoding="utf-8"))
    return _cache["_falt"]


def inmatade(pl, o, prefix, utanpa=False):
    typ = ((pl.get("meta") or {}).get("typer") or {}).get(prefix) or {}
    return {**{f: str(o.get(f) or typ.get(f) or "").strip() for f in OVRIGA_FALT}, **produkt(pl, o, prefix, utanpa)}


def plannamn(E):
    """Våningens namn i JSON-filen och BIP:s StoreyName."""
    return str((E.CFG.get("ifc") or {}).get("plan") or (E.CFG.get("arbetsmodell") or {}).get("vaning") or "")      # tomt = inte angivet


def bsabe_koder(E):
    """Teknikområdenas BSAB-koder: ifc_bsab.json (följer inte med den öppna versionen); projektfilens ifc.bsab går före."""
    fil = HERE / "ifc_bsab.json"
    ur_fil = json.loads(fil.read_text(encoding="utf-8")) if fil.exists() else {}
    return {**ur_fil, **((E.CFG.get("ifc") or {}).get("bsab") or {})}


def omrade(sym, typ_id):
    if typ_id in ("kabelstege", "armranna"):
        return "kanalisation"
    return "tele" if "TELE" in str((sym or {}).get("lager", "")).upper() else "el"


def bip_egenskaper(post, typ, plan, bsabe):
    """IFC-uppsättningen BIP för ett objekt, med beställarnas namn. Bara fastlagda värden; det som saknas utelämnas."""
    v = {"TypeID": typ["bip"] if _traffar(typ["bip"]) else "",      # interna förkortningar (KK, MBK …) är inga BIP-koder
          "BSABe": bsabe.get(post["omrade"]), "BSABwr": ", ".join(typ["bsab"]), "ObjectID": post["id"],
         "TypeDescription": typ["namn"], "SpaceName": post["rum"], "SpaceNumber": post["rumsnummer"], "StoreyName": plan,
         "Central": post["central"], "Gruppnamn": post["grupp"], "SystemCode": post["systemkod"], "SystemID": post["systemkod"],
         "SystemName": post["systemnamn"], "StatusConstruction": "Bef" if post["status"] == "befintlig" else "Nytt",
         "Manufacturer": post["tillverkare"], "ArticleNumber": post["e_nr"], "IPClass": post["ip_klass"], "BPD": post["bpd"]}
    return {n: str(x) for n, x in v.items() if x}


def saknas(post, profil):
    """(saknas nu, fylls i till relationshandlingen) för ett objekt enligt beställarens profil."""
    p = falt()["profiler"][profil]
    ej = set()
    if post["omrade"] != "el" or post["typ_nyckel"].startswith("central/"):
        ej = {"Central", "Gruppnamn"}      # centralen matas inte av en egen grupp, tele och kanalisation hör inte till en elgrupp
    har = post["bip_egenskaper"]
    return tuple([n for n in p[k] if n not in har and n not in ej] for k in ("projektering", "relation"))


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


def poster(E, pl, pid="", plan=None, bsabe=None):
    """(dokumentet, {objektets plats i pl["objekt"]: posten}). Metadata för hela projektet, schema elplan-metadata/3 (se metadata_schema.json). Varje uppgift står på ett ställe:
    typ+montage bär koderna, gruppen bär säkring och kabel, objektet bär det egna och pekar på de andra."""
    rensa()
    pl = copy.deepcopy(pl)
    E.tilldela_id(pl)
    syms = {s["id"]: s for s in E.symboler()}
    meta = pl.get("meta") or {}
    plan = plannamn(E) if plan is None else plan
    bsabe = bsabe or bsabe_koder(E)
    typer, grupper, objekt, per_plats = {}, {}, [], {}
    nummer = meta.get("rumsnummer") or {}
    centraler = [o.get("id") for o in pl.get("objekt", []) if o.get("typ") == "central"]      # även befintliga, som saknar id
    for g, info in (pl.get("grupper") or {}).items():
        sak = str(info.get("sakring", "")).strip()
        grupper[g] = {"sakring": _tom(sak), "sakring_a": E._sak_ampere(sak), "kabel": _tom(E.grupp_kabeltext(info)),
                      "matar": _tom(str(info.get("matar", "")).strip())}
    for plats, o in enumerate(pl.get("objekt", [])):
        t = o.get("typ")
        if t in ("moln", "text") or t in E.VANING_TYPER or o.get("koppling"):      # anteckningar och pilar är inga saker
            continue
        linje = "pts" in o and "x" not in o
        montage = "utanpåliggande" if E.monteras_utanpa(o, pl) else "infälld"
        tn = f"{t}/{montage}"
        sym = syms.get(t)
        if tn not in typer:
            typer[tn] = {"typ": t, "montage": montage, "namn": sym["namn"] if sym else t, **koder(t, montage=montage)}
            if not typer[tn]["bip"] and _traffar(getattr(E, "BIP_UTAN_SYMBOL", {}).get(t, "")):      # linjeobjekt utan symbol; bara riktiga BIP-koder
                typer[tn].update(koder(bip=E.BIP_UTAN_SYMBOL[t]))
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
                **{f: _tom(v) for f, v in inmatade(pl, o, prefix, E.monteras_utanpa(o, pl)).items()},
                "omrade": omrade(sym, t), "rumsnummer": None, "central": None,
                "styr": styr, "egenskaper": egna}
        if linje:
            post.update(_linje(E, o))
        post["rumsnummer"] = _tom(str(nummer.get(post["rum"], "")).strip()) if post["rum"] else None
        if g:      # gruppens angivna central, annars projektets enda
            post["central"] = ((pl.get("grupper") or {}).get(g) or {}).get("central") or (centraler[0] if len(centraler) == 1 else None)
        post["bip_egenskaper"] = bip_egenskaper(post, typer[tn], plan, bsabe)
        per_plats[plats] = post
        objekt.append(post)
    objekt.sort(key=lambda p: (p["id"] or "~", p["typ_nyckel"], p["x_mm"], p["y_mm"]))
    return ({"schema": SCHEMA,
            "projekt": {"id": pid or None, "namn": str(E.CFG.get("namn") or ""), "plan": plan or None,
                        "kodsystem": KODSYSTEM,
                        "enhet_langd": "mm", "koordinater": "programmets ritningskoordinater; en DXF med omräknat koordinatsystem avviker, koppla på id"},
            "typer": dict(sorted(typer.items())), "grupper": dict(sorted(grupper.items())),
            "rum": [{"namn": r.get("namn"), "kontur_mm": r.get("kontur")} for r in meta.get("rum") or []],
            "objekt": objekt}, per_plats)


def dokument(E, pl, pid=""):
    return poster(E, pl, pid)[0]


def exempel(typ_id="", post=""):
    """Exempelprodukter för symbolen ur produktexempel.json. De väljs av den som ritar och fylls aldrig i av sig själva."""
    fil = HERE / "produktexempel.json"
    rader = json.loads(fil.read_text(encoding="utf-8"))["produkter"] if fil.exists() else []
    ut = [r for r in rader if typ_id in r["symbol"] or (post and r.get("rad") and (post == r["rad"] or (r["rad"].endswith(",") and post.startswith(r["rad"]))))]
    roll = serieroll(typ_id) if typ_id else None
    for s in serier()["serier"] if roll else []:
        art = s["roller"].get(roll)
        if art:      # en rad per serie: delarna (insats, vippa) hör ihop och väljs tillsammans
            ut.append({"symbol": [typ_id], "tillverkare": s["tillverkare"], "namn": art[0]["namn"] if len(art) == 1 else s["namn"],
                       **{f: " + ".join(x[f] for x in art if x.get(f)) for f in ("artikelnr", "e_nr")}, "ip_klass": "",
                       "lank": art[0].get("lank") or s["lank"], "kontrollerad": art[0].get("kontrollerad", "")})
    return ut


DOSRADER = {"Apparatdosa 70 mm": ("apparatdosa", "vagg"), "Takdosa 80 mm": ("takdosa", "tak")}
GIPS_STANDARD = {"vagg": 2, "tak": 1}
GIPSNAMN = {1: "enkelgips", 2: "dubbelgips", 3: "trippelgips", "betong": "betong"}


def dosval(pl, r):
    """Dosraden får den valda dosseriens del för projektets gips (meta.gips: {vagg, tak} = 1, 2, 3 eller "betong").
    Saknar serien en dosa för gipset står det på raden, och inget nummer gissas."""
    s = vald_serie(pl, "dosserie")
    if not s or r["post"] not in DOSRADER:
        return
    roll, yta = DOSRADER[r["post"]]
    gips = ((pl.get("meta") or {}).get("gips") or {}).get(yta, GIPS_STANDARD[yta])
    namn = GIPSNAMN.get(gips, str(gips))
    x = next((d for d in s["roller"].get(roll, []) if gips in d["gips"]), None)
    if x:
        r.update(tillverkare=s["tillverkare"], artikelnr=x.get("artikelnr", ""), e_nr=x.get("e_nr", ""))
    r["anm"] = "; ".join(t for t in (r.get("anm"), namn if x else f"ingen dosa i serien {s['namn']} för {namn} (!)") if t)


def radprodukter(pl, rader):
    """Exempel och valda produkter för materialrader utan objekt (dosor, kabel): meta.radprodukt[<radens post>]."""
    valda = (pl.get("meta") or {}).get("radprodukt") or {}
    for r in rader:
        if "tillverkare" in r:      # symbol-, stege- och skenrader får produkten från objekten
            continue
        if not any((valda.get(r["post"]) or {}).values()):      # eget nummer på raden går före dosserien
            dosval(pl, r)
        ex = exempel(post=r["post"])
        if ex:
            r["exempel"] = ex
        r.update({f: v for f, v in (valda.get(r["post"]) or {}).items() if f in PRODUKTFALT and v})
    return rader


def objektpost(E, pl, i):
    """Metadatan för objektet pl['objekt'][i], för sidan: {objekt, typ, grupp, krav} ur samma dokument som skrivs till fil,
    eller {} för anteckningar och pilar."""
    d, per_plats = poster(E, pl, projekt_id(E))
    post = per_plats.get(i)
    if not post:
        return {}
    ut = {"exempel": exempel(pl["objekt"][i].get("typ")), "forklaringar": falt()["egenskaper"], "schema": d["schema"], "objekt": post, "typ": d["typer"][post["typ_nyckel"]], "grupp": d["grupper"].get(post["grupp"])}
    profil = (pl.get("meta") or {}).get("krav_profil")
    if not pl["objekt"][i].get("id"):      # inget id än: hitta inte på ett nummer
        post["id"] = post["nyckel"] = None
        post["bip_egenskaper"].pop("ObjectID", None)
    if profil in falt()["profiler"]:
        nya = [p for p in d["objekt"] if p["status"] == "ny"]
        hela = {}
        for p in nya:
            for n in saknas(p, profil)[0]:
                hela[n] = hela.get(n, 0) + 1
        nu, sen = saknas(post, profil)
        forslag = ["TypeID"] if d["typer"][post["typ_nyckel"]]["bip_status"] == "förslag" and "TypeID" in post["bip_egenskaper"] else []
        ut["krav"] = {"forslag": forslag, "profil": profil, "kalla": falt()["profiler"][profil]["kalla"], "saknas": nu, "relation": sen,
                      "finns_inte": falt()["profiler"][profil]["finns_inte"], "hela": hela, "antal": len(nya)}
    return ut


def skriv_json(E, pl, mal):
    mal.parent.mkdir(parents=True, exist_ok=True)
    mal.write_text(json.dumps(dokument(E, pl, projekt_id(E, skapa=True)), ensure_ascii=False, indent=1), encoding="utf-8")
    return mal
