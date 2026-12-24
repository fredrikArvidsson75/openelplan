"""Ger en A3-PDF (liggande) och en DXF i verkligt mått (mm) som kan läggas in i en annan ritning.

Fabrikatneutral: på bladet står generiska benämningar och mått, aldrig artikelnummer eller typbeteckningar. Måtten kommer ur
stallverk_katalog.json, där varje post har en intern källa (dokument och sida) som inte skrivs ut. Arbetsmått som inte är mätta mot ett
datablad (till exempel mätdelen) är märkta så på bladet.

Den här modulen ritar bara. Den importerar inte elplan (se enlinje.py: en import ger en andra kopia med egen konfiguration);
elplan.stallverk_data() bygger underlaget ur placeringen (meta.stallverk) och skickar det hit.  Ett fack utan angiven höjd ritas som
resterande höjd och märks så.

 Jämförs med högsta märkström för skåpets djup; ändrar inget i bilden.
  sektioner [{bredd: mm, fack: [{namn, hojd: mm | "halv" | "rest" | utelämnad, komponent: nyckel i katalogen, arbetsmatt: true}]}]
Fack räknas uppifrån och ned."""
import json
from pathlib import Path

import enlinje
from enlinje import tbredd, _bryt, _firma_huvud

KATALOG_FIL = Path(__file__).with_name("stallverk_katalog.json")
A3 = (1190.55, 841.89)       # pt, liggande
MARG = 28.0
PT_PER_MM_1TILL1 = 72.0 / 25.4
ROD = enlinje.ROD
GRA = enlinje.GRA
LJUS = enlinje.LJUS
SKALOR = (5, 10, 20, 25, 50, 100)
RUBRIK_H = 100.0
RITYTA_B = 560.0             # största bredd i pt för ritytan (frontvyn); tabellerna ligger till höger
FOTNOT = ("Mått ur tillverkares publicerade underlag. Fabrikat och artikelnummer anges inte; entreprenören väljer fabrikat. "
          "Mått i mm. Arbetsmått är märkta och är inte mätta mot datablad eller nätägarens krav.")


def las_katalog():
    with open(KATALOG_FIL, encoding="utf-8") as f:
        return json.load(f)


def mm(v):
    """Heltal i mm med tusentalsmellanrum: 3 200."""
    return f"{float(v):,.0f}".replace(",", " ")


def _tal(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


# --------------------------------------------------------------------------- geometri (mm, ritas av PDF och DXF)
def geometri(data, katalog=None):
    """Räknar ut sektioner och fack i mm. Returnerar {hojd, djup, sockel, total_bredd, total_hojd, system, sektioner, varningar}.
    y räknas uppifrån (0 = skåpets överkant). Höjder som inte kan avgöras är None eller märkta; inget fylls i."""
    kat = katalog or las_katalog()
    sk = data.get("system") or "golvskap"
    if sk not in kat["system"]:
        raise ValueError(f"okänt skåpsystem: {sk}")
    s = kat["system"][sk]
    varn = []
    hojd = data.get("hojd")
    if hojd is None and len(s["hojd"]) == 1:
        hojd = s["hojd"][0]
    djup = data.get("djup")
    sockel = data.get("sockel", 0) or 0
    if not _tal(hojd):
        raise ValueError("skåphöjden saknas (hojd) och systemet har fler än en")
    if hojd not in s["hojd"]:
        varn.append(f"Höjd {mm(hojd)} mm finns inte i systemet {s['namn']} (finns: {', '.join(mm(h) for h in s['hojd'])}).")
    if djup is not None and djup not in s["djup"]:
        varn.append(f"Djup {mm(djup)} mm finns inte i systemet {s['namn']} (finns: {', '.join(mm(d) for d in s['djup'])}).")
    if sockel not in s["sockel"]:
        varn.append(f"Sockel {mm(sockel)} mm finns inte i systemet {s['namn']} (finns: {', '.join(mm(d) for d in s['sockel'])}).")
    marstrom = data.get("marstrom")
    if _tal(marstrom) and djup is not None:
        hogst = s["marstrom_per_djup"].get(str(djup))
        if hogst is not None and marstrom > hogst:
            varn.append(f"Märkström {mm(marstrom)} A är högre än skåpets {mm(hogst)} A vid djup {mm(djup)} mm.")
    sektioner, x = [], 0.0
    for n, se in enumerate(data.get("sektioner") or [], 1):
        b = se.get("bredd")
        if not _tal(b) or b <= 0:
            varn.append(f"Sektion S{n} saknar bredd och ritas inte.")
            continue
        if s["bredder"] is not None and b not in s["bredder"]:
            varn.append(f"Sektion S{n}: bredd {mm(b)} mm är inte ett mått i systemet {s['namn']} ({', '.join(mm(v) for v in s['bredder'])}).")
        fack, fasta, rest_idx = [], 0.0, []
        for m, f in enumerate(se.get("fack") or [], 1):
            comp = kat["komponenter"].get(f.get("komponent")) if f.get("komponent") else None
            if f.get("komponent") and comp is None:
                varn.append(f"Sektion S{n}, fack {m}: komponenten «{f['komponent']}» finns inte i katalogen.")
            if comp is not None and comp.get("bredder") and b not in comp["bredder"]:
                varn.append(f"Sektion S{n}, fack {m}: «{comp['namn']}» finns i katalogen bara för bredd {', '.join(mm(v) for v in comp['bredder'])} mm, "
                            f"sektionen är {mm(b)} mm.")
            h = f.get("hojd")
            kalla = "angivet"
            if h is None and comp is not None:
                h = comp.get("hojd")
                kalla = "arbetsmått" if comp.get("mattslag") == "arbetsmatt" else "tillverkarens underlag"
            if f.get("arbetsmatt"):
                kalla = "arbetsmått"
            if h == "halv":
                h = hojd / 2.0
            if h == "rest":
                h, kalla = None, "resterande höjd"
                rest_idx.append(m - 1)
            elif h is None:
                kalla = "ej angiven"
                rest_idx.append(m - 1)
            elif not _tal(h) or h <= 0:
                varn.append(f"Sektion S{n}, fack {m}: ogiltig höjd {h!r}.")
                h, kalla = None, "ej angiven"
                rest_idx.append(m - 1)
            else:
                fasta += h
            fack.append({"id": f"S{n}.{m}", "namn": f.get("namn") or (comp or {}).get("namn", ""), "hojd": h, "kalla": kalla,
                         "arbetsmatt": kalla == "arbetsmått"})
        if fasta > hojd + 1e-6:
            varn.append(f"Sektion S{n}: fackens höjder ({mm(fasta)} mm) är större än skåphöjden ({mm(hojd)} mm).")
        if rest_idx:
            kvar = max(0.0, hojd - fasta)
            if len(rest_idx) > 1:
                varn.append(f"Sektion S{n}: {len(rest_idx)} fack saknar höjd; resterande höjd delas lika i bilden.")
            for i in rest_idx:
                fack[i]["hojd"] = kvar / len(rest_idx)
        y = 0.0
        for f in fack:
            f["y0"] = y
            y += f["hojd"]
        sektioner.append({"nr": n, "id": f"S{n}", "x0": x, "bredd": b, "fack": fack})
        x += b
    return {"system": sk, "system_namn": s["namn"], "hojd": hojd, "djup": djup, "sockel": sockel, "total_bredd": x,
            "total_hojd": hojd + sockel, "marstrom": marstrom, "marstrom_hogst": (s["marstrom_per_djup"].get(str(djup)) if djup else None),
            "ip": s.get("ip", ""), "sektioner": sektioner, "varningar": varn}


def varningar(data, katalog=None):
    return geometri(data, katalog)["varningar"]


# --------------------------------------------------------------------------- PDF
def _valj_skala(g):
    """Minsta skaltal (störst bild) där frontvy, planvy och måttkedjor ryms i ritytan. None om inget ryms."""
    djup = g["djup"] or 0
    for sk in SKALOR:
        k = PT_PER_MM_1TILL1 / sk
        bredd = g["total_bredd"] * k
        hojd = (g["total_hojd"] + 500.0 + djup) * k + 150.0       # 500 mm mellan fron och plan, 150 pt för titlar och kedjor
        if bredd <= RITYTA_B and hojd <= A3[1] - 2 * MARG - RUBRIK_H - 20:
            return sk
    return None


def rita(data, mal, katalog=None):
    """Skriver centralritningen (A3 liggande) till mal (Path) och returnerar mal."""
    import pymupdf as fitz
    g = geometri(data, katalog)
    PW, PH = A3
    doc = fitz.open()
    sida = doc.new_page(width=PW, height=PH)

    def tx(x, y, txt, pt=9, font="helv", color=(0, 0, 0)):
        sida.insert_text(fitz.Point(x, y), str(txt).replace("–", "-").replace("—", "-"), fontsize=pt, fontname=font, color=color)

    def tx_mitt(cx, y, txt, pt=9, font="helv", color=(0, 0, 0)):
        tx(cx - tbredd(txt, font, pt) / 2.0, y, txt, pt, font, color)

    def linje(x0, y0, x1, y1, w=0.6, color=(0, 0, 0), dashes=None):
        sida.draw_line(fitz.Point(x0, y0), fitz.Point(x1, y1), width=w, color=color, dashes=dashes)

    def cell(x, y, w, h, etikett, varde, pt=9, font="helv"):
        sida.draw_rect(fitz.Rect(x, y, x + w, y + h), width=0.5)
        tx(x + 3, y + 7, etikett, 5.5, "helv", GRA)
        for i, r in enumerate((_bryt(varde, w - 6, pt, font) if varde else [])[:2]):
            tx(x + 3, y + 7 + 9 + i * (pt + 1), r, pt, font)

    x0, x1 = MARG, PW - MARG
    sida.draw_rect(fitz.Rect(x0, MARG, x1, PH - MARG), width=1.0)
    # --- rubrikblock
    hy = MARG
    sida.draw_rect(fitz.Rect(x0, hy, x0 + 175, hy + RUBRIK_H), width=0.5)
    _firma_huvud(sida, data, x0 + 8, hy + 10, 159, tx, 76.0)
    sida.draw_rect(fitz.Rect(x0 + 175, hy, x0 + 435, hy + RUBRIK_H), width=0.5)
    tx(x0 + 181, hy + 8, "UPPDRAG", 5.5, "helv", GRA)
    for i, r in enumerate(_bryt(data.get("projekt", ""), 248, 11, "hebo")[:3]):
        tx(x0 + 181, hy + 24 + i * 13, r, 11, "hebo")
    tx(x0 + 181, hy + 84, "ELCENTRAL, FRONTVY OCH PLAN", 11, "hebo")
    celler = [("CENTRAL", data.get("central", "")), ("BILAGA NR", data.get("bilaga", "")),
              ("DATUM", data.get("datum", "")), ("BLAD NR / ANTAL BLAD", "1 / 1"),
              ("STATUS", data.get("status", "")), ("RITNING NR", data.get("plan_ritning", "")),
              ("RITAD AV", data.get("ritad_av", "")), ("REVISION", data.get("revision", ""))]
    gx, cw, ch = x0 + 435, (x1 - (x0 + 435)) / 4.0, RUBRIK_H / 2.0
    for i, (e, v) in enumerate(celler):
        cell(gx + (i % 4) * cw, hy + (i // 4) * ch, cw, ch, e, v, 9, "hebo" if i == 0 else "helv")
    topp = hy + RUBRIK_H
    linje(x0, topp, x1, topp, 0.8)

    skala = _valj_skala(g)
    extra = list(g["varningar"])
    if not g["sektioner"]:
        tx(x0 + 20, topp + 40, "Inga sektioner angivna.", 11, "helv", ROD)
        mal = Path(mal)
        mal.parent.mkdir(parents=True, exist_ok=True)
        doc.save(str(mal))
        rita.senaste_varningar = extra
        return mal
    if skala is None:
        extra.append("Ställverket ryms inte på bladet i något standardskala (1:5 till 1:100).")
        skala = SKALOR[-1]
    k = PT_PER_MM_1TILL1 / skala
    fx = x0 + 70.0                                     # frontens vänsterkant
    fy = topp + 56.0                                   # frontens överkant (skåpet)
    H, B, S = g["hojd"] * k, g["total_bredd"] * k, g["sockel"] * k
    tx(fx, topp + 24, f"FRONTVY  1:{skala}", 10, "hebo")
    tx(fx + 120, topp + 24, f"{g['system_namn']}, {len(g['sektioner'])} sektion{'er' if len(g['sektioner']) != 1 else ''}", 8, "helv", GRA)
    # --- front
    for se in g["sektioner"]:
        sx, sb = fx + se["x0"] * k, se["bredd"] * k
        for f in se["fack"]:
            fyy, fh = fy + f["y0"] * k, f["hojd"] * k
            r = fitz.Rect(sx, fyy, sx + sb, fyy + fh)
            otydlig = f["kalla"] in ("ej angiven", "resterande höjd")
            fyll = (0.88, 0.93, 1.0) if f["arbetsmatt"] else ((1, 1, 1) if otydlig else (0.95, 0.95, 0.95))
            sida.draw_rect(r, width=0.6, color=ROD if f["kalla"] == "ej angiven" else (0, 0, 0), fill=fyll,
                           dashes="[3 2] 0" if otydlig else None)
            tx(sx + 3, fyy + 8, f["id"], 6.5, "hebo", GRA)
            if fh > 22:
                rader = _bryt(f["namn"], sb - 8, 7.5)[: max(1, int((fh - 14) // 9))]
                for i, rr in enumerate(rader):
                    tx_mitt(sx + sb / 2.0, fyy + fh / 2.0 - (len(rader) - 1) * 4.5 + i * 9 + 3, rr, 7.5)
        sida.draw_rect(fitz.Rect(sx, fy, sx + sb, fy + H), width=1.4)
        if S > 0:
            sida.draw_rect(fitz.Rect(sx, fy + H, sx + sb, fy + H + S), width=0.8, fill=(0.8, 0.8, 0.8))
        tx_mitt(sx + sb / 2.0, fy - 6, se["id"], 9, "hebo")
    # --- måttkedja under fronten
    ky = fy + H + S + 16.0
    linje(fx, ky, fx + B, ky, 0.5)
    for se in g["sektioner"]:
        sx, sb = fx + se["x0"] * k, se["bredd"] * k
        linje(sx, ky - 4, sx, ky + 4, 0.5)
        tx_mitt(sx + sb / 2.0, ky - 3, mm(se["bredd"]), 8)
    linje(fx + B, ky - 4, fx + B, ky + 4, 0.5)
    linje(fx, ky + 14, fx + B, ky + 14, 0.5)
    linje(fx, ky + 10, fx, ky + 18, 0.5)
    linje(fx + B, ky + 10, fx + B, ky + 18, 0.5)
    tx_mitt(fx + B / 2.0, ky + 11, mm(g["total_bredd"]), 9, "hebo")
    # --- höjdkedja till vänster
    hx = fx - 22.0
    linje(hx, fy, hx, fy + H + S, 0.5)
    for yy in (fy, fy + H, fy + H + S):
        linje(hx - 4, yy, hx + 4, yy, 0.5)
    sida.insert_text(fitz.Point(hx - 5, fy + (H + S) / 2.0 + 25), mm(g["total_hojd"]), fontsize=9, fontname="hebo", rotate=90)
    if S > 0:
        sida.insert_text(fitz.Point(hx + 11, fy + H + S / 2.0 + 10), mm(g["sockel"]), fontsize=6.5, fontname="helv", rotate=90)
    # --- planvy under fronten
    py = ky + 14 + 34.0
    tx(fx, py - 8, f"PLANVY  1:{skala}", 10, "hebo")
    if g["djup"]:
        py2, pd = py, g["djup"] * k
        for se in g["sektioner"]:
            sx, sb = fx + se["x0"] * k, se["bredd"] * k
            sida.draw_rect(fitz.Rect(sx, py2, sx + sb, py2 + pd), width=1.0, fill=(0.95, 0.95, 0.95))
            tx_mitt(sx + sb / 2.0, py2 + pd / 2.0 + 3, se["id"], 7.5, "hebo", GRA)
        linje(fx + B + 12, py2, fx + B + 12, py2 + pd, 0.5)
        linje(fx + B + 8, py2, fx + B + 16, py2, 0.5)
        linje(fx + B + 8, py2 + pd, fx + B + 16, py2 + pd, 0.5)
        tx(fx + B + 20, py2 + pd / 2.0 + 3, mm(g["djup"]), 9, "hebo")
        tx(fx, py2 + pd + 14, "Sedd uppifrån, frontsidan nedåt. Dörrar och manöverutrymme framför skåpet är inte ritade.", 7.5, "helv", GRA)
    else:
        tx(fx, py + 12, "Djup: ej angiven", 9, "helv", ROD)
    # --- förteckningar till höger
    tabx = max(fx + RITYTA_B + 40.0, fx + B + 70.0)
    tabw = x1 - 12 - tabx
    ty = topp + 24.0
    tx(tabx, ty, "SKÅP", 10, "hebo")
    ty += 8
    kol = [("ID", 0, 40), ("Benämning", 40, 170), ("Bredd", 210, 60), ("Höjd", 270, 60), ("Sockel", 330, 60), ("Djup", 390, 74)]
    skala_t = tabw / 464.0
    kol = [(n, a * skala_t, w * skala_t) for n, a, w in kol]

    def tabellhuvud(y, kol):
        for n, a, w in kol:
            tx(tabx + a, y + 8, n, 7, "hebo", GRA)
        linje(tabx, y + 12, tabx + tabw, y + 12, 0.6)
        return y + 12

    ty = tabellhuvud(ty, kol)
    for se in g["sektioner"]:
        ty += 13
        vals = [se["id"], g["system_namn"], mm(se["bredd"]), mm(g["hojd"]), mm(g["sockel"]),
                mm(g["djup"]) if g["djup"] else "ej angiven"]
        for (n, a, w), v in zip(kol, vals):
            rod = v == "ej angiven"
            tx(tabx + a, ty, v, 7.5 if len(v) < 22 else 6.5, "helv", ROD if rod else (0, 0, 0))
        linje(tabx, ty + 3, tabx + tabw, ty + 3, 0.3, LJUS)
    ty += 30
    tx(tabx, ty, "FACK", 10, "hebo")
    ty += 8
    kol2 = [("ID", 0, 34), ("Benämning", 34, 204), ("Bredd", 238, 44), ("Höjd", 282, 44), ("Måttet kommer ur", 326, 138)]
    kol2 = [(n, a * skala_t, w * skala_t) for n, a, w in kol2]
    ty = tabellhuvud(ty, kol2)
    nederkant = PH - MARG - 46.0
    for se in g["sektioner"]:
        for f in se["fack"]:
            ty += 13
            if ty > nederkant:
                extra.append("Fackförteckningen ryms inte på bladet; fler rader finns men skrivs inte.")
                break
            rod = f["kalla"] == "ej angiven"
            vals = [f["id"], f["namn"] or "ej angiven", mm(se["bredd"]), "ej angiven" if rod else mm(f["hojd"]), f["kalla"]]
            for (n, a, w), v in zip(kol2, vals):
                tx(tabx + a, ty, v if tbredd(v, "helv", 7.5) <= w - 3 else v[: max(1, int(len(v) * (w - 3) / max(1.0, tbredd(v, "helv", 7.5))))],
                   7.5, "helv", ROD if (rod and n in ("Höjd", "Måttet kommer ur")) or v == "ej angiven" else (0, 0, 0))
            linje(tabx, ty + 3, tabx + tabw, ty + 3, 0.3, LJUS)
    tx(tabx, min(ty + 18, nederkant + 8), "Blå fyllning: arbetsmått. Streckad kant: höjden är resterande eller ej angiven.", 7, "helv", GRA)
    # --- varningar (röda, bara när något är fel) och fotnot
    fy2 = PH - MARG - 36.0
    vr = [r for v in extra for r in _bryt("OBS: " + v, x1 - x0 - 16, 7.5)][:6]
    for i, r in enumerate(vr):
        tx(x0 + 8, fy2 - 8 - (len(vr) - i) * 9.5, r, 7.5, "helv", ROD)
    for i, r in enumerate(_bryt(data.get("fotnot") or FOTNOT, x1 - x0 - 16, 7.5)[:3]):
        tx(x0 + 8, fy2 + i * 9.5, r, 7.5, "helv", GRA)
    mal = Path(mal)
    mal.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(mal))
    rita.senaste_varningar = extra
    return mal


rita.senaste_varningar = []


# --------------------------------------------------------------------------- DXF (R12, ASCII, verkligt mått i mm)
class _Dxf:
    LAGER = (("STV_SKAP", 7), ("STV_FACK", 5), ("STV_ARBETSMATT", 3), ("STV_MATT", 2), ("STV_TEXT", 7), ("STV_SAKNAS", 1))

    def __init__(self):
        self.r = []

    def g(self, kod, varde):
        self.r.append(f"{kod}\r\n{varde}")

    @staticmethod
    def f(v):
        return f"{v:.3f}"

    def linje(self, lager, a, b):
        for k, v in (("0", "LINE"), ("8", lager), ("10", self.f(a[0])), ("20", self.f(a[1])), ("30", "0.0"),
                     ("11", self.f(b[0])), ("21", self.f(b[1])), ("31", "0.0")):
            self.g(k, v)

    def rekt(self, lager, x0, y0, x1, y1):
        for a, b in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
            self.linje(lager, a, b)

    def text(self, lager, p, h, txt, rot=0):
        for k, v in (("0", "TEXT"), ("8", lager), ("10", self.f(p[0])), ("20", self.f(p[1])), ("30", "0.0"),
                     ("40", self.f(h)), ("1", txt), ("50", self.f(rot))):
            self.g(k, v)

    def skriv(self, mal):
        h = [("0", "SECTION"), ("2", "HEADER"), ("9", "$ACADVER"), ("1", "AC1009"), ("9", "$DWGCODEPAGE"), ("3", "ANSI_1252"),
             ("0", "ENDSEC"), ("0", "SECTION"), ("2", "TABLES"), ("0", "TABLE"), ("2", "LTYPE"), ("70", "1"), ("0", "LTYPE"),
             ("2", "CONTINUOUS"), ("70", "0"), ("3", "Solid line"), ("72", "65"), ("73", "0"), ("40", "0.0"), ("0", "ENDTAB"),
             ("0", "TABLE"), ("2", "LAYER"), ("70", str(len(self.LAGER) + 1)),
             ("0", "LAYER"), ("2", "0"), ("70", "0"), ("62", "7"), ("6", "CONTINUOUS")]
        for namn, farg in self.LAGER:
            h += [("0", "LAYER"), ("2", namn), ("70", "0"), ("62", str(farg)), ("6", "CONTINUOUS")]
        h += [("0", "ENDTAB"),
              ("0", "TABLE"), ("2", "STYLE"), ("70", "1"), ("0", "STYLE"), ("2", "STANDARD"), ("70", "0"),
              ("40", "0.0"), ("41", "1.0"), ("50", "0.0"), ("71", "0"), ("42", "2.5"), ("3", "txt"), ("4", ""),
              ("0", "ENDTAB"), ("0", "ENDSEC"), ("0", "SECTION"), ("2", "ENTITIES")]
        ut = [f"{k}\r\n{v}" for k, v in h] + self.r + ["0\r\nENDSEC", "0\r\nEOF"]
        mal = Path(mal)
        mal.parent.mkdir(parents=True, exist_ok=True)
        mal.write_bytes(("\r\n".join(ut) + "\r\n").encode("cp1252", errors="replace"))
        return mal


def rita_dxf(data, mal, katalog=None):
    """Skriver frontvy och planvy som DXF (R12) i verkligt mått, mm, 1:1. Frontens nedre vänstra hörn (sockelns underkant) ligger i
    origo; planvyn ligger 600 mm under fronten. Lager STV_SKAP, STV_FACK, STV_ARBETSMATT, STV_MATT, STV_TEXT och STV_SAKNAS."""
    g = geometri(data, katalog)
    d = _Dxf()
    S, H = g["sockel"], g["hojd"]
    for se in g["sektioner"]:
        x0, x1 = se["x0"], se["x0"] + se["bredd"]
        for f in se["fack"]:
            yt, yb = S + H - f["y0"], S + H - f["y0"] - f["hojd"]
            lager = "STV_ARBETSMATT" if f["arbetsmatt"] else ("STV_SAKNAS" if f["kalla"] == "ej angiven" else "STV_FACK")
            d.rekt(lager, x0, yb, x1, yt)
            d.text("STV_TEXT", (x0 + 30, yt - 70), 35, f["id"])
            if f["namn"]:
                d.text("STV_TEXT", (x0 + 30, yt - 130), 35, f["namn"])
            d.text("STV_MATT", (x0 + 30, yb + 30), 30,
                   f"{mm(se['bredd'])} x " + ("hojd ej angiven" if f["kalla"] == "ej angiven" else mm(f["hojd"])))
        d.rekt("STV_SKAP", x0, S, x1, S + H)
        if S > 0:
            d.rekt("STV_SKAP", x0, 0, x1, S)
        d.text("STV_TEXT", (x0 + se["bredd"] / 2.0 - 40, S + H + 60), 50, se["id"])
        if g["djup"]:
            d.rekt("STV_SKAP", x0, -600 - g["djup"], x1, -600)
            d.text("STV_TEXT", (x0 + se["bredd"] / 2.0 - 40, -600 - g["djup"] / 2.0), 50, se["id"])
    if g["sektioner"]:
        tb = g["total_bredd"]
        d.linje("STV_MATT", (0, -150), (tb, -150))
        d.text("STV_MATT", (tb / 2.0 - 120, -120), 50, mm(tb))
        d.text("STV_MATT", (-300, (S + H) / 2.0), 50, mm(g["total_hojd"]), 90)
    return d.skriv(mal)


def katalog_for_ui(katalog=None):
    """Katalogen som gränssnittet får se: benämningar och val, aldrig 'intern' eller 'kalla'."""
    kat = katalog or las_katalog()
    return {"system": {k: {x: v[x] for x in ("namn", "hojd", "djup", "sockel", "bredder", "ip")} for k, v in kat["system"].items()},
            "komponenter": {k: {"namn": v["namn"], "hojd": v.get("hojd"), "bredder": v.get("bredder"), "mattslag": v.get("mattslag")}
                            for k, v in kat["komponenter"].items()}}


def forhandsvisning(data, dpi=110, katalog=None):
    """Bladet som PNG-bytes (för förhandsvisning i gränssnittet) och varningarna. Skriver en temporär PDF som tas bort direkt."""
    import tempfile
    import pymupdf as fitz
    with tempfile.TemporaryDirectory() as td:
        pdf = rita(data, Path(td) / "s.pdf", katalog)
        doc = fitz.open(str(pdf))
        png = doc[0].get_pixmap(dpi=dpi).tobytes("png")
        doc.close()
    return png, list(rita.senaste_varningar)


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(2)
    with open(sys.argv[1], encoding="utf-8") as fh:
        underlag = json.load(fh)
    print("PDF:", rita(underlag, sys.argv[2]))
    if len(sys.argv) > 3:
        print("DXF:", rita_dxf(underlag, sys.argv[3]))
    for v in rita.senaste_varningar:
        print("OBS:", v)
