# -*- coding: utf-8 -*-
"""Regelvyn: samma svar med och utan installationer, och ett värde på rumsnivå går före projektets."""
import copy

import elplan as E
import regelvy

PL = {"meta": {"regelverk": True, "rum": [{"namn": "Sovrum", "kontur": [0, 0, 4000, 3000]}, {"namn": "Bad", "kontur": [4000, 0, 6000, 2000]}]},
      "objekt": [{"typ": "uttag_dubbel", "x": 100, "y": 100, "id": "1"}], "grupper": {}}


def uttag(d, i=0):
    return next((q["h"] for q in d["rum"][i]["hojder"] if "uttag_dubbel" in q["typer"]), None)


d = regelvy.vy(E, PL)
assert regelvy.vy(E, {**PL, "objekt": []}) == d, "vyn beror på vad som är ritat"
assert uttag(d) == 200 and uttag(d, 1) is None, (uttag(d), uttag(d, 1))
assert any(q["id"] == "ALLA-UTT-1" and q["antal"] == "gäller inte här" for q in d["rum"][1]["krav"]), "badrummet ska vara undantaget"
andrad = copy.deepcopy(PL)
andrad["meta"]["regler"] = [{"id": "uttag.vagg.bostad", "varde": 300}]
andrad["meta"]["rum"][0]["regler"] = [{"id": "uttag.vagg.bostad", "varde": 450}]
q = next(q for q in regelvy.vy(E, andrad)["rum"][0]["hojder"] if "uttag_dubbel" in q["typer"])
assert q["h"] == 450 and q["niva"] == "rum" and len(q["gar_fore"]) == 2, q
print("ok: regelvy")
