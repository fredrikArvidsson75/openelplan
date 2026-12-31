#!/usr/bin/env python3
"""Test av dxf_block.py: symboler som block med attribut i DXF-exporten."""
import math
import tempfile
from pathlib import Path

import dxf_block
import elplan
import sb11

FEL = []


def kolla(namn, ok):
    print(("ok  " if ok else "FEL ") + namn)
    if not ok:
        FEL.append(namn)


def rita(d, b, x, y, vrid, varden):
    a = math.radians(vrid)
    p = lambda u, v: (x + u * math.cos(a) - v * math.sin(a), y + u * math.sin(a) + v * math.cos(a))
    d.objekt = "XD1-01"
    with b.symbol(d, "uttag_dubbel", "E-UTTAG", (x, y), vrid, varden):
        d.linje("E-UTTAG", p(0, 0), p(100, 0))
        d.cirkel("E-UTTAG", p(50, 50), 20)
        d.poly("E-UTTAG", [p(0, 0), p(10, 20), p(30, 0)], True)


def varden_i(rader, typ, kod):
    ut, nu = [], ""
    for r in rader:
        k, v = r.split("\r\n", 1)
        if k == "0":
            nu = v
        elif nu == typ and k == kod:
            ut.append(v)
    return ut


d, b = elplan.Dxf(50), dxf_block.Block()
rita(d, b, 1000, 2000, 0, {"ObjectID": "XD1-01", "Gruppnamn": "201-G1"})
rita(d, b, 5000, 2000, 90, {"ObjectID": "XD1-02"})
kolla("lika symboler vridna olika delar definition", len(b.definitioner) == 1)
kolla("två insättningar med rätt vridning", varden_i(d.rader, "INSERT", "50") == ["0.000", "90.000"])
kolla("geometrin ligger på lager 0", set(varden_i(b.rader, "LINE", "8") + varden_i(b.rader, "CIRCLE", "8")) == {"0"})
kolla("insättningen ligger på symbolens lager", set(varden_i(d.rader, "INSERT", "8")) == {"E-UTTAG"})
kolla("alla taggar på varje insättning", len(varden_i(d.rader, "ATTRIB", "2")) == 2 * len(dxf_block.TAGGAR))
kolla("värdet följer med och saknat värde är tomt", "201-G1" in varden_i(d.rader, "ATTRIB", "1") and "" in varden_i(d.rader, "ATTRIB", "1"))
kolla("skrivarens läge återställs", d.objekt == "XD1-01" and d.T is None)

T = {"a": 0.0, "b": 1.0, "tx": 100.0, "ty": 200.0}      # 90 grader och förskjutning, som ett vridet DWG-underlag
d, b = elplan.Dxf(50, T), dxf_block.Block()
rita(d, b, 1000, 2000, 0, {})
kolla("underlagets läge och vridning ligger på insättningen",
      (varden_i(d.rader, "INSERT", "10"), varden_i(d.rader, "INSERT", "20"), varden_i(d.rader, "INSERT", "50"))
      == (["-1900.000"], ["1200.000"], ["90.000"]))
kolla("blockets geometri bär inte underlagets läge", varden_i(b.rader, "LINE", "11") == ["100.000"])

rader, lager = sb11.oversatt(b.rader + d.rader, {"E-UTTAG": (5, (0, 0, 1))})
kolla("SB 11 lämnar lager 0 orört", set(varden_i(rader, "LINE", "8")) == {"0"} and "0" not in lager)
kolla("SB 11 byter insättningens lager", varden_i(rader, "INSERT", "8") == ["E-63----EB-"])

fil = elplan.Dxf(50).tillbaka({}, b.rader).decode("cp1252")
kolla("enheten är millimeter", "$INSUNITS\r\n70\r\n4\r\n" in fil)
kolla("BLOCKS kommer före ENTITIES", 0 < fil.index("2\r\nBLOCKS") < fil.index("2\r\nENTITIES"))

# hela vägen genom exporten: en symbol blir en insättning, och block går att stänga av
pl = {**elplan.tom_placering(), "objekt": [{"typ": "uttag_dubbel", "x": 1000, "y": 1000, "rot": 0},
                                           {"typ": "uttag_dubbel", "x": 3000, "y": 1000, "rot": 90}]}
with tempfile.TemporaryDirectory() as td:
    bak = {"figurer": [], "texter": [], "visa": [0, 0, 5000, 3000]}
    med = elplan.exportera_dxf(pl, bak, mal=Path(td) / "med.dxf").read_text(encoding="cp1252")
    utan = elplan.exportera_dxf({**pl, "meta": {"export_block": False}}, bak, mal=Path(td) / "utan.dxf").read_text(encoding="cp1252")
rad = med.splitlines()
par = list(zip(rad[0::2], rad[1::2]))
kolla("två uttag ger två insättningar", sum(1 for k, v in par if k == "0" and v == "INSERT") == 2)
kolla("attributen finns i filen", sum(1 for k, v in par if k == "2" and v == "ObjectID") >= 2)
kolla("meta export_block false ger lösa streck", "INSERT" not in utan and "BLOCKS" not in utan)

# standardläget under SB 11: en bokstav i en symbol stannar på textlagret, och ett befintligt objekt behåller sitt lager
bokstav = next(x for x in elplan.symboler() if any(g[0] == "t" for g in x.get("geom", [])))
pl = {**elplan.tom_placering(), "meta": {"export_sb11": True},
      "objekt": [{"typ": bokstav["id"], "x": 1000, "y": 1000, "rot": 0},
                 {"typ": "uttag_dubbel", "x": 3000, "y": 1000, "rot": 0, "bef": True}]}
with tempfile.TemporaryDirectory() as td:
    fil = elplan.exportera_dxf(pl, {"figurer": [], "texter": [], "visa": [0, 0, 5000, 3000]}, mal=Path(td) / "sb.dxf")
    rad = fil.read_text(encoding="cp1252").splitlines()
rader = [f"{k}\r\n{v}" for k, v in zip(rad[0::2], rad[1::2])]
i = rader.index("2\r\nBLOCKS")
j = rader.index("2\r\nENTITIES")
kolla("bokstaven i blocket ligger på ett textlager", any(l[8:10] == "T1" for l in varden_i(rader[i:j], "TEXT", "8")))
kolla("grafiken i blocket ligger på lager 0", set(varden_i(rader[i:j], "LINE", "8")) <= {"0"})
kolla("befintligt objekt sätts in på ett befintligtlager", any(l.endswith("E") for l in varden_i(rader[j:], "INSERT", "8")))

# kabeluppgifter på linjerna: en kabel, en tjockis med två och en ritad kabellinje
pl = {**elplan.tom_placering(), "meta": {"ledningar_i_export": True, "tjockis": True},
      "grupper": {g: {"sakring": "10", "kabel": "3G1,5", "central": "AC1"} for g in ("G1", "G2")},
      "objekt": [{"typ": "central", "id": "AC1", "x": 1000, "y": 1000},
                 {"typ": "uttag_dubbel", "id": "A", "x": 6000, "y": 1000, "grupp": "G1"},
                 {"typ": "uttag_dubbel", "id": "B", "x": 6000, "y": 4000, "grupp": "G2"},
                 {"typ": "kraftkabel", "id": "WD1", "kabel": "FXQJ 4x25", "langd_m": 12, "pts": [[500, 8000], [9000, 8000]]}]}
delar = elplan.ledningsdelar(pl)
kolla("varje del vet sina kablar, lika många som antalet", bool(delar) and all(len(d["kablar"]) == d["antal"] for d in delar if "kablar" in d))
kolla("två grupper delar en sträcka", any(d["antal"] == 2 for d in delar))
with tempfile.TemporaryDirectory() as td:
    fil = elplan.exportera_dxf(pl, {"figurer": [], "texter": [], "visa": [0, 0, 10000, 9000]}, mal=Path(td) / "k.dxf")
    txt = fil.read_text(encoding="cp1252")
for rad in ("kabel_id=G1-1", "kabel_id=G2-1", "antal=2", "kabel=3G1,5", "till=XD101-01 Uttag", "kabel_id=WD201-01", "kabel=FXQJ 4x25", "kabel_langd_m=12"):
    kolla(f"XDATA har {rad}", f"\n1000\n{rad}" in txt.replace("\r\n", "\n"))
kolla("en lång XDATA-sträng kapas vid 255 tecken", max(len(r) for r in txt.splitlines() if r.startswith("fran=") or r.startswith("till=")) <= 255)

print("\n" + ("Alla kontroller ok." if not FEL else f"{len(FEL)} fel: {FEL}"))
raise SystemExit(1 if FEL else 0)
