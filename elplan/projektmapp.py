#!/usr/bin/env python3
"""Projektmappens struktur, och paketen till granskning och leverans.

Strukturen står i projektmall.json (egen: min_projektmall.json bredvid programmappen), inte i koden. Ett paket är en PDF per
handling ur handlingsregistret. Leverans: en ny daterad mapp och en zip-fil, och ritningens stämpeldatum sätts om det saknas.
Granskning: mappen Intern Granskning byts ut, förra omgången flyttas till old."""
import copy
import datetime
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
EGEN = HERE.parent / "min_projektmall.json"
LASMIG = "LÄS MIG.md"


def mall():
    fil = EGEN if EGEN.exists() else HERE / "projektmall.json"
    m = json.loads(fil.read_text(encoding="utf-8-sig"))
    if not (isinstance(m, dict) and isinstance(m.get("roller"), dict) and isinstance(m.get("mappar", {}), dict)):
        raise ValueError(f"{fil.name} ska ha «roller» (och gärna «mappar») som {{namn: värde}}")
    saknas = [r for r in ("underlag", "arbetsfiler", "utskrifter", "granskning", "leverans")
              if not (isinstance(m["roller"].get(r), str) and m["roller"][r].strip())]
    if saknas:
        raise ValueError(f"{fil.name} saknar rollerna: {', '.join(saknas)}")
    for p in [*m.get("mappar", {}), *m["roller"].values()]:
        if Path(p).is_absolute() or Path(p).anchor or ".." in Path(p).parts:
            raise ValueError(f"{fil.name}: «{p}» måste ligga i projektmappen")
    return m


def skapa(mapp, namn):
    """Skapar mapparna och LÄS MIG i en ny projektmapp. Returnerar {roll: sökväg}. En fil som finns skrivs inte över."""
    mapp, m = Path(mapp), mall()
    for p in [*m.get("mappar", {}), *m["roller"].values()]:
        (mapp / p).mkdir(parents=True, exist_ok=True)
    fil = mapp / LASMIG
    if not fil.exists():
        fil.write_text(lasmig(namn, m), encoding="utf-8")
    return {r: mapp / p for r, p in m["roller"].items()}


def lasmig(namn, m):
    r = m["roller"]
    rader = [f"# {namn}", "", "Här ligger allt som hör till projektet. Det här gäller både dig och en AI-assistent.", "",
             "| Vad | Mapp |", "|---|---|",
             f"| Arkitektens ritning och andra underlag | `{r['underlag']}` |",
             f"| Programmets arbetsfiler (underlaget och det du ritat) | `{r['arbetsfiler']}` |",
             f"| Utskrifter från Exportera (PDF, IFC, metadata) | `{r['utskrifter']}` |",
             f"| Senaste granskningsomgången | `{r['granskning']}` |",
             f"| Leveranser, en daterad mapp var | `{r['leverans']}` |",
             "| Projektets inställningar | `elplan_projekt.json` (här i projektmappen) |", "",
             "## Granskning och leverans", "",
             "Knapparna **Till granskning** och **Till leverans**, eller:", "",
             "    python elplan/elplan.py --projekt <den här mappen> --granskning",
             "    python elplan/elplan.py --projekt <den här mappen> --leverans --skede BH", "",
             "Första leveransen sätter ritningens stämpeldatum. Det ändras sedan inte: en senare ändring är en revision.",
             "Ändra aldrig i en tidigare leveransmapp.",
             "Skedet (till exempel BYGGHANDLING) står överstruket tills statusen är Godkänd: lägg då till `--status Godkänd`.",
             "", "## Alla mappar", ""]
    rader += [f"- `{p}`" + (f": {t}" if t else "") for p, t in m.get("mappar", {}).items()]
    return "\n".join(rader) + "\n"


def _rot(E):
    """Projektets mapp: uppdragets datamapp, annars projektfilens mapp."""
    fil = E.CFG.get("_od") or (Path(E.CFG["_fil"]).parent if E.CFG.get("_fil") else None)
    if not fil:
        raise ValueError("Projektet har ingen projektfil, så det finns ingen mapp att lägga paketet i")
    return Path(fil)


def _filnamn(s):
    return re.sub(r'[<>:"/\\|?*]', "-", str(s)).strip(" .")


def _till_pdf(docx, mal):
    """Word till PDF med mallar/docx_till_pdf.py när den finns (den följer inte med OpenElplan); annars kopieras Word-filen."""
    verktyg = HERE.parent / "docx_till_pdf.py"
    if verktyg.exists():
        r = subprocess.run([sys.executable, "-I", "-X", "utf8", str(verktyg), str(docx), str(mal)], capture_output=True, timeout=180)
        if not r.returncode and mal.exists():
            return mal
    kopia = mal.with_suffix(".docx")
    shutil.copy2(docx, kopia)
    return kopia


def _forteckning_pdf(E, reg, mal):
    """Handlingsförteckningen som PDF ur registret, för projekt utan Word-mall."""
    import pymupdf as fitz
    doc, side, y = fitz.open(), None, 0
    kol = (50, 140, 370, 465)

    def rad(varden, fet=False):
        nonlocal side, y
        if side is None or y > 800:
            side = doc.new_page(width=595, height=842)
            side.insert_text((50, 60), "HANDLINGSFÖRTECKNING", fontsize=16, fontname="hebo")
            side.insert_text((50, 80), str(E.CFG.get("namn") or ""), fontsize=10)
            y = 110
        for x, v in zip(kol, varden):
            side.insert_text((x, y), str(v)[:48 if x == kol[1] else 16], fontsize=9, fontname="hebo" if fet else "helv")
        y += 16

    rad(("Nummer", "Handling", "Status", "Datum"), True)
    for sektion in E.HANDLING_SEKTIONER:
        rader = [x for x in reg if x["sektion"] == sektion]
        if rader:
            rad(("", sektion, "", ""), True)
        for x in rader:
            rad((x["nr"], x["namn"], x["status"], x["datum"]))
    doc.save(str(mal))


def _handlingar(E, pl, bak, ut):
    """Skriver en PDF per handling i mappen ut, delritningarna i en fil per blad. Returnerar (skrivna filnamn, det som inte skrevs)."""
    import pymupdf as fitz
    skrivna, inte, klara = [], [], set()
    reg = [x for x in E.handlingsregister(pl) if x["med"]]
    for x in reg:
        namn = _filnamn(x["leveransnamn"])
        mal = ut / (namn + ".pdf")
        i, bid = x["id"], x["id"].split("_del")[0]
        try:
            if x.get("extra"):      # en handling som görs vid sidan av: hämtas bland utskrifterna när den ligger där under sitt namn
                finns = E.UTSKRIFTER / mal.name
                if not finns.is_file():
                    inte.append(f"{namn}: egen rad i förteckningen, ingen {mal.name} bland utskrifterna")
                    continue
                shutil.copy2(finns, mal)
            elif i == "armaturforteckning":
                mal = _till_pdf(E.armaturforteckning_fil(), mal)
            elif "_del" in i:
                if bid in klara:
                    continue
                klara.add(bid)
                delar = [y for y in reg if y["id"].startswith(bid + "_del")]
                stam = _filnamn(delar[0]["leveransnamn"]).split(", del ")[0]
                sist = delar[-1]["id"].split("_del")[1]
                mal = ut / f"{stam}, del {delar[0]['id'].split('_del')[1]}{'-' + sist if len(delar) > 1 else ''}.pdf"
                E.exportera_delplaner(pl, bak, mal, bid)
            elif i in E.BLAD:
                E.exportera_pdf(pl, bak, mal, i)
            elif i == "plan":
                E.exportera_pdf(pl, bak, mal)
            elif i == E.FORKLARINGAR:
                E.exportera_pdf(pl, bak, mal, E.FORKLARINGAR)
            else:
                data, fel = E.blad_pdf(pl, i)
                if data is None:
                    inte.append(f"{namn}: {fel}")
                    continue
                mal.write_bytes(data)
            skrivna.append(mal.name)
        except (ValueError, OSError, ImportError) as e:
            inte.append(f"{namn}: {e}")
    if reg:
        namn = _filnamn(f"Handlingsförteckning El {E.CFG.get('namn') or ''}")
        mal = ut / (namn + ".pdf")
        try:
            word = E.skriv_handlingsforteckning(pl, E.handlingsregister(pl))
        except (ValueError, OSError, ImportError) as e:
            word = None
            inte.append(f"Handlingsförteckningen i Word skrevs inte: {e}")
        if word:
            mal = _till_pdf(word, mal)
        else:
            _forteckning_pdf(E, reg, mal)
        skrivna.append(mal.name)
    return skrivna, inte


def paket(E, pl, sort, skede="", status="", datum=None, godkann_namn=False, sparad=None):
    """Returnerar {mapp, zip, filer, inte_med, stampel}."""
    if sort not in ("granskning", "leverans"):
        raise ValueError("Välj granskning eller leverans")
    datum = datum or datetime.date.today().isoformat()
    rot, roller = _rot(E), mall()["roller"]
    lv = E.littera_varningar()
    if lv:
        raise ValueError("Numreringen av armaturerna stämmer inte: " + "; ".join(lv))
    meta = pl.setdefault("meta", {})
    ursprung = copy.deepcopy(pl)
    andrad, stampel = False, ""
    if skede and meta.get("handling") != skede:
        meta["handling"], andrad = skede, True
    if status and meta.get("status") != status:
        meta["status"], andrad = status, True
    if sort == "leverans" and not E.stampeldatum(pl):
        meta["stampeldatum"], andrad, stampel = datum, True, f"Stämpeldatum satt till {datum}"
    elif E.stampeldatum(pl):
        stampel = f"Ritningen är stämplad {E.stampeldatum(pl)}"
    import namnkontroll
    fore = copy.deepcopy(pl)
    forberedd = namnkontroll.forbered(E, pl, godkann_namn)      # binder kabelnumren; stannar om ett utlämnat namn har flyttat
    andrad = andrad or pl != fore
    bak = E.las_bakgrund()
    namn = _filnamn(E.CFG.get("namn") or rot.name)
    if sort == "leverans":
        bas = " ".join(x for x in (datum, namn, "handlingar", _filnamn(skede or meta.get("handling") or "")) if x)
        mapp, n = rot / roller["leverans"] / bas, 1
        while mapp.exists() or mapp.with_name(mapp.name + ".zip").exists():      # en tidigare leverans rörs aldrig
            n += 1
            mapp = rot / roller["leverans"] / f"{bas} ({n})"
    else:
        mapp = rot / roller["granskning"]
    ny = mapp.parent / f".{mapp.name}.nytt"      # skrivs färdigt bredvid: går något fel rörs ingenting
    if ny.exists():
        shutil.rmtree(ny)
    ny.mkdir(parents=True)
    try:
        filer, inte = _handlingar(E, pl, bak, ny)
        if not filer:
            raise ValueError("Ingen handling gick att skriva: " + ("; ".join(inte) or "ritningen har inget inlagt ännu"))
        mapp.mkdir(parents=True, exist_ok=True)
        gamla = [f for f in mapp.iterdir() if f.is_file()]
        if gamla:
            tid, i = datetime.datetime.now().strftime("%Y-%m-%d %H%M%S"), 1
            old = mapp / "old" / tid
            while old.exists():      # två paket inom samma sekund
                i += 1
                old = mapp / "old" / f"{tid} ({i})"
            old.mkdir(parents=True)
            for f in gamla:
                f.replace(old / f.name)
        for f in ny.iterdir():
            f.replace(mapp / f.name)
        namnkontroll.bokfor(E, forberedd, sort)
    finally:
        shutil.rmtree(ny, ignore_errors=True)
    if andrad:      # först när paketet finns; någon kan ha ritat medan det skrevs
        with E.skrivlas():
            E.spara_sammanslaget(pl, ursprung)
            if sparad:      # servern bokför vem som sparade innan låset släpps
                sparad()
    zfil = ""
    if sort == "leverans":
        zfil = mapp.with_name(mapp.name + ".zip")
        with zipfile.ZipFile(zfil, "w", zipfile.ZIP_DEFLATED) as z:
            for f in sorted(mapp.iterdir()):
                if f.is_file():
                    z.write(f, f.name)
    obs = []
    if meta.get("handling") and not E.handling_gallande(meta):
        obs.append(f"{E.handling_benamning(meta)} står överstruken i namnrutan tills statusen är Godkänd (--status Godkänd)")
    if inte and filer:
        obs.append("Handlingsförteckningen listar även det som inte kom med")
    if sort == "leverans":
        _logga(E, rot, mapp, datum, skede or meta.get("handling") or "", len(filer))
    return {"namn": forberedd["rad"], "mapp": str(mapp), "zip": str(zfil), "filer": filer, "inte_med": inte, "stampel": stampel, "obs": obs}


LOGGHUVUD = "| Datum | Skede | Filer | Vart | Mottagare | Anmärkning |"


def _logga(E, rot, mapp, datum, skede, antal):
    """En rad i projektets LEVERANSLOGG.md (uppdrag: bredvid projektfilen, annars i projektmappen), i loggens egen tabell."""
    logg = (Path(E.CFG["_fil"]).parent if E.CFG.get("_od") else rot) / "LEVERANSLOGG.md"
    rad = f"| {datum} | {skede or '-'} | {antal} filer och zip | `{mapp.relative_to(rot).as_posix()}/` | - | Paketet skapat, inte skickat |"
    text = logg.read_bytes().decode("utf-8") if logg.exists() else "# Leveranslogg\n"
    nl = "\r\n" if "\r\n" in text else "\n"      # loggens radslut behålls
    rader = text.split(nl)
    if LOGGHUVUD in rader:
        i = rader.index(LOGGHUVUD) + 2
        while i < len(rader) and rader[i].startswith("|"):
            i += 1
        rader.insert(i, rad)
    else:
        rader += ["", LOGGHUVUD, "|---|---|---|---|---|---|", rad, ""]
    logg.write_bytes(nl.join(rader).encode("utf-8"))
