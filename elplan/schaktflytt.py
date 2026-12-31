"""Vad händer om ett schakt flyttas? 
Med på varje plan: våningspilarna med schaktets namn, de dolda ställföreträdarna, de handsatta brytpunkterna och kabeländarna vid dem. Schaktet känns
inte igen i arkitektens ritning: flytten anges för hand. Centraler flyttas inte."""
import collections
import copy
import math
import sys
from pathlib import Path

import elplan

VID_PILEN = 500      # en ställföreträdare så nära pilen står i schaktet
I_PILEN = 50         # en ledning utan koppling vars ände är så nära pilen går i schaktet
NARA_SCHAKT = 500    # ett annat schaktnamn så nära kan vara samma fysiska schakt


def flytta(pl, namn, dx, dy):
    """(ny placering, [att se över]). pl ändras inte."""
    ut, se = copy.deepcopy(pl), []
    pilar = [o for o in ut["objekt"] if o.get("typ") in elplan.VANING_TYPER and not o.get("bef")]
    egna = [(o["x"], o["y"]) for o in pilar if str(o.get("koppling") or "").strip() in namn]
    if not egna:
        return ut, se
    nara = lambda p, inom: any(math.dist(p, q) <= inom for q in egna)
    alla = [(str(p.get("koppling") or "").strip(), (p["x"], p["y"])) for p in pilar]
    narmast = lambda o: min(alla, key=lambda a: math.dist((o["x"], o["y"]), a[1]))[0] in namn
    andra = sorted({str(o.get("koppling")) for o in pilar if str(o.get("koppling") or "").strip() not in namn and nara((o["x"], o["y"]), NARA_SCHAKT)})
    if andra:
        se.append(f"schaktet «{', '.join(andra)}» ligger inom {NARA_SCHAKT} mm och har inte flyttats. Är det samma fysiska schakt?")
    for o in ut["objekt"]:
        pts = o.get("pts")
        if pts and len(pts) >= 2 and not o.get("bef") and o.get("typ") == "kabelstege" and all(nara(p, VID_PILEN) for p in pts):
            o["pts"] = [[p[0] + dx, p[1] + dy] for p in pts]          # den lodräta stegen i schaktet flyttas hel
        elif pts and len(pts) >= 2 and not o.get("bef"):
            eget = str(o.get("koppling") or "").strip()
            for k, k2 in ((0, 1), (-1, -2)):
                if not (nara(pts[k], VID_PILEN) if eget in namn or o.get("typ") == "kabelstege" else not eget and nara(pts[k], I_PILEN)):
                    continue
                if o.get("typ") == "kabelstege":
                    se.append(f"{o.get('id') or 'kabelstegen'} slutar vid schaktet och har inte flyttats. Ska den följa med?")
                    continue
                p, q = list(pts[k]), list(pts[k2])
                ny = [p[0] + dx, p[1] + dy]
                axel = 0 if abs(p[0] - q[0]) < 1 else 1 if abs(p[1] - q[1]) < 1 else None     # sista biten lodrät eller vågrät
                pts[k] = ny
                if axel is not None and (dx, dy)[axel]:       # en rak sista bit förblir rak: knäcken följer med
                    q[axel] = ny[axel]
                    if len(pts) > 2:
                        pts[k2] = q
                    else:
                        pts.insert(1 if k == 0 else -1, [q[0], ny[1]] if axel == 0 else [ny[0], q[1]])
                if o.get("fast"):
                    se.append(f"{o.get('id') or o['typ']} är dragen för hand: bara änden har flyttats, se över dragningen.")
        elif "x" in o and (o in pilar and str(o.get("koppling") or "").strip() in namn or o.get("dold") and nara((o["x"], o["y"]), VID_PILEN) and narmast(o)):
            o["x"], o["y"] = o["x"] + dx, o["y"] + dy
    for strackor in ((ut.get("meta") or {}).get("dragning") or {}).values():      # handsatta brytpunkter vid schaktet
        for s in strackor if isinstance(strackor, list) else []:
            s["via"] = [[p[0] + dx, p[1] + dy] if nara(p, VID_PILEN) else p for p in s.get("via") or []]
            if not s["via"]:
                del s["via"]
    return ut, se


def kabellistor(projekt, placeringar):
    """{plan: rader} där varje plan räknas mot de andra planens placeringar så som de står i `placeringar`."""
    riktig = elplan._syskonprojekt
    ut = {}
    try:
        for namn, cfg in projekt.items():
            elplan.satt_projekt(cfg)
            elplan._syskonprojekt = _med_filnamn(projekt, placeringar, namn)
            ut[namn] = elplan.kabellista(placeringar[namn])
    finally:
        elplan._syskonprojekt = riktig
    return ut


def _med_filnamn(projekt, placeringar, egen):
    lista = [(c.get("_filnamn") or f"{n}.json", c, placeringar[n]) for n, c in projekt.items() if n != egen]
    return lambda: lista


def las(mapp):
    """({plan: projektinställningar}, {plan: placering}) för uppdragets ritningar."""
    projekt, placeringar = {}, {}
    for f in sorted(Path(mapp).glob("elplan_projekt*.json")):
        elplan.oppna_projekt(str(f.resolve()), spara_senaste=False)
        n = (elplan.CFG.get("arbetsmodell") or {}).get("vaning") or f.stem
        if n in projekt:      # två planfiler med samma våningsnamn får inte skriva över varandra
            n = f"{n} ({f.stem})"
        projekt[n] = dict(elplan.las_projektfil(f.resolve()), _id=elplan.CFG.get("_id"), _filnamn=f.name)
        placeringar[n] = elplan.las_placering()
    return projekt, placeringar


def jamfor(fore, efter):
    """(ändrade [(plan, grupp, från, till, före m, efter m)], antal oförändrade). Raderna paras på plan, grupp, från och till."""
    andrade, lika = [], 0
    for plan, rader in fore.items():
        nya = collections.defaultdict(list)
        for r in efter.get(plan, []):
            nya[(r["grupp"], r["fran"], r["till"])].append(r)
        for r in rader:
            k = (r["grupp"], r["fran"], r["till"])
            n = nya[k].pop(0) if nya[k] else None
            if n is None or n["langd_m"] != r["langd_m"]:
                andrade.append((plan, *k, r["langd_m"], n["langd_m"] if n else "borta"))
            else:
                lika += 1
        andrade += [(plan, *k, "ny", r["langd_m"]) for k, v in nya.items() for r in v]
    return andrade, lika


def prova(mapp, namn, dx, dy):
    """Allt om en tänkt flytt: {andrade, lika, se, summa {kabeltyp: (före m, efter m)}, langsta [(plan, grupp, före m, efter m)]}."""
    projekt, fore = las(mapp)
    efter, se = {}, []
    for n, pl in fore.items():
        efter[n], s = flytta(pl, namn, dx, dy)
        se += [f"{n}: {x}" for x in s]
    a, b = kabellistor(projekt, fore), kabellistor(projekt, efter)
    andrade, lika = jamfor(a, b)
    summa = {}
    for i, lista in enumerate((a, b)):
        for rader in lista.values():
            for r in rader:
                if isinstance(r["langd_m"], (int, float)):
                    summa.setdefault(r["kabel"] or "typ ej angiven", [0, 0])[i] += r["langd_m"]
    langsta = []
    for n in a:
        x, y = elplan.langsta_vagar(a[n]), elplan.langsta_vagar(b[n])
        for g in sorted(x):
            v = lambda d: round(d[g]["plan"] + d[g]["tillagg"], 1) if g in d and d[g]["komplett"] else None
            if v(x) != v(y):
                langsta.append((n, g, v(x), v(y)))
    finns = [n for n, pl in fore.items() if any(str(o.get("koppling") or "").strip() in namn and o.get("typ") in elplan.VANING_TYPER for o in pl["objekt"])]
    if len(finns) < 2:
        se.append(f"schaktet har våningspilar på {len(finns)} plan ({', '.join(finns) or 'inget'}): längden mellan planen kan inte följas.")
    return {"andrade": andrade, "lika": lika, "se": list(dict.fromkeys(se)), "summa": summa, "langsta": langsta, "plan": finns}


def rapport(r):
    ut = [f"Plan med schaktet: {', '.join(r['plan']) or 'inget'}.",
          f"Kablar: {len(r['andrade'])} får ny längd, {r['lika']} oförändrade."]
    ut += [f"  {p}: {g or '-':5} {fr} → {till}: {a} → {b} m" for p, g, fr, till, a, b in r["andrade"]]
    ut += ["Summa per kabeltyp (bara kablar med längd):"]
    ut += [f"  {k}: {a:.1f} → {b:.1f} m ({b - a:+.1f})" for k, (a, b) in sorted(r["summa"].items()) if abs(b - a) > .05] or ["  oförändrad"]
    if r["langsta"]:
        ut += ["Längsta vägen ändras (kabelberäkningen är inte omräknad):"] + [f"  {p}: grupp {g}: {a} → {b} m" for p, g, a, b in r["langsta"]]
    if r["se"]:
        ut += ["Att svara på eller se över:"] + [f"  - {x}" for x in r["se"]]
    return "\n".join(ut + ["Inget är sparat."])


if __name__ == "__main__":
    dx, dy = (float(v) for v in sys.argv[3].split(","))
    print(rapport(prova(sys.argv[1], {x.strip() for x in sys.argv[2].split(",")}, dx, dy)))
