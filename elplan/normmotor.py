"""Motorn gör det Hagercad gör för en central (varje produkt har ett fysiskt mått, apparaterna läggs i ordning, kapslingen väljs efter
innehållet och reserven), men ur öppna produktdatablad: 

Underlaget är enlinjeschemats rader (`elplan.enlinje_data`), så att schemat och centralen aldrig går isär. Den här modulen räknar och ritar; den
importerar inte elplan (se enlinje.py: en import ger en andra kopia med egen konfiguration). `elplan.normcentral_data` bygger underlaget.

Ordning, vänster till höger och uppifrån och ned: huvudbrytare, de apparater som ligger i matningen före grupperna (överspänningsskydd, energimätare), därefter varje
jordfelsbrytare följd av sina egna grupper, grupper utan jordfelsbrytare, och sist styrutrustningen (Plejd-enheter, kopplingsur, kontaktor, styrrelä). Raderna fylls från vänster.


Reserv: lediga moduler delat med kapslingens moduler ska vara minst central_reserv_procent (standard 20, projektfilens värde går före). Kapslingen är den
minsta i katalogen som rymmer innehållet med reserven, om inte underlaget anger en.

Inget värde hittas på. En modulbredd kommer ur en fabrikatpost med källa i normprodukter.json.  En rad som inte går
att knyta till en normprodukt (smältsäkring, trafo, okänd apparat) ger en varning och ritas inte. På bladet står generiska benämningar och mått, aldrig
fabrikat eller artikelnummer (som stallverk.py).

Underlag (data):
  projekt, central, bilaga, datum, status, ritad_av, revision, plan_ritning, logo ..."""
import json
import re
from pathlib import Path

import enlinje
from enlinje import tbredd, _bryt, _firma_huvud

KATALOG_FIL = Path(__file__).with_name("normprodukter.json")
STYR_ENHETER = {"ur": "kopplingsur", "relä": "kontaktor", "rela": "kontaktor", "styrrelä": "styrrelae_nat", "styrrela": "styrrelae_nat"}     # styr_via i grupperna som inte är Plejd-produkter (enlinjeschemats styrrad)
A3 = (1190.55, 841.89)       # pt, liggande
MARG = 28.0
PT_PER_MM_1TILL1 = 72.0 / 25.4
ROD = enlinje.ROD
GRA = enlinje.GRA
LJUS = enlinje.LJUS
BLA = (0.88, 0.93, 1.0)       # arbetsmått, som stallverk.py
SKALOR = (1, 2, 3, 4, 5)
RUBRIK_H = 100.0
RESERV_STANDARD = 20.0
FOTNOT = ("Moduler om 17,5 mm, mått ur tillverkares publicerade produktdatablad. Fabrikat och artikelnummer anges inte; entreprenören väljer fabrikat. "
          "Radavståndet 125 mm är räknat ur kapslingshöjderna för 2 till 5 rader. Blå apparat är arbetsmått utan mått i katalogen. Streckad ram är reserv.")


def las_katalog():
    with open(KATALOG_FIL, encoding="utf-8") as f:
        return json.load(f)


def mm(v):
    """Mått i mm med tusentalsmellanrum och decimalkomma bara när måttet har en decimal: 755,5 och 348."""
    t = f"{float(v):,.1f}"
    return (t[:-2] if t.endswith(".0") else t).replace(",", " ").replace(".", ",")


def amp(text):
    """"""
    m = re.search(r"(\d+(?:[.,]\d+)?)", str(text or ""))
    return float(m.group(1).replace(",", ".")) if m else None


def _tal_text(a):
    return "" if a is None else (str(int(a)) if float(a).is_integer() else str(a).replace(".", ","))


# --------------------------------------------------------------------------- enlinjerad -> normprodukt
def funktion_for(rad):
    """(funktion, varning) för en rad i enlinjeschemat. Funktionen är en nyckel i normprodukter.json eller None med en varning som säger varför
    raden inte kan läggas i centralen. Mappningen är hela regeln: allt som inte står här ritas inte. Huvudjordningsskenan (PUS) sitter på väggen
    utanför centralen och ger (None, None): ingen apparat och ingen varning."""
    typ, kod = rad.get("typ"), str(rad.get("kod") or "").upper()
    pol = str(rad.get("pol") or "").strip()
    namn = rad.get("grupp") or rad.get("jfb") or kod or "?"
    if typ == "grupp":
        if kod == "PSB":
            return None, f"{namn}: personskyddsautomat finns inte i normproduktkatalogen och ritas inte."
        if kod == "DZ":
            return None, f"{namn}: smältsäkring (diazed) är ingen normprodukt och ritas inte."
        if rad.get("trafo"):
            return None, f"{namn}: gruppen har transformator och plintar, som normmotorn inte lägger."
        if pol == "1":
            return "dvarg_1p", None
        if pol == "3":
            return "dvarg_3p", None
        return None, f"{namn}: poltal saknas eller är inte 1 eller 3 («{pol}»); ingen dvärgbrytare vald."
    if typ == "jfb" or (typ == "kedja" and kod == "JFB"):
        if pol == "3":
            return "jfb_4p_typ_a", None
        return None, f"{namn}: jordfelsbrytare med poltal «{pol}» finns inte i katalogen (bara 3-fas, 4-polig)."
    if typ == "kedja":
        if kod == "KWH":
            return "energimatare_3f", None
        if kod == "OSP":
            return "overspanningsskydd_t2_4p", None
        if kod == "PUS":
            return None, None
        return None, f"{namn}: apparaten «{kod}» i matningen finns inte i normprodukterna."
    return None, f"Raden «{typ}» ({namn}) kan inte läggas i en normcentral."


def valj_fabrikat(katalog, funktion, a, onskat=None):
    """Fabrikatposten för funktionen och märkströmmen (a, tal eller None), eller None. En post utan märkströmmar (Plejd, mätare, ur) passar alla."""
    f = katalog["funktioner"][funktion]
    poster = f["fabrikat"]
    if onskat:
        egna = [p for p in poster if str(p.get("fabrikat", "")).lower() == str(onskat).lower()]
        if egna and valj_fabrikat({"funktioner": {funktion: {**f, "fabrikat": egna}}}, funktion, a):
            poster = egna
    for p in poster:
        if not p.get("marstrom_a"):
            return p
    if a is None:
        return None
    if f.get("matchning") == "minst":
        kand = [(min(m_ for m_ in p["marstrom_a"] if m_ >= a), p) for p in poster if any(m_ >= a for m_ in p["marstrom_a"])]
        return min(kand, key=lambda t: t[0])[1] if kand else None
    return next((p for p in poster if a in p["marstrom_a"]), None)


def _post(katalog, funktion, a, beteckning, betjanar="", marstrom_text="", saknas=False, onskat=None):
    """En apparat i centralen: bredd ur fabrikatposten, annars funktionens standardbredd som arbetsmått."""
    f = katalog["funktioner"][funktion]
    p = valj_fabrikat(katalog, funktion, a, onskat)
    return {"id": beteckning, "funktion": funktion, "namn": f["namn"], "marstrom": marstrom_text,
            "moduler": p["moduler"] if p else f["standard_moduler"], "arbetsmatt": p is None, "saknas": saknas,
            "fabrikat": p["id"] if p else None, "fabrikat_namn": p["fabrikat"] if p else None, "betjanar": betjanar, "forts": False}


def _sektioner(data, katalog, varn):
    """Apparaterna i ordning, uppdelade i sektioner som hålls ihop vid radbrytning."""
    onskat = str(data.get("fabrikat") or "").strip() or None
    huv_text = str(data.get("huvud") or "").strip()
    huv_a = amp(huv_text)
    funk = "huvudbrytare_3p" if str(data.get("huvud_poler") or "4").strip() == "3" else "huvudbrytare_4p"
    huvud = _post(katalog, funk, huv_a, "Huvud", "Huvudbrytare", huv_text, saknas=not huv_text, onskat=onskat)
    if not huv_text:
        varn.append("Huvudbrytare: märkström ej angiven; platsen är reserverad med funktionens standardbredd.")
    elif huvud["arbetsmatt"]:
        varn.append(f"Huvudbrytare {huv_text}: ingen fabrikatpost för märkströmmen i katalogen; standardbredden {huvud['moduler']} moduler är arbetsmått.")
    inkommande, sek, styr = [huvud], None, []
    sektioner = [inkommande]
    senaste = "kedja"
    strom = {str(r.get("grupp")): amp(r.get("sakring")) for r in data.get("rader") or [] if r.get("typ") == "grupp"}
    for r in data.get("rader") or []:
        typ = r.get("typ")
        if typ == "styr":
            styrd = [strom.get(str(g.get("grupp"))) for g in r.get("styr_grupper") or []]
            styrd = [x for x in styrd if x is not None]
            for u in r.get("via") or []:
                uid = str(u.get("id") or "").strip()
                funk_s = "plejd_pa_din" if u.get("namn") else STYR_ENHETER.get(uid.lower())
                if funk_s is None:
                    varn.append(f"Styrenhet «{uid}»: finns inte i normprodukterna (varken Plejd-enhet ur Plejds katalog, ur eller relä); ritas inte.")
                    continue
                a_s = max(styrd) if (funk_s == "kontaktor" and styrd) else None
                p = _post(katalog, funk_s, a_s, uid or "Styr", str(r.get("betjanar") or ""), onskat=onskat)
                if funk_s == "plejd_pa_din" and u.get("namn"):
                    p["namn"] = f"{p['namn']}: {u['namn']}"
                if funk_s == "kontaktor" and p["arbetsmatt"]:
                    varn.append(f"Styrenhet «{uid}»: ingen kontaktor i katalogen klarar {_tal_text(a_s)} A; standardbredden {p['moduler']} moduler är arbetsmått.")
                elif p["arbetsmatt"] and funk_s != "plejd_pa_din":
                    varn.append(f"Styrenhet «{uid}»: ingen fabrikatpost med belagd bredd i katalogen; standardbredden {p['moduler']} moduler är arbetsmått.")
                styr.append(p)
            continue
        f, v = funktion_for(r)
        if f is None:
            if v:
                varn.append(v)
            continue
        a = amp(r.get("sakring"))
        if typ == "grupp":
            p = _post(katalog, f, a, str(r.get("grupp") or ""), str(r.get("betjanar") or ""), r.get("sakring") or "", onskat=onskat)
            if a is None:
                varn.append(f"{p['id']}: märkström ej angiven; bredden är funktionens standardbredd (arbetsmått).")
            elif p["arbetsmatt"]:
                varn.append(f"{p['id']}: ingen fabrikatpost för {_tal_text(a)} A i katalogen; standardbredden {p['moduler']} moduler är arbetsmått.")
            if senaste != "sektion":                  # grupper utan jordfelsbrytare framför sig: egen sektion
                sek = [p]
                sektioner.append(sek)
                senaste = "sektion"
            else:
                sek.append(p)
        elif typ == "jfb" or kod_jfb(r):
            p = _post(katalog, f, a, str(r.get("grupp") or r.get("jfb") or "JFB"), str(r.get("betjanar") or ""), r.get("sakring") or "", onskat=onskat)
            if p["arbetsmatt"]:
                varn.append(f"{p['id']}: ingen fabrikatpost för {_tal_text(a)} A i katalogen; standardbredden {p['moduler']} moduler är arbetsmått.")
            sek = [p]
            sektioner.append(sek)
            senaste = "sektion"
        else:                                          # apparat i matningen före grupperna
            p = _post(katalog, f, a, str(r.get("kod") or "?"), str(r.get("betjanar") or ""), r.get("sakring") or "", onskat=onskat)
            inkommande.append(p)
    if styr:
        sektioner.append(styr)
    return [s for s in sektioner if s]


def kod_jfb(rad):
    return rad.get("typ") == "kedja" and str(rad.get("kod") or "").upper() == "JFB"


# --------------------------------------------------------------------------- packning och kapsling
def _packa(sektioner, per_rad):
    """Fyller rader om per_rad moduler vänster till höger. Returnerar listan av rader, var och en en lista av {post, x}; posterna kopieras."""
    rader, fri = [[]], per_rad
    x = 0

    def ny_rad():
        nonlocal fri, x
        rader.append([])
        fri, x = per_rad, 0

    for sek in sektioner:
        tot = sum(p["moduler"] for p in sek)
        if tot <= per_rad:
            if tot > fri:
                ny_rad()
            for p in sek:
                rader[-1].append({"post": dict(p), "x": x})
                x += p["moduler"]
                fri -= p["moduler"]
        else:
            if rader[-1]:
                ny_rad()
            forts = False
            for p in sek:
                if p["moduler"] > fri:
                    ny_rad()
                    forts = True
                q = dict(p)
                q["forts"] = forts
                rader[-1].append({"post": q, "x": x})
                x += p["moduler"]
                fri -= p["moduler"]
    return [r for r in rader if r]


def bygg(data, katalog=None):
    """Lägger centralen. Returnerar {kapsling, rader, anvanda, totalt, lediga, reserv_procent, reserv_krav, ryms, varningar, produktlista, fria}.
    rader är listan av rader med {post, x}; fria är per rad listan av lediga luckor [(x, antal)]."""
    kat = katalog or las_katalog()
    varn = []
    sektioner = _sektioner(data, kat, varn)
    anvanda = sum(p["moduler"] for s in sektioner for p in s)
    krav = float(data.get("reserv_procent", RESERV_STANDARD))
    kap = None
    if data.get("kapsling"):
        kap = next((k for k in kat["kapslingar"] if k["id"] == data["kapsling"]), None)
        if kap is None:
            varn.append(f"Kapslingen «{data['kapsling']}» finns inte i katalogen; den minsta som rymmer väljs.")
    kandidater = [kap] if kap else sorted(kat["kapslingar"], key=lambda k: k["rader"] * k["moduler_per_rad"])
    val, rader, ryms = None, None, False
    for k in kandidater:
        pr = _packa(sektioner, k["moduler_per_rad"])
        tot = k["rader"] * k["moduler_per_rad"]
        if len(pr) <= k["rader"] and (tot - anvanda) / tot * 100.0 >= krav - 1e-9:
            val, rader, ryms = k, pr, True
            break
    if val is None:
        val = kandidater[-1]
        rader = _packa(sektioner, val["moduler_per_rad"])
        tot = val["rader"] * val["moduler_per_rad"]
        varn.append(f"Innehållet ({anvanda} moduler, {len(rader)} rader) ryms inte med {krav:.0f} % reserv i {'den angivna' if kap else 'någon kapsling i katalogen; den största visas'}.")
    tot = val["rader"] * val["moduler_per_rad"]
    lediga = tot - anvanda
    fria = []
    for i in range(val["rader"]):
        rad = rader[i] if i < len(rader) else []
        luckor, x = [], 0
        for e in sorted(rad, key=lambda e: e["x"]):
            if e["x"] > x:
                luckor.append((x, e["x"] - x))
            x = e["x"] + e["post"]["moduler"]
        if x < val["moduler_per_rad"]:
            luckor.append((x, val["moduler_per_rad"] - x))
        fria.append(luckor)
    onskat = str(data.get("fabrikat") or "").strip()
    if onskat:
        andra = sorted({(e["post"]["funktion"], e["post"]["fabrikat_namn"]) for rad in rader for e in rad
                        if not e["post"]["saknas"] and str(e["post"]["fabrikat_namn"] or "").lower() != onskat.lower()}, key=str)
        for funk_, fb in andra:
            varn.append(f"{kat['funktioner'][funk_]['namn']}: {onskat} saknar en passande post i katalogen" + (f"; {fb} används." if fb else "; standardbredd (arbetsmått)."))
    produkter = {}
    for rad in rader:
        for e in rad:
            p = e["post"]
            if p["saknas"]:
                continue
            nyckel = (p["funktion"], p["fabrikat"], p["marstrom"] if p["funktion"].startswith(("dvarg", "jfb", "huvud")) else "")
            produkter[nyckel] = produkter.get(nyckel, 0) + 1
    return {"kapsling": val, "rader": rader, "anvanda": anvanda, "totalt": tot, "lediga": lediga,
            "reserv_procent": lediga / tot * 100.0, "reserv_krav": krav, "ryms": ryms and len(rader) <= val["rader"], "fria": fria,
            "varningar": varn, "rader_antal": len(rader),
            "produktlista": [{"funktion": f, "fabrikat": fb, "marstrom": ms, "antal": n} for (f, fb, ms), n in sorted(produkter.items(), key=lambda t: (t[0][0], t[0][2]))]}


def varningar(data, katalog=None):
    return bygg(data, katalog)["varningar"]


# --------------------------------------------------------------------------- PDF
def _valj_skala(res, kat):
    """Minsta skaltal (störst bild) där raderna ryms i höjd och bredd. Raderna ligger med kapslingsseriens radavstånd."""
    k0 = res["kapsling"]
    rader = k0["rader"]
    for sk in SKALOR:
        k = PT_PER_MM_1TILL1 / sk
        hojd = (max(rader, res["rader_antal"]) * kat["radavstand_mm"]) * k + 60.0
        bredd = k0["moduler_per_rad"] * kat["modul_mm"] * k + 70.0
        if hojd <= A3[1] - 2 * MARG - RUBRIK_H - 70 and bredd <= 560.0:
            return sk
    return None


def rita(data, mal, katalog=None):
    """Skriver apparatplanen (A3 liggande) till mal (Path) och returnerar mal."""
    import pymupdf as fitz
    kat = katalog or las_katalog()
    res = bygg(data, kat)
    kap = res["kapsling"]
    PW, PH = A3
    doc = fitz.open()
    sida = doc.new_page(width=PW, height=PH)

    def tx(x, y, txt, pt=9, font="helv", color=(0, 0, 0)):
        sida.insert_text(fitz.Point(x, y), str(txt).replace("–", "-").replace("—", "-"), fontsize=pt, fontname=font, color=color)

    def tx_mitt(cx, y, txt, pt=9, font="helv", color=(0, 0, 0)):
        tx(cx - tbredd(txt, font, pt) / 2.0, y, txt, pt, font, color)

    def linje(x0_, y0_, x1_, y1_, w=0.6, color=(0, 0, 0), dashes=None):
        sida.draw_line(fitz.Point(x0_, y0_), fitz.Point(x1_, y1_), width=w, color=color, dashes=dashes)

    def cell(x, y, w, h, etikett, varde, pt=9, font="helv"):
        sida.draw_rect(fitz.Rect(x, y, x + w, y + h), width=0.5)
        tx(x + 3, y + 7, etikett, 5.5, "helv", GRA)
        for i, r in enumerate((_bryt(varde, w - 6, pt, font) if varde else [])[:2]):
            tx(x + 3, y + 7 + 9 + i * (pt + 1), r, pt, font)

    x0, x1 = MARG, PW - MARG
    sida.draw_rect(fitz.Rect(x0, MARG, x1, PH - MARG), width=1.0)
    hy = MARG
    sida.draw_rect(fitz.Rect(x0, hy, x0 + 175, hy + RUBRIK_H), width=0.5)
    _firma_huvud(sida, data, x0 + 8, hy + 10, 159, tx, 76.0)
    sida.draw_rect(fitz.Rect(x0 + 175, hy, x0 + 435, hy + RUBRIK_H), width=0.5)
    tx(x0 + 181, hy + 8, "UPPDRAG", 5.5, "helv", GRA)
    for i, r in enumerate(_bryt(data.get("projekt", ""), 248, 11, "hebo")[:3]):
        tx(x0 + 181, hy + 24 + i * 13, r, 11, "hebo")
    tx(x0 + 181, hy + 84, "ELCENTRAL, APPARATPLAN", 11, "hebo")
    celler = [("CENTRAL", data.get("central", "")), ("BILAGA NR", data.get("bilaga", "")),
              ("DATUM", data.get("datum", "")), ("BLAD NR / ANTAL BLAD", "1 / 1"),
              ("STATUS", data.get("status", "")), ("RITNING NR", data.get("plan_ritning", "")),
              ("RITAD AV", data.get("ritad_av", "")), ("REVISION", data.get("revision", ""))]
    gx, cw, ch = x0 + 435, (x1 - (x0 + 435)) / 4.0, RUBRIK_H / 2.0
    for i, (e, v) in enumerate(celler):
        cell(gx + (i % 4) * cw, hy + (i // 4) * ch, cw, ch, e, v, 9, "hebo" if i == 0 else "helv")
    topp = hy + RUBRIK_H
    linje(x0, topp, x1, topp, 0.8)

    extra = list(res["varningar"])
    skala = _valj_skala(res, kat)
    if skala is None:
        extra.append("Apparatplanen ryms inte på bladet i något standardskala (1:1 till 1:5).")
        skala = SKALOR[-1]
    k = PT_PER_MM_1TILL1 / skala
    modul, pitch, ahojd = kat["modul_mm"], kat["radavstand_mm"], kat["apparathojd_mm"]
    per = kap["moduler_per_rad"]
    fx, fy = x0 + 62.0, topp + 62.0
    tx(fx - 40, topp + 24, f"APPARATPLAN  1:{skala}", 10, "hebo")
    tx(fx + 150, topp + 24, f"{kap['namn']}", 8, "helv", GRA)
    for m in range(per):                                            # modulnummer över första raden
        tx_mitt(fx + (m + 0.5) * modul * k, fy - 7, str(m + 1), 5.5, "helv", GRA)
    n_rader = max(kap["rader"], len(res["rader"]))
    for i in range(n_rader):
        ry = fy + i * pitch * k
        tx(fx - 46, ry + ahojd * k / 2.0 + 3, f"RAD {i + 1}", 7, "hebo", GRA)
        sida.draw_rect(fitz.Rect(fx - 4, ry + (ahojd - 35) * k / 2.0, fx + per * modul * k + 4, ry + (ahojd + 35) * k / 2.0), width=0.3, color=LJUS, fill=(0.93, 0.93, 0.93))
        for (lx, ln) in (res["fria"][i] if i < len(res["fria"]) else []):
            r = fitz.Rect(fx + lx * modul * k, ry, fx + (lx + ln) * modul * k, ry + ahojd * k)
            sida.draw_rect(r, width=0.5, color=GRA, dashes="[3 2] 0")
            if ln >= 2:
                tx_mitt((r.x0 + r.x1) / 2.0, ry + ahojd * k / 2.0 + 3, "RESERV", 6, "helv", GRA)
            else:
                tx_mitt((r.x0 + r.x1) / 2.0, ry + ahojd * k / 2.0 + 2, "R", 6, "helv", GRA)
        if i < len(res["rader"]):
            for e in res["rader"][i]:
                p = e["post"]
                r = fitz.Rect(fx + e["x"] * modul * k, ry, fx + (e["x"] + p["moduler"]) * modul * k, ry + ahojd * k)
                rod = p["saknas"]
                sida.draw_rect(r, width=0.8, color=ROD if rod else (0, 0, 0), fill=BLA if p["arbetsmatt"] and not rod else (1, 1, 1),
                               dashes="[3 2] 0" if rod else None)
                cx = (r.x0 + r.x1) / 2.0
                tx_mitt(cx, ry + ahojd * k / 2.0 - 4, p["id"] + ("*" if p["forts"] else ""), 6.5, "hebo", ROD if rod else (0, 0, 0))
                sub = "?" if rod else _kort_marstrom(p)
                tx_mitt(cx, ry + ahojd * k / 2.0 + 5, sub, 5.5, "helv", ROD if rod else (0, 0, 0))
    tx(fx - 40, fy + n_rader * pitch * k + 6, "Moduler i skala i bredd. * = sektionen fortsätter från raden ovanför.", 7, "helv", GRA)

    # --- förteckning till höger
    tabx = max(fx + per * modul * k + 50.0, x0 + 400.0)
    tabw = x1 - 12 - tabx
    ty = topp + 24.0
    tx(tabx, ty, "KAPSLING", 10, "hebo")
    ty += 14
    infall = f", infällnad {mm(kap['infall_hojd'])} x {mm(kap['infall_bredd'])} mm, inbyggnadsdjup {mm(kap['inbyggnadsdjup'])} mm" if kap.get("infall_hojd") else ""
    for rad in (f"{kap['namn']}; {kap['ip']}, {kap['ik']}.",
                f"Utvändigt {mm(kap['hojd'])} x {mm(kap['bredd'])} x {mm(kap['djup'])} mm (H x B x D){infall}.",
                f"Moduler: {res['anvanda']} använda av {res['totalt']}; lediga {res['lediga']} ({res['reserv_procent']:.0f} %). Krav på reserv: {res['reserv_krav']:.0f} %."):
        for rr in _bryt(rad, tabw, 8):
            tx(tabx, ty, rr, 8)
            ty += 10
    ty += 10
    tx(tabx, ty, "APPARATFÖRTECKNING", 10, "hebo")
    ty += 8
    kol = [("Plats", 0, 46), ("Beteckning", 46, 64), ("Benämning", 110, 200), ("Märkström", 310, 54), ("Moduler", 364, 44), ("Betjänar", 408, 160)]
    skala_t = tabw / 568.0
    kol = [(n, a * skala_t, w * skala_t) for n, a, w in kol]
    for n, a, w in kol:
        tx(tabx + a, ty + 8, n, 7, "hebo", GRA)
    linje(tabx, ty + 12, tabx + tabw, ty + 12, 0.6)
    ty += 12
    for i, rad in enumerate(res["rader"]):
        for e in rad:
            p = e["post"]
            ty += 11
            if ty > PH - MARG - 90:
                break
            rod = p["saknas"]
            vals = [f"{i + 1}:{e['x'] + 1}" + (f"-{e['x'] + p['moduler']}" if p["moduler"] > 1 else ""), p["id"], p["namn"], ("ej angiven" if rod else p["marstrom"]),
                    f"{p['moduler']}" + (" (arb.)" if p["arbetsmatt"] else ""), p["betjanar"]]
            for (n, a, w), v in zip(kol, vals):
                tx(tabx + a, ty, _kapa(v, w, 7), 7, "helv", ROD if (rod and n in ("Märkström",)) else (0, 0, 0))
    ty += 18
    if extra:
        tx(tabx, ty, "ANMÄRKNINGAR", 10, "hebo")
        ty += 12
        for v in extra:
            for rr in _bryt("- " + v, tabw, 7.5):
                if ty > PH - MARG - 40:
                    break
                tx(tabx, ty, rr, 7.5, "helv", ROD)
                ty += 9.5
    for i, rr in enumerate(_bryt(data.get("fotnot") or FOTNOT, x1 - x0 - 24, 7)):
        tx(x0 + 12, PH - MARG - 22 + i * 9, rr, 7, "helv", GRA)
    mal = Path(mal)
    mal.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(mal))
    rita.senaste_varningar = extra
    return mal


def _kapa(txt, bredd, pt):
    """"""
    t = str(txt)
    if tbredd(t, "helv", pt) <= bredd:
        return t
    while t and tbredd(t + "...", "helv", pt) > bredd:
        t = t[:-1]
    return t + "..."


def _kort_marstrom(p):
    """"""
    a = amp(p["marstrom"])
    if a is None:
        return "kWh" if p["funktion"] == "energimatare_3f" else ""
    return ("C" if p["funktion"].startswith("dvarg") else "") + _tal_text(a) + ("" if p["funktion"].startswith("dvarg") else "A")


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 3:
        sys.exit("python normmotor.py underlag.json ut.pdf")
    d = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    print(rita(d, sys.argv[2]))
    for v in rita.senaste_varningar:
        print("  -", v)
