"""Slår ihop två ändringar av samma placering, så att två som ritar samtidigt inte skriver över varandra.

    slaihop(bas, mitt, deras) -> (resultat, byten, notiser)

bas = det båda utgick från, mitt = det som kommer in nu, deras = det som redan ligger i filen. Det bara den ena ändrat tas med.
 En sak som en tog bort och den andra
ändrade behålls. Nya objekt eller nya grupper som fått samma namn på båda hållen är olika saker: de inkommande numreras om."""
import copy
import json
import re
from collections import Counter

SAKNAS = object()
LAGE = ("x", "y", "rot", "pts")      # hör ihop: annars kan ett objekt hamna där ingen satt det


def _nyckel(v):
    return json.dumps(v, sort_keys=True, ensure_ascii=False)


def _lika(a, b):
    return a is b if a is SAKNAS or b is SAKNAS else a == b


def _unik(lista, falt):
    v = [x.get(falt) for x in lista]
    return all(isinstance(i, str) and i for i in v) and len(set(v)) == len(v)


def _nasta_namn(namn, upptagna, bredd=1):
    m = re.match(r"^(.*?)(\d+)$", namn)
    stam, n, b = (m.group(1), int(m.group(2)), len(m.group(2))) if m else (namn + "-", 1, bredd)
    while True:
        n += 1
        nytt = f"{stam}{n:0{b}d}"
        if nytt not in upptagna:
            return nytt


def _byt_refs(pl, byt):
    """Allt som pekar på ett objekts id följer med när id:t byts (som tilldela_id)."""
    for o in pl.get("objekt") or []:
        m = o.get("matas_fran")
        if isinstance(m, str) and m in byt:
            o["matas_fran"] = byt[m]
    for g in (pl.get("grupper") or {}).values():
        if isinstance(g, dict) and str(g.get("central")) in byt:
            g["central"] = byt[str(g["central"])]
    for sl in ((pl.get("meta") or {}).get("dragning") or {}).values():
        for d in sl:
            for k in ("fran", "till"):
                if d.get(k) in byt:
                    d[k] = byt[d[k]]
            if d.get("genom"):
                d["genom"] = [byt.get(i, i) for i in d["genom"]]


def _krockar(bas, mitt, deras, notiser):
    """"""
    b_id = {o.get("id") for o in bas.get("objekt") or []}
    d_ny = {o["id"]: o for o in deras.get("objekt") or [] if o.get("id") and o["id"] not in b_id}
    upptagna = b_id | {o.get("id") for o in (deras.get("objekt") or []) + (mitt.get("objekt") or [])}
    byt = {}
    for o in mitt.get("objekt") or []:
        i = o.get("id")
        if i in d_ny and o != d_ny[i]:
            byt[i] = _nasta_namn(i, upptagna, 2)
            upptagna.add(byt[i])
            o["id"] = byt[i]
    if byt:
        _byt_refs(mitt, byt)
    bg, mg, dg = (p.get("grupper") or {} for p in (bas, mitt, deras))
    gbyt = {}
    for namn in [n for n in mg if n not in bg and n in dg]:
        if mg[namn] != dg[namn]:
            gbyt[namn] = _nasta_namn(namn, set(bg) | set(mg) | set(dg))
            mg[gbyt[namn]] = mg.pop(namn)
            notiser.append(f"Båda lade upp grupp {namn}. Din heter nu {gbyt[namn]}.")
        else:
            notiser.append(f"Båda lade upp grupp {namn} med samma uppgifter, och den räknas som en grupp. Kontrollera det.")
    for o in mitt.get("objekt") or []:
        if o.get("grupp") in gbyt:
            o["grupp"] = gbyt[o["grupp"]]
    if gbyt:      # ledningsdragningen och styrgrupperna pekar också på gruppens namn
        dr = (mitt.get("meta") or {}).get("dragning")
        if dr:
            mitt["meta"]["dragning"] = {gbyt.get(k, k): v for k, v in dr.items()}
        for g in mg.values():
            s = g.get("styr_grupper") if isinstance(g, dict) else None
            if isinstance(s, list):
                g["styr_grupper"] = [gbyt.get(x, x) for x in s]
            elif isinstance(s, str):
                g["styr_grupper"] = re.sub(r"[^,;\s]+", lambda m: gbyt.get(m.group(), m.group()), s)
    # två nya rum med samma namn men olika väggar är två rum
    br, mr, dr_ = ((p.get("meta") or {}).get("rum") or [] for p in (bas, mitt, deras))
    gamla = {r.get("namn") for r in br}
    deras_nya = {r.get("namn"): r for r in dr_ if r.get("namn") not in gamla}
    tagna = {r.get("namn") for r in br + mr + dr_}
    for r in mr:
        n = r.get("namn")
        if n in deras_nya and r != deras_nya[n]:
            r["namn"] = _nasta_namn(n, tagna) if re.search(r"\d$", n) else next(f"{n} {i}" for i in range(2, 999) if f"{n} {i}" not in tagna)
            tagna.add(r["namn"])
            notiser.append(f"Båda ritade ett rum som heter {n}. Ditt heter nu {r['namn']}.")
    return byt, gbyt


def _objekt_falt(b, m, d, namn, notiser):
    """Ett objekt som båda har: fält för fält, läget som en enhet."""
    ut = {}
    delar = [LAGE] + [(k,) for k in dict.fromkeys([*d, *m, *b]) if k not in LAGE]
    for del_ in delar:
        vb, vm, vd = ({k: x[k] for k in del_ if k in x} for x in (b, m, d))
        if vm == vb:
            v = vd
        else:
            v = vm
            if vd != vb and vd != vm:
                notiser.append(f"{namn}: båda ändrade {'läget' if del_ is LAGE else del_[0]}. Den senaste ändringen gäller.")
        ut.update(v)
    return ut


def _poster(bas, mitt, deras, falt, namnge, notiser):
    """Lista där varje post har ett unikt namn (objektens id)."""
    b, m, d = ({x[falt]: x for x in lista} for lista in (bas, mitt, deras))
    ut = []
    for k in [*d, *[k for k in m if k not in d]]:
        vb, vm, vd = b.get(k), m.get(k), d.get(k)
        if vm is not None and vd is not None:
            ut.append(_objekt_falt(vb or {}, vm, vd, namnge(k), notiser))
        else:
            kvar = vm if vd is None else vd
            if vb is None:
                ut.append(kvar)                      # ny hos den ena
            elif kvar != vb:
                ut.append(kvar)                      # den ena tog bort, den andra ändrade
                notiser.append(f"{namnge(k)}: en tog bort och en ändrade. Den finns kvar.")
    return ut


def _efter_innehall(bas, mitt, deras):
    """Har båda lagt till
    likadana räknas de en gång."""
    b, m, d = (Counter(map(_nyckel, lista)) for lista in (bas, mitt, deras))
    bort, ut = b - m, []
    for x in deras:
        k = _nyckel(x)
        if bort[k] > 0:
            bort[k] -= 1
        else:
            ut.append(x)
    post = {_nyckel(x): x for x in mitt}
    for k, n in (m - b).items():
        ut += [post[k]] * max(0, n - (d - b)[k])
    return ut


def _varde(b, m, d, vag, notiser):
    if _lika(m, d) or _lika(m, b):
        return d
    if _lika(d, b):
        return m
    if m is SAKNAS or d is SAKNAS:
        notiser.append(f"{vag}: en tog bort och en ändrade. Den finns kvar.")
        return d if m is SAKNAS else m
    if isinstance(m, dict) and isinstance(d, dict):
        b = b if isinstance(b, dict) else {}
        if vag == "meta.id_nasta":
            return {k: max(m.get(k, 0), d.get(k, 0)) for k in [*d, *m]}
        ut = {}
        for k in dict.fromkeys([*d, *m]):
            v = _varde(b.get(k, SAKNAS), m.get(k, SAKNAS), d.get(k, SAKNAS), f"{vag}.{k}" if vag else k, notiser)
            if v is not SAKNAS:
                ut[k] = v
        return ut
    if isinstance(m, list) and isinstance(d, list):
        b = b if isinstance(b, list) else []
        allt = b + m + d
        if all(isinstance(x, dict) for x in allt):
            if vag == "objekt":
                med = [[x for x in lista if x.get("id")] for lista in (b, m, d)]
                utan = [[x for x in lista if not x.get("id")] for lista in (b, m, d)]
                return _poster(*med, "id", str, notiser) + _efter_innehall(*utan)
            for falt in ("id", "namn"):
                if all(_unik(lista, falt) for lista in (b, m, d)):
                    return _poster(b, m, d, falt, lambda k: f"{vag} {k}", notiser)
            return _efter_innehall(b, m, d)
    notiser.append(f"{vag}: båda ändrade. Den senaste ändringen gäller.")
    return m


def slaihop(bas, mitt, deras, nya_byter_namn=True):
    bas, mitt, deras = bas or {}, copy.deepcopy(mitt), copy.deepcopy(deras)
    notiser = []
    byt, gbyt = _krockar(bas, mitt, deras, notiser) if nya_byter_namn else ({}, {})
    res = _varde(bas, mitt, deras, "", notiser)
    return res, {"id": byt, "grupp": gbyt}, list(dict.fromkeys(notiser))
