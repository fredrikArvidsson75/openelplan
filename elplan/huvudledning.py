"""Huvudledningsschema (stigarschema) för elplan: matningsträdet som A4-blad (stående) i en egen PDF.

Schemat visar hur anläggningens fördelningsobjekt matar varandra: ställverk, centraler, undercentraler och matarskåp som rutor, och på
varje ledning matande kabel (ledningstyp och area). Växelriktare hänger på det ställverk eller den central deras AC-kabel går till, med
pilen mot den som tar emot. Trädet ritas från vänster till höger: den som matar står till vänster om dem den matar.

Den här modulen ritar bara. Den läser inte placeringen och importerar inte elplan (elplan körs som __main__, och en import hade gett en
andra kopia med egen konfiguration). elplan.huvudledning_data() bygger underlaget ur placeringen och skickar det hit; rubrikblocket,
radbrytningen och logotyperna är enlinje.py:s.

 

Våningsband (tillägg 2026-11-30): har minst en ruta en våning (egenskapen Våning) ritas i stället ett schema i våningsband, A4 liggande eller
större, med rutorna i bandet för sin våning och en lodrät kanalskena (stigare) per kraftslag (ÖL, VL, MVL) som ledningarna mellan våningarna
ansluter till. Utan en enda våning ritas matningsträdet som förut, blad för blad: ett enplansuppdrag har ingen våningsindelning att visa.

Nätschemat för tele (natschema) ritas av rita_natschema längst ned i filen."""
from pathlib import Path

import enlinje as E

A4 = E.A4
MARG = E.MARG
ROD, GRA, LJUS = E.ROD, E.GRA, E.LJUS
RUTA_H = 44.0                  # rutans höjd (fyra rader text)
RAD_H = 52.0                   # lägsta radavstånd mellan två rutor i höjdled
RUBRIK_H = 118.0               # rubrikblockets höjd, som enlinjeschemats
LEGEND_H = 34.0                # symbolförklaring under trädet
BOTTEN = E.BOTTEN


def _trad(noder):
    """(rötter, barn) ur noderna: barn[id] är de rutor som matas från id (växelriktarna först, annars i planens ordning). En nod som matas
    från något som inte finns, eller som ingår i en slinga utan rot, räknas som rot så att inget faller bort. Ritas aldrig i en slinga."""
    ids = {n["id"] for n in noder}
    barn = {n["id"]: [] for n in noder}
    roter = []
    for n in noder:
        if n.get("fran") and n["fran"] in ids and n["fran"] != n["id"]:
            barn[n["fran"]].append(n)
        else:
            roter.append(n)
    for k in barn:
        barn[k].sort(key=lambda c: not c.get("inmat"))             # stabil: växelriktarna först, annars planens ordning
    nad = set()

    def tag(n):
        if n["id"] in nad:
            return
        nad.add(n["id"])
        for c in barn[n["id"]]:
            tag(c)
    for r in roter:
        tag(r)
    for n in noder:                                                # en slinga utan rot: första noden i den blir rot
        if n["id"] not in nad:
            roter.append(n)
            tag(n)
    return roter, barn


def _djup(roter, barn):
    """{id: antal led från roten}, slingor stoppas."""
    d = {}

    def gå(n, i):
        if n["id"] in d:
            return
        d[n["id"]] = i
        for c in barn[n["id"]]:
            gå(c, i + 1)
    for r in roter:
        gå(r, 0)
    return d


def _lov(n, barn, sett=None):
    """Lövens id i trädets ordning under n (n själv om den inte har några barn)."""
    sett = sett if sett is not None else set()
    if n["id"] in sett:
        return []
    sett.add(n["id"])
    kids = [c for c in barn[n["id"]] if c["id"] not in sett]
    if not kids:
        return [n["id"]]
    return [x for c in kids for x in _lov(c, barn, sett)]


def kapacitet():
    """Antal löv (rader) som ryms på ett blad."""
    return max(1, int((BOTTEN - LEGEND_H - (MARG + RUBRIK_H + 14)) // RAD_H))


def sidor(data):
    """Bladen som listor av lövens id i trädets ordning: [[id, ...], ...]. Tomt underlag ger ett tomt blad, så att PDF:en alltid har en sida."""
    roter, barn = _trad(data.get("noder") or [])
    lov, sett = [], set()
    for r in roter:
        lov += [x for x in _lov(r, barn, sett)]
    k = kapacitet()
    return [lov[i:i + k] for i in range(0, len(lov), k)] or [[]]


def rita(data, mal):
    """Skriver huvudledningsschemat till mal (Path) och returnerar mal. data är elplan.huvudledning_data."""
    import pymupdf as fitz
    if data.get("vaningar"):
        return rita_stigare(data, mal)
    PW, PH = A4
    noder = data.get("noder") or []
    roter, barn = _trad(noder)
    djup = _djup(roter, barn)
    antal_niv = (max(djup.values()) + 1) if djup else 1
    per_id = {n["id"]: n for n in noder}
    doc = fitz.open()
    alla_sidor = sidor(data)
    forekommer = {}                                                # id -> antal blad rutan ritas på
    for lov in alla_sidor:
        for n in noder:
            if _lov_under(n, barn) & set(lov):
                forekommer[n["id"]] = forekommer.get(n["id"], 0) + 1
    x0, x1 = MARG, PW - MARG
    pil_b = 50.0 if any(r.get("in") for r in roter) else 0.0       # en rot som matas utifrån får plats för inkommande pil och kabel
    inre = (x1 - x0) - 24.0 - pil_b                                # bredden trädet får
    ruta_b = max(76.0, min(132.0, (inre - (antal_niv - 1) * 48.0) / antal_niv))
    glapp = (inre - antal_niv * ruta_b) / (antal_niv - 1) if antal_niv > 1 else 0.0
    for nr, lov in enumerate(alla_sidor, 1):
        sida = doc.new_page(width=PW, height=PH)

        def tx(x, y, txt, pt=9, font="helv", color=(0, 0, 0)):
            sida.insert_text(fitz.Point(x, y), str(txt).replace("–", "-").replace("—", "-"), fontsize=pt, fontname=font, color=color)

        def linje(xa, ya, xb, yb, w=0.7, color=(0, 0, 0)):
            sida.draw_line(fitz.Point(xa, ya), fitz.Point(xb, yb), width=w, color=color)

        _rubrik(sida, data, nr, len(alla_sidor), tx)
        ty0 = MARG + RUBRIK_H + 14
        y_rad = {}
        i = 0
        for l in lov:
            y_rad[l] = ty0 + i * RAD_H + RAD_H / 2
            i += 1
        # y per ruta: lövet har sin rad, en ruta med barn på bladet står mitt för sina barn på bladet
        y = {}
        pa_bladet = set(lov)

        def lagg(n, sett):
            if n["id"] in sett:
                return None
            sett.add(n["id"])
            kids = [c for c in barn[n["id"]] if c["id"] not in sett]
            ys = [yy for yy in (lagg(c, sett) for c in kids) if yy is not None]
            if ys:
                y[n["id"]] = (ys[0] + ys[-1]) / 2
            elif n["id"] in pa_bladet:
                y[n["id"]] = y_rad[n["id"]]
            else:
                return None
            return y[n["id"]]
        sett = set()
        for r in roter:
            lagg(r, sett)
        kol_x = lambda d: x0 + 12 + pil_b + d * (ruta_b + glapp)
        # ledningar först (under rutorna)
        for n in noder:
            if n["id"] not in y:
                continue
            xr = kol_x(djup[n["id"]])
            if n.get("fran") in y and n["fran"] in djup and n["fran"] != n["id"]:
                p = per_id[n["fran"]]
                xp = kol_x(djup[p["id"]]) + ruta_b
                yp, yc = y[p["id"]], y[n["id"]]
                xm = xp + min(10.0, glapp / 3)
                linje(xp, yp, xm, yp, 1.2)
                linje(xm, yp, xm, yc, 1.2)
                linje(xm, yc, xr, yc, 1.2)
                if n.get("inmat"):                                  # växelriktarens AC-kabel: pilen mot den som tar emot
                    _pilspets(sida, xp, yp, "vanster")
                else:
                    _pilspets(sida, xr, yc, "hoger")
                _kabel_text(tx, n, xm + 3, xr - 2, yc)
            elif n.get("in"):                                       # en rot som matas utifrån: pil in från vänster, med kabeln
                linje(x0 + 6, y[n["id"]], xr, y[n["id"]], 1.2)
                _pilspets(sida, xr, y[n["id"]], "hoger")
                _kabel_text(tx, {"kabel": n["in"]}, x0 + 8, xr - 2, y[n["id"]])
        for n in noder:
            if n["id"] in y:
                _ruta(sida, tx, n, kol_x(djup[n["id"]]), y[n["id"]], ruta_b, forekommer.get(n["id"], 1) > 1)
        _forklaring(sida, tx, linje, x0, BOTTEN - LEGEND_H + 8)
    mal = Path(mal)
    mal.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(mal))
    return mal


def _lov_under(n, barn):
    return set(_lov(n, barn))


def _pilspets(sida, x, y, riktning):
    """Fylld pilspets med spetsen i (x, y), pekande åt höger eller åt vänster."""
    import pymupdf as fitz
    d = -5.5 if riktning == "hoger" else 5.5
    pts = [fitz.Point(x, y), fitz.Point(x + d, y - 2.4), fitz.Point(x + d, y + 2.4)]
    sida.draw_polyline(pts + [pts[0]], width=0.7, fill=(0, 0, 0), color=(0, 0, 0))


def _passa(text, bredd, pt, font="helv", min_pt=5.0):
    """Största fontstorleken (högst pt) där texten ryms på bredden, så att ett långt ord inte går över kanten. Texten ändras aldrig."""
    while pt > min_pt and E.tbredd(text, font, pt) > bredd:
        pt -= 0.25
    return pt


def _kabel_text(tx, n, xa, xb, yc):
    """"""
    bredd = max(20.0, xb - xa - 4.0)
    text = str(n.get("kabel") or "").strip()
    rader, farg = (E._bryt(text, bredd, 6.8)[:3], (0, 0, 0)) if text else (E._bryt("kabel ej angiven", bredd, 6.8)[:2], ROD)
    pt = _passa(max(rader, key=lambda r: E.tbredd(r, "helv", 6.8)), bredd, 6.8)
    for i, r in enumerate(rader):                                   # i läsordning, så att text som kopieras ur PDF:en blir rätt
        tx(xa, yc - 2.5 - (len(rader) - 1 - i) * (pt + 0.8), r, pt, "helv", farg)


def _ruta(sida, tx, n, x, yc, b, forts):
    """Rutan för ett fördelningsobjekt eller en växelriktare: beteckning, slag, huvudsäkring och kortslutning/kapsling."""
    import pymupdf as fitz
    y = yc - RUTA_H / 2
    sida.draw_rect(fitz.Rect(x, y, x + b, y + RUTA_H), width=0.9 if not n.get("inmat") else 0.6, color=(0, 0, 0), fill=(1, 1, 1))
    def rad_pt(dy, text, pt, font="helv", farg=(0, 0, 0)):
        if str(text).strip():
            tx(x + 3, y + dy, text, _passa(text, b - 6, pt, font), font, farg)
    rad_pt(10, n.get("namn", ""), 9.5, "hebo")
    rad_pt(19.5, n.get("slag", "") + (" (befintlig)" if n.get("bef") else ""), 6.8, "helv", GRA)
    if not n.get("inmat"):
        huv = str(n.get("huvud") or "").strip()
        rad_pt(29, ("Huvudsäkring " + huv) if huv else "Huvudsäkring ej angiven", 7, "helv", (0, 0, 0) if huv else ROD)
        rad_pt(38, ", ".join(v for v in (str(n.get("ik") or "").strip(), str(n.get("kapsling") or "").strip()) if v), 6.8, "helv", GRA)
    if forts:
        tx(x + b - E.tbredd("forts.", "helv", 6.5) - 3, y + RUTA_H - 3, "forts.", 6.5, "helv", GRA)


def _forklaring(sida, tx, linje, x0, y):
    """Förklaring under trädet: symbolerna och betydelsen av rött."""
    import pymupdf as fitz
    tx(x0 + 8, y, "FÖRKLARING", 6.5, "hebo")
    sida.draw_rect(fitz.Rect(x0 + 8, y + 5, x0 + 30, y + 15), width=0.9)
    tx(x0 + 34, y + 12.5, "Central, undercentral, ställverk, matarskåp", 7)
    sida.draw_rect(fitz.Rect(x0 + 8, y + 18, x0 + 30, y + 28), width=0.6)
    tx(x0 + 34, y + 25.5, "Växelriktare: pilen visar vart AC-kabeln går", 7)
    tx(x0 + 272, y + 12.5, "Röd text: uppgiften är inte angiven", 7, "helv", ROD)
    tx(x0 + 272, y + 25.5, "Kabeln på en ledning är den som matar rutan den pekar på", 7, "helv", GRA)


def _rubrik(sida, data, n, antal, tx, sidstorlek=None, titel="HUVUDLEDNINGSSCHEMA"):
    """Rubrikblock som enlinjeschemats: firma, uppdrag, ritningens namn och nummer, datum, blad, status, ritad av, revision."""
    import pymupdf as fitz
    PW, PH = sidstorlek or A4
    x0, x1 = MARG, PW - MARG
    sida.draw_rect(fitz.Rect(x0, MARG, x1, PH - MARG), width=1.0)
    hy = MARG

    def cell(x, y, w, h, etikett, varde, pt=9, font="helv"):
        sida.draw_rect(fitz.Rect(x, y, x + w, y + h), width=0.5)
        tx(x + 3, y + 7, etikett, 5.5, "helv", GRA)
        for i, r in enumerate((E._bryt(varde, w - 6, pt, font) if varde else [])[:2]):
            tx(x + 3, y + 7 + 9 + i * (pt + 1), r, pt, font)

    sida.draw_rect(fitz.Rect(x0, hy, x0 + 175, hy + RUBRIK_H), width=0.5)
    E._firma_huvud(sida, data, x0 + 8, hy + 12, 159, tx)
    sida.draw_rect(fitz.Rect(x0 + 175, hy, x0 + 365, hy + RUBRIK_H), width=0.5)
    tx(x0 + 181, hy + 8, "UPPDRAG", 5.5, "helv", GRA)
    for i, r in enumerate(E._bryt(data.get("projekt", ""), 178, 11, "hebo")[:3]):
        tx(x0 + 181, hy + 24 + i * 13, r, 11, "hebo")
    tx(x0 + 181, hy + 96, titel, 12, "hebo")
    cw, ch = 87.0, 29.5
    gx = x0 + 365
    celler = [("RITNING NR", data.get("ritningsnr", "")), ("RITNING (PLAN) NR", data.get("plan_ritning", "")),
              ("DATUM", data.get("datum", "")), ("BLAD NR / ANTAL BLAD", f"{n} / {antal}"),
              ("STATUS", data.get("status", "")), ("LEDNINGSSYSTEM", data.get("ledningssystem", "")),
              ("RITAD AV", data.get("ritad_av", "")), ("REVISION", data.get("revision", ""))]
    for i, (e, v) in enumerate(celler):
        cell(gx + (i % 2) * cw, hy + (i // 2) * ch, cw, ch, e, v, 9, "hebo" if i == 0 else "helv")
    sida.draw_line(fitz.Point(x0, hy + RUBRIK_H), fitz.Point(x1, hy + RUBRIK_H), width=0.6)


# ----------------------------------------------------------------- våningsband (tillägg 2026-11-30)
STIGARE_SLAG = ("ÖL", "VL", "MVL")                     # kraftslagen: övrig, viktig och mycket viktig last
SIDOR = ((842.0, 595.3), (1190.6, 841.9), (1683.8, 1190.6), (2383.9, 1683.8))      # A4, A3, A2, A1 liggande, pt
BAND_H = 120.0                                         # lägsta bandhöjd: ruta (44) + ledningarna under den (48) + våningens namn
STIGARE_SPALT = 44.0                                   # avstånd mellan två stigare
UNDER_RUTA = 48.0                                      # fritt avstånd under rutorna, där ledningarna mot stigarna går


def _band(data):
    """"""
    band = list(data.get("vaningar") or [])
    if any(not n.get("vaning") for n in data.get("noder") or []):
        band.append("")
    return band


def sidstorlek(data):
    """Första av A4, A3, A2, A1 liggande där varje band får BAND_H och bandet med flest rutor ryms bredvid stigarna."""
    band = _band(data)
    flest = max([sum(1 for n in data["noder"] if (n.get("vaning") or "") == b) for b in band] + [1])
    for w, h in SIDOR:
        if (h - 2 * MARG - RUBRIK_H - 14 - LEGEND_H - 4) / len(band) >= BAND_H and flest * 100 + 240 <= w - 2 * MARG:
            return w, h
    return SIDOR[-1]


def _over(n, per_id):
    """Ledningen till n går mellan två våningar: den som matar står i ett annat band. Den går då via kanalskenan."""
    p = per_id.get(n.get("fran"))
    return p is not None and p["id"] != n["id"] and (p.get("vaning") or "") != (n.get("vaning") or "")


def _hlinje(linje, xa, xb, y, hopp=(), w=0.7, halv=3.5):
    """Vågrät linje xa -> xb på höjden y, avbruten (ett hopp utan koppling) vid varje x i hopp."""
    a, b = sorted((xa, xb))
    pos = a
    for g in sorted(h for h in hopp if a < h < b):
        if g - halv > pos:
            linje(pos, y, g - halv, y, w)
        pos = max(pos, g + halv)
    if b > pos:
        linje(pos, y, b, y, w)


def _stigare(sida, xk, ya, yb):
    """En lodrät kanalskena: två linjer med tvärstreck."""
    import pymupdf as fitz
    for dx in (-2.5, 2.5):
        sida.draw_line(fitz.Point(xk + dx, ya), fitz.Point(xk + dx, yb), width=1.4, color=(0, 0, 0))
    y = ya
    while y <= yb:
        sida.draw_line(fitz.Point(xk - 2.5, y), fitz.Point(xk + 2.5, y), width=0.4, color=(0, 0, 0))
        y += 7


def _pil_ned(sida, x, y):
    """Fylld pilspets med spetsen i (x, y), pekande nedåt."""
    import pymupdf as fitz
    pts = [fitz.Point(x, y), fitz.Point(x - 2.4, y - 5.5), fitz.Point(x + 2.4, y - 5.5)]
    sida.draw_polyline(pts + [pts[0]], width=0.7, fill=(0, 0, 0), color=(0, 0, 0))


def rita_stigare(data, mal):
    """Skriver huvudledningsschemat i våningsband till mal (Path): ett blad, A4 liggande eller större. Rutorna står i bandet för sin våning;
    ledningen mellan två våningar går via en kanalskena (stigare) per kraftslag. Den matande och den matade rutan ansluter var för sig till
    skenan, och kabeln står vid den matade. Ledning inom en våning är en linje mellan rutorna (över rutorna när de inte står intill varandra)."""
    import pymupdf as fitz
    noder = data.get("noder") or []
    per_id = {n["id"]: n for n in noder}
    band = _band(data)
    PW, PH = sidstorlek(data)
    doc = fitz.open()
    sida = doc.new_page(width=PW, height=PH)

    def tx(x, y, txt, pt=9, font="helv", color=(0, 0, 0)):
        sida.insert_text(fitz.Point(x, y), str(txt).replace("–", "-").replace("—", "-"), fontsize=pt, fontname=font, color=color)

    def linje(xa, ya, xb, yb, w=0.7, color=(0, 0, 0)):
        sida.draw_line(fitz.Point(xa, ya), fitz.Point(xb, yb), width=w, color=color)

    _rubrik(sida, data, 1, 1, tx, (PW, PH))
    x0, x1 = MARG, PW - MARG
    y0, ybot = MARG + RUBRIK_H + 14, PH - MARG - 4 - LEGEND_H
    bh = (ybot - y0) / len(band)
    yl = {b: y0 + (i + 1) * bh for i, b in enumerate(band)}                # golvlinjens y per band
    slag_i_bruk = {n.get("kraftslag") or "" for n in noder if _over(n, per_id)}
    kol = ([k for k in STIGARE_SLAG if k in slag_i_bruk] + sorted(k for k in slag_i_bruk if k and k not in STIGARE_SLAG)
           + ([""] if "" in slag_i_bruk else []))
    xs = {k: x1 - 22 - (len(kol) - 1 - i) * STIGARE_SPALT for i, k in enumerate(kol)}
    inpil = 50.0 if any(n.get("in") and n.get("fran") not in per_id for n in noder) else 0.0
    zx0, zx1 = x0 + 14 + inpil, (min(xs.values()) if xs else x1) - 30
    plats, rad_per_band = {}, {}                                           # id -> (x, y i rutans mitt, bredd)
    for b in band:
        rad = [n for n in noder if (n.get("vaning") or "") == b]
        rad_per_band[b] = [n["id"] for n in rad]
        if not rad:
            continue
        bw = max(60.0, min(132.0, (zx1 - zx0 - (len(rad) - 1) * 40) / len(rad)))
        gap = min(60.0, (zx1 - zx0 - len(rad) * bw) / (len(rad) - 1)) if len(rad) > 1 else 0.0
        for i, n in enumerate(rad):
            plats[n["id"]] = (zx0 + i * (bw + gap), yl[b] - UNDER_RUTA - RUTA_H / 2, bw)
    for b in band:                                                         # golvlinjer, våningens namn överst i bandet
        linje(x0, yl[b], x1, yl[b], 0.5, (0.55, 0.55, 0.55))
        tx(x0 + 5, yl[b] - bh + 12, b or "VÅNING EJ ANGIVEN", 9, "hebo", (0, 0, 0) if b else ROD)
    for k, xk in xs.items():                                               # kanalskenorna, med kraftslaget överst
        _stigare(sida, xk, y0 - 2, yl[band[-1]])
        namn = k or "ej angivet"
        tx(xk - E.tbredd(namn, "hebo", 8) / 2, y0 - 6, namn, 8, "hebo", (0, 0, 0) if k else ROD)

    # ledningar inom en våning: rakt mellan rutor som står intill varandra, annars över rutorna
    for n in noder:
        p = per_id.get(n.get("fran"))
        if p is None or p["id"] == n["id"] or _over(n, per_id) or p["id"] not in plats or n["id"] not in plats:
            continue
        (px, pyc, pb), (nx, nyc, nb) = plats[p["id"]], plats[n["id"]]
        rad = rad_per_band[n.get("vaning") or ""]
        hoger = px < nx
        if abs(rad.index(p["id"]) - rad.index(n["id"])) == 1:
            xa, xb = (px + pb, nx) if hoger else (px, nx + nb)
            linje(xa, pyc, xb, pyc, 1.2)
            if n.get("inmat"):                                             # växelriktarens AC-kabel: pilen mot den som tar emot
                _pilspets(sida, xa, pyc, "vanster" if hoger else "hoger")
            else:
                _pilspets(sida, xb, pyc, "hoger" if hoger else "vanster")
            _kabel_text(tx, n, min(xa, xb) + 3, max(xa, xb) - 2, pyc)
        else:
            ya, xa, xb = pyc - RUTA_H / 2, px + pb / 2, nx + nb / 2
            yt = ya - 9
            linje(xa, ya, xa, yt, 1.2)
            linje(xa, yt, xb, yt, 1.2)
            linje(xb, yt, xb, ya, 1.2)
            _pil_ned(sida, xb, ya)
            _kabel_text(tx, n, min(xa, xb) + 3, max(xa, xb) - 2, yt)
    for n in noder:                                                        # en ruta som matas utifrån: pil in från vänster
        if n.get("in") and n.get("fran") not in per_id and n["id"] in plats:
            x, yc, _ = plats[n["id"]]
            linje(x0 + 6, yc, x, yc, 1.2)
            _pilspets(sida, x, yc, "hoger")
            _kabel_text(tx, {"kabel": n["in"]}, x0 + 8, x - 2, yc)

    # ledningar mellan våningar: den matade ansluter med sin kabel, den matande utan. En ruta kan ha flera anslutningar.
    anslut = {}                                                            # (id, kraftslag) -> kabel (None: den matande rutans sida)
    for n in noder:
        if _over(n, per_id):
            anslut[(n["id"], n.get("kraftslag") or "")] = n.get("kabel") or ""
    for n in noder:
        if _over(n, per_id):
            anslut.setdefault((n["fran"], n.get("kraftslag") or ""), None)
    per_ruta = {}
    for (nid, k) in anslut:
        per_ruta.setdefault(nid, []).append(k)
    xc = {(nid, k): plats[nid][0] + plats[nid][2] * (i + 1) / (len(ks) + 1) for nid, ks in per_ruta.items() for i, k in enumerate(ks)}
    per_band = {}
    for (nid, k) in anslut:
        per_band.setdefault(per_id[nid].get("vaning") or "", []).append((nid, k))
    yk = {}
    for b, lista in per_band.items():                                      # längst till höger högst upp: ingen ledning korsar en annan rutas
        steg = min(9.0, 30.0 / max(1, len(lista) - 1))                     # alla anslutningar ryms under rutorna, hur många de än är
        for j, ent in enumerate(sorted(lista, key=lambda e: -xc[e])):
            yk[ent] = yl[b] - UNDER_RUTA + 15 + j * steg
    for (nid, k), kabel in anslut.items():
        x, yc, bw = plats[nid]
        xa, y = xc[(nid, k)], yk[(nid, k)]
        linje(xa, yc + RUTA_H / 2, xa, y, 0.9)
        _hlinje(linje, xa, xs[k] - 3, y, list(xs.values()), 0.9)
        sida.draw_rect(fitz.Rect(xs[k] - 3, y - 3, xs[k] + 3, y + 3), width=0.8, color=(0, 0, 0), fill=(1, 1, 1))
        if kabel is not None:
            _kabel_text(tx, {"kabel": kabel}, xa + 4, xs[k] - 8, y)
    for n in noder:                                                        # rutorna sist, ovanpå ledningarna
        if n["id"] in plats:
            x, yc, bw = plats[n["id"]]
            _ruta(sida, tx, {**n, "slag": n.get("slag", "") + (f" · {n['kraftslag']}" if n.get("kraftslag") else "")}, x, yc, bw, False)
    _forklaring_stigare(sida, tx, linje, x0, ybot + 8)
    mal = Path(mal)
    mal.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(mal))
    return mal


def _forklaring_stigare(sida, tx, linje, x0, y):
    """Förklaring under våningsbanden: rutan, kanalskenan med kraftslagen, anslutningen och betydelsen av rött."""
    import pymupdf as fitz
    tx(x0 + 8, y, "FÖRKLARING", 6.5, "hebo")
    sida.draw_rect(fitz.Rect(x0 + 8, y + 5, x0 + 30, y + 15), width=0.9)
    tx(x0 + 34, y + 12.5, "Central, undercentral, ställverk, matarskåp", 7)
    _stigare(sida, x0 + 19, y + 18, y + 28)
    tx(x0 + 34, y + 25.5, "Kanalskena (stigare), en per kraftslag: ÖL övrig last, VL viktig last, MVL mycket viktig last", 7)
    sida.draw_rect(fitz.Rect(x0 + 380, y + 6, x0 + 386, y + 12), width=0.8, fill=(1, 1, 1))
    tx(x0 + 392, y + 12.5, "Anslutning till kanalskenan: kabeln står vid den matade rutan", 7)
    tx(x0 + 380, y + 25.5, "Röd text: uppgiften är inte angiven", 7, "helv", ROD)
