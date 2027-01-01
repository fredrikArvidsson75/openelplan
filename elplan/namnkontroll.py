"""Vid varje utlämning (export, granskning, leverans) binds kabelnumren, och namnen skrivs i ett facit bredvid ritningen
(`<placering>_namnfacit.json`). Före nästa utlämning jämförs de nya namnen mot allt som någonsin lämnats:
  stopp  samma sak har fått ett nytt namn, eller ett utlämnat namn pekar på något annat, eller två saker heter likadant
  lista  nya och utgångna namn, ändrad säkring eller kabeltyp
Ett stopp går att godkänna (`--godkann-namn`, eller Ja i sidans fråga); det godkända skrivs i facit med datum.
Saker känns igen på objektets fasta nyckel (uid), inte på namnet."""
import copy
import datetime
import json
from collections import Counter
from pathlib import Path


class NamnAndrade(ValueError):
    pass


def facit_fil(E):
    p = E.PLACERING_FIL
    return p.with_name(p.stem + "_namnfacit.json")


def las_facit(E):
    f = facit_fil(E)
    if not f.exists():
        return {"utlamningar": []}
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        assert isinstance(d["utlamningar"], list)
        return d
    except (ValueError, KeyError, AssertionError) as e:
        raise ValueError(f"Namnfacit går inte att läsa ({f}): {e}. Inget skrivs förrän filen är rättad.")


def namnen(E, pl):
    """"""
    pid = copy.deepcopy(pl)
    E.tilldela_id(pid)
    saker = {o["uid"]: {"namn": o["id"], "typ": o.get("typ"), "grupp": o.get("grupp") or ""}
             for o in pid.get("objekt", []) if o.get("id") and not o.get("bef")}
    uid_av = {o["id"]: o["uid"] for o in pid.get("objekt", []) if o.get("id")}
    egen = Path(E.CFG.get("_fil") or "").name
    # en kabel på en annan ritning ska kännas igen på samma nycklar, vilken av ritningarna man än står på
    andras = {}
    for f, _, p in E._syskonprojekt():
        q = copy.deepcopy(p)
        E.tilldela_id(q)
        andras[f] = {o["id"]: o["uid"] for o in q.get("objekt", []) if o.get("id")}
    gemensamt = {k: v for m in andras.values() for k, v in m.items()}
    rader = E._kabellista_rakna(copy.deepcopy(pid))      # hela listan med datakablarna; _par säger vilken kabel raden är
    nycklar = E._unika([f"{r.get('_fil') or egen}|{r['_par']}" if r.get("_par") else None for r in rader])
    kablar = {}
    for r, n in zip(rader, nycklar):
        if not r["grupp"]:      # matarkabel (heter som det matade objektet) eller fri kabellinje
            bas, _, lopnr = r["id"].rpartition("-")      # datakabel: uttagets namn och löpnummer (B3X101-03-2)
            if not n:
                n = (f"mat|{uid_av[r['id']]}" if r["id"] in uid_av else
                     f"data|{uid_av[bas]}|{lopnr}" if bas in uid_av else f"linje|{r['id']}")
        if not n:
            continue
        egna = andras.get(r.get("_fil"), uid_av)
        andar = [{**gemensamt, **uid_av, **egna}.get(str(r.get(f, "")).split(" ")[0], str(r.get(f, ""))) for f in ("fran", "till")]      # vilka saker, inte vad de heter
        kablar[n] = {"namn": r["id"], "fran": r.get("fran", ""), "till": r.get("till", ""), "andar": andar,
                     "sakring": r.get("sakring", ""), "kabel": r.get("kabel", "")}
    return {"saker": saker, "kablar": kablar, "_dubbla": sorted(
        [i for i, n in Counter(o["id"] for o in pid.get("objekt", []) if o.get("id") and not o.get("bef")).items() if n > 1]
        + [i for i, n in Counter(r["id"] for r in rader if r.get("fran") or r.get("till")).items() if n > 1])}


def _andar(nyckel, v):
    """Det kabeln går mellan, som fasta nycklar. Kabeln genom en armaturränna har en rad för hela rännan: där räknas bara starten."""
    namn = v.get("andar") or []
    return namn[:1] if nyckel.split("#")[0].endswith("|ranna") else sorted(namn)


def _historik(facit, sort):
    """Per sak det senast utlämnade, och per namn den sak det senast stod för."""
    senast, agare = {}, {}
    for u in facit["utlamningar"]:
        for k, v in u[sort].items():
            senast[k] = {**v, "datum": u["datum"]}
            agare[v["namn"]] = (k, u["datum"])
    return senast, agare


def syskon(E):
    """(projektfil, placeringsfil, placering) för uppdragets andra ritningar."""
    return [(f, Path(c["arbetsmapp"]) / c["placering_fil"], p) for f, c, p in E._syskonprojekt()]


def syskonhistorik(E):
    """De andra ritningarnas utlämnade kablar: samma kabel står i båda underlagen, så ett nummer får inte byta betydelse mellan dem."""
    ut = []
    for _, fil, _ in syskon(E):
        f = fil.with_name(fil.stem + "_namnfacit.json")
        if f.exists():
            for u in json.loads(f.read_text(encoding="utf-8"))["utlamningar"]:
                ut.append({**u, "saker": {}, "kablar": {k: v for k, v in u["kablar"].items() if k.startswith("elplan_projekt")}})
    return ut


def tidigare_utskick(E, facit):
    """Rader om handlingar som skickats innan facit fanns: dagens nummer kan skilja från dem mottagaren har."""
    if facit["utlamningar"]:
        return []
    try:
        import projektmapp
        mapp = projektmapp._rot(E) / projektmapp.mall()["roller"]["leverans"]
        skickat = sorted(p.name for p in mapp.iterdir() if p.is_dir()) if mapp.is_dir() else []
    except (OSError, ValueError, KeyError):
        return []
    return [f"Handlingar har skickats tidigare («{skickat[-1]}») men står inte i namnfacit: dagens nummer kan skilja från mottagarens."] if skickat else []


def bind_syskon(E):
    """Efter en utlämning: de andra ritningarnas kedjor binds i den ordning de stod i listan. Bara i ett riktigt uppdrag (en prövning
    med utbytt placeringsfil rör aldrig syskonens filer)."""
    cfg = E.CFG
    if not (cfg.get("arbetsmapp") and cfg.get("placering_fil")
            and E.PLACERING_FIL.resolve() == (Path(cfg["arbetsmapp"]) / cfg["placering_fil"]).resolve()):
        return
    for _, fil, p in syskon(E):
        q = copy.deepcopy(p)
        E.las_kabelordningen(q)
        if q != p:
            tmp = fil.with_name(fil.name + ".tmp")
            tmp.write_text(json.dumps(q, ensure_ascii=False, indent=1), encoding="utf-8")
            E.ersatt_fil(tmp, fil)


def jamfor(facit, nu, andra=()):
    """(stopp, besked): två listor med rader i klartext."""
    stopp = [f"Två saker heter {i}." for i in nu.get("_dubbla", [])]
    besked = []
    for sort, vad in (("saker", "Objektet"), ("kablar", "Kabeln")):
        senast, agare = _historik({"utlamningar": sorted([*andra, *facit["utlamningar"]], key=lambda u: (u["datum"], u.get("tid", "")))}, sort)
        for k, v in nu[sort].items():
            g = senast.get(k)
            var = f" ({v['fran']} → {v['till']})" if v.get("fran") or v.get("till") else ""
            if g and g["namn"] != v["namn"]:
                stopp.append(f"{vad} {g['namn']} (utlämnad {g['datum']}) heter nu {v['namn']}{var}.")
            elif not g and v["namn"] in agare and agare[v["namn"]][0] != k:
                gk = senast[agare[v["namn"]][0]]
                forr = f" ({gk['fran']} → {gk['till']})" if gk.get("fran") or gk.get("till") else ""
                stopp.append(f"Namnet {v['namn']} stod {agare[v['namn']][1]} för något annat{forr}, nu{var or ' för ett nytt objekt'}.")
            elif g and sort == "kablar" and _andar(k, g) != _andar(k, v):
                stopp.append(f"Kabeln {v['namn']} går nu {v['fran'] or '?'} → {v['till'] or '?'}; utlämnad {g['datum']} gick den "
                             f"{g['fran'] or '?'} → {g['till'] or '?'}.")
            if g:
                for f, ord_ in (("sakring", "säkring"), ("kabel", "kabeltyp"), ("grupp", "grupp"), ("typ", "typ")):
                    if f in v and f in g and g[f] != v[f]:
                        besked.append(f"{v['namn']}: {ord_} {g.get(f) or 'tom'} → {v[f] or 'tom'}.")
        if facit["utlamningar"]:
            sista = facit["utlamningar"][-1][sort]
            borta = sorted(v["namn"] for k, v in sista.items() if k not in nu[sort])
            nya = sorted(v["namn"] for k, v in nu[sort].items() if k not in senast)
            if sort == "saker" and nya and all("rekonstruerad" in u.get("sort", "") for u in facit["utlamningar"]):
                besked.append(f"{len(nya)} objekt saknas i facit (det byggdes ur kabellistan): deras namn är inte jämförda.")
                nya = []
            if borta:
                besked.append(f"Utgått: {', '.join(borta)}.")
            if nya:
                besked.append(f"Nytt: {', '.join(nya)}.")
    return stopp, besked


def rapport(E, pl):
    """Texten för --namnkontroll. Skriver ingenting."""
    facit = las_facit(E)
    prov = copy.deepcopy(pl)
    E.las_kabelnumren(prov)
    stopp, besked = jamfor(facit, namnen(E, prov), syskonhistorik(E))
    stopp = tidigare_utskick(E, facit) + stopp
    if not facit["utlamningar"]:
        return "Ingen utlämning finns i facit ännu: det finns inget att jämföra med." + "".join("\n  STOPP " + t for t in stopp)
    sist = facit["utlamningar"][-1]
    huvud = (f"{len(stopp)} namn har ändrats sedan utlämningen {sist['datum']}:" if stopp
             else f"Inga namn har ändrats sedan utlämningen {sist['datum']}.")
    return "\n".join([huvud] + ["  STOPP " + t for t in stopp] + ["  " + t for t in besked])


def forbered(E, pl, godkann=False):
    """Före en utlämning: binder kabelordning och kabelnummer i pl och jämför med facit. Skriver ingen fil; den som anropar sparar pl
    och kör bokfor när handlingarna finns. NamnAndrade när ett utlämnat namn har flyttat och det inte godkänts."""
    facit = las_facit(E)
    E.las_kabelnumren(pl)
    nu = namnen(E, pl)
    stopp, besked = jamfor(facit, nu, syskonhistorik(E))
    stopp = tidigare_utskick(E, facit) + stopp
    if stopp and not godkann:
        raise NamnAndrade("Namn har ändrats sedan en tidigare utlämning, ingenting skrevs:\n" + "\n".join(stopp[:40])
                          + (f"\n… och {len(stopp) - 40} till." if len(stopp) > 40 else ""))
    sist = facit["utlamningar"][-1]["datum"] if facit["utlamningar"] else ""
    rad = ("Första utlämningen: namnen är nu bundna." if not sist else
           f"{len(stopp)} godkända namnändringar sedan {sist}." if stopp else f"Inga namn har bytt ägare sedan {sist}.")
    return {"nu": nu, "godkanda": stopp, "besked": besked, "rad": "\n".join([rad] + besked[:15])}


def bokfor(E, forberedd, sort):
    facit = las_facit(E)
    nu = forberedd["nu"]
    post = {"datum": datetime.date.today().isoformat(), "tid": datetime.datetime.now().strftime("%H:%M:%S"), "sort": sort,
            "saker": nu["saker"], "kablar": nu["kablar"]}
    if forberedd["godkanda"]:
        post["godkanda"] = forberedd["godkanda"]
    sista = facit["utlamningar"][-1] if facit["utlamningar"] else {}
    if sista.get("saker") == post["saker"] and sista.get("kablar") == post["kablar"] and sista.get("sort") == sort:
        return
    facit["utlamningar"].append(post)
    f = facit_fil(E)
    tmp = f.with_name(f.name + ".tmp")
    tmp.write_text(json.dumps(facit, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(f)
    bind_syskon(E)
