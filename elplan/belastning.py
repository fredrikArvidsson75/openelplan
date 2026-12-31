# -*- coding: utf-8 -*-
"""Belastningsuppskattning (effektsammanställning) ur Elplans placering.

 Beloppen är
en UPPSKATTNING för tidiga skeden (mallens egen varning), inte en kvalitetssäkrad beräkning, och räknar last, aldrig produktion.

Vad modulen gör för ett uppdrag som har `effektsammanstallning` i projektfilen (elplan_projekt.json; utan det rör den ingenting):
  1. Läser förbrukarna ur placeringen.     Räknar lägenhetens flik (typlägenheten, central med 3-fas mätare): sammanlagring per rad enligt tabellen, ingen övergripande sammanlagring
     och ingen reserv. Minsta säkring = ROUNDUP(O32), mallens M36.
  4. Räknar byggnaden på två sätt som står bredvid varandra och inte är varandras facit:
       A. summan av lägenheternas flikar, lägenheterna som saknas i placeringen räknade som kopior av typlägenheten, utan sammanlagring mellan
          lägenheterna förutom tvätt och tork (mallens formel efter antal maskiner);
       B. SS 437 01 02 avsnitt 8.2 för antal lägenheter, plus kombimaskinerna (8.2 inkluderar inte tvättmaskiner) och golvvärmen som
          installerad effekt (8.4).
  5. Listar det som är öppet: allmänna ytor utan lastuppgift, om 8.2 gäller en hotell- eller företagslägenhet, om golvvärmen för in
     byggnaden under 8.4, och reserven (som inte väljs här).

Sammanlagring läggs på ett ställe: i raden (tabellens faktor). Flikens övergripande faktor är 1 och reserven är 0; Sammanställningens reserv
(F25) anges med `reserv` i projektfilen och används först när beställaren har bestämt den.

    python elplan.py --projekt <elplan_projekt.json> --effekt      skriver rapporten"""
import math
import re
from math import ceil, sqrt

# ------------------------------------------------------------------ mallens metod (oförändrad ur MALL_BELASTNINGSUPPSKATTNING_El.md)


def rad(E, F, G=0, J=0, H=1, M=1):
    """En rad. F: 0 = 230 V, 1 = 400 V. Antingen G (kW per st) eller J (A per st).
    Returnerar (N kW, O A) efter sammanlagring M. 230 V-last räknas om till trefasekvivalent (mallens kolumn O)."""
    I = (G / (230 * H) if F == 0 else G / (sqrt(3) * 400 * H)) * 1000
    K = (J * 230 * H if F == 0 else 400 * J * sqrt(3)) / 1000
    N = E * (G + K) * M
    O = N / (H * 400 * sqrt(3)) * 1000 if F == 0 else (I + J) * M * E
    return N, O


def flik(rader, M33=1.0, M34=0.3):
    """rader: tupler (E, F, G, J, H, M). M33 övergripande sammanlagring, M34 reserv."""
    N32 = sum(rad(*r)[0] for r in rader)
    O32 = sum(rad(*r)[1] for r in rader)
    N33, O33 = N32 * M33, O32 * M33
    N34, O34 = N33 * M34, O33 * M34
    return dict(N32=N32, O32=O32, N34=N34, O34=O34, N35=N33 + N34, O35=O33 + O34,
                kabel_A=ceil(round(O33 + O34, 9)), sakring_A=ceil(round(O32, 9)))


def sammanstallning(fliker, I23=1.0, F25=0.3):
    K23 = sum(f['N32'] for f in fliker) * I23
    L23 = sum(f['O32'] for f in fliker) * I23
    N23 = L23 + sum(f['O34'] for f in fliker)
    F26 = F25 * L23
    return dict(K23=K23, L23=L23, M23=K23 + sum(f['N34'] for f in fliker),
                N23=N23, F26=F26, F27=F26 + N23)


# ------------------------------------------------------------------ tabellerna (mallens Data och SS 437 01 02)

def ss437_bostader_kw(n):
    """SS 437 01 02 avsnitt 8.2, bostäder utan elvärme: total effekt i kW för n lägenheter. Inkluderar fastighetens allmänna behov men inte
    kollektiva tvättrum, tvättmaskiner och torktumlare i lägenheterna, uttag för motor- och kupévärmare eller laddning av elfordon.
    Excelmallen byter formel redan vid n = 10 (27,5 kW) i stället för vid n > 10 (7 + 2·10 = 27 kW); det här är standardens."""
    n = int(n)
    if n <= 0:
        return 0.0
    if n == 1:
        return 5.0
    if n == 2:
        return 10.0
    if n <= 10:
        return 7.0 + 2.0 * n
    return 12.5 + 1.5 * n


def ss437_summa(lagenheter):
    """(kW, A) för en grupp lägenheter: 8.2 för antalet, plus kombimaskiner och tvättmaskiner sammanlagrade efter antal och golvvärmen som
    installerad effekt. `lagenheter` är poster ur berakna()["lagenheter"]. Gäller en matning till flera lägenheter (byggnad, slinga)."""
    rader = [d for x in lagenheter for d in x["rader"]]
    kw = ss437_bostader_kw(len(lagenheter)) + sum(d["antal"] * d["kw"] for d in rader if d["namn"].startswith("Golvvärme"))
    for slag, sf in (("kombi", kombi_sf), ("tvatt", tvatt_sf)):
        n = sum(d["antal"] for d in rader if d["slag"] == slag)
        if n:
            kw += sum(d["antal"] * d["kw"] for d in rader if d["slag"] == slag) * sf(n)
    return kw, kw * 1000 / (400 * sqrt(3))


def velander_kw(n, W, k1=0.000206, k2=0.043883):
    """Velanders metod: P = k1·n·W + k2·√(W·n) [kW]; n lägenheter, W årsförbrukning per lägenhet i kWh. Konstanterna finns bara i mallens
    Data S–AB (primärkälla saknas i trädet). Används inte av rapporten; ligger här så att mallens kontrollvärde (n 15, W 3 500 = 20,87 kW) kan köras."""
    return k1 * n * W + k2 * sqrt(W * n)


def tvatt_sf(n):
    """Sammanlagring för n tvättmaskiner eller torktumlare (mallens Data AD–AF)."""
    return 1.0 if n <= 3 else 1.674 * n ** -0.465


def kombi_sf(n):
    """Sammanlagring för n kombimaskiner (tvätt och tork, mallens Data AD–AF)."""
    return 1.0 if n <= 2 else 1.5332 * n ** -0.522


KALLA_TABELL = "mallens Data I–N"

PRODUKTER = {
    "Uttag": (0.2, 0.2, 1, 0.3, None, "ett dubbeluttag räknas som ett uttag (mallen)"),
    "Diskmaskin": (1.5, 2.0, 1, None, None, ""),
    "Kyl/frys": (0.15, 0.25, 1, 0.3, None, ""),
    "Kyl": (0.1, 0.1, 1, 0.3, None, "nyare modell"),
    "Frys": (0.1, 0.15, 1, 0.3, None, "nyare modell"),
    "Mikrovågsugn": (0.9, 1.5, 1, None, None, ""),
    "Spisfläkt": (0.2, 0.3, 1, None, None, ""),
    "Ugn": (1.8, 2.5, 1, None, None, ""),
    "Vattenkokare": (1.5, 2.0, 1, None, None, ""),
    "Tvättmaskin": (2.0, 2.2, 1, None, "tvatt", "fas 1 antagen (tabellen anger ingen); sammanlagring efter antal maskiner"),
    "Kombimaskin": (2.0, 2.2, 1, None, "kombi", "effekt = tvättmaskinens (antagande, tabellen saknar kombimaskin); sammanlagring efter antal kombimaskiner"),
    "Torktumlare": (2.0, 2.5, 1, None, "tvatt", "fas 1 antagen (tabellen anger ingen)"),
    "Handdukstork": (0.02, 0.05, 1, None, None, ""),
    "Hårtork": (1.2, 2.0, 1, None, None, ""),
    "Golvvärme": (0.08, 0.1, 1, None, None, ""),
}
SPIS = "Spis (helspis)"        # finns inte i tabellen (tabellens spis är en enskild platta): effekt ur märkskylt eller `effekt_kw`
AGGREGAT = "FTX-aggregat"      # ventilationsaggregat med eftervärmare: finns inte i tabellen, effekt ur datablad i `effekt_kw`
INGEN = "Ingen last"
FORBRUKARE_VAL = sorted(PRODUKTER) + [SPIS, AGGREGAT, INGEN]

LASTTYPER = ("uttag1", "uttag3", "uttag_perilex", "uttag_dubbel", "uttag_horn", "armatur_bank", "uttag_tak", "kraftanslutning", "rorutlopp_kraft", "golvvarme", "flakt", "sakerhetsbrytare1", "sakerhetsbrytare3")
BELYSNINGSTYPER = ("armatur", "armatur_bank", "armatur_kok", "armatur_hall", "armatur_wcd", "armatur_pir", "armatur_spegel", "armatur_spegel_enkel", "armatur_vagg",
                   "armatur_vagg_dorr", "armlin", "armlin_elrum", "armlin_nod", "armpanel", "armpanel_ip65", "armpanel_ip65_dali", "armpanel_pir", "lamputtag", "lamputtag_vagg", "rorutlopp_vagg")
LGH_RE = re.compile(r"\bLgh\s*(\d+)", re.I)


def _tal(v):
    """"""
    try:
        return float(str(v).strip().replace(",", ".")) if str(v).strip() != "" else None
    except ValueError:
        return None


def _in_kontur(o, k):
    x0, y0, x1, y1 = k
    return min(x0, x1) <= float(o.get("x", 0)) <= max(x0, x1) and min(y0, y1) <= float(o.get("y", 0)) <= max(y0, y1)


def lagenhet_av(o, rum):
    """"""
    for r in rum:
        m = LGH_RE.search(str(r.get("namn") or ""))
        if m and r.get("kontur") and "x" in o and _in_kontur(o, r["kontur"]):
            return m.group(1)
    return None


def _namn(o):
    return f"{o.get('id') or o.get('typ')}"


def last_for(o, val="max"):
    """(namn, kW per st, fas, sammanlagring, slag, källa, anm) för ett objekt med förbrukare, eller en text med varför lasten saknas.
    Returnerar (None, varför) när objektet saknar förbrukare eller effekt."""
    eg = o.get("egenskaper") or {}
    namn = str(eg.get("forbrukare") or "").strip()
    if not namn:
        return None, "saknar förbrukare"
    if namn == INGEN:
        return "ingen", ""
    eff = _tal(eg.get("effekt_kw"))
    kalla_eff = str(eg.get("effekt_kalla") or "").strip() or "effekt_kw ur objektet"
    if namn == SPIS:
        if eff is None:
            return None, f"saknar effekt: {SPIS} (märkskylt ej läst; ange effekt_kw)"
        return (namn, eff, 3, 1.0, None, kalla_eff, ""), None
    if namn == AGGREGAT:
        if eff is None:
            return None, f"saknar effekt: {AGGREGAT} (ange effekt_kw ur datablad)"
        return (namn, eff, 1, 1.0, None, kalla_eff, ""), None
    if namn not in PRODUKTER:
        return None, f"förbrukaren «{namn}» finns inte i tabellen (saknar effekt; ange effekt_kw)"
    lo, hi, fas, sf, slag, anm = PRODUKTER[namn]
    kalla = KALLA_TABELL
    if eff is not None:
        return (namn, eff, 3 if o.get("typ") in ("uttag3", "uttag_perilex", "sakerhetsbrytare3") else fas, sf if sf is not None else 1.0, slag, kalla_eff, anm), None
    if namn == "Golvvärme":
        yta = o.get("yta") or []
        if len(yta) != 2:
            return None, "saknar effekt: Golvvärme utan yta (yta [bredd, djup] mm saknas)"
        m2 = float(yta[0]) * float(yta[1]) / 1e6
        kw_m2 = hi if val == "max" else lo
        return (f"Golvvärme {m2:.2f} m²".replace(".", ","), kw_m2 * m2, fas, 1.0, None, f"{kalla}: {kw_m2} kW/m² × {m2:.2f} m² (objektets yta)".replace(".", ","), anm), None
    kw = hi if val == "max" else lo
    return (namn, kw, fas, sf if sf is not None else 1.0, slag, kalla, anm), None


def _forbrukare(pl, cfg):
    """({lägenhet eller 'allmänt': [rad]}, saknas, utan_last) ur placeringen. En rad är en förbrukare med antal; saknas och utan_last är texter."""
    rum = (pl.get("meta") or {}).get("rum") or []
    val = str(cfg.get("effekt_val") or "max")
    rader, saknas, utan = {}, [], []
    for o in pl.get("objekt", []):
        if o.get("dold") or o.get("bef") or o.get("typ") not in LASTTYPER:
            continue
        lgh = lagenhet_av(o, rum) or "allmänt"
        r, varfor = last_for(o, val)
        if r is None:
            saknas.append(f"{_namn(o)} ({'lgh ' + lgh if lgh != 'allmänt' else 'allmänt'}): {varfor}")
            continue
        if r == "ingen":
            utan.append(f"{_namn(o)} ({'lgh ' + lgh if lgh != 'allmänt' else 'allmänt'})")
            continue
        namn, kw, fas, sf, slag, kalla, anm = r
        nyckel = (namn, round(kw, 6), fas, sf, slag)
        d = rader.setdefault(lgh, {}).setdefault(nyckel, {"namn": namn, "kw": kw, "fas": fas, "sf": sf, "slag": slag, "kalla": kalla, "anm": anm, "antal": 0, "id": []})
        d["antal"] += 1
        d["id"].append(o.get("id") or "")
    return {l: sorted(v.values(), key=lambda d: d["namn"]) for l, v in rader.items()}, saknas, utan


def _belysning_saknas(pl, cfg):
    """Armaturtyper med placerade armaturer. Effekten är känd bara för en typ med `armatur_effekt_w` i projektfilen (W per armatur)."""
    ut = {}
    for o in pl.get("objekt", []):
        if o.get("dold") or o.get("bef") or o.get("typ") not in BELYSNINGSTYPER:
            continue
        ut[o["typ"]] = ut.get(o["typ"], 0) + 1
    return ut


def berakna(pl, cfg):
    """Rapporten som dict. cfg är projektfilens `effektsammanstallning`: {antal_lagenheter, typlagenhet, reserv (valfri), effekt_val ('max'|'min'),
    armatur_effekt_w ({typ: W}), allmant ([{namn, antal, kw, fas, sf, kalla}] för allmänna förbrukare med känd effekt)}."""
    n = int(cfg.get("antal_lagenheter") or 0)
    rader, saknas, utan = _forbrukare(pl, cfg)
    lghs = sorted(l for l in rader if l != "allmänt")
    typ = str(cfg.get("typlagenhet") or (lghs[0] if lghs else ""))
    ut = {"antal_lagenheter": n, "typlagenhet": typ, "placerade": lghs, "saknas": saknas, "utan_last": utan, "lagenheter": {}, "oppet": [], "reserv": cfg.get("reserv")}

    def tupler(rs):
        return [(d["antal"], 0 if d["fas"] == 1 else 1, d["kw"], 0, 1, d["sf"]) for d in rs]

    for l in lghs:
        rs = rader[l]
        fl = flik(tupler(rs), M33=1.0, M34=0.0)
        # tvätt och kombi sammanlagras mellan lägenheterna (efter antal maskiner), inte i lägenhetens egen flik: de redovisas därför skilda
        tv_kw = sum(d["antal"] * d["kw"] for d in rs if d["slag"])
        ovrigt = sum(rad(d["antal"], 0 if d["fas"] == 1 else 1, d["kw"], 0, 1, d["sf"])[0] for d in rs if not d["slag"])
        ut["lagenheter"][l] = {"rader": rs, "flik": fl, "tvatt_kw": tv_kw, "ovrigt_kw": ovrigt}
    ut["allmant_rader"] = rader.get("allmänt", [])
    ut["belysning"] = _belysning_saknas(pl, cfg)
    # byggnaden
    if n and typ in ut["lagenheter"]:
        L = ut["lagenheter"]
        kop = max(n - len(L), 0)
        antal_lgh = list(L.values()) + [L[typ]] * kop
        ovrigt = sum(x["ovrigt_kw"] for x in antal_lgh)
        tvatt_kw = sum(x["tvatt_kw"] for x in antal_lgh)
        n_kombi = sum(d["antal"] for x in antal_lgh for d in x["rader"] if d["slag"] == "kombi")
        n_tvatt = sum(d["antal"] for x in antal_lgh for d in x["rader"] if d["slag"] == "tvatt")
        sf_t = tvatt_sf(n_tvatt) if n_tvatt else 1.0
        sf_k = kombi_sf(n_kombi) if n_kombi else 1.0
        kw_kombi = sum(d["antal"] * d["kw"] for x in antal_lgh for d in x["rader"] if d["slag"] == "kombi")
        kw_tvatt = sum(d["antal"] * d["kw"] for x in antal_lgh for d in x["rader"] if d["slag"] == "tvatt")
        allm_kw = sum(rad(d["antal"], 0 if d["fas"] == 1 else 1, d["kw"], 0, 1, d["sf"])[0] for d in ut["allmant_rader"])
        A_kw = ovrigt + kw_kombi * sf_k + kw_tvatt * sf_t + allm_kw
        ut["byggnad_A"] = {"antal": n, "placerade": len(L), "kopior": kop, "ovrigt_kw": ovrigt, "kombi_antal": n_kombi, "kombi_sf": sf_k, "kombi_kw": kw_kombi * sf_k,
                           "tvatt_antal": n_tvatt, "tvatt_sf": sf_t, "tvatt_kw": kw_tvatt * sf_t, "allmant_kw": allm_kw, "summa_kw": A_kw, "summa_A": A_kw * 1000 / (400 * sqrt(3)),
                           "utan_sammanlagring_kw": sum(sum(d["antal"] * d["kw"] for d in x["rader"]) for x in antal_lgh) + sum(d["antal"] * d["kw"] for d in ut["allmant_rader"])}
        golv = sum(d["antal"] * d["kw"] for x in antal_lgh for d in x["rader"] if d["namn"].startswith("Golvvärme"))
        ss = ss437_bostader_kw(n)
        ut["byggnad_B"] = {"ss437_kw": ss, "kombi_kw": kw_kombi * sf_k, "tvatt_kw": kw_tvatt * sf_t, "golv_kw": golv, "summa_kw": ss + kw_kombi * sf_k + kw_tvatt * sf_t + golv,
                           "summa_A": (ss + kw_kombi * sf_k + kw_tvatt * sf_t + golv) * 1000 / (400 * sqrt(3))}
        if ut["reserv"] is not None:
            r = float(ut["reserv"])
            ut["byggnad_A"]["med_reserv_kw"] = A_kw * (1 + r)
            ut["byggnad_B"]["med_reserv_kw"] = ut["byggnad_B"]["summa_kw"] * (1 + r)
    elif n:
        ut["oppet"].append(f"Typlägenheten «{typ}» har inga laster i placeringen: byggnaden kan inte räknas.")
    # det som är öppet (redovisas, avgörs inte här)
    ut["oppet"].append("Allmänna ytor (korridor, hiss, trapphus, installationsutrymmen): lastuppgift saknas i trädet" + (
        f"; i A ingår bara de {sum(d['antal'] for d in ut['allmant_rader'])} placerade uttagen och anslutningarna utanför lägenheterna" if ut["allmant_rader"] else "; i A ingår ingenting")
        + ". B (SS 437 01 02 8.2) inkluderar «fastighetens allmänna behov», så de läggs inte till där utan särskilt beslut.")
    ut["oppet"].append("SS 437 01 02 8.2 gäller bostäder utan elvärme; golvvärme i WC/D kan föra byggnaden under 8.4 (installerad effekt för elvärme plus 70 % av 8.3). "
                       "Om hotell- eller företagslägenheter räknas som bostäder enligt 8.2 är inte avgjort.")
    if ut["reserv"] is None:
        ut["oppet"].append("Reserv är inte vald (mallens F25, beställaren bestämmer, ofta 30 %): summorna är utan reserv.")
    if ut["belysning"]:
        ut["oppet"].append("Belysningen ingår inte: armaturernas effekt är inte känd (fabrikat ej valt) för " + ", ".join(f"{t} ({a} st)" for t, a in sorted(ut["belysning"].items())) + ".")
    return ut


def _kw(v):
    return f"{v:.2f}".replace(".", ",")


def _a(v):
    return f"{v:.1f}".replace(".", ",")


def text(r, namn=""):
    """Rapporten som text: tal med enhet, källa per rad, det som saknas och det som är öppet."""
    ut = [f"Belastningsuppskattning {namn}".rstrip(), "Uppskattning för tidiga skeden (mallens egen varning), ur Elplans placering. 230 V-last är omräknad till trefasekvivalent."]
    for l, x in r["lagenheter"].items():
        ut.append(f"\nLägenhet {l}" + (" (typlägenhet)" if l == r["typlagenhet"] else ""))
        ut.append(f"  {'Förbrukare':<28}{'st':>3} {'V':>4} {'kW/st':>7} {'sf':>5} {'kW eft sf':>10} {'A eft sf':>9}   Källa")
        for d in x["rader"]:
            N, O = rad(d["antal"], 0 if d["fas"] == 1 else 1, d["kw"], 0, 1, d["sf"])
            ut.append(f"  {d['namn']:<28}{d['antal']:>3} {230 if d['fas'] == 1 else 400:>4} {_kw(d['kw']):>7} {str(d['sf']).replace('.', ','):>5} {_kw(N):>10} {_a(O):>9}   {d['kalla']}"
                      + (f" ({d['anm']})" if d["anm"] else "") + f" [{', '.join(d['id'])}]")
        f = x["flik"]
        ut.append(f"  Summa lägenhet {l}: {_kw(f['N32'])} kW, {_a(f['O32'])} A; minsta säkring (mallens M36) {f['sakring_A']} A")
    if r["allmant_rader"]:
        ut.append("")
        ut.append("Allmänt (utanför lägenheternas rum)")
        for d in r["allmant_rader"]:
            N, O = rad(d["antal"], 0 if d["fas"] == 1 else 1, d["kw"], 0, 1, d["sf"])
            ut.append(f"  {d['namn']:<28}{d['antal']:>3} {230 if d['fas'] == 1 else 400:>4} {_kw(d['kw']):>7} {str(d['sf']).replace('.', ','):>5} {_kw(N):>10} {_a(O):>9}   {d['kalla']} [{', '.join(d['id'])}]")
    if r["utan_last"]:
        ut.append("")
        ut.append("Uttag markerade «Ingen last» (ingår inte): " + ", ".join(r["utan_last"]))
    if r["saknas"]:
        ut.append("\nSaknar last (ingår inte i summorna):")
        ut += [f"  - {s}" for s in r["saknas"]]
    A, B = r.get("byggnad_A"), r.get("byggnad_B")
    if A:
        ut.append(f"\nByggnad, {A['antal']} lägenheter ({A['placerade']} placerad{'e' if A['placerade'] != 1 else ''}, {A['kopior']} räknade som kopior av lgh {r['typlagenhet']})")
        ut.append(f"  A. Lägenheternas laster efter radens sammanlagring, ingen sammanlagring mellan lägenheterna (övre gräns): {_kw(A['summa_kw'])} kW = {_a(A['summa_A'])} A (400 V, cos φ 1)")
        ut.append(f"     varav lägenheternas övriga {_kw(A['ovrigt_kw'])} kW (radens sammanlagring), allmänt {_kw(A['allmant_kw'])} kW och kombimaskiner {A['kombi_antal']} st × sammanlagring {str(round(A['kombi_sf'], 4)).replace('.', ',')} = {_kw(A['kombi_kw'])} kW"
                  + (f", tvättmaskiner {_kw(A['tvatt_kw'])} kW" if A["tvatt_antal"] else ""))
        ut.append(f"     för jämförelse, alla rader med sammanlagring 1,0: {_kw(A['utan_sammanlagring_kw'])} kW")
        ut.append(f"  B. SS 437 01 02 8.2 för {A['antal']} lägenheter: {_kw(B['ss437_kw'])} kW, plus kombimaskiner {_kw(B['kombi_kw'])} kW och golvvärme som installerad effekt {_kw(B['golv_kw'])} kW")
        ut.append(f"     = {_kw(B['summa_kw'])} kW = {_a(B['summa_A'])} A")
        if "med_reserv_kw" in A:
            ut.append(f"  Med reserv {str(float(r['reserv']) * 100).replace('.0', '')} %: A {_kw(A['med_reserv_kw'])} kW, B {_kw(B['med_reserv_kw'])} kW")
    if r["oppet"]:
        ut.append("\nÖppet:")
        ut += [f"  - {s}" for s in r["oppet"]]
    return "\n".join(ut)


def varningar(pl, cfg):
    """Varningstexter för Elplans export: laster som saknar förbrukare eller effekt, och en placering vars antal lägenheter inte stämmer."""
    if not cfg:
        return []
    r = berakna(pl, cfg)
    v = []
    brist = [s for s in r["saknas"] if "saknar förbrukare" in s]
    eff = [s for s in r["saknas"] if "saknar förbrukare" not in s]
    if brist:
        v.append(f"Belastning: {len(brist)} uttag eller anslutningar saknar förbrukare ({'; '.join(s.split(':')[0] for s in brist[:6])}{' …' if len(brist) > 6 else ''}); de ingår inte i effektsammanställningen")
    for s in eff:
        v.append(f"Belastning: {s}")
    n, p = r["antal_lagenheter"], len(r["placerade"])
    if p > 1 and n and p != n:
        v.append(f"Belastning: placeringen har {p} lägenheter med last, projektfilen anger {n}")
    return v
