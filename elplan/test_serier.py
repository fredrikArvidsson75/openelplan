"""serier.json och valet av brytarserie: byte fram och tillbaka, luckor, egna val och serier med flera artiklar per roll."""
import copy
import kodkopplingar as K

d = K.serier()
for s in d["serier"]:
    assert set(s["roller"]) <= set(d["roller"]), (s["id"], "okänd roll")
    for art in s["roller"].values():
        assert art and all(x.get("namn") and x.get("e_nr") is not None and x.get("kontrollerad") for x in art), s["id"]

o = {"typ": "uttag_dubbel", "x": 0, "y": 0}
pl = lambda serie: {"meta": {"serier": {"brytarserie": serie}}}
ex, one = K.produkt(pl("exxact-vit"), o, "XD101"), K.produkt(pl("elko-one-renvit"), o, "XD101")
assert ex["e_nr"] == "18 202 96" and ex["tillverkare"] == "Schneider Electric" and one["e_nr"] == "18 400 89"
assert K.produkt(pl("exxact-vit"), o, "XD101") == ex, "tillbaka igen ska ge samma produkt"
assert not any(K.produkt({"meta": {}}, o, "XD101").values()), "utan vald serie fylls inget i"
assert not any(K.produkt(pl("exxact-vit"), dict(o, bef=True), "XD101").values()), "befintligt får ingen produkt"
assert not any(K.produkt(pl("exxact-vit"), o, "XD101", True).values()), "utanpåliggande får ingen infälld apparat"
assert K.produkt(pl("exxact-vit"), {"typ": "uttag_horn"}, "XD101", True)["e_nr"] == "18 214 77"

egen = dict(o, tillverkare="ABB", e_nr="11 111 11")
assert K.produkt(pl("exxact-vit"), egen, "XD101")["e_nr"] == "11 111 11"
assert K.produkt(pl("exxact-vit"), dict(o, tillverkare="ABB"), "XD101")["e_nr"] == "", "eget märke får inte seriens nummer"
assert "eget val" in K.serienot(pl("exxact-vit"), "uttag_dubbel", "infälld", {"tillverkare": "ABB", "artikelnr": "", "e_nr": "11 111 11"})
tom = {f: "" for f in K.PRODUKTFALT}
assert "saknas i serien" in K.serienot(pl("berker-1930"), "uttag_dubbel", "infälld", tom)
assert K.serienot(pl("exxact-vit"), "trappbrytare", "infälld", K.produkt(pl("exxact-vit"), {"typ": "trappbrytare"}, "")).startswith("ram säljs separat")
assert K.serienot({"meta": {}}, "uttag_dubbel", "infälld", tom) == ""

# en serie där insats och vippa säljs var för sig
prov = copy.deepcopy(d)
prov["serier"].append({"id": "prov", "slag": "brytarserie", "tillverkare": "T", "namn": "P", "lank": "",
                       "roller": {"trapp": [{"namn": "insats", "e_nr": "1", "artikelnr": "A"}, {"namn": "vippa", "e_nr": "2", "artikelnr": "B"}]}})
K._cache["_serier"] = prov
assert K.produkt(pl("prov"), {"typ": "trappbrytare"}, "") == {"tillverkare": "T", "artikelnr": "A + B", "e_nr": "1 + 2"}
K._cache.pop("_serier")
assert any(x["e_nr"] == "18 202 96" for x in K.exempel("uttag_dubbel")), "serierna syns även som exempelprodukter"
print("Alla tester klarade.")
