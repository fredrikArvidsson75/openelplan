# -*- coding: utf-8 -*-
"""kabelmotor.py - kabelberäkning (uppskattning): skydd, area, spänningsfall och kortslutningstålighet per kabel.

Bygger på tabellerna i kabeltabeller.py (SS 436 40 00 utg 3 bilaga 52B och SEK Handbok 421). Varje resultatrad
bär sin källa. 

Detta är en UPPSKATTNING för förslag och anbudsgranskning, inte projektering. Skarp dimensionering och
slutkontroll görs i Febdok eller EL-VIS Kabel. Publika kalkylatorer (Nexans EasyCalc m.fl.) används aldrig som källa.

Metod (SEK 421 kap 5, 6, 9, 15):
  1. Lastström Ib. Skydd In = minsta standardvärde >= Ib (dvärgbrytare, tabell 5.1, eller gG-säkring, tabell 5.2).
  2. Lägsta belastningsförmåga Iz,min ur tabell 5.1/5.2.
  3. Erforderlig belastningsförmåga per kabel: Iz,erf = Iz,min / (k_temp * k_grupp * n)   (formel 15.1, n lika
     parallella kablar per fas; n = 1 ger formel 6.2).
  4. Minsta area där tabellens belastningsförmåga >= Iz,erf och spänningsfallet är inom gränsen och, om Ik och t
     anges, k2*S2 >= Ik2*t.
  Felbortkoppling (kretsimpedans) kontrolleras inte här: det kräver Ik/Zs vid matningspunkten.

Anrop:
  from kabelmotor import dimensionera, alternativ
  r = dimensionera(strom=50, langd=60, forlaggning="D1", isolering="PVC")"""
import math
import re

try:
    from kabeltabeller import (T52B, T52B_KOL, T52B_E, B9, B9_KOL, R_CU, R_AL, X_MOHM_PER_M, X_FRAN_AREA, K_FAKTOR,
                               MCB_STD, SAKRING_MIN_IZ, K_TEMP_LUFT, K_TEMP_MARK, K_GRUPP_LUFT, K_GRUPP_MARK_D2,
                               K_GRUPP_MARK_D2_AVSTAND, K_GRUPP_MARK_D1, K_GRUPP_MARK_D1_AVSTAND)
except ImportError:                    # används som paket
    from .kabeltabeller import (T52B, T52B_KOL, T52B_E, B9, B9_KOL, R_CU, R_AL, X_MOHM_PER_M, X_FRAN_AREA, K_FAKTOR,
                                MCB_STD, SAKRING_MIN_IZ, K_TEMP_LUFT, K_TEMP_MARK, K_GRUPP_LUFT, K_GRUPP_MARK_D2,
                                K_GRUPP_MARK_D2_AVSTAND, K_GRUPP_MARK_D1, K_GRUPP_MARK_D1_AVSTAND)

UTG = "SS 436 40 00 utg 3"
SEK = "SEK Handbok 421"

# nyckel -> (visningsnamn, miljö, förläggningssätt i 52B, fall i tabell 52B.17 (luft))
FORLAGGNING = {
    "A1": ("Isolerade ledare i rör i värmeisolerad vägg (A1)", "luft", "A1", 1),
    "A2": ("Flerledarkabel i rör i värmeisolerad vägg (A2)", "luft", "A2", 1),
    "B1": ("Isolerade ledare i rör på vägg (B1)", "luft", "B1", 1),
    "B2": ("Flerledarkabel i rör på vägg (B2)", "luft", "B2", 1),
    "C-vagg": ("Kabel klamrad på vägg, golv eller operforerad ränna (C)", "luft", "C", 2),
    "C-tak": ("Kabel fäst direkt under trätak (C)", "luft", "C", 3),
    "E-ranna": ("Kabel på perforerad ränna (E)", "luft", "E", 4),
    "E-stege": ("Kabel på stege eller klamrad fritt i luft (E)", "luft", "E", 5),
    "D1": ("Kabel i rör i mark (D1)", "mark", "D1", None),
    "D2": ("Kabel direkt i mark (D2)", "mark", "D2", None),
}
MAX_PARALLELLA = 4          # övre gräns för förslag; SEK 421 s. 78: gemensam smältsäkring för fler än tre är svårt


def sv(x, fmt="g"):
    """Tal med svensk decimalkomma."""
    return format(x, fmt).replace(".", ",")


def _slar_hogre(tab, n):
    """Värde för n; saknas n i tabellen används närmast högre listade antal (lägre faktor = säkra sidan)."""
    if n in tab:
        return tab[n]
    hogre = [k for k in sorted(tab) if k > n]
    return tab[hogre[0]] if hogre else None


def k_temp(miljo, isolering, grader):
    """(faktor, källa). Närmast högre temperatur i tabellen om värdet inte finns (säkra sidan). None = saknar källa."""
    tab, ref, tnr, s = (K_TEMP_LUFT, 30, "52B.14", 241) if miljo == "luft" else (K_TEMP_MARK, 20, "52B.15", 242)
    kol = 0 if isolering == "PVC" else 1
    kalla = f"{UTG}, tabell {tnr}, s. {s} (referens {ref} °C)"
    if grader in tab:
        v = tab[grader][kol]
    else:
        hogre = [t for t in sorted(tab) if t > grader]
        if not hogre:
            return None, kalla + " - temperaturen ligger över tabellen, saknar källa"
        v = tab[hogre[0]][kol]
        kalla += f"; {grader:g} °C finns inte, närmast högre rad ({hogre[0]} °C) används"
    if v is None:
        return None, kalla + f" - {isolering} har inget värde vid {grader:g} °C, saknar källa"
    return v, kalla


def k_grupp(forl, n, avstand):
    """(faktor, källa). n = antal kablar (luft) respektive kretsar (mark) i gruppen, den egna kabeln medräknad."""
    namn, miljo, metod, fall = FORLAGGNING[forl]
    if miljo == "luft":
        text, tab = K_GRUPP_LUFT[fall]
        kalla = f"{UTG}, tabell 52B.17 fall {fall} ({text}), s. 243"
        v = _slar_hogre(tab, n)
        if v is None and fall in (2, 3, 4, 5):
            v = tab[max(tab)]
            kalla += f"; över {max(tab)} kablar krävs ingen ytterligare reduktion, faktorn för {max(tab)} gäller"
        elif v is None:
            return None, kalla + f" - {n} kablar ligger över tabellen, saknar källa"
        elif n not in tab:
            kalla += f"; {n} kablar finns inte, närmast högre antal används"
        return v, kalla
    if n <= 1:
        return 1.0, "en kabel, ingen anhopning"
    if metod == "D2":
        tab, tnr, s, nam = K_GRUPP_MARK_D2, "52B.18", 244, K_GRUPP_MARK_D2_AVSTAND
    else:
        tab, tnr, s, nam = K_GRUPP_MARK_D1, "52B.19 A", 245, K_GRUPP_MARK_D1_AVSTAND
    if avstand not in nam:
        avstand = nam[0]
    v = _slar_hogre(tab, n)
    kalla = f"{UTG}, tabell {tnr}, s. {s}, avstånd {avstand}"
    if v is None:
        return None, kalla + f" - {n} kretsar ligger över tabellen, saknar källa"
    return v[nam.index(avstand)], kalla + "; tabellen är räknad för 2,5 K·m/W, så vid lägre resistivitet ligger man på säkra sidan"


def iz_tabell(forl, material, isolering, belastade, area, markres=1.0):
    """(Iz i A enligt tabell, källa) eller (None, orsak)."""
    namn, miljo, metod, fall = FORLAGGNING[forl]
    if metod == "E":
        tab = T52B_E.get((material, isolering), {})
        tnr = {("Cu", "PVC"): ("52B.10", 237), ("Al", "PVC"): ("52B.11", 238),
               ("Cu", "PEX"): ("52B.12", 239), ("Al", "PEX"): ("52B.13", 240)}[(material, isolering)]
        rad = tab.get(area)
        v = None if rad is None else rad[0 if belastade == 2 else 1]
        return v, f"{UTG}, tabell {tnr[0]}, s. {tnr[1]}, förläggningssätt E, {belastade} belastade ledare"
    if metod in ("D1", "D2") and markres == 1.0:
        rad = B9.get(area)
        kol = B9_KOL.index(f"{metod}{material}{70 if isolering == 'PVC' else 90}")
        v = None if rad is None else rad[kol]
        kalla = f"{SEK}, tabell B.9, s. 114, {metod}, termisk resistivitet 1,0 K·m/W"
        if v is None and rad is not None:
            kalla += " - cellen saknas i källan (tryckfel i B.9), saknar källa"
        return v, kalla
    tnr = {("PVC", 2): ("52B.2", 229), ("PEX", 2): ("52B.3", 230), ("PVC", 3): ("52B.4", 231), ("PEX", 3): ("52B.5", 232)}[(isolering, belastade)]
    rad = T52B[tnr[0]][material].get(area)
    v = None if rad is None else rad[T52B_KOL.index(metod)]
    kalla = f"{UTG}, tabell {tnr[0]}, s. {tnr[1]}, förläggningssätt {metod}, {belastade} belastade ledare"
    if metod in ("D1", "D2"):
        kalla += ", termisk resistivitet 2,5 K·m/W"
    return v, kalla


def resistans_mohm_per_m(material, isolering, area):
    tab = R_CU if material == "Cu" else R_AL
    rad = tab.get(area)
    return None if rad is None else rad[0 if isolering == "PVC" else 1]


def spanningsfall(material, isolering, area, strom, langd, fas, spanning, cosfi, n):
    """(procent, volt). R vid högsta drifttemperatur (70 °C PVC, 90 °C PEX), reaktans från 25 mm2; n parallella per fas."""
    r = resistans_mohm_per_m(material, isolering, area)
    if r is None:
        return None, None
    r = r / 1000.0 / n
    x = (X_MOHM_PER_M / 1000.0 / n) if area >= X_FRAN_AREA else 0.0
    sinfi = math.sqrt(max(0.0, 1.0 - cosfi * cosfi))
    faktor = math.sqrt(3) if fas == 3 else 2.0
    du = faktor * strom * langd * (r * cosfi + x * sinfi)
    return 100.0 * du / spanning, du


def valj_skydd(ib, typ):
    """Minsta standardvärde >= Ib. (In, Iz,min, källa) eller (None, None, orsak)."""
    if typ == "mcb":
        for i in MCB_STD:
            if i >= ib:
                return i, float(i), f"{SEK}, tabell 5.1, s. 17 (dvärgbrytare: Iz >= In)"
        return None, None, f"Ib {ib:.0f} A över dvärgbrytare i tabell 5.1 (till {MCB_STD[-1]} A), saknar källa"
    for i in sorted(SAKRING_MIN_IZ):
        if i >= ib:
            return i, float(SAKRING_MIN_IZ[i]), f"{SEK}, tabell 5.2, s. 18 (smältsäkring gG)"
    return None, None, "Ib över smältsäkringarna i tabell 5.2, saknar källa"


def skydd_iz_min(i_n, typ):
    if typ == "mcb":
        return (float(i_n), f"{SEK}, tabell 5.1, s. 17") if i_n in MCB_STD else (None, f"{i_n} A finns inte i tabell 5.1, saknar källa")
    v = SAKRING_MIN_IZ.get(i_n)
    return (float(v), f"{SEK}, tabell 5.2, s. 18") if v else (None, f"{i_n} A finns inte i tabell 5.2, saknar källa")


def dimensionera(strom=None, effekt_kw=None, langd=0.0, forlaggning="E-stege", isolering="PVC", material="Cu",
                 fas=3, spanning=None, cosfi=1.0, skydd="mcb", skydd_in=None, omgivning_c=None, grupp_antal=None,
                 avstand="kontakt", n_parallella=1, spfall_max_pct=3.0, ik_a=None, t_s=None, markres=1.0,
                 area=None, min_area=None, max_area=300):
    """Beräkna minsta area (eller kontrollera en given `area`). Returnerar en dict, aldrig undantag för indata."""
    fl = []
    if forlaggning not in FORLAGGNING:
        return {"ok": False, "fel": f"okänd förläggning {forlaggning!r}"}
    namn, miljo, metod, fall = FORLAGGNING[forlaggning]
    if isolering not in ("PVC", "PEX") or material not in ("Cu", "Al") or fas not in (1, 3):
        return {"ok": False, "fel": "isolering PVC/PEX, material Cu/Al och fas 1/3 stöds"}
    if skydd not in ("mcb", "sakring"):
        return {"ok": False, "fel": "skydd mcb eller sakring"}
    if spanning is None:
        spanning = 400.0 if fas == 3 else 230.0
    belastade = 3 if fas == 3 else 2
    n = max(1, int(n_parallella))
    rader = []

    # 1. last
    if strom is None and effekt_kw is None:
        return {"ok": False, "fel": "ange strom (A) eller effekt_kw"}
    if strom is None:
        strom = effekt_kw * 1000.0 / ((math.sqrt(3) if fas == 3 else 1.0) * spanning * cosfi)
        rader.append({"namn": "Lastström", "varde": f"{strom:.1f} A", "kalla": f"{sv(effekt_kw)} kW, {sv(spanning)} V, cos φ {sv(cosfi)}: Ib = P/(√3·U·cos φ)" if fas == 3 else f"{sv(effekt_kw)} kW, {sv(spanning)} V, cos φ {sv(cosfi)}: Ib = P/(U·cos φ)"})
    else:
        rader.append({"namn": "Lastström", "varde": f"{strom:.1f} A", "kalla": "angiven"})
    ib = float(strom)

    # 2. skydd
    if skydd_in:
        i_n = int(skydd_in)
        iz_min, ks = skydd_iz_min(i_n, skydd)
        if iz_min is None:
            return {"ok": False, "fel": ks}
    else:
        i_n, iz_min, ks = valj_skydd(ib, skydd)
        if i_n is None:
            return {"ok": False, "fel": ks}
    rader.append({"namn": "Skydd", "varde": f"{'Dvärgbrytare' if skydd == 'mcb' else 'Smältsäkring gG'} {i_n} A", "kalla": "minsta standardvärde >= Ib" if not skydd_in else "angivet"})
    rader.append({"namn": "Lägsta belastningsförmåga Iz,min", "varde": f"{iz_min:g} A", "kalla": ks})
    if i_n < ib:
        fl.append(f"Skyddets märkström {i_n} A är lägre än lastströmmen {ib:.1f} A")

    # 3. korrektionsfaktorer
    ref_t = 30 if miljo == "luft" else 20
    grader = ref_t if omgivning_c is None else omgivning_c
    kt, ktk = k_temp(miljo, isolering, grader)
    # grupp_antal = antal kablar/kretsar i gruppen med den egna kretsen inräknad som EN; de n parallella kablarna
    # är alla egna kablar i anhopningsgruppen (SEK 421 kap 15), alltså grupp_antal + n - 1
    gantal = n if grupp_antal is None else max(int(grupp_antal), 1) + n - 1
    kg, kgk = k_grupp(forlaggning, gantal, avstand)
    saknar = []
    if kt is None:
        saknar.append("omgivningstemperatur: " + ktk)
    if kg is None:
        saknar.append("anhopning: " + kgk)
    rader.append({"namn": f"k temperatur ({grader:g} °C)", "varde": "saknar källa" if kt is None else f"{kt:g}", "kalla": ktk})
    rader.append({"namn": f"k anhopning ({gantal} {'kablar' if miljo == 'luft' else 'kretsar'})", "varde": "saknar källa" if kg is None else f"{kg:g}", "kalla": kgk})
    if saknar:
        return {"ok": False, "fel": "saknar källa för korrektionsfaktor", "saknar_kalla": saknar, "rader": rader, "flaggor": fl}
    ktot = kt * kg
    if miljo == "mark" and markres == 1.0 and gantal > 1:
        fl.append("Anhopningsfaktorn i tabell 52B.18/52B.19 är framtagen för 2,5 K·m/W; mot belastningsförmågan vid 1,0 K·m/W (B.9) är det en konservativ approximation")
    if metod == "E" and gantal > 1:
        fl.append("Anhopningsfaktorn förutsätter likadana och lika belastade kablar i ett lager (tabell 52B.17). Ligger de glesare än två diametrar räknas ingen reduktion")
    if miljo == "mark" and markres == 1.0 and belastade == 2:
        fl.append("Tabell B.9 skiljer inte på två och tre belastade ledare; värdet för flerledarkabel används (säkra sidan för två belastade)")
    iz_erf = iz_min / (ktot * n)
    rader.append({"namn": "Erforderlig belastningsförmåga per kabel Iz,erf",
                  "varde": f"{sv(iz_erf, '.1f')} A",
                  "kalla": f"{sv(iz_min)} / ({sv(kt)} · {sv(kg)}{' · ' + str(n) if n > 1 else ''}), {SEK}, " + ("formel 15.1, s. 79" if n > 1 else "formel 6.2")})

    # 4. kandidater
    tabarea = sorted(set(B9) if (miljo == "mark" and markres == 1.0) else
                     (set(T52B_E[(material, isolering)]) if metod == "E" else set(T52B["52B.4"][material])))
    kandidater = [a for a in tabarea if (min_area is None or a >= min_area) and a <= max_area]
    if area is not None:
        kandidater = [float(area)] if float(area) in tabarea else []
        if not kandidater:
            return {"ok": False, "fel": f"area {area} mm² finns inte i tabellerna för {namn}, {material}, {isolering}", "rader": rader}

    k_kort = K_FAKTOR[(material, isolering)]
    kort_given = ik_a is not None and t_s is not None
    if kort_given and t_s > 5:
        fl.append("Frånkopplingstid över 5 s: adiabatisk uppvärmning gäller högst 5 s (SEK 421 tabell 7.3, s. 29), kontrollen är inte giltig")

    def prova(a):
        iz_tab, kz = iz_tabell(forlaggning, material, isolering, belastade, a, markres)
        sp, du = spanningsfall(material, isolering, a, ib, langd, fas, spanning, cosfi, n)
        iz_tot = None if iz_tab is None else iz_tab * ktot * n
        s_ok = iz_tab is not None and iz_tab >= iz_erf - 1e-9
        v_ok = sp is not None and sp <= spfall_max_pct + 1e-9
        k_ok = None
        if kort_given:
            k_ok = (k_kort * a) ** 2 >= (ik_a ** 2) * t_s
        return {"area": a, "iz_tab": iz_tab, "iz_kalla": kz, "iz": iz_tot, "spfall_pct": sp, "spfall_v": du,
                "strom_ok": s_ok, "spfall_ok": v_ok, "kort_ok": k_ok}

    prov = [prova(a) for a in kandidater]
    prov = [p for p in prov if p["iz_tab"] is not None or area is not None]
    if not prov:
        return {"ok": False, "fel": "ingen area med belastningsförmåga i tabellen för vald förläggning", "rader": rader, "flaggor": fl}
    ok_alla = [p for p in prov if p["strom_ok"] and p["spfall_ok"] and p["kort_ok"] in (None, True)]
    ar_strom = next((p["area"] for p in prov if p["strom_ok"]), None)
    ar_sp = next((p["area"] for p in prov if p["spfall_ok"]), None)
    ar_kort = next((p["area"] for p in prov if p["kort_ok"]), None) if kort_given else None
    vald = (prov[0] if area is not None else (ok_alla[0] if ok_alla else None))
    res = {"ok": vald is not None and vald["strom_ok"] and vald["spfall_ok"] and vald["kort_ok"] in (None, True),
           "forlaggning": forlaggning, "forlaggning_namn": namn, "material": material, "isolering": isolering,
           "fas": fas, "belastade": belastade, "spanning": spanning, "ib": ib, "i_n": i_n, "skydd": skydd,
           "iz_min": iz_min, "k_temp": kt, "k_grupp": kg, "k_tot": ktot, "n_parallella": n, "iz_erf": iz_erf,
           "langd": langd, "spfall_max_pct": spfall_max_pct, "rader": rader, "flaggor": fl,
           "area_per_krav": {"stromtalighet": ar_strom, "spanningsfall": ar_sp, "kortslutning": ar_kort},
           "andra_areor": prov[:]}
    if vald is None:
        res["fel"] = f"ingen area upp till {max_area} mm² klarar alla krav" + (" med en kabel; prova parallella kablar" if n == 1 else "")
        return res
    res.update({"area": vald["area"], "iz_tab": vald["iz_tab"], "iz": vald["iz"], "spfall_pct": vald["spfall_pct"],
                "spfall_v": vald["spfall_v"]})
    krav = [("strömtålighet", ar_strom), ("spänningsfall", ar_sp)] + ([("kortslutning", ar_kort)] if kort_given else [])
    styr = None                       # kravet som kräver störst area; vid lika area det första
    for t, a in krav:
        if a is not None and (styr is None or a > styr[1]):
            styr = (t, a)
    res["styrande"] = styr[0] if (area is None and styr) else None
    rader.append({"namn": "Vald area", "varde": f"{'' if n == 1 else str(n) + ' × '}{vald['area']:g} mm² {material}, {isolering}",
                  "kalla": ("styrs av " + res["styrande"]) if res["styrande"] else "angiven area kontrollerad"})
    rader.append({"namn": "Belastningsförmåga i tabell", "varde": f"{vald['iz_tab']:g} A per kabel", "kalla": vald["iz_kalla"]})
    rader.append({"namn": "Belastningsförmåga Iz (efter korrektion)",
                  "varde": f"{vald['iz']:.0f} A" + (f" ({n} kablar)" if n > 1 else ""),
                  "kalla": f"{sv(vald['iz_tab'])} · {sv(kt)} · {sv(kg)}" + (f" · {n}" if n > 1 else "")})
    rader.append({"namn": "Villkor Ib ≤ In ≤ Iz", "varde": f"{ib:.1f} ≤ {i_n} ≤ {vald['iz']:.0f} A: " + ("uppfyllt" if ib <= i_n <= vald["iz"] + 1e-9 and vald["strom_ok"] else "EJ uppfyllt")
                           + ("" if vald["strom_ok"] else f" (skyddet kräver Iz minst {sv(iz_min)} A)"),
                  "kalla": f"{SEK} kap 5"})
    rader.append({"namn": "Spänningsfall", "varde": f"{vald['spfall_pct']:.2f} % ({vald['spfall_v']:.1f} V) över {langd:g} m, gräns {spfall_max_pct:g} %",
                  "kalla": f"{SEK}, tabell 10.8/10.9, s. 63-64: R vid {'70' if isolering == 'PVC' else '90'} °C" + (f", X {sv(X_MOHM_PER_M)} mΩ/m" if vald["area"] >= X_FRAN_AREA else ", reaktans försummad under 25 mm²")})
    if kort_given:
        kors = (k_kort * vald["area"]) ** 2
        rader.append({"namn": "Kortslutningstålighet", "varde": f"k²S² = {kors / 1e6:.2f} MA²s mot I²t = {ik_a ** 2 * t_s / 1e6:.2f} MA²s: " + ("uppfyllt" if vald["kort_ok"] else "EJ uppfyllt"),
                      "kalla": f"{SEK}, tabell 7.2, s. 27: k = {k_kort}; tabell 7.3, s. 29"})
        res["kort"] = {"status": "ok" if vald["kort_ok"] else "uppfyller_ej", "k2s2": kors, "i2t": ik_a ** 2 * t_s, "k": k_kort}
        if n > 1:
            fl.append("Kortslutning: varje enskild ledare ska klara hela I²t som skyddet släpper igenom (SEK 421 kap 15.5), ingen delning antas")
    else:
        rader.append({"namn": "Kortslutningstålighet", "varde": "ej kontrollerad - Ik och frånkopplingstid saknas", "kalla": "anges Ik (A) och t (s) kontrolleras k²S²"})
        res["kort"] = {"status": "ej_kontrollerad"}
    rader.append({"namn": "Felbortkoppling", "varde": "ej kontrollerad - kräver kretsimpedans/Ik vid matningspunkten", "kalla": "kontrolleras i Febdok eller EL-VIS Kabel"})
    if n > 1:
        fl.append("Strömfördelningen mellan parallella kablar förutsätts lika: samma area, material, längd, förläggning och anslutning (SEK 421 kap 15.1). Enledarkablar med stor area kräver särskild placering (bilaga 52H)")
        if skydd == "sakring" and n > 3:
            fl.append("Gemensam smältsäkring för fler än tre parallella ledare är svårt att få att fungera (SEK 421 s. 78)")
    if area is None and ar_strom is not None and vald["area"] > ar_strom:
        fl.append(f"Strömtåligheten räcker redan med {ar_strom:g} mm²; {vald['area']:g} mm² valdes på grund av {res['styrande']}")
    for x in res["rader"]:
        x["varde"] = re.sub(r"(?<![\w.])(\d+)\.(\d+)(?![\w.])", lambda m: m.group(1) + "," + m.group(2), x["varde"])
    return res


def alternativ(**indata):
    """Förslag för 1..MAX_PARALLELLA parallella kablar per fas. Returnerar listan av lyckade beräkningar,
    den med minst antal kablar först. Anropa utan `n_parallella` och `area`."""
    indata.pop("n_parallella", None)
    indata.pop("area", None)
    ut = []
    for n in range(1, MAX_PARALLELLA + 1):
        r = dimensionera(n_parallella=n, **indata)
        if r.get("ok"):
            ut.append(r)
    return ut


def main():
    import argparse
    import sys
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Kabelberäkning (uppskattning), källa per rad.")
    ap.add_argument("--strom", type=float)
    ap.add_argument("--effekt", type=float, help="kW")
    ap.add_argument("--langd", type=float, default=0.0)
    ap.add_argument("--forlaggning", choices=sorted(FORLAGGNING), default="E-stege")
    ap.add_argument("--isolering", choices=["PVC", "PEX"], default="PVC")
    ap.add_argument("--material", choices=["Cu", "Al"], default="Cu")
    ap.add_argument("--fas", type=int, choices=[1, 3], default=3)
    ap.add_argument("--cosfi", type=float, default=1.0)
    ap.add_argument("--skydd", choices=["mcb", "sakring"], default="mcb")
    ap.add_argument("--in", dest="skydd_in", type=int)
    ap.add_argument("--temp", type=float, help="omgivningstemperatur °C")
    ap.add_argument("--grupp", type=int, help="antal kablar/kretsar i gruppen")
    ap.add_argument("--parallella", type=int, default=1)
    ap.add_argument("--spfall", type=float, default=3.0)
    ap.add_argument("--ik", type=float, help="kortslutningsström A")
    ap.add_argument("--t", type=float, help="frånkopplingstid s")
    ap.add_argument("--area", type=float)
    a = ap.parse_args()
    r = dimensionera(strom=a.strom, effekt_kw=a.effekt, langd=a.langd, forlaggning=a.forlaggning, isolering=a.isolering,
                     material=a.material, fas=a.fas, cosfi=a.cosfi, skydd=a.skydd, skydd_in=a.skydd_in, omgivning_c=a.temp,
                     grupp_antal=a.grupp, n_parallella=a.parallella, spfall_max_pct=a.spfall, ik_a=a.ik, t_s=a.t, area=a.area)
    print("KABELBERÄKNING (uppskattning)")
    for x in r.get("rader", []):
        print(f"  {x['namn']}: {x['varde']}   [{x['kalla']}]")
    for f in r.get("flaggor", []):
        print("  ⚠ " + f)
    if r.get("fel"):
        print("  FEL: " + r["fel"])
    print("Slutkontroll i Febdok eller EL-VIS Kabel.")

_dimensionera = dimensionera


def dimensionera(*a, **k):
    import kabeltabeller
    if kabeltabeller.TOMMA:
        raise ValueError("Kabeltabellerna är tomma. Fyll i kabeltabeller_egna.py, se kabeltabeller.py.")
    return _dimensionera(*a, **k)


if __name__ == "__main__":
    main()
