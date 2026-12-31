#!/usr/bin/env python3
"""Underlagsbevakning: vad har arkitekten ändrat, och vad betyder det för elanläggningen?

lage() läser av underlaget (dörrbågar, väggar, rumsnamn, takhöjd, dörrhöjder) till en liten ögonblicksbild som sparas. När ett
nytt underlag kommit jämför jamfor() två bilder. atgarder() flyttar det som har en tydlig koppling (larmlampan mitt över
dörren, knappar vid karmen, apparater på en flyttad vägg, takapparater vid ny takhöjd) och ställer frågor om resten.
Allt i ritningens mm. Inget sparas här.
"""
import copy
import math
import re

OVER_DORR = 150
VID_DORR = 900           # så nära en dörr hör apparaten till den
PA_VAGG = 220            # så nära en väggyta sitter apparaten på den
VAGG_FLYTT = 1500        # längre än så räknas väggen som borttagen
VAGG_TJOCK = 400         # två ytor så nära varandra hör till samma vägg
RAD = 250                # apparater så nära en brytare som följer dörren sitter i samma rad
LIKA_NARA = 200          # skiljer det mindre mellan två dörrar är det en fråga
FOLJER_DORR = ("brytare", "vaxelbrytare", "trappbrytare", "dimmer", "tryckknapp", "tryckknapp4", "nodsignal_aterstall", "nodsignal_knapp")
LAMPOR = ("nodsignal_lampa",)
ANDRAT_INTILL = 300      # en apparat så nära ett ändrat streck, som inte flyttats, frågas om


def _bage(p):
    (x1, y1), (x2, y2), (x3, y3) = p[0], p[len(p) // 2], p[-1]
    d = 2 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    if abs(d) < 1:
        return None
    q = lambda x, y: x * x + y * y
    cx = (q(x1, y1) * (y2 - y3) + q(x2, y2) * (y3 - y1) + q(x3, y3) * (y1 - y2)) / d
    cy = (q(x1, y1) * (x3 - x2) + q(x2, y2) * (x1 - x3) + q(x3, y3) * (x2 - x1)) / d
    r = math.hypot(x1 - cx, y1 - cy)
    if not 500 < r < 1600 or any(abs(math.hypot(x - cx, y - cy) - r) > .02 * r for x, y in p):
        return None
    return cx, cy, r, (x2, y2)


def lage(bak, cfg):
    """Ögonblicksbild av underlaget: {dorrar, vaggar, rum, takhojd}."""
    linjer, bagar = [], []
    for f in bak.get("figurer") or []:
        p = f.get("p") or []
        for a, b in zip(p, p[1:] + (p[:1] if f.get("c") else [])):
            if abs(a[1] - b[1]) < 5 and abs(a[0] - b[0]) >= 250:
                linjer.append(["H", round(a[1]), round(min(a[0], b[0])), round(max(a[0], b[0]))])
            elif abs(a[0] - b[0]) < 5 and abs(a[1] - b[1]) >= 250:
                linjer.append(["V", round(a[0]), round(min(a[1], b[1])), round(max(a[1], b[1]))])
        if len(p) >= 6 and (g := _bage(p)):
            bagar.append((g, p[0], p[-1]))
    typer = cfg.get("dorrtyper") or {}
    monster = cfg.get("dorr_monster") or r">?F?D\d{1,2}"
    ord_ = [t for t in bak.get("texter") or [] if re.fullmatch(monster, str(t.get("t")))]
    dorrar = []
    for (cx, cy, r, mitt), a, b in bagar:
        def bladet(e):          # det ritade dörrbladet går från gångjärnet till den öppna änden
            return any(math.hypot(q[0] - cx, q[1] - cy) < 90 and math.hypot(s[0] - e[0], s[1] - e[1]) < 90
                       for f in bak.get("figurer") or [] if len(f.get("p") or []) < 6
                       for q, s in ((u, v) for u in f["p"] for v in f["p"]))
        stangd = b if bladet(a) and not bladet(b) else a if bladet(b) and not bladet(a) else None
        nara = sorted(ord_, key=lambda t: math.hypot(t["x"] - mitt[0], t["y"] - mitt[1]))
        bet = nara[0]["t"].lstrip(">") if nara and math.hypot(nara[0]["x"] - mitt[0], nara[0]["y"] - mitt[1]) < 1100 else None
        t = typer.get(bet) or {}
        karm = stangd or (a if abs(a[0] - cx) < abs(a[1] - cy) else b)
        dorrar.append({"bet": bet, "gang": [round(cx), round(cy)], "karm": [round(karm[0]), round(karm[1])],
                       "mitt": [round((cx + karm[0]) / 2), round((cy + karm[1]) / 2)], "bredd": round(r),
                       "hojd": t.get("hojd") or t.get("matt_hojd"), "saker": bool(stangd)})
    rum = [{"namn": t["t"], "x": round(t["x"]), "y": round(t["y"])} for t in bak.get("texter") or []
           if re.fullmatch(r"[A-ZÅÄÖ][A-ZÅÄÖ /.-]{1,}", str(t.get("t"))) and not re.fullmatch(monster, str(t.get("t")))]
    return {"dorrar": dorrar, "vaggar": sorted(map(list, {tuple(v) for v in linjer})), "rum": rum,
            "takhojd": (cfg.get("arbetsmodell") or {}).get("takhojd"),
            "takhojder": {k: v for k, v in (cfg.get("takhojder") or {}).items() if k != "kalla"}}


def _par(gamla, nya, punkt, inom):
    """[(gammal, ny)] efter närmaste läge, och det som blev över på var sida."""
    kand = sorted((math.dist(punkt(a), punkt(b)), i, j) for i, a in enumerate(gamla) for j, b in enumerate(nya))
    ti, tj, par = set(), set(), []
    for d, i, j in kand:
        if d <= inom and i not in ti and j not in tj:
            ti.add(i), tj.add(j), par.append((gamla[i], nya[j]))
    return par, [a for i, a in enumerate(gamla) if i not in ti], [b for j, b in enumerate(nya) if j not in tj]


def jamfor(f, n):
    """{dorrar: {flyttade, andrade, borta, nya}, vaggar: {borta, nya}, rum: {borta, nya}, takhojd: (före, nu) | None}."""
    par, borta, nya = _par(f["dorrar"], n["dorrar"], lambda d: d["mitt"], 1500)
    flyttade = [(a, b) for a, b in par if math.dist(a["mitt"], b["mitt"]) > 20]
    andrade = [(a, b) for a, b in par if (a["bet"], a["hojd"]) != (b["bet"], b["hojd"]) or abs(a["bredd"] - b["bredd"]) > 20]
    finns = lambda v, alla: any(w[0] == v[0] and abs(w[1] - v[1]) <= 10 and min(w[3], v[3]) - max(w[2], v[2]) > 100 for w in alla)
    rp, rb, rn = _par(f["rum"], n["rum"], lambda r: (r["x"], r["y"]), 2500)
    return {"dorrar": {"flyttade": flyttade, "andrade": andrade, "borta": borta, "nya": nya},
            "vaggar": {"borta": [v for v in f["vaggar"] if not finns(v, n["vaggar"])],
                       "nya": [v for v in n["vaggar"] if not finns(v, f["vaggar"])]},
            "rum": {"borta": rb, "nya": rn, "bytta": [(a, b) for a, b in rp if a["namn"] != b["namn"]]},
            "takhojd": (f["takhojd"], n["takhojd"]) if f["takhojd"] != n["takhojd"] else None,
            "takhojder": {k: (f.get("takhojder", {}).get(k), n.get("takhojder", {}).get(k)) for k in set(f.get("takhojder", {})) | set(n.get("takhojder", {}))
                          if f.get("takhojder", {}).get(k) != n.get("takhojder", {}).get(k)}}


def andrat(j):
    return bool(any(j["dorrar"].values()) or any(j["vaggar"].values()) or any(j["rum"].values()) or j["takhojd"] or j["takhojder"])


def misstankt(j, fore):
    """Skäl att inte flytta något: så mycket är annorlunda att origo eller skala troligen är fel."""
    d, v = j["dorrar"], j["vaggar"]
    if fore["vaggar"] and len(v["borta"]) > .3 * len(fore["vaggar"]):
        return f"{len(v['borta'])} av {len(fore['vaggar'])} väggytor hittas inte igen"
    if len(fore["dorrar"]) > 3 and len(d["flyttade"]) + len(d["borta"]) > .5 * len(fore["dorrar"]):
        return f"{len(d['flyttade'])} dörrar har flyttats och {len(d['borta'])} försvunnit av {len(fore['dorrar'])}"
    return None


def _olika(fore, nu):
    """De bitar av raka streck som finns i bara det ena underlaget: [(H eller V, läge, från, till)]. Tål 10 mm ritningsbrus."""
    ut = []
    for a, b in ((fore, nu), (nu, fore)):
        for r, c, lo, hi in a:
            bitar = [(lo, hi)]
            for r2, c2, lo2, hi2 in b:
                if r2 == r and abs(c2 - c) <= 10:
                    bitar = [(s, t) for f, g in bitar for s, t in ((f, min(g, lo2)), (max(f, hi2), g)) if t - s > 10]
            ut += [(r, c, f, g) for f, g in bitar]
    return ut


def _intill(o, strack):
    r, c, lo, hi = strack
    langs, tvars = (o["x"], o["y"]) if r == "H" else (o["y"], o["x"])
    return math.hypot(max(lo - langs, 0, langs - hi), tvars - c) <= ANDRAT_INTILL


def _med_dorren(p, a, b):
    """Punkten p flyttad med dörren a → b: samma avstånd från karmen (eller gångjärnet) längs bladet, så att den speglas när
    dörren hängs om, och samma läge tvärs väggen. None om dörren vridits till en annan vägg."""
    def rikt(d):
        dx, dy = d["karm"][0] - d["gang"][0], d["karm"][1] - d["gang"][1]
        n = math.hypot(dx, dy) or 1
        return dx / n, dy / n
    ua, ub = rikt(a), rikt(b)
    if abs(ua[0] * ub[0] + ua[1] * ub[1]) < .9:
        return None
    k = min(("karm", "gang"), key=lambda k: math.dist(p, a[k]))
    dx, dy = p[0] - a[k][0], p[1] - a[k][1]
    langs = dx * ua[0] + dy * ua[1]
    return (b[k][0] + langs * ub[0] + dx - langs * ua[0], b[k][1] + langs * ub[1] + dy - langs * ua[1])


def _bakom_vagg(dorr, ny, vaggar):
    """Går det en vägg mellan karmen och den nya platsen (ett hörn närmare karmen än apparaten ska sitta)?"""
    karm = dorr["karm"]
    i = 0 if abs(karm[0] - dorr["gang"][0]) > abs(karm[1] - dorr["gang"][1]) else 1      # bladets riktning
    for r, c, lo, hi in vaggar:
        if r == ("V" if i == 0 else "H") and min(karm[i], ny[i]) + 1 < c < max(karm[i], ny[i]) - 1 and lo <= ny[1 - i] <= hi:
            return True
    return False


def _vaggflytt(v, borta, nya):
    """(hur långt väggytan v flyttats, None) eller (None, frågans slut). En yta paras bara med en yta med samma utsträckning,
    och väggens två ytor i samma ordning före och efter."""
    lika = lambda w: w[0] == v[0] and abs(w[2] - v[2]) <= 50 and abs(w[3] - v[3]) <= 50
    g = sorted({w[1] for w in borta if lika(w) and abs(w[1] - v[1]) <= VAGG_TJOCK})
    n = sorted({w[1] for w in nya if lika(w) and abs(w[1] - v[1]) <= VAGG_FLYTT})
    if not n:
        return None, "finns inte längre, eller har ändrat längd. Var ska den sitta?"
    if len(n) != len(g):
        return None, "har ändrats så att den nya platsen inte går att avgöra. Var ska den sitta?"
    return n[g.index(v[1])] - v[1], None


def _vagg_under(o, vaggar):
    """Väggytan apparaten sitter på: den närmaste som täcker den."""
    k = [(abs((o["y"] if v[0] == "H" else o["x"]) - v[1]), v) for v in vaggar
         if v[2] - 50 <= (o["x"] if v[0] == "H" else o["y"]) <= v[3] + 50
         and ("rot" not in o or o["rot"] % 90 or (v[0] == "H") == (o["rot"] % 180 == 0))]     # vridningen säger vilken vägg
    d, v = min(k, default=(None, None))
    return v if v is not None and d <= PA_VAGG else None


def _ihop(gjort):
    """Samma åtgärd på flera apparater blir en rad."""
    grupper = {}
    for rad in gjort:
        vem, vad = rad.split(") ", 1)
        grupper.setdefault(vad, []).append(vem + ")")
    return [f"{v[0]} {vad}" if len(v) == 1 else f"{len(v)} apparater ({', '.join(x.split(' ')[0] for x in v[:4])}{' …' if len(v) > 4 else ''}) {vad}"
            for vad, v in grupper.items()]


def atgarder(pl, fore, nu, hojder=None, over_dorr=OVER_DORR):
    """(ny placering, [åtgärder], [frågor]). pl ändras inte."""
    j, ut = jamfor(fore, nu), copy.deepcopy(pl)
    hojder = hojder or (pl.get("meta") or {}).get("hojder") or {}
    gjort, fragor, flytt, klara = [], [], {}, set()
    obj = [o for o in ut.get("objekt") or [] if "x" in o and not o.get("bef") and not o.get("dold")]
    namn = lambda o: f"{o.get('id') or o['typ']} ({o['typ']})"

    def satt(o, x, y, varfor):
        if (round(x), round(y)) != (round(o["x"]), round(o["y"])):
            flytt[id(o)] = ((o["x"], o["y"]), (round(x), round(y)))
            gjort.append(f"{namn(o)} flyttad {round(x - o['x'])} mm i x och {round(y - o['y'])} mm i y: {varfor}.")
            o["x"], o["y"] = round(x), round(y)
        klara.add(id(o))

    def hojd(o, h, varfor):
        gammal = o.get("h") or hojder.get(o["typ"])
        if h and h != gammal:
            o["h"] = h
            gjort.append(f"{namn(o)} höjd {gammal} → {h} mm: {varfor}.")

    # Varje apparat hör till en enda dörr, den närmaste av alla (också de oförändrade). Bara om just den ändrats följer den med.
    dorrpar, _, _ = _par(fore["dorrar"], nu["dorrar"], lambda d: d["mitt"], 1500)
    nytt = {id(a): b for a, b in dorrpar}
    andrad = lambda a: id(a) in nytt and (math.dist(a["mitt"], nytt[id(a)]["mitt"]) > 20 or math.dist(a["karm"], nytt[id(a)]["karm"]) > 20 or a["hojd"] != nytt[id(a)]["hojd"] or abs(a["bredd"] - nytt[id(a)]["bredd"]) > 20)
    foljt = []                # [(gammalt läge, dörr före, dörr efter)] för det som följt en dörr
    for o in obj:
        if o["typ"] not in LAMPOR + FOLJER_DORR:
            continue
        lampa = o["typ"] in LAMPOR
        avst = sorted(((math.dist((o["x"], o["y"]), d["mitt"]) if lampa else min(math.dist((o["x"], o["y"]), d[k]) for k in ("gang", "karm")), i)
                       for i, d in enumerate(fore["dorrar"])))
        if not avst or avst[0][0] > (VID_DORR if lampa else VID_DORR + 300):
            continue
        a = fore["dorrar"][avst[0][1]]
        if len(avst) > 1 and avst[1][0] - avst[0][0] < LIKA_NARA and (andrad(a) or andrad(fore["dorrar"][avst[1][1]])):
            fragor.append(f"{namn(o)} ligger lika nära två dörrar, och en av dem har ändrats. Vilken dörr hör den till?")
            klara.add(id(o))
            continue
        if not andrad(a):
            klara.add(id(o)) if id(a) in nytt else None
            continue
        if id(a) not in nytt:
            continue
        b = nytt[id(a)]
        flyttad, ny_hojd = math.dist(a["mitt"], b["mitt"]) > 20 or math.dist(a["karm"], b["karm"]) > 20, a["hojd"] != b["hojd"]
        bet = b["bet"] or "utan beteckning"
        if lampa:
            satt(o, o["x"] + b["mitt"][0] - a["mitt"][0], o["y"] + b["mitt"][1] - a["mitt"][1], f"dörr {bet} har flyttats och lampan sitter mitt över den")
            if b["hojd"]:
                hojd(o, b["hojd"] + over_dorr, f"{over_dorr} mm över dörr {bet} ({b['hojd']} mm)")
            elif ny_hojd:
                fragor.append(f"{namn(o)}: höjden på dörr {bet} saknas. Vilken är den?")
        elif flyttad:
            gammalt = (o["x"], o["y"])
            ny = _med_dorren(gammalt, a, b)
            if ny is None:
                fragor.append(f"{namn(o)}: dörr {bet} sitter nu på en annan vägg. Var ska den sitta?")
                klara.add(id(o))
                continue
            if _bakom_vagg(b, ny, nu["vaggar"]):
                fragor.append(f"{namn(o)}: det finns ingen plats vid karmen på dörr {bet}, en vägg är i vägen. Var ska den sitta?")
                klara.add(id(o))
                foljt.append((gammalt, a, b))
                continue
            satt(o, *ny, f"den sitter vid karmen på dörr {bet}, som har flyttats")
            foljt.append((gammalt, a, b))
    for gammalt, a, b in foljt:            # resten av raden (uttag och dosor i samma ram) går samma väg
        for o in obj:
            if id(o) not in klara and o["typ"] not in ("moln", "text") and math.dist((o["x"], o["y"]), gammalt) <= RAD and (ny := _med_dorren((o["x"], o["y"]), a, b)):
                foljt.append(((o["x"], o["y"]), a, b))
                if _bakom_vagg(b, ny, nu["vaggar"]):
                    fragor.append(f"{namn(o)} sitter i samma rad vid dörr {b['bet'] or 'utan beteckning'}, och får inte plats vid karmen. Var ska den sitta?")
                    klara.add(id(o))
                    continue
                satt(o, *ny, f"den sitter i samma rad som en brytare vid dörr {b['bet'] or 'utan beteckning'}")
    for a, b in dorrpar:
        if abs(a["bredd"] - b["bredd"]) > 20:
            fragor.append(f"Dörr {b['bet'] or 'utan beteckning'} har ändrat bredd från {a['bredd']} till {b['bredd']} mm. Stämmer utrustningen runt den?")
    for d in j["dorrar"]["borta"]:
        rumsnamn = min(fore["rum"], key=lambda r: math.dist((r["x"], r["y"]), d["mitt"]), default=None)
        var = f"vid x {d['mitt'][0]}, y {d['mitt'][1]}" + (f", närmast {rumsnamn['namn']}" if rumsnamn else "")
        vid = [namn(o) for o in obj if o["typ"] in FOLJER_DORR + LAMPOR and math.dist((o["x"], o["y"]), d["mitt"]) <= VID_DORR + 300]
        fragor.append(f"Dörren {d['bet'] or 'utan beteckning'} {var} finns inte längre. " + (f"Vad händer med {', '.join(vid)}?" if vid else "Påverkar det något?"))
    for d in j["dorrar"]["nya"]:
        fragor.append(f"Ny dörr {d['bet'] or 'utan beteckning'} vid x {d['mitt'][0]}, y {d['mitt'][1]} ({d['bredd']} mm). Ska den ha brytare, larm eller skylt?")

    borta = {tuple(v) for v in j["vaggar"]["borta"]}
    for o in obj:
        if id(o) in klara or o["typ"].startswith("vaning_") or (v := _vagg_under(o, fore["vaggar"])) is None or tuple(v) not in borta:
            continue
        i = 1 if v[0] == "H" else 0
        d, varfor = _vaggflytt(v, j["vaggar"]["borta"], j["vaggar"]["nya"])
        if d is None:
            fragor.append(f"Väggen bakom {namn(o)} {varfor}")
        else:
            q = [o["x"], o["y"]]
            q[i] += d
            satt(o, q[0], q[1], f"väggen den sitter på har flyttats {d} mm")

    if j["takhojd"]:
        f, n = j["takhojd"]
        for o in obj:
            h = o.get("h") or hojder.get(o["typ"])
            if f and n and h == f:
                hojd(o, n, f"takhöjden har ändrats från {f} till {n} mm")
            elif n and h and h > n:
                fragor.append(f"{namn(o)} sitter på {h} mm, över nya takhöjden {n} mm. Vilken höjd ska den ha?")
        fragor.append(f"Takhöjden har ändrats från {f} till {n} mm. Ljusberäkningen behöver göras om.")
    for r in j["rum"]["borta"]:
        fragor.append(f"Rumsnamnet {r['namn']} finns inte längre vid x {r['x']}, y {r['y']}. Har rummet bytt användning?")
    for r in j["rum"]["nya"]:
        fragor.append(f"Nytt rumsnamn {r['namn']} vid x {r['x']}, y {r['y']}. Vad ska rummet innehålla?")

    for a, b in j["rum"]["bytta"]:
        fragor.append(f"Rummet {a['namn']} heter nu {b['namn']}. Vad ska det innehålla?")

    for k, (f, n) in sorted(j["takhojder"].items()):
        fragor.append(f"Takhöjden «{k}» har ändrats från {f} till {n}. Vilka apparater och vilken ljusberäkning påverkas?")

    olika = _olika(fore["vaggar"], nu["vaggar"])
    kvar = [o for o in obj if id(o) not in klara and o["typ"] not in ("central", "mediacentral") and any(_intill(o, s) for s in olika)]
    if kvar:
        if any(o["typ"].startswith("vaning_") for o in kvar):     # ett schakt flyttas på alla plan samtidigt, aldrig på ett
            fragor.append("Underlaget har ändrats vid ett schakt. Har det flyttats? Följderna räknas med schaktflytt.py.")
        fragor.append(f"Underlaget har ändrats intill {', '.join(o.get('id') or o['typ'] for o in kvar)}, som inte har flyttats. Sitter de rätt? "
                      "Var ett fönster flyttat: inget vägguttag under fönstret, och fönsterlampan mitt över det.")
        vid_fonster = [o for o in kvar if str(((o.get("skal") or {}).get("finns") or [""])[0]).startswith("fönster:")]
        if vid_fonster:      # lagda för ett fönsters skull (rumsmodellens skäl): fråga om just dem
            fragor.append(f"{', '.join(o.get('id') or o['typ'] for o in vid_fonster)} är lagda för ett fönster och strecken intill har ändrats. Sitter de fortfarande mitt över fönstret?")

    ledningar = []          # en ledning vars ände satt i en flyttad apparat följer med i änden och behöver ses över
    for o in ut.get("objekt") or []:
        if not o.get("pts"):
            continue
        for k in (0, -1):
            for gammal, ny in flytt.values():
                if math.dist(o["pts"][k], gammal) <= 200:
                    o["pts"][k] = [o["pts"][k][0] + ny[0] - gammal[0], o["pts"][k][1] + ny[1] - gammal[1]]
                    ledningar.append(o.get("id") or o["typ"])
                    break
    if ledningar:
        fragor.append(f"Kontrollera dragningen för {', '.join(dict.fromkeys(ledningar))}: änden har följt med, sträckan är inte omritad.")
    return ut, _ihop(gjort), fragor
