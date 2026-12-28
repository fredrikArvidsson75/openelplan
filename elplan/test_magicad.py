"""Test av magicad.py med påhittade byte (ingen kunddata)."""
import os, struct, tempfile
import magicad as M


def post(typ, d):
    return struct.pack("<II", len(d) + 8, typ) + d


def grafik(*poster):
    kropp = b"".join(poster)
    return struct.pack("<II", len(kropp) + 8, len(poster)) + kropp


linje = post(M.POLYLINJE, struct.pack("<I", 2) + struct.pack("<6d", 0, 0, 1200, 3000, 4000, 1200))
text = post(M.TEXT_UNICODE, struct.pack("<9d", 100, 200, 500, 0, 0, 1, 1, 0, 0) + "KB".encode("utf-16le") + b"\0\0\0\0")
g = M.tolka_grafik(grafik(linje, text))
assert g["linjer"][0][1] == (3000, 4000, 1200) and g["texter"] == [((100, 200, 500), "KB")]
assert M.langd_mm(g) == 5000
for trasig in (grafik(linje)[:-3], grafik(post(M.TRANSFORM_PA, b"\0" * 128))):
    try:
        M.tolka_grafik(trasig)
        raise AssertionError("trasig grafik godtogs")
    except ValueError:
        pass
# koden hittas också när den ligger bitförskjuten i objektets data
v = int.from_bytes(b"\0MAGI820SWE_01_G820_3_7\0", "big") >> 3
assert M._symbolkoder(v.to_bytes(25, "big")) == ["MAGI820SWE_01_G820_3_7"]
# en hel fil: klassnamnet slås upp via CLASSES, och grafik och data hålls isär
h = grafik(linje).hex()
rader = ["0", "CLASS", "1", "MAGIELECTRICALCABLE", "0", "ACAD_PROXY_ENTITY", "5", "A1", "8", "E-63", "91", "500",
         "160", str(len(h) // 2), "310", h, "161", "8", "310", "00", "0", "EOF", ""]
with tempfile.TemporaryDirectory() as d:
    f = os.path.join(d, "t.dxf")
    open(f, "w").write("\n".join(rader))
    o, = M.las(f)
assert (o["typ"], o["lager"], o["x"], o["y"], o["z"]) == ("kabel", "E-63", 1500, 2000, 1200) and "fel" not in o
print("Alla tester klarade.")
