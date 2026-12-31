"""Följdkedjan: vad en ändring drar med sig, led för led, från rummet upp till matningen.  Därför finns ingen regel per scenario: läget mäts före och efter, och det
som skiljer visas i kedjans ordning. Varje led har behov, det som får plats och vad som är kvar.  Ett nytt led läggs till som en funktion i LEDEN."""
import argparse
import collections
import copy
import json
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
              "en ändrad placeringsregel (det redan ritade flyttas inte; beror.py --matt visar vad den skulle flytta)",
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


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mapp")
    ap.add_argument("--spara")
    ap.add_argument("--mot")
    ap.add_argument("--flytta", nargs=3, metavar=("PLAN", "ID", "DX,DY"))
    ap.add_argument("--andrad", nargs=2, metavar=("PLAN", "FIL"))
    a = ap.parse_args()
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
