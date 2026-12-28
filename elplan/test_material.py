"""Materialregistret: inga fel i filerna, koderna följer symbolen, byten tappar inget, och trasiga filer upptäcks."""
import copy
import elplan as E
import kodkopplingar as K
import materialregister as M
import sammanslagning

assert M.kontroll()["fel"] == [], M.kontroll()["fel"]
alla = M.index()
assert alla and all(set(p) >= {"kalla", "roll", "bip", "atl", "e_nr", "artikelnr"} for p in alla)
t = M.sok("18 202 96", poster=alla)
assert t and t[0]["bip"] == ["XD101"] and M.sok("1820296", poster=alla), "sök på E-nummer, med och utan mellanslag"
assert M.sok("exxact kron", poster=alla) and not M.sok("finnsinte12345", poster=alla)

objekt = [{"typ": t, "x": i * 2000, "y": 0} for i, t in enumerate(("uttag_dubbel", "trappbrytare", "vaxelbrytare", "datauttag", "lamputtag", "central"))]
pl = lambda serie: {"objekt": copy.deepcopy(objekt), "grupper": {}, "meta": {"serier": {"brytarserie": serie}}}
koder = lambda rader: sorted((r["post"], r["antal"], r["bip"], str(r.get("atl"))) for r in rader if not r["post"].startswith("Ram "))      # ramarna beror på serien
rader = {s["id"]: E.material(pl(s["id"])) for s in K.serier()["serier"]}
forsta = koder(rader["exxact-vit"])
for serie, r in rader.items():
    assert koder(r) == forsta, f"{serie}: antal eller koder ändrades av serievalet"

# en apparat av två: dosorna följer serien, egen produkt ger en dosa
prov = copy.deepcopy(K.serier())
prov["serier"].append(dict(prov["serier"][0], id="prov-dosor", dosor={"uttag2": 2}))
K._cache["_serier"] = prov
o = {"typ": "uttag_dubbel"}
assert K.dosor(pl("prov-dosor"), o) == 2 and K.dosor(pl("exxact-vit"), o) == 1 and K.dosor(pl("prov-dosor"), dict(o, e_nr="1")) == 1

# central och brytarserie väljs var för sig
b = pl("exxact-vit")
b["meta"]["serier"]["centralserie"] = "eldon-med640"
assert K.produkt(b, {"typ": "central"}, "")["e_nr"] == "51 722 66" and K.produkt(b, {"typ": "uttag_dubbel"}, "")["e_nr"] == "18 202 96"
assert K.produkt(pl("exxact-vit"), {"typ": "central"}, "")["e_nr"] == "" and K.produkt(b, {"typ": "central", "e_nr": "1"}, "")["e_nr"] == "1"
assert koder(E.material(b)) == forsta, "centralvalet ändrade antal eller koder"

# dosorna följer gipset; saknas dosa för gipset sätts inget nummer
def dosrad(serie, gips=None, post="Apparatdosa 70 mm"):
    p = {"meta": {"serier": {"dosserie": serie}, **({"gips": gips} if gips else {})}}
    return K.radprodukter(p, [{"post": post, "anm": ""}])[0]
assert dosrad("schneider-multifix")["e_nr"] == "14 201 88" and dosrad("schneider-multifix", {"vagg": 1})["e_nr"] == "14 201 87"
assert dosrad("elko-flexi")["e_nr"] == "14 207 75" and dosrad("elko-flexi", post="Takdosa 80 mm")["e_nr"] == "14 202 72"
b = dosrad("elko-flexi", {"tak": "betong"}, "Takdosa 80 mm")
assert not b.get("e_nr") and "ingen dosa" in b["anm"]

p = {"meta": {"serier": {"dosserie": "elko-flexi"}, "radprodukt": {"Apparatdosa 70 mm": {"e_nr": "1"}}}}
r = K.radprodukter(p, [{"post": "Apparatdosa 70 mm", "anm": ""}])[0]
assert r["e_nr"] == "1" and r["anm"] == ""

# många apparater mot samma massiva vägg i ett rum ger en fråga om väggen
_bakom, _rum = E.vagg_bakom, E.rum_for
E.vagg_bakom, E.rum_for = (lambda o, s=None: {"massiv": True}), (lambda pl, x, y: "Kök")
rad_ = [{"typ": "uttag1", "x": i, "y": 0, "rot": 0} for i in range(E.VAGG_MANGA)]
assert "Installationstät" in E.installationstat_varningar({"objekt": rad_})[0]
assert E.installationstat_varningar({"objekt": rad_[1:]}) == [] == E.installationstat_varningar({"objekt": [dict(o, bef=True) for o in rad_]})
E.vagg_bakom, E.rum_for = _bakom, _rum

# ramar räknas för det som säljs utan ram: trappbrytare och datauttag var sin, två brytare tätt delar en 2-facksram
def ramar(objekt_):
    p = {"objekt": [dict(o, montage="infällt") for o in objekt_], "grupper": {}, "meta": {"serier": {"brytarserie": "exxact-vit"}}, "ritningsskala": 50}
    return {r["post"]: r["antal"] for r in E.ram_material(p)}
assert ramar([{"typ": "trappbrytare", "x": 0, "y": 0}, {"typ": "datauttag", "x": 5000, "y": 0}]) == {"Ram 1-fack": 2}
assert ramar([{"typ": "trappbrytare", "x": 0, "y": 0}, {"typ": "vaxelbrytare", "x": 80, "y": 0}]) == {"Ram 2-fack": 1}
assert ramar([{"typ": "trappbrytare", "x": 0, "y": 0, "bef": True}]) == {}
assert E.jfb_antal_varningar({"grupper": {f"G{i}": {"jfb": "J1"} for i in range(E.JFB_MAX_GRUPPER + 1)}})
assert not E.jfb_antal_varningar({"grupper": {f"G{i}": {"jfb": "J1"} for i in range(E.JFB_MAX_GRUPPER)}})

# trasiga filer ska synas
trasig = copy.deepcopy(prov)
trasig["roller"]["uttag2"]["symboler"].append("uttag1")
s = trasig["serier"][0]["roller"]
s["kron"][0].update(e_nr="123", kontrollerad="")
s["data"][0]["egenskaper"] = {"portar": 2, "kategori": 5, "skarm": "UTP"}
K._cache["_serier"] = trasig
f = " ".join(M.kontroll()["fel"])
for ord_ in ("två roller", "fel form", "saknar namn, nummer eller källa", "kategori 6, delen har 5"):
    assert ord_ in f, (ord_, f)
K._cache.pop("_serier")
assert "som inte finns" in M.kontroll(pl=pl("okänd"))["fel"][0]

# två användare: en byter serie, en flyttar ett objekt; båda ändringarna finns kvar
bas = pl("exxact-vit")
E.tilldela_id(bas)
mitt, deras = copy.deepcopy(bas), copy.deepcopy(bas)
mitt["meta"]["serier"]["brytarserie"] = "elko-rs-renvit"
deras["objekt"][0]["x"] = 500
ut = sammanslagning.slaihop(bas, mitt, deras)
ut = ut[0] if isinstance(ut, tuple) else ut
assert ut["meta"]["serier"]["brytarserie"] == "elko-rs-renvit" and ut["objekt"][0]["x"] == 500

if (K.HERE / "serier_egna.json").exists() and (K.HERE / "jung_ls_katalog.json").exists():      # privat
    j = K.produkt(pl("jung-ls990"), {"typ": "trappbrytare"}, "")
    assert j["artikelnr"] == "506 U + LS 990 WW" and j["e_nr"] == "" and j["tillverkare"] == "Jung"
    assert "eget val" not in K.serienot(pl("jung-ls990"), "trappbrytare", "infälld", j)
    assert "eget val" in K.serienot(pl("jung-ls990"), "trappbrytare", "infälld", dict(j, artikelnr="X"))
    refs = {a["ref"] for a in M._las("jung_ls_katalog.json")["artiklar"]}
    for insats, platta in (("506 U", "LS 990 WW"), ("505 U", "LS 995 WW")):
        assert insats in next(a for a in M._las("jung_ls_katalog.json")["artiklar"] if a["ref"] == platta)["passar"]
    assert "UAE 8-8 UPO K6 US" in refs
print("Alla tester klarade.")
