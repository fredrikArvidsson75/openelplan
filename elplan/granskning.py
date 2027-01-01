# -*- coding: utf-8 -*-
"""Varje rosa eller gul ruta kostade 8-15 verktygsanrop: ett skript för att läsa planen, ett för säkerhetskopia och ändring, en hel export för att
se resultatet, ett klipp ur PDF:en, en loggrad. Här är det ett anrop per steg, med korta svar.

    python -X utf8 mallar/elplan/granskning.py [--projekt FIL] [--placering KOPIA.json] gr [--alla]
        Öppna granskningsrutor, en rad var (id, status, blad, början av texten). --alla tar med de lösta.

    python -X utf8 mallar/elplan/granskning.py [--projekt FIL] fraga VÄLJARE... [--max N]
        Smalt urval ur placeringen, skrivskyddat. Väljare (flera = alla ska stämma):
          ID                 ett objekt, med all data och gruppens uppgifter     (XD101-118)
          GR50               objekten inom granskningsrutan                       (GR50)
          x0,y0,x1,y1        objekten inom en ruta (mm)
          nara:x,y,r         objekten inom r mm från en punkt
          falt=värde         objekt vars fält har exakt värdet                    (typ=uttag_dubbel, grupp=202-G2; typ=a,b = något av dem)
          falt~text          objekt vars fält innehåller texten                   (anm~tvätt)
          sammanfatta        antal per typ och grupp i stället för en rad per objekt
        Långa svar skrivs till en fil; sökvägen står sist.

    python -X utf8 mallar/elplan/granskning.py [--projekt FIL] utsnitt MÅL... [--blad kraft] [--zoom N] [--marginal MM] [--fore [FIL]]
        Ritar planen som den ser ut nu (samma väg som PDF-exporten) och klipper ut MÅL som PNG. MÅL är GR50, ett objekt-id eller x0,y0,x1,y1.
        Flera MÅL ger ett montage. --fore ritar samma utsnitt ur planen som den såg ut före senaste `andra` (eller FIL) bredvid: före och efter.
        Bladet tas ur granskningsrutan, annars --blad (standard kraft).

    python -X utf8 mallar/elplan/granskning.py [--projekt FIL] andra [--namn TEXT] [--torr] [--visa MÅL ...] ÅTGÄRD...
        Säkerhetskopia, ändring, sparning, loggning av ändringen och en rad som kvitto. Åtgärder, i ordning:
          flytta VÄLJARE... dx,dy            flytta objekten (x, y, linjens punkter, bollens anvisning) relativt, mm. VÄLJARE som i `fraga`, flera
                                             objekt i en åtgärd: typ=tomror anm~"genom väggen" 0,50 · typ=central,datauttag -50,0 · TOR-02,TOR-03 0,50.
                                             Håltagningar som bara de flyttade linjerna går genom följer med. Kvittot säger vad som BERÖRS men inte
                                             flyttades: ledningar med ändpunkt vid objekten (eller vid symbolens anslutningspunkt) och sträckor i egen dragning.
                                             --gummiband drar med dem (ett lodrätt eller vågrätt första ben förblir det, ett snett flyttas parallellt;
                                             SNEDA = ben som ändå byter riktning och ska ritas om). --bild visar före/efter vid de ändrade objekten (högst 12).
                                             --kontroll räknar Elplans varningar före och efter och visar vad som tillkommit.
          till ID x,y                        flytta ett objekt till ett läge, mm
          satt ID falt=värde [falt=värde]    sätt fält (JSON: rot=90, grupp="202-G2", falt=null tar bort fältet)
          satt VÄLJARE... : falt=värde       samma på flera objekt (kolon mellan väljare och fält)
          ta-bort ID                         ta bort objektet
          ny TYP x,y [falt=värde ...]        nytt objekt, id sätts av OpenElplan
          gr GRnn falt=värde ...             ändra eller skapa granskningsruta (status=åtgärdat text="..." ruta=[x0,y0,x1,y1] blad=kraft)
        andra --visa GR50 ...                 sparar ändringen och ger direkt före/efter-bilden vid GR50 (ett anrop i stället för `andra` + `utsnitt --fore`)
        andra --ångra                         lägger tillbaka kopian från senaste `andra` (nuvarande läge sparas först som kopia)

    python -X utf8 mallar/elplan/granskning.py [--projekt FIL] intern [--plan FIL ...] [--byt] [--namn TEXT] [--ingen-word]
        Exporterar hela serien till en tillfällig mapp (planens egen projektfil och planerna i `kompletterande_ritningar`, parallellt), skriver om
        handlingsförteckningen och gör PDF av Word-handlingarna, och jämför varje fil pixel för pixel med Intern Granskning. Utan --byt bara
        rapporten (lika, SKILJER, NY, och sådant som inte byggs här, som huvudledningsschemat). Med --byt läggs de gamla filerna i old/ som
        <datum>_<tid>_fore_<namn>_<fil> och de nya tar deras plats; filer som är lika rörs inte.

Rör inte placeringen utom i `andra`. Kopian läggs i Modell/_backup/ som placering_<datum>_<tid>_fore_<namn>.json, som övriga kopior."""
import argparse
import copy
import datetime
import json
import math
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import elplan as E  # noqa: E402

UT = Path(tempfile.gettempdir()) / "elplan_granskning"      # PNG och långa svar
MAX_RADER = 40
RUTA_RE = re.compile(r"^-?\d+(\.\d+)?(,-?\d+(\.\d+)?){3}$")
PUNKT_RE = re.compile(r"^-?\d+(\.\d+)?,-?\d+(\.\d+)?$")
# fält som är koordinater och flyttar med objektet
_PUNKTFALT = ("boll",)
_PUNKTLISTOR = ("boll_fler", "ledning_via")


# ----------------------------------------------------------------- planen och dess läge
_PROJEKT = None      # projektfilen som angavs på kommandoraden; skickas vidare till underprocesser


def oppna(projekt=None):
    """Öppnar projektet (--projekt eller det som senast användes i OpenElplan) och ger (placering, bakgrund)."""
    if not projekt:
        f = E.senaste_fil()
        projekt = f.read_text(encoding="utf-8").strip() if f.exists() else ""
    E.oppna_projekt(projekt, spara_senaste=False)
    return E.las_placering(), E.las_bakgrund()


def pos(o):
    """[x, y] i mm för ett objekt (första punkten på en linje), annars None."""
    if o.get("pts"):
        return [float(o["pts"][0][0]), float(o["pts"][0][1])]
    if "x" in o and "y" in o:
        return [float(o["x"]), float(o["y"])]
    return None


def rum_vid(pl, p):
    """Namnet på det minsta rum (meta.rum) som innehåller punkten, annars ''."""
    bast, bast_a = "", None
    for r in (pl.get("meta") or {}).get("rum") or []:
        k = r.get("kontur") or []
        if len(k) == 4 and k[0] <= p[0] <= k[2] and k[1] <= p[1] <= k[3]:
            a = (k[2] - k[0]) * (k[3] - k[1])
            if bast_a is None or a < bast_a:
                bast, bast_a = r.get("namn", ""), a
    return bast


def hitta(pl, id_):
    """Objektet med id (skiftläge likgiltigt) eller None."""
    s = str(id_).strip().lower()
    return next((o for o in pl.get("objekt", []) if str(o.get("id", "")).lower() == s), None)


def granskningsruta(pl, gid):
    """Granskningsposten med id eller None."""
    s = str(gid).strip().upper()
    return next((g for g in (pl.get("meta") or {}).get("granskning") or [] if str(g.get("id", "")).upper() == s), None)


def _norm(ruta):
    a, b, c, d = (float(v) for v in ruta)
    return [min(a, c), min(b, d), max(a, c), max(b, d)]


def gr_ruta(pl, g, marginal=0.0):
    """Granskningspostens yta [x0, y0, x1, y1] i mm: ruta, annars plats ±1500 mm, annars objektens ytterkanter ±400 mm; None när posten saknar läge."""
    if isinstance(g.get("ruta"), list) and len(g["ruta"]) == 4:
        r = _norm(g["ruta"])
    elif isinstance(g.get("plats"), list) and len(g["plats"]) == 2:
        r = [g["plats"][0] - 1500, g["plats"][1] - 1500, g["plats"][0] + 1500, g["plats"][1] + 1500]
    else:
        p = [pos(o) for o in (hitta(pl, i) for i in g.get("objekt") or []) if o]
        p = [q for q in p if q]
        if not p:
            return None
        r = [min(q[0] for q in p) - 400, min(q[1] for q in p) - 400, max(q[0] for q in p) + 400, max(q[1] for q in p) + 400]
    return [r[0] - marginal, r[1] - marginal, r[2] + marginal, r[3] + marginal]


# ----------------------------------------------------------------- fraga
def _tal(s):
    return [float(v) for v in s.split(",")]


def _varde(s):
    try:
        return json.loads(s)
    except ValueError:
        return s


def _rad(pl, o):
    p = pos(o)
    delar = [str(o.get("id") or "-"), str(o.get("typ")), f"({p[0]:.0f},{p[1]:.0f})" if p else "(-)"]
    if o.get("rot"):
        delar.append(f"rot {o['rot']}")
    if o.get("grupp"):
        delar.append(str(o["grupp"]))
    if p:
        r = rum_vid(pl, p)
        if r:
            delar.append(r)
    for k in ("bef", "forslag", "fast", "dold"):
        if o.get(k):
            delar.append(k)
    return " ".join(delar)


def _fullt(pl, o):
    ut = {k: v for k, v in o.items() if v not in (None, "", [], {})}
    rad = json.dumps(ut, ensure_ascii=False, indent=1)
    g = (pl.get("grupper") or {}).get(o.get("grupp") or "")
    if g:
        rad += "\ngrupp " + str(o["grupp"]) + ": " + json.dumps({k: g[k] for k in ("sakring", "matar", "kabel", "central") if g.get(k)}, ensure_ascii=False)
    if pos(o):
        rad += "\nrum: " + (rum_vid(pl, pos(o)) or "-")
    rad += _hanger_ihop(pl, o)
    return rad


def _hanger_ihop(pl, o):
    """Rader om det som hänger ihop med objektet men inte står i dess egen data: håltagningar som linjen går genom (meta.genomforingar), sträckor i
    egen dragning (meta.dragning) som börjar eller slutar vid det, ledningar och rör med en ändpunkt vid det, och granskningsposter som nämner det."""
    ut = []
    oid = str(o.get("id") or "")
    if o.get("pts") and len(o["pts"]) >= 2:
        for h in (pl.get("meta") or {}).get("genomforingar") or []:
            k = h.get("kontur")
            if isinstance(k, list) and len(k) == 4 and _korsar(o["pts"], _norm(k)):
                ut.append(f"håltagning: kontur {k}" + (f", boll «{h['boll_text']}»" if h.get("boll_text") else "") + (f", text «{h['text']}»" if h.get("text") else ""))
    if oid:
        drag = [f"{g} {d.get('fran')}→{d.get('till')}" for g, st in ((pl.get("meta") or {}).get("dragning") or {}).items() if isinstance(st, list) for d in st
                if oid in (str(d.get("fran")), str(d.get("till")))]
        if drag:
            ut.append(f"egen dragning (meta.dragning): {_kort_lista(drag, 4)}")
        gr = [g["id"] for g in (pl.get("meta") or {}).get("granskning") or [] if oid in [str(x) for x in g.get("objekt") or []]]
        if gr:
            ut.append("granskningsposter: " + ", ".join(gr))
    syms = {x["id"]: x for x in E.symboler()}
    ank = _ankare(o, syms, float(pl.get("ritningsskala") or E.CFG["ritningsskala"]))
    ber = [x.get("id") for x in pl.get("objekt", []) if x is not o and x.get("pts") and len(x["pts"]) >= 2
           and any(math.hypot(x["pts"][e][0] - a[0], x["pts"][e][1] - a[1]) <= TOL_ANSLUTNING for e in (0, -1) for a in ank)]
    if ber:
        ut.append(f"ledningar med ändpunkt vid det: {_kort_lista(ber, 8)}")
    return ("\n" + "\n".join(ut)) if ut else ""


def urval(pl, valjare):
    """([objekt], rubrik, bara_ett_id): objekten som alla väljare släpper igenom. Okänd väljare ger ValueError."""
    objekt = list(pl.get("objekt", []))
    rubrik, ett = [], None
    for v in valjare:
        if v == "sammanfatta":
            continue
        if RUTA_RE.match(v):
            x0, y0, x1, y1 = _norm(_tal(v))
            objekt = [o for o in objekt if pos(o) and x0 <= pos(o)[0] <= x1 and y0 <= pos(o)[1] <= y1]
            rubrik.append(f"ruta {v}")
        elif v.startswith("nara:"):
            x, y, r = _tal(v[5:])
            objekt = [o for o in objekt if pos(o) and math.hypot(pos(o)[0] - x, pos(o)[1] - y) <= r]
            rubrik.append(f"inom {r:g} mm från ({x:g},{y:g})")
        elif re.fullmatch(r"GR\d+", v, re.I):
            g = granskningsruta(pl, v)
            if not g:
                raise ValueError(f"Ingen granskningspost {v}.")
            r = gr_ruta(pl, g)
            if r is None:
                raise ValueError(f"{v} har varken ruta, plats eller objekt.")
            if g.get("objekt"):
                ids = {str(i).lower() for i in g["objekt"]}
                objekt = [o for o in objekt if str(o.get("id", "")).lower() in ids or (pos(o) and r[0] <= pos(o)[0] <= r[2] and r[1] <= pos(o)[1] <= r[3])]
            else:
                objekt = [o for o in objekt if pos(o) and r[0] <= pos(o)[0] <= r[2] and r[1] <= pos(o)[1] <= r[3]]
            rubrik.append(f"{g['id']} ({g.get('status', '')}, blad {g.get('blad', '-')}): {str(g.get('rubrik') or g.get('text', ''))[:90]}")
        elif "~" in v and "=" not in v.split("~")[0]:
            k, t = v.split("~", 1)
            objekt = [o for o in objekt if t.lower() in str(o.get(k, "")).lower()]
            rubrik.append(f"{k} innehåller «{t}»")
        elif "=" in v:
            k, t = v.split("=", 1)
            tt = t.split(",")      # typ=central,datauttag: något av värdena
            objekt = [o for o in objekt if str(o.get(k, "")) in tt]
            rubrik.append(f"{k} = {t}")
        elif "," in v and not PUNKT_RE.match(v):
            ids = [t.strip().lower() for t in v.split(",") if t.strip()]
            saknas = [t for t in ids if not hitta(pl, t)]
            if saknas:
                raise ValueError(f"Okänd väljare: inget objekt med id {', '.join(saknas)}.")
            objekt = [o for o in objekt if str(o.get("id", "")).lower() in ids]
            rubrik.append(f"id {v}")
        else:
            o = hitta(pl, v)
            if not o:
                raise ValueError(f"Okänd väljare «{v}»: inget objekt med det id:t.")
            ett = o
            objekt = [x for x in objekt if x is o]
            rubrik.append(f"id {o['id']}")
    return objekt, ", ".join(rubrik) or "alla", ett


def fraga_text(pl, valjare):
    """Svaret på en fråga som en lista rader (utan begränsning)."""
    objekt, rubrik, ett = urval(pl, valjare)
    if "sammanfatta" in valjare:
        per_typ, per_grupp = {}, {}
        for o in objekt:
            per_typ[o.get("typ")] = per_typ.get(o.get("typ"), 0) + 1
            if o.get("grupp"):
                per_grupp[o["grupp"]] = per_grupp.get(o["grupp"], 0) + 1
        rader = [f"{len(objekt)} objekt ({rubrik})", "per typ: " + ", ".join(f"{k} {n}" for k, n in sorted(per_typ.items(), key=lambda x: -x[1]))]
        if per_grupp:
            rader.append("per grupp: " + ", ".join(f"{k} {n}" for k, n in sorted(per_grupp.items())))
        return rader
    if ett is not None and len(valjare) == 1:
        return [_fullt(pl, ett)]
    return [f"{len(objekt)} objekt ({rubrik})"] + [_rad(pl, o) for o in objekt]


def kor_fraga(pl, valjare, max_rader=MAX_RADER, ut=None):
    rader = fraga_text(pl, valjare)
    if len(rader) <= max_rader:
        return "\n".join(rader)
    ut = Path(ut or UT)
    ut.mkdir(parents=True, exist_ok=True)
    fil = ut / f"fraga_{datetime.datetime.now():%H%M%S}.txt"
    fil.write_text("\n".join(rader), encoding="utf-8")
    return "\n".join(rader[:max_rader]) + f"\n… {len(rader) - max_rader} rader till i {fil}"


def kor_gr(pl, alla=False):
    g = (pl.get("meta") or {}).get("granskning") or []
    rader = []
    for x in sorted(g, key=lambda y: 0 if str(y.get("status") or "").lower() == "gör om" else 1):
        st = str(x.get("status") or "").lower()
        if not alla and st in ("löst", "klar", "lost"):
            continue
        rader.append(f"{'GÖR OM ' if st == 'gör om' else ''}{x.get('id')} {st or 'öppen'} {x.get('blad', '-')}: {(x.get('rubrik') + ' · ' if x.get('rubrik') else '')}{str(x.get('text', ''))[:110]}"
                     + (f"\n    Anteckning: {x['anteckning']}" if x.get("anteckning") else ""))
    return "\n".join([f"{len(rader)} av {len(g)} granskningsposter"] + rader)


# ----------------------------------------------------------------- andra
def _flytta_punkt(p, dx, dy):
    return [p[0] + dx, p[1] + dy] + list(p[2:])


def flytta_objekt(o, dx, dy):
    """Flyttar objektets läge dx, dy mm (x, y, pts, boll, boll_fler, ledning_via). Ger listan fält som flyttades."""
    flyttat = []
    if "x" in o and "y" in o:
        o["x"], o["y"] = o["x"] + dx, o["y"] + dy
        flyttat.append("x,y")
    if o.get("pts"):
        o["pts"] = [_flytta_punkt(p, dx, dy) for p in o["pts"]]
        flyttat.append("pts")
    for k in _PUNKTFALT:
        if isinstance(o.get(k), list) and len(o[k]) >= 2 and all(isinstance(v, (int, float)) for v in o[k][:2]):
            o[k] = _flytta_punkt(o[k], dx, dy)
            flyttat.append(k)
    for k in _PUNKTLISTOR:
        if isinstance(o.get(k), list) and o[k] and all(isinstance(q, list) and len(q) >= 2 for q in o[k]):
            o[k] = [_flytta_punkt(q, dx, dy) for q in o[k]]
            flyttat.append(k)
    return flyttat


def _falt(tokens):
    """{falt: värde} ur falt=värde-ord (JSON-värden)."""
    ut = {}
    for t in tokens:
        if "=" not in t:
            raise ValueError(f"Väntade falt=värde, fick «{t}».")
        k, v = t.split("=", 1)
        ut[k] = _varde(v)
    return ut


def _klar(namn, a):
    """Har åtgärden fått alla sina argument? Först då börjar ett nyckelord en ny åtgärd."""
    if namn in ("flytta", "till"):
        return len(a) >= 2 and bool(PUNKT_RE.match(a[-1]))      # väljare (ett eller flera) och sist dx,dy
    if namn == "satt" and ":" in a:
        return a.index(":") < len(a) - 1                       # satt VÄLJARE... : falt=värde
    return len(a) >= {"satt": 2, "ta-bort": 1, "ny": 2, "gr": 2}[namn]


def tolka_atgarder(ord_):
    """[(åtgärd, [argument])] ur ordlistan: ett nyckelord börjar en ny åtgärd."""
    nyckel = ("flytta", "till", "satt", "ta-bort", "ny", "gr")
    ut = []
    for w in ord_:
        if w in nyckel and (not ut or _klar(*ut[-1])):
            ut.append((w, []))
        elif not ut:
            raise ValueError(f"Åtgärden måste börja med ett av {', '.join(nyckel)}: «{w}».")
        else:
            ut[-1][1].append(w)
    return ut


TOL_ANSLUTNING = 3.0      # mm: en ändpunkt så nära en flyttad punkt räknas som ansluten till den
TOL_NARA = 150.0          # mm: en ändpunkt så nära (men inte vid) en flyttad punkt rapporteras som möjligen hörande till den


def _ankare(o, syms=None, skala=None):
    """Punkter där andra objekt kan ansluta: objektets läge (x, y), alla punkter på dess linje, och symbolens anslutningspunkt (där en kabel eller ett
    rör går in i apparaten, `anslutningspunkt` i OpenElplan: M-Bus-dosan, datauttaget, elmätaren) när symbolerna anges."""
    ut = []
    if "x" in o and "y" in o:
        ut.append((float(o["x"]), float(o["y"])))
        sym = (syms or {}).get(o.get("typ"))
        p = E.anslutningspunkt(o, sym, skala) if sym and skala else None
        if p:
            ut.append((float(p[0]), float(p[1])))
    ut += [(float(p[0]), float(p[1])) for p in o.get("pts") or []]
    return ut


def _korsar(pts, kontur):
    """Går linjen pts genom rektangeln kontur (yta gemensamt, kantkontakt räknas inte)?"""
    return any(E._rektangel_traff((a[0], a[1]), (b[0], b[1]), *kontur) is not None for a, b in zip(pts, pts[1:]))


def _straeck(pts, e, dx, dy):
    """Flyttar ändpunkten e (0 eller -1) på en linje dx, dy och drar grannpunkten med så att första benet behåller sin riktning: ett lodrätt ben
    förblir lodrätt (grannen flyttas i sidled), ett vågrätt vågrätt, ett snett (45°) parallellt (grannen flyttas lika mycket). Ger True när något
    ben ändå byter riktning: en linje med två punkter (grannen är en annan apparat och står kvar) eller ett andra ben som grannens flytt
    vrider."""
    n = len(pts)
    nb = 1 if e == 0 else n - 2
    nb2 = nb + 1 if e == 0 else nb - 1
    vx, vy = pts[nb][0] - pts[e][0], pts[nb][1] - pts[e][1]
    lodrat, vagrat = abs(vx) < 0.5, abs(vy) < 0.5
    pts[e] = _flytta_punkt(pts[e], dx, dy)
    if lodrat and vagrat:
        return True
    if n == 2:
        return abs(vx * dy - vy * dx) > 1e-6      # benet byter riktning om flytten inte går längs det
    sx, sy = (dx, 0.0) if lodrat else (0.0, dy) if vagrat else (dx, dy)
    gammal = pts[nb]
    pts[nb] = _flytta_punkt(gammal, sx, sy)
    if 0 <= nb2 < n and nb2 != e:
        wx, wy = pts[nb2][0] - gammal[0], pts[nb2][1] - gammal[1]
        return abs(wx * sy - wy * sx) > 1e-6      # andra benet vrids när grannens flytt inte går längs det
    return False


def _kort_lista(ids, max_=6):
    ids = [str(i) for i in ids]
    return ", ".join(ids[:max_]) + (f" … +{len(ids) - max_}" if len(ids) > max_ else "")


def _foljare(ny, sel, fore, dx, dy, gummiband=False):
    """Det som hänger ihop med de flyttade objekten sel (redan flyttade i ny). fore = {id(o): (ankare, pts)} från före flytten.
    Ändrar håltagningar som bara de flyttade linjerna går genom (de sitter fast i dem), och med gummiband ändpunkterna på ledningar som
    ansluter till de flyttade objekten. Ger kvittorader: det som följde med, och det som berörs men inte flyttades."""
    rader, valda = [], {id(o) for o in sel}
    meta = ny.setdefault("meta", {})
    # 1. håltagningar (meta.genomforingar): en yta som bara flyttade linjer går genom flyttas med
    foljde, delvis = 0, []
    for i, h in enumerate(meta.get("genomforingar") or []):
        k = h.get("kontur")
        if not (isinstance(k, list) and len(k) == 4):
            continue
        kon = _norm(k)
        kors = [o for o in ny.get("objekt", []) if o.get("pts") and _korsar(fore[id(o)][1] if id(o) in fore else o["pts"], kon)]
        if not kors:
            continue
        if all(id(o) in valda for o in kors):
            h["kontur"] = [k[0] + dx, k[1] + dy, k[2] + dx, k[3] + dy]
            for f in ("boll", "text_pos"):
                if isinstance(h.get(f), list) and len(h[f]) >= 2:
                    h[f] = _flytta_punkt(h[f], dx, dy)
            foljde += 1
        elif any(id(o) in valda for o in kors):
            delvis.append(f"håltagning vid ({k[0]:g},{k[1]:g}), {len(kors) - sum(id(o) in valda for o in kors)} av {len(kors)} linjer kvar")
    if foljde:
        rader.append(f"{foljde} håltagningar följde med")
    if delvis:
        rader.append("BERÖRS, flyttades inte: " + "; ".join(delvis))
    # 2. ledningar och rör vars ändpunkt sitter vid ett flyttat objekt
    ank = [p for o in sel for p in fore[id(o)][0]]
    ber, sneda, nara = [], [], []
    for o in ny.get("objekt", []):
        if id(o) in valda or not o.get("pts") or len(o["pts"]) < 2:
            continue
        andar = [e for e in (0, -1) if any(math.hypot(o["pts"][e][0] - a[0], o["pts"][e][1] - a[1]) <= TOL_ANSLUTNING for a in ank)]
        if andar:
            ber.append(o.get("id"))
            if gummiband:
                if len(andar) == 2:      # båda ändarna vid flyttade objekt: hela linjen flyttas som de
                    o["pts"] = [_flytta_punkt(p, dx, dy) for p in o["pts"]]
                else:
                    for e in andar:
                        if _straeck(o["pts"], e, dx, dy):
                            sneda.append(o.get("id"))
        elif any(min(math.hypot(o["pts"][e][0] - a[0], o["pts"][e][1] - a[1]) for a in ank) <= TOL_NARA for e in (0, -1)):
            nara.append(o.get("id"))
    if ber:
        rader.append((f"gummiband: {len(ber)} ledningar med ändpunkt vid de flyttade objekten drogs med ({_kort_lista(ber)})" if gummiband
                      else f"BERÖRS, flyttades inte (--gummiband drar med dem): {len(ber)} ledningar med ändpunkt vid de flyttade objekten ({_kort_lista(ber)})"))
    sneda = list(dict.fromkeys(sneda))
    if sneda:
        rader.append(f"SNEDA: {_kort_lista(sneda)} fick ett snett ben (två punkter eller snett första ben): rita om")
    if nara:
        rader.append(f"NÄRA, flyttades inte: {len(nara)} ledningar har en ändpunkt inom {TOL_NARA:g} mm från de flyttade objekten men inte vid dem ({_kort_lista(nara)}): kontrollera")
    # 3. egen dragning (meta.dragning): sträckor som börjar eller slutar vid ett flyttat objekt
    flyttade = {str(o.get("id")): fore[id(o)][0][0] for o in sel if o.get("id") and fore[id(o)][0]}
    drag = []
    for g, strackor in (meta.get("dragning") or {}).items():
        for d in strackor if isinstance(strackor, list) else []:
            via = d.get("via")
            for andra_, e in ((d.get("fran"), 0), (d.get("till"), -1)):
                if str(andra_) in flyttade:
                    drag.append(g)
                    if gummiband and isinstance(via, list) and via:
                        ox, oy = flyttade[str(andra_)]
                        v = via[e]
                        if abs(v[0] - ox) < 0.5 and abs(v[1] - oy) >= 0.5:
                            via[e] = _flytta_punkt(v, dx, 0)
                        elif abs(v[1] - oy) < 0.5 and abs(v[0] - ox) >= 0.5:
                            via[e] = _flytta_punkt(v, 0, dy)
    if drag:
        rader.append((f"gummiband: {len(drag)} sträckor i {len(set(drag))} dragningar ({_kort_lista(sorted(set(drag)), 4)}) drogs med i första eller sista via-punkten" if gummiband
                      else f"BERÖRS, flyttades inte (--gummiband drar med dem): {len(drag)} sträckor i {len(set(drag))} dragningar ({_kort_lista(sorted(set(drag)), 4)})"))
    return rader


def tillampa(pl, atgarder, gummiband=False):
    """Utför åtgärderna på pl (i minnet) och ger [kvittorad]. Ger ValueError utan att ha rört något vid första felet."""
    ny = copy.deepcopy(pl)
    kvitto = []
    for namn, a in atgarder:
        if namn in ("flytta", "till"):
            if len(a) < 2 or not PUNKT_RE.match(a[-1]):
                raise ValueError(f"{namn} VÄLJARE... dx,dy: fick {' '.join(a)}")
            sel, rubrik, _ = urval(ny, a[:-1])
            if not sel:
                raise ValueError(f"Väljaren ({rubrik}) gav inga objekt.")
            sel = [o for o in sel if pos(o) or o.get("pts")]
            dx, dy = _tal(a[-1])
            if namn == "till":
                if len(sel) != 1 or not pos(sel[0]):
                    raise ValueError(f"till flyttar ett objekt till ett läge; väljaren gav {len(sel)} objekt.")
                p = pos(sel[0])
                dx, dy = dx - p[0], dy - p[1]
            syms, skala = {x["id"]: x for x in E.symboler()}, float(ny.get("ritningsskala") or E.CFG["ritningsskala"])
            fore = {id(o): (_ankare(o, syms, skala), copy.deepcopy(o.get("pts"))) for o in sel}
            flyttat = [flytta_objekt(o, dx, dy) for o in sel]
            if len(sel) == 1:
                kvitto.append(f"flyttade {sel[0]['id']} {dx:+g},{dy:+g} ({'+'.join(flyttat[0])})")
            else:
                kvitto.append(f"flyttade {len(sel)} objekt ({rubrik}) {dx:+g},{dy:+g}: {_kort_lista([o.get('id') for o in sel])}")
            kvitto += _foljare(ny, sel, fore, dx, dy, gummiband)
        elif namn == "satt":
            if ":" in a:
                i = a.index(":")
                sel, _, _ = urval(ny, a[:i])
                falt = _falt(a[i + 1:])
            else:
                o = hitta(ny, a[0]) if a else None
                if not o:
                    raise ValueError(f"Inget objekt {a[0] if a else ''}.")
                sel, falt = [o], _falt(a[1:])
            if not sel:
                raise ValueError("Väljaren gav inga objekt.")
            for o in sel:
                for k, v in falt.items():
                    if v is None:
                        o.pop(k, None)
                    else:
                        o[k] = v
            if len(sel) == 1:
                kvitto += [f"{sel[0]['id']}.{k}={'-' if v is None else json.dumps(v, ensure_ascii=False)}" for k, v in falt.items()]
            else:
                kvitto.append(f"satt {', '.join(f'{k}={json.dumps(v, ensure_ascii=False)}' for k, v in falt.items())} på {len(sel)} objekt: {_kort_lista([o.get('id') for o in sel])}")
        elif namn == "ta-bort":
            o = hitta(ny, a[0]) if a else None
            if not o:
                raise ValueError(f"Inget objekt {a[0] if a else ''}.")
            ny["objekt"] = [x for x in ny["objekt"] if x is not o]
            kvitto.append(f"tog bort {o['id']}")
        elif namn == "ny":
            if len(a) < 2 or not PUNKT_RE.match(a[1]):
                raise ValueError("ny TYP x,y [falt=värde ...]")
            x, y = _tal(a[1])
            ny.setdefault("objekt", []).append({"typ": a[0], "x": x, "y": y, **_falt(a[2:])})
            kvitto.append(f"nytt {a[0]} vid {x:g},{y:g}")
        elif namn == "gr":
            if not a:
                raise ValueError("gr GRnn falt=värde ...")
            lista = ny.setdefault("meta", {}).setdefault("granskning", [])
            g = granskningsruta(ny, a[0])
            falt = _falt(a[1:])
            if g is None:
                g = {"id": a[0].upper(), "blad": falt.pop("blad", "kraft"), "status": falt.pop("status", "åtgärdat")}
                lista.append(g)
                kvitto.append(f"ny granskningsruta {g['id']}")
            for k, v in falt.items():
                g[k] = v
            kvitto.append(f"{g['id']} " + " ".join(f"{k}={('«' + str(v)[:30] + '…»') if k == 'text' else json.dumps(v, ensure_ascii=False)}" for k, v in falt.items()))
    return ny, kvitto


def backup_fil(namn):
    """Sökvägen till en ny säkerhetskopia i Modell/_backup/, med planens prefix (placering_ eller placering_plan1_)."""
    pf = Path(E.PLACERING_FIL)
    mapp = pf.parent
    plan = re.fullmatch(r"plan\s*0*(\d+)", mapp.name, re.I)
    if plan:
        mapp, prefix = mapp.parent, f"placering_plan{plan.group(1)}_"
    else:
        prefix = "placering_"
    nu = datetime.datetime.now()
    safe = re.sub(r"[^\wåäöÅÄÖ-]+", "_", namn).strip("_") or "andring"
    return mapp / E.BAKUP_MAPP / f"{prefix}{nu:%Y-%m-%d_%H%M}_fore_{safe}.json"


def _senaste_kopia_fil():
    return UT / "senaste_kopia.json"


def kor_andra(pl, atgarder, namn="granskning", torr=False, gummiband=False):
    ny, kvitto = tillampa(pl, atgarder, gummiband)
    if torr:
        return "TORR (inget sparat): " + " · ".join(kvitto)
    bf = backup_fil(namn)
    bf.parent.mkdir(parents=True, exist_ok=True)
    bf.write_text(json.dumps(pl, ensure_ascii=False, indent=1), encoding="utf-8")
    E.spara_sammanslaget(ny, pl)      # någon kan ha ritat i sidan medan åtgärderna räknades
    E.logga_andringar(pl, ny, kalla="cc")
    UT.mkdir(parents=True, exist_ok=True)
    _senaste_kopia_fil().write_text(json.dumps({"fil": str(bf), "placering": str(E.PLACERING_FIL)}), encoding="utf-8")
    nya = [o["id"] for o in ny["objekt"] if o.get("id") and not hitta(pl, o["id"])]
    return f"{len(kvitto)} ändringar: " + " · ".join(kvitto) + (f" · nya id: {', '.join(nya)}" if nya else "") + f". Kopia: {bf.name}"


def _starta_varningar(placeringsfil, ut_fil):
    """Startar en process som skriver Elplans varningar för placeringsfil som JSON till ut_fil (`_varningar`). Ger processen."""
    import subprocess
    kmd = [sys.executable, "-X", "utf8", str(Path(__file__).resolve())] + (["--projekt", _PROJEKT] if _PROJEKT else []) + \
          ["--placering", str(placeringsfil), "_varningar", "--ut", str(ut_fil)]
    return subprocess.Popen(kmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)


def varningsskillnad(fore, nu, max_=8):
    """Rader som säger vilka varningar som tillkommit och vilka som försvunnit mellan två listor."""
    sf, sn = set(fore), set(nu)
    ny, borta = [v for v in nu if v not in sf], [v for v in fore if v not in sn]
    rader = [f"Varningar: {len(fore)} före, {len(nu)} efter; {len(ny)} nya, {len(borta)} borta."]
    rader += [f"  NY   {v[:170]}" for v in ny[:max_]] + ([f"  … {len(ny) - max_} nya till"] if len(ny) > max_ else [])
    rader += [f"  BORTA {v[:170]}" for v in borta[:max_]] + ([f"  … {len(borta) - max_} borta till"] if len(borta) > max_ else [])
    return rader


def _las_varningar(proc, fil):
    fel = proc.communicate()[1]
    if proc.returncode != 0 or not Path(fil).exists():
        raise ValueError(f"Varningarna kunde inte beräknas: {fel.strip()[-300:]}")
    return json.loads(Path(fil).read_text(encoding="utf-8"))


MAX_VISA = 12      # högst så många platser i en före/efter-bild


def andrade_id(fore, nu):
    """id på objekten som skiljer mellan planen före och efter, och nya objekt."""
    gamla = {o["id"]: o for o in fore.get("objekt", []) if o.get("id")}
    return [o["id"] for o in nu.get("objekt", []) if o.get("id") and gamla.get(o["id"]) != o]


def kor_andra_visa(pl, bak, atgarder, mal, namn="granskning", ut=None, gummiband=False, kontroll=False, bild=True):
    """`andra` och sedan `utsnitt --fore` i ett anrop: (kvitto, [bildfiler]). Bilderna visar läget före och efter vid varje mål.
    Utan mål (mal tom) och med bild: de ändrade objekten, högst MAX_VISA, i ett rutnät med före och efter bredvid varandra.
    kontroll: Elplans varningar före och efter räknas i egna processer medan bilderna ritas, och skillnaden läggs sist i kvittot."""
    kvitto = kor_andra(pl, atgarder, namn, gummiband=gummiband)
    nu = E.las_placering()
    procs = None
    if kontroll:
        UT.mkdir(parents=True, exist_ok=True)
        tid = f"{datetime.datetime.now():%H%M%S}"
        kopia = Path(json.loads(_senaste_kopia_fil().read_text(encoding="utf-8"))["fil"])
        fil_f, fil_n = UT / f"varningar_fore_{tid}.json", UT / f"varningar_nu_{tid}.json"
        procs = ((_starta_varningar(kopia, fil_f), fil_f), (_starta_varningar(E.PLACERING_FIL, fil_n), fil_n))
    filer = []
    if not mal and bild:
        alla = andrade_id(pl, nu)
        mal = alla[:MAX_VISA]
        if len(alla) > MAX_VISA:
            kvitto += f" · bild: {MAX_VISA} av {len(alla)} ändrade objekt"
    if mal:
        stor = len(mal) > 2
        filer = kor_utsnitt(nu, bak, mal, zoom=6.0 if stor else None, marginal=700.0 if stor else 1500.0, fore=pl, ut=ut)
    if procs:
        (pf, ff), (pn, fn) = procs
        kvitto += "\n" + "\n".join(varningsskillnad(_las_varningar(pf, ff), _las_varningar(pn, fn)))
    return kvitto, filer


def kor_angra():
    f = _senaste_kopia_fil()
    if not f.exists():
        raise ValueError("Ingen kopia från ett tidigare `andra` att gå tillbaka till.")
    s = json.loads(f.read_text(encoding="utf-8"))
    if Path(s["placering"]) != Path(E.PLACERING_FIL):
        raise ValueError("Senaste kopian hör till en annan placering än projektets.")
    kopia = json.loads(Path(s["fil"]).read_text(encoding="utf-8"))
    nu = E.las_placering()
    bf = backup_fil("fore_angra")
    bf.write_text(json.dumps(nu, ensure_ascii=False, indent=1), encoding="utf-8")
    with E.skrivlas():
        E.spara_placering(kopia)
    E.logga_andringar(nu, kopia, kalla="cc")
    return f"Lade tillbaka {Path(s['fil']).name}. Läget före ångra sparat som {bf.name}."


# ----------------------------------------------------------------- utsnitt
def mal_ruta(pl, mal, marginal):
    """(namn, blad eller None, [x0, y0, x1, y1]) för ett utsnittsmål: GRnn, objekt-id eller en ruta i mm."""
    if RUTA_RE.match(mal):
        return mal.replace(",", "_"), None, _norm(_tal(mal))
    if re.fullmatch(r"GR\d+", mal, re.I):
        g = granskningsruta(pl, mal)
        if not g:
            raise ValueError(f"Ingen granskningspost {mal}.")
        r = gr_ruta(pl, g, marginal=250.0)
        if r is None:
            raise ValueError(f"{mal} har varken ruta, plats eller objekt.")
        return g["id"], g.get("blad"), r
    o = hitta(pl, mal)
    if not o:
        raise ValueError(f"Okänt mål «{mal}»: varken GR-id, objekt-id eller ruta x0,y0,x1,y1.")
    p = pos(o)
    return o["id"], None, [p[0] - marginal, p[1] - marginal, p[0] + marginal, p[1] + marginal]


def rita_blad(pl, bak, blad, pdf):
    """Exporterar bladet (hela, som PDF-exporten) till pdf och ger sidan som öppnat dokument."""
    import pymupdf as fitz
    with E.berakningsminne():
        E.exportera_pdf(pl, bak, mal=Path(pdf), blad=blad)
    return fitz.open(str(pdf))


def klipp(doc, pl, bak, ruta, zoom):
    """PNG-bytes ur sida 1 för ruta (mm) med samma avbildning som exporten: pt per mm = 72/25,4/skala, origo vid planens nedre vänstra hörn."""
    import pymupdf as fitz
    s = float(pl.get("ritningsskala", E.CFG["ritningsskala"]))
    kk = 72 / 25.4 / s
    har_ruta = E.CFG.get("ram") == "ruta"
    ox, oy = (E.RUTA_FL + E.RUTA_PLAN_LUCKA, E.RUTA_F + E.RUTA_PLAN_LUCKA) if har_ruta else (E.MARG, E.MARG)
    x0v, y0v, x1v, y1v = bak["visa"]
    a, b, c, d = ruta
    r = fitz.Rect(ox + (a - x0v) * kk, oy + (y1v - d) * kk, ox + (c - x0v) * kk, oy + (y1v - b) * kk) & doc[0].rect
    if r.is_empty:
        raise ValueError("Rutan ligger utanför bladet.")
    z = zoom or max(4.0, min(16.0, 1500.0 / max(r.width, 1.0)))
    return doc[0].get_pixmap(matrix=fitz.Matrix(z, z), clip=r).tobytes("png")


def _montage(bilder, rubriker, ut, kolumner=1):
    """Lägger PNG-bilder i ett rutnät med en rubrikrad över varje (en kolumn: staplade), sparar och ger sökvägen."""
    import io
    from PIL import Image, ImageDraw, ImageFont
    try:
        font = ImageFont.load_default(size=14)      # Pillow 10.1+: en skalbar font med å, ä och ö
    except TypeError:
        font = ImageFont.load_default()
    ims = [Image.open(io.BytesIO(b)).convert("RGB") for b in bilder]
    rader = [list(zip(ims[i:i + kolumner], rubriker[i:i + kolumner])) for i in range(0, len(ims), kolumner)]
    bredd = [max(r[c][0].width for r in rader if c < len(r)) for c in range(min(kolumner, len(ims)))]
    hojd = [max(i.height for i, _ in r) + 22 for r in rader]
    m = Image.new("RGB", (sum(bredd), sum(hojd)), "white")
    d = ImageDraw.Draw(m)
    y = 0
    for r, h in zip(rader, hojd):
        x = 0
        for (i, t), w in zip(r, bredd):
            d.rectangle([x, y, x + w, y + 20], fill=(40, 40, 40))
            d.text((x + 6, y + 3), t, fill="white", font=font)
            m.paste(i, (x, y + 22))
            x += w
        y += h
    m.save(str(ut))
    return ut


def _starta_blad(placeringsfil, pdf, blad):
    """Startar en process som exporterar bladet ur placeringsfil till pdf (`_blad`). Ger processen; kör parallellt med anroparen."""
    import subprocess
    kmd = [sys.executable, "-X", "utf8", str(Path(__file__).resolve())] + (["--projekt", _PROJEKT] if _PROJEKT else []) + \
          ["--placering", str(placeringsfil), "_blad", "--pdf", str(pdf)] + (["--blad", blad] if blad else [])
    return subprocess.Popen(kmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)


def kor_utsnitt(pl, bak, mal, blad=None, zoom=None, marginal=1500.0, fore=None, ut=None):
    """PNG-sökvägar: en per mål, plus ett montage när det finns flera mål eller före/efter. fore = placering (dict) som före-bild."""
    ut = Path(ut or UT)
    ut.mkdir(parents=True, exist_ok=True)
    nu = f"{datetime.datetime.now():%H%M%S}"
    sidor, filer, paneler = {}, [], []

    def blad_av(m):
        namn, gr_blad, ruta = mal_ruta(pl, m, marginal)
        b = blad or gr_blad or "kraft"
        return namn, (b if E.CFG.get("ram") == "ruta" else None), ruta
    bakgrund = {}            # före-bladen exporteras i egna processer medan det nuvarande exporteras här: halva väntetiden
    if fore is not None:
        forefil = ut / f"fore_{nu}.json"
        forefil.write_text(json.dumps(fore, ensure_ascii=False), encoding="utf-8")
        for b in {blad_av(m)[1] for m in mal}:
            pdf = ut / f"blad_fore_{b or 'plan'}_{nu}.pdf"
            bakgrund[b] = (_starta_blad(forefil, pdf, b), pdf)

    def sida(p, namn_, b):
        if (namn_, b) not in sidor:
            if namn_ == "fore" and b in bakgrund:
                proc, pdf = bakgrund[b]
                fel = proc.communicate()[1]
                if proc.returncode != 0 or not pdf.exists():
                    raise ValueError(f"Före-bladet kunde inte exporteras: {fel.strip()[-300:]}")
                import pymupdf as fitz
                sidor[(namn_, b)] = fitz.open(str(pdf))
            else:
                sidor[(namn_, b)] = rita_blad(p, bak, b, ut / f"blad_{namn_}_{b or 'plan'}_{nu}.pdf")
        return sidor[(namn_, b)]
    for b in {blad_av(m)[1] for m in mal}:
        sida(pl, "nu", b)              # det nuvarande bladet först: före-bladet exporteras under tiden i sin egen process
    for m in mal:
        namn, b, ruta = blad_av(m)
        rutor = []
        if fore is not None:
            rutor.append((f"{namn} före", klipp(sida(fore, "fore", b), fore, bak, ruta, zoom)))
        rutor.append((f"{namn} nu" if fore is not None else namn, klipp(sida(pl, "nu", b), pl, bak, ruta, zoom)))
        for rubrik, png in rutor:
            f = ut / f"utsnitt_{re.sub(r'[^A-Za-z0-9_-]', '_', rubrik)}_{nu}.png"
            f.write_bytes(png)
            filer.append(str(f))
            paneler.append((rubrik, png))
    if len(paneler) > 1:
        filer.append(str(_montage([p for _, p in paneler], [r for r, _ in paneler], ut / f"montage_{nu}.png", 2 if fore is not None and len(mal) > 1 else 1)))
    return filer


# ----------------------------------------------------------------- intern granskning
def _jamfor():
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import pdf_jamfor
    return pdf_jamfor


def jamfor_och_byt(ny_mapp, ig_mapp, byt=False, anledning="ny_version", nu=None):
    """Jämför varje PDF i ny_mapp med samma filnamn i ig_mapp. Ger [(status, filnamn, detalj)] med status lika, SKILJER eller NY.
    Med byt läggs den gamla filen i ig_mapp/old/ som <datum>_<tid>_fore_<anledning>_<fil> och den nya kopieras dit; lika filer rörs inte."""
    import shutil
    import pymupdf as fitz
    pj = _jamfor()
    ny_mapp, ig_mapp = Path(ny_mapp), Path(ig_mapp)
    nu = nu or datetime.datetime.now()
    prefix = f"{nu:%Y-%m-%d_%H%M}_fore_{re.sub(r'[^A-Za-z0-9åäöÅÄÖ-]+', '_', anledning).strip('_') or 'ny_version'}_"
    ut = []
    for f in sorted(ny_mapp.glob("*.pdf")):
        mal = ig_mapp / f.name
        if not mal.exists():
            ut.append(("NY", f.name, "finns inte i Intern Granskning"))
            if byt:
                shutil.copy2(f, mal)
            continue
        rader = pj.jamfor_fil(str(f), str(mal))
        if not rader:
            ut.append(("lika", f.name, ""))
            continue
        with fitz.open(str(mal)) as d:
            markeringar = sum(len(list(sida.annots() or [])) for sida in d)
        detalj = "; ".join(rader[:2]) + (f" (+{len(rader) - 2})" if len(rader) > 2 else "") + (f"; {markeringar} markeringar i den gamla filen" if markeringar else "")
        ut.append(("SKILJER", f.name, detalj))
        if byt:
            (ig_mapp / "old").mkdir(exist_ok=True)
            shutil.move(str(mal), str(ig_mapp / "old" / (prefix + f.name)))
            shutil.copy2(f, mal)
    return ut


def intern_mapp():
    """"""
    return E.OD_PROJEKT / str(E.CFG["datamapp"]) / "5 Granskning" / "Intern Granskning"


def _word_pdf(docx, pdf_namn, tmp):
    """PDF av en Word-fil (kopia i tmp, docx_till_pdf.py via Word). Ger sökvägen eller None."""
    import shutil
    import subprocess
    docx = Path(docx)
    if not docx.is_absolute():
        docx = E.OD_PROJEKT / str(E.CFG["datamapp"]) / docx
    if not docx.exists():
        return None
    kopia = Path(tmp) / ("kopia_" + docx.name)
    shutil.copy2(docx, kopia)
    pdf = Path(tmp) / pdf_namn
    skript = Path(__file__).resolve().parent.parent / "docx_till_pdf.py"
    r = subprocess.run([sys.executable, "-I", "-X", "utf8", str(skript), str(kopia), str(pdf)], capture_output=True, text=True, timeout=300)
    kopia.unlink(missing_ok=True)
    return pdf if pdf.exists() else None


def kor_intern(projekt_fil, planer=None, byt=False, anledning="ny_version", word=True, ut=None, godkann_namn=False):
    """Exporterar serien (projektfilen och planerna i kompletterande_ritningar, parallellt), Word-handlingarna som PDF, och jämför eller byter i Intern Granskning."""
    import subprocess
    ut = Path(ut or UT)
    tmp = ut / f"intern_{datetime.datetime.now():%H%M%S}"
    tmp.mkdir(parents=True, exist_ok=True)
    projekt_fil = Path(projekt_fil).resolve()
    filer = [projekt_fil] + [Path(p) if Path(p).is_absolute() else projekt_fil.parent / p for p in (planer if planer is not None else (E.CFG.get("kompletterande_ritningar") or []))]
    serie = Path(__file__).resolve().parent / "exportera_serie.py"
    t0 = datetime.datetime.now()
    mapp = [tmp if i == 0 else tmp / f"plan_{i}" for i in range(len(filer))]      # övriga planer i egna mappar: deras bilagor hör inte till den här leveransen
    for m in mapp:
        m.mkdir(exist_ok=True)
    # med byt hamnar filerna i Intern Granskning: då gäller utlämningsvakten, och planerna körs en i taget eftersom de binder varandras kedjor
    flaggor = (["--utlamning"] + (["--godkann-namn"] if godkann_namn else [])) if byt else []
    rapport, procs = [], []

    def vanta(i, f, p):
        if p.wait() != 0:
            logg = (tmp / f"serie_{i}.log").read_text(encoding="utf-8", errors="replace").strip()
            rapport.append(f"FEL: serieexporten för {f.name} avslutades med kod {p.returncode}:\n{logg[-1500:]}")

    for i, (f, m) in enumerate(zip(filer, mapp)):
        with open(tmp / f"serie_{i}.log", "w", encoding="utf-8") as logg:
            p = subprocess.Popen([sys.executable, "-X", "utf8", str(serie), str(f), str(m), *flaggor], stdout=logg, stderr=subprocess.STDOUT)
        if byt:
            vanta(i, f, p)
            if rapport:
                return "\n".join(rapport + ["Inget byttes i Intern Granskning. Stämmer namnändringarna: kör om med --godkann-namn."])
        else:
            procs.append((i, f, p))
    for i, f, p in procs:
        vanta(i, f, p)
    pl0 = E.las_placering()
    egna = {x["leveransnamn"] + ".pdf" for x in E.handlingsregister(pl0) if x.get("extra")}      # planernas ritningar står som egna rader i handlingsförteckningen
    for m in mapp[1:]:
        for f in m.glob("*.pdf"):
            if f.name in egna or (not egna and not f.name.startswith("Bilaga")):
                (tmp / f.name).write_bytes(f.read_bytes())
    if word:
        pl = E.las_placering()
        hf = E.handlingsforteckning_fil()
        if hf is not None:
            try:
                E.skriv_handlingsforteckning(pl)
            except ValueError as e:
                rapport.append(f"Handlingsförteckningen skrevs inte om: {e}")
            namn = next((x.name for x in intern_mapp().glob("Handlingsförteckning*.pdf")), f"Handlingsförteckning El {E.CFG['namn']}.pdf")
            if not _word_pdf(hf, namn, tmp):
                rapport.append(f"Ingen PDF av {hf.name} (Word-filen saknas eller Word svarade inte).")
        af = E.armaturforteckning_fil()
        if af is not None:
            namn = next((x["leveransnamn"] + ".pdf" for x in E.handlingsregister(pl) if x["id"] == "armaturforteckning"), "Bilaga 1 Armaturförteckning.pdf")
            if not _word_pdf(af, namn, tmp):
                rapport.append(f"Ingen PDF av {af.name} (Word-filen saknas eller Word svarade inte).")
    ig = intern_mapp()
    rader = jamfor_och_byt(tmp, ig, byt=byt, anledning=anledning)
    tid = (datetime.datetime.now() - t0).total_seconds()
    ovriga = sorted(x.name for x in ig.glob("*.pdf") if x.name not in {n for _, n, _ in rader})
    sv = [f"{len(rader)} filer exporterade på {tid:.0f} s till {tmp}; Intern Granskning: {ig}"]
    sv += [f"{st:8s} {n}" + (f"  [{d}]" if d else "") for st, n, d in rader]
    if ovriga:
        sv.append("rörs inte (byggs inte här): " + ", ".join(ovriga))
    sv += rapport
    n_andra = sum(1 for st, _, _ in rader if st != "lika")
    sv.append((f"Bytte {n_andra} filer, de gamla ligger i old/." if byt else f"{n_andra} filer skiljer eller är nya. Kör om med --byt för att byta.") if n_andra else "Allt är lika: inget att byta.")
    return "\n".join(sv)


# ----------------------------------------------------------------- kommandorad
def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--projekt", help="projektfil (elplan_projekt.json); utan: senast använda i OpenElplan")
    ap.add_argument("--placering", help="en annan placeringsfil än projektets (till exempel en kopia för prov): läses, ändras och loggas där, projektets rörs inte")
    sub = ap.add_subparsers(dest="kommando", required=True)
    g = sub.add_parser("gr")
    g.add_argument("--alla", action="store_true")
    f = sub.add_parser("fraga")
    f.add_argument("valjare", nargs="+")
    f.add_argument("--max", type=int, default=MAX_RADER)
    u = sub.add_parser("utsnitt")
    u.add_argument("mal", nargs="+")
    u.add_argument("--blad")
    u.add_argument("--zoom", type=float)
    u.add_argument("--marginal", type=float, default=1500.0)
    u.add_argument("--fore", nargs="?", const="SENASTE", help="före-bild: senaste kopian från `andra`, eller en placeringsfil")
    vv = sub.add_parser("_varningar")      # internt: en process skriver varningarna för --placering som JSON (`andra --kontroll`)
    vv.add_argument("--ut", required=True)
    bl = sub.add_parser("_blad")      # internt: en process exporterar ett blad ur --placering (före-bladet i `utsnitt --fore`)
    bl.add_argument("--blad")
    bl.add_argument("--pdf", required=True)
    a = sub.add_parser("andra")
    a.add_argument("--namn", default="granskning")
    a.add_argument("--torr", action="store_true")
    a.add_argument("--gummiband", action="store_true", help="dra med ändpunkterna på ledningar och rör som ansluter till de flyttade objekten (annars bara rapporterade)")
    a.add_argument("--kontroll", action="store_true", help="räkna Elplans varningar före och efter (i egna processer, cirka 30 s) och visa vad som tillkommit och försvunnit")
    a.add_argument("--bild", action="store_true", help="visa före och efter vid de ändrade objekten (högst 12) direkt efter ändringen")
    a.add_argument("--visa", action="append", metavar="MÅL", help="visa före och efter vid MÅL (GRnn, objekt-id eller ruta) direkt efter ändringen; kan anges flera gånger")
    a.add_argument("--angra", "--ångra", dest="angra", action="store_true")
    a.add_argument("atgarder", nargs="*")
    i = sub.add_parser("intern")
    i.add_argument("--plan", action="append", help="en extra projektfil att exportera (standard: planerna i kompletterande_ritningar)")
    i.add_argument("--byt", action="store_true")
    i.add_argument("--namn", default="ny_version", help="anledning, skrivs i filnamnet i old/")
    i.add_argument("--ingen-word", action="store_true")
    i.add_argument("--godkann-namn", action="store_true", help="de ändrade namnen är avsiktliga")
    n = ap.parse_args(argv)
    if n.kommando == "intern" and n.placering:
        print("Fel: `intern` exporterar projektets riktiga placering (underprocesserna läser den) och kan inte köras mot en kopia: lämna bort --placering.")
        return 1
    global _PROJEKT
    _PROJEKT = n.projekt
    pl, bak = oppna(n.projekt)
    if n.placering:
        E.PLACERING_FIL = Path(n.placering)
        E.PROJEKT_ROT = E.PLACERING_FIL.parent
        pl = E.las_placering()
    try:
        if n.kommando == "gr":
            print(kor_gr(pl, n.alla))
        elif n.kommando == "fraga":
            print(kor_fraga(pl, n.valjare, n.max))
        elif n.kommando == "utsnitt":
            fore = None
            if n.fore:
                fil = _senaste_kopia_fil()
                kalla = Path(n.fore) if n.fore != "SENASTE" else Path(json.loads(fil.read_text(encoding="utf-8"))["fil"]) if fil.exists() else None
                if not kalla or not kalla.exists():
                    raise ValueError("Ingen före-fil: kör `andra` först eller ange --fore FIL.")
                fore = json.loads(kalla.read_text(encoding="utf-8"))
            for f_ in kor_utsnitt(pl, bak, n.mal, n.blad, n.zoom, n.marginal, fore):
                print(f_)
        elif n.kommando == "_varningar":
            with E.berakningsminne():
                Path(n.ut).write_text(json.dumps([str(v) for v in E.varningar(pl)], ensure_ascii=False), encoding="utf-8")
        elif n.kommando == "_blad":
            rita_blad(pl, bak, n.blad, n.pdf).close()
        elif n.kommando == "intern":
            projekt = n.projekt or (E.senaste_fil().read_text(encoding="utf-8").strip() if E.senaste_fil().exists() else "")
            print(kor_intern(projekt, n.plan, n.byt, n.namn, not n.ingen_word, godkann_namn=n.godkann_namn))
        elif n.kommando == "andra":
            if (n.visa or n.bild or n.kontroll) and not n.torr and not n.angra:
                kvitto, filer = kor_andra_visa(pl, bak, tolka_atgarder(n.atgarder), n.visa or [], n.namn, gummiband=n.gummiband, kontroll=n.kontroll, bild=n.bild or not n.kontroll)
                print("\n".join([kvitto] + filer))
            else:
                print(kor_angra() if n.angra else kor_andra(pl, tolka_atgarder(n.atgarder), n.namn, n.torr, n.gummiband))
    except ValueError as e:
        print("Fel:", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
