# -*- coding: utf-8 -*-
"""Projektets krav och beslut: krav.json i uppdragets trädmapp (bredvid elplan_projekt.json).

Tre saker bor i filen, och bara där, aldrig i de gemensamma regelfilerna (rumsregler.json, rumschecklistor.json), som alla projekt delar:
  handlingar  vilka av beställarens handlingar som är lästa. Nyckel = filnamnet i 33 Underlag.  Avslag.  Kundkrav över bibliotekets egna utgångslägen (status forebild, parameter, ingen_kalla): kravet ersätter regelns text, källa och, om
     kravet anger fält och värde, fältets värde.  Kundkrav mot en bindande regel (nyckeln bindande) eller en läst källa (status last): regeln ändras aldrig av sig själv. Anger kravet ett
     värde som skiljer sig är det en krock: båda värdena visas med källa. Utan värde visas kravet bredvid regeln.  En bindande regel sänks aldrig av ett kundkrav.

Modulen importerar varken elplan eller forslag_el. Allt tar sökvägar och data som argument, så den går att pröva mot temporära mappar."""
import json
import re
from pathlib import Path

NAMN = "krav.json"
ERSATTBARA = ("forebild", "parameter", "ingen_kalla")      # bibliotekets utgångslägen: ett kundkrav går före dem
SKELETT = {"version": 1, "handlingar": {}, "krav": [], "avslag": []}
M_FIL = re.compile(r"`([^`]+\.[A-Za-z0-9]{2,5})`")
M_RAD = re.compile(r"^\|(.+)\|\s*$")


def _tom():
    return json.loads(json.dumps(SKELETT))


def _nyckelfel(k, ids):
    """Det som saknas eller är fel i ett krav, som en lista meningar. Ett krav med fel läggs aldrig på och visas som fel."""
    fel = []
    kid = str(k.get("id", "")).strip()
    if not kid:
        fel.append("id saknas")
    elif kid in ids:
        fel.append(f"id {kid} används av ett annat krav")
    for f, namn in (("handling", "handling (filnamnet i 33 Underlag)"), ("avsnitt", "avsnitt"), ("citat", "citat")):
        if not str(k.get(f, "")).strip():
            fel.append(f"{namn} saknas")
    s = k.get("sida")
    if isinstance(s, bool) or not ((isinstance(s, int) and s >= 1) or (isinstance(s, str) and s.strip())):
        fel.append("sida saknas (PDF-sidans nummer, första sidan är 1)")
    g = k.get("galler")
    if g is not None:
        if not isinstance(g, dict) or not str(g.get("regel", "")).strip():
            fel.append("galler måste vara ett objekt med regel")
        elif ("falt" in g) != ("varde" in g):
            fel.append("galler: falt och varde hör ihop, båda eller ingen")
    return fel


def las(fil, handlingsmapp=None):
    """Kravfilen som dict med nycklarna handlingar, krav, avslag och _fil. Saknas filen (eller anges ingen) fås ett tomt skelett, med _fil = ''.
     Ogiltig JSON eller fel form ger ValueError med filens namn."""
    d = _tom()
    d["_fil"] = ""
    if fil and Path(fil).exists():
        try:
            rå = json.loads(Path(fil).read_text(encoding="utf-8"))
        except (ValueError, OSError) as e:
            raise ValueError(f"{fil} går inte att läsa: {e}") from e
        if not isinstance(rå, dict):
            raise ValueError(f"{fil}: filen ska vara ett JSON-objekt")
        for n in ("handlingar", "krav", "avslag"):
            if n in rå:
                if not isinstance(rå[n], type(SKELETT[n])):
                    raise ValueError(f"{fil}: {n} har fel form (ska vara {'ett objekt' if n == 'handlingar' else 'en lista'})")
                d[n] = rå[n]
        d["_fil"] = str(fil)
    ids = set()
    mapp = Path(handlingsmapp) if handlingsmapp else None
    for k in d["krav"]:
        if not isinstance(k, dict):
            raise ValueError(f"{fil}: varje krav ska vara ett objekt")
        k["fel"] = _nyckelfel(k, ids)
        ids.add(str(k.get("id", "")).strip())
        if mapp and mapp.is_dir() and str(k.get("handling", "")).strip() and not (mapp / k["handling"]).exists():
            k["fel"].append(f"handlingen {k['handling']} finns inte i {mapp.name}")
    return d


def _norm(t):
    t = str(t).replace("­", "").replace("–", "-").replace("—", "-").replace("“", '"').replace("”", '"').replace("’", "'")
    return re.sub(r"\s+", " ", t).strip().lower()


def kontrollera_citat(k, handlingsmapp):
    """"""
    namn = str(k.get("handling", ""))
    if not namn.lower().endswith(".pdf"):
        return "ej_kontrollerad: handlingen är inte en PDF"
    s = k.get("sida")
    if not isinstance(s, int) or isinstance(s, bool):
        return "ej_kontrollerad: sidan är inte ett heltal"
    fil = Path(handlingsmapp or "") / namn
    if not fil.exists():
        return "ej_kontrollerad: filen finns inte"
    try:
        import pymupdf as fitz
        with fitz.open(str(fil)) as doc:
            if s > len(doc):
                return f"ej_kontrollerad: PDF:en har {len(doc)} sidor"
            sida = _norm(doc[s - 1].get_text())
    except Exception as e:      # noqa: BLE001
        return f"ej_kontrollerad: {type(e).__name__}"
    return "ok" if _norm(k["citat"]) in sida else "ej_funnet"


def lagg_pa(regler, d):
    """Returnerar rapporten
    {fil, avslag: [{regel, beslut}], kundkrav: [{id, regel, lage, ...}], fel: [{id, fel}]}.
    lage: ersatt | krock | samma | bredvid | avslagen. Ett avslag på en regel som inte finns ger ValueError, så att ett beslut aldrig faller tyst."""
    rid = {r["id"]: r for r in regler["regler"]}
    rap = {"fil": d.get("_fil", ""), "avslag": [], "kundkrav": [], "fel": []}
    for a in d["avslag"]:
        r = rid.get(a.get("regel"))
        if r is None:
            raise ValueError(f"Avslaget gäller regeln {a.get('regel')!r}, som inte finns i regelfilen ({rap['fil'] or 'krav.json'})")
        if not str(a.get("beslut", "")).strip():
            raise ValueError(f"Avslaget på {a['regel']} saknar beslutstext ({rap['fil'] or 'krav.json'})")
        vem = " ".join(x for x in (str(a.get("av", "")).strip(), str(a.get("datum", "")).strip()) if x)
        text = (vem + ": " if vem else "") + a["beslut"].strip()
        r.setdefault("status_bibliotek", r.get("status", ""))
        r["status"] = "avslagen"
        r["beslut"] = text
        rap["avslag"].append({"regel": r["id"], "beslut": text})
    for k in d["krav"]:
        if k["fel"]:
            rap["fel"].append({"id": str(k.get("id", "")), "fel": list(k["fel"])})
            continue
        g = k.get("galler") or {}
        if not g.get("regel"):
            continue
        r = rid.get(g["regel"])
        if r is None:
            rap["fel"].append({"id": k["id"], "fel": [f"regeln {g['regel']} finns inte i regelfilen"]})
            continue
        kalla = f"{k['handling']} s. {k['sida']}, {k['avsnitt']}"
        post = {"id": k["id"], "regel": r["id"], "kalla": kalla, "citat": k["citat"], "bibliotek_status": r.get("status", ""),
                "bibliotek_kalla": r.get("kalla", "")}
        if r.get("status") == "avslagen":
            post["lage"] = "avslagen"
            rap["kundkrav"].append(post)
            r.setdefault("kundkrav", []).append(k["id"])
            continue
        if "falt" in g:
            if g["falt"] not in r:
                rap["fel"].append({"id": k["id"], "fel": [f"regeln {r['id']} har inget fält {g['falt']}"]})
                continue
            post.update(falt=g["falt"], varde=g["varde"], bibliotek_varde=r[g["falt"]])
        if "falt" in g and post["varde"] == post["bibliotek_varde"]:
            post["lage"] = "samma"
        else:
            bindande = bool(r.get("bindande"))
            beslutat_kund = str((k.get("beslut") or {}).get("galler", "")) == "kundkrav"
            ersatter = r.get("status") in ERSATTBARA and not bindande
            if r.get("status") == "last" and not bindande and beslutat_kund:
                ersatter = True
            if ersatter:
                post["lage"] = "ersatt"
                r.setdefault("status_bibliotek", r.get("status", ""))
                r.setdefault("bibliotek_text", r.get("text", ""))
                r["text"] = k["citat"]
                r["kalla"] = kalla + (f" (ersätter: {post['bibliotek_kalla']})" if post["bibliotek_kalla"] else "")
                r["status"] = "kundkrav"
                if "falt" in g:
                    r[g["falt"]] = g["varde"]
            else:
                post["lage"] = "krock" if "falt" in g else "bredvid"
        r.setdefault("kundkrav", []).append(k["id"])
        rap["kundkrav"].append(post)
    return rap


def _kallbeskrivningar(kallor_md):
    """Filnamn → beskrivningen i samma tabellrad i KALLOR.md (andra cellen). Varje filnamn i backticks i första cellen räknas, också flera i en cell."""
    ut = {}
    try:
        text = Path(kallor_md).read_text(encoding="utf-8")
    except (OSError, TypeError):
        return ut
    for rad in text.replace("\r\n", "\n").split("\n"):
        m = M_RAD.match(rad)
        if not m:
            continue
        celler = [c.strip() for c in m.group(1).split("|")]
        if len(celler) < 2:
            continue
        for fil in M_FIL.findall(celler[0]):
            ut.setdefault(fil, celler[1])
    return ut


def handlingslista(mapp, kallor_md, d):
    """Beställarens handlingar: filerna i 33 Underlag (mappen är sanningen), med läst/ej läst ur kravfilen, antal krav och beskrivningen ur
    KALLOR.md där filnamnet står. Handlingar som kravfilen nämner men som inte ligger i mappen läggs sist med saknas_i_mappen."""
    beskr = _kallbeskrivningar(kallor_md)
    antal = {}
    for k in d["krav"]:
        antal[k.get("handling", "")] = antal.get(k.get("handling", ""), 0) + 1
    filer = []
    if mapp and Path(mapp).is_dir():
        filer = sorted((p for p in Path(mapp).iterdir() if p.is_file() and p.name.lower() != "desktop.ini"), key=lambda p: p.name.lower())
    ut = []
    for p in filer:
        st = d["handlingar"].get(p.name) or {}
        ut.append({"fil": p.name, "kb": round(p.stat().st_size / 1024), "last": str(st.get("last", "")), "last_av": str(st.get("av", "")),
                   "anm": str(st.get("anm", "")), "krav": antal.get(p.name, 0), "beskrivning": beskr.get(p.name, ""), "saknas_i_mappen": False})
    finns = {p.name for p in filer}
    for namn, st in d["handlingar"].items():
        if namn not in finns:
            ut.append({"fil": namn, "kb": 0, "last": str((st or {}).get("last", "")), "last_av": str((st or {}).get("av", "")),
                       "anm": str((st or {}).get("anm", "")), "krav": antal.get(namn, 0), "beskrivning": beskr.get(namn, ""),
                       "saknas_i_mappen": True})
    return ut
