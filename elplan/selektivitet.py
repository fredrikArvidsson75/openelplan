# -*- coding: utf-8 -*-
"""Selektivitetskontroll ur Elplans placering.

 

Tillverkaren är data, inte kod: katalogen har ett aktivt fabrikat och koden nämner inget fabrikat. Byts fabrikat läggs en ny post in i katalogen.

 Därför redovisas den på två sätt:
  - uppåt begränsad: Ik vid FC1 kan aldrig vara större än U / (√3 · R) för matningskabeln, hur stark centralen än är;
  - per antaget värde: flera antagna Ik vid befintlig central (märkta som antaganden) och Ik vid FC1 för vart och ett, och det Ik vid befintlig central som parets gräns motsvarar.
Kabelns resistans räknas kall (20 °C) eftersom det är den som ger högsta Ik; reaktansen utelämnas, vilket också ger högre Ik. Båda sätten ger Ik på säkra sidan för en
selektivitetskontroll. Källimpedansen antas rent reaktiv (högsta Ik vid FC1 för en given Ik vid befintlig central)."""
import json
import math
import os
import sys

HAR = os.path.dirname(os.path.abspath(__file__))
KATALOG_FIL = os.path.join(HAR, "selektivitet_katalog.json")
NORMPRODUKTER_FIL = os.path.join(HAR, "normprodukter.json")
KABELMOTOR_MAPP = os.path.normpath(os.path.join(HAR, "..", "..", "el-bibliotek"))

SPANNING_V = 400.0
TEMP_KOEFF = 0.004          # per K; kabelmotorns R vid 70 och 90 °C skiljer sig exakt med denna faktor (kontrolleras i test_selektivitet.py)
ANTAGNA_IK_KA = (6.0, 10.0, 16.0, 25.0)
UPPSTROMS_SLAG_ANTAGET = "gG"       # säkringstypen i befintlig central; antagen i kabelberäkningen för matningen till FC1 (2026-12-14), ingen uppgift från kunden

INTE_PROVAT = [
    "Säkringar mot säkringar (servissäkring mot säkringen i befintlig central): ingen tabell eller kvot med primärkälla finns i trädet, och servissäkringens storlek är inte känd.",
    "Jordfelsbrytare i serie: tidsselektivitet kräver selektiv typ (S) uppströms. Ingen jordfelsbrytare ligger uppströms en annan i det som är byggt (grupperna ligger bakom sin egen jordfelsbrytare); lägenhetsmatningarna från FC1 är inte byggda.",
    "Back-up (kaskad) och brytförmåga bakom en strömbegränsande säkring: bedöms inte här. Brytförmågan redovisas bara som jämförelse mot Ik.",
    "Felbortkoppling och kortslutningsskydd för kabeln (k²S²), som kabelmotorn räknar mot en angiven Ik.",
    "Reaktans i kabeln och källimpedansens verkliga fördelning mellan resistans och reaktans. Ingen selektivitet har kontrollerats för enfasig kortslutning mot nolla: Ik räknas trefasigt och är där högre.",
]


def sv(x, dec=1):
    """Tal med svenskt decimaltecken, utan onödiga nollor."""
    if x is None:
        return "–"
    s = f"{x:.{dec}f}".rstrip("0").rstrip(".") if dec else f"{x:.0f}"
    return s.replace(".", ",")


# ------------------------------------------------------------------ katalog

def las_katalog(sokvag=None, fabrikat=None):
    """Katalogen för det aktiva (eller angivna) fabrikatet: serier, tabeller och källor."""
    with open(sokvag or KATALOG_FIL, encoding="utf-8") as f:
        k = json.load(f)
    namn = fabrikat or k["aktivt_fabrikat"]
    kat = dict(k["fabrikat"][namn])
    kat["fabrikat"] = namn
    return kat


def _nyckel(i_a):
    """Radnyckel för märkström: 16 -> '16', 0.5 -> '0.5'."""
    x = float(i_a)
    return str(int(x)) if x == int(x) else repr(x)


def _tabell_varde(tabell, upp_in, ned_in, icn):
    """(status, värde) ur en tabell. status: 'saknas' (uppströms eller nedströms märkström finns inte i tabellen) eller 'ok'.
    Värdet är ett tal i kA, 'T' (total selektivitet) eller None (ingen selektivitet, ett streck i källan)."""
    rad = tabell["rader"].get(_nyckel(ned_in))
    if rad is None or float(upp_in) not in [float(u) for u in tabell["uppstroms"]]:
        return "saknas", None
    v = rad[[float(u) for u in tabell["uppstroms"]].index(float(upp_in))]
    if isinstance(v, (int, float)) and icn is not None and v >= icn:
        v = "T"
    return "ok", v


def gransvarde(kat, upp, ned):
    """Selektivitetsgränsen för paret ur katalogens tabeller.

    upp = {"slag": "gG", "in": 80, "konstruktion": None | "NH00" | "Diazed"} eller {"slag": "MCB", "serie": "MCN", "in": 16}; ned = {"serie": "MCN", "in": 16}
    eller en säkring: {"slag": "gG", "in": 80}. Svar: {"grans": None | "T" | kA, "status": "tabell" | "saknas", "kallor": [...]}.
    Där flera tabeller gäller används det lägsta värdet (ingen selektivitet < tal < T), och varje tabells värde, konstruktion och källa redovisas.
    Är uppströmssäkringens konstruktion angiven används bara tabeller för den och tabeller utan angiven konstruktion; annars alla."""
    if ned.get("slag") in ("gG", "gL"):
        return {"grans": None, "status": "saknas", "kallor": [], "skal": "säkring mot säkring: ingen tabell i katalogen, och ingen kvot med primärkälla finns i trädet"}
    serie = kat["serier"].get(ned["serie"])
    if serie is None:
        return {"grans": None, "status": "saknas", "kallor": [], "skal": f"serien {ned['serie']} finns inte i katalogen"}
    icn = serie.get("brytformaga_ka")
    funna = []
    for t in kat["tabeller"]:
        if t["slag"] == "sakring_mot_minibrytare":
            passar = upp["slag"] in ("gG", "gL") and t["uppstroms_slag"] == "gG" and t["nedstroms_serie"] == ned["serie"]
            if passar and upp.get("konstruktion") and t.get("uppstroms_konstruktion") not in (None, upp["konstruktion"]):
                passar = False
        else:
            upp_serie = kat["serier"].get(upp.get("serie") or "")
            passar = (upp["slag"] == "MCB" and upp_serie is not None and upp_serie["karakteristik"] == t["uppstroms_karakteristik"]
                      and serie["karakteristik"] == t["nedstroms_karakteristik"])
        if not passar:
            continue
        status, v = _tabell_varde(t, upp["in"], ned["in"], icn)
        if status == "ok":
            funna.append({"id": t["id"], "varde": v, "kalla": t["kalla"], "konstruktion": t.get("uppstroms_konstruktion")})
    if not funna:
        return {"grans": None, "status": "saknas", "kallor": [], "skal": "ingen tabell i katalogen har både uppströms och nedströms märkström"}

    def rang(v):
        return -1.0 if v is None else (math.inf if v == "T" else float(v))
    lagst = min(funna, key=lambda x: rang(x["varde"]))
    return {"grans": lagst["varde"], "status": "tabell", "kallor": funna, "icn_ka": icn}


# ------------------------------------------------------------------ kortslutningsström

def kabel_ur_text(matning):
    """(material, area mm², antal ledare) ur t.ex. 'AXQJ 4×50/16 mm²'; None om texten inte kan tolkas. Aluminium om typbeteckningen börjar med A och har Q (AXQJ), annars koppar."""
    import re
    if not matning:
        return None
    m = re.search(r"(\d+)\s*[×x]\s*(\d+(?:[,.]\d+)?)", matning)
    if not m:
        return None
    namn = matning.strip().split()[0].upper()
    material = "Al" if namn.startswith("A") and "Q" in namn else "Cu"
    return material, float(m.group(2).replace(",", ".")), int(m.group(1))


def resistans_kall_mohm_per_m(material, area):
    """Ledarens resistans vid 20 °C, mΩ/m: kabelmotorns värde vid 70 °C (SEK Handbok 421, tabell 10.8/10.9) omräknat med 0,004 per K."""
    if KABELMOTOR_MAPP not in sys.path:
        sys.path.insert(0, KABELMOTOR_MAPP)
    import kabelmotor as km
    r70 = km.resistans_mohm_per_m(material, "PVC", int(area) if float(area).is_integer() else area)
    if r70 is None:
        return None
    return r70 / (1 + TEMP_KOEFF * (70 - 20))


def kortslutning_efter_kabel(ik_ursprung_ka, r_mohm):
    """Trefasig Ik i kA efter en kabel med resistansen r_mohm, ur Ik vid kabelns början. Källimpedansen Z0 = U/(√3·Ik0) antas rent reaktiv."""
    z0 = SPANNING_V / (math.sqrt(3) * ik_ursprung_ka)
    return SPANNING_V / (math.sqrt(3) * math.hypot(z0, r_mohm))


def ik_ursprung_for(ik_mal_ka, r_mohm):
    """Den Ik vid kabelns början som ger Ik = ik_mal_ka efter kabeln, eller None om målet ligger över det som kabeln släpper fram."""
    z_mal = SPANNING_V / (math.sqrt(3) * ik_mal_ka)
    if z_mal <= r_mohm:
        return None
    return SPANNING_V / (math.sqrt(3) * math.sqrt(z_mal ** 2 - r_mohm ** 2))


def ik_hogsta_efter_kabel(r_mohm):
    """Högsta möjliga Ik efter kabeln: källimpedansen noll."""
    return SPANNING_V / (math.sqrt(3) * r_mohm)


# ------------------------------------------------------------------ kedjan ur placeringen

def _tal(s):
    try:
        return float(str(s).replace(",", ".").strip())
    except (TypeError, ValueError):
        return None


def _funktion(poler):
    return "dvarg_3p" if str(poler) == "3" else "dvarg_1p"


def centraler(pl):
    return {o["id"]: o for o in pl.get("objekt", []) if o.get("typ") == "central" and o.get("id")}


def _namn(c):
    return (c.get("egenskaper") or {}).get("beteckning") or c.get("id")


class Kedja:
    """Centralernas inbördes matning och skyddsapparaterna i den.

    Föräldern är `matas_fran`. En central utan `matas_fran` som har huvudsäkring och matning (lägenhetscentralerna, vars matning inte är byggd) matas ur
    `lgh_fran` om den anges, annars är den okänd. Ingångsapparaten är säkringen som skyddar centralens matning: `matning_sakring`, annars `huvudsakring`.
    Sitter den i ursprunget (befintlig central, centralen utan förälder) är den en säkring av antagen typ, annars en dvärgbrytare."""

    def __init__(self, pl, kat, lgh_fran=None, konstruktion=None):
        self.kat, self.cen, self.grupper = kat, centraler(pl), pl.get("grupper") or {}
        self.konstruktion = konstruktion
        self.lgh_fran = lgh_fran if lgh_fran in self.cen else None
        self.okanda = []

    def forald(self, cid):
        c = self.cen[cid]
        e = c.get("egenskaper") or {}
        if c.get("matas_fran"):
            return c["matas_fran"] if c["matas_fran"] in self.cen else None
        if e.get("huvudsakring") and e.get("matning"):
            return self.lgh_fran
        return None

    def antaget_forald(self, cid):
        return not self.cen[cid].get("matas_fran") and self.forald(cid) is not None

    def ingang(self, cid):
        """Apparaten vid centralens ingång som {"slag", "in", "namn", "serie"} eller None."""
        p = self.forald(cid)
        if p is None:
            return None
        e = self.cen[cid].get("egenskaper") or {}
        a = _tal(e.get("matning_sakring"))
        if a is None:
            a = _tal(e.get("huvudsakring"))
        if a is None:
            return None
        if self.forald(p) is None:
            return {"slag": UPPSTROMS_SLAG_ANTAGET, "in": a, "konstruktion": self.konstruktion, "namn": f"{a:g} A {UPPSTROMS_SLAG_ANTAGET} i {_namn(self.cen[p])}",
                    "antagande": f"säkringen i {_namn(self.cen[p])} antas vara {UPPSTROMS_SLAG_ANTAGET} (kabelberäkningen 2026-12-14); konstruktion "
                                 + (self.konstruktion if self.konstruktion else "(NH00 eller Diazed) och fabrikat är inte kända")}
        serie = self.kat["funktion_serie"]["dvarg_3p"]
        return {"slag": "MCB", "serie": serie, "in": a, "namn": f"{a:g} A {serie} 3-polig, ingång i centralen",
                "antagande": f"ingångens {a:g} A antas vara en dvärgbrytare {serie}, 3-polig, i centralen: placeringen anger bara märkströmmen, "
                             "enlinjeschemat ritar den som säkring och normmotorn som huvudbrytare"}

    def dvarg(self, rating, poler):
        return {"slag": "MCB", "serie": self.kat["funktion_serie"][_funktion(poler)], "in": rating, "poler": int(poler)}

    def grupp_apparater(self, cid):
        ut = []
        for gid, g in self.grupper.items():
            if g.get("central") == cid:
                ut.append((gid, _tal(g.get("sakring")), (g.get("kabelindata") or {}).get("kfas") or "1"))
        return ut

    def par(self):
        """Alla par uppströms → nedströms: ingångsapparaten mot centralens grupper, och förälderns ingångsapparat mot barnets ingångsapparat."""
        ut = []
        for cid, c in self.cen.items():
            p = self.forald(cid)
            e = c.get("egenskaper") or {}
            if p is None:
                if not c.get("matas_fran") and e.get("huvudsakring") and e.get("matning"):
                    self.okanda.append({"central": cid, "namn": _namn(c), "orsak": "matas_fran saknas i placeringen: matningen och dess skydd är inte byggda"})
                continue
            ing = self.ingang(cid)
            if ing is None:
                self.okanda.append({"central": cid, "namn": _namn(c), "orsak": "ingen säkring angiven för matningen (matning_sakring eller huvudsakring)"})
                continue
            matas = (f"centraler utan matas_fran (lägenhetscentralerna) förutsätts matas ur {_namn(self.cen[p])}: placeringen anger det inte") if self.antaget_forald(cid) else None
            for gid, a, fas in self.grupp_apparater(cid):
                if a is None:
                    self.okanda.append({"central": cid, "namn": _namn(c), "orsak": "grupp utan säkring (inget par kan kontrolleras)", "detalj": gid})
                    continue
                ut.append({"niva": f"{_namn(self.cen[p])} → {_namn(c)}", "uppstroms": ing, "nedstroms": self.dvarg(a, fas), "grupper": [gid], "plats": cid,
                           "antaganden": [x for x in (matas, ing.get("antagande")) if x]})
            fing = self.ingang(p)
            if fing is not None:
                ut.append({"niva": f"{_namn(self.cen[p])} → {_namn(c)}", "uppstroms": fing, "nedstroms": self.dvarg(ing["in"], 3),
                           "grupper": [f"ingång {_namn(c)}"], "plats": cid, "antaganden": [x for x in (matas, fing.get("antagande"), ing.get("antagande")) if x]})
            # centralens egen huvudsäkring (enlinjeschemat ritar den som en säkring i ingången), när den finns utöver matningens säkring: säkring mot säkring
            huv = _tal(e.get("huvudsakring"))
            if c.get("matas_fran") and huv is not None and ing["slag"] in ("gG", "gL"):
                ut.append({"niva": f"{_namn(self.cen[p])} → {_namn(c)}", "uppstroms": ing, "nedstroms": {"slag": "gG", "serie": None, "in": huv, "poler": 0},
                           "grupper": [f"huvudsäkring {_namn(c)}"], "plats": cid,
                           "antaganden": [x for x in (ing.get("antagande"),) if x] + [
                               f"placeringen anger huvudsäkring {huv:g} A och matningens säkring {ing['in']:g} A för {_namn(c)}; enlinjeschemat ritar huvudsäkringen som en egen säkring i ingången. "
                               f"Är det samma apparat som matningens säkring finns inget par; är det en egen säkring i {_namn(c)} är paret säkring mot säkring"]})
        return ut

    def kabel(self, cid):
        """(material, area, antal, längd m, matning) för centralens matning, eller None om kabeln inte kan tolkas eller längden saknas."""
        e = self.cen[cid].get("egenskaper") or {}
        kd = kabel_ur_text(e.get("matning"))
        langd = _tal(e.get("matning_langd_m"))
        if kd is None or langd is None:
            return None
        return kd + (langd, e.get("matning"))

    def ik_vid(self, cid, ik_ursprung):
        """"""
        p = self.forald(cid)
        if p is None:
            return {"ka": list(ik_ursprung), "hogst": list(ik_ursprung), "r_mohm": 0.0}
        foralder = self.ik_vid(p, ik_ursprung)
        k = self.kabel(cid)
        r = resistans_kall_mohm_per_m(k[0], k[1]) if k else None
        if r is None or foralder["ka"] is None:
            return {"ka": None, "hogst": foralder["ka"] or foralder["hogst"], "r_mohm": None}
        r_tot = r * k[3]
        r_kum = None if foralder["r_mohm"] is None else foralder["r_mohm"] + r_tot
        ka = [kortslutning_efter_kabel(i, r_kum) for i in ik_ursprung] if r_kum else list(ik_ursprung)
        return {"ka": ka, "hogst": ka, "r_mohm": r_kum}


def _slå_ihop(par):
    """Samma uppströms- och nedströmsapparat i flera centraler eller grupper redovisas på en rad med antal och lista."""
    rader = {}
    for p in par:
        u, n = p["uppstroms"], p["nedstroms"]
        nyckel = (u["slag"], u["in"], u.get("serie"), n["slag"] if "slag" in n else None, n["serie"], n["in"], n["poler"], tuple(p["antaganden"]), "ingång" if p["grupper"][0].startswith("ingång") else ("huvudsäkring" if p["grupper"][0].startswith("huvudsäkring") else "grupp"))
        r = rader.get(nyckel)
        if r is None:
            rader[nyckel] = dict(p, grupper=list(p["grupper"]), platser=[p["plats"]], nivaer=[p["niva"]])
        else:
            r["grupper"] += p["grupper"]
            if p["plats"] not in r["platser"]:
                r["platser"].append(p["plats"])
            if p["niva"] not in r["nivaer"]:
                r["nivaer"].append(p["niva"])
    return list(rader.values())


# ------------------------------------------------------------------ bedömning

def bedom(grans, ik_ka, icn_ka):
    """Utfall för ett par vid en given trefasig Ik (kA) vid nedströmsapparaten."""
    if grans is None:
        return "ej selektiv"
    gr = icn_ka if grans == "T" else float(grans)
    return "selektiv" if ik_ka <= gr + 1e-9 else "delvis selektiv"


def kontrollera(pl, ik_ursprung_ka=ANTAGNA_IK_KA, lgh_fran=None, sokvag_katalog=None, fabrikat=None, konstruktion=None):
    """Hela kontrollen. Returnerar en dict med kabeln, Ik-värdena, paren och det som saknas."""
    kat = las_katalog(sokvag_katalog, fabrikat)
    ked = Kedja(pl, kat, lgh_fran, konstruktion)
    ik0 = list(ik_ursprung_ka)
    par = ked.par()
    kablar = []
    for cid in ked.cen:
        k = ked.kabel(cid)
        r = resistans_kall_mohm_per_m(k[0], k[1]) if k else None
        if r is not None and ked.forald(cid) is not None and not ked.antaget_forald(cid):
            ik = ked.ik_vid(cid, ik0)
            kablar.append({"central": cid, "namn": _namn(ked.cen[cid]), "matning": k[4], "material": k[0], "area": k[1], "langd_m": k[3], "r_kall_mohm_per_m": r, "r_mohm": r * k[3],
                           "ik_hogsta_ka": ik_hogsta_efter_kabel(ik["r_mohm"]) if ik["r_mohm"] else None,
                           "scenarier": [{"ik_ursprung_ka": i, "ik_ka": v} for i, v in zip(ik0, ik["ka"] or [])],
                           "brytformaga": [{"serie": s, "icn_ka": d["brytformaga_ka"], "ik_ursprung_ka": ik_ursprung_for(d["brytformaga_ka"], ik["r_mohm"]) if ik["r_mohm"] else None,
                                            "alltid_under": bool(ik["r_mohm"]) and ik_hogsta_efter_kabel(ik["r_mohm"]) <= d["brytformaga_ka"]}
                                           for s, d in kat["serier"].items()]})
    rader = []
    for p in _slå_ihop(par):
        g = gransvarde(kat, p["uppstroms"], p["nedstroms"])
        icn = g.get("icn_ka") or (kat["serier"].get(p["nedstroms"]["serie"]) or {}).get("brytformaga_ka") if p["nedstroms"]["serie"] else None
        ik = ked.ik_vid(p["plats"], ik0)
        rad = {"niva": p["nivaer"][0] + (f" och {len(p['nivaer']) - 1} till" if len(p["nivaer"]) > 1 else ""), "uppstroms": p["uppstroms"]["namn"],
               "nedstroms": (f"{p['nedstroms']['in']:g} A {p['nedstroms']['serie']} {p['nedstroms']['poler']}-polig" if p["nedstroms"]["serie"]
                             else f"{p['nedstroms']['in']:g} A säkring (huvudsäkring)"),
               "antal": len(p["grupper"]), "grupper": p["grupper"], "platser": p["platser"], "grans": g["grans"], "status": g["status"], "kallor": g["kallor"],
               "icn_ka": icn, "antaganden": p["antaganden"], "skal": g.get("skal"), "ik_kant": ik["ka"] is not None}
        if g["status"] == "saknas":
            rad["utfall"] = ["ej kontrollerat"] * len(ik0)
        elif g["grans"] is None:
            rad["utfall"] = ["ej selektiv"] * len(ik0)
        else:
            gr = icn if g["grans"] == "T" else float(g["grans"])
            if ik["ka"] is not None:
                rad["utfall"] = [bedom(g["grans"], v, icn) for v in ik["ka"]]
                if ik["r_mohm"]:
                    rad["tillaten_ik_ursprung_ka"] = ik_ursprung_for(gr, ik["r_mohm"])
                    rad["alltid_selektiv"] = ik_hogsta_efter_kabel(ik["r_mohm"]) <= gr
            else:
                bound = ik["hogst"]
                rad["utfall"] = [("selektiv" if (bound is not None and v <= gr + 1e-9) else "okänd") for v in (bound or [None] * len(ik0))] if bound else ["okänd"] * len(ik0)
        rader.append(rad)
    return {"fabrikat": kat["fabrikat"], "kablar": kablar, "ik_antagna_ka": ik0, "par": rader, "okanda": ked.okanda, "inte_provat": INTE_PROVAT,
            "uppstroms_slag_antaget": UPPSTROMS_SLAG_ANTAGET, "lgh_fran": ked.lgh_fran, "konstruktion": konstruktion}


def varde_text(v):
    return "ingen selektivitet (streck i källan)" if v is None else ("T (total)" if v == "T" else sv(float(v), 3) + " kA")


def kalla_text(k):
    return f"{k['kalla']['dokument']}, sida {k['kalla']['sida']}"


def okanda_grupperade(okanda):
    """Samma orsak i flera centraler redovisas en gång med listan av centraler (och grupper)."""
    ut = {}
    for o in okanda:
        ut.setdefault(o["orsak"], []).append(o["namn"] + (f" {o['detalj']}" if o.get("detalj") else ""))
    return ut


def rapport_text(res):
    ut = [f"Selektivitet, fabrikat {res['fabrikat']} (tabellvärden ur tillverkarens dokument, se källor nedan)", ""]
    for kb in res["kablar"]:
        ut.append(f"Matning till {kb['namn']}: {kb['matning']}, {sv(kb['langd_m'], 0)} m. R vid 20 °C {sv(kb['r_kall_mohm_per_m'], 3)} mΩ/m, {sv(kb['r_mohm'], 1)} mΩ. "
                  f"Ik vid {kb['namn']} kan med den kabeln inte överstiga {sv(kb['ik_hogsta_ka'])} kA.")
        ut.append("Antagna Ik vid befintlig central (inga uppgifter från nätägaren): " +
                  ", ".join(f"{sv(s['ik_ursprung_ka'], 0)} kA → {sv(s['ik_ka'])} kA vid {kb['namn']}" for s in kb["scenarier"]))
        for bf in kb["brytformaga"]:
            ut.append(f"Brytförmåga {bf['serie']} {sv(bf['icn_ka'], 0)} kA: " + ("Ik vid " + kb["namn"] + " överstiger den aldrig." if bf["alltid_under"] else
                      (f"Ik vid {kb['namn']} överstiger den när Ik vid befintlig central är över {sv(bf['ik_ursprung_ka'])} kA (jämförelse; back-up bedöms inte här)." if bf["ik_ursprung_ka"] else "kan inte jämföras.")))
    if not res["kablar"]:
        ut.append("Ingen matningskabel med längd i placeringen: Ik kan inte beräknas.")
    ut.append("")
    for r in res["par"]:
        gr = "ingen selektivitet" if r["grans"] is None and r["status"] == "tabell" else ("ej tabellerat" if r["status"] == "saknas" else ("T (upp till " + sv(r["icn_ka"], 0) + " kA)" if r["grans"] == "T" else sv(r["grans"], 2) + " kA"))
        ut.append(f"{r['niva']}: {r['uppstroms']} → {r['nedstroms']} ({r['antal']} st: {', '.join(r['grupper'][:6])}{'…' if len(r['grupper']) > 6 else ''})")
        ut.append(f"    gräns {gr}" + (f"; högsta Ik vid befintlig central för selektivitet {sv(r['tillaten_ik_ursprung_ka'])} kA" if r.get("tillaten_ik_ursprung_ka") else "") +
                  ("; selektiv oavsett Ik vid befintlig central" if r.get("alltid_selektiv") else ""))
        ut.append("    utfall vid " + ", ".join(f"{sv(i, 0)} kA: {u}" for i, u in zip(res["ik_antagna_ka"], r["utfall"])))
        if r["status"] == "saknas" and r.get("skal"):
            ut.append(f"    ej kontrollerat: {r['skal']}")
        for a in r["antaganden"]:
            ut.append(f"    antagande: {a}")
        for k in r["kallor"]:
            ut.append(f"    källa {k['id']} ({k.get('konstruktion') or 'konstruktion ej angiven'}): {varde_text(k['varde'])} — {kalla_text(k)}")
    if res["okanda"]:
        ut += ["", "Okänt:"]
        for orsak, namn in okanda_grupperade(res["okanda"]).items():
            ut.append(f"  {orsak} ({len(namn)} st: {', '.join(namn[:5])}{'…' if len(namn) > 5 else ''})")
    ut += ["", "Inte prövat:"] + [f"  {t}" for t in res["inte_provat"]]
    return "\n".join(ut)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Selektivitetskontroll ur Elplans placering")
    ap.add_argument("--projekt", required=True, help="elplan_projekt.json")
    ap.add_argument("--ik", default=",".join(str(int(x)) for x in ANTAGNA_IK_KA), help="antagna Ik vid befintlig central i kA, kommaseparerade")
    ap.add_argument("--konstruktion", default=None, choices=["NH00", "Diazed"], help="säkringens konstruktion i befintlig central, om den är känd; annars redovisas alla tabeller")
    ap.add_argument("--lgh-fran", default=None, help="id på centralen som lägenhetscentraler utan matas_fran förutsätts matas ur, t.ex. AC201-03")
    a = ap.parse_args(argv)
    sys.path.insert(0, HAR)
    import elplan as E
    E.oppna_projekt(a.projekt, spara_senaste=False)
    pl = E.las_placering()
    res = kontrollera(pl, [float(x.replace(",", ".")) for x in a.ik.split(",")], a.lgh_fran, konstruktion=a.konstruktion)
    sys.stdout.reconfigure(encoding="utf-8")
    print(rapport_text(res))


if __name__ == "__main__":
    main()
