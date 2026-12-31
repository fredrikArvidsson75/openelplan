"""Vilka kablar bor på kabelstegen, och vad händer när den flyttas? Räknas i minnet, inget sparas.

    python -X utf8 stegar.py <uppdragsmapp>                              stegarna och deras kablar
    python -X utf8 stegar.py <uppdragsmapp> "Plan 2" UB201-01 dx,dy      flytta en vågrät stege i sidled
    python -X utf8 stegar.py <uppdragsmapp> "Plan 2" UB201-01 h=2500     sänk eller höj stegen (mm över golv)
    python -X utf8 stegar.py <uppdragsmapp> "Plan 2" UB201-01 h=2500 3000-5000    bara sträckan mellan de lägena längs stegen

Höjden räknas som en skillnad längs varje kabels väg: på stegen ligger kabeln på stegens höjd, annars på planets kabelhöjd.
Skillnaden läggs på dagens längd ur kabellistan. Dagens kabelräkning ändras inte.

 En kabel bor på stegen när dess
dragning går längs den, inom stegens bredd. Kabeln sitter inte fast: biten på stegen följer med, uttag och armaturer står kvar."""
import copy
import math
import sys

import elplan
import schaktflytt

MARGINAL = 80        # så långt utanför stegens kant räknas en dragning som på stegen
MINST = 500          # kortare följe än så är en korsning eller en avstickare


def strackor(steg):
    """Stegens raka delar: [(axel, läge, från, till)], axel 0 = lodrät i planet (x fast), 1 = vågrät (y fast)."""
    ut = []
    for p, q in zip(steg["pts"], steg["pts"][1:]):
        for a in (0, 1):
            if abs(p[a] - q[a]) <= 5 and abs(p[1 - a] - q[1 - a]) >= MINST:
                ut.append((a, p[a], min(p[1 - a], q[1 - a]), max(p[1 - a], q[1 - a])))
    return ut


def pa_stegen(pts, steg):
    """mm av dragningen `pts` som går längs stegen."""
    halv = float(steg.get("bredd") or 300) / 2 + MARGINAL
    mm = 0
    for p, q in zip(pts, pts[1:]):
        for a, lage, lo, hi in strackor(steg):
            if abs(p[a] - q[a]) <= 5 and abs(p[a] - lage) <= halv:
                mm += max(0, min(hi, max(p[1 - a], q[1 - a])) - max(lo, min(p[1 - a], q[1 - a])))
    return mm


def dragningar(pl):
    """[(namn, punkter)]: gruppernas räknade ledningar och de ritade kablarna."""
    ut = [(g, b) for g, d in elplan.gruppledningar(pl).items() for b in d["seg"]]
    ut += [(o.get("id") or o["typ"], o["pts"]) for o in pl["objekt"] if o.get("typ", "").endswith("kabel") and o.get("pts") and not o.get("bef")]
    return ut


def flyttad_dragning(pts, steg, dx, dy):
    """Dragningen med de bitar som går längs stegen flyttade tvärs. Ändarna sitter i något och står kvar, med en knäck in till stegen."""
    halv = float(steg.get("bredd") or 300) / 2 + MARGINAL
    ny = [list(p) for p in pts]
    for k, (p, q) in enumerate(zip(pts, pts[1:])):
        for a, lage, lo, hi in strackor(steg):
            if abs(p[a] - q[a]) <= 5 and abs(p[a] - lage) <= halv and min(hi, max(p[1 - a], q[1 - a])) - max(lo, min(p[1 - a], q[1 - a])) >= MINST:
                for i in (k, k + 1):
                    ny[i][a] = pts[i][a] + (dx, dy)[a]
    if ny[0] != list(pts[0]):
        ny.insert(0, list(pts[0]))
    if ny[-1] != list(pts[-1]):
        ny.append(list(pts[-1]))
    return ny


GLAPP = 500          # kortare avbrott än så mellan två bitar på stegen går kabeln inte upp eller ner för
SCHAKT = 1e6         # änden i ett schakt: kabeln kommer långt nerifrån (-) eller uppifrån (+), bara ändringen räknas


def hojder(pts, lista, bas):
    """Kabelns höjd bit för bit längs vägen. lista = [(stege, [(från, till, höjd)])]: stegens höjd och ändrade sträckor längs den."""
    bitar = []                                   # (längd, höjd eller None när biten inte går på en stege)
    for p, q in zip(pts, pts[1:]):
        langd = abs(q[0] - p[0]) + abs(q[1] - p[1])
        for steg, andrat in lista:
            halv = float(steg.get("bredd") or 300) / 2 + MARGINAL
            tr = next(((a, lo, hi) for a, lage, lo, hi in strackor(steg) if abs(p[a] - q[a]) <= 5 and abs(p[a] - lage) <= halv
                       and min(hi, max(p[1 - a], q[1 - a])) - max(lo, min(p[1 - a], q[1 - a])) >= MINST), None)
            if not tr:
                continue
            a, _, _ = tr
            u, v = p[1 - a], q[1 - a]
            snitt = sorted({u, v, *(x for f, t, _ in andrat for x in (f, t) if min(u, v) < x < max(u, v))}, reverse=u > v)
            for c, d in zip(snitt, snitt[1:]):
                mitt = (c + d) / 2
                bitar.append((abs(d - c), next((h for f, t, h in andrat if f <= mitt <= t), float(steg["h"]))))
            break
        else:
            bitar.append((langd, None))
    ut, i = [], 0
    while i < len(bitar):
        if bitar[i][1] is not None:
            ut.append(bitar[i][1])
            i += 1
            continue
        j = i
        while j < len(bitar) and bitar[j][1] is None:
            j += 1
        kort = sum(b[0] for b in bitar[i:j]) < GLAPP and (i or j < len(bitar))      # även änden: biten mellan schaktet och stegen
        ut.append((ut[-1] if i else bitar[j][1]) if kort else bas)
        i = j
    return ut


def lodratt(pts, ha, hb, lista, bas):
    """mm lodrät kabel längs vägen, från apparaten på höjden ha till den på hb."""
    v = [ha, *hojder(pts, lista, bas), hb]
    return sum(abs(a - b) for a, b in zip(v, v[1:]))


def vagar(pl, schakthojd):
    """[(rad-id i kabellistan, väg, höjd i början, höjd i slutet)] för grupp- och datakablarna. schakthojd = -SCHAKT eller +SCHAKT."""
    pid = copy.deepcopy(pl)
    elplan.tilldela_id(pid)
    hojd = lambda o: schakthojd if o.get("dold") else elplan.hojd_av(pid, o)
    vand = lambda b, o: b if math.dist(b[0], (o["x"], o["y"])) <= math.dist(b[-1], (o["x"], o["y"])) else b[::-1]
    led, ut = elplan.gruppledningar(pl), []
    for g, k in elplan._kedjor(pid).items():
        ben = (led.get(g) or {}).get("seg") or []
        if len(ben) != len(k["noder"]):
            continue
        fore = k["central"]
        for i, (n, b) in enumerate(zip(k["noder"], ben)):
            if k.get("egen"):
                fore = k["fran"][i]
            ut.append((f"{g}-{i + 1}", vand(b, fore), hojd(fore), hojd(n)))
            fore = n
    karta, s = elplan._symbolkarta(), elplan._rits(pid)
    router = elplan._router(pid, s)
    for o in pid["objekt"]:
        if o.get("typ") in elplan.DATAKABEL_TYPER and not o.get("bef"):
            stativ = elplan.stativ_for(pid, o)[0]
            if not stativ:
                continue
            ben = elplan._ritlinjer({"start": (stativ["x"], stativ["y"]), "anslutning": None, "noder": [o], "central": stativ}, karta, s, router)[0]
            b = vand(ben[0] if ben else [[stativ["x"], stativ["y"]], [o["x"], o["y"]]], stativ)
            ut += [(f"{o.get('id') or 'datauttag'}-{k}", b, hojd(stativ), hojd(o)) for k in range(1, elplan.DATAKABEL_PER_UTTAG + 1)]
    return ut


STEGLANGD = 3000
FASTE_CC = 2000      # ett fäste (takpendel eller väggkonsol) varannan meter


def delar(steg):
    """(meter, antal 3 m-längder, skarvar, fästen) för en ritad stege."""
    mm = sum(math.dist(p, q) for p, q in zip(steg["pts"], steg["pts"][1:]))
    langder = math.ceil((mm - 1) / STEGLANGD)
    return round(mm / 1000, 1), langder, max(0, langder - 1), math.ceil((mm - 1) / FASTE_CC) + 1


def hojdandring(pl, steg_id, h, stracka, schakthojd):
    """({rad-id: mm längre (+) eller kortare (-)}, [att se över]). Rör inget i pl."""
    alla = stegar(pl)
    bas = elplan.kabelhojd(pl)[0]
    if bas is None:
        raise SystemExit("Planets kabelhöjd är inte angiven (meta.kabelhojd), så det finns inget att räkna mot.")
    for o in alla.values():
        o["h"] = o["h"] if o.get("h") not in (None, "") else elplan.hojd_av(pl, o)
    nu = [(o, []) for o in alla.values()]
    nytt = [(o, [] if i != steg_id else [(*(stracka or (-SCHAKT, SCHAKT)), float(h))]) for i, o in alla.items()]
    delta, se = {}, []
    for rad, pts, ha, hb in vagar(pl, schakthojd):
        if not any(pa_stegen(pts, o) >= MINST for o in alla.values()):
            continue
        if None in (ha, hb):
            se.append(f"{rad}: apparatens höjd saknas, inte räknad.")
            continue
        d = lodratt(pts, ha, hb, nytt, bas) - lodratt(pts, ha, hb, nu, bas)
        if d:
            delta[rad] = d
    return delta, se


def prova_hojd(mapp, plan, steg_id, h, stracka=None):
    projekt, fore = schaktflytt.las(mapp)
    elplan.satt_projekt(projekt[plan])
    golv = {p: (c.get("arbetsmodell") or {}).get("golv_mm") for p, c in projekt.items()}
    andra = [g for p, g in golv.items() if p != plan]
    se = []
    if golv[plan] is None or None in andra or (andra and min(andra) < golv[plan] < max(andra)):
        se.append("golvhöjderna säger inte om schaktet kommer nerifrån eller uppifrån: räknat som nerifrån.")
    under = not (andra and None not in andra and golv[plan] is not None and min(andra) > golv[plan])
    delta, mer = hojdandring(fore[plan], steg_id, h, stracka, -SCHAKT if under else SCHAKT)
    rader = {r["id"]: r for r in schaktflytt.kabellistor(projekt, fore)[plan]}
    paslag = 1 + elplan.kabelpaslag(fore[plan]) / 100
    ut = []
    for rad, d in delta.items():
        r = rader.get(rad)
        if not r or r.get("langd_m") is None:
            se.append(f"{rad}: ingen längd i kabellistan i dag.")
            continue
        ut.append((r, r["langd_m"], round(r["langd_m"] + d * paslag / 1000, 1)))
    am = projekt[plan].get("arbetsmodell") or {}
    se += mer
    st = stegar(fore[plan])[steg_id]
    if ritade := sorted({o.get("id") or o["typ"] for o in fore[plan]["objekt"] if o.get("typ", "").endswith("kabel") and o.get("typ") != "datakabel"
                         and o.get("pts") and not o.get("bef") and pa_stegen(o["pts"], st) >= MINST}):
        se.append(f"ritade kablar på stegen vars längd inte räknas om: {', '.join(ritade)}")
    se.append(f"höjder på {plan}: rumshöjd i projektfilen {am.get('takhojd') or 'saknas'}, stegen i dag {stegar(fore[plan])[steg_id].get('h')}, ny {h:g} mm. "
              "Undertakets höjd står inte i projektfilen: kontrollera mot undertaksritningen att stegen får plats.")
    se.append("håltagningar, anslutande stegar, kapning och andra installationer är inte räknade.")
    return ut, len(rader) - len(ut), se


def stegar(pl):
    return {o["id"]: o for o in pl["objekt"] if o.get("typ") == "kabelstege" and not o.get("bef") and not o.get("lodrat") and strackor(o)}


def boende(pl):
    """{stege: {kabel eller grupp: meter på stegen}}."""
    alla, ut = dragningar(pl), {}
    for i, steg in stegar(pl).items():
        har = {}
        for namn, pts in alla:
            if (mm := pa_stegen(pts, steg)) >= MINST:
                har[namn] = har.get(namn, 0) + mm
        ut[i] = {n: round(mm / 1000, 1) for n, mm in sorted(har.items())}
    return ut


def flytta(pl, steg_id, dx, dy):
    """(ny placering, [att se över]): stegen och det som går på den flyttas i sidled. pl ändras inte."""
    ut, se = copy.deepcopy(pl), []
    steg = stegar(pl)[steg_id]
    halv = float(steg.get("bredd") or 300) / 2 + MARGINAL
    delar = strackor(steg)
    pa = lambda p: any(abs(p[a] - lage) <= halv and lo - halv <= p[1 - a] <= hi + halv for a, lage, lo, hi in delar)
    ny = lambda p: [p[0] + dx, p[1] + dy] if pa(p) else list(p)
    for o in ut["objekt"]:
        if o.get("id") == steg_id:
            o["pts"] = [[p[0] + dx, p[1] + dy] for p in o["pts"]]
        elif o.get("typ", "").endswith("kabel") and o.get("pts") and not o.get("bef") and pa_stegen(o["pts"], steg) >= MINST:
            o["pts"] = flyttad_dragning(o["pts"], steg, dx, dy)
            if o.get("fast"):
                se.append(f"{o.get('id') or o['typ']} är dragen för hand: se över dragningen.")
    for delarna in ((ut.get("meta") or {}).get("dragning") or {}).values():
        for s in delarna if isinstance(delarna, list) else []:
            if s.get("via"):
                s["via"] = [ny(p) for p in s["via"]]
    nara = [o.get("id") for o in ut["objekt"] if "x" in o and o.get("typ", "").startswith(("armatur", "lamp", "nod")) and
            any(abs((o["x"], o["y"])[a] - (lage + (dx, dy)[a])) <= halv and lo <= (o["x"], o["y"])[1 - a] <= hi for a, lage, lo, hi in delar)]
    if nara:
        se.append(f"armaturer vid stegens nya läge: {', '.join(x for x in nara[:12] if x)}{' …' if len(nara) > 12 else ''}")
    nytt = next(o for o in ut["objekt"] if o.get("id") == steg_id)
    vilka = lambda p, s: {n for n, pts in dragningar(p) if pa_stegen(pts, s) >= MINST}
    if tappade := sorted(vilka(pl, steg) - vilka(ut, nytt)):
        se.append(f"följde inte med stegen, dra om: {', '.join(tappade)}")
    se.append("höjdändring, kapning, andra installationer och håltagningar är inte räknade.")
    return ut, se


def prova(mapp, plan, steg_id, dx, dy):
    projekt, fore = schaktflytt.las(mapp)
    elplan.satt_projekt(projekt[plan])
    ny, se = flytta(fore[plan], steg_id, dx, dy)
    efter = dict(fore, **{plan: ny})
    a, b = schaktflytt.kabellistor(projekt, fore), schaktflytt.kabellistor(projekt, efter)
    andrade, lika = schaktflytt.jamfor(a, b)
    skift = 2 * sum(abs(float(v)) for v in (dx, dy)) / 1000          # mer än så kan flytten inte förklara: vägvalet har bytt väg
    hopp = sorted({r[3] for r in andrade if isinstance(r[4], float) and isinstance(r[5], float) and abs(r[5] - r[4]) > skift + .1})
    if hopp:
        se.insert(0, f"vägvalet har bytt väg, kontrollera längden till: {', '.join(x.split(' ')[0] for x in hopp)}")
    return andrade, lika, se


def main():
    if len(sys.argv) > 4 and sys.argv[4].startswith("h="):
        stracka = tuple(sorted(float(v) for v in sys.argv[5].split("-"))) if len(sys.argv) > 5 else None
        andrade, lika, se = prova_hojd(sys.argv[1], sys.argv[2], sys.argv[3], float(sys.argv[4][2:]), stracka)
        langre = sum(b > a for _, a, b in andrade)
        print(f"Kablar: {langre} blir längre, {len(andrade) - langre} kortare, {lika} oförändrade. "
              f"Summa {sum(b - a for _, a, b in andrade):+.1f} m.")
        for r, a, b in andrade:
            print(f"  {r['id']:14} {r['fran']} → {r['till']}: {a} → {b} m")
        print("\n".join(["Att se över:"] + [f"  - {x}" for x in se] + ["Inget är sparat."]))
        return
    elif len(sys.argv) > 4:
        andrade, lika, se = prova(sys.argv[1], sys.argv[2], sys.argv[3], *(float(v) for v in sys.argv[4].split(",")))
        print(f"Kablar: {len(andrade)} får ny längd, {lika} oförändrade.")
        for p, g, fr, till, a, b in andrade:
            print(f"  {p}: {g or '-':5} {fr} → {till}: {a} → {b} m")
        print("\n".join(["Att se över:"] + [f"  - {x}" for x in se] + ["Inget är sparat."]))
        return
    projekt, placeringar = schaktflytt.las(sys.argv[1])
    for plan, pl in placeringar.items():
        elplan.satt_projekt(projekt[plan])
        for i, har in boende(pl).items():
            m, langder, skarvar, fasten = delar(stegar(pl)[i])
            print(f"{plan} {i} (bredd {stegar(pl)[i].get('bredd')}): {m} m = {langder} längder om 3 m, {skarvar} skarvar, {fasten} fästen; "
                  f"{len(har)} grupper och kablar")
            print("  " + (", ".join(f"{n} {m} m" for n, m in har.items()) or "inga"))


if __name__ == "__main__":
    main()
