"""Egenkontrollen (EGENKONTROLL_MASTER.md → projektets UPPDRAG.md §3): läser och skriver listan, och ritar PDF:en att signera.

Listan bor på ETT ställe: UPPDRAG.md §3. Här finns ingen egen lagring och ingen kopia i placeringen. Modulen importerar aldrig elplan;
elplan.py bygger faktaraderna och skickar in dem. 

 Beskrivning`` för kapitel och ``#### A.1 Allmänt`` för avsnitt. En punkts nyckel är ``avsnitt|text``."""
import re
from pathlib import Path

FASER = ("TIDIG", "MITT", "SLUT", "EFTER")
LAGEN = {"oppen": " ", "klar": "x", "et": "-"}
SEKTION_RUBRIK = re.compile(r"^## 3\. EGENKONTROLL\b")
NASTA_SEKTION = re.compile(r"^## ")
PLATSHALLARE = "[Filtrerade punkter klistras in här vid projektstart]"
M_KAPITEL = re.compile(r"^#{2,3} ([A-G])\. (.+?)\s*$")
M_AVSNITT = re.compile(r"^#{3,4} ([A-G]\.\d+) (.+?)\s*$")
M_PUNKT = re.compile(r"^- \[([ xX\-])\] `([^`]*)` — (.*?)\s*$")
M_KLAR = re.compile(r" ✓ (\d{4}-\d{2}-\d{2})$")
ET_SUFFIX = " · ET"


def _nyckel(avsnitt, text):
    return f"{avsnitt}|{text}"


def _faser(tags):
    return [t.strip() for t in tags.split(",") if t.strip() in FASER]


def las_master(text):
    """Punkterna i mastern i dess ordning: [{kapitel, kapitel_namn, avsnitt, avsnitt_namn, faser, text}]. Rader som inte är punkter
    (faser, tabeller, hänvisningar) hoppas över."""
    kap, kap_namn, avs, avs_namn, ut = "", "", "", "", []
    for rad in text.replace("\r\n", "\n").split("\n"):
        k = M_KAPITEL.match(rad)
        if k and rad.startswith("## "):
            kap, kap_namn = k.group(1), k.group(2)
            continue
        a = M_AVSNITT.match(rad)
        if a and rad.startswith("### "):
            avs, avs_namn = a.group(1), a.group(2)
            continue
        p = M_PUNKT.match(rad)
        if p and avs:
            ut.append({"kapitel": kap, "kapitel_namn": kap_namn, "avsnitt": avs, "avsnitt_namn": avs_namn,
                       "faser": _faser(p.group(2)), "text": p.group(3)})
    return ut


def _rader(md):
    nl = "\r\n" if "\r\n" in md else "\n"
    return md.replace("\r\n", "\n").split("\n"), nl


def _sektion(rader):
    """EGENKONTROLL», eller None."""
    start = next((i for i, r in enumerate(rader) if SEKTION_RUBRIK.match(r)), None)
    if start is None:
        return None
    slut = next((i for i in range(start + 1, len(rader)) if NASTA_SEKTION.match(rader[i])), len(rader))
    return start + 1, slut


def las_lista(md):
    """Punkterna i §3 i filens ordning: [{nyckel, kapitel, kapitel_namn, avsnitt, avsnitt_namn, faser, text, lage, datum, rad}],
    lage = oppen | klar | et. Tom lista när §3 saknar punkter (eller sektionen saknas)."""
    rader, _ = _rader(md)
    s = _sektion(rader)
    if not s:
        return []
    kap, kap_namn, avs, avs_namn, ut = "", "", "", "", []
    for i in range(*s):
        r = rader[i]
        k = M_KAPITEL.match(r)
        if k and r.startswith("### "):
            kap, kap_namn = k.group(1), k.group(2)
            continue
        a = M_AVSNITT.match(r)
        if a and r.startswith("#### "):
            avs, avs_namn = a.group(1), a.group(2)
            continue
        p = M_PUNKT.match(r)
        if not p or not avs:
            continue
        text, lage, datum = p.group(3), "oppen", ""
        if text.endswith(ET_SUFFIX):
            text, lage = text[:-len(ET_SUFFIX)], "et"
        else:
            m = M_KLAR.search(text)
            if m:
                text, lage, datum = text[:m.start()], "klar", m.group(1)
        if p.group(1) in "xX" and lage == "oppen":      # bockad för hand utan datum: räknas som klar, datum saknas
            lage = "klar"
        ut.append({"nyckel": _nyckel(avs, text), "kapitel": kap, "kapitel_namn": kap_namn, "avsnitt": avs, "avsnitt_namn": avs_namn,
                   "faser": _faser(p.group(2)), "text": text, "lage": lage, "datum": datum, "rad": i, "_tags": p.group(2)})
    return ut


def _punktrad(tags, text, lage, datum):
    return f"- [{LAGEN[lage]}] `{tags}` — {text}" + (f" ✓ {datum}" if lage == "klar" and datum else "") + (ET_SUFFIX if lage == "et" else "")


def _skriv(rader, nl):
    return nl.join(rader)


def satt_lage(md, nyckel, lage, datum):
    """KeyError när punkten inte finns i §3: ingen annan rad rörs."""
    if lage not in LAGEN:
        raise ValueError(f"okänt läge: {lage}")
    rader, nl = _rader(md)
    for p in las_lista(md):
        if p["nyckel"] == nyckel:
            rader[p["rad"]] = _punktrad(p["_tags"], p["text"], lage, datum)
            return _skriv(rader, nl)
    raise KeyError(nyckel)


def satt_avsnitt(md, avsnitt, lage):
    """Hela avsnittet ej tillämpligt (lage = et) eller tillbaka (lage = oppen). Avbockade punkter rörs aldrig. Returnerar (ny text, antal)."""
    if lage not in ("et", "oppen"):
        raise ValueError(f"avsnitt kan bara sättas till et eller oppen: {lage}")
    rader, nl = _rader(md)
    n = 0
    for p in las_lista(md):
        if p["avsnitt"] != avsnitt or p["lage"] == "klar":
            continue
        if p["lage"] != lage:
            rader[p["rad"]] = _punktrad(p["_tags"], p["text"], lage, "")
            n += 1
    return _skriv(rader, nl), n


def skapa_lista(md, master_text, datum):
    """Fyller §3 ur mastern när sektionen saknar punkter: platshållarraden ersätts med en not och alla masterns punkter. En lista som redan
    har punkter lämnas orörd. Returnerar (ny text, antal punkter som lades till)."""
    if las_lista(md):
        return md, 0
    punkter = las_master(master_text)
    rader, nl = _rader(md)
    s = _sektion(rader)
    if not s or not punkter:
        raise ValueError("§3 EGENKONTROLL saknas i UPPDRAG.md, eller mastern har inga punkter")
    ut = [f"> Ur `el-bibliotek/EGENKONTROLL_MASTER.md` {datum}: {len(punkter)} punkter, ännu ingen filtrerad. Arbetas i OpenElplan (knappen Egenkontroll):",
          "> en punkt som inte gäller får **ET** och ligger kvar som `[-]` så att valet går att ångra; en avbockad punkt får datum (`✓ ÅÅÅÅ-MM-DD`).", ""]
    kap = avs = ""
    for p in punkter:
        if p["kapitel"] != kap:
            kap = p["kapitel"]
            ut += [f"### {p['kapitel']}. {p['kapitel_namn']}", ""]
            avs = ""
        if p["avsnitt"] != avs:
            avs = p["avsnitt"]
            if ut[-1] != "":
                ut.append("")
            ut.append(f"#### {p['avsnitt']} {p['avsnitt_namn']}")
        ut.append(_punktrad(", ".join(p["faser"]), p["text"], "oppen", ""))
    ut2 = ut
    start, slut = s
    ph = next((i for i in range(start, slut) if rader[i].strip() == PLATSHALLARE), None)
    if ph is None:                       # ingen platshållare: listan läggs före sektionens avslutande streck
        ph = slut - 1
        while ph > start and not rader[ph].strip():
            ph -= 1
        if rader[ph].strip() == "---":
            rader[ph:ph] = ut2 + [""]
        else:
            rader[ph + 1:ph + 1] = [""] + ut2
    else:
        rader[ph:ph + 1] = ut2
    return _skriv(rader, nl), len(punkter)


def sammanfatt(punkter):
    """Räkningen sidan visar: {totalt, klara, et, oppna, per_fas: {fas: {oppna, klara}}} över punkterna som inte är ET."""
    galler = [p for p in punkter if p["lage"] != "et"]
    per = {f: {"oppna": 0, "klara": 0} for f in FASER}
    for p in galler:
        for f in p["faser"]:
            per[f]["klara" if p["lage"] == "klar" else "oppna"] += 1
    return {"totalt": len(punkter), "galler": len(galler), "klara": sum(1 for p in galler if p["lage"] == "klar"),
            "et": len(punkter) - len(galler), "oppna": sum(1 for p in galler if p["lage"] == "oppen"), "per_fas": per}


# ----------------------------------------------------------------- PDF att signera
A4 = (595.0, 842.0)
MARG = 54.0


def _text(sida, x, y, txt, pt=9.0, font="helv", color=(0, 0, 0)):
    import pymupdf as fitz
    sida.insert_text(fitz.Point(x, y), str(txt).replace("–", "-").replace("—", "-").replace("·", "-"), fontsize=pt, fontname=font, color=color)


def rita_pdf(data, mal):
    """Egenkontrollen som PDF: de punkter som gäller (inte ET) per kapitel och avsnitt, en ruta per punkt (ikryssad med datum när den är
    bockad), räkningen överst och en rad för signatur sist. data: {projekt, projektnr, datum, signerar, punkter}. Skriver mal och ger tillbaka den."""
    import pymupdf as fitz
    import enlinje as E
    mal = Path(mal)
    punkter = [p for p in data["punkter"] if p["lage"] != "et"]
    s = sammanfatt(data["punkter"])
    slut_obockade = sum(1 for p in punkter if "SLUT" in p["faser"] and p["lage"] != "klar")
    doc = fitz.open()
    sida = [None]
    y = [0.0]
    sidor_nr = [0]

    def ny_sida():
        sida[0] = doc.new_page(width=A4[0], height=A4[1])
        sidor_nr[0] += 1
        y[0] = MARG
        _text(sida[0], MARG, 34, f"{data['projekt']}  |  Egenkontroll El och Tele", 8, "helv", (0.35, 0.35, 0.35))
        _text(sida[0], A4[0] - MARG - 20, 34, f"{sidor_nr[0]}", 8, "helv", (0.35, 0.35, 0.35))

    def plats(h):
        if y[0] + h > A4[1] - MARG:
            ny_sida()

    ny_sida()
    _text(sida[0], MARG, y[0] + 16, "EGENKONTROLL EL OCH TELE", 16, "hebo")
    y[0] += 34
    projekt = data["projekt"] + (f" ({data['projektnr']})" if data.get("projektnr") and data["projektnr"] not in data["projekt"] else "")
    for rad in (f"Projekt: {projekt}", f"Datum: {data['datum']}",
                f"Punkter som gäller: {s['galler']}, avbockade: {s['klara']}, öppna: {s['oppna']}, ej tillämpliga: {s['et']}",
                f"Öppna punkter märkta SLUT: {slut_obockade}"):
        _text(sida[0], MARG, y[0], rad, 9.5)
        y[0] += 14
    y[0] += 10
    kap = avs = ""
    bredd = A4[0] - 2 * MARG - 90
    for p in punkter:
        if p["kapitel"] != kap:
            kap, avs = p["kapitel"], ""
            plats(48)
            y[0] += 8
            _text(sida[0], MARG, y[0], f"{p['kapitel']}. {p['kapitel_namn']}", 11, "hebo")
            y[0] += 16
        if p["avsnitt"] != avs:
            avs = p["avsnitt"]
            plats(36)
            _text(sida[0], MARG, y[0], f"{p['avsnitt']} {p['avsnitt_namn']}", 9.5, "hebo", (0.25, 0.25, 0.25))
            y[0] += 13
        rader = E._bryt(p["text"], bredd, 8.5)
        plats(11 * len(rader) + 4)
        ruta = fitz.Rect(MARG, y[0] - 7.5, MARG + 8, y[0] + 0.5)
        sida[0].draw_rect(ruta, width=0.7, color=(0, 0, 0))
        if p["lage"] == "klar":
            sida[0].draw_line(fitz.Point(ruta.x0 + 1.5, ruta.y0 + 4.5), fitz.Point(ruta.x0 + 3.5, ruta.y1 - 1.5), width=1.1, color=(0, 0, 0))
            sida[0].draw_line(fitz.Point(ruta.x0 + 3.5, ruta.y1 - 1.5), fitz.Point(ruta.x1 - 1, ruta.y0 + 1), width=1.1, color=(0, 0, 0))
            _text(sida[0], A4[0] - MARG - 62, y[0], p["datum"] or "", 8, "helv", (0, 0, 0))
        for i, r in enumerate(rader):
            _text(sida[0], MARG + 14, y[0] + i * 11, r, 8.5)
        y[0] += 11 * len(rader) + 3
    plats(80)
    y[0] += 24
    for txt in ("Datum", "Signatur"):
        _text(sida[0], MARG + (0 if txt == "Datum" else 200), y[0], txt, 8.5, "helv", (0.35, 0.35, 0.35))
        sida[0].draw_line(fitz.Point(MARG + (0 if txt == "Datum" else 200), y[0] - 12), fitz.Point(MARG + (150 if txt == "Datum" else 380), y[0] - 12), width=0.6)
    _text(sida[0], MARG + 200, y[0] + 12, data.get("signerar", ""), 8.5)
    mal.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(mal))
    doc.close()
    return mal
