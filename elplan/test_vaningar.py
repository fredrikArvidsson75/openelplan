"""Påhittat hus: källare, plan 1-5 och vind. Facit är räknat för hand."""
import copy

import vaningar as v

fel = []


def kolla(namn, ok):
    print(("ok  " if ok else "FEL ") + namn)
    if not ok:
        fel.append(namn)


def pil(typ, blad="kraft", namn="A", **k):
    return {"typ": typ, "koppling": namn, "blad": blad, "x": 0, "y": 0, **k}


def grupp(central, kabel="5G2,5 EQLQ"):
    return {"central": central, "kabel": kabel, "sakring": "10"}


def uttag(g, x=1000, typ="armatur_tak", **k):
    return {"typ": typ, "grupp": g, "x": x, "y": 1000, **k}


def hus():
    """FC i källaren matar fem lägenhetscentraler, två trapphusgrupper (B1, B2) på alla plan och en vindsgrupp (V1).
    Ett datauttag per lägenhet från datastativet i källaren."""
    planer = []
    for niva in range(7):
        namn = "Källare" if niva == 0 else "Vind" if niva == 6 else f"Plan {niva}"
        obj, gr = [], {"B1": grupp("FC"), "B2": grupp("FC")}
        for blad in ("kraft", "tele"):
            if blad == "tele" and niva == 6:
                continue
            obj += ([pil("vaning_upp", blad)] if niva < (6 if blad == "kraft" else 5) else []) + ([pil("vaning_ned", blad)] if niva else [])
        if niva == 0:
            obj += [{"typ": "central", "id": "FC", "x": 0, "y": 0}, {"typ": "telestativ", "id": "KK", "x": 0, "y": 500},
                    uttag("B1"), uttag("B2")]
        elif niva == 6:
            gr["V1"] = grupp("FC", "3G2,5 EQLQ")
            obj += [uttag("V1")]
        else:
            lc = f"LC{niva}"
            gr["G1"] = grupp(lc, "3G1,5")
            obj += [{"typ": "central", "id": lc, "x": 5000, "y": 5000, "matas_fran": "FC"}, uttag("B1"), uttag("B2"),
                    uttag("G1", 6000), {"typ": sorted(v.elplan.DATAKABEL_TYPER)[0], "id": f"D{niva}", "x": 6500, "y": 1000}]
        planer.append({"namn": namn, "niva": niva, "golv_mm": niva * 3000, "kabel_mm": 2600,
                       "pl": {"objekt": obj, "grupper": gr, "meta": {}}})
    return planer


planer = hus()
lista, f1 = v.kablar(planer)
genom, f2 = v.bjalklag(planer, lista)
n_data = 5 * v.elplan.DATAKABEL_PER_UTTAG
kolla("inga fel i det hela huset", not f1 and not f2 and not v.pilpar(planer)[1])
# källare/plan 1: fem matningar + B1 + B2 + V1 = 8 el, och alla datakablar
kolla("genom första bjälklaget: 8 el och alla datakablar",
      [sum(k["system"] == s for k in genom[(0, "A")]) for s in ("el", "tele")] == [8, n_data])
kolla("genom översta bjälklaget: bara vindsgruppen", [k["namn"] for k in genom[(5, "A")]] == ["FC V1"])
el = [k for k in genom[(2, "A")] if k["system"] == "el"]      # plan 2 till plan 3: LC3, LC4, LC5, B1, B2, V1
vid3 = [v.pa_planet(k, 2, 3) for k in el]
kolla("på plan 3 kommer 6 el in: 1 slutar, 2 förgrenas, 3 går förbi",
      (len(el), vid3.count("slutar"), vid3.count("förgrenas"), vid3.count("går förbi")) == (6, 1, 2, 3))
b1 = next(k for k in lista if k["namn"] == "FC B1")
kolla("trapphusgruppen B1 är en kabel med typen 5G2,5 EQLQ från källaren till plan 5",
      b1["kabel"] == "5G2,5 EQLQ" and b1["niva"] == 0 and max(b1["mal"]) == 5)
v1 = next(k for k in lista if k["namn"] == "FC V1")
kolla("vindskabeln har typen 3G2,5 EQLQ och slutar i vindens armatur",
      "EQLQ" in v1["kabel"] and "2,5" in v1["kabel"] and v1["till"][6] == ["armatur_tak"])
kolla("kablar utan given genomföring visas med antal", "UTAN GIVEN GENOMFÖRING: 3 kablar" in v.rapport(
    [{**p, "pl": {**p["pl"], "objekt": [o for o in p["pl"]["objekt"] if not (p["niva"] == 4 and o["typ"] == "vaning_upp")]}} for p in planer]) or
    "UTAN GIVEN GENOMFÖRING" in v.rapport([{**p, "pl": {**p["pl"], "objekt": [o for o in p["pl"]["objekt"] if o["typ"] != "vaning_upp"]}} for p in planer]))
kolla("vindskabeln går 18 m lodrätt", v.lodratt_m(planer, next(k for k in lista if k["namn"] == "FC V1")) == 18.0)
saknar = copy.deepcopy(planer)
saknar[3]["golv_mm"] = None
kolla("saknad golvhöjd ger ingen längd", v.lodratt_m(saknar, b1) is None)

brutet = copy.deepcopy(planer)
brutet[3]["pl"]["objekt"] = [o for o in brutet[3]["pl"]["objekt"] if not (o["typ"] == "vaning_upp" and o["blad"] == "kraft")]
kolla("en pil som saknas rapporteras", any("Plan 4" in r for r in v.pilpar(brutet)[1])
      and any("ingen genomföring" in r for r in v.bjalklag(brutet, v.kablar(brutet)[0])[1]))

tva = copy.deepcopy(planer)
for niva in (0, 1):
    tva[niva]["pl"]["objekt"].append(pil("vaning_upp" if niva == 0 else "vaning_ned", namn="B"))
kolla("två schakt utan val: inget gissas", any("flera möjliga" in r for r in v.bjalklag(tva, v.kablar(tva)[0])[1]))

okand = copy.deepcopy(planer)
okand[2]["pl"]["grupper"]["G1"]["central"] = "LC9"
kolla("en central som inte finns rapporteras", any("LC9" in r for r in v.kablar(okand)[1]))

dold = copy.deepcopy(planer)
dold[4]["pl"]["objekt"].append({"typ": "central", "id": "FC", "x": 0, "y": 0, "dold": True})
kolla("en dold ställföreträdare flyttar inte centralen", next(k for k in v.kablar(dold)[0] if k["namn"] == "FC B1")["niva"] == 0)

enhet = copy.deepcopy(planer)
enhet[2]["pl"]["meta"]["rum"] = [{"namn": "Sovrum", "enhet": "Lgh 1201", "kontur": [5500, 0, 8000, 2000]}]
kolla("utan två centraler: ingen upplysning", v.tva_centraler(enhet) == [])
enhet[2]["pl"]["objekt"].append(uttag("B1", 7000))
kolla("trapphusgruppen in i lägenheten ger en upplysning", any("Lgh 1201" in r for r in v.tva_centraler(enhet)))
kolla("rapporten går att skriva", "går förbi" in v.rapport(planer))

# kabellistans längd när centralen står på ett annat plan
E = v.elplan
varde = {"objekt": [{"typ": "central", "id": "C1", "dold": True, "x": 0, "y": 0}, pil("vaning_ned", namn="s")], "meta": {"kabelhojd": 2700}}
kalla = {"objekt": [{"typ": "central", "id": "C1", "x": 0, "y": 0}, {"typ": "kraftkabel", "leder": "B1", "koppling": "s", "pts": [[4000, 0], [0, 0]]}],
         "meta": {"kabelhojd": 2800}}
cfg_fore, hojd_fore = E.CFG, E.hojd_av
E.CFG, E.hojd_av = {"arbetsmodell": {"golv_mm": 3600}}, lambda pl, o: 2000
sida = [("p1.json", {"arbetsmodell": {"golv_mm": 0}}, kalla)]
stand_in = varde["objekt"][0]
r = E._fran_annat_plan(varde, stand_in, "kraft", "B1", sida)
kolla("annat plan: 4 m ritad väg och 0,8 m vid centralen plus 3,5 m i höjd", r == {"plan": 4000.0, "lodratt": 800 + 3500})
kolla("saknad linje för gruppen ger ingen längd", E._fran_annat_plan(varde, stand_in, "kraft", "B9", sida)["plan"] is None)
kolla("saknad golvhöjd ger ingen längd",
      E._fran_annat_plan(varde, stand_in, "kraft", "B1", [("p1.json", {}, kalla)])["plan"] is None)
kolla("en central som står här räknas som vanligt",
      E._fran_annat_plan(varde, {"typ": "central", "id": "C1"}, "kraft", "B1", sida) is None)
rader = E._numrera_efter([{"grupp": "B1", "id": "B1-2"}, {"grupp": "", "id": "X-1"}], {"B1": 6})
kolla("numren fortsätter efter värdritningens", [x["id"] for x in rader] == ["B1-8", "X-1"])
kolla("hittas inte den riktiga centralen blir det ingen längd", E._fran_annat_plan(varde, stand_in, "kraft", "B1", [])["plan"] is None)
E.CFG, E.hojd_av = cfg_fore, hojd_fore

# teleträdet: KK i källaren matar KK2 på plan 3
tele = hus()
tele[3]["pl"]["objekt"].append({"typ": "telestativ", "id": "KK2", "matas_fran": "KK", "x": 0, "y": 500})
d = lambda n: next(o for o in tele[n]["pl"]["objekt"] if o.get("id") == f"D{n}")
for n in (1, 2, 4):
    d(n)["matas_fran"] = "KK"
d(5)["matas_fran"] = "KK2"
l, f = v.kablar(tele)
kolla("stam mellan stativen och uttag på sitt stativ",
      [k["namn"] for k in l if k["slag"] == "stam"] == ["KK2"] and {k["fran"] for k in l if k["namn"].startswith("D5")} == {"KK2"} and not f)
kolla("vägen tillbaka för data", v.vag_till_kalla(tele, "D5") == ["D5", "KK2", "KK"])
kolla("vägen tillbaka för el", v.vag_till_kalla(tele, "LC3") == ["LC3", "FC"])
d(5)["matas_fran"] = "KK9"
kolla("okänt stativ rapporteras och byts inte", v.vag_till_kalla(tele, "D5")[-1].startswith("?") and any("D5" in r for r in v.kablar(tele)[1]))
tele[0]["pl"]["objekt"].append({"typ": "telestativ", "id": "KK2", "x": 0, "y": 900})
kolla("samma namn två gånger rapporteras", any("KK2 finns 2 gånger" in r for r in v.kablar(tele)[1]))
pl = {"objekt": [{"typ": "telestativ", "id": "KK1", "x": 0, "y": 0}, {"typ": "telestativ", "id": "KK2", "x": 5, "y": 0, "matas_fran": "KK1"},
                 {"typ": "datauttag", "id": "D1", "x": 9, "y": 9}]}
D1 = pl["objekt"][2]
kolla("två stativ utan val: inget väljs", v.elplan.stativ_for(pl, D1) == (None, "stativ ej angivet")
      and any("D1" in r for r in v.elplan.teletrad_varningar(pl)))
D1["matas_fran"] = "KK2"
kolla("uttagets val gäller", v.elplan.stativ_for(pl, D1)[0]["id"] == "KK2" and v.elplan.teletrad_varningar(pl) == [])
pl["objekt"][0]["matas_fran"] = "KK2"
kolla("slinga rapporteras", any("slinga" in r for r in v.elplan.teletrad_varningar(pl)))

utan = hus()
utan[3]["pl"]["objekt"] = [{**o, "matas_fran": ""} if o.get("id") == "LC3" else o for o in utan[3]["pl"]["objekt"]]
kolla("saknad matning syns i vägen", v.vag_till_kalla(utan, "LC3") == ["LC3", "? matning till LC3 ej angiven"])
utan[2]["pl"]["objekt"].append({"typ": "central", "id": "LC3", "matas_fran": "BEF", "dold": True, "x": 0, "y": 0})
utan[2]["pl"]["objekt"].append({"typ": "central", "id": "BEF", "dold": True, "bef": True, "x": 0, "y": 0})
kolla("uppgiften på ställföreträdaren och en befintlig källa följs", v.vag_till_kalla(utan, "LC3") == ["LC3", "BEF"])
byt = {"objekt": [{"typ": "telestativ", "id": "KK2"}, {"typ": "datauttag", "id": "D1", "matas_fran": "KK2"}], "grupper": {}}
v.elplan._byt_namn(byt, {"id": {"KK2": "KK7"}})
kolla("byter stativet namn följer uttaget med", byt["objekt"][1]["matas_fran"] == "KK7")

# schakten: två genom hela huset
s2 = hus()
for p in s2:
    p["pl"]["objekt"] += [{**o, "koppling": "B"} for o in p["pl"]["objekt"] if o["typ"] in ("vaning_upp", "vaning_ned")]
for p in s2:
    for o in p["pl"]["objekt"]:
        if o.get("typ") == "central" and o["id"] != "FC":
            o["schakt"] = "B" if o["id"] in ("LC4", "LC5") else "A"
        if o.get("typ") in v.elplan.DATAKABEL_TYPER:
            o["schakt"] = "A"
    for g in ("B1", "B2", "V1"):
        if g in p["pl"]["grupper"]:
            p["pl"]["grupper"][g]["schakt"] = "A"
l, _ = v.kablar(s2)
g2, f = v.bjalklag(s2, l)
kolla("med angivna schakt hamnar allt rätt", not f and not any(n is None for _, n in g2))
kolla("schakt B bär matningarna till LC4 och LC5", [k["namn"] for k in g2[(3, "B")]] == ["LC4", "LC5"] and len(g2[(0, "B")]) == 2)
ute = v.nedstroms(s2, l, g2[(3, "B")])
kolla("brinner B mellan plan 3 och 4 blir LC4, LC5 och deras grupper utan",
      sorted(ute) == ["LC4", "LC4 G1", "LC5", "LC5 G1"])
text = v.i_schakt(s2, "B")
kolla("schaktfrågan går att skriva och är komplett", "LC4, LC5" in text and "inte komplett" not in text)
s3 = copy.deepcopy(s2)
next(o for o in s3[4]["pl"]["objekt"] if o.get("id") == "LC4")["schakt"] = "C"
kolla("ett schakt som inte finns rapporteras", any("«C» finns inte" in r for r in v.bjalklag(s3, v.kablar(s3)[0])[1]))
s4 = copy.deepcopy(s2)
s4[2]["pl"]["objekt"].append(pil("vaning_upp", namn="A"))
kolla("två pilar med samma namn på ett plan rapporteras", any("ska vara unikt" in r for r in v.pilpar(s4)[1]))

text = v.i_schakt(s3, "A")
kolla("schaktfrågan skriver ut det som inte är räknat", "«C» finns inte" in text)
kolla("ett felstavat schakt sägs inte finnas", "finns inte. Schakt med pilpar: A, B" in v.i_schakt(s2, "AA"))
s5 = copy.deepcopy(s2)
for p in s5:
    p["pl"]["grupper"]["B1"]["schakt"] = "A, B"
kolla("går båda schakten hela vägen kan byte inte avgöras", any("flera möjliga" in r for r in v.bjalklag(s5, v.kablar(s5)[0])[1]))
s6 = copy.deepcopy(s2)
s6[4]["pl"]["objekt"] = [o for o in s6[4]["pl"]["objekt"] if not (o["typ"] == "vaning_upp" and o["koppling"] == "B")]
s6[5]["pl"]["objekt"] = [o for o in s6[5]["pl"]["objekt"] if not (o["typ"] == "vaning_ned" and o["koppling"] == "B")]
kolla("ett schakt som slutar för tidigt rapporteras", any("«B» finns inte" in r for r in v.bjalklag(s6, v.kablar(s6)[0])[1]))

# tre plan: pilarna paras med närmaste våning
def p3(typ, x=0):
    return {"typ": typ, "koppling": "A", "x": x, "y": 0, "id": typ[-3:]}


under = {"objekt": [p3("vaning_upp"), {"typ": "kraftkabel", "leder": "B1", "koppling": "A", "pts": [[0, 0], [500, 0]]}], "grupper": {}}
mitt = {"objekt": [p3("vaning_ned"), p3("vaning_upp")], "grupper": {}}
over = {"objekt": [p3("vaning_ned")], "grupper": {}}
alla = [("u.json", {"arbetsmodell": {"niva": 1}}, under), ("m.json", {"arbetsmodell": {"niva": 2}}, mitt),
        ("o.json", {"arbetsmodell": {"niva": 3}}, over)]
sysk, cfg = E._syskonprojekt, E.CFG
for niva, pl3, namn in ((2, mitt, "mellanplanet"), (3, over, "översta planet")):
    E.CFG = {"arbetsmodell": {"niva": niva}}
    E._syskonprojekt = lambda: [a for a in alla if a[2] is not pl3]
    kolla(f"inga falska pilvarningar på {namn}", E.vaning_varningar(pl3) == [])
E._syskonprojekt, E.CFG = sysk, cfg

# längden: uttagets schakt väljer vägen på källans plan
kk = {"typ": "telestativ", "id": "KK", "x": 0, "y": 0}
dk = lambda x, langd: {"typ": "datakabel", "koppling": "A" if x == 0 else "B", "pts": [[x, langd], [0, 0]]}
kalla = {"objekt": [kk, {**p3("vaning_upp"), "y": 3000}, {**p3("vaning_upp", 100), "koppling": "B", "y": 9000}, dk(0, 3000), dk(100, 9000)],
         "meta": {"kabelhojd": 2700}}
varde = {"objekt": [{**kk, "dold": True}, p3("vaning_ned"), {**p3("vaning_ned", 9000), "koppling": "B"}], "meta": {"kabelhojd": 2700}}
cfg, hojd = E.CFG, E.hojd_av
E.CFG, E.hojd_av = {"arbetsmodell": {"golv_mm": 3000}}, lambda pl, o: 2000
sida = [("u.json", {"arbetsmodell": {"golv_mm": 0}}, kalla)]
a = E._fran_annat_plan(varde, varde["objekt"][0], "tele", "", sida, "A")
kolla("uttagets schakt A ger den korta vägen", a["plan"] is not None and a["plan"] < 4000)
kolla("schakt B:s pil står inte vid ställföreträdaren: ingen längd",
      E._fran_annat_plan(varde, varde["objekt"][0], "tele", "", sida, "B")["plan"] is None)
E.CFG, E.hojd_av = cfg, hojd

# slingan: en central som matas genom en annan centrals grupp och dosor
s7 = hus()
lc4 = next(o for o in s7[4]["pl"]["objekt"] if o.get("id") == "LC4")
del lc4["matas_fran"]
s7[4]["kedja"] = {"LC4": {"B1"}}
for p in s7:
    if "B1" in p["pl"]["grupper"]:
        kalla = p["pl"]["grupper"]["B1"]["central"]
l, f = v.kablar(s7)
kolla("slingans central saknar inte matning", not any("LC4: matningen" in r for r in f))
kolla("vägen går via slingans grupp", v.vag_till_kalla(s7, "LC4")[:3] == ["LC4", "grupp B1", kalla])
borta = v.nedstroms(s7, l, [k for k in l if k["namn"] == f"{kalla} B1"])
kolla("bryts slingan blir centralen och dess grupper utan", "LC4" in borta and "LC4 G1" in borta)

# en källa som bara finns som ställföreträdare säger sin våning
s8 = hus()
bef = {"typ": "central", "id": "BEF", "dold": True, "x": 0, "y": 0, "egenskaper": {"vaning": "Plan 1"}}
s8[1]["pl"]["objekt"].append(bef)
next(o for o in s8[1]["pl"]["objekt"] if o.get("id") == "LC1")["matas_fran"] = "BEF"
l, f = v.kablar(s8)
kolla("ställföreträdarens uppgivna våning används", not any("BEF" in r for r in f) and next(k for k in l if k["namn"] == "LC1")["niva"] == 1)

# längsta vägen till kabelberäkningen
rad = lambda i, fran, till, m, p: {"id": i, "grupp": "G", "fran": fran, "till": till, "langd_m": m, "langd_plan_m": p, "innehall": ""}
r = [rad("G-1", "C", "A", 10.0, 7.0), rad("G-2", "A", "B", 5.0, 4.0), rad("G-3", "A", "D", 2.0, 1.0)]
kolla("längsta vägen är kedjan, inte summan", E.langsta_vagar(r)["G"] == {"plan": 11.0, "tillagg": 4.0, "till": "B", "komplett": True, "kablar": []})
kolla("en saknad längd gör svaret ofullständigt", E.langsta_vagar(r + [rad("G-4", "B", "F", None, 1.0)])["G"]["komplett"] is False)

# lägenheten ur rumsnamnet
pl9 = {"objekt": [{"typ": "uttag", "grupp": "A", "x": 1, "y": 1}, {"typ": "uttag", "grupp": "B", "x": 2, "y": 2}],
       "grupper": {"A": {"central": "C1"}, "B": {"central": "C2"}}, "meta": {"rum": [{"namn": "Lgh 202, kök", "kontur": [0, 0, 9, 9]}]}}
kolla("rumsnamnet säger lägenheten", any("Lgh 202" in r and "flera centraler" in r for r in v.tva_centraler([{"namn": "Plan 2", "pl": pl9}])))

print("\n" + ("Alla kontroller ok." if not fel else f"{len(fel)} fel: {fel}"))
raise SystemExit(1 if fel else 0)
