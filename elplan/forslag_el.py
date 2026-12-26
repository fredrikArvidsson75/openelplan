#!/usr/bin/env python3
"""Checklistan ändrar inget i förslaget.

Vad den gör: läser rummets kontur, öppningar (portar, dörrar, fönster) och zoner ur modellen och lägger
  - uttag längs fria väggsträckor och intill strömställaren vid varje personaldörr (UTTAG-VAGG, UTTAG-DORR)
  - strömställare vid personaldörrar (STYR-DORR), matning vid varje port (PORT-MATNING)
  - allmänbelysning (LJUS-INNE, linjär armatur `armlin`) fördelad och centrerad över den golvyta som återstår
    när zoner som inte ska projekteras (lackboxen) dragits ifrån: ytan delas i rektanglar och varje rektangel får
    lika stora celler med en armatur i mitten (avstånd ungefär armaturavstand_mm).  Armaturerna vrids så att de löper
    i portarnas körriktning (portar på övre/nedre väggen ger 90 grader). Armatur utanför
    port och personaldörr på ytterväggar (LJUS-UTE)
  - armaturränna (ARM-RANNA, typ `armranna`): en rak ränna per rad av armaturer, i armaturernas
    längdriktning, från yttersta armaturens mitt minus utstick till den andra yttersta plus utstick (parametrarna
    armaturranna_bredd_mm och armaturranna_utstick_mm). En rad som fortsätter genom flera fria ytor, förbi en zon, blir en
    ränna i hela sin längd; är en zon emellan två rader blir det två rännor. Rännan följer armaturerna bara när de körs samtidigt; med
    --ersatt-regler ARM-RANNA avbryter körningen om armaturerna i filen har flyttats
  - nödarmatur vid utgångar, utanför slutliga utgångar och i rutnät i öppen yta, samt utrymningsskylt
    vid varje utgång (NOD-UTGANG, NOD-UTOMHUS, NOD-OPPEN-YTA, NOD-SKYLT). Med parametern nod_i_armatur = 1
    läggs nödljuset i öppen yta i närmaste allmänarmatur (`armlin_nod`, med batteribackup, bara som uppgift) i stället för
    som fristående nödarmatur
Varje objekt får fälten forslag=true och regel=<regel-id>, så att det går att se var det kommer ifrån
och att ta bort det. 

Vad den INTE gör: ljusberäkning, skarvar/hörn/upphäng till armaturrännan, gruppindelning, elcentral, placering i en zon markerad
'ej_i_generator' (lackboxen). Marginalen runt zonen är parametern lackbox_marginal_mm (0 tills den är känd,
öppen fråga): objekt kan alltså ligga tätt intill zonen. Minsta avstånd per regel redovisas i varje körning. Avstånd som ingen källa anger är parametrar i modellen och
redovisas som platshållare i varje körning.

Skriver aldrig över en befintlig fil utan --skriv-over, och skriver aldrig till elplans egen placeringsfil
om inte --ut pekar dit. Python 3 standardbibliotek."""
import firma
import argparse
import datetime
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))      # körs också med python -I, då skriptets mapp inte ligger i sys.path
import egna_symboler
import egna_regler
GENERATOR = "forslag_el.py v1"

# Avstånd från väggens insida till symbolens mittpunkt för väggmonterade symboler (verklig mm vid skala 1:100;
# symbolernas storlek i symboler.json är pappers-mm gånger ritningsskalan). Geometrisk justering, ingen teknisk regel.
VAGGAVST = {"uttag_dubbel": 150, "brytare": 150, "portmatning": 220}
HALV = {"uttag_dubbel": 200, "brytare": 200, "portmatning": 250}     # halv bredd som hålls fri mellan fixturer
NOD_UTE_SIDO = 900     # nödarmaturen utanför en utgång läggs 900 mm vid sidan av dörrens mitt, så den inte täcker utomhusarmaturen


def las(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def las_regler(regler_fil, krav_fil="auto", modell_fil=None):
    """De gemensamma regelfilerna ändras aldrig. Rapporten läggs i
    regler["_krav"] ({fil, avslag, kundkrav, fel}); utan kravfil finns ingen sådan nyckel."""
    regler = las(regler_fil)
    if krav_fil == "auto":
        krav_fil = Path(modell_fil).with_name("krav.json") if modell_fil else None
    if krav_fil is None or not Path(krav_fil).exists():
        return regler
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))      # python -I lägger inte till skriptets mapp
    import krav
    try:
        regler["_krav"] = krav.lagg_pa(regler, krav.las(krav_fil))
    except ValueError as e:
        sys.exit(f"Projektets krav: {e}")
    return regler


def symbol_ids():
    return {s["id"] for s in egna_symboler.lagg_pa(las(HERE / "symboler.json"))["symboler"]}


class Modell:
    def __init__(self, m, param_over):
        self.m = m
        self.v = m["vaggar"]
        self.P = {k: d["varde"] for k, d in m["parametrar"].items() if isinstance(d, dict)}
        self.P_status = {k: d.get("status", "") for k, d in m["parametrar"].items() if isinstance(d, dict)}
        for k, val in param_over.items():
            if k not in self.P:
                sys.exit(f"Okänd parameter {k}. Finns: {', '.join(sorted(self.P))}")
            self.P[k] = val
            self.P_status[k] = "anges_i_korningen"

    # --- geometri ---
    def punkt(self, vagg, s, d_in):
        """Punkt längs väggen (s) på avståndet d_in INåt i rummet från väggens insida."""
        w = self.v[vagg]
        nx, ny = w["normal"]
        if w["axel"] == "x":
            return s, w["inre"] + ny * d_in
        return w["inre"] + nx * d_in, s

    def punkt_ute(self, vagg, s, d_ut):
        """Punkt längs väggen (s) på avståndet d_ut UTanför väggens utsida."""
        w = self.v[vagg]
        nx, ny = w["normal"]
        if w["axel"] == "x":
            return s, w["ytter"] - ny * d_ut
        return w["ytter"] - nx * d_ut, s

    def rot(self, vagg):
        nx, ny = self.v[vagg]["normal"]
        return round(math.degrees(math.atan2(-nx, ny)))

    def langs_omrade(self, rum, vagg):
        x0, y0, x1, y1 = rum["kontur"]
        return (x0, x1) if self.v[vagg]["axel"] == "x" else (y0, y1)


def i_rekt(x, y, r, marg=0):
    return r[0] - marg <= x <= r[2] + marg and r[1] - marg <= y <= r[3] + marg


def sammanfoga(iv):
    ut = []
    for a, b in sorted(iv):
        if ut and a <= ut[-1][1]:
            ut[-1][1] = max(ut[-1][1], b)
        else:
            ut.append([a, b])
    return ut


def fria_intervall(lo, hi, block):
    ut, pos = [], lo
    for a, b in sammanfoga(block):
        if b <= lo or a >= hi:
            continue
        if a > pos:
            ut.append((pos, min(a, hi)))
        pos = max(pos, b)
    if pos < hi:
        ut.append((pos, hi))
    return ut


def klipp(a, b, zoner, h, marg):
    """Delar en rät, axelparallell sträcka (a till b) så att ett band med halva bredden h inte går in i en zon
    (rektangel [x0, y0, x1, y1] plus marginalen marg). Returnerar [(p, q), ...] i sträckans riktning."""
    horisontell = a[1] == b[1]
    k = 0 if horisontell else 1                              # koordinaten längs sträckan
    tvar = 1 - k
    lo, hi = sorted((a[k], b[k]))
    delar = [(lo, hi)]
    for z in zoner:
        if not (z[tvar] - marg < a[tvar] + h and a[tvar] - h < z[tvar + 2] + marg):
            continue                                         # bandet når inte zonen i sidled
        ut = []
        for s, e in delar:
            if s < z[k] - marg:
                ut.append((s, min(e, z[k] - marg)))
            if e > z[k + 2] + marg:
                ut.append((max(s, z[k + 2] + marg), e))
        delar = ut
    ut = []
    for s, e in delar:
        if e - s > 0:
            ut.append(((s, a[1]) if horisontell else (a[0], s), (e, a[1]) if horisontell else (a[0], e)))
    if a[k] > b[k]:
        ut = [(q, p) for p, q in reversed(ut)]
    return ut


MIN_ARMATURYTA_MM = 1000    # en fri yta som är smalare än så i någon riktning får ingen armatur


def armaturrannor(punkter, rot, utstick, rekt):
    """En rak armaturränna per rad av armaturer i EN fri yta. punkter: [(x, y)] för armaturernas mitt. En rad är de
    armaturer som delar samma tvärkoordinat: armaturer vridna 90 grader löper i y, raderna är då kolumner (samma x)
    och rännan går i y; vid andra vridningar löper de i x och rännan går i x. Rännan går från yttersta armaturens
    mitt minus utstick till den andra yttersta plus utstick, begränsad till ytans kant rekt [x0, y0, x1, y1].
    Returnerar [([(x, y), (x, y)], antal armaturer i raden)], rännorna ordnade efter tvärkoordinaten."""
    i_y = (rot % 180) == 90
    rader = {}
    for x, y in punkter:
        tvar, langs = (x, y) if i_y else (y, x)
        rader.setdefault(round(tvar), []).append(langs)
    lo, hi = (rekt[1], rekt[3]) if i_y else (rekt[0], rekt[2])
    ut = []
    for tvar in sorted(rader):
        a, b = max(lo, min(rader[tvar]) - utstick), min(hi, max(rader[tvar]) + utstick)
        ut.append(([(tvar, round(a)), (tvar, round(b))] if i_y else [(round(a), tvar), (round(b), tvar)], len(rader[tvar])))
    return ut


def sammanfoga_rannor(rannor, zoner, marg, i_y):
    """Rännor i samma rad (samma tvärkoordinat) som ligger efter varandra i olika fria ytor blir EN ränna i hela sin längd, när sträckan mellan
    dem inte går genom någon zon (plus marginalen marg): en armaturskena avbryts inte där golvytan delas upp av en zon, den går förbi zonen.
    rannor är [([(x, y), (x, y)], antal armaturer)] som armaturrannor ger dem; i_y säger att rännorna går i y. Rännor som inte har någon
    granne i raden, eller där en zon ligger emellan (lackboxen mellan två kolumner), rörs inte. Ordningen följer den första delen av varje ränna."""
    rader = {}
    for k, (pts, n) in enumerate(rannor):
        tvar = pts[0][0] if i_y else pts[0][1]
        a, b = sorted((pts[0][1], pts[1][1]) if i_y else (pts[0][0], pts[1][0]))
        rader.setdefault(tvar, []).append([a, b, n, k])

    def fri(tvar, a, b):                                  # sträckan a-b i raden tvar rör ingen zon (öppna intervall: kant mot kant är fritt)
        for z in zoner:
            t0, t1, l0, l1 = (z[0], z[2], z[1], z[3]) if i_y else (z[1], z[3], z[0], z[2])
            if t0 - marg < tvar < t1 + marg and l0 - marg < b and a < l1 + marg:
                return False
        return True
    ut = []
    for tvar, delar in rader.items():
        delar.sort()
        nu = delar[0]
        for a, b, n, k in delar[1:]:
            if nu[1] >= a or fri(tvar, nu[1], a):
                nu = [nu[0], max(nu[1], b), nu[2] + n, min(nu[3], k)]
            else:
                ut.append((tvar, nu)); nu = [a, b, n, k]
        ut.append((tvar, nu))
    ut.sort(key=lambda q: q[1][3])
    return [([(tvar, a), (tvar, b)] if i_y else [(a, tvar), (b, tvar)], n) for tvar, (a, b, n, _) in ut]


def linjera_kolumner(rutor, i_y):
    """En granne är en
    yta som ligger kant mot kant med ytan i längdriktningen, är smalare än den och står vid dess ena sida: dess kolumner styr. De yttersta
    kolumnerna i ytan flyttas till grannens kolumner (grannen till vänster styr de första, den till höger de sista), och kolumnerna emellan
    fördelas lika mellan dem; finns bara en granne fördelas de lika mot ytans andra ytterkolumn. Ytor utan granne, och granne-ytor vars kolumner
    inte får plats bland ytans, rörs inte. Returnerar de nya kolumnerna per yta, i samma ordning."""
    t0, t1, l0, l1 = (0, 2, 1, 3) if i_y else (1, 3, 0, 2)
    eps = 1.0
    ut = []
    for k, (r, kol) in enumerate(rutor):
        vanster, hoger = [], []
        for k2, (s, kol2) in enumerate(rutor):
            if k2 == k or not (abs(s[l1] - r[l0]) < eps or abs(s[l0] - r[l1]) < eps):
                continue
            if s[t0] < r[t0] - eps or s[t1] > r[t1] + eps:
                continue
            vid0, vid1 = abs(s[t0] - r[t0]) < eps, abs(s[t1] - r[t1]) < eps
            if vid0 and not vid1:
                vanster += kol2
            elif vid1 and not vid0:
                hoger += kol2
        vanster, hoger, n = sorted({round(v, 1) for v in vanster}), sorted({round(v, 1) for v in hoger}), len(kol)
        if (not vanster and not hoger) or len(vanster) + len(hoger) > n or (vanster and hoger and vanster[-1] >= hoger[0]):
            ut.append(list(kol))
        elif vanster and hoger:
            m = n - len(vanster) - len(hoger)
            steg = (hoger[0] - vanster[-1]) / (m + 1)
            ut.append(vanster + [vanster[-1] + steg * (q + 1) for q in range(m)] + hoger)
        elif vanster:
            m = n - len(vanster)
            steg = (kol[-1] - vanster[-1]) / m
            ut.append(vanster + [vanster[-1] + steg * (q + 1) for q in range(m)])
        else:
            m = n - len(hoger)
            steg = (hoger[0] - kol[0]) / m
            ut.append([kol[0] + steg * q for q in range(m)] + hoger)
    return ut


def minus_zon(r, z):
    """Rektangeln r [x0, y0, x1, y1] minus zonen z: upp till fyra rektanglar (över och under i full bredd, till vänster
    och höger om zonen i zonens höjd). Rör zonen inte r returneras r orörd."""
    zx0, zy0, zx1, zy1 = max(z[0], r[0]), max(z[1], r[1]), min(z[2], r[2]), min(z[3], r[3])
    if zx0 >= zx1 or zy0 >= zy1:
        return [r]
    ut = []
    if zy1 < r[3]:
        ut.append([r[0], zy1, r[2], r[3]])
    if zy0 > r[1]:
        ut.append([r[0], r[1], r[2], zy0])
    if zx0 > r[0]:
        ut.append([r[0], zy0, zx0, zy1])
    if zx1 < r[2]:
        ut.append([zx1, zy0, r[2], zy1])
    return ut


def fria_ytor(kontur, zoner, marg):
    """Golvytan i rummets kontur som återstår när varje zon (plus marginalen marg runt den) dragits ifrån."""
    ytor = [list(kontur)]
    for z in zoner:
        zz = [z[0] - marg, z[1] - marg, z[2] + marg, z[3] + marg]
        ytor = [q for r in ytor for q in minus_zon(r, zz)]
    return ytor


def kora(modell_fil, regler_fil, param_over, ritningsskala, krav_fil="auto"):
    mod = Modell(las(modell_fil), param_over)
    regler = las_regler(regler_fil, krav_fil, modell_fil)
    rid = {r["id"]: r for r in regler["regler"]}
    ids = symbol_ids()
    P = mod.P
    if "NOD-UTGANG" not in rid:
        sys.exit("Regelförslaget kräver nödbelysningsregler (NOD-…) i rumsregler.json. De ingår inte, lägg in egna.")
    # NOD-UTGANG: 'vid' är inom 2 000 mm horisontellt (EN 1838 kl. 4.2, not). Avstånden får inte överskrida det.
    inom = rid["NOD-UTGANG"]["inom_mm"]
    if P["nod_utgang_avstand_mm"] > inom or math.hypot(NOD_UTE_SIDO, P["nod_ute_avstand_mm"]) > inom:
        sys.exit(f"Nödarmaturen får ligga högst {inom} mm från utgången (NOD-UTGANG). Sänk nod_utgang_avstand_mm / nod_ute_avstand_mm.")
    objekt, ej, avvik = [], [], []
    antal_regel = {}
    antal_rum = {}

    def add(typ, x, y, rot, regel, anm=None):
        if typ not in ids:
            sys.exit(f"Symbolen '{typ}' finns inte i symboler.json")
        if regel not in rid:
            sys.exit(f"Regel '{regel}' finns inte i {regler_fil}")
        o = {"typ": typ, "x": round(x), "y": round(y), "rot": rot, "grupp": "", "forslag": True, "regel": regel}
        if anm:
            o["anm"] = anm
        objekt.append(o)
        antal_regel[(regel, typ)] = antal_regel.get((regel, typ), 0) + 1
        antal_rum[regel] = antal_rum.get(regel, 0) + 1

    def add_ranna(pts, bredd, regel, anm):
        """Armaturränna: polylinje med bredd i verklig mm. Saknar x/y; elplan ritar den som en linje utan text; beteckningen AR står i förklaringen."""
        if regel not in rid:
            sys.exit(f"Regel '{regel}' finns inte i {regler_fil}")
        objekt.append({"typ": "armranna", "pts": [[round(x), round(y)] for x, y in pts], "bredd": bredd,
                       "grupp": "", "forslag": True, "regel": regel, "anm": anm})
        antal_regel[(regel, "armranna")] = antal_regel.get((regel, "armranna"), 0) + 1
        antal_rum[regel] = antal_rum.get(regel, 0) + 1

    def add_stege(pts, bredd, regel, etikett, anm):
        """Kabelstege: polylinje med bredd i verklig mm. Saknar x/y; elplan ritar den som band med tvärstreck."""
        if regel not in rid:
            sys.exit(f"Regel '{regel}' finns inte i {regler_fil}")
        o = {"typ": "kabelstege", "pts": [[round(x), round(y)] for x, y in pts], "bredd": bredd, "text": "",
             "grupp": "", "etikett": [round(etikett[0]), round(etikett[1])], "forslag": True, "regel": regel, "anm": anm}
        objekt.append(o)
        antal_regel[(regel, "kabelstege")] = antal_regel.get((regel, "kabelstege"), 0) + 1
        antal_rum[regel] = antal_rum.get(regel, 0) + 1

    rum_lista = mod.m["rum"]
    summering = []
    for rum in rum_lista:
        antal_rum = {}      # placerade objekt per regel i det här rummet (checklistan jämför mot detta)
        rtyp = regler["rumstyper"].get(rum["klasskod"])
        if rtyp is None:
            sys.exit(f"Klasskod {rum['klasskod']} saknas i rumsregler.json (rumstyper)")
        for k in ("nod", "uttag", "ljus", "styrning"):
            for rr in rtyp.get(k, []):
                if isinstance(rr, str) and rr not in rid:
                    sys.exit(f"Rumstyp {rum['klasskod']} pekar på regel {rr} som saknas")
        x0, y0, x1, y1 = rum["kontur"]
        zoner = [z for z in rum.get("zoner", []) if z.get("regel") == "ej_i_generator"]
        marg = P["lackbox_marginal_mm"]
        opp = rum["oppningar"]
        per_vagg = {}
        for o in opp:
            per_vagg.setdefault(o["vagg"], []).append(o)
        # upptaget per vägg: hårda hinder (öppningar, zoner som möter väggen) och lagda fixturer
        upptaget = {v: [] for v in mod.v}
        for v, lista in per_vagg.items():
            for o in lista:
                upptaget[v].append((o["intervall"][0] - 400, o["intervall"][1] + 400))
        for z in zoner:
            r = z["rekt"]
            for v, w in mod.v.items():
                if w["axel"] == "x" and abs(r[1] - w["inre"]) < 60 or w["axel"] == "x" and abs(r[3] - w["inre"]) < 60:
                    upptaget[v].append((r[0] - marg - 300, r[2] + marg + 300))
                if w["axel"] == "y" and abs(r[0] - w["inre"]) < 60 or w["axel"] == "y" and abs(r[2] - w["inre"]) < 60:
                    upptaget[v].append((r[1] - marg - 300, r[3] + marg + 300))

        def fri(v, s, halv):
            lo, hi = mod.langs_omrade(rum, v)
            if s - halv < lo or s + halv > hi:
                return False
            return all(s + halv <= a or s - halv >= b for a, b in upptaget[v])

        def las_fixtur(v, s, halv):
            upptaget[v].append((s - halv - 150, s + halv + 150))

        # ---- personaldörrar och innerdörr: strömställare + uttag; portar: matning ----
        for o in opp:
            v, (a, b) = o["vagg"], o["intervall"]
            if o["typ"] in ("personaldorr", "innerdorr"):
                lagd = False
                for sida in (1, -1):
                    sb = b + P["dorr_brytare_mm"] if sida > 0 else a - P["dorr_brytare_mm"]
                    su = b + P["dorr_uttag_mm"] if sida > 0 else a - P["dorr_uttag_mm"]
                    # fixturerna får inte ta varandras plats; öppningens egen marginal (400) släpps för dörren själv
                    egen = [(o["intervall"][0] - 400, o["intervall"][1] + 400)]
                    for e in egen:
                        upptaget[v].remove(e)
                    ok = fri(v, sb, HALV["brytare"]) and fri(v, su, HALV["uttag_dubbel"])
                    upptaget[v].extend(egen)
                    if ok:
                        x, y = mod.punkt(v, sb, VAGGAVST["brytare"])
                        add("brytare", x, y, mod.rot(v), "STYR-DORR", f"vid {o['id']}, sida ej avgjord (dörrens gångjärn är inte avläst)")
                        las_fixtur(v, sb, HALV["brytare"])
                        x, y = mod.punkt(v, su, VAGGAVST["uttag_dubbel"])
                        add("uttag_dubbel", x, y, mod.rot(v), "UTTAG-DORR", f"vid {o['id']}")
                        las_fixtur(v, su, HALV["uttag_dubbel"])
                        lagd = True
                        break
                if not lagd:
                    ej.append(f"{o['id']} ({o['typ']}): ingen plats för strömställare och uttag intill dörren")
            if o["typ"] == "port":
                lagd = False
                for faktor in (1.0, 0.6):
                    for sida in (1, -1):
                        off = P["port_matning_mm"] * faktor
                        s = b + off if sida > 0 else a - off
                        egen = [(a - 400, b + 400)]
                        for e in egen:
                            upptaget[v].remove(e)
                        ok = fri(v, s, HALV["portmatning"])
                        upptaget[v].extend(egen)
                        if ok:
                            x, y = mod.punkt(v, s, VAGGAVST["portmatning"])
                            add("portmatning", x, y, 0, "PORT-MATNING",
                                f"vid {o['id']}, {off:.0f} mm från karmen, effekt och styrning okända")
                            if faktor != 1.0:
                                avvik.append(f"PORT-MATNING {o['id']}: reservavstånd {off:.0f} mm från karmen användes "
                                             f"(parametern port_matning_mm = {P['port_matning_mm']} mm fick inte plats)")
                            las_fixtur(v, s, HALV["portmatning"])
                            lagd = True
                            break
                    if lagd:
                        break
                if not lagd:
                    ej.append(f"{o['id']} (port): ingen plats för portmatning intill porten (för lite fri vägg på båda sidor)")

        # ---- uttag längs fria väggsträckor ----
        for v in mod.v:
            lo, hi = mod.langs_omrade(rum, v)
            for a, b in fria_intervall(lo, hi, upptaget[v]):
                L = b - a
                if L < P["uttag_min_vagglangd_mm"]:
                    continue
                n = max(1, round(L / P["uttagsavstand_mm"]))
                for k in range(n):
                    s = a + L * (k + 0.5) / n
                    x, y = mod.punkt(v, s, VAGGAVST["uttag_dubbel"])
                    add("uttag_dubbel", x, y, mod.rot(v), "UTTAG-VAGG", f"{mod.v[v]['namn']}")

        # ---- rutnät för öppen yta (nödljus) och golvyta som återstår utanför zonerna ----
        nx = max(1, round((x1 - x0) / P["armaturavstand_mm"]))
        ny = max(1, round((y1 - y0) / P["armaturavstand_mm"]))
        sx, sy = (x1 - x0) / nx, (y1 - y0) / ny
        yta_inre = (x1 - x0) * (y1 - y0) / 1e6
        yta_zon = sum((z["rekt"][2] - z["rekt"][0]) * (z["rekt"][3] - z["rekt"][1]) for z in zoner) / 1e6
        yta_fri = yta_inre - yta_zon
        troskel = rid["NOD-OPPEN-YTA"]["troskel_m2"]
        steg = int(P["nod_rutnatsteg"])
        nod_punkter = []
        if yta_fri > troskel:
            for i in range(1, nx, steg):
                for j in range(1, ny, steg):
                    cx, cy = x0 + sx * i, y0 + sy * j
                    if any(i_rekt(cx, cy, z["rekt"], marg) for z in zoner):
                        continue
                    nod_punkter.append((cx, cy))

        axlar = [mod.v[o["vagg"]]["axel"] for o in opp if o["typ"] == "port"]
        arm_rot = 90 if axlar.count("x") > axlar.count("y") else 0      # portar på övre/nedre väggen: körriktning i y
        lampor, ljusytor, yta_lampor = [], [], []
        celler = []
        for r in fria_ytor(rum["kontur"], [z["rekt"] for z in zoner], marg):
            if min(r[2] - r[0], r[3] - r[1]) < MIN_ARMATURYTA_MM:
                avvik.append(f"LJUS-INNE: fri yta {round(r[0])}-{round(r[2])} x {round(r[1])}-{round(r[3])} mm är smalare än "
                             f"{MIN_ARMATURYTA_MM} mm i någon riktning och fick ingen armatur")
                continue
            nxl = max(1, round((r[2] - r[0]) / P["armaturavstand_mm"]))
            nyl = max(1, round((r[3] - r[1]) / P["armaturavstand_mm"]))
            celler.append((r, nxl, nyl, (r[2] - r[0]) / nxl, (r[3] - r[1]) / nyl))
        # kolumnerna (i rännornas riktning) läggs i linje med grannytornas, så att en skena kan gå rakt förbi zonen
        i_y_ljus = (arm_rot % 180) == 90
        kolumner = linjera_kolumner([(r, [r[0] + sxl * (i + 0.5) for i in range(nxl)] if i_y_ljus else [r[1] + syl * (j + 0.5) for j in range(nyl)])
                                     for r, nxl, nyl, sxl, syl in celler], i_y_ljus)
        for (r, nxl, nyl, sxl, syl), kol in zip(celler, kolumner):
            # steg = faktiskt avstånd mellan kolumnerna i rännornas riktning och mellan raderna; ojämnt avstånd redovisas som None med kolumnerna
            gap = [b - a for a, b in zip(kol, kol[1:])]
            jamn = max(gap) - min(gap) <= 2 if gap else True
            steg_kol = round(sum(gap) / len(gap)) if gap and jamn else (None if gap else round(sxl if i_y_ljus else syl))
            ljusytor.append({"rekt": [round(q) for q in r], "antal": [nxl, nyl],
                             "steg": [steg_kol, round(syl)] if i_y_ljus else [round(sxl), steg_kol],
                             "kolumner": [round(k) for k in kol]})
            yta_lampor.append((r, []))
            for i in range(nxl):
                for j in range(nyl):
                    lampor.append({"x": kol[i] if i_y_ljus else r[0] + sxl * (i + 0.5), "y": r[1] + syl * (j + 0.5) if i_y_ljus else kol[j], "nod": False})
                    yta_lampor[-1][1].append(lampor[-1])
        # nödljus i armaturen: varje rutnätspunkt i öppen yta får sin närmaste armatur (högst en gång per armatur);
        # punkter som inte får någon armatur blir fristående nödarmatur längre ner
        nod_oplacerade, nod_avst = [], []
        for cx, cy in nod_punkter:
            fria = [q for q in lampor if not q["nod"]]
            if not (P.get("nod_i_armatur", 0) and fria):
                nod_oplacerade.append((cx, cy))
                continue
            q = min(fria, key=lambda q: (math.hypot(q["x"] - cx, q["y"] - cy), q["x"], q["y"]))
            q["nod"] = True
            nod_avst.append(round(math.hypot(q["x"] - cx, q["y"] - cy)))
        for q in lampor:
            if q["nod"]:
                add("armlin_nod", q["x"], q["y"], arm_rot, "LJUS-INNE",
                    "nödljus med batteribackup i armaturen, ersätter fristående nödarmatur i rutnätet (NOD-OPPEN-YTA)")
                antal_regel[("NOD-OPPEN-YTA", "armlin_nod")] = antal_regel.get(("NOD-OPPEN-YTA", "armlin_nod"), 0) + 1
                antal_rum["NOD-OPPEN-YTA"] = antal_rum.get("NOD-OPPEN-YTA", 0) + 1
            else:
                add("armlin", q["x"], q["y"], arm_rot, "LJUS-INNE")
        rannor_antal, rannor_langd_mm = 0, 0
        alla_rannor = [rr for r, ql in yta_lampor
                       for rr in armaturrannor([(q["x"], q["y"]) for q in ql], arm_rot, P["armaturranna_utstick_mm"], r)]
        for pts, n_arm in sammanfoga_rannor(alla_rannor, [z["rekt"] for z in zoner], marg, (arm_rot % 180) == 90):
            add_ranna(pts, P["armaturranna_bredd_mm"], "ARM-RANNA",
                      f"följer {n_arm} armaturer i raden, utstick {P['armaturranna_utstick_mm']:.0f} mm åt vardera hållet")
            rannor_antal += 1
            rannor_langd_mm += abs(pts[1][0] - pts[0][0]) + abs(pts[1][1] - pts[0][1])
        if nod_avst:
            avvik.append(f"NOD-OPPEN-YTA: {len(nod_avst)} nödljus ligger i armaturer; närmaste armatur ligger som mest "
                         f"{max(nod_avst)} mm från rutnätspunkten (rutnätet är en platshållare, riktigt avstånd följer av "
                         f"armaturens fotometri)")

        # ---- nödbelysning och skyltar ----
        for o in opp:
            if o.get("utgang") not in (True, "oavgjord"):
                continue
            v, (a, b) = o["vagg"], o["intervall"]
            c = (a + b) / 2
            villkor = "förutsätter att dörren är utrymningsväg (oavgjord)" if o["utgang"] == "oavgjord" else None
            x, y = mod.punkt(v, c, P["skylt_avstand_mm"])
            add("skylt", x, y, 0, "NOD-SKYLT", f"vid {o['id']}" + (f"; {villkor}" if villkor else ""))
            x, y = mod.punkt(v, c, P["nod_utgang_avstand_mm"])
            add("nodbel", x, y, 0, "NOD-UTGANG", f"vid {o['id']}" + (f"; {villkor}" if villkor else ""))
            if mod.v[v]["ytterVagg"] and o["utgang"] is True and rid["NOD-UTOMHUS"]["status"] != "avslagen":
                lo, hi = mod.langs_omrade(rum, v)
                val = None
                for sida in (1, -1):    # först +, sedan -; sidan får inte hamna framför en öppning på samma vägg
                    s = c + sida * NOD_UTE_SIDO
                    if lo <= s <= hi and not any(q["vagg"] == v and q["intervall"][0] - 250 <= s <= q["intervall"][1] + 250 for q in opp):
                        val = s
                        break
                if val is None:
                    ej.append(f"{o['id']}: ingen plats för nödarmatur utanför utgången (båda sidor träffar en öppning eller hörnet)")
                else:
                    x, y = mod.punkt_ute(v, val, P["nod_ute_avstand_mm"])
                    add("nodbel", x, y, 0, "NOD-UTOMHUS", f"utanför {o['id']}, {'efter' if val > c else 'före'} dörren längs väggen")
        nod_oppen = len(nod_avst)
        for cx, cy in nod_oplacerade:
            add("nodbel", cx, cy, 0, "NOD-OPPEN-YTA")
            nod_oppen += 1

        # ---- utomhusbelysning ----
        for o in opp:
            if o["typ"] in ("port", "personaldorr") and mod.v[o["vagg"]]["ytterVagg"]:
                a, b = o["intervall"]
                x, y = mod.punkt_ute(o["vagg"], (a + b) / 2, P["ute_avstand_mm"])
                add("armatur", x, y, 0, "LJUS-UTE", f"utanför {o['id']}")

        if rum.get("kabelstegar"):
            bredd, avst = P["kabelstege_bredd_mm"], P["kabelstege_vaggavstand_mm"]
            h = bredd / 2
            e = avst + h                                    # väggens insida till stegens mittlinje
            xl, xr, yn, yt = x0 + e, x1 - e, y0 + e, y1 - e
            zrekt = [z["rekt"] for z in zoner]
            ring = [(xl, yn), (xr, yn), (xr, yt), (xl, yt)]
            delar = []
            for i in range(4):
                for p, q in klipp(ring[i], ring[(i + 1) % 4], zrekt, h, marg):
                    if delar and delar[-1][-1] == p:
                        delar[-1].append(q)
                    else:
                        delar.append([p, q])
            if len(delar) > 1 and delar[-1][-1] == delar[0][0]:
                delar[0] = delar[-1] + delar[0][1:]
                delar.pop()
            ym = round((y0 + y1) / 2, -2)                   # hallens mitt i y, avrundat till 100 mm
            mitt = klipp((xl + h, ym), (xr - h, ym), zrekt, h, marg)
            th = 2.0 * ritningsskala                         # etikettens texthöjd (2,0 mm på papperet), som i elplan
            etxt = f"KS {int(bredd)}"
            ew = 0.62 * th * len(etxt)                       # ungefärlig textbredd
            for pts in delar:
                # etiketten på den längsta raka sträckan, på hallsidan av stegen
                # (vågräta sträckor först: texten läses utan att vridas, och mitt-stegens band korsar de lodräta)
                a, b = max(zip(pts, pts[1:]), key=lambda s: (s[0][1] == s[1][1], abs(s[1][0] - s[0][0]) + abs(s[1][1] - s[0][1])))
                cx, cy = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
                if a[1] == b[1]:
                    et = [cx - ew / 2, cy + (h + 100 if cy < (y0 + y1) / 2 else -(h + 100 + th))]
                else:
                    et = [cx + (h + 100 if cx < (x0 + x1) / 2 else -(h + 100 + ew)), cy]
                add_stege(pts, bredd, "KANAL-STEGE", et, "längs väggarna; stannar mot lackboxen")
            for a, b in mitt:
                if abs(b[0] - a[0]) < bredd:                 # kortare än bredden: ingen stege
                    avvik.append(f"KANAL-STEGE: mitt-stegens del {round(a[0])}-{round(b[0])} mm är kortare än bredden och lades inte ut")
                    continue
                add_stege([a, b], bredd, "KANAL-STEGE", [(a[0] + b[0]) / 2 - ew / 2, ym + h + 100], "på tvären i hallen")

        summering.append({"rum": rum["id"], "namn": rum["namn"], "klasskod": rum["klasskod"],
                          "yta_inre_m2": round(yta_inre, 1), "yta_zon_m2": round(yta_zon, 1),
                          "yta_fri_m2": round(yta_fri, 1), "rutnat": [nx, ny, round(sx), round(sy)],
                          "ljusytor": ljusytor, "armatur_rot": arm_rot, "rannor": [rannor_antal, rannor_langd_mm], "nod_i_armatur": len(nod_avst),
                          "oppen_yta_over_troskel": yta_fri > troskel, "nod_oppen": nod_oppen,
                          "antal_regel": dict(antal_rum)})

    try:
        import elplan
        hojd_start = {"hojder": dict(elplan.STANDARDHOJDER_MM), "hojdregler": True, "regelverk": True}
    except Exception:       # OpenElplan går inte att läsa in: placeringen börjar utan standardhöjder, som förut
        hojd_start = {}
    pl = {"projekt": mod.m.get("projekt", ""), "ritningsskala": ritningsskala, "objekt": objekt, "grupper": {},
          "meta": {"ritad_av": firma.NAMN, "status": "Preliminär", "datum": datetime.date.today().isoformat(), **hojd_start,
                   "forslag": {"generator": GENERATOR, "regler": f"rumsregler.json v{regler.get('version')}",
                               "obs": "FÖRSLAG ur generator. Ej granskat, ingen ljusberäkning, avstånd är platshållare."}}}
    return pl, regler, mod, summering, antal_regel, ej, avvik


def avstand_rekt(x, y, r):
    dx = max(r[0] - x, 0, x - r[2])
    dy = max(r[1] - y, 0, y - r[3])
    return math.hypot(dx, dy)


def armaturregister(klasskod):
    """Typerna i armaturtyper.json för klasskoden (se armaturtyper.typer_for_klasskod), eller None när registret inte går att läsa.
    Generatorn läser registret bara för rapporten: den byter ingen symbol och väljer inget fabrikat."""
    try:
        if str(Path(__file__).resolve().parent) not in sys.path:
            sys.path.insert(0, str(Path(__file__).resolve().parent))      # python -I lägger inte till skriptets mapp
        import armaturtyper
        return armaturtyper.typer_for_klasskod(armaturtyper.las(), klasskod)
    except Exception:
        return None


def rapportera(pl, regler, mod, summering, antal_regel, ej, avvik):
    rid = {r["id"]: r for r in regler["regler"]}
    print(f"\nFörslag: {len(pl['objekt'])} objekt")
    kr = regler.get("_krav")
    if kr:
        print(f"Projektets krav ({kr['fil']}): {len(kr['avslag'])} avslag, {len(kr['kundkrav'])} kundkrav, {len(kr['fel'])} med fel")
        for a in kr["avslag"]:
            print(f"  avslag  {a['regel']}: {a['beslut']}")
        for k in kr["kundkrav"]:
            varde = f", {k['falt']} = {k['varde']} (regeln: {k['bibliotek_varde']})" if "falt" in k else ""
            print(f"  kundkrav {k['id']} → {k['regel']} [{k['lage']}]{varde}; källa {k['kalla']}")
        for f in kr["fel"]:
            print(f"  FEL i krav {f['id'] or '(utan id)'}: {'; '.join(f['fel'])}")
    for s in summering:
        print(f"  Rum {s['rum']} {s['namn']} (klasskod {s['klasskod']}): inre yta {s['yta_inre_m2']} m2, "
              f"yta i zon som inte projekteras {s['yta_zon_m2']} m2, fri golvyta {s['yta_fri_m2']} m2; "
              f"nödljusrutnät {s['rutnat'][0]} x {s['rutnat'][1]} (steg {s['rutnat'][2]} x {s['rutnat'][3]} mm); "
              f"öppen yta över tröskeln: {'ja' if s['oppen_yta_over_troskel'] else 'nej'}")
        for y in s["ljusytor"]:
            r = y["rekt"]
            steg = " x ".join(f"{q}" if q is not None else "ojämnt" for q in y["steg"])
            print(f"    armaturer {y['antal'][0]} x {y['antal'][1]} (steg {steg} mm"
                  f"{', kolumner ' + ', '.join(str(k) for k in y['kolumner']) + ' mm' if None in y['steg'] else ''}) i fri yta "
                  f"x {r[0]}-{r[2]}, y {r[1]}-{r[3]} mm")
        print(f"    armaturerna vridna {s['armatur_rot']} grader; nödljus i armatur: {s['nod_i_armatur']} st; "
              f"armaturrännor: {s['rannor'][0]} st, {s['rannor'][1] / 1000:.1f} m i plan")
        reg_typer = armaturregister(s["klasskod"])
        if reg_typer is None:
            print("    armaturregistret: kunde inte läsas")
        elif not reg_typer:
            print(f"    armaturregistret: ingen typ har klasskod {s['klasskod']}, inget förslag (ingen typ gissas)")
        else:
            print(f"    armaturregistret, typer för klasskod {s['klasskod']} (leverantörsförslag och projektförteckningar, ingen vald eller provad mot krav):")
            for x in reg_typer:
                print(f"      {x['id']}: {x['namn']}, {x['fabrikat']} fabrikatrader, status {', '.join(x['status'])}  ({x['rad']})")
    print("\nPer regel:")
    for (regel, typ), n in sorted(antal_regel.items()):
        r = rid[regel]
        print(f"  {regel:<13} {typ:<13} {n:>3} st   [{r['status']}]  {r['kalla']}")
    zoner = [z["rekt"] for r in mod.m["rum"] for z in r.get("zoner", []) if z.get("regel") == "ej_i_generator"]
    if zoner:
        print(f"\nAvstånd från objekt inne i hallen till zon som inte projekteras (lackboxen). "
              f"Marginal i körningen: {mod.P['lackbox_marginal_mm']} mm [{mod.P_status.get('lackbox_marginal_mm', '')}]:")
        minst = {}
        for o in pl["objekt"]:
            if o["regel"] in ("LJUS-UTE", "NOD-UTOMHUS") or "pts" in o:      # kabelstege och armaturränna är linjer, har ingen punkt
                continue
            d = min(avstand_rekt(o["x"], o["y"], r) for r in zoner)
            if o["regel"] not in minst or d < minst[o["regel"]]:
                minst[o["regel"]] = d
        for regel, d in sorted(minst.items()):
            print(f"  {regel:<13} minst {d:>6.0f} mm" + ("   <-- I ZONEN" if d == 0 else ""))
    print("\nParametrar som används (värden ingen källa anger):")
    for k, v in mod.P.items():
        st = mod.P_status.get(k, "")
        print(f"  {k:<26} {v!s:>7}   [{st}]")
    if avvik:
        print("\nAvvikelser från parametrarna:")
        for e in avvik:
            print("  -", e)
    if ej:
        print("\nEj placerat:")
        for e in ej:
            print("  -", e)
    print("\nÖppna frågor (ur rumsregler.json):")
    for f in regler.get("oppna_fragor", []):
        print("  -", f)
    print("\nObs: objekten har ingen grupp; elplan varnar för 'Symboler utan grupp' tills de delats in.")


# ---------------------------------------------------------------------------------------------------------
# Rumschecklistor (rumschecklistor.json): vad varje rumstyp ska ha, med antal, källa och status per punkt.
# Rapporteringsdel: ändrar inget i förslaget.
# ---------------------------------------------------------------------------------------------------------
FUNK = {"ceil": lambda x: math.ceil(round(x, 6)), "floor": lambda x: math.floor(round(x, 6)),
        "max": max, "min": min, "round": round, "abs": abs}
TILLAMPNING = {
    "huvudomrade": "rumstypen ligger inom SS 437 01 02:s huvudområde",
    "utanfor": "rumstypen ligger utanför SS 437 01 02:s huvudområde; punkterna under Alla rum visas som jämförelse, inte som krav",
    "ej_avgjort": "om SS 437 01 02 gäller för rumstypen är inte avgjort; punkterna under Alla rum visas som jämförelse, inte som krav",
}
HANTERING_ORDNING = ("auto", "manuell", "oppen", "avslagen")


def sv(n):
    """Tal med svenskt decimaltecken; heltal utan decimaler."""
    if isinstance(n, float) and not n.is_integer():
        return f"{n:.1f}".replace(".", ",")
    return str(int(n))


def las_checklistor(fil):
    cl = egna_regler.checklistor(fil)
    kod_till_grupp = {}
    for g, v in cl["rumstyper"].items():
        for k in v.get("klasskod", []):
            kod_till_grupp[k] = g
    return cl, kod_till_grupp


def rumvariabler(rum, mod):
    """Variabler som antal-formlerna i rumschecklistor.json får använda, räknade ur rumsmodellen."""
    x0, y0, x1, y1 = rum["kontur"]
    opp = rum["oppningar"]
    zoner = [z for z in rum.get("zoner", []) if z.get("regel") == "ej_i_generator"]
    brutto = (x1 - x0) * (y1 - y0) / 1e6
    zon = sum((z["rekt"][2] - z["rekt"][0]) * (z["rekt"][3] - z["rekt"][1]) for z in zoner) / 1e6

    def ytter(o):
        return bool(mod.v[o["vagg"]]["ytterVagg"])

    v = {
        "vagglangd_m": 2 * ((x1 - x0) + (y1 - y0)) / 1000,
        "yta_brutto_m2": brutto,
        "yta_m2": brutto - zon,
        "antal_portar": sum(o["typ"] == "port" for o in opp),
        "antal_dorrar": sum(o["typ"] in ("personaldorr", "innerdorr") for o in opp),
        "antal_utgangar": sum(o.get("utgang") in (True, "oavgjord") for o in opp),
        "antal_slutliga_utgangar": sum(o.get("utgang") is True and ytter(o) for o in opp),
        "antal_ytterdorrar_portar": sum(o["typ"] in ("port", "personaldorr") and ytter(o) for o in opp),
    }
    v.update(rum.get("indata", {}))
    return v


def rakna_antal(a, v):
    """(värde eller None, förklaring). None + 'indata saknas: x' när formeln behöver en variabel som inte finns."""
    if not a:
        return None, ""
    if "fast" in a:
        n = a["fast"]
    elif "formel" not in a:
        return None, "antal saknar «fast» eller «formel»"
    else:
        try:
            n = eval(a["formel"], {"__builtins__": {}}, {**FUNK, **v})
        except NameError as e:
            namn = str(e).split("'")[1] if "'" in str(e) else str(e)
            return None, f"indata saknas: {namn}"
    if a.get("avrunda") == "upp":
        n = math.ceil(round(n, 6))
    return n, ""


def bygg_rader(punkter, grupp, rid, v, antal_rum):
    """En rad per punkt. ur_regel ärver text, källa, status och symbol ur rumsregler.json."""
    rader = []
    for p in punkter:
        r = None
        if p.get("ur_regel"):
            r = rid.get(p["ur_regel"])
            if r is None:
                sys.exit(f"Checklistepunkt {p['id']} pekar på regel {p['ur_regel']} som saknas i rumsregler.json")
        else:
            for f in ("text", "kalla", "status"):
                if f not in p:
                    sys.exit(f"Checklistepunkt {p['id']} saknar fältet {f}")
        src = list(p.get("regel") or ([p["ur_regel"]] if p.get("ur_regel") else []))
        for x in src:
            if x not in rid:
                sys.exit(f"Checklistepunkt {p['id']} pekar på regel {x} som saknas i rumsregler.json")
        avslagen = r is not None and r.get("status") == "avslagen"      # projektets krav.json har avslagit regeln
        n, saknas = (None, "") if avslagen else rakna_antal(p.get("antal"), v)
        a = {} if avslagen else (p.get("antal") or {})
        if n is None:
            beraknat = saknas or ""
        else:
            beraknat = ("minst " if a.get("minst") else "ca " if a.get("ca") else "") + sv(n)
        placerat = None
        if src and not avslagen and (p["hantering"] == "auto" or p.get("regel")):
            placerat = sum(antal_rum.get(x, 0) for x in src) if antal_rum is not None else None
        rader.append({
            "id": p["id"], "grupp": grupp,
            "text": p.get("text") or r["text"],
            "kalla": p.get("kalla") or r["kalla"],
            "status": p.get("status") or r["status"],
            "hantering": "avslagen" if avslagen else p["hantering"],
            "symbol": p.get("symbol") or (r or {}).get("symbol", ""),
            "hojd_mm": p.get("hojd_mm", ""),
            "beraknat": beraknat, "enhet": a.get("enhet", "") if n is not None else "",
            "antal_regel": a.get("text", ""),
            "placerat": placerat,
            "anm": (p.get("anm") or ((r or {}).get("beslut") if avslagen else None) or (r or {}).get("anm", ""))
                   + (f" Kundkrav {', '.join(r['kundkrav'])} (projektets krav.json)." if r and r.get("kundkrav") and not avslagen else ""),
        })
    return rader


def checklista_per_rum(cl, kod_till_grupp, regler, mod, summering):
    """[(rum, gruppnyckel eller None, variabler, [rader])] för varje rum i modellen."""
    rid = {r["id"]: r for r in regler["regler"]}
    ut = []
    for s in summering:
        rum = next(r for r in mod.m["rum"] if r["id"] == s["rum"])
        v = rumvariabler(rum, mod)
        antal_rum = s["antal_regel"]
        g = kod_till_grupp.get(rum["klasskod"])
        rader = bygg_rader(cl["alla_rum"]["punkter"], "Alla rum", rid, v, antal_rum)
        if g:
            rader += bygg_rader(cl["rumstyper"][g]["punkter"], cl["rumstyper"][g]["namn"], rid, v, antal_rum)
        ut.append((rum, g, v, rader))
    return ut


def skriv_checklista(cl, per_rum):
    print(f"\nChecklista per rum (rumschecklistor.json v{cl.get('version')}, första omgången)")
    for rum, g, v, rader in per_rum:
        print(f"\n  Rum {rum['id']} {rum['namn']}, klasskod {rum['klasskod']}")
        if g is None:
            print(f"    Ingen rumstyp med klasskod {rum['klasskod']} i rumschecklistor.json; bara grundreglerna för alla rum visas.")
            till = "ej_avgjort"
        else:
            till = cl["rumstyper"][g].get("ss437_tillampning", "ej_avgjort")
            print(f"    Rumstyp i checklistan: {cl['rumstyper'][g]['namn']}")
        print(f"    SS 437 01 02: {TILLAMPNING[till]}")
        print(f"    Ur modellen: vägglängd {sv(v['vagglangd_m'])} m, golvyta utan zon {sv(v['yta_m2'])} m2, "
              f"golvyta med zon {sv(v['yta_brutto_m2'])} m2, portar {v['antal_portar']}, dörrar {v['antal_dorrar']}, "
              f"utgångar {v['antal_utgangar']} (slutliga {v['antal_slutliga_utgangar']})")
        print(f"    {'Punkt':<15} {'Beräknat':<13} {'Placerat':>8}  {'Hantering':<9} {'Status':<11} Text")
        for r in rader:
            pl = "-" if r["placerat"] is None else str(r["placerat"])
            text = r["text"] if len(r["text"]) <= 62 else r["text"][:61].rstrip() + "…"
            print(f"    {r['id']:<15} {r['beraknat'][:13]:<13} {pl:>8}  {r['hantering']:<9} {r['status']:<11} {text}")
        hant = {h: sum(1 for r in rader if r["hantering"] == h) for h in HANTERING_ORDNING}
        stat = {}
        for r in rader:
            stat[r["status"]] = stat.get(r["status"], 0) + 1
        print(f"    Summa {len(rader)} punkter. Hantering: " + ", ".join(f"{k} {n}" for k, n in hant.items())
              + ". Status: " + ", ".join(f"{k} {n}" for k, n in sorted(stat.items())))
    print("\n  Placerat = antal objekt generatorn lade för regeln i det här förslaget; '-' = placeras inte av generatorn.")
    print("  Beräknat = antalet enligt punktens egen formel (källa på varje punkt). Fullständig text: --checklista-csv.")
    print("  Beräknat och placerat är två tal ur olika underlag; vilket som gäller avgör projektören.")


def skriv_checklista_csv(fil, per_rum, skriv_over):
    import csv
    ut = Path(fil)
    if ut.exists() and not skriv_over:
        sys.exit(f"Filen finns redan och skrevs inte över: {ut}\nAnge --skriv-over, eller välj en annan --checklista-csv.")
    ut.parent.mkdir(parents=True, exist_ok=True)
    tmp = ut.with_suffix(".tmp")
    kol = ["rum", "klasskod", "punkt", "grupp", "text", "beraknat", "enhet", "antal_enligt", "placerat",
           "hojd_mm", "symbol", "hantering", "status", "kalla", "anm"]
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(kol)
        for rum, g, v, rader in per_rum:
            for r in rader:
                w.writerow([rum["id"], rum["klasskod"], r["id"], r["grupp"], r["text"], r["beraknat"], r["enhet"],
                            r["antal_regel"], "" if r["placerat"] is None else r["placerat"], r["hojd_mm"],
                            r["symbol"], r["hantering"], r["status"], r["kalla"], r["anm"]])
    tmp.replace(ut)
    print(f"\nSkrev checklistan ({sum(len(x[3]) for x in per_rum)} rader) till {ut}")


def visa_checklista(cl, regler, nyckel):
    """Skriver en rumstyps hela checklista med full text. Kräver ingen rumsmodell."""
    import textwrap
    kod_till_grupp = {k: g for g, v in cl["rumstyper"].items() for k in v.get("klasskod", [])}
    n = nyckel.upper()
    if n == "ALLA":
        grupper = [("ALLA", cl["alla_rum"])]
    else:
        g = n if n in cl["rumstyper"] else kod_till_grupp.get(n)
        if g is None:
            sys.exit(f"Okänd rumstyp '{nyckel}'. Finns: ALLA, " + ", ".join(sorted(cl["rumstyper"]))
                     + ". Klasskoder: " + ", ".join(sorted(kod_till_grupp)))
        grupper = [(g, cl["rumstyper"][g])]
    rid = {r["id"]: r for r in regler["regler"]}
    for g, blk in grupper:
        till = blk.get("ss437_tillampning", "huvudomrade" if g == "ALLA" else "ej_avgjort")
        print(f"\n{blk['namn']}  [{g}]")
        if g != "ALLA":
            print(f"  Klasskoder: {', '.join(blk.get('klasskod', [])) or '-'}")
        print(f"  SS 437 01 02: {TILLAMPNING[till]}")
        for i in blk.get("indata", []):
            print(f"  Indata som behövs: {i['namn']} ({i['text']})")
        for r in bygg_rader(blk["punkter"], blk["namn"], rid, {}, None):
            rubrik = f"  {r['id']:<15} [{r['status']} · {r['hantering']}]"
            print("\n" + rubrik)
            for rad in textwrap.wrap(r["text"], 96):
                print("      " + rad)
            detalj = []
            if r["antal_regel"]:
                detalj.append(f"antal: {r['antal_regel']}")
            if r["hojd_mm"] != "":
                detalj.append(f"höjd: {r['hojd_mm']} mm över golv")
            if r["symbol"]:
                detalj.append(f"symbol: {r['symbol']}")
            detalj.append(f"källa: {r['kalla']}")
            for rad in textwrap.wrap("; ".join(detalj), 96):
                print("      " + rad)
            if r["anm"]:
                for rad in textwrap.wrap("anm: " + r["anm"], 96):
                    print("      " + rad)
    print("\nKällor:")
    for k, t in cl["kallor"].items():
        print(f"  {k}: {t.split('. ')[0]}")
    print(f"\nStatus: " + "; ".join(f"{k} = {t}" for k, t in cl["statusforklaring"].items()))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--modell", help="rumsmodell (JSON)")
    ap.add_argument("--regler", default=str(HERE / "rumsregler.json"))
    ap.add_argument("--krav", default="auto", metavar="FIL",
                    help="projektets krav.json (avslag och kundkrav). Standard: krav.json bredvid --modell om den finns. «ingen» = ingen kravfil")
    ap.add_argument("--ut", help="placeringsfil att skriva (elplans format). Utan --ut skrivs inget, bara rapporten.")
    ap.add_argument("--skriv-over", action="store_true", help="tillåt att skriva över en befintlig --ut-fil")
    ap.add_argument("--ersatt-regler", metavar="REGEL,REGEL",
                    help="uppdatera en befintlig --ut-fil: ta bort objekt med forslag=true och någon av dessa regler och lägg dit "
                         "de nyritade. Övriga objekt, grupper och meta rörs inte. Avbryter utan att skriva om något "
                         "av det som skulle tas bort har grupp")
    ap.add_argument("--param", action="append", default=[], metavar="NYCKEL=VÄRDE",
                    help="åsidosätt en parameter ur modellen i den här körningen")
    ap.add_argument("--ritningsskala", type=float, default=100, help="elplans ritningsskala (standard 100)")
    ap.add_argument("--checklistor", default=str(HERE / "rumschecklistor.json"))
    ap.add_argument("--checklista-csv", metavar="FIL",
                    help="skriv rumschecklistan med full text och källa till en CSV (semikolon, UTF-8 med BOM)")
    ap.add_argument("--visa-checklista", metavar="RUMSTYP",
                    help="skriv en rumstyps hela checklista med full text (t.ex. KOK, KÖK, BAD, VERK eller ALLA). "
                         "Kräver ingen --modell")
    a = ap.parse_args()
    if a.visa_checklista:
        cl, _ = las_checklistor(a.checklistor)
        visa_checklista(cl, las_regler(a.regler, None if a.krav in ("auto", "ingen") else a.krav), a.visa_checklista)
        return
    if not a.modell:
        ap.error("--modell krävs (utom med --visa-checklista)")
    over = {}
    for p in a.param:
        k, _, v = p.partition("=")
        try:
            over[k] = float(v) if "." in v else int(v)
        except ValueError:
            sys.exit(f"Parametern {k} måste vara ett tal, fick '{v}'")
    pl, regler, mod, summering, antal_regel, ej, avvik = kora(a.modell, a.regler, over, a.ritningsskala, None if a.krav == "ingen" else a.krav)
    rapportera(pl, regler, mod, summering, antal_regel, ej, avvik)
    cl, kod_till_grupp = las_checklistor(a.checklistor)
    per_rum = checklista_per_rum(cl, kod_till_grupp, regler, mod, summering)
    skriv_checklista(cl, per_rum)
    if a.checklista_csv:
        skriv_checklista_csv(a.checklista_csv, per_rum, a.skriv_over)
    if a.ersatt_regler:
        if not a.ut:
            sys.exit("\n--ersatt-regler kräver --ut (den befintliga placeringsfilen).")
        ut = Path(a.ut)
        if not ut.exists():
            sys.exit(f"\n--ersatt-regler kräver en befintlig fil, {ut} finns inte.")
        regs = {r.strip() for r in a.ersatt_regler.split(",") if r.strip()}
        okanda = regs - {r["id"] for r in regler["regler"]}
        if okanda:
            sys.exit(f"\nOkända regler: {', '.join(sorted(okanda))}")
        gammal = las(ut)
        ersatts = lambda o: bool(o.get("forslag")) and o.get("regel") in regs
        # Armaturrännan följer armaturernas läge bara när de ritas samtidigt. Två kontroller så att den inte hamnar fel tyst:
        fil_arm = {(o["x"], o["y"], o.get("rot", 0)) for o in gammal["objekt"] if o.get("forslag") and o.get("regel") == "LJUS-INNE"}
        gen_arm = {(o["x"], o["y"], o.get("rot", 0)) for o in pl["objekt"] if o.get("regel") == "LJUS-INNE"}
        if "ARM-RANNA" in regs and "LJUS-INNE" not in regs and fil_arm != gen_arm:
            sys.exit(f"\nAvbröt utan att skriva: armaturerna i {ut.name} ligger inte där generatorn lägger dem "
                     f"({len(fil_arm ^ gen_arm)} lägen skiljer, {len(fil_arm)} i filen, {len(gen_arm)} ur generatorn). Rännan skulle "
                     f"inte följa armaturerna. Kör om armaturerna och rännan tillsammans: --ersatt-regler LJUS-INNE,NOD-OPPEN-YTA,ARM-RANNA")
        if "LJUS-INNE" in regs and "ARM-RANNA" not in regs and any(
                o.get("forslag") and o.get("regel") == "ARM-RANNA" for o in gammal["objekt"]):
            sys.exit(f"\nAvbröt utan att skriva: {ut.name} har armaturrännor från förslaget. Byter du armaturerna ska rännorna "
                     f"följa med, annars ligger de kvar på de gamla lägena. Kör med --ersatt-regler LJUS-INNE,NOD-OPPEN-YTA,ARM-RANNA")
        borta = [o for o in gammal["objekt"] if ersatts(o)]
        med_grupp = [o for o in borta if o.get("grupp")]
        if med_grupp:
            sys.exit(f"\nAvbröt utan att skriva: {len(med_grupp)} av de {len(borta)} objekt som skulle ersättas har fått grupp "
                     f"({', '.join(sorted({o['grupp'] for o in med_grupp}))}). Ta bort gruppen eller ändra reglerna.")
        nya = [o for o in pl["objekt"] if o.get("regel") in regs]
        ny_lista, satt = [], False
        for o in gammal["objekt"]:
            if ersatts(o):
                if not satt:
                    ny_lista.extend(nya)
                    satt = True
                continue
            ny_lista.append(o)
        if not satt:
            ny_lista.extend(nya)
        gammal["objekt"] = ny_lista
        tmp = ut.with_suffix(".tmp")
        tmp.write_text(json.dumps(gammal, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(ut)
        print(f"\nUppdaterade {ut}: tog bort {len(borta)} objekt ({', '.join(sorted(regs))}) och la dit {len(nya)} nya. "
              f"Övriga {len(ny_lista) - len(nya)} objekt, grupper och meta är orörda.")
        return
    if a.ut:
        ut = Path(a.ut)
        if ut.exists() and not a.skriv_over:
            sys.exit(f"\nFilen finns redan och skrevs inte över: {ut}\nAnge --skriv-over, eller välj en annan --ut.")
        ut.parent.mkdir(parents=True, exist_ok=True)
        tmp = ut.with_suffix(".tmp")
        tmp.write_text(json.dumps(pl, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(ut)
        print(f"\nSkrev {len(pl['objekt'])} objekt till {ut}")
    else:
        print("\nIngen --ut angiven: inget skrevs.")


if __name__ == "__main__":
    main()
