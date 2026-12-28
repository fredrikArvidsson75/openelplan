"""Läser MagiCAD-objekten ur en el-ritning utan MagiCAD: typ, lager, läge, monteringshöjd, texter och ritade linjer.

MagiCAD-objekt är proxyobjekt (ACAD_PROXY_ENTITY) i DWG-filen, och klassen står i DXF-filens CLASSES. Varje objekt bär sin ritade grafik i
AutoCADs format proxy graphics: ett huvud och poster med storlek och typ (linjer, cirklar, texter). Den ger typ, läge och oftast
monteringshöjden (z). En höjd på 0 kan betyda att höjden saknas. Beteckningen vid en apparat är ett eget textobjekt intill den. Objektets egen
data är bitpackad, och bara symbolkoden (MAGI…SWE_…) söks fram ur den. Vilken grupp och central en apparat hör till läses inte.

Läsaren tar en DXF från LibreDWG (dwg2dxf) eller ODA File Converter; de skriver fältkoderna 92/93 respektive 160/161 för samma data.

    python magicad.py ritning.dxf            sammanfattning
    python magicad.py ritning.dxf --json ut.json
"""
import argparse, binascii, collections, json, re, struct

KLASSER = {"MAGIELECTRICALDEVICE": "apparat", "MAGIELECTRICALCABLE": "kabel", "MAGIELECTRICALDIMTEXT": "text",
           "MAGIELECTRICALSWITCHBOARD": "central", "MAGIELECTRICALCABLEPACKET": "kabelpaket", "MAGIELECTRICALGROUPSYMBOL": "gruppsymbol",
           "MAGIELECTRICALARROW": "pil", "MAGIELECTRICALCONDUIT": "rör"}
# posttyper i proxygrafiken
CIRKEL, CIRKELBAGE, POLYLINJE, POLYGON, TRANSFORM_PA, TRANSFORM_PA2, TRANSFORM_AV, TEXT_UNICODE = 2, 4, 6, 7, 29, 30, 31, 38


def poster(data):
    """Proxygrafikens poster som (typ, byte). Kastar ValueError när blocket inte går jämnt upp: hellre ett tydligt fel än halva objektet."""
    if len(data) < 8:
        return []
    _, antal = struct.unpack_from("<II", data, 0)
    p, ut = 8, []
    while p + 8 <= len(data):
        storlek, typ = struct.unpack_from("<II", data, p)
        if storlek < 8 or p + storlek > len(data):
            break
        ut.append((typ, data[p + 8:p + storlek]))
        p += storlek
    if p != len(data) or len(ut) != antal:
        raise ValueError(f"proxygrafiken går inte jämnt upp ({p} av {len(data)} byte, {len(ut)} av {antal} poster)")
    return ut


def _punkter(d):
    (n,) = struct.unpack_from("<I", d, 0)
    return [struct.unpack_from("<3d", d, 4 + 24 * i) for i in range(n)]


def _text(d):
    """(läge, text) ur en unicode-textpost: läge, normal och riktning (tre punkter à 24 byte), sedan nollavslutad UTF-16."""
    lage = struct.unpack_from("<3d", d, 0)
    s = bytearray()
    for i in range(72, len(d) - 1, 2):
        if d[i:i + 2] == b"\0\0":
            break
        s += d[i:i + 2]
    return lage, s.decode("utf-16le", "replace")


def tolka_grafik(data):
    """{linjer, cirklar, texter} i ritningens koordinater (mm)."""
    ut = {"linjer": [], "cirklar": [], "texter": []}
    for typ, d in poster(data):
        if typ in (POLYLINJE, POLYGON):
            p = _punkter(d)
            ut["linjer"].append(p + p[:1] if typ == POLYGON else p)
        elif typ in (CIRKEL, CIRKELBAGE):
            x, y, z, r = struct.unpack_from("<4d", d, 0)
            ut["cirklar"].append((x, y, z, r))
        elif typ == TEXT_UNICODE:
            ut["texter"].append(_text(d))
        elif typ in (TRANSFORM_PA, TRANSFORM_PA2, TRANSFORM_AV):
            raise ValueError("objektet har en transformation, som läsaren inte hanterar än")
    return ut


def _symbolkoder(data):
    """MagiCAD:s symbolkoder ur objektets egen data. Den är bitpackad, så koderna söks i alla åtta förskjutningar."""
    koder = set()
    v = int.from_bytes(data, "big")
    for s in range(8):
        koder.update(m.decode("latin1") for m in re.findall(rb"MAGI\d{3}SWE_\d{2}_[A-Z0-9_]+", (v << s).to_bytes(len(data) + 1, "big")))
    return sorted(k for k in koder if not any(o != k and o.startswith(k) for o in koder))


def _grupper(rader):
    """DXF-raderna som (kod, värde), uppdelade i ett stycke per objekt."""
    ut, cur = [], None
    for i in range(0, len(rader) - 1, 2):
        kod, v = rader[i].strip(), rader[i + 1].strip()
        if kod == "0":
            cur = [(kod, v)]
            ut.append(cur)
        elif cur is not None:
            cur.append((kod, v))
    return ut


def las(sokvag):
    """MagiCAD-objekten i en DXF (ODA, ACAD2018)."""
    with open(sokvag, encoding="utf-8", errors="replace") as f:
        stycken = _grupper(f.read().splitlines())
    klasser, nr = {}, 500
    for s in stycken:
        if s[0][1] == "CLASS":
            klasser[str(nr)] = dict(s).get("1", "")
            nr += 1
    ut = []
    for s in stycken:
        if s[0][1] != "ACAD_PROXY_ENTITY":
            continue
        falt, del_, grafik, data = {}, None, bytearray(), bytearray()
        for kod, v in s:
            if kod in ("160", "92"):            # ODA skriver 160/161, LibreDWG 92/93
                del_ = grafik
            elif kod in ("161", "93"):
                del_ = data
            elif kod == "310" and del_ is not None:
                del_ += binascii.unhexlify(v)
            else:
                falt.setdefault(kod, v)
        klass = klasser.get(falt.get("91", ""), "")
        o = {"handtag": falt.get("5", ""), "typ": KLASSER.get(klass, klass or "okänd"), "lager": falt.get("8", ""), "koder": _symbolkoder(bytes(data))}
        try:
            g = tolka_grafik(bytes(grafik))
        except (ValueError, struct.error) as e:
            o["fel"] = str(e)
            ut.append(o)
            continue
        pts = [p for l in g["linjer"] for p in l] + [(x + dx, y + dy, z) for x, y, z, r in g["cirklar"] for dx, dy in ((-r, -r), (r, r))] + [p for p, _ in g["texter"]]
        if pts:
            xs, ys, zs = zip(*pts)
            o.update(x=round((min(xs) + max(xs)) / 2), y=round((min(ys) + max(ys)) / 2), z=round((min(zs) + max(zs)) / 2))
        o["linjer"] = [[(round(x), round(y), round(z)) for x, y, z in l] for l in g["linjer"]]
        o["texter"] = [t for _, t in g["texter"]]
        ut.append(o)
    return ut


def langd_mm(o):
    """Ritad längd i plan för ett objekts linjer (kabel, kabelpaket)."""
    return sum(((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 for l in o.get("linjer", []) for a, b in zip(l, l[1:]))


def sammanfattning(objekt):
    rader = [f"{len(objekt)} MagiCAD-objekt, {sum('fel' in o for o in objekt)} gick inte att tolka"]
    for typ, n in collections.Counter(o["typ"] for o in objekt).most_common():
        av = [o for o in objekt if o["typ"] == typ]
        z = collections.Counter(o.get("z") for o in av)
        t = collections.Counter(x for o in av for x in o.get("texter", []))
        rad = f"{typ}: {n} st, höjder (mm) {dict(z.most_common(6))}"
        if t:
            rad += f", texter {dict(t.most_common(12))}"
        rader.append(rad)
    return "\n".join(rader)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("dxf")
    ap.add_argument("--json", metavar="FIL")
    a = ap.parse_args()
    objekt = las(a.dxf)
    print(sammanfattning(objekt))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(objekt, f, ensure_ascii=False)
