"""Kablar genom flera våningar: vad som går genom varje genomföring räknas ut ur var centralen och apparaterna sitter.



Ett plan är {"namn", "niva" (heltal, källaren lägst), "golv_mm", "kabel_mm" (höjd över golvet; None om okänd), "pl" (placeringen)}.
Tre slags kablar:
  grupp       en stigande kabel per (central, grupp) som förgrenas på planen (antagande: trapphusbelysning och vind)
  matning     en per central som har `matas_fran`
  data        DATAKABEL_PER_UTTAG per datauttag, i stjärna från datastativet
Genomföringen mellan två plan är ett par våningspilar med samma `koppling`: uppåt på det undre, nedåt på det övre. En pil kan ha fältet
`grupper` (lista) när flera schakt finns. Finns flera möjliga och inget val: det rapporteras, inget gissas.
Provet ser inte var en kabel går vågrätt: en kabel som bara passerar genom en lägenhet upptäcks inte, och längden är bara höjden mellan planen.

    python -X utf8 vaningar.py <uppdragsmapp med elplan_projekt*.json> [id: visa vägen bakåt till källan | --schakt NAMN: vad som går där och vad som slocknar]"""
import json
import re
import sys
from pathlib import Path

import elplan

EJ_APPARAT = ("text", "moln", "vaning_upp", "vaning_ned")


def _objekt(plan):
    return plan["pl"].get("objekt", [])


def _apparat(o):
    return "x" in o and not (o.get("dold") or o.get("bef")) and o.get("typ") not in EJ_APPARAT and o.get("typ") not in elplan.KABELLINJER


def _platser(planer, typer):
    """{id: (nivå, objekt)} för de synliga objekten av typerna. Den dolda ställföreträdaren på ett annat plan räknas inte."""
    ut = {}
    for p in planer:
        for o in _objekt(p):
            if o.get("typ") in typer and o.get("id") and not o.get("dold"):
                ut[o["id"]] = (p["niva"], o)
    return ut


def _kabeltext(plan, info):
    """Kabelns typ och area som i kabellistan; uppdragets standardtyp skrivs ut här, eftersom rapporten saknar kabellistans fotnot."""
    text = elplan.grupp_kabeltext(info)
    typ = str(info.get("kabeltyp") or plan.get("standardtyp") or "").strip()
    return f"{typ} {text}" if text and typ and typ.lower() not in text.lower() else text


def dubbletter(planer):
    """Två synliga centraler eller stativ med samma id slås annars ihop utan besked."""
    var = {}
    for p in planer:
        for o in _objekt(p):
            if o.get("typ") in elplan.FORDELNINGSTYPER + elplan.TELE_STATIV and o.get("id") and not (o.get("dold") or o.get("bef")):
                var.setdefault(o["id"], []).append(p["namn"])
    return [f"{i} finns {len(n)} gånger ({', '.join(n)}): namnet ska vara unikt" for i, n in sorted(var.items()) if len(n) > 1]


def matningar(planer):
    """({id: matas_fran} för centraler och stativ, motsägelser). Det synliga objektets uppgift gäller; saknas den tas ställföreträdarens
    (det händer när matningen bara är inskriven på ställföreträdaren)."""
    noder = elplan.FORDELNINGSTYPER + elplan.TELE_STATIV
    var = {}
    for p in planer:
        for o in _objekt(p):
            fran = str(o.get("matas_fran") or "").strip()
            if o.get("typ") in noder and o.get("id") and fran:
                var.setdefault(o["id"], {}).setdefault(bool(o.get("dold")), set()).add(fran)
    ut, fel = {}, []
    for i, v in var.items():
        alla = set().union(*v.values())
        if len(alla) > 1:
            fel.append(f"{i}: matningen anges som {' och '.join(sorted(alla))}")
        ut[i] = sorted(v.get(False) or v[True])[0]
    return ut, fel


def ritad_kedja(pl):
    """{central: {grupper}} för centraler som en annan centrals grupp har en ritad kabel till (slingan genom dosorna),
    ur kabellistan. Kräver att planets projekt är laddat."""
    defs = pl.get("grupper") or {}
    ids = {o.get("id") for o in pl.get("objekt", []) if o.get("typ") in elplan.FORDELNINGSTYPER and o.get("id")}
    ut = {}
    for r in elplan.kabellista(pl, data=False):
        till = str(r.get("till") or "").split(" ")[0]
        if r.get("grupp") and till in ids and (defs.get(r["grupp"]) or {}).get("central") not in (None, "", till):
            ut.setdefault(till, set()).add(r["grupp"])
    return ut


def via_grupp(planer):
    """({central: (källcentral, grupp)} ur den ritade kedjan för centraler utan `matas_fran`, upplysningar)."""
    matas, _ = matningar(planer)
    var = {}
    for p in planer:
        for cid, grupper in p.get("kedja", {}).items():
            for g in grupper:
                var.setdefault(cid, set()).add((p["pl"]["grupper"][g]["central"], g))
    ut, fel = {}, []
    for cid, v in var.items():
        if cid in matas:
            continue
        if len(v) > 1:
            fel.append(f"{cid}: ritade kablar kommer från flera grupper ({', '.join(sorted(f'{c} {g}' for c, g in v))})")
        else:
            ut[cid] = next(iter(v))
    return ut, fel


def vag_till_kalla(planer, objekt_id):
    """Vägen bakåt från en apparat eller central till källan, för båda träden: [objekt_id, grupp eller stativ, central, …]."""
    noder = elplan.FORDELNINGSTYPER + elplan.TELE_STATIV
    alla = {}
    for dold in (False, True):      # synliga först; en nod som bara finns som ställföreträdare (befintlig matande central) tas också med
        for p in planer:
            for o in _objekt(p):
                if o.get("id") and bool(o.get("dold")) == dold and (not dold or o.get("typ") in noder):
                    alla.setdefault(o["id"], (p, o))
    if objekt_id not in alla:
        return [f"? {objekt_id} finns inte"]
    vag, (p, o) = [objekt_id], alla[objekt_id]
    matas, _ = matningar(planer)
    stativ = [s for s, (_, x) in alla.items() if x.get("typ") in elplan.TELE_STATIV]
    via, _ = via_grupp(planer)
    while True:
        fran = str(o.get("matas_fran") or "").strip()
        if o.get("typ") in noder:
            fran = matas.get(o.get("id"), "")
            if not fran and o.get("id") in via:
                fran, g = via[o["id"]]
                vag.append(f"grupp {g}")
            elif not fran:      # överst, eller en uppgift som saknas: en nod som inte matar någon annan bland flera är inte källan
                flera = sum((x.get("typ") in elplan.TELE_STATIV) == (o.get("typ") in elplan.TELE_STATIV)
                            for _, x in alla.values() if x.get("typ") in noder) > 1
                return vag + [f"? matning till {o.get('id')} ej angiven"] if flera and o.get("id") not in matas.values() else vag
        elif o.get("typ") in elplan.DATAKABEL_TYPER:
            if not fran:
                har = [s for s in stativ if alla[s][0]["niva"] == p["niva"]] or stativ      # samma regel som i `kablar`
                if len(har) != 1:
                    return vag + ["? stativ ej angivet"]
                fran = har[0]
        else:
            g = str(o.get("grupp") or "").strip()
            fran = str(((p["pl"].get("grupper") or {}).get(g) or {}).get("central") or "").strip()
            if not fran:
                return vag + [f"? grupp {g or 'saknas'} har ingen central"]
            vag.append(f"grupp {g}")
        if fran in vag:
            return vag + [f"? slinga vid {fran}"]
        if fran not in alla:
            return vag + [f"? {fran} finns inte"]
        vag.append(fran)
        p, o = alla[fran]


def kablar(planer):
    """([{namn, slag, system, fran, niva, mal: set av nivåer, kabel}], upplysningar)."""
    centraler = _platser(planer, elplan.FORDELNINGSTYPER)
    stativ = _platser(planer, ("telestativ",))
    namn_av = {x["id"]: x["namn"] for x in elplan.symboler()}
    etikett = lambda o: f"{o.get('id') or ''} {namn_av.get(o.get('typ'), o.get('typ'))}".strip()
    matas, motsagelser = matningar(planer)
    via, flera = via_grupp(planer)
    ut, fel, grupper = [], dubbletter(planer) + motsagelser + flera, {}
    bara_dolda = {o.get("id") for p in planer for o in _objekt(p) if o.get("dold")} - set(centraler)
    for p in planer:
        defs = p["pl"].get("grupper") or {}
        for o in filter(_apparat, _objekt(p)):
            g = str(o.get("grupp") or "").strip()
            if not g or o.get("typ") in elplan.FORDELNINGSTYPER:
                continue
            info = defs.get(g) or {}
            central = str(info.get("central") or "").strip()
            if central not in centraler:
                fel.append(f"{p['namn']}: grupp {g} har ingen central som finns i huset ({central or 'ej angiven'})")
                continue
            k = grupper.setdefault((central, g), {"namn": f"{central} {g}", "slag": "grupp", "system": "el", "fran": central,
                                                  "niva": centraler[central][0], "mal": set(), "kabel": "", "sakring": "", "grupp": g,
                                                  "till": {}, "schakt": set()})
            k["mal"].add(p["niva"])
            har = elplan.schaktnamn(info.get("schakt"))
            if har and k["schakt"] and har != k["schakt"]:
                fel.append(f"Grupp {central} {g}: schakt anges olika på olika plan")
            k["schakt"] = k["schakt"] or har
            k["till"].setdefault(p["niva"], []).append(etikett(o))
            for falt in ("kabel", "sakring"):
                v = _kabeltext(p, info) if falt == "kabel" else str(info.get(falt) or "").strip()
                if v and k[falt] and v != k[falt]:
                    fel.append(f"Grupp {central} {g}: {falt} anges som både «{k[falt]}» och «{v}» på olika plan")
                k[falt] = k[falt] or v
    ut += grupper.values()
    matar = set(matas.values())
    # en källa som bara finns som ställföreträdare (befintlig central) kan säga sin våning i egenskaper.vaning
    nivaer, uppgivna = {p["niva"] for p in planer}, {}
    for o in (o for p in planer for o in _objekt(p) if o.get("dold") and o.get("id") in bara_dolda):
        n = elplan.vaningsniva({"arbetsmodell": {"vaning": (o.get("egenskaper") or {}).get("vaning")}})
        if n in nivaer:
            uppgivna[o["id"]] = n
    for cid, (niva, o) in centraler.items():
        fran = matas.get(cid, "")
        if fran in centraler or fran in uppgivna:
            fran_niva = centraler[fran][0] if fran in centraler else uppgivna[fran]
            ut.append({"namn": cid, "slag": "matning", "system": "el", "fran": fran, "niva": fran_niva, "mal": {niva},
                       "kabel": str(o.get("matning") or "").strip(), "grupp": "", "till": {niva: [etikett(o)]},
                       "schakt": elplan.schaktnamn(o.get("schakt"))})
        elif fran in bara_dolda:
            fel.append(f"{cid}: matas från {fran}, som bara finns som ställföreträdare (våningen okänd, kabeln räknas inte)")
        elif fran:
            fel.append(f"{cid}: matas från {fran}, som inte finns i huset")
        elif len(centraler) > 1 and cid not in matar and cid not in via:      # den som matar andra är husets källa
            fel.append(f"{cid}: matningen är inte angiven (matas_fran)")
    matar_stativ = {str(o.get("matas_fran") or "").strip() for _, o in stativ.values()}
    for sid, (niva, o) in stativ.items():
        fran = str(o.get("matas_fran") or "").strip()
        if fran in stativ:
            ut.append({"namn": sid, "slag": "stam", "system": "tele", "fran": fran, "niva": stativ[fran][0], "mal": {niva},
                       "kabel": str(o.get("matning") or "").strip(), "grupp": "", "till": {niva: [etikett(o)]},
                       "schakt": elplan.schaktnamn(o.get("schakt"))})
        elif fran:
            fel.append(f"{sid}: matas från {fran}, som inte är ett datastativ i huset")
        elif len(stativ) > 1 and sid not in matar_stativ:
            fel.append(f"{sid}: matningen är inte angiven (matas_fran)")
    for p in planer:
        for o in filter(_apparat, _objekt(p)):
            if o.get("typ") not in elplan.DATAKABEL_TYPER:
                continue
            val = str(o.get("matas_fran") or "").strip()
            har = [val] if val in stativ else [] if val else [s for s, (n, _) in stativ.items() if n == p["niva"]] or list(stativ)
            if len(har) != 1:
                fel.append(f"{p['namn']}: datauttag {o.get('id') or ''} har {'inget' if not har else 'flera möjliga'} datastativ")
                continue
            for i in range(1, elplan.DATAKABEL_PER_UTTAG + 1):
                ut.append({"namn": f"{o.get('id') or 'datauttag'}-{i}", "slag": "data", "system": "tele", "fran": har[0],
                           "niva": stativ[har[0]][0], "mal": {p["niva"]}, "kabel": "", "grupp": "",
                           "till": {p["niva"]: [etikett(o)]}, "schakt": elplan.schaktnamn(o.get("schakt"))})
    return ut, sorted(set(fel))


def pilpar(planer):
    """{undre nivån: [{koppling, system, linjer, grupper}]} för pilar som har en motpart; och det som är fel. Pilens namn (`koppling`) är
    schaktets namn: alla pilar med samma namn är samma schakt."""
    per = {p["niva"]: p for p in planer}
    ordning = sorted(per)
    ut, fel = {}, []

    def pilar(niva, typ):
        alla = {}
        for o in _objekt(per[niva]):
            if o.get("typ") == typ and not o.get("bef"):
                k = (str(o.get("koppling") or "").strip(), "tele" if o.get("blad") == "tele" else "el")
                if k in alla:
                    fel.append(f"Schakt «{k[0]}» ({k[1]}): två pilar {'uppåt' if typ == 'vaning_upp' else 'nedåt'} på {per[niva]['namn']}, schaktets namn ska vara unikt")
                alla[k] = o
        return alla
    for under, over in zip(ordning, ordning[1:]):
        upp, ned = pilar(under, "vaning_upp"), pilar(over, "vaning_ned")
        for k in upp.keys() & ned.keys():
            ritat = [elplan.vaning_innehall(per[n]["pl"], o) for n, o in ((under, upp[k]), (over, ned[k]))]
            ut.setdefault(under, []).append({"koppling": k[0], "system": k[1], "linjer": {t: max(r["linjer"].get(t, 0) for r in ritat)
                                             for r in ritat for t in r["linjer"]}, "grupper": ritat[0]["grupper"] | ritat[1]["grupper"]})
        for k in upp.keys() - ned.keys():
            fel.append(f"Schakt «{k[0]}» ({k[1]}): pil uppåt på {per[under]['namn']} utan pil nedåt på {per[over]['namn']}")
        for k in ned.keys() - upp.keys():
            fel.append(f"Schakt «{k[0]}» ({k[1]}): pil nedåt på {per[over]['namn']} utan pil uppåt på {per[under]['namn']}")
    return ut, sorted(set(fel))


def bjalklag(planer, lista):
    """{(undre nivå, schakt): [kablar]} och det som rapporteras. Schakt None: kablar genom bjälklaget utan givet schakt. Schaktet väljs i
    ordningen: kabelns angivna `schakt` → det ritade vid pilen → det enda som finns."""
    par, fel = pilpar(planer)
    per = {p["niva"]: p for p in planer}
    ordning = sorted(per)
    ut = {}
    for k in lista:
        nivaer = k["mal"] | {k["niva"]}
        for under, over in zip(ordning, ordning[1:]):
            if not (min(nivaer) <= under and over <= max(nivaer)):
                continue
            val = [g for g in par.get(under, []) if g["system"] == k["system"]]
            angivet = k.get("schakt") or set()
            if angivet:
                valda = [g for g in val if g["koppling"] in angivet]
            else:
                ritade = [g for g in val if (k["grupp"] and k["grupp"] in g["grupper"]) or (k["slag"] == "data" and g["linjer"].get("datakabel"))]
                valda = ritade or val
            if len(valda) != 1:
                vad = (f"schakt «{', '.join(sorted(angivet))}» finns inte här" if angivet and not valda else
                       "ingen genomföring" if not valda else "flera möjliga genomföringar")
                fel.append(f"{per[under]['namn']} till {per[over]['namn']}: {vad} för {k['slag']} ({k['system']})")
                ut.setdefault((under, None), []).append(k)
                continue
            ut.setdefault((under, valda[0]["koppling"]), []).append(k)
    return ut, sorted(set(fel))


def nedstroms(planer, lista, borta):
    """{namn på kabel: kabel} för allt som blir utan när kablarna `borta` bryts: centralen de matar, dess grupper och matningar, och
    stativen med sina uttag i teleträdet."""
    ut = {k["namn"]: k for k in borta}
    nya = list(borta)
    via, _ = via_grupp(planer)
    while nya:
        k = nya.pop()
        if k["slag"] == "grupp":      # centraler längre ut på gruppens slinga
            for cid, (kalla, g) in via.items():
                if (kalla, g) == (k["fran"], k["grupp"]) and cid not in ut:
                    ut[cid] = {"namn": cid, "slag": "matning", "system": "el", "fran": kalla, "grupp": ""}
                    nya.append(ut[cid])
        if k["slag"] in ("matning", "stam"):
            for n in lista:
                if n["fran"] == k["namn"] and n["namn"] not in ut:
                    ut[n["namn"]] = n
                    nya.append(n)
    return ut


def i_schakt(planer, schakt):
    """Text: vad som går genom schaktet vid varje bjälklag, och vad som blir utan om det brinner av där."""
    lista, fel = kablar(planer)
    genom, fel2 = bjalklag(planer, lista)
    per = {p["niva"]: p for p in planer}
    ordning = sorted(per)
    par, halva = pilpar(planer)
    namn = sorted({g["koppling"] for v in par.values() for g in v})
    if schakt not in namn:
        return "\n".join([f"Schakt «{schakt}» finns inte. Schakt med pilpar: {', '.join(namn) or 'inga'}"] + halva)
    utan = [k for k in _utan_matning(planer)]
    oplacerade = sum(len(v) for (_, n), v in genom.items() if n is None)
    rader = [f"Schakt «{schakt}»"]
    for under in ordning[:-1]:
        g = [g for g in par.get(under, []) if g["koppling"] == schakt]
        if not g:
            continue
        over = ordning[ordning.index(under) + 1]
        ks = genom.get((under, schakt), [])
        rader.append(f"\n{per[under]['namn']} / {per[over]['namn']}: {len(ks)} kablar "
                     f"({sum(k['system'] == 'el' for k in ks)} el, {sum(k['system'] == 'tele' for k in ks)} tele)")
        ritat = {t: n for x in g for t, n in x["linjer"].items() if t != "datakabel" and n}
        if ritat:
            rader.append("  ritat men inte räknat: " + ", ".join(f"{n} {t}" for t, n in sorted(ritat.items())))
        drabbade = nedstroms(planer, lista, ks)
        c = sorted(k["namn"] for k in drabbade.values() if k["slag"] in ("matning", "stam"))
        morka = [k for k in drabbade.values() if k["slag"] == "grupp" and k["fran"] in c]      # räknas, de följer sin central
        gr = sorted(k["namn"] for k in drabbade.values() if k["slag"] == "grupp" and k["fran"] not in c)
        d = sum(k["slag"] == "data" for k in drabbade.values())
        rader.append(f"  brinner det av här blir utan: centraler och stativ {', '.join(c) or 'inga'}; grupper {', '.join(gr) or 'inga'}{f' och {len(morka)} grupper i de centralerna' if morka else ''}; {d} datakablar")
    if utan:
        rader.append(f"\nSvaret är inte komplett: {len(utan)} centraler eller stativ har ingen angiven matning och kan också beröras.")
    if oplacerade:
        rader.append(f"Svaret är inte komplett: {oplacerade} kablar har inget givet schakt.")
    brister = sorted(set(fel + fel2 + halva))
    if brister:
        rader += ["Svaret är inte komplett, detta är inte räknat eller inte rätt:"] + [f"  {f}" for f in brister]
    return "\n".join(rader)


def _utan_matning(planer):
    matas, _ = matningar(planer)
    ut = []
    for typer in (elplan.FORDELNINGSTYPER, elplan.TELE_STATIV):
        noder = _platser(planer, typer)
        if len(noder) > 1:
            ut += [i for i in noder if i not in matas and i not in matas.values() and i not in via_grupp(planer)[0]]
    return sorted(ut)


def pa_planet(kabel, under, niva):
    """Vad en kabel genom bjälklaget `under` gör när den kommer till planet `niva` (det ena sidan av bjälklaget, bort från källan)."""
    upp = niva > under
    vidare = any((n > niva) if upp else (n < niva) for n in kabel["mal"])
    slutar = niva in kabel["mal"]
    return "förgrenas" if slutar and vidare else "slutar" if slutar else "går förbi"


def lodratt_m(planer, kabel):
    """Höjden mellan källans plan och det plan längst bort, mellan kabelhöjderna. None när en höjd saknas. Vågrätt ingår inte."""
    per = {p["niva"]: p for p in planer}
    hojd = lambda n: None if per[n].get("golv_mm") is None or per[n].get("kabel_mm") is None else per[n]["golv_mm"] + per[n]["kabel_mm"]
    h = [hojd(n) for n in kabel["mal"] | {kabel["niva"]}]
    return None if None in h else round((max(h) - min(h)) / 1000.0, 1)


def tva_centraler(planer):
    """Upplysningar: en lägenhet eller ett kontor (rummens fält `enhet` i meta.rum) med apparater från flera centraler."""
    ut, har_enhet = [], False
    for p in planer:
        defs = p["pl"].get("grupper") or {}
        per_enhet = {}
        for o in filter(_apparat, _objekt(p)):
            rum = elplan.rum_post(p["pl"], o["x"], o["y"]) or {}
            lgh = re.match(r"(?i)lgh\s*\d+", str(rum.get("namn") or ""))
            enhet = str(rum.get("enhet") or (lgh[0] if lgh else "")).strip()
            central = str((defs.get(str(o.get("grupp") or "")) or {}).get("central") or "").strip()
            har_enhet = har_enhet or bool(enhet)
            if enhet and central:
                per_enhet.setdefault(enhet, set()).add(central)
        ut += [f"{p['namn']}, {e}: matas från flera centraler ({', '.join(sorted(c))})" for e, c in sorted(per_enhet.items()) if len(c) > 1]
    return ut if har_enhet else ["Inget rum har fältet enhet: kontrollen av två centraler i samma lägenhet eller kontor kan inte göras"]


def rapport(planer, noter=()):
    lista, fel = kablar(planer)
    genom, fel2 = bjalklag(planer, lista)
    _, halva = pilpar(planer)
    per = {p["niva"]: p for p in planer}
    ordning = sorted(per)
    rader = []
    for (under, namn), ks in sorted(genom.items(), key=lambda x: (x[0][0], x[0][1] or "")):
        over = ordning[ordning.index(under) + 1]
        rader.append(f"\nBjälklaget {per[under]['namn']} / {per[over]['namn']}, {f'schakt «{namn}»' if namn else 'UTAN GIVEN GENOMFÖRING'}: {len(ks)} kablar "
                     f"({sum(k['system'] == 'el' for k in ks)} el, {sum(k['system'] == 'tele' for k in ks)} tele)")
        for sida, niva in (("uppåt", over), ("nedåt", under)):
            dit = [k for k in ks if (k["niva"] <= under) == (sida == "uppåt")]
            if not dit:
                continue
            n = {v: sum(pa_planet(k, under, niva) == v for k in dit) for v in ("slutar", "förgrenas", "går förbi")}
            rader.append(f"  {sida} till {per[niva]['namn']}: {len(dit)} in, {n['slutar']} slutar, {n['förgrenas']} förgrenas, {n['går förbi']} går förbi")
    rader.append("\nStigande kablar (höjden mellan planen; vågrätt ingår inte):")
    data = {}
    for k in lista:
        if k["mal"] == {k["niva"]}:
            continue
        if k["slag"] == "data":
            data.setdefault((k["fran"], k["niva"], next(iter(k["mal"]))), []).append(k)
            continue
        h = lodratt_m(planer, k)
        rader.append(f"  {k['namn']:<22} {k['slag']:<8} från {k['fran']} ({per[k['niva']]['namn']})  {k['kabel'] or 'typ ej angiven'}"
                     f"  lodrätt {'!' if h is None else str(h).replace('.', ',') + ' m'}")
        for n in sorted(k["mal"]):
            till = k["till"][n]
            rader.append(f"      till {per[n]['namn']}: {', '.join(till[:4])}{f' och {len(till) - 4} till' if len(till) > 4 else ''}")
    for (fran, niva, mal), ks in sorted(data.items()):
        h = lodratt_m(planer, ks[0])
        rader.append(f"  {len(ks)} datakablar från {fran} ({per[niva]['namn']}) till {per[mal]['namn']}  lodrätt "
                     f"{'!' if h is None else str(h).replace('.', ',') + ' m'}")
    ritat = []
    for p in planer:
        for o in _objekt(p):
            if o.get("typ") in elplan.VANING_TYPER and not o.get("bef"):
                linjer = elplan.vaning_innehall(p["pl"], o)["linjer"]
                if linjer:
                    ritat.append(f"{p['namn']}, pil {o.get('id') or ''} «{o.get('koppling')}»: "
                                 + ", ".join(f"{n} {t}" for t, n in sorted(linjer.items())))
    if ritat:
        rader += ["\nRitade linjer vid pilarna (räknas inte som egna kablar här):"] + [f"  {r}" for r in ritat]
    for rubrik, rad in (("Att rätta", list(noter) + halva + fel + fel2), ("Upplysningar", tva_centraler(planer))):
        if rad:
            rader += [f"\n{rubrik}:"] + [f"  {r}" for r in rad]
    return "\n".join(rader)


def las_uppdrag(mapp):
    """Planen ur uppdragets projektfiler. Nivån ur `arbetsmodell.niva`, annars ur texten `arbetsmodell.vaning` (Källare 0, Plan n, Vind 99)."""
    planer, noter = [], []
    for f in sorted(Path(mapp).glob("elplan_projekt*.json")):
        elplan.satt_projekt(elplan.las_projektfil(f.resolve()))
        am = elplan.CFG.get("arbetsmodell") or {}
        niva = elplan.vaningsniva(elplan.CFG)
        if niva is None:
            noter.append(f"{f.name}: våningen är inte angiven, ritningen är inte med")
            continue
        if any(p["niva"] == niva for p in planer):
            noter.append(f"{f.name}: samma våning som en annan ritning, ritningen är inte med (delat plan stöds inte än)")
            continue
        pl = json.loads(json.dumps(elplan.las_placering()))
        planer.append({"namn": am.get("vaning") or f.stem, "niva": niva, "golv_mm": am.get("golv_mm"),
                       "kabel_mm": am.get("kabel_mm") or elplan.kabelhojd(pl)[0],
                       "standardtyp": elplan.CFG.get("kabeltyp_standard"), "pl": pl, "kedja": ritad_kedja(pl)})
    return planer, noter


if __name__ == "__main__":
    planer, noter = las_uppdrag(sys.argv[1])
    if sys.argv[2:3] == ["--schakt"]:
        print(i_schakt(planer, sys.argv[3]))
        raise SystemExit
    if len(sys.argv) <= 2:
        print(rapport(planer, noter))
        raise SystemExit
    vag = vag_till_kalla(planer, sys.argv[2])
    print(" ← ".join(vag))
    genom, _ = bjalklag(planer, kablar(planer)[0])
    for led in vag:      # vilka schakt kablarna på vägen går i
        namn = led.removeprefix("grupp ")
        schakt = sorted({n or "ej givet" for (_, n), ks in genom.items() for k in ks
                         if k["namn"] == namn or (k["slag"] == "grupp" and k["grupp"] == namn and k["fran"] in vag)
                         or (k["slag"] == "data" and k["namn"].rsplit("-", 1)[0] == namn)})
        if schakt:
            print(f"  kabeln till {led}: schakt {', '.join(schakt)}")
