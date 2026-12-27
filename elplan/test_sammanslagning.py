"""Två som ändrar samma placering: inget som en av dem gjort får försvinna."""
import copy
import random

from sammanslagning import slaihop


def o(i, x=0, **k):
    return {"id": i, "typ": "uttag1", "x": x, "y": 0, "rot": 0, "grupp": "", **k}


def pl(*objekt, grupper=None, rum=None, **meta):
    return {"objekt": list(objekt), "grupper": grupper or {}, "meta": {"rum": rum or [], **meta}}


def ids(p):
    return sorted(x["id"] for x in p["objekt"])


def run():
    bas = pl(o("Q01"), o("Q02"))
    # olika objekt
    r, _, n = slaihop(bas, pl(o("Q01", 5), o("Q02")), pl(o("Q01"), o("Q02", 7)))
    assert [x["x"] for x in r["objekt"]] == [5, 7] and not n
    # samma nya id: båda finns kvar, det inkommande numreras om och det som pekar på det följer med
    m = pl(o("Q01"), o("Q02"), o("Q03", 1), o("F01", matas_fran="Q03"))
    r, byt, _ = slaihop(bas, m, pl(o("Q01"), o("Q02"), o("Q03", 2)))
    assert ids(r) == ["F01", "Q01", "Q02", "Q03", "Q04"] and byt["id"] == {"Q03": "Q04"}
    assert next(x for x in r["objekt"] if x["id"] == "F01")["matas_fran"] == "Q04"
    # samma nya grupp med olika innehåll: två grupper
    r, byt, n = slaihop(bas, pl(o("Q01", grupp="U1"), o("Q02"), grupper={"U1": {"sakring": "C10"}}),
                        pl(o("Q01"), o("Q02", grupp="U1"), grupper={"U1": {"sakring": "C16"}}))
    assert set(r["grupper"]) == {"U1", "U2"} and byt["grupp"] == {"U1": "U2"} and n
    assert [x["grupp"] for x in r["objekt"]] == ["U2", "U1"]
    # flytt mot gruppbyte på samma objekt: båda gäller
    r, _, n = slaihop(bas, pl(o("Q01", 9), o("Q02")), pl(o("Q01", grupp="K"), o("Q02")))
    assert r["objekt"][0]["x"] == 9 and r["objekt"][0]["grupp"] == "K" and not n
    # båda flyttar: den senaste gäller och det syns
    r, _, n = slaihop(bas, pl(o("Q01", 9), o("Q02")), pl(o("Q01", 3), o("Q02")))
    assert r["objekt"][0]["x"] == 9 and n
    # en tar bort, en ändrar: kvar. En tar bort orört: borta
    r, _, n = slaihop(bas, pl(o("Q02")), pl(o("Q01", 4), o("Q02")))
    assert ids(r) == ["Q01", "Q02"] and n
    r, _, n = slaihop(bas, pl(o("Q02")), bas)
    assert ids(r) == ["Q02"] and not n
    # rum från båda
    ka, sa = {"namn": "Kök", "kontur": [0, 0, 1, 1]}, {"namn": "Sovrum", "kontur": [1, 1, 2, 2]}
    r, _, _ = slaihop(pl(), pl(rum=[ka]), pl(rum=[sa]))
    assert {x["namn"] for x in r["meta"]["rum"]} == {"Kök", "Sovrum"}
    # två nya rum med samma namn: båda finns kvar
    r, _, n = slaihop(pl(), pl(rum=[ka]), pl(rum=[{"namn": "Kök", "kontur": [5, 5, 6, 6]}]))
    assert sorted(x["namn"] for x in r["meta"]["rum"]) == ["Kök", "Kök 2"] and n
    # byter en grupp namn följer ledningsdragningen och styrgruppen med
    r, _, _ = slaihop(pl(), pl(grupper={"U1": {"a": 1}, "S": {"styr_grupper": ["U1"]}}, dragning={"U1": [{"fran": "a"}]}),
                      pl(grupper={"U1": {"a": 2}}))
    assert r["grupper"]["S"]["styr_grupper"] == ["U2"] and set(r["meta"]["dragning"]) == {"U2"}
    # objekt utan id (befintliga): båda hållens tillägg och borttag
    bef = lambda x: {"typ": "uttag1", "x": x, "y": 0, "bef": True}
    r, _, _ = slaihop(pl(bef(1), bef(2)), pl(bef(1), bef(3)), pl(bef(2), bef(1), bef(4)))
    assert sorted(x["x"] for x in r["objekt"]) == [1, 3, 4]
    # inställningar i meta
    r, _, n = slaihop(pl(datum="a"), pl(datum="a", status="X", id_nasta={"Q": 5}), pl(datum="b", id_nasta={"Q": 3, "F": 2}))
    assert r["meta"]["datum"] == "b" and r["meta"]["status"] == "X" and r["meta"]["id_nasta"] == {"Q": 5, "F": 2} and not n
    # slumpprov: allt någon lagt till finns kvar, och inga id krockar
    rnd = random.Random(1)
    for _ in range(500):
        bas = pl(*[o(f"Q{i:02d}", i) for i in range(1, rnd.randint(1, 6))])
        sidor = []
        for marke in ("a", "b"):
            p = copy.deepcopy(bas)
            p["objekt"] = [x for x in p["objekt"] if rnd.random() > 0.2]
            for x in p["objekt"]:
                if rnd.random() < 0.3:
                    x["grupp"] = marke
            nast = len(bas["objekt"]) + 1
            p["objekt"] += [o(f"Q{nast + k:02d}", anm=f"{marke}{k}") for k in range(rnd.randint(0, 3))]
            sidor.append(p)
        r, _, _ = slaihop(bas, *sidor)
        vill = {x["anm"] for p in sidor for x in p["objekt"] if x.get("anm")}
        assert vill == {x["anm"] for x in r["objekt"] if x.get("anm")}
        assert len(ids(r)) == len(set(ids(r)))


if __name__ == "__main__":
    run()
    print("Alla tester klarade")
