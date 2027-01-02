# -*- coding: utf-8 -*-
"""Prov för bibliotek.py: användarens egna filer. Rör bara en tillfällig mapp."""
import io
import os
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
tmp = tempfile.mkdtemp(prefix="bib_")
os.environ["OPENELPLAN_MINA_KATALOGER"] = str(Path(tmp) / "mina_kataloger")
os.environ["ELPLAN_UTAN_FOLJDER"] = "1"
os.environ["ELPLAN_EGNA_SYMBOLER"] = str(Path(tmp) / "egna_symboler.json")
Path(tmp, "egna_symboler.json").write_text(
    '{"kategorier": [{"id": "vvs", "namn": "VVS"}], "symboler": [{"id": "vvs_prov", "namn": "Prov", "kategori": "vvs", '
    '"lager": "V-PROV", "geom": [["c", 0, 0, 1]]}]}', encoding="utf-8")
import bibliotek as b
import elplan
import materialregister

fel = []


def prov(namn, ok):
    if not ok:
        fel.append(namn)
    print(("ok  " if ok else "FEL ") + namn)


def nekas(fn):
    try:
        fn()
    except ValueError:
        return True
    return False


ldt = next((HERE / "ljusdata").rglob("*.ldt")).read_bytes()

# Med förval (den egna OpenElplan): Sverige/el utan fråga. Utan förval (OpenElplan): frågar en gång.
b.FORVAL = ("SE", "el")
prov("förval Sverige/el", b.val() == {"land": "SE", "yrke": "el", "fragad": True})
forval, b.FORVAL = b.FORVAL, None
prov("utan förval: inte frågad, inga förslag", not b.val()["fragad"] and b.lage()["leverantorer"] == [])
b.satt_val(None, None)
prov("nej tack: frågar inte igen", b.val()["fragad"] and b.val()["land"] is None and b.varning_land() is None)
b.FORVAL = forval
b.satt_val("DE", "vvs")
prov("annat land: inga svenska förslag", b.leverantorer("DE", "vvs") == [])
prov("annat land: varning om svenska regler", "Tyskland" in (b.varning_land() or ""))
prov("okänt land nekas", nekas(lambda: b.satt_val("ZZ", "el")))
b.lagg_till_leverantor("Müller Rör GmbH", "https://example.com")
prov("egen leverantör syns", [x["id"] for x in b.leverantorer("DE", "vvs")] == ["muller-ror-gmbh"])
prov("adress måste vara http", nekas(lambda: b.lagg_till_leverantor("X", "javascript:alert(1)")))
b.satt_val("SE", "vvs")
prov("svensk VVS: varning om att kontrollerna gäller el", "VVS" in (b.varning_land() or ""))
b.satt_val("SE", "el")
prov("svensk el: ingen varning", b.varning_land() is None)

r = b.importera("Armatur A.LDT", ldt, "fagerhult")
prov("ljusfil inläst", r["sparade"] == [{"fil": "fagerhult/Armatur A.ldt", "inlast": True}])
prov("samma fil två gånger", b.importera("Armatur A.ldt", ldt, "fagerhult")["redan"] == ["Armatur A.ldt"])
r = b.importera("Armatur A.ldt", ldt + b"\r\n", "fagerhult")
prov("samma namn, nytt innehåll: gamla ligger kvar", r["sparade"][0]["fil"] == "fagerhult/Armatur A_2.ldt" and (b.mapp() / "fagerhult/Armatur A.ldt").exists())
r = b.importera("trasig.ldt", b"inte en ljusfil", "fagerhult")
prov("trasig ljusfil sparas inte", r["hoppade"] and not (b.mapp() / "fagerhult/trasig.ldt").exists())
prov("pdf sparas men läses inte", b.importera("blad.pdf", b"%PDF-1.4 x", "hager")["sparade"][0]["inlast"] is False)
prov("program sparas inte", b.importera("a.exe", b"MZ", "hager")["hoppade"] and not (b.mapp() / "hager/a.exe").exists())

z = io.BytesIO()
with zipfile.ZipFile(z, "w") as f:
    f.writestr("../../ute.ldt", ldt + b" ")
    f.writestr("mapp/inne.ies", "skräp")
    f.writestr("C:\\Windows\\x.csv", "namn\nx\n")
r = b.importera("paket.zip", z.getvalue(), "plejd")
prov("zip kan inte skriva utanför", sorted(s["fil"] for s in r["sparade"]) == ["plejd/ute.ldt", "plejd/x.csv"] and not (Path(tmp) / "ute.ldt").exists())
prov("trasig zip", nekas(lambda: b.importera("t.zip", b"PK nej", "plejd")))
prov("utan leverantör nekas", nekas(lambda: b.importera("a.ldt", ldt, "..")))

prov("ljusfil via bibliotek/", Path(elplan._ljusfil("bibliotek/fagerhult/Armatur A.ldt")).parent == (b.mapp() / "fagerhult").resolve())
gammal = next((HERE / "ljusdata").rglob("*.ldt"))
rel, lev = gammal.relative_to(HERE).as_posix(), gammal.parent.name
prov("gammal sökväg fungerar", Path(elplan._ljusfil(rel)) == gammal)
b.importera(gammal.name, gammal.read_bytes(), lev)
prov("användarens fil går före", Path(elplan._ljusfil(rel)).parent == (b.mapp() / lev).resolve())
prov("sökväg ut ur mappen avvisas", b.sok("bibliotek/../../x.ldt") is None)

csvdata = "Produkt;Art.nr;Pris\nTestventil DN15;V-15;10\n;;\n".encode("cp1252")
fil = b.importera("priser.csv", csvdata, "hager")["sparade"][0]["fil"]
prov("csv-kolumner", b.csv_kolumner(fil)["kolumner"] == ["Produkt", "Art.nr", "Pris"])
prov("namn krävs", nekas(lambda: b.koppla_csv(fil, {"artikelnr": "Art.nr"})))
prov("koppling", b.koppla_csv(fil, {"namn": "Produkt", "artikelnr": "Art.nr"}) == 1)
traff = [x for x in materialregister.index() if x["artikelnr"] == "V-15"]
prov("produkten går att söka bland materialen", len(traff) == 1 and traff[0]["tillverkare"] == "Hager")

(b.mapp() / "val.json").write_text("{trasig", encoding="utf-8")
prov("trasig valfil stoppar inte", b.val()["land"] == "SE" and (b.mapp() / "val.json.trasig").exists())

pl = {"meta": {}, "grupper": {}, "objekt": [{"id": "V1", "typ": "vvs_prov", "x": 0, "y": 0, "grupp": "VS1"}]}
try:
    elplan.symboler()
    elplan.material(pl)
    ok = "V-PROV" in elplan.LAGER
except KeyError:
    ok = False
prov("egen symbol på nytt lager kraschar inte", ok)

print(f"fel={len(fel)}")
raise SystemExit(1 if fel else 0)
