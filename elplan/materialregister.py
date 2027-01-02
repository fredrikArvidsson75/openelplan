"""Materialregistret: allt OpenElplan vet om produkter, sökbart på ett ställe, och kontrollen att det hänger ihop.

    python elplan.py --material ORD     sök artikel, roll, serie, E-nummer, BIP eller ATL
    python elplan.py --materialkoll     fel i datafilerna och luckor, i klartext

Uppbyggnaden, uppifrån och ner:
  symbol (symboler.json)  bär BIP, BSAB och ATL (kodkopplingar.koder). Koder lagras ALDRIG på roll, serie eller artikel.
  roll   (serier.json "roller")  vad en apparat är i en serie: vilka symboler den täcker, och "krav" (t.ex. 2 portar Cat 6 UTP).
                                 Varje symbol hör till högst en roll.
  serie  (serier.json + serier_egna.json)  roll -> delar. En apparat kan vara flera delar (insats, vippa); "antal" per del,
                                 "dosor" när apparaten byggs av flera dosor, "fack" i ramen.
  val    (placeringens meta.serier = {"brytarserie": id})  byter alla nummer på en gång. Egen produkt på objektet går före.
  kataloger (elko_katalog.json, jung_ls_katalog.json, plejd_katalog.json, produktexempel.json)  råmaterial att söka i och
                                 bygga serier av. Saknas en fil hoppas den över.

Lägga till: en artikel eller serie skrivs i serier_egna.json i samma form som serier.json (går före, exporteras inte),
med "kontrollerad" = källa och datum. Kör --materialkoll efteråt.
"""
import json, re
from pathlib import Path

import kodkopplingar as K

HERE = Path(__file__).resolve().parent
ENUMMER = re.compile(r"\d\d \d{3} \d\d$")


def _las(namn):
    f = HERE / namn
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def _koder(symboler):
    k = [K.koder(s) for s in symboler]
    return {"bip": sorted({x["bip"] for x in k if x["bip"]}), "bsab": sorted({b for x in k for b in x["bsab"]}),
            "atl": sorted({a["kod"] for x in k for a in x["atl"]})}


# Jungs rubriker -> symbol. Delar (insats, mittplatta) räknas till apparatens symbol; övrigt får ingen symbol och inga koder.
JUNG_RUBRIK = [(r"^1-gang (switch|push-button).*\(insert\)|^1-gang rocker", "trappbrytare"),
               (r"^2-gang switch.*\(insert\)|^2-gang rocker", "vaxelbrytare"),
               (r"^SCHUKO® socket|^JUNG HOME SCHUKO® socket", "uttag1"), (r"^2-gang SCHUKO", "uttag_dubbel"),
               (r"modular jack", "datauttag")]


def index():
    """[{kalla, tillverkare, namn, artikelnr, e_nr, serie, roll, symboler, bip, bsab, atl, lank, kontrollerad, sida}]."""
    d, ut = K.serier(), []

    def post(kalla, symboler=(), roll="", **f):
        ut.append({"kalla": kalla, "tillverkare": "", "namn": "", "artikelnr": "", "e_nr": "", "serie": "", "roll": roll,
                   "lank": "", "kontrollerad": "", "sida": "", "symboler": list(symboler), **_koder(symboler), **f})

    for s in d["serier"]:
        for roll, delar in s["roller"].items():
            for x in delar:
                post("serie", d["roller"].get(roll, {}).get("symboler", []), roll, serie=s["id"], tillverkare=s["tillverkare"],
                     **{n: x.get(n, "") for n in ("namn", "artikelnr", "e_nr", "lank", "kontrollerad")})
    for x in _las("produktexempel.json").get("produkter", []):
        post("produktexempel.json", x.get("symbol", []), **{n: x.get(n, "") for n in ("tillverkare", "namn", "artikelnr", "e_nr", "lank", "kontrollerad")})
    import bibliotek                    # användarens egna produktlistor (/bibliotek)
    for x in bibliotek.produkter():
        post(x.pop("kalla"), **x)
    for x in _las("elko_katalog.json").get("produkter", []):
        post("elko_katalog.json", tillverkare="ELKO", namn=f"{x.get('benamning') or x.get('namn') or ''} {x.get('farg') or ''}".strip(),
             e_nr=x.get("enummer", ""), sida=str(x.get("sida", "")))
    for x in _las("jung_ls_katalog.json").get("artiklar", []):
        symbol = next((s for m, s in JUNG_RUBRIK if re.search(m, x["rubrik"], re.I)), None)
        post("jung_ls_katalog.json", [symbol] if symbol else [], tillverkare="Jung", artikelnr=x["ref"], sida=x["sida"],
             namn=" ".join(filter(None, (x["rubrik"], x["variant"], x["rad"]))))
    for x in _las("multifix_katalog.json").get("artiklar", []):      # Schneiders infällda dosor
        g = "/".join({1: "enkelgips", 2: "dubbelgips", 3: "trippelgips"}[n] for n in x["gips"])
        post("multifix_katalog.json", tillverkare="Schneider Electric", artikelnr=x["ref"], e_nr=x["e_nr"], sida=x["sida"],
             namn=" ".join(filter(None, (x["rubrik"], x["variant"], g))), text=x["text"])
    for x in _las("multifix_katalog.json").get("sidor", []):
        post("multifix_katalog.json", tillverkare="Schneider Electric", sida=x["sida"], namn=f"sida {x['sida']} i Multifix-katalogen", text=x["text"])
    for x in _las("elko_katalog.json").get("sidor", []):
        post("elko_katalog.json", tillverkare="ELKO", sida=x["sida"], namn=f"sida {x['sida']} i ELKO:s katalog", text=x["text"])
    el = _las("eldon_katalog.json")      # Eldon Installation: elcentraler och mediacentraler
    for x in el.get("artiklar", []):
        post("eldon_katalog.json", tillverkare="Eldon Installation", artikelnr=x["ref"], e_nr=x["e_nr"], sida=x["sida"], namn=" ".join(x["data"]))
    for x in el.get("sidor", []):
        post("eldon_katalog.json", tillverkare="Eldon Installation", sida=x["sida"], namn=f"sida {x['sida']} i {x['kalla']}", text=x["text"])
    for x in _las("hager_katalog.json").get("artiklar", []):      # Hager: normprodukter, kapslingar, apparater och kanalisation
        post("hager_katalog.json", tillverkare="Hager", artikelnr=x["ref"], e_nr=x["e_nr"], sida=x["sida"], lank=x["lank"],
             namn=" ".join(filter(None, (x["grupp"], x["namn"], "B×H×D {b}×{h}×{d} mm".format(**x["matt"]) if x.get("matt") else ""))))
    for x in _las("hager_katalog.json").get("sidor", []):
        post("hager_katalog.json", tillverkare="Hager", sida=x["sida"], namn=f"sida {x['sida']} i {x['kalla']}", text=x["text"])
    for x in _las("central_matt.json").get("centraler", []):      # GARO har ingen egen katalogfil: centralerna kommer härifrån
        if x["tillverkare"] == "GARO":
            post("central_matt.json", tillverkare="GARO", artikelnr=x["ref"], e_nr=x["e_nr"],
                 namn=f"{x['namn']} B×H×D {x['b']:.0f}×{x['h']:.0f}×{x['djup']:.0f} mm")
    h = _las("hoffman_katalog.json")      # nVent HOFFMAN (Eldon): kapslingar och skåp
    for x in h.get("artiklar", []):
        post("hoffman_katalog.json", tillverkare="nVent HOFFMAN", artikelnr=x["ref"], sida=x["sidor"][0],
             namn=" ".join([x["rubrik"]] + [f"{n}: {v}" for n, v in x["data"].items()]))
    for x in h.get("sidor", []):      # beskrivningarna: söks på text, ingen artikel
        post("hoffman_katalog.json", tillverkare="nVent HOFFMAN", sida=x["sida"], namn=f"sida {x['sida']} i {x['kalla']}: " + " | ".join(x["rubriker"]),
             text=x["text"])
    for p in _las("plejd_katalog.json").get("produkter", []):
        for a in p.get("artiklar") or [p]:
            post("plejd_katalog.json", tillverkare="Plejd", namn=p.get("namn", ""), artikelnr=a.get("id", ""), e_nr=a.get("enummer", ""), sida=str(p.get("sida", "")))
    return ut


def sok(text, antal=40, poster=None):
    """Poster där alla orden finns, i vilket fält som helst. Mellanslag i E-nummer spelar ingen roll."""
    ihop = lambda t: re.sub(r"\b(ip|ik) (\d)", r"\1\2", t.lower())
    ord_ = ihop(text).split()
    hel = re.sub(r"\s", "", text.lower())

    def traff(p):
        alla = " ".join(str(x) if not isinstance(x, list) else " ".join(x) for x in p.values())
        alla = ihop(alla)
        return all(o in alla for o in ord_) or (hel.isdigit() and len(hel) >= 6 and hel in re.sub(r"\s", "", p["e_nr"]))
    ut = {}
    for p in (poster if poster is not None else index()):      # samma artikel i flera serier (kulörer) blir en rad
        if traff(p):
            nyckel = (p["tillverkare"], p["artikelnr"], p["e_nr"], p["namn"])
            if nyckel not in ut:
                ut[nyckel] = dict(p)
            elif p["serie"] and p["serie"] not in ut[nyckel]["serie"].split(", "):
                ut[nyckel]["serie"] = ", ".join(filter(None, (ut[nyckel]["serie"], p["serie"])))
    return list(ut.values())[:antal]


def uppfyller(namn, har, krav):
    """Kategori: högre duger (6A uppfyller 6). Allt annat ska vara lika."""
    if namn == "kategori":
        return int(re.match(r"\d+", str(har)).group()) >= int(krav)
    return str(har) == str(krav)


def kontroll(E=None, pl=None):
    """{"fel": det som är trasigt i datafilerna eller valet, "luckor": det som saknas och får stå öppet}."""
    d, fel, luckor = K.serier(), [], []
    symboler = {s["id"] for s in K._symboler()}
    iroll = {}
    for roll, r in d["roller"].items():
        for s in r["symboler"]:
            if s not in symboler:
                fel.append(f"rollen {roll} pekar på en symbol som inte finns: {s}")
            if s in iroll:
                fel.append(f"symbolen {s} ligger i två roller: {iroll[s]} och {roll}")
            iroll[s] = roll
        if r["symboler"]:
            k = _koder(r["symboler"])
            if not k["bip"]:
                fel.append(f"rollen {r['namn']} saknar BIP-kod")
            if K.har_register() and not k["atl"]:
                luckor.append(f"rollen {r['namn']} har ingen vald ATL-rad")
    jung = {a["ref"] for a in _las("jung_ls_katalog.json").get("artiklar", [])}
    nummer = {}
    for s in d["serier"]:
        for roll, delar in s["roller"].items():
            var = f"{s['id']}, {roll}"
            if roll not in d["roller"]:
                fel.append(f"{var}: rollen finns inte")
                continue
            krav = d["roller"][roll].get("krav") or {}
            har = {}
            for x in delar:
                if not (x.get("namn") and (x.get("artikelnr") or x.get("e_nr")) and x.get("kontrollerad")):
                    fel.append(f"{var}: en del saknar namn, nummer eller källa")
                if x.get("e_nr"):
                    if not ENUMMER.match(x["e_nr"]):
                        fel.append(f"{var}: E-numret «{x['e_nr']}» har fel form (00 000 00)")
                    elif nummer.setdefault(x["e_nr"], s["tillverkare"]) != s["tillverkare"]:
                        fel.append(f"{var}: E-numret {x['e_nr']} används av två tillverkare")
                if s["tillverkare"] == "Jung" and jung and x.get("artikelnr", "").split("× ")[-1] not in jung:
                    fel.append(f"{var}: {x.get('artikelnr')} finns inte i katalogen")
                har.update(x.get("egenskaper") or {})
            for n, v in krav.items():
                if n not in har:
                    luckor.append(f"{var}: {n} är inte angivet")
                elif not uppfyller(n, har[n], v):
                    fel.append(f"{var}: kravet är {n} {v}, delen har {har[n]}")
        saknas = [r["namn"] for n, r in d["roller"].items() if r.get("slag", "brytarserie") == s["slag"] and n not in s["roller"]]
        if s["roller"] and saknas:
            luckor.append(f"{s['id']} saknar: {', '.join(saknas)}")
    if pl is not None:
        vald = ((pl.get("meta") or {}).get("serier") or {}).get("brytarserie")
        if vald and not K.vald_serie(pl):
            fel.append(f"projektet har valt en serie som inte finns: {vald}")
        for r in (E.material(pl) if E else []):
            if not r.get("bip"):
                luckor.append(f"materialraden {r['post']} saknar BIP")
            if "serien" in r["anm"]:
                luckor.append(f"materialraden {r['post']}: {r['anm']}")
    return {"fel": fel, "luckor": luckor}
