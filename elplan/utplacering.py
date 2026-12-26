#!/usr/bin/env python3
"""Utplacering efter regel: var rader, ensamma uttag och takarmaturer ska sitta i planen.

Samma beräkning används av kontrollen (`utplacering_varningar` i elplan.py) och av `elplan.py --placera`,
så en regel kan inte stå i kontrollen utan att gå att verkställa, eller tvärtom. Reglerna i ord:


Riktningar: w är enhetsvektorn från apparaten mot väggen. En väggyta är ett långt streck i underlaget som inte
är inredning eller dörrblad. Dess ände är ett innerhörn om ett vinkelrätt streck går ut i rummet därifrån,
annars en öppning eller ett ytterhörn."""
import math

# Grundvärden i mm när regler.json saknar posten; de gällande värdena kommer därifrån och ur projektet (regler.py).
# Längs väggen: avstand.* från väggytans ände. Ut från väggen: rad.*, dosan innerst, sedan brytarna, uttaget ytterst.
MATT = {"avstand.oppning": 120, "avstand.ytterhorn": 120, "avstand.innerhorn": 150, "avstand.uttag_innerhorn": 250,
        "rad.dosa_ut": 140, "rad.forsta_brytare_ut": 320, "rad.brytare_delning": 100, "rad.till_uttag": 250, "rad.till_uttag_en": 200, "rad.till_staduttag": 130}
YTTERHORN_MM = 500      # ett tvärstreck som går längre än så bort från rummet är en vägg som viker, inte en karm

BRYTARE = ("brytare", "trappbrytare", "tryckknapp", "dimmer", "vaxelbrytare", "kronbrytare", "korsbrytare")
UTTAG = ("uttag1", "uttag_dubbel", "uttag3")
RAD_VAGG_MAX = 400      # radens innersta apparat längre ut än så: väggen bakom är inte säkert funnen, raden lämnas
FLYTT_MAX = 700         # en längre flytt än så tyder på fel vägg och föreslås inte
NARA_ANDE = 700         # en apparat närmare änden än så hör till änden, annars till väggens mitt
FANG_VAGG = 900         # längsta avstånd till väggytan bakom apparaten (en rad går ut från väggen)
UTTAG_VAGG_MAX = 250    # ett uttag längre ut än så sitter på inredning (köksbänk) och flyttas inte
TOL = 35                # mindre avvikelse än så rapporteras inte
KORRIDOR_KVOT = 2.5     # rum som är så här många gånger längre än brett räknas som korridor
LITET_RUM_M2 = 6.0


def ihop_streck(linjer):
    """(H, V) ur `vagglinjer` med streck på samma linje sammanslagna, så att en vägg delad i bitar får sina riktiga ändar."""
    H, V = linjer
    return _ihop(H), _ihop(V)


def _ihop(streck):
    ut = []
    for lage, lo, hi in sorted(streck):
        if ut and abs(ut[-1][0] - lage) < 1 and lo <= ut[-1][2] + 1:
            ut[-1][2] = max(ut[-1][2], hi)
        else:
            ut.append([lage, lo, hi])
    return [tuple(s) for s in ut]


def yta_bakom(o, w, streck, langs_varde=None):
    """Väggytan bakom apparaten i riktningen w: {"lage", "lo", "hi", "d", "lo_typ", "hi_typ"} eller None."""
    H, V = streck
    egna, tvars = (H, V) if w[1] else (V, H)
    tecken = w[1] or w[0]
    ut = o["y"] if w[1] else o["x"]
    langs = langs_varde if langs_varde is not None else (o["x"] if w[1] else o["y"])
    basta = None
    for lage, lo, hi in egna:
        d = (lage - ut) * tecken
        if 0 < d <= FANG_VAGG and lo - 60 <= langs <= hi + 60 and (basta is None or d < basta[0]):
            basta = (d, lage, lo, hi)
    if basta is None:
        return None
    d, lage, lo, hi = basta

    def typ(ande):
        slag = "oppning"
        for l2, a, b in tvars:
            if abs(l2 - ande) > 20:
                continue
            bort = (b - lage) if tecken > 0 else (lage - a)             # hur långt tvärstrecket går bort från rummet
            if a - 5 <= lage <= b + 5 and bort > YTTERHORN_MM:
                slag = "ytterhorn"
            ut_i_rummet = (lage - a) if tecken > 0 else (b - lage)      # hur långt tvärstrecket går från ytan in i rummet
            rorvid = a - 5 <= lage <= b + 5
            if rorvid and ut_i_rummet >= 200:
                return "innerhorn"
        return slag

    return {"lage": lage, "lo": lo, "hi": hi, "d": d, "lo_typ": typ(lo), "hi_typ": typ(hi)}


def _andmatt(yta, langs, M, innerhorn):
    """(önskat läge längs väggen, skäl) mot den närmaste änden, eller None när apparaten inte hör till någon ände."""
    avst_lo, avst_hi = langs - yta["lo"], yta["hi"] - langs
    lo_nara = avst_lo <= avst_hi
    if min(avst_lo, avst_hi) > NARA_ANDE:
        return None
    typ = yta["lo_typ"] if lo_nara else yta["hi_typ"]
    matt = M[innerhorn] if typ == "innerhorn" else M["avstand." + typ]
    namn = {"innerhorn": "innerhörnet", "oppning": "öppningen", "ytterhorn": "ytterhörnet"}[typ]
    mal = yta["lo"] + matt if lo_nara else yta["hi"] - matt
    return mal, f"{matt} mm från {namn}"


def _ordning(medlemmar, w, M):
    """[(apparat, avstånd ut från väggytan)] för en rad med strömbrytare: dosan innerst, uttaget ytterst."""
    ut_av = lambda o: -(o["x"] * w[0] + o["y"] * w[1])
    dosor = [o for o in medlemmar if o["typ"] == "dosa"]
    brytare = sorted((o for o in medlemmar if o["typ"] in BRYTARE), key=ut_av)
    uttag = sorted((o for o in medlemmar if o["typ"] in UTTAG), key=ut_av)
    ovriga = sorted((o for o in medlemmar if o not in dosor and o not in brytare and o not in uttag), key=ut_av)
    plan, nasta = [], M["rad.forsta_brytare_ut"] if dosor or ovriga else 175
    for o in dosor[:1]:
        plan.append((o, M["rad.dosa_ut"]))
    for o in ovriga:
        plan.append((o, M["rad.dosa_ut"] + 35))
    for i, o in enumerate(brytare):
        plan.append((o, nasta))
        nasta += M["rad.brytare_delning"] if i < len(brytare) - 1 else M["rad.till_uttag" if len(brytare) > 1 else "rad.till_uttag_en"]
    for o in uttag:
        if brytare and o["typ"] == "uttag1" and o.get("h") and o.get("h") == brytare[-1].get("h"):    # städuttag i brytarens ram
            ut_brytare = next(a for x, a in plan if x is brytare[-1])
            plan.append((o, ut_brytare + M["rad.till_staduttag"]))
            continue
        plan.append((o, nasta))
        nasta += M["rad.till_uttag"]
    return plan


def forslag(objekt, rader, riktning, streck, rum=(), takarmaturer=(), hoppade=None, matt=None):
    """[{"id", "x", "y", "skal"}] för det som står fel enligt reglerna. objekt: placeringens; rader: vagg_rader(pl);
    riktning(o) -> w eller None. Objekt med `fast`, `last`, `bef`, `dold` eller `bunden` (läget följer en inredning) rörs inte. Nödljus flyttas aldrig (läget
    kommer ur ljusberäkningen). En lista i `hoppade` får de rader regeln inte kunde bedöma, med skälet."""
    M = {**MATT, **(matt or {})}
    ut = {}
    fri = lambda o: not any(o.get(k) for k in ("fast", "last", "bef", "dold", "bunden"))

    def rum_av(x, y):
        for i, post in enumerate(rum):
            k = post.get("kontur") or []
            if len(k) == 4 and k[0] <= x <= k[2] and k[1] <= y <= k[3]:
                return i
        return None

    def satt(o, x, y, skal):
        x, y = round(x), round(y)
        hem = rum_av(o["x"], o["y"])
        if hem is not None and rum_av(x, y) != hem:                      # en flytt ut ur rummet är alltid fel vägg
            return
        if fri(o) and TOL < math.hypot(x - o["x"], y - o["y"]) <= FLYTT_MAX:
            ut[id(o)] = {"id": o.get("id"), "typ": o.get("typ"), "x": x, "y": y, "fran": (round(o["x"]), round(o["y"])), "skal": skal}

    hanterade = set()
    for r in rader:
        m, w = r["medlemmar"], r["vagg"]
        if not any(o["typ"] in BRYTARE for o in m):
            continue
        hanterade.update(id(o) for o in m)
        narmast = min(m, key=lambda o: -(o["x"] * w[0] + o["y"] * w[1]))
        yta = yta_bakom(narmast, w, streck, r["axel"])
        ids = [o.get("id") or o.get("typ") for o in m]
        if not yta or yta["d"] > RAD_VAGG_MAX:
            if hoppade is not None:
                hoppade.append({"rad": ids, "skal": "väggen bakom raden är inte säkert funnen"})
            continue
        mal = _andmatt(yta, r["axel"], M, "avstand.innerhorn")
        axel, skal = mal if mal else (r["axel"], "raden")
        tecken = w[1] or w[0]
        plats = [(o, d, *((axel, yta["lage"] - tecken * d) if w[1] else (yta["lage"] - tecken * d, axel))) for o, d in _ordning(m, w, M)]
        if any(math.hypot(x - o["x"], y - o["y"]) > FLYTT_MAX for o, _, x, y in plats):
            if hoppade is not None:
                hoppade.append({"rad": ids, "skal": f"skulle kräva en flytt längre än {FLYTT_MAX} mm"})
            continue                                                    # hellre ingen flytt än en halv rad
        for o, d, x, y in plats:
            satt(o, x, y, f"rad vid brytare: {skal}; dosan innerst, {d} mm ut från väggen")

    # ensamma uttag: vid änden på fast mått, annars mitt på väggen (flera på samma vägg delar den jämnt)
    pa_vagg = {}
    for o in objekt:
        if o.get("typ") not in UTTAG or id(o) in hanterade or o.get("dold") or o.get("bef"):
            continue
        w = riktning(o)
        yta = yta_bakom(o, w, streck) if w else None
        if not yta or yta["d"] > UTTAG_VAGG_MAX:
            continue
        langs = o["x"] if w[1] else o["y"]
        mal = _andmatt(yta, langs, M, "avstand.uttag_innerhorn")
        if mal:
            satt(o, *((mal[0], o["y"]) if w[1] else (o["x"], mal[0])), "uttag: " + mal[1])
        else:
            pa_vagg.setdefault((w, round(yta["lage"]), round(yta["lo"]), round(yta["hi"])), []).append((langs, o))
    for (w, _, lo, hi), lista in pa_vagg.items():
        lista.sort(key=lambda t: t[0])
        for i, (_, o) in enumerate(lista):
            v = lo + (hi - lo) * (i + 0.5) / len(lista)
            satt(o, *((v, o["y"]) if w[1] else (o["x"], v)), "uttag på öppen vägg: mitt på väggen" if len(lista) == 1 else "uttag på öppen vägg: jämnt fördelade")

    # takarmaturer: korridor på mittlinjen med jämn delning; en ensam armatur i ett litet rum mitt i rummet
    for post in rum:
        k = post.get("kontur") or []
        if len(k) != 4:
            continue
        x0, y0, x1, y1 = k
        b, h = x1 - x0, y1 - y0
        inne = [o for o in objekt if o.get("typ") in takarmaturer and o.get("typ") != "nodbel" and x0 < o["x"] < x1 and y0 < o["y"] < y1]
        if not inne or not b or not h:
            continue
        namn = str(post.get("namn") or "").lower()
        korridor = ("korridor" in namn or "passage" in namn or "hall" in namn) and "allrum" not in namn and "kök" not in namn
        if korridor and max(b, h) / min(b, h) >= KORRIDOR_KVOT:
            langs_x = b > h
            for typ in sorted({o["typ"] for o in inne}):                # varje armaturtyp har sin egen delning
                serie = sorted((o for o in inne if o["typ"] == typ), key=lambda o: o["x"] if langs_x else o["y"])
                for i, o in enumerate(serie):
                    v = (x0 if langs_x else y0) + max(b, h) * (i + 0.5) / len(serie)
                    satt(o, *((v, (y0 + y1) / 2) if langs_x else ((x0 + x1) / 2, v)), f"korridor {post.get('namn')}: mittlinjen, jämn delning")
        elif len(inne) == 1 and b * h / 1e6 <= LITET_RUM_M2:
            satt(inne[0], (x0 + x1) / 2, (y0 + y1) / 2, f"{post.get('namn')}: armaturen mitt i rummet")
    return list(ut.values())
