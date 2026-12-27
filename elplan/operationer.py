"""Vad en sparning ändrade, som enskilda åtgärder: en per objekt, grupp och inställning.

    skillnad(fore, efter) -> åtgärder        tillampa(fore, åtgärder) == efter

Varje åtgärd bär hela posten före och efter, så att historiken går att läsa, spela upp och kontrollera."""
import copy

SARSKILDA = ("objekt", "grupper", "meta")


def _id_lista(pl):
    """Objektens id i ordning, eller None när något saknar id eller två har samma (då jämförs hela listan)."""
    ids = [o.get("id") for o in pl.get("objekt") or []]
    return ids if all(isinstance(i, str) and i for i in ids) and len(set(ids)) == len(ids) else None


def _op(sort, nyckel, a, b):
    op = {"sort": sort, "id": nyckel}
    if nyckel in a:
        op["fore"] = a[nyckel]
    if nyckel in b:
        op["efter"] = b[nyckel]
    return op


def _par(sort, a, b):
    return [_op(sort, k, a, b) for k in dict.fromkeys([*a, *b]) if (k in a) != (k in b) or a[k] != b[k]]


def skillnad(fore, efter):
    fore, efter = fore or {}, efter or {}
    ut = []
    ia, ib = _id_lista(fore), _id_lista(efter)
    if ia is None or ib is None:
        if fore.get("objekt") != efter.get("objekt") or ("objekt" in fore) != ("objekt" in efter):
            ut.append(_op("lista", "objekt", fore, efter))
    else:
        ut += _par("objekt", {o["id"]: o for o in fore.get("objekt") or []}, {o["id"]: o for o in efter.get("objekt") or []})
        kvar = set(ib)
        gamla = set(ia)
        blir = [i for i in ia if i in kvar] + [i for i in ib if i not in gamla]
        if blir != ib:
            ut.append({"sort": "ordning", "id": "objekt", "fore": ia, "efter": ib})
    ut += _par("grupp", fore.get("grupper") or {}, efter.get("grupper") or {})
    ut += _par("meta", fore.get("meta") or {}, efter.get("meta") or {})
    ut += _par("topp", {k: v for k, v in fore.items() if k not in SARSKILDA}, {k: v for k, v in efter.items() if k not in SARSKILDA})
    for k in SARSKILDA:      # en tom del som kommit till eller försvunnit
        if (k in fore) != (k in efter) and not (fore.get(k) or efter.get(k)):
            ut.append(_op("finns", k, fore, efter))
    return ut


def tillampa(pl, atgarder, kopiera=True):
    ut = copy.deepcopy(pl or {}) if kopiera else (pl or {})
    for op in atgarder:
        s, k, finns = op["sort"], op["id"], "efter" in op
        v = copy.deepcopy(op.get("efter"))
        if s in ("lista", "topp", "finns"):
            if finns:
                ut[k] = v
            else:
                ut.pop(k, None)
        elif s == "objekt":
            lista = ut.setdefault("objekt", [])
            i = next((i for i, o in enumerate(lista) if o.get("id") == k), None)
            if not finns:
                if i is not None:
                    del lista[i]
            elif i is None:
                lista.append(v)
            else:
                lista[i] = v
        elif s == "ordning":
            per = {o["id"]: o for o in ut.get("objekt") or []}
            ut["objekt"] = [per[i] for i in v if i in per]
        else:
            d = ut.setdefault("grupper" if s == "grupp" else "meta", {})
            if finns:
                d[k] = v
            else:
                d.pop(k, None)
    return ut


def beskriv(atgarder):
    """En rad om vad som ändrades, för historiken."""
    n = {"nytt": 0, "flyttat": 0, "ändrat": 0, "borttaget": 0}
    grupper, meta, lista = [], [], False
    for op in atgarder:
        s = op["sort"]
        if s == "objekt":
            a, b = op.get("fore"), op.get("efter")
            if a is None:
                n["nytt"] += 1
            elif b is None:
                n["borttaget"] += 1
            elif any(a.get(k) != b.get(k) for k in ("x", "y", "pts")):
                n["flyttat"] += 1
            else:
                n["ändrat"] += 1
        elif s == "grupp":
            grupper.append(op["id"])
        elif s == "meta" and op["id"] != "id_nasta":
            meta.append({"rum": "rum", "dragning": "ledningsdragning"}.get(op["id"], op["id"]))
        elif s == "lista":
            lista = True
    delar = [f"{v} objekt {k}" for k, v in n.items() if v]
    if grupper:
        delar.append("grupp " + ", ".join(grupper[:6]) + (" m.fl." if len(grupper) > 6 else ""))
    if meta:
        delar.append("ändrat: " + ", ".join(meta[:6]))
    if lista and not delar:
        delar.append("objekt ändrade")
    return "; ".join(delar) or "mindre ändring"
