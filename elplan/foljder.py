"""Följdkedjan: vad en ändring drar med sig, led för led, från rummet upp till matningen.  Därför finns ingen regel per scenario: läget mäts före och efter, och det
som skiljer visas i kedjans ordning. Varje led har behov, det som får plats och vad som är kvar.  Ett nytt led läggs till som en funktion i LEDEN."""
import argparse
import collections
import copy
import json
import time
import subprocess
import os
import contextlib
import math
import re
import sys
from pathlib import Path

import belastning
import elplan
import normmotor
import schaktflytt
import vaningar

RACKER, INTE, VETINTE, MANGD = "räcker", "räcker inte", "vet inte", ""
NIVAER = ["Rummet", "Kabel", "Gruppen", "Jordfelsbrytaren", "Centralen", "Matningen till centralen", "Matningen uppåt", "Byggnaden"]
TACKS_INTE = ["spänningsfall (gruppens verkliga last är inte angiven)", "selektivitet och kortslutningsström (selektivitet.py körs för sig)",
              "ljus och nödljus (ljus.py, nodljus_varningar syns bara bland varningarna)", "matarkablarnas längd (anges för hand)",
              "fönster i ett nytt A-underlag (ett ändrat fönstermått ger ingen följd förrän något ändras i placeringen)",
              "en ändrad placeringsregel (det redan ritade flyttas inte)",
              "plats i schakt, på kabelstege och i rör", "tele- och datanätets kapacitet"]


def nod(niva, namn, behov=None, kap=None, status=MANGD, enhet="", not_=""):
    return {"niva": niva, "namn": namn, "behov": behov, "kap": kap, "status": status, "enhet": enhet, "not": not_}


def bedom(niva, namn, behov, kap, enhet, saknas=""):
    """Ett led med behov mot kapacitet."""
    if behov is not None and kap is not None and behov > kap + 1e-9:
        return nod(niva, namn, behov, kap, INTE, enhet, saknas)
    if behov is None or kap is None or saknas:
        return nod(niva, namn, behov, kap, VETINTE, enhet, saknas or ("behovet okänt" if behov is None else "gränsen okänd"))
    return nod(niva, namn, behov, kap, RACKER, enhet)


def _tal(v):
    m = re.search(r"\d+(?:[.,]\d+)?", str(v or ""))
    return float(m.group(0).replace(",", ".")) if m else None


def _centraler(pl):
    return [o for o in pl.get("objekt", []) if o.get("typ") in elplan.FORDELNINGSTYPER and o.get("id") and not o.get("dold")]


# ---------------------------------------------------------------- leden, ett per funktion; varje får (plan, pl) och ger {id: nod}
def led_rum(plan, pl):
    per = collections.defaultdict(collections.Counter)
    namn = {s["id"]: s["namn"] for s in elplan.symboler()}
    for o in pl.get("objekt", []):
        if "x" in o and o.get("typ") in namn and not o.get("bef") and not o.get("dold"):
            per[elplan.rum_for(pl, o["x"], o["y"]) or "utanför rummen"][namn[o["typ"]].lower()] += 1
    return {f"rum/{plan}/{r}": nod(0, f"{plan}, {r}", ", ".join(f"{n} {a}" for a, n in sorted(c.items()))) for r, c in per.items()}


def led_kabel(plan, pl):
    summa, utan = collections.Counter(), collections.Counter()
    for r in elplan.kabellista(elplan.utan_paslag(copy.deepcopy(pl))):
        k = r.get("grupp") or "utan grupp (data, matning, linjer)"
        if r.get("langd_m") is None:
            utan[k] += 1
        else:
            summa[k] += r["langd_m"]
    return {f"kabel/{plan}/{g}": nod(1, f"{plan}, grupp {g}" if " " not in g else f"{plan}, {g}", round(summa[g], 1), enhet="m",
                                     not_=f"{utan[g]} kablar utan längd" if utan[g] else "") for g in {*summa, *utan}}


def _strom(namn, i_n, area, info):
    """Tål kabeln säkringens ström? Kabellängden mot felbortkopplingen är en annan fråga: 32 A på 1,5 mm² klarar längden men inte strömmen."""
    lag, skal = None, "säkring saknas" if not i_n else "kabelarea saknas" if not area else ""
    if not skal:
        elplan._kabelmotor()
        import kabeltabeller
        if not any(v[0] for v in kabeltabeller.R_CU.values()):
            skal = "kabeltabellerna är inte ifyllda"
        else:
            lag = elplan._kabel_min_area(i_n, int(elplan._grupp_fas(info) or 0) or 1) if i_n <= elplan.KABEL_MAX_I_N else None
            skal = "" if lag else "säkringen ligger utanför tabellen"
    return bedom(2, namn + ", minsta area för säkringens ström", lag, area, "mm²", skal)


def led_grupp(plan, pl):
    ut = {}
    langd = elplan.grupp_langd_m(pl)
    sym = {s["id"]: s for s in elplan.symboler()}
    for g in elplan._gruppnamn(pl):
        info = (pl.get("grupper") or {}).get(g, {})
        namn = f"{plan}, grupp {g}"
        saker = [o for o in pl.get("objekt", []) if o.get("grupp") == g and not o.get("bef") and "x" in o and not o.get("dold")]
        if saker:
            gransade = [(sym[o["typ"]]["max_per_grupp"], o["typ"]) for o in saker if sym.get(o["typ"], {}).get("max_per_grupp")]
            if gransade:
                mx, typ = min(gransade)
                ut[f"antal/{plan}/{g}"] = bedom(2, namn + ", " + sym[typ]["namn"].lower(), sum(o["typ"] == typ for o in saker), mx, "st")
            else:
                ut[f"antal/{plan}/{g}"] = nod(2, namn + ", apparater", len(saker), enhet="st", not_="ingen gräns bestämd för antalet")
        i_n = elplan._sak_ampere(info.get("sakring"))
        m = elplan._KABEL_DIM.search(str(info.get("kabel") or ""))
        kap, skal = None, ""
        if not i_n:
            skal = "säkring saknas"
        elif not m:
            skal = "kabelarea saknas"
        else:
            try:
                kap = round(elplan.kabel_grans_m(i_n, float(m.group(2).replace(",", "."))), 1)
            except KeyError:
                skal = "gränsen för säkring och area finns inte i tabellen"
        if not saker and g not in langd:
            continue
        ut[f"strom/{plan}/{g}"] = _strom(namn, i_n, float(m.group(2).replace(",", ".")) if m else None, info)
        ut[f"grans/{plan}/{g}"] = bedom(2, namn + ", kabellängd mot felbortkopplingen", round(langd[g], 1) if g in langd else None, kap, "m", skal)
    return ut


def led_jfb(plan, pl):
    antal = collections.Counter()
    matande = {g for grupper in vaningar.ritad_kedja(pl).values() for g in grupper}      # en slinga har sin jordfelsbrytare i centralen den matar
    for g, i in (pl.get("grupper") or {}).items():
        if g in elplan._gruppnamn(pl) and not (g in matande and not i.get("jfb")):
            c = elplan.grupp_central(pl, g)
            antal[((c or {}).get("id") or "central saknas", i.get("jfb") or "")] += 1
    ut = {}
    for (c, j), n in antal.items():
        ut[f"jfb/{plan}/{c}/{j}"] = (bedom(3, f"{plan}, {c}, {j}", n, elplan.JFB_MAX_GRUPPER, "grupper") if j else
                                     nod(3, f"{plan}, {c}, grupper utan angiven jordfelsbrytare", n, None, VETINTE, "grupper", "jordfelsbrytare inte angiven på gruppen"))
    return ut


def led_central(plan, pl):
    ut = {}
    for c in elplan.enlinje_centraler(pl):
        if not c or c.get("dold") or c.get("typ") == "stallverk":      # utan central ger enlinje_centraler [None]
            continue
        cid = c.get("id") or "central"
        namn = f"{plan}, {cid}"
        try:
            r = normmotor.bygg(elplan.normcentral_data(pl, c))
        except Exception as e:      # ett led som inte går att räkna ska synas, inte försvinna
            ut[f"central/{plan}/{cid}"] = nod(4, namn, status=VETINTE, not_=f"{e} saknas i normprodukter.json" if isinstance(e, KeyError) else f"gick inte att räkna: {type(e).__name__}: {e}")
            continue
        angiven = elplan._central_egenskap(c, "kapsling_id")
        text = elplan._central_egenskap(c, "kapsling")
        m = re.search(r"(\d+)\s*moduler", text)
        tot = r["totalt"] if angiven else int(m.group(1)) if m else None
        if tot:
            far = math.floor(tot * (1 - r["reserv_krav"] / 100))
            ut[f"central/{plan}/{cid}"] = bedom(4, f"{namn}, moduler i {angiven or text.split(',')[0]} ({r['reserv_krav']:g} % reserv)", r["anvanda"], far, "moduler")
        else:
            ut[f"central/{plan}/{cid}"] = nod(4, f"{namn}, moduler", r["anvanda"], None, VETINTE, "moduler",
                                              f"kapsling inte bestämd; programmet väljer {r['kapsling']['id']}" + ("" if r["ryms"] else ", som inte räcker"))
    return ut


def _laster(pl):
    """{lägenhet: (A, fullständig)} ur effektsammanställningen, eller {} när projektet inte har någon."""
    cfg = elplan.CFG.get("effektsammanstallning") or {}
    if not cfg:
        return {}
    r = belastning.berakna(pl, cfg)
    ofull = any("saknar förbrukare" in s for s in r["saknas"])
    return {l: (round(x["flik"]["O32"], 1), not ofull) for l, x in r["lagenheter"].items()}


def _lagenhetsdata(pl):
    """{lägenhet: effektsammanställningens post}, för sammanlagringen över flera lägenheter."""
    cfg = elplan.CFG.get("effektsammanstallning") or {}
    return belastning.berakna(pl, cfg)["lagenheter"] if cfg else {}


def _ovre_grans(n):
    """Lasten är summerad utan sammanlagring: ryms den är det säkert, går den över är det inte avgjort."""
    if n["status"] == INTE:
        n["status"], n["not"] = VETINTE, "lasten utan sammanlagring går över säkringen; sammanlagringen är inte vald"
    return n


def _lagenhet(c, rum):
    """"""
    m = re.search(r"(?i)\blgh\s*(\w+)", elplan._central_egenskap(c, "beteckning"))
    return m[1] if m else belastning.lagenhet_av(c, rum)


def led_matning(plan, pl):
    ut, laster = {}, _laster(pl)
    flera = len(elplan.enlinje_centraler(pl)) > 1
    rum = (pl.get("meta") or {}).get("rum") or []
    for c in _centraler(pl):
        l = _lagenhet(c, rum) if laster else None
        a, full = laster.get(l, (None, False))
        skal = "" if full else ("ingen effektsammanställning för projektet" if not laster else "ingen last räknad för centralen" if a is None
                               else "uttag utan förbrukare ger ingen last")
        ut[f"matning/{plan}/{c['id']}"] = _ovre_grans(bedom(5, f"{plan}, {c['id']}, last mot huvudsäkringen", a, _tal(elplan._enlinje_huvud(pl, c, flera)), "A", skal))
    return ut


def led_uppat(planer):
    """Det som matas uppströms: per grupp eller slinga i den matande centralen, och per matande central mot dess huvudsäkring, över alla plan.
    Matningen är `matas_fran`, annars den ritade kedjan (vaningar.via_grupp). Lasterna summeras utan sammanlagring: en övre gräns."""
    cen, last, ritade, sakr, data = {}, {}, [], {}, {}
    for plan, projekt, pl in planer:
        elplan.satt_projekt(projekt)
        ritade.append({"pl": pl, "kedja": vaningar.ritad_kedja(pl)})
        l, rum = _laster(pl), (pl.get("meta") or {}).get("rum") or []
        flera = len(elplan.enlinje_centraler(pl)) > 1
        d = _lagenhetsdata(pl)
        for c in _centraler(pl):
            if (x := d.get(_lagenhet(c, rum))) is not None:
                data[c["id"]] = x
            cen[c["id"]] = {"fran": str(c.get("matas_fran") or "").strip(), "huvud": _tal(elplan._enlinje_huvud(pl, c, flera))}
            if l:
                last[c["id"]] = l.get(_lagenhet(c, rum), (None, False))
        for g, i in (pl.get("grupper") or {}).items():      # en slingas grupp kan stå på ett annat plan än sin central
            if a := elplan._sak_ampere(i.get("sakring")):
                sakr[(i.get("central"), g)] = a
    via, _ = vaningar.via_grupp(ritade)
    barn, slinga = collections.defaultdict(list), collections.defaultdict(list)
    for cid, c in cen.items():
        if not c["fran"] and cid in via:
            c["fran"] = via[cid][0]
            slinga[via[cid]].append(cid)
        barn[c["fran"]].append(cid)

    def summa(b):
        kanda = [last[c][0] for c in b if c in last and last[c][0] is not None]
        full = len(kanda) == len(b) and all(last[c][1] for c in b)
        return (round(sum(kanda), 1) if kanda else None), ("" if full else f"last känd för {len(kanda)} av {len(b)}")

    def led(namn, b, kap):
        a, skal = summa(b)
        if len(b) > 1 and all(c in data for c in b):      # flera lägenheter: standardens sammanlagring finns
            return bedom(6, f"{namn} (SS 437 01 02 8.2 för {len(b)} lägenheter)", round(belastning.ss437_summa([data[c] for c in b])[1], 1), kap, "A", skal)
        return _ovre_grans(bedom(6, namn, a, kap, "A", skal))

    ut = {}
    utan = sorted(c for c in barn.pop("", []) if c not in barn)      # den översta centralen har ingen matning och matar andra: den saknar inget
    if utan:
        ut["uppat/okand"] = nod(6, "centraler utan känd matning", len(utan), None, VETINTE, "st", ", ".join(utan[:8]) + (" …" if len(utan) > 8 else ""))
    for (p, g), b in slinga.items():
        ut[f"uppat/{p}/{g}"] = led(f"{p}, grupp {g} till {', '.join(sorted(b))}", b, sakr.get((p, g)))
    for p, b in barn.items():
        ut[f"uppat/{p}"] = led(f"{p}, huvudsäkringen, matar {len(b)} centraler", b, cen.get(p, {}).get("huvud"))
    return ut


def led_byggnad(plan, pl):
    cfg = elplan.CFG.get("effektsammanstallning") or {}
    if not cfg:
        return {}
    r = belastning.berakna(pl, cfg)
    ut = {}
    for k, text in (("byggnad_A", "lägenheternas laster summerade"), ("byggnad_B", "SS 437 01 02")):
        if k in r:
            ut[f"byggnad/{plan}/{k}"] = nod(7, f"{plan}, byggnaden ({text})", round(r[k]["summa_A"], 1), None, MANGD, "A",
                                           f"säkringen prövas under Matningen uppåt; lägenhet {r['typlagenhet']} står för de oritade")
    return ut


LEDEN = (led_rum, led_kabel, led_grupp, led_jfb, led_central, led_matning, led_byggnad)


def lage(projekt, placeringar):
    """Läget i hela uppdraget: {noder, varningar, material, objekt}. Kan sparas som JSON."""
    noder, varn, material, objekt = {}, {}, {}, {}
    for plan, pl in placeringar.items():
        elplan.satt_projekt(projekt[plan])
        pl = copy.deepcopy(pl)
        with elplan.berakningsminne():
            for led in LEDEN:
                noder.update(led(plan, pl))
            varn[plan] = sorted(set(map(str, elplan.varningar(copy.deepcopy(pl)))))
            for v in varn[plan]:      # ett objekt utanför en handlagd dragning får ingen kabel: allt efter det saknar den
                if m := re.match(r"Dragning (\S+): inte inkopplade: (.*)", v):
                    if (g := noder.get(f"grans/{plan}/{m[1]}")) and g["status"] == RACKER:      # längden gäller bara det inkopplade
                        g.update(status=VETINTE, **{"not": "alla uttag är inte inkopplade, så längden är för kort"})
                    noder[f"kabel/{plan}/{m[1]}/okopplade"] = nod(1, f"{plan}, grupp {m[1]}, inte inkopplade", m[2], None, VETINTE,
                                                                  not_="får ingen kabel förrän dragningen kopplar in dem")
            material[plan] = {r["post"]: f"{r['antal']} {r['enhet']}" for r in elplan.material(copy.deepcopy(pl))}
        objekt[plan] = {str(o.get("id") or f"{o['typ']}@{i}"): [o["typ"], o.get("x"), o.get("y"), o.get("h")]
                        for i, o in enumerate(pl.get("objekt", [])) if "x" in o and not o.get("dold")}
    noder.update(led_uppat([(p, projekt[p], copy.deepcopy(pl)) for p, pl in placeringar.items()]))
    return {"noder": noder, "varningar": varn, "material": material, "objekt": objekt}


def jamfor(a, b):
    """{led: [(id, före, efter)], varningar: (nya, borta), material: [...], se_over: [...]} mellan två lägen."""
    led = [(i, a["noder"].get(i), b["noder"].get(i)) for i in {*a["noder"], *b["noder"]} if a["noder"].get(i) != b["noder"].get(i)]
    led.sort(key=lambda t: ((t[2] or t[1])["niva"], (t[2] or t[1])["namn"]))
    nya, borta, mat, se = [], [], [], []
    for p in {*a["varningar"], *b["varningar"]}:
        x, y = set(a["varningar"].get(p, [])), set(b["varningar"].get(p, []))
        nya += [f"{p}: {v}" for v in sorted(y - x)]
        borta += [f"{p}: {v}" for v in sorted(x - y)]
        m, n = a["material"].get(p, {}), b["material"].get(p, {})
        mat += [(p, k, m.get(k, "–"), n.get(k, "–")) for k in sorted({*m, *n}) if m.get(k) != n.get(k)]
        o, q = a["objekt"].get(p, {}), b["objekt"].get(p, {})
        for i in sorted({*o, *q}):
            if i in o and i in q and o[i][0] in elplan.FORDELNINGSTYPER and o[i][1:3] != q[i][1:3]:
                se.append(f"{p}: {i} har flyttats {math.dist(o[i][1:3], q[i][1:3]) / 1000:.1f} m. Matarkabelns längd anges för hand, och "
                          "handritade ledningar vid det gamla läget ritas inte om.")
    return {"led": led, "nya": nya, "borta": borta, "material": mat, "se_over": se}


def _v(n):
    if not n:
        return "–"
    tal = lambda v: f"{v:g}".replace(".", ",") if isinstance(v, (int, float)) else str(v)
    if n["behov"] is None:
        return n["status"] or "–"
    ut = tal(n["behov"]) + (f" av {tal(n['kap'])}" if n["kap"] is not None else "") + (f" {n['enhet']}" if n["enhet"] else "")
    return ut


def rapport(j, tak=12):
    """Text i kedjans ordning. Varje nivå: det som ändrats, med vad som är kvar och status."""
    if not (j["led"] or j["nya"] or j["borta"] or j["material"]):
        return "Ingen följd: inget led, ingen varning och ingen materialrad ändrades."
    ut = []
    for niva, rubrik in enumerate(NIVAER):
        har = [(a, b) for _, a, b in j["led"] if (b or a)["niva"] == niva]
        if not har:
            continue
        ordning = {INTE: 0, VETINTE: 1, RACKER: 2, MANGD: 2}
        har.sort(key=lambda t: ordning[(t[1] or t[0])["status"]])
        ut.append(f"\n{rubrik} ({len(har)} ändrade)")
        for a, b in har[:tak]:
            n = b or a
            if n["niva"] == 0:
                ut.append(f"  {n['namn']}:\n      före  {_v(a)}\n      efter {_v(b)}")
                continue
            kvar = f", {n['kap'] - n['behov']:.4g} kvar".replace(".", ",") if b and n["status"] == RACKER and n["kap"] is not None else ""
            status = f"  [{b['status']}{kvar}]" if b and b["status"] else ""
            skal = f" ({b['not']})" if b and b["not"] else ""
            ut.append(f"  {n['namn']}: {_v(a)} → {_v(b)}{status}{skal}")
        if len(har) > tak:
            ut.append(f"  … och {len(har) - tak} till")
    if j["material"]:
        ut.append(f"\nMaterial ({len(j['material'])} rader ändrade)")
        ut += [f"  {p}: {k}: {a} → {b}" for p, k, a, b in j["material"][:tak]]
    for rubrik, rader in (("Nya varningar", j["nya"]), ("Varningar som försvann", j["borta"]), ("Se över", j["se_over"])):
        if rader:
            ut.append(f"\n{rubrik} ({len(rader)})")
            ut += [f"  {r[:220]}" for r in rader[:tak]]
    return "\n".join(ut)


def forslag(projekt, placeringar):
    """(ändrade placeringar, [vad som gjorts]) för det som går att åtgärda utan att välja produkt: större kabelarea och en jordfelsbrytare
    till."""
    ny, gjort = copy.deepcopy(placeringar), []
    for plan, pl in ny.items():
        elplan.satt_projekt(projekt[plan])
        krav = elplan.grupp_kabelkrav(pl)
        for g, k in krav.items():
            info = pl["grupper"].get(g, {})
            m = elplan._KABEL_DIM.search(str(info.get("kabel") or ""))
            if m and k["area"] and float(m.group(2).replace(",", ".")) < k["area"]:
                nytt = info["kabel"][:m.start(2)] + elplan._kabel_area_text(k["area"]) + info["kabel"][m.end(2):]
                gjort.append(f"{plan}: grupp {g}, kabel {info['kabel']} → {nytt}")
                info["kabel"] = nytt
        per = collections.defaultdict(list)      # JFB1 i en central är en annan brytare än JFB1 i nästa
        for g in elplan._gruppnamn(pl):
            if j := pl["grupper"].get(g, {}).get("jfb"):
                per[((elplan.grupp_central(pl, g) or {}).get("id") or "central saknas", j)].append(g)
        for (c, j), gr in per.items():
            for nr in range(elplan.JFB_MAX_GRUPPER, len(gr), elplan.JFB_MAX_GRUPPER):
                namn = f"{j}-{nr // elplan.JFB_MAX_GRUPPER + 1}"
                for g in gr[nr:nr + elplan.JFB_MAX_GRUPPER]:
                    pl["grupper"][g]["jfb"] = namn
                gjort.append(f"{plan}, {c}: ny jordfelsbrytare {namn} för {', '.join(gr[nr:nr + elplan.JFB_MAX_GRUPPER])}")
        trangt = [i.split("/", 2)[2] for i, n in led_central(plan, pl).items() if n["status"] == INTE]
        for c in pl.get("objekt", []):
            if c.get("id") not in trangt:
                continue
            eg = c.setdefault("egenskaper", {})
            fore = {k: eg.pop(k, "") for k in ("kapsling", "kapsling_id")}
            r = normmotor.bygg(elplan.normcentral_data(pl, c))
            if r["ryms"]:
                eg.update(kapsling_id=r["kapsling"]["id"], kapsling=f"{r['kapsling']['id']}, {r['totalt']} moduler")
                gjort.append(f"{plan}, {c['id']}: kapsling {fore['kapsling'].split(',')[0] or fore['kapsling_id']} → {r['kapsling']['id']} ({r['totalt']} moduler)")
            else:
                eg.update({k: v for k, v in fore.items() if v})
    return ny, gjort


def idag(l):
    """Text om läget: det som inte räcker och det som inte går att veta, per nivå."""
    ut = []
    for niva, rubrik in enumerate(NIVAER):
        har = [n for n in l["noder"].values() if n["niva"] == niva and n["status"]]
        if not har:
            continue
        c = collections.Counter(n["status"] for n in har)
        ut.append(f"{rubrik}: " + ", ".join(f"{a} {s}" for s, a in c.most_common()))
        ut += [f"  INTE: {n['namn']}: {_v(n)}" for n in har if n["status"] == INTE][:15]
        skal = collections.Counter(re.sub(r"programmet väljer .*|last känd för .*|; bygger på .*", "…", n["not"]) for n in har if n["status"] == VETINTE)
        ut += [f"  vet inte ({a} st): {s}" for s, a in skal.most_common(6)]
    return "\n".join(ut)


LAGE_FIL, STATUS_FIL, LAS_FIL, VANTAR_FIL = "foljder_lage.json", "foljder_status.json", "foljder.las", "foljder.vantar"


def samre(fore, efter, oppna):
    """(öppna fynd, nya, stängda)."""
    oppna, nya, stangda = dict(oppna), [], []
    for i in sorted({*oppna}):
        n = efter.get(i)
        if n is None or n["status"] == RACKER:
            stangda.append(oppna.pop(i)["text"] + (" – ledet finns inte längre" if n is None else " – räcker nu"))
        else:
            oppna[i] = {"text": _led(n), "status": n["status"]}
    for i, n in sorted(efter.items(), key=lambda x: (x[1]["niva"], x[0])):
        forr = fore.get(i)
        gammal = (forr or {}).get("status", MANGD)
        bytt = i not in oppna and ((n["status"] == INTE and gammal != INTE) or (n["status"] == VETINTE and gammal == RACKER))
        varre = forr is not None and _over(n) > _over(forr) + 0.05      # redan över gränsen och nu mer, oavsett status
        okopplat = i.endswith("/okopplade") and (forr is None or forr["behov"] != n["behov"])
        if bytt or varre or okopplat:
            oppna[i] = {"text": _led(n), "status": n["status"]}
            nya.append(_led(n) + (f" (var {_tal_text(forr['behov'])})" if varre and not bytt else ""))
    return oppna, nya, stangda


def _over(n):
    """Så mycket behovet går över gränsen; 0 när det ryms eller inte går att jämföra."""
    b, k = n.get("behov"), n.get("kap")
    return max(b - k, 0) if isinstance(b, (int, float)) and isinstance(k, (int, float)) else 0


def _led(n):
    tal = f"{_tal_text(n['behov'])} av {_tal_text(n['kap'])} {n['enhet']}" if n["kap"] is not None else (n["not"] or "vet inte")
    return f"{n['namn']}: {tal}  [{n['status']}]"


def _tal_text(v):
    return "?" if v is None else f"{v:g}".replace(".", ",") if isinstance(v, (int, float)) else str(v)


def _skriv(fil, d):
    ny = fil.with_name(fil.name + ".tmp")
    ny.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(ny, fil)


def _status(mapp, status, **mer):
    d = {"status": status, "tid": time.time(), **mer}
    _skriv(Path(mapp) / STATUS_FIL, d)
    return d


@contextlib.contextmanager
def _lasning(mapp):
    """True när låset är vårt. Operativsystemet släpper det även om processen dör."""
    with open(Path(mapp) / LAS_FIL, "a+b") as f:
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            if os.name == "nt":
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def _en_korning(mapp):
    fil = Path(mapp) / LAGE_FIL
    try:
        projekt, placeringar = schaktflytt.las(mapp)
        if not placeringar:
            raise ValueError("inga ritningar (elplan_projekt*.json) i uppdragsmappen")
        noder = lage(projekt, placeringar)["noder"]
        forra = json.loads(fil.read_text(encoding="utf-8")) if fil.exists() else None
        oppna, nya, stangda = samre(forra["noder"], noder, forra["oppna"]) if forra else ({}, [], [])
        brister = [_led(n) for i, n in sorted(noder.items()) if n["status"] == INTE and i not in oppna]
        _skriv(fil, {"noder": noder, "oppna": oppna})      # byts först när allt gått igenom
        kvar = [v["text"] for v in oppna.values() if not any(t.startswith(v["text"]) for t in nya)]
        okanda = sum(n["status"] == VETINTE and i not in oppna for i, n in noder.items())
        return {"okanda": okanda, "strom_oprovad": _strom_oprovad(noder), "status": "forsta" if not forra else "nytt" if nya else "inget_nytt", "nya": nya, "kvar": kvar, "stangda": stangda, "brister": brister}
    except Exception as e:      # ett fel ska synas, och jämförelseläget står kvar
        return {"status": "misslyckades", "fel": f"{type(e).__name__}: {e}"}


def _strom_oprovad(noder):
    """{skäl: antal grupper} där kabelns strömtålighet inte gick att pröva. Utan ifyllda tabeller är det alla, och det måste sägas rakt ut."""
    ut = {}
    for i, n in noder.items():
        if i.startswith("strom/") and n["status"] == VETINTE:
            ut[n["not"]] = ut.get(n["not"], 0) + 1
    return ut


def _ihop(forra, r):
    """Två exporter tätt efter varandra ger två varv: det första varvets fynd får inte försvinna i det andra."""
    if not forra or "nya" not in forra or "nya" not in r:
        return r
    nya = list(dict.fromkeys(forra["nya"] + r["nya"]))
    return {**r, "nya": nya, "stangda": list(dict.fromkeys(forra["stangda"] + r["stangda"])), "kvar": [t for t in r["kvar"] if not any(x.startswith(t) for x in nya)],
            "status": "forsta" if forra["status"] == "forsta" else "nytt" if nya else r["status"]}


def kontrollera(mapp):
    """Kör kontrollen för uppdraget nu. Körs en redan lämnas ett märke, så att den kör ett varv till."""
    vantar = Path(mapp) / VANTAR_FIL
    vantar.touch()
    d = None
    while vantar.exists():
        with _lasning(mapp) as mitt:
            if not mitt:
                return {"status": "pagar"}
            forra = None
            while vantar.exists():
                vantar.unlink()
                r = forra = _ihop(forra, _en_korning(mapp))
                if not vantar.exists():
                    d = _status(mapp, **r)
    return d or {"status": "pagar"}


def status(mapp):
    fil = Path(mapp) / STATUS_FIL
    if not fil.exists():
        return {"status": "ej_kord"}
    d = json.loads(fil.read_text(encoding="utf-8"))
    if d["status"] == "pagar" and time.time() - d["tid"] > 30:
        with _lasning(mapp) as mitt:
            if mitt:
                return {"status": "misslyckades", "fel": "körningen avbröts innan den blev klar"}
    return d


EJ_KORT = "Kontrolleras inte: fönster, spänningsfall vid verklig last, selektivitet, kortslutning, ljus, matarkablarnas längd och plats i schakt och på stegar."


def utskrift(d):
    s = d["status"]
    if s == "misslyckades":
        return f"Följdkontrollen gick inte att köra: {d['fel']}"
    if s in ("pagar", "ej_kord"):
        return "Följdkontrollen pågår." if s == "pagar" else "Följdkontrollen är inte körd."
    rubrik = {"forsta": "Följdkontrollen: första läget sparat.", "nytt": "Sedan förra exporten har något blivit sämre:",
              "inget_nytt": "Följdkontrollen: inget nytt sedan förra exporten."}[s]
    ut = [rubrik] + [f"  {t}" for t in d["nya"]]
    for namn, lista in (("Kvar sedan tidigare export", d["kvar"]), ("Löst", d["stangda"])):
        if lista:
            ut += [f"{namn}:"] + [f"  {t}" for t in lista]
    if d["brister"]:
        ut.append(f"Räckte inte redan innan jämförelsen började: {len(d['brister'])} led.")
    if d.get("okanda"):
        ut.append(f"Går inte att bedöma (uppgift saknas): {d['okanda']} led.")
    for skal, antal in (d.get("strom_oprovad") or {}).items():
        ut.append(f"OBS: kabelns strömtålighet är INTE prövad för {antal} grupper ({skal}). Kontrollera säkring mot kabelarea själv.")
    ut.append(EJ_KORT)
    return "\n".join(ut)


def vid_export(fil, vanta=False):
    """Anropas efter en export med projektfilen (startat som program är elplan en annan modul än den som
    importeras här). Returnerar status, eller None när kontrollen är avstängd (ELPLAN_UTAN_FOLJDER=1, för prov)."""
    if os.environ.get("ELPLAN_UTAN_FOLJDER"):
        return None
    try:
        if not fil:
            return {"status": "misslyckades", "fel": "projektet har ingen projektfil"}
        mapp = Path(fil).parent
        if vanta:
            return kontrollera(mapp)
        d = _status(mapp, "pagar")
        subprocess.Popen([sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()), str(mapp), "--vid-export"], cwd=Path(__file__).parent,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return d
    except Exception as e:      # exporten får aldrig falla på kontrollen
        return {"status": "misslyckades", "fel": f"{type(e).__name__}: {e}"}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mapp")
    ap.add_argument("--spara")
    ap.add_argument("--mot")
    ap.add_argument("--flytta", nargs=3, metavar=("PLAN", "ID", "DX,DY"))
    ap.add_argument("--andrad", nargs=2, metavar=("PLAN", "FIL"))
    ap.add_argument("--vid-export", action="store_true", help="jämför med förra exporten och spara")
    ap.add_argument("--status", action="store_true", help="vad kontrollen vid senaste exporten kom fram till")
    a = ap.parse_args()
    if a.vid_export or a.status:
        print(utskrift(kontrollera(a.mapp) if a.vid_export else status(a.mapp)))
        return
    projekt, fore = schaktflytt.las(a.mapp)
    efter = None
    if a.flytta:
        plan, id_, d = a.flytta
        dx, dy = (float(v) for v in d.split(","))
        efter = copy.deepcopy(fore)
        traff = [o for o in efter[plan]["objekt"] if o.get("id") == id_ and not o.get("dold")]
        if not traff:
            raise SystemExit(f"{id_} finns inte på {plan}.")
        traff[0]["x"], traff[0]["y"] = traff[0]["x"] + dx, traff[0]["y"] + dy
    elif a.andrad:
        efter = dict(fore)
        efter[a.andrad[0]] = json.loads(Path(a.andrad[1]).read_text(encoding="utf-8"))
    l = lage(projekt, fore)
    if a.spara:
        Path(a.spara).write_text(json.dumps(l, ensure_ascii=False), encoding="utf-8")
        print(f"Läget sparat i {a.spara} ({len(l['noder'])} led).")
        return
    if a.mot:
        print(rapport(jamfor(json.loads(Path(a.mot).read_text(encoding="utf-8")), l)))
    elif efter:
        ny = lage(projekt, efter)
        print(rapport(jamfor(l, ny)))
        battre, gjort = forslag(projekt, efter)
        if gjort:
            print("\nOm du godkänner:\n" + "\n".join(f"  {g}" for g in gjort[:20]) + "\nDå ändras dessutom:" + rapport(jamfor(ny, lage(projekt, battre))))
    else:
        print(idag(l))
    print("\nKontrolleras inte här: " + "; ".join(TACKS_INTE) + ".")


if __name__ == "__main__":
    main()
