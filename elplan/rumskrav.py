# -*- coding: utf-8 -*-
"""Förslag per rum: räknar det ritade mot punkterna med ett antal i rumschecklistor.json.

För alla rum: ALLA-UTT-1 (eluttag per vägglängd), ALLA-STR-1 (något att tända med) och ALLA-LJUS-1 (ljuspunkter per
golvyta). För rumstyperna: BAD-1 och BAD-3 (badrum i bostad), KO-1 och KO-2 (korridor), KT-1, KT-2 och KT-4 (kontor,
antalet arbetsplatser ur rummets indata) och KOK-1 (kök, bänklängden ur indata). Punkter om placering och höjd har inget
antal och kontrolleras inte. Inget ritas in och ingen klasskod skrivs: rumstypen läses ur klasskod eller namn.
"""
import json
import re
from pathlib import Path

import egna_regler
from forslag_el import rakna_antal

HERE = Path(__file__).resolve().parent

TANDER = ("brytare", "vaxelbrytare", "trappbrytare", "tryckknapp", "tryckknapp4", "dimmer", "givare", "armatur_pir", "armpanel_pir")
LJUSPUNKT = ("armatur", "armlin", "armpanel", "lamputtag", "rorutlopp_vagg")      # början på symbolens id
NARA_MM = 200          # ett objekt utanför alla rum men så här nära räknas till rummet (symbol ritad på väggen)
NARA_TANDNING_MM = 300  # strömställaren får sitta strax utanför dörren (badrum, förråd)

# Rum där uttagsräkningen per vägglängd inte körs: våtrum, förbindelseutrymmen, förråd, teknik och uteplats
UTAN_UTTAGSKRAV_KODER = ("BAD", "DUSCH", "WC", "WCD", "RWC", "KORR", "PASS", "TRAPP", "FORRAD", "ELC", "UCTR", "APP", "UTE")
UTAN_UTTAGSKRAV_NAMN = re.compile(r"\b(wc\w*|rwc|toalett\w*|\w*bad(rum\w*)?|\w*dusch\w*|\w*korridor\w*|\w*trapp\w*|\w*förråd\w*|klk|schakt|"
                                  r"elrum\w*|elcentral\w*|undercentral\w*|teknik\w*|frysrum|kylrum|cykelrum|barnvagnsrum|uteplats\w*|balkong\w*|altan\w*|loggia\w*|veranda\w*)(?!\w)", re.I)
UTE_NAMN = re.compile(r"\b(uteplats\w*|balkong\w*|terrass\w*|altan\w*|loggia\w*|veranda\w*)", re.I)
# Ord som gör en kort text på underlaget till ett rumsnamn (rumsnamn_utan_rum; samma lista i index.html, RUMSORD)
RUMSORD = re.compile(r"(?<!\w)(balkong|uteplats|terrass|altan|loggia|veranda|kök|kokvrå|pentry|badrum|bad|wc|rwc|toalett|dusch|"
                     r"hall|entré|entre|vindfång|sovrum|sov|vardagsrum|allrum|matplats|matrum|kontor|arbetsrum|förråd|klk|klädkammare|"
                     r"tvättstuga|tvätt|korridor|passage|trapphus|teknikrum|teknik|elrum|elcentral|garage|konferens|personalrum|"
                     r"omklädningsrum|städ)(?!\w)", re.I)
RUMSNAMN_MAX_TECKEN = 30      # längre texter är anmärkningar, inte rumsnamn


# rumstyp ur namnet när rummet saknar klasskod
TYP_NAMN = {"KOK": re.compile(r"\b(kök|köket|kokvrå|pentry)(?!\w)", re.I),
            "BAD": re.compile(r"\b(\w*badrum|bad|wc/d\w*|wcd)(?!\w)", re.I),
            "KORR": re.compile(r"\b(\w*korridor\w*|passage|loftgång\w*)(?!\w)", re.I),
            "KONT": re.compile(r"\b(kontor|kontorsrum)(?!\w)", re.I)}
BAD_I_BOSTAD = re.compile(r"\b(wc|toalett\w*|dusch\w*)(?!\w)", re.I)      # badrum bara när rummet är märkt bostadsutrymme
# små rum vars strömställare brukar sitta utanför dörren, alltså inne i rummet intill
TANDS_UTIFRAN_KODER = ("BAD", "DUSCH", "WC", "WCD", "RWC", "FORRAD")
TANDS_UTIFRAN_NAMN = re.compile(r"\b(wc\w*|rwc|toalett\w*|\w*bad(rum\w*)?|\w*dusch\w*|\w*förråd\w*|klk)(?!\w)", re.I)
BRUNNAR = {"uttag1": 1, "uttag_dubbel": 2, "uttag_tak": 2, "uttag_horn": 3}      # KT-1 räknar uttagsbrunnar


def _typer(namn, koder, i_bostad, filtyper):
    """Rumstyperna ur filens klasskoder, annars ur namnet."""
    if koder:
        return {t for t in TYP_NAMN if koder & set((filtyper.get(t) or {}).get("klasskod") or [])}
    ut = {t for t, m in TYP_NAMN.items() if m.search(namn)}
    if i_bostad and BAD_I_BOSTAD.search(namn):
        ut.add("BAD")
    return ut


def _indata(poster, nyckel):
    """Det största ifyllda värdet bland rummets poster, eller None."""
    ut = []
    for r, _ in poster:
        try:
            v = float((r.get("indata") or {}).get(nyckel))
        except (TypeError, ValueError):
            continue
        if v > 0:
            ut.append(v)
    return max(ut) if ut else None


def _rekt(r):
    x0, y0, x1, y1 = (float(v) for v in r["kontur"])
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def yta_och_omkrets(rekt):
    """(m², m) för unionen av rektanglarna: ett vinklat rum är flera rektanglar och deras gemensamma sida är ingen vägg."""
    xs = sorted({v for r in rekt for v in (r[0], r[2])})
    ys = sorted({v for r in rekt for v in (r[1], r[3])})
    inne = {(i, j) for i in range(len(xs) - 1) for j in range(len(ys) - 1)
            if any(r[0] <= (xs[i] + xs[i + 1]) / 2 <= r[2] and r[1] <= (ys[j] + ys[j + 1]) / 2 <= r[3] for r in rekt)}
    yta = sum((xs[i + 1] - xs[i]) * (ys[j + 1] - ys[j]) for i, j in inne) / 1e6
    omkrets = 0.0
    for i, j in inne:
        for granne, langd in (((i - 1, j), ys[j + 1] - ys[j]), ((i + 1, j), ys[j + 1] - ys[j]),
                              ((i, j - 1), xs[i + 1] - xs[i]), ((i, j + 1), xs[i + 1] - xs[i])):
            if granne not in inne:
                omkrets += langd
    return yta, omkrets / 1000


def _hor_ihop(a, b):
    """Överlappar rektanglarna, eller delar de en bit sida? Bara då är två poster med samma namn samma (vinklade) rum."""
    bx = min(a[2], b[2]) - max(a[0], b[0])
    by = min(a[3], b[3]) - max(a[1], b[1])
    return bx >= 0 and by >= 0 and (bx > 0 or by > 0)


def _grupper(alla):
    """[(namn, [(post, rektangel)])] i ritordning: poster med samma namn slås ihop bara när de hänger ihop."""
    ut = []
    for r in alla:
        try:
            namn, k = str(r.get("namn") or ""), _rekt(r)
        except (KeyError, TypeError, ValueError):
            continue
        lika = [g for g in ut if g[0] == namn and any(_hor_ihop(k, q) for _, q in g[1])]
        ny = (namn, [(r, k)] + [p for g in lika for p in g[1]])
        ut = [g for g in ut if not any(g is h for h in lika)] + [ny]
    return ut


def _punkter(fil):
    """({punktens id: punkten}, rumstyper) ur checklistfilen."""
    d = egna_regler.checklistor(fil)
    typer = d.get("rumstyper") or {}
    punkter = [p for t in typer.values() for p in t.get("punkter") or []] + d["alla_rum"]["punkter"]
    return {p["id"]: p for p in punkter if "id" in p}, typer


def rumsnamn_utan_rum(pl, texter):
    """[(text, x, y)]: rumsnamn i underlagets text som inte ligger i något ritat rum (meta.rum). Bara texten läses; inget
    rum ritas eller gissas."""
    rekt = []
    for r in (pl.get("meta") or {}).get("rum") or []:
        try:
            rekt.append(_rekt(r))
        except (KeyError, TypeError, ValueError):
            continue
    ut = []
    for t in texter or []:
        namn = " ".join(str(t.get("t") or "").split())
        if not namn or len(namn) > RUMSNAMN_MAX_TECKEN or not RUMSORD.search(namn) or t.get("x") is None:
            continue
        if not any(x0 <= t["x"] <= x1 and y0 <= t["y"] <= y1 for x0, y0, x1, y1 in rekt):
            ut.append((namn, float(t["x"]), float(t["y"])))
    return ut


def _ute_brister(i_rummet, rekt, objekt, symbolkarta):
    """Uteplats och balkong (UT-1, UT-3, SS 437 01 02): uttag på egen grupp och strömställare inomhus för uttag och lampa."""
    def ute(o):
        return any(x0 <= o["x"] <= x1 and y0 <= o["y"] <= y1 for x0, y0, x1, y1 in rekt) or any(o is q for q in i_rummet)

    alla = [o for o, _, _ in objekt]
    uttag = [o for o in i_rummet if (symbolkarta.get(o.get("typ")) or {}).get("kategori") == "uttag"]
    lampor = [o for o in i_rummet if str(o.get("typ") or "").startswith(LJUSPUNKT)]
    brister = [] if uttag else ["inget eluttag"]
    if not lampor:
        brister.append("ingen ljuspunkt")

    def inne(g):      # finns en strömställare i gruppen som sitter inomhus?
        return any(o.get("grupp") == g and o.get("typ") in TANDER and not ute(o) for o in alla)

    for g in sorted({str(o.get("grupp") or "") for o in uttag}):
        if not g:
            brister.append("uttaget har ingen grupp")
            continue
        if any(o.get("grupp") == g and o.get("typ") not in TANDER and o.get("typ") not in ("central", "dosa", "tomdosa") and not ute(o) for o in alla):
            brister.append(f"uttaget delar grupp {g} med annat inomhus, det ska ha egen grupp")
        if not inne(g):
            brister.append(f"ingen strömställare inomhus för uttaget (grupp {g})")
    utan = [o for o in lampor if not str(o.get("typ")).endswith("_pir") and not (o.get("grupp") and inne(o["grupp"]))]
    if utan:
        brister.append("ingen strömställare inomhus för belysningen")
    return brister


PUNKTER_MED_KRAV = ("ALLA-UTT-1", "ALLA-LJUS-1", "BAD-1", "BAD-3", "KO-1", "KO-2", "KT-1", "KT-2", "KT-4", "KOK-1")


def inte_provat(pl, fil=HERE / "rumschecklistor.json"):
    """Vad kontrollen INTE har prövat, så att en tom lista inte läses som att ritningen duger."""
    ut = ["Placering, höjder, gruppindelning och säkerhet granskas inte fullt ut."]
    if not (pl.get("meta") or {}).get("rum"):
        return ["Inga rum i meta.rum: inga rumskrav är prövade."] + ut
    try:
        p, _ = _punkter(fil)
    except (OSError, ValueError, KeyError):
        return ["Checklistorna gick inte att läsa: inga rumskrav är prövade."] + ut
    saknar = [i for i in PUNKTER_MED_KRAV if i in p and not p[i].get("antal")]
    if saknar:
        ut.insert(0, f"Krav utan antal, alltså inte prövade: {', '.join(saknar)}. Lägg in dem i mina_regler.")
    return ut


def rumskrav(pl, rum_post, symbolkarta, fil=HERE / "rumschecklistor.json"):
    """[{namn, brister: [text], rekt: [(x0,y0,x1,y1)], vagglangd_m, yta_m2}] för rummen i meta.rum där något är under grundregeln."""
    alla = (pl.get("meta") or {}).get("rum") or []
    if not alla:
        return []
    try:
        p, filtyper = _punkter(fil)
    except (OSError, ValueError, KeyError):
        return []
    # befintliga objekt räknas: ett uttag som redan sitter där är ett uttag i rummet
    objekt = [(o, o["x"], o["y"]) for o in pl.get("objekt", []) if o.get("x") is not None and o.get("y") is not None and not o.get("dold")]
    hemma = [rum_post(pl, x, y) for _, x, y in objekt]
    ut = []
    for namn, poster in _grupper(alla):
        if not namn:
            continue
        rekt = [k for _, k in poster]
        koder = {str(r.get("klasskod") or "") for r, _ in poster} - {""}

        def nara(x, y, marg):
            return any(x0 - marg <= x <= x1 + marg and y0 - marg <= y <= y1 + marg for x0, y0, x1, y1 in rekt)

        i_rummet = [o for (o, x, y), h in zip(objekt, hemma) if any(h is r for r, _ in poster) or (h is None and nara(x, y, NARA_MM))]
        yta, omkrets = yta_och_omkrets(rekt)
        if "UTE" in koder or UTE_NAMN.search(namn):
            brister = _ute_brister(i_rummet, rekt, objekt, symbolkarta)
            if brister:
                ut.append({"namn": namn, "brister": brister, "rekt": rekt, "vagglangd_m": omkrets, "yta_m2": yta})
            continue
        typer = _typer(namn, koder, any(r.get("bostadsutrymme") is True for r, _ in poster), filtyper)
        v = {"vagglangd_m": omkrets, "yta_m2": yta}
        if "KORR" in typer:      # längden: angiven, annars halva omkretsen minus korta sidan
            v["korridorlangd_m"] = _indata(poster, "korridorlangd_m") or omkrets / 2 - min(min(x1 - x0, y1 - y0) for x0, y0, x1, y1 in rekt) / 1000
        for typ, nyckel in (("KONT", "arbetsplatser"), ("KOK", "banklangd_m")):
            if typ in typer and _indata(poster, nyckel):
                v[nyckel] = _indata(poster, nyckel)

        def antal(pid):
            """Punktens antal för det här rummet, eller None (punkten saknas eller indata är inte ifylld)."""
            return rakna_antal(p[pid].get("antal"), v)[0] if pid in p else None

        def ritade(typer_id):
            return sum(o.get("typ") in typer_id for o in i_rummet)

        uttag = sum((symbolkarta.get(o.get("typ")) or {}).get("kategori") == "uttag" for o in i_rummet)
        brister = []
        if not (koder & set(UTAN_UTTAGSKRAV_KODER) or UTAN_UTTAGSKRAV_NAMN.search(namn)):
            krav = antal("ALLA-UTT-1")
            if krav and uttag < krav:
                brister.append(f"{uttag} eluttag, grundregeln ger {krav} (vägglängd {omkrets:.0f} m)")
        if "BAD" in typer and antal("BAD-1") and not uttag:
            brister.append("inget eluttag (ska finnas vid spegeln om rummet är så stort att uttag får sitta där)")
        if "KORR" in typer:
            krav = antal("KO-1")
            if krav and uttag < krav:
                brister.append(f"{uttag} städuttag, korridor på {v['korridorlangd_m']:.0f} m ger {int(krav)}")
        if "KONT" in typer:
            krav, har = antal("KT-1"), sum(BRUNNAR.get(o.get("typ"), 0) for o in i_rummet)
            if krav and har < krav:
                for_ = f"{v['arbetsplatser']:g} arbetsplatser ger" if v.get("arbetsplatser") else "kravet är"
                brister.append(f"{har} uttagsbrunnar, {for_} {krav:g}")
            krav, har = antal("KT-2"), ritade(("datauttag", "datauttag_tak"))
            if krav and 2 * har < krav:      # en symbol kan vara ett dubbelt uttag: säg bara till när inte ens det räcker
                for_ = f"{v['arbetsplatser']:g} arbetsplatser ger" if v.get("arbetsplatser") else "kravet är"
                brister.append(f"{har} datauttag, {for_} {krav:g} uttag")
        if "KOK" in typer:
            krav, har = antal("KOK-1"), ritade(("uttag_dubbel", "uttag_horn"))
            if krav and har < krav:
                brister.append(f"{har} dubbel- och hörnuttag, {v['banklangd_m']:g} m bänk ger {krav}")

        # en strömställare inne i ett annat rum räknas dit, inte hit (utom för små rum som tänds utifrån)
        utifran = bool(koder & set(TANDS_UTIFRAN_KODER) or TANDS_UTIFRAN_NAMN.search(namn))
        nara_tandning = [o for (o, x, y), h in zip(objekt, hemma) if o.get("typ") in TANDER and nara(x, y, NARA_TANDNING_MM)
                         and (utifran or h is None or any(h is r for r, _ in poster))]
        egna = {o.get("id") for o in i_rummet} - {None}       # en brytare vars Styr pekar på rummets lampa tänder rummet
        nara_tandning += [o for o, _, _ in objekt if o.get("typ") in TANDER and not any(o is q for q in nara_tandning)
                          and egna & set(str((o.get("egenskaper") or {}).get("styr") or "").split(","))]
        detektor = any(o.get("typ") == "givare" or str(o.get("typ")).endswith("_pir") for o in nara_tandning)
        if "KORR" in typer and not detektor and (antal("KO-2") or 0) > max(1, len(nara_tandning)):
            brister.append(f"{len(nara_tandning)} strömställare och ingen detektor, korridor på {v['korridorlangd_m']:.0f} m ger {antal('KO-2')}")
        elif "ALLA-STR-1" in p and not nara_tandning:
            brister.append("ingen strömställare eller detektor")

        ljus = [str(o.get("typ")) for o in i_rummet if str(o.get("typ") or "").startswith(LJUSPUNKT)]
        krav, har = antal("ALLA-LJUS-1") or 0, len(ljus)
        text = f"{har} ljuspunkter, grundregeln ger {krav} ({yta:.0f} m²)" if har < krav else ""
        if "BAD" in typer and antal("BAD-3"):      # en extra utöver den första, spegelbelysningen oräknad
            allman = sum(not t.startswith("armatur_spegel") for t in ljus)
            if allman < max(krav, 1 + antal("BAD-3")):
                text = f"{allman} ljuspunkter för allmänljus, badrum på {yta:.1f} m² ger {max(krav, 1 + antal('BAD-3'))}".replace(".", ",")
        if "KONT" in typer and (antal("KT-4") or 0) >= krav and har < (antal("KT-4") or 0):
            text = f"{har} ljuspunkter, kontor ger minst {antal('KT-4')}"
        if text:
            brister.append(text)
        if brister:
            ut.append({"namn": namn, "brister": brister, "rekt": rekt, "vagglangd_m": omkrets, "yta_m2": yta})
    return ut
