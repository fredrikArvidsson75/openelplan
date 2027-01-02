# -*- coding: utf-8 -*-
"""Användarens kataloger: filer som användaren själv har hämtat hos en leverantör och läser in i programmet.

Programmet hämtar ingenting hos någon leverantör. Sidan /bibliotek visar leverantörer för det valda landet och yrket
(leverantorer.json), användaren laddar ner filerna i sin webbläsare och läser in dem. Filerna, källa, datum och kontrollsumma
sparas i mappen mina_kataloger bredvid programmappen (eller i OPENELPLAN_MINA_KATALOGER). Mappen skrivs inte över vid en
uppdatering och kommer aldrig med till GitHub.

Vad som läses: ljusfiler (.ldt, .ies) av ljusberäkningen, produktlistor (.csv) av materialsökningen. Andra filer sparas bara."""
import csv
import datetime
import hashlib
import io
import json
import os
import re
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
FORVAL = None                   # exporten till OpenElplan byter till None: där frågar sidan första gången
LJUSFILER = (".ldt", ".ies")
SPARAS = LJUSFILER + (".csv", ".pdf", ".xlsx", ".xml", ".ifc", ".dwg", ".dxf")
MAX_FIL = 200 * 1024 * 1024
MAX_ZIP = 500 * 1024 * 1024
MAX_ANTAL = 2000
FALT = ("namn", "artikelnr", "e_nr", "tillverkare", "lank")


def mapp():
    return Path(os.environ.get("OPENELPLAN_MINA_KATALOGER") or HERE.parent / "mina_kataloger")


def _las(namn, annars):
    f = mapp() / namn
    if not f.exists():
        return annars
    try:
        d = json.loads(f.read_text(encoding="utf-8-sig"))
        return d if isinstance(d, type(annars)) else annars
    except (OSError, ValueError):
        # en handskriven fil med fel får inte skrivas över av nästa sparning
        f.replace(f.with_name(f.name + ".trasig"))
        return annars


def _skriv(namn, d):
    mapp().mkdir(parents=True, exist_ok=True)
    tmp = mapp() / (namn + ".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(mapp() / namn)


def grund():
    return json.loads((HERE / "leverantorer.json").read_text(encoding="utf-8-sig"))


def val():
    """{land, yrke, fragad}. fragad=False betyder att användaren inte har svarat än."""
    v = _las("val.json", {})
    if v:
        return {"land": v.get("land"), "yrke": v.get("yrke"), "fragad": True}
    if FORVAL:
        return {"land": FORVAL[0], "yrke": FORVAL[1], "fragad": True}
    return {"land": None, "yrke": None, "fragad": False}


def satt_val(land=None, yrke=None):
    """Båda tomma: användaren har tackat nej, och frågan ställs inte igen."""
    g = grund()
    if land and land not in g["lander"]:
        raise ValueError(f"okänt land: {land}")
    if yrke and yrke not in g["yrken"]:
        raise ValueError(f"okänt yrkesområde: {yrke}")
    _skriv("val.json", {"land": land or None, "yrke": yrke or None})
    return val()


def _id(namn):
    t = str(namn).strip().lower()
    for a, b in (("å", "a"), ("ä", "a"), ("ö", "o"), ("ø", "o"), ("æ", "a"), ("é", "e"), ("ü", "u")):
        t = t.replace(a, b)
    return re.sub(r"[^a-z0-9_]+", "-", t).strip("-_")[:40]


def egna_leverantorer():
    return [x for x in _las("egna_leverantorer.json", []) if isinstance(x, dict) and x.get("id") and x.get("namn")]


def leverantorer(land=None, yrke=None):
    """Leverantörer för valet. Ett land eller yrke utan egna rader får en tom lista, aldrig ett annat lands."""
    alla = grund()["leverantorer"] + egna_leverantorer()
    return [x for x in alla if x.get("land") == land and x.get("yrke") == yrke]


def lagg_till_leverantor(namn, sida=""):
    v, lid = val(), _id(namn)
    if not lid:
        raise ValueError("leverantören behöver ett namn")
    if sida and not re.match(r"https?://", sida):
        raise ValueError("adressen ska börja med http:// eller https://")
    egna = [x for x in egna_leverantorer() if not (x["id"] == lid and x.get("land") == v["land"] and x.get("yrke") == v["yrke"])]
    post = {"id": lid, "namn": str(namn).strip(), "sida": sida, "land": v["land"], "yrke": v["yrke"]}
    _skriv("egna_leverantorer.json", egna + [post])
    return post


def filer():
    return [x for x in _las("index.json", []) if isinstance(x, dict) and x.get("fil")]


def _rent_namn(namn):
    """Bara filnamnet, utan sökväg och tecken som Windows inte tillåter."""
    n = str(namn).replace("\\", "/").rsplit("/", 1)[-1]
    n = re.sub(r'[<>:"|?*\x00-\x1f]', "_", n).strip(" .")
    if re.match(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\.|$)", n):
        n = "_" + n
    stam, ext = os.path.splitext(n)
    return stam[:120] + ext.lower()


def _prova_ljusfil(sokvag):
    import ljusberakning as lj
    (lj.las_ies if sokvag.suffix == ".ies" else lj.las_ldt)(sokvag)


def _spara(namn, data, lev, kalla, index, svar):
    ext = os.path.splitext(namn)[1]
    if ext not in SPARAS:
        svar["hoppade"].append(f"{namn}: filtypen sparas inte")
        return
    if len(data) > MAX_FIL:
        svar["hoppade"].append(f"{namn}: större än {MAX_FIL // 1024 // 1024} MB")
        return
    summa = hashlib.sha256(data).hexdigest()
    if any(x["sha256"] == summa and x["leverantor"] == lev and (mapp() / x["fil"]).exists() for x in index):
        svar["redan"].append(namn)
        return
    mal = mapp() / lev / namn
    stam, n = os.path.splitext(namn)[0], 2
    while mal.exists():                              # samma namn, annat innehåll: den gamla ligger kvar
        mal, n = mapp() / lev / f"{stam}_{n}{ext}", n + 1
    mal.parent.mkdir(parents=True, exist_ok=True)
    mal.write_bytes(data)
    inlast = False
    if ext in LJUSFILER:
        try:
            _prova_ljusfil(mal)
            inlast = True
        except Exception as e:
            mal.unlink()
            svar["hoppade"].append(f"{namn}: går inte att läsa som ljusfil ({type(e).__name__})")
            return
    rel = mal.relative_to(mapp()).as_posix()
    index[:] = [x for x in index if x["fil"] != rel]
    index.append({"fil": rel, "leverantor": lev, "sha256": summa, "datum": datetime.date.today().isoformat(),
                  "kalla": kalla, "inlast": inlast})
    svar["sparade"].append({"fil": rel, "inlast": inlast})


def importera(filnamn, data, leverantor, kalla=""):
    """Sparar en fil, eller innehållet i en zip, under leverantörens mapp. -> {sparade, redan, hoppade}."""
    lev, namn = _id(leverantor), _rent_namn(filnamn)
    if not lev:
        raise ValueError("välj leverantör")
    if not namn or not data:
        raise ValueError("filen är tom")
    svar, index = {"sparade": [], "redan": [], "hoppade": []}, filer()
    if namn.endswith(".zip"):
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
            poster = [i for i in z.infolist() if not i.is_dir()]
            if len(poster) > MAX_ANTAL or sum(i.file_size for i in poster) > MAX_ZIP:
                raise ValueError("zip-filen är för stor: dela upp den")
            for i in poster:
                inre = _rent_namn(i.filename)
                if inre:
                    _spara(inre, z.read(i), lev, kalla, index, svar)
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as e:
            raise ValueError(f"zip-filen går inte att packa upp: {e}")
        finally:
            _skriv("index.json", index)
    else:
        _spara(namn, data, lev, kalla, index, svar)
        _skriv("index.json", index)
    return svar


def _inom(rel):
    """Fil i användarens mapp, eller None. Sökvägar som pekar ut ur mappen avvisas."""
    f = (mapp() / rel).resolve()
    return f if f.is_relative_to(mapp().resolve()) and f.is_file() else None


def sok(sokvag):
    """None annars."""
    t = str(sokvag or "").replace("\\", "/")
    for prefix in ("bibliotek/", "ljusdata/"):
        if t.startswith(prefix):
            return _inom(t[len(prefix):])
    return None


def _csv_text(rel):
    f = _inom(rel)
    if not f or f.suffix != ".csv":
        raise ValueError("välj en csv-fil som är inläst")
    rå = f.read_bytes()
    try:
        return rå.decode("utf-8-sig")
    except UnicodeDecodeError:
        return rå.decode("cp1252", errors="replace")


def _csv_rader(rel):
    text = _csv_text(rel)
    rubrik = text.split("\n", 1)[0]
    avdelare = max(";,\t", key=rubrik.count)
    return list(csv.reader(io.StringIO(text), delimiter=avdelare))


def csv_kolumner(rel):
    rader = _csv_rader(rel)
    return {"kolumner": rader[0] if rader else [], "exempel": rader[1:4], "rader": max(len(rader) - 1, 0)}


def koppla_csv(rel, kolumner):
    """Kopplingen sparas på filen och läses av materialsökningen."""
    rubriker = csv_kolumner(rel)["kolumner"]
    koppling = {k: v for k, v in (kolumner or {}).items() if k in FALT and v}
    if "namn" not in koppling:
        raise ValueError("ange vilken kolumn som är produktens namn")
    if any(v not in rubriker for v in koppling.values()):
        raise ValueError("en vald kolumn finns inte i filen")
    index = filer()
    for x in index:
        if x["fil"] == rel:
            x["kolumner"], x["inlast"] = koppling, True
    _skriv("index.json", index)
    return len(produkter())


def produkter():
    """Produkterna ur inlästa csv-filer: [{namn, artikelnr, e_nr, tillverkare, lank, kalla, kontrollerad}]."""
    ut = []
    namn = {x["id"]: x["namn"] for x in grund()["leverantorer"] + egna_leverantorer()} if filer() else {}
    for x in filer():
        if not x.get("kolumner"):
            continue
        try:
            rader = _csv_rader(x["fil"])
        except (ValueError, OSError, csv.Error):
            continue
        if not rader:
            continue
        plats = {f: rader[0].index(k) for f, k in x["kolumner"].items() if k in rader[0]}
        for r in rader[1:]:
            p = {f: r[i].strip() if i < len(r) else "" for f, i in plats.items()}
            if p.get("namn"):
                p.setdefault("tillverkare", "")
                p["tillverkare"] = p["tillverkare"] or namn.get(x["leverantor"], x["leverantor"])
                ut.append({**p, "kalla": "mina_kataloger/" + x["fil"], "kontrollerad": x["datum"]})
    return ut


def varning_land():
    """Text när valet inte är svensk el: kontrollerna får då inte läsas som godkännande. None för svensk el eller inget val."""
    v = val()
    land, yrke = v["land"], v["yrke"]
    ut = []
    if yrke and yrke != "el":
        ut.append("Kabelberäkningen och kontrollerna gäller elinstallationer. De säger inget om "
                  + ("VVS." if yrke == "vvs" else "ditt område."))
    if land and land != "SE":
        ut.append("Kabelberäkningen och kontrollerna bygger på svenska regler. De säger inget om vad som gäller i "
                  + grund()["lander"].get(land, land) + ".")
    return " ".join(ut) or None


def lage():
    g, v = grund(), val()
    return {"val": v, "lander": g["lander"], "yrken": g["yrken"], "leverantorer": leverantorer(v["land"], v["yrke"]),
            "filer": filer(), "falt": list(FALT), "mapp": str(mapp()), "varning": varning_land()}
