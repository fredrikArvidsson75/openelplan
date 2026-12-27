"""Enlinjeschema för elplan: ritar centralens grupper som A4-blad (stående) i en egen PDF.

 

Den här modulen ritar bara. Den läser inte placeringen och importerar inte elplan (elplan körs som __main__, och en import hade
gett en andra kopia med egen konfiguration). elplan.enlinje_data() bygger underlaget ur placeringen och skickar det hit.



 Symbolerna ligger som data i enlinje_symboler.json och ritas av enlinje_symboler.py. Alltihop ritas i en lång följd för centralen."""
import firma
import re
from pathlib import Path

import enlinje_symboler as sym

_FONTER = {}


def tbredd(txt, font="helv", pt=10.0):
    """"""
    import pymupdf as fitz
    if font not in _FONTER:
        _FONTER[font] = fitz.Font(font)
    return _FONTER[font].text_length(str(txt), fontsize=pt)


A4 = (595.3, 841.9)          # pt, stående
MARG = 28.0
RAD_H = 38.0                 # radhöjd i tabellen
SKENA_X = 76.0               # huvudskenans x
XC = 150.0                   # radens slut: utgående cirkel och inkommande pil
X_DEL = 98.0                 # delskenan bakom en jordfelsbrytare, vid sidan av huvudskenan
SYM_SKALA = 3.2              # pt per mm för planens symboler (mm är papperets mm i symbol_prim)
ROD = (0.75, 0.15, 0.15)
GRA = (0.35, 0.35, 0.35)
LJUS = (0.8, 0.8, 0.8)
# kolumner: (rubrik, vänsterkant, bredd) — vänsterkanten i pt från sidans vänsterkant
KOL = {"pol": (236.0, 28.0), "marstrom": (264.0, 44.0), "krets": (308.0, 38.0), "ledare": (346.0, 108.0), "betjanar": (454.0, 113.0)}

FIRMA_LOGO_RUTA = (72.25, 30.65, 158.65, 92.35)      # stående logotyp 86,4 × 61,7 pt (30,5 × 21,8 mm), lyft 7,5 pt som i Word-mallen (2026-12-23); gamla kvadratiska rutan var 25,8–112,2
FIRMA_X = (172.3, 318.1, 408.1, 469.3)     # fältens vänsterkanter
FIRMA_MARG = 70.8                          # strecket under huvudet går mellan marginalerna
HUVUD_SLUT = 125.3
SIDFOT_H = 54.0                           # så mycket av bladets underkant tar sidfoten
FRANKLIN = r"C:\Windows\Fonts\FRABK.TTF"


def _franklin():
    """Mallens teckensnitt (Franklin Gothic Book); saknas filen skrivs huvudet i Helvetica."""
    return {"fontname": "frabk", "fontfile": FRANKLIN} if Path(FRANKLIN).is_file() else {"fontname": "helv"}


def firma_ram(sida, data, dokument, sidnr, antal):
    """"""
    import pymupdf as fitz
    PW, PH = sida.rect.width, sida.rect.height
    snitt = _franklin()

    def t(x, y, txt, pt):
        sida.insert_text(fitz.Point(x, y), str(txt), fontsize=pt, **snitt)

    if data.get("logo"):
        sida.insert_image(fitz.Rect(*FIRMA_LOGO_RUTA), filename=data["logo"])
    else:
        t(FIRMA_LOGO_RUTA[0], 72, firma.KORT, 22)
    x1, x2, x3, x4 = FIRMA_X
    for x, y, bredd, etikett, varde in (
            (x1, 23.0, x2 - x1, "Dokument:", dokument), (x2, 23.0, x3 - x2, "Uppdragsnr:", data.get("uppdragsnr", "")),
            (x3, 23.0, 125.0, "Status:", data.get("status", "")),
            (x1, 46.8, x3 - x1, "Projektnamn:", data.get("projektnamn") or data.get("projekt", "")),
            (x3, 46.8, 125.0, "Författad av:", data.get("ritad_av") or firma.NAMN),
            (x3, 75.4, x4 - x3, "Datum:", data.get("datum", "")), (x4, 75.4, 62.0, "Reviderad:", data.get("revision") or "-")):
        t(x, y, etikett, 8)
        for i, rad in enumerate(_bryt(varde, bredd - 4, 10)[:2]):
            t(x, y + 10.8 + i * 11.3, rad, 10)
    sida.draw_rect(fitz.Rect(FIRMA_MARG, 123.86, PW - FIRMA_MARG, HUVUD_SLUT), color=None, fill=(0, 0, 0))
    t(70.2, PH - 40.8, firma.BYRA, 8)
    t(70.2, PH - 25.7, firma.WEBB.upper(), 8)
    t(PW - 109.7, PH - 25.7, f"Sida {sidnr} ({antal})", 8)


def _firma_huvud(sida, data, x, y, bredd, tx, hojd=88.0):
    """"""
    import pymupdf as fitz
    if data.get("logo"):
        sida.insert_image(fitz.Rect(x, y, x + bredd, y + hojd), filename=data["logo"])
        return
    tx(x, y + 18, firma.KORT, 18, "hebo")
    tx(x, y + 32, firma.BYRA, 8)


def _bryt(txt, bredd, pt, font="helv"):
    """Delar txt på blanksteg i rader som ryms på bredd pt. Ett ord som inte ryms står på egen rad."""
    import pymupdf as fitz
    ut, rad = [], ""
    for ord_ in str(txt).replace("–", "-").replace("—", "-").split():
        prov = (rad + " " + ord_).strip()
        if rad and tbredd(prov, font, pt) > bredd:
            ut.append(rad)
            rad = ord_
        else:
            rad = prov
    if rad:
        ut.append(rad)
    return ut


BOTTEN = A4[1] - SIDFOT_H    # lägsta y innehållet får nå (sidfoten ligger under)
FORKL_TOPP = 18.0            # rubrikraden över symbolförklaringen
FORKL_RAD_H = 10.5           # höjd per rad i symbolförklaringen


def tabell_topp(data):
    """y för tabellhuvudets underkant: samma rubrikblock på alla blad."""
    return HUVUD_SLUT + 8 + 28 + 28 + _forutsattn_h(data) + 26


def rader_per_sida(data):
    """Antal rader som ryms på ett blad, minst en. Det inkommande är den första raden på första bladet och räknas med."""
    sista_y = BOTTEN - 8
    return max(1, int((sista_y - tabell_topp(data)) / RAD_H))


def _tabell_slut(data, antal_rader):
    """y för tabellens underkant på ett blad med antal_rader rader."""
    return tabell_topp(data) + max(1, antal_rader) * RAD_H


def _forklaring_h(forklaring):
    return FORKL_TOPP + FORKL_RAD_H * len(forklaring) + 6.0


def _inkommande(data):
    """Det inkommande som första rad: huvudsäkringen (eller symbolen data['inkommande'] anger) i matningen, raden slutar med en pil in mot skenan."""
    return {"typ": "in", "kod": data.get("inkommande") or "SAK", "grupp": "", "pol": "", "sakring": data.get("huvud", ""), "kabel": "",
            "betjanar": "", "innehall": "", "symboler": [], "matning": data.get("matning", ""), "fran": data.get("fran", ""),
            "hos_mataren": data.get("matning_hos_mataren", False)}


def alla_rader(data):
    """Raderna i den ordning de ritas: det inkommande, sedan data['rader'] (grupper, styrgrupper och apparater i skenans följd)."""
    return [_inkommande(data)] + list(data["rader"])


def _kod(r):
    """Symbolkoden för en rad: raden anger den själv, annars dvärgbrytare. Okänd kod är ett fel (sym.symbol)."""
    k = r.get("kod") or "DB"
    sym.symbol(k)
    return k


def _forklaring(rader):
    """[(kod, text)] för symbolerna som ritas och har ett namn i biblioteket, och Plejd-enheterna i styrraderna, var och en en gång."""
    ut, sett = [], set()
    for r in rader:
        typ = r.get("typ", "grupp")
        if typ != "styr":
            for k in (("SAK", "JFB") if typ == "jfb" else (_kod(r),) + (("T",) if r.get("trafo") else ()) + (("PL",) if r.get("plintar") else ())
                      + ((r["kontakt"],) if r.get("kontakt") else ())):
                s = sym.symbol(k)
                if k not in sett and s.get("namn"):
                    sett.add(k)
                    ut.append((s.get("visa") or k, s["namn"]))
        for u in r.get("via") or []:
            if u["id"] not in sett:
                sett.add(u["id"])
                ut.append((u["id"], ICKE_PLEJD[u["id"]] if u["id"] in ICKE_PLEJD else "Plejd " + u["id"] + " eller likvärdigt" + (": " + u["namn"] if u.get("namn") else "")
                           + (", E " + u["enr"] if u.get("enr") else "")))
    return ut


def _delar(rader, per):
    """Raderna delade på blad, per rader i taget. En jordfelsbrytarsektion (huvudraden och dess grupper) börjar på ett nytt blad hellre än
    att delas, när den ryms på ett."""
    block = []
    for r in rader:
        if block and r.get("jfb") and r.get("typ") != "jfb" and block[-1][0].get("jfb") == r["jfb"]:
            block[-1].append(r)
        else:
            block.append([r])
    delar = [[]]
    for b in block:
        if delar[-1] and len(delar[-1]) + len(b) > per and len(b) <= per:
            delar.append([])
        for r in b:
            if len(delar[-1]) >= per:
                delar.append([])
            delar[-1].append(r)
    return delar


def _upplagg(data):
    """Hur en central delas upp på blad: (rader per blad, förklaringen, ryms förklaringen under tabellen, antal blad)."""
    rader = alla_rader(data)
    per = rader_per_sida(data)
    delar = _delar(rader, per)
    fork = _forklaring(rader)
    ryms = not fork or _tabell_slut(data, len(delar[-1])) + _forklaring_h(fork) <= BOTTEN
    if not ryms:          # hellre sista jordfelsbrytarsektionen med till förklaringens blad än förklaringen ensam på ett blad
        sist = delar[-1]
        n = next((i for i, r in enumerate(sist) if r.get("typ") == "jfb" and r.get("jfb") == sist[-1].get("jfb")), 0)
        if n and _tabell_slut(data, len(sist) - n) + _forklaring_h(fork) <= BOTTEN:
            delar, ryms = delar[:-1] + [sist[:n], sist[n:]], True
    return delar, fork, ryms, len(delar) + (0 if ryms else 1)


def forsta_sidor(data):
    """Första sidan (1-räknat) för var och en av scheman i listan data, så att ett schema kan öppnas på sitt eget blad i PDF:en."""
    ut, nr = [], 1
    for d in data:
        ut.append(nr)
        nr += _upplagg(d)[3]
    return ut


def rita(data, mal):
    """Skriver enlinjeschemat till mal (Path). data är underlaget för en central (elplan.enlinje_data) eller en lista av dem, en per central:
    alla centralerna ligger i samma PDF, i listans ordning, och BLAD NR / ANTAL BLAD räknar över hela PDF:en. Returnerar mal."""
    import pymupdf as fitz
    PW, PH = A4
    doc = fitz.open()
    alla = data if isinstance(data, (list, tuple)) else [data]
    upplagg = [_upplagg(d) for d in alla]
    totalt = sum(u[3] for u in upplagg)
    nr = 0
    for d, (delar, fork, ryms, _) in zip(alla, upplagg):
        for i, chunk in enumerate(delar, 1):
            nr += 1
            sida = doc.new_page(width=PW, height=PH)
            nasta = delar[i][0] if i < len(delar) else {}          # en sektion som delas fortsätter med sin delskena till bladets botten
            del_forts = bool(nasta.get("jfb")) and nasta.get("typ") != "jfb" and chunk[-1].get("jfb") == nasta.get("jfb")
            _blad(sida, d, chunk, nr, totalt, fork if ryms and i == len(delar) else None, fler=i < len(delar), forts=i > 1, del_forts=del_forts)
        if not ryms:                              # symbolförklaringen ryms inte under tabellen: eget blad
            nr += 1
            sida = doc.new_page(width=PW, height=PH)
            _blad(sida, d, [], nr, totalt, fork, ensam=True)
    mal = Path(mal)
    mal.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(mal))
    return mal


def rita_kabellista(data, mal):
    """Kabellistan som A4-PDF (liggande), en rad per fysisk kabel. data: {projekt, datum, status, ritad_av, fotnot, rader:[{id, grupp,
    sakring, kabel, fran, till, matar, langd_plan_m, lodratt_m, reserv_m, langd_text, e_nr}], kabeltyp_not}. 
    Inget hittas på: tomma fält lämnas tomma, saknad längd står som ! i rött. Fotnoten säger vad längden bygger på."""
    import pymupdf as fitz
    PW, PH = A4[1], A4[0]
    kol = [("Kabel-ID", 36.0, 44.0), ("Säkring", 80.0, 44.0), ("Kabel", 124.0, 92.0), ("Från", 216.0, 112.0), ("Till", 328.0, 122.0),
           ("Matar", 450.0, 104.0), ("Plan m", 554.0, 36.0), ("Lodr. m", 590.0, 40.0), ("Res. m", 630.0, 36.0), ("Längd m", 666.0, 48.0),
           ("E-nr", 714.0, 96.0)]
    doc = fitz.open()
    rader = data["rader"]
    # ett id bryts inte på två rader: är det längsta bredare än kolumnen (BEF-CENTRAL) breddas den, kolumnerna flyttas och E-nr lämnar utrymmet
    extra = max([0.0] + [fitz.get_text_length(str(r.get("id", "")), fontname="hebo", fontsize=8.5) + 6.0 - kol[0][2] for r in rader])
    if extra:
        kol = ([("Kabel-ID", 36.0, 44.0 + extra)] + [(rubrik, x + extra, w) for rubrik, x, w in kol[1:-1]]
               + [("E-nr", 714.0 + extra, 96.0 - extra)])
    y0 = HUVUD_SLUT + 20                       # kolumnrubrikernas baslinje; raderna slutar ovanför fotnoten
    per_sida = max(1, int((PH - 72 - (y0 + 36)) / 26.0) + 1)
    if any(r.get("rum") for r in rader):
        def nat(s):
            return [(0, int(d), "") if d.isdigit() else (1, 0, d.lower()) for d in re.split(r"(\d+)", str(s))]
        poster, forra = [], None
        for r in sorted(rader, key=lambda r: (not r.get("rum"), nat(r.get("rum", "")))):
            if r.get("rum", "") != forra:
                forra = r.get("rum", "")
                poster.append({"rubrik": forra or "Utan rum"})
            poster.append(r)
    else:
        poster = rader
    delar, sida = [], []
    for p in poster:
        if len(sida) >= per_sida or ("rubrik" in p and len(sida) == per_sida - 1):      # en rubrik står aldrig ensam sist på bladet
            delar.append(sida)
            sida = []
        sida.append(p)
    delar.append(sida)

    def m(x):
        return "" if x is None else str(x).replace(".", ",")

    for n, chunk in enumerate(delar, 1):
        s = doc.new_page(width=PW, height=PH)

        def tx(x, y, txt, pt=9, font="helv", color=(0, 0, 0)):
            s.insert_text(fitz.Point(x, y), str(txt).replace("–", "-").replace("—", "-"), fontsize=pt, fontname=font, color=color)

        firma_ram(s, data, "Kabellista", n, len(delar))
        if data.get("kabeltyp_not"):
            tx(PW - FIRMA_MARG - tbredd(data["kabeltyp_not"], "helv", 9), HUVUD_SLUT - 8, data["kabeltyp_not"], 9)
        for rubrik, x, _ in kol:
            tx(x, y0, rubrik, 8, "hebo")
        s.draw_line(fitz.Point(MARG, y0 + 6), fitz.Point(PW - MARG, y0 + 6), width=0.6)
        for i, r in enumerate(chunk):
            y = y0 + 22 + i * 26.0
            if "rubrik" in r:
                tx(MARG, y + 4, r["rubrik"], 10, "hebo")
                s.draw_line(fitz.Point(MARG, y + 14), fitz.Point(PW - MARG, y + 14), width=0.6)
                continue
            s.draw_rect(fitz.Rect(PW - MARG - 10, y - 8, PW - MARG, y + 2), color=(0, 0, 0), width=0.7)      # montörens kryssruta
            varden = [r.get("id", ""), r.get("sakring", ""), r.get("kabel", ""), r.get("fran", ""), r.get("till", ""), r.get("matar", ""),
                      m(r.get("langd_plan_m")), m(r.get("lodratt_m")), m(r.get("reserv_m")), r.get("langd_text", ""), r.get("e_nr", "")]
            for (rubrik, x, w), v in zip(kol, varden):
                rod = v in ("ej angiven", "!")
                rad = _bryt(v, w - 6, 8.5) if str(v) else []
                pt, steg, upp = 8.5, 9.5, 0.0
                if len(rad) > 2:                      # en text som inte får plats på två rader skrivs i 7 pt på tre, i stället för att kapas
                    rad, pt, steg, upp = _bryt(v, w - 6, 7), 7, 7.5, 3.5
                for q, ln in enumerate(rad[:3]):
                    tx(x, y - upp + q * steg, ln, pt, "hebo" if rubrik in ("Kabel-ID", "Längd m") else "helv", ROD if rod else (0, 0, 0))
            s.draw_line(fitz.Point(MARG, y + 14), fitz.Point(PW - MARG, y + 14), width=0.3, color=LJUS)
        for q, ln in enumerate(_bryt(data.get("fotnot") or "", PW - 2 * MARG - 16, 7)[:2]):
            tx(MARG + 8, PH - 66 + q * 9, ln, 7, "helv", GRA)
    mal = Path(mal)
    mal.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(mal))
    return mal


def _forutsattn_h(data):
    t = (data.get("forutsattningar") or "").strip()
    if not t:
        return 0.0
    import pymupdf as fitz  # noqa: F401  (_bryt behöver fitz)
    rader = []
    for stycke in t.splitlines():
        rader += _bryt(stycke, A4[0] - 2 * MARG - 16, 8.5) or [""]
    return 16.0 + 11.0 * len(rader)


def _blad(sida, data, rader, n, antal_blad, forklaring=None, fler=False, ensam=False, forts=False, del_forts=False):
    """Ett blad: rubrikblock, tabellhuvud och raderna. n och antal_blad är bladets nummer och antalet i hela PDF:en; fler = fler blad med rader
    följer för samma central, så skenan fortsätter; forts = bladet fortsätter skenan från föregående blad. forklaring ritas under tabellen;
    ensam = bladet har bara rubrikblocket och symbolförklaringen."""
    import pymupdf as fitz
    PW, PH = A4

    def tx(x, y, txt, pt=9, font="helv", color=(0, 0, 0)):
        sida.insert_text(fitz.Point(x, y), str(txt).replace("–", "-").replace("—", "-"), fontsize=pt, fontname=font, color=color)

    def linje(x0, y0, x1, y1, w=0.6, color=(0, 0, 0)):
        sida.draw_line(fitz.Point(x0, y0), fitz.Point(x1, y1), width=w, color=color)

    def cell(x, y, w, h, etikett, varde, pt=9, font="helv"):
        sida.draw_rect(fitz.Rect(x, y, x + w, y + h), width=0.5)
        tx(x + 3, y + 7, etikett, 5.5, "helv", GRA)
        rad = _bryt(varde, w - 6, pt, font) if varde else []
        for i, r in enumerate(rad[:2]):
            tx(x + 3, y + 7 + 9 + i * (pt + 1), r, pt, font)

    x0, x1 = MARG, PW - MARG
    firma_ram(sida, data, "Enlinjeschema", n, antal_blad)
    hy = HUVUD_SLUT + 8
    for rad_y, celler in ((hy, [("CENTRAL", data.get("central", "")), ("BILAGA NR", data.get("bilaga", "")),
                                ("RITNING (PLAN) NR", data.get("plan_ritning", "")), ("BLAD NR / ANTAL BLAD", f"{n} / {antal_blad}")]),
                          (hy + 28, [("MAX KORTSL STRÖM", data.get("ik", "")), ("LEDNINGSSYSTEM", data.get("ledningssystem", "")),
                                     ("SKYDDSFORM / KAPSLING", data.get("kapsling", ""))])):
        bw = (x1 - x0) / len(celler)
        for i, (e, v) in enumerate(celler):
            cell(x0 + i * bw, rad_y, bw, 28, e, v, 9, "hebo" if e == "CENTRAL" else "helv")
    y = hy + 56
    # --- förutsättningar
    t = (data.get("forutsattningar") or "").strip()
    if t:
        h = _forutsattn_h(data)
        tx(x0 + 8, y + 12, "OM INGET ANNAT ANGES", 8, "hebo")
        yy = y + 24
        for stycke in t.splitlines():
            for r in _bryt(stycke, (x1 - x0) - 16, 8.5) or [""]:
                tx(x0 + 8, yy, r, 8.5)
                yy += 11
        y += h
    linje(x0, y, x1, y, 0.6)
    if ensam:                                    # eget blad för symbolförklaringen
        _forklaring_rita(tx, linje, forklaring, y + 6)
        return
    # --- tabellhuvud
    ty = y
    for k, rubrik in (("pol", "Pol"), ("marstrom", "Märk-\nström"), ("krets", "Krets\n(grupp)"), ("ledare", "Ledare\nkabel"), ("betjanar", "Betjänar\nanm")):
        for i, r in enumerate(rubrik.split("\n")):
            tx(KOL[k][0], ty + 11 + i * 9, r, 8, "helv")
    tx(x0 + 8, ty + 11, "Apparater", 8, "helv")
    linje(x0, ty + 26, x1, ty + 26, 0.6)
    ry0 = ty + 26
    skena_start = ry0 if forts else None
    sista_tap = None
    del_start = del_tap = None

    def _delskena(slut):
        if del_start is not None and slut is not None and slut > del_start:
            linje(X_DEL, del_start, X_DEL, slut, 3.0)
    for i, r in enumerate(rader):
        cy = ry0 + i * RAD_H + RAD_H / 2
        typ = r.get("typ", "grupp")
        if skena_start is None:
            skena_start = cy
        tap = slinga = False
        i_sektion = bool(r.get("jfb")) and typ != "jfb"
        if not i_sektion:                                   # sektionen ovanför är slut
            _delskena(del_tap)
            del_start = del_tap = None
        if typ == "styr" and not r.get("kopplad"):
            _styrrad(sida, tx, r, cy)
        elif typ == "jfb":
            sym.apparatrad(sida, cy, SKENA_X, [("SAK1" if r.get("pol") == "1" else "SAK", None), ("JFB", None)], XC, slinga_x=X_DEL)
            tap, del_start = True, cy + sym.SLINGA_DY
        elif i_sektion:
            if del_start is None:                           # sektionen fortsätter från förra bladet
                del_start = ry0
            ut = sym.apparatrad(sida, cy, X_DEL, _enheter(r), _xc(r), forsta_x=_forsta_x(r, X_DEL), slut_over=_slut_over(r, typ), halv_rad=RAD_H / 2,
                                slinga_x=_lank_skena_x(r) if r.get("matar_rel") else None)
            _trafo_plintar(sida, tx, linje, r, ut, cy)
            _svang(sida, tx, linje, rader, i, r, ut, cy)
            del_tap = cy
        else:
            kod = _kod(r)
            ut = sym.apparatrad(sida, cy, SKENA_X, _enheter(r), _xc(r), forsta_x=_forsta_x(r, SKENA_X), slut_over=_slut_over(r, typ), halv_rad=RAD_H / 2,
                                slinga_x=_lank_skena_x(r) if r.get("matar_rel") else None)
            _trafo_plintar(sida, tx, linje, r, ut, cy)
            _svang(sida, tx, linje, rader, i, r, ut, cy)
            tap, slinga = bool(sym.symbol(kod).get("tap")), ut["slut"] == "slinga" and not r.get("matar_rel")
            if typ == "in" and not r.get("hos_mataren") and (r.get("matning") or r.get("fran")):
                txt = "INK. MATNING" + (" FRÅN " + r["fran"] if r.get("fran") else "")                     + ((", " if r.get("fran") else " ") + r["matning"] if r.get("matning") else "")
                for q, ln in enumerate(_bryt(txt, KOL["pol"][0] - 6 - (SKENA_X + 10), 7.5)[:2]):
                    tx(SKENA_X + 10, cy + 16.5 + q * 8, ln, 7.5, "helv")
        _kolumner(tx, r, cy)
        if slinga:
            linje(SKENA_X, skena_start, SKENA_X, cy, 3.0)
            skena_start, sista_tap = cy + sym.SLINGA_DY, None
        elif tap:
            sista_tap = cy
        linje(KOL["pol"][0] - 4, ry0 + (i + 1) * RAD_H, x1, ry0 + (i + 1) * RAD_H, 0.3, LJUS)
    ned = ry0 + max(1, len(rader)) * RAD_H
    _delskena(ned if del_forts else del_tap)
    slut_y = ned if fler else sista_tap
    if skena_start is not None and slut_y is not None and slut_y > skena_start:
        linje(SKENA_X, skena_start, SKENA_X, slut_y, 3.0)
    # kolumnlinjer
    for k in ("pol", "marstrom", "krets", "ledare", "betjanar"):
        linje(KOL[k][0] - 4, ty + 26, KOL[k][0] - 4, ned, 0.3, LJUS)
    linje(x0, ned, x1, ned, 0.6)
    if forklaring:
        _forklaring_rita(tx, linje, forklaring, ned + 6)


LANK_EXTRA = 26.0              # en rad med kontakt har en symbol till i serie, och en säkringsrads bygel svänger ut: slutet ligger så här långt till höger om XC
LANK_SKENA_DX = 5.0            # den nya skenan efter en säkringsrads bygel ligger så här långt till höger om skenan raden tappar av från


def _xc(r):
    """Var radens slut (utgående cirkel, inkommande pil, säkringsradens bygel) ligger: i den gemensamma kolumnen XC, eller längre ut när raden har
    en kontakt, är en manöversäkring för ett relä, eller är ett relä med en kabel utifrån."""
    if r.get("kopplad") and r.get("ingang"):
        return XC + 2 * LANK_EXTRA
    return XC + (LANK_EXTRA if r.get("kontakt") or r.get("matar_rel") else 0.0)


def _slut_over(r, typ):
    """Radens slut när det inte är symbolens eget: pil för det inkommande och för ett relä med kabel utifrån, ring efter kontakten, och bygeln
    (slinga) efter en manöversäkring."""
    if typ in ("in", "inmat"):
        return "pil"
    if r.get("kontakt"):
        return "ring"
    if r.get("matar_rel"):
        return "slinga"
    return "pil" if r.get("kopplad") and r.get("ingang") else None


def _lank_skena_x(r):
    """Den nya skenans x efter en säkringsrads bygel: strax till höger om skenan som raden tappar av från (delskenan i en jordfelsbrytarsektion)."""
    return (X_DEL if r.get("jfb") else SKENA_X) + LANK_SKENA_DX


def _forsta_x(r, skena_x):
    """Första symbolens cell: en kopplad styrrad har reläet i andra cellen, rakt över kontakten K i den styrda gruppens rad (som har skyddet i första)."""
    return skena_x + 8 + 3 * sym.H if r.get("typ") == "styr" and r.get("kopplad") else None


KOPPLAD_REL = "Styrrelä"       # texten i reläets ruta när en styrgrupp ritas med länk till kontakten i den styrda gruppens rad


def _enheter(r):
    """Radens apparater i serie: skyddet och, för en grupp med trafo, transformatorn efter det.

     Reläet står i andra cellen, rakt över kontakten, och
    båda får samma cellbredd så att länken går rakt. Manöversäkringen är en egen rad över reläet (matar_rel, se _svang). Utan kopplad,
    kontakt och matar_rel är raden som förut."""
    if r.get("typ") == "styr" and r.get("kopplad"):
        return [("A", KOPPLAD_REL, "nv")]
    e = [(_kod(r), r.get("text"))] + ([("T", None)] if r.get("trafo") else [])
    if r.get("kontakt"):
        e.append((r["kontakt"], None, "uvh", sym.cellbredd("A", KOPPLAD_REL)))
    return e


def _svang(sida, tx, linje, rader, i, r, ut, cy):
    """Säkringsraden (matar_rel) har en bygel som svänger tillbaka till en ny
    kort skena bredvid den gamla, och skenan ritas härifrån ned till reläraden. Reläraden (kopplad) tappar av från den skenan som en vanlig
    rad, och en kabel utifrån (ingang) står som text vid den inkommande pilen. Ligger säkringsraden på bladet före kommer skenan uppifrån."""
    xs = _lank_skena_x(r)
    if r.get("matar_rel"):
        linje(xs, ut["slinga_y"], xs, cy + (RAD_H if i + 1 < len(rader) and rader[i + 1].get("kopplad") else RAD_H / 2), 3.0)
    elif r.get("typ") == "styr" and r.get("kopplad"):
        c = ut["centrum"][0]
        if not (i > 0 and rader[i - 1].get("matar_rel")):
            linje(xs, cy - RAD_H / 2, xs, cy, 3.0)
        sym.linje(sida, xs, cy, c - sym.cellbredd("A", KOPPLAD_REL) / 2, cy)
        if r.get("ingang"):
            tx(c + sym.rutbredd("A", KOPPLAD_REL) / 2 + 4, cy - 4, r["ingang"], 6, "helv", GRA)


def _trafo_plintar(sida, tx, linje, r, ut, cy):
    """"""
    if not r.get("trafo"):
        return
    _mitt(tx, ut["centrum"][-1], cy - 10.5, r["trafo"], 6, "helv")
    delar = [p for p in r.get("plintar") or [] if p["antal"] > 0]
    n = sum(p["antal"] for p in delar)
    if not n:
        return
    steg = min(9.0, (RAD_H - 10) / max(1, n - 1))
    ys = [cy - steg * (n - 1) / 2 + i * steg for i in range(n)]
    x0, xb = ut["x_slut"], ut["x_slut"] + 8
    xr = xb + 11
    linje(x0, cy, xb, cy, 0.7)
    linje(xb, min(ys[0], cy), xb, max(ys[-1], cy), 0.7)
    for y in ys:
        linje(xb, y, xr - 2.2, y, 0.7)
        sym.rita_symbol(sida, "PL", xr, y)
    i = 0
    for p in delar:
        mitt = (ys[i] + ys[i + p["antal"] - 1]) / 2
        tx(xr + 6, mitt + 2.2, p["till"], 6.5, "helv")
        i += p["antal"]


def _kolumner(tx, r, cy):
    """Textkolumnerna för en rad: pol, märkström, krets, ledare, betjänar."""
    typ = r.get("typ", "grupp")
    sak = r.get("sakring", "")
    if typ == "in":
        txt = (f"{sak} A" if sak and sak.replace(",", "").replace(".", "").isdigit() else sak) if sak else "ej angiven"
        tx(KOL["marstrom"][0], cy + 3, txt, 9 if sak else 8, "helv", (0, 0, 0) if sak else ROD)
        return
    tx(KOL["pol"][0], cy + 3, r.get("pol", ""), 9)
    if typ == "kedja":                                     # en apparat i skenans följd har ingen säkring att sakna: tomt lämnas tomt
        _flerrad(tx, KOL["marstrom"], cy, _bryt(sak, KOL["marstrom"][1] - 6, 8.5)[:3])
    else:
        tx(KOL["marstrom"][0], cy + 3, sak or "ej angiven", 9 if sak else 8, "helv", (0, 0, 0) if sak else ROD)   # 8 pt: ryms före kolumnlinjen
    krets = r.get("grupp", "")
    pt = 10.0
    while pt > 6.0 and tbredd(krets, "hebo", pt) > KOL["krets"][1] - 3:     # en lång beteckning (AC201-01) krymps så att den ryms i kolumnen
        pt -= 0.5
    tx(KOL["krets"][0], cy + 3, krets, pt, "hebo")
    kab = r.get("kabel", "")
    if kab:
        _flerrad(tx, KOL["ledare"], cy, _bryt(kab, KOL["ledare"][1] - 4, 8.5)[:3])
    elif typ not in ("kedja", "jfb") and not r.get("i_centralen"):          # en grupp som sitter i centralen (i_centralen, t.ex. en styrrelä) har ingen egen kabel: kabeln till det den styr står på den styrda gruppens rad
        tx(KOL["ledare"][0], cy + 3, "ej angiven", 8.5, "helv", ROD)
    bet = r.get("betjanar", "")
    text, farg = (bet, (0, 0, 0)) if bet else (r.get("innehall", ""), GRA)
    _flerrad(tx, KOL["betjanar"], cy, _bryt(text, KOL["betjanar"][1] - 4, 8.5)[:3], farg)


def _forklaring_rita(tx, linje, forklaring, y):
    """Symbolförklaringen från y: rubrik och en rad per symbol (kod, namn)."""
    x0 = MARG
    tx(x0 + 8, y + 10, "SYMBOLFÖRKLARING", 8, "hebo")
    for i, (kod, txt) in enumerate(forklaring):
        yy = y + FORKL_TOPP + i * FORKL_RAD_H
        tx(x0 + 8, yy, kod, 7.5, "hebo")
        tx(x0 + 52, yy, txt, 7.5, "helv")


def _mitt(tx, x, y, txt, pt, font="helv", color=(0, 0, 0)):
    """Texten centrerad kring x."""
    tx(x - tbredd(txt, font, pt) / 2, y, txt, pt, font, color)


BRYTANDE = ("CTR-01", "Relä", "Styrrelä")
# Apparater i styr_via som inte är Plejd-produkter: id -> text i symbolförklaringen.
ICKE_PLEJD = {"Relä": "Relä i elcentralen, bryter matningen till belysningsgruppen", "Ur": "Kopplingsur (tidur) i elcentralen",
              "Styrrelä": "Styrrelä i elcentralen (nätverksansluten), bryter matningen till den styrda gruppen"}


def _styrrad(sida, tx, r, cy):
    """Raden har ingen ledning från skenan: gruppen har ingen säkring. Matning till
    enheterna är en pil uppifrån.  Inget hittas på: enheterna och
    de styrda grupperna är de som angetts."""
    kx = SKENA_X + 8 + sym.H
    if r.get("knapp"):
        _symbol(sida, r["knapp"], kx, cy)
    n = r.get("antal_knappar", 0)
    if r.get("knapp_text"):       # raden har ingen egen knapp i planen (en fyrknappspanel styr flera rader): texten anger vilken
        tx(SKENA_X + 5, cy + 16, r["knapp_text"], 6.0, "helv", GRA)
    else:
        tx(SKENA_X + 5, cy + 16, "1 tryckknapp" if n == 1 else f"{n} tryckknappar" if n else "inga tryckknappar i planen", 6.0, "helv", GRA if n else ROD)
    via = r.get("via") or []
    styrda = r.get("styr_grupper") or []
    pos = kx + 8                                         # ledningen går från knappen
    cur = pos + 8
    for k, u in enumerate(via):
        w = sym.rutbredd("A", u["id"])
        cx = cur + w / 2
        sym.linje(sida, pos, cy, cur, cy)
        sym.rita_symbol(sida, "A", cx, cy, u["id"])
        # matning uppifrån. CTR-01 eller relä sist i kedjan ligger i ledningen till lasten (reläet bryter matningen): då matas den från den styrda gruppen
        rel = k == len(via) - 1 and u["id"] in BRYTANDE
        _pil(sida, cx, cy - 16, cx, cy - 7)
        tx(cx + 3, cy - 11, ("matning från " + ", ".join(b["grupp"] for b in styrda)) if rel and styrda else "matning", 6, "helv", GRA)
        pos = cur + w
        cur = pos + 12
    xc = pos + 26
    sym.linje(sida, pos, cy, xc - sym.RING_D / 2, cy)
    sym.cirkel(sida, xc, cy)
    sista = via[-1]["id"] if via else ""
    ut_txt = "bryter matningen" if sista in BRYTANDE else "DALI" if sista == "DAL-01" else ""
    if ut_txt:
        tx(pos - 24, cy + 11, ut_txt, 6.5, "helv", GRA)      # under enheten, inte åt höger: där står gruppnamnet
    gx, xmax = xc + 7, KOL["pol"][0] - 6
    if not styrda:
        tx(gx, cy - 1, "grupp", 7, "helv", ROD)
        tx(gx, cy + 8, "ej angiven", 7, "helv", ROD)
        return
    linjer, rad, bredd = [], [], 0.0
    for b in styrda:
        w = tbredd(b["grupp"] + ",", "hebo", 8)
        if rad and gx + bredd + w > xmax:
            linjer.append(rad)
            rad, bredd = [], 0.0
        rad.append(b)
        bredd += w + 3
    linjer.append(rad)
    visa = linjer[:4]
    for q, rad in enumerate(visa):
        yy = cy + 3 - (len(visa) - 1) * 4.5 + q * 9
        xx = gx
        for k, b in enumerate(rad):
            txt = b["grupp"] + ("," if k < len(rad) - 1 or q < len(visa) - 1 else "")
            tx(xx, yy, txt, 8, "hebo", (0, 0, 0) if b.get("finns", True) else ROD)
            xx += tbredd(txt, "hebo", 8) + 3
    if len(linjer) > 4:
        tx(gx, cy + 3 + 4 * 4.5 + 5, f"+ {sum(len(x) for x in linjer[4:])} till", 6.5, "helv", GRA)
    if any(not b.get("finns", True) for b in styrda):
        tx(gx - 4, cy + 18, "finns inte i planen", 6, "helv", ROD)


def _pil(sida, x0, y0, x1, y1):
    """Linje med liten fylld pilspets i slutet (x1, y1), rakt nedåt (x0 == x1) eller åt höger."""
    import pymupdf as fitz
    sida.draw_line(fitz.Point(x0, y0), fitz.Point(x1, y1), width=0.8)
    if x0 == x1:
        pts = [fitz.Point(x1, y1), fitz.Point(x1 - 2.2, y1 - 5), fitz.Point(x1 + 2.2, y1 - 5)]
    else:
        pts = [fitz.Point(x1, y1), fitz.Point(x1 - 5, y1 - 2.2), fitz.Point(x1 - 5, y1 + 2.2)]
    sida.draw_polyline(pts + [pts[0]], width=0.8, fill=(0, 0, 0), color=(0, 0, 0))


def _flerrad(tx, kol, cy, rader, farg=(0, 0, 0)):
    """Skriver 1–3 textrader centrerade kring radens mitt (cy)."""
    for q, rad in enumerate(rader):
        tx(kol[0], cy + 3 - (len(rader) - 1) * 5 + q * 10, rad, 8.5, "helv", farg)


def _symbol(sida, s, cx, cy):
    """Ritar en av planens symboler (primitiver i papperets mm, y uppåt) med mitten i (cx, cy)."""
    import pymupdf as fitz
    sh = sida.new_shape()
    rgb, sk = s["rgb"], SYM_SKALA
    for pr in s["prim"]:
        if pr[0] == "l":
            sh.draw_line(fitz.Point(cx + pr[1] * sk, cy - pr[2] * sk), fitz.Point(cx + pr[3] * sk, cy - pr[4] * sk))
            sh.finish(color=rgb, width=0.7)
        elif pr[0] == "c":
            sh.draw_circle(fitz.Point(cx + pr[1] * sk, cy - pr[2] * sk), pr[3] * sk)
            sh.finish(color=rgb, width=0.7, fill=rgb if pr[4] else None)
        elif pr[0] == "p":
            sh.draw_polyline([fitz.Point(cx + px * sk, cy - py * sk) for px, py in pr[1]])
            sh.finish(color=rgb, width=0.7, fill=rgb if pr[2] else None, closePath=True)
    sh.commit()
    for pr in s["prim"]:
        if pr[0] == "t":
            sida.insert_text(fitz.Point(cx + pr[1] * sk, cy - pr[2] * sk), pr[4], fontsize=pr[3] * sk * 1.1, fontname="helv", color=rgb)
