# -*- coding: utf-8 -*-
"""IFC-visare: sidan /modell i OpenElplan ritar vilken IFC-fil som helst i webbläsaren, med snittlåda, våningar, klasser och sök.

Det här är serverdelen. Den läser IFC med ifcopenshell, i en EGEN process (iteratorn i ifcopenshell kraschar när den
städas, och OpenElplan ska aldrig dras med), och skriver två filer i cachemappen:
    <nyckel>.bin        geometri, i ett kompakt binärt format som sidan läser rakt in i three.js
    <nyckel>.egen.json  egenskaperna (Pset/Qto) per objekt, läses först när någon klickar på ett objekt

Binärformatet:  uint32 (little endian) längd på huvudet · huvudet som UTF-8 JSON · fyllnad till 4 byte ·
                nv*3 float32 (hörnen, i meter, three.js-axlar: x = IFC x, y = IFC z (uppåt), z = -IFC y, minus origo) ·
                ni uint32 (triangelindex, lokala per objekt).
Huvudet bär bland annat origo (IFC-koordinater i meter som hörnen är förskjutna med, så att decimalerna räcker även i SWEREF),
materialtabellen, våningarna och en post per objekt (id, klass, namn, hörn- och indexintervall, materialgrupper, ruta).

Körning av konverteringen för hand:   python ifc_vy.py --konvertera in.ifc ut_bas
Kräver:   pip install ifcopenshell numpy
"""
import hashlib
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HER = Path(__file__).resolve().parent
KONV_VERSION = 3                                # höj när formatet eller tolkningen ändras: gammal cache blir då ogiltig
CACHE = Path(tempfile.gettempdir()) / "elplan_ifc_cache"
BEHALL = 12                                        # så många konverterade modeller (och uppladdade filer) ligger kvar i cachen
TIDSGRANS = 1800                                   # sekunder för en konvertering
MAX_UPPLADDNING = 1 << 30                          # 1 GiB

# Färg (r, g, b, a) per IFC-klass för objekt som filen inte satt någon stil på. Allt annat får den neutrala gråa.
KLASSFARG = {
    "IfcWall": (.84, .83, .80, 1), "IfcWallStandardCase": (.84, .83, .80, 1), "IfcCurtainWall": (.6, .78, .9, .5),
    "IfcSlab": (.62, .63, .65, 1), "IfcFooting": (.55, .55, .55, 1), "IfcRoof": (.66, .38, .32, 1),
    "IfcDoor": (.56, .4, .24, 1), "IfcWindow": (.55, .75, .9, .45), "IfcStair": (.7, .7, .72, 1), "IfcRailing": (.6, .6, .65, 1),
    "IfcBeam": (.72, .72, .78, 1), "IfcColumn": (.72, .72, .78, 1), "IfcMember": (.72, .72, .78, 1), "IfcPlate": (.7, .72, .76, 1),
    "IfcCovering": (.78, .76, .72, 1), "IfcFurnishingElement": (.7, .6, .45, 1),
    "IfcPipeSegment": (.92, .6, .14, 1), "IfcPipeFitting": (.92, .6, .14, 1), "IfcDuctSegment": (.55, .72, .8, 1), "IfcDuctFitting": (.55, .72, .8, 1),
    "IfcFlowSegment": (.84, .64, .1, 1), "IfcCableCarrierSegment": (.84, .64, .1, 1), "IfcCableSegment": (.2, .2, .2, 1),
    "IfcFlowTerminal": (.95, .95, .62, 1), "IfcLightFixture": (.95, .95, .62, 1), "IfcFlowController": (.25, .5, .8, 1),
    "IfcElectricDistributionPoint": (.48, .37, .65, 1), "IfcDistributionElement": (.6, .6, .7, 1), "IfcBuildingElementProxy": (.72, .52, .3, 1),
    "IfcSpace": (.5, .7, .9, .15), "IfcSite": (.55, .7, .5, 1),
}
STANDARDFARG = (.75, .75, .77, 1)


# ------------------------------------------------------------------------------------------------ konvertering (egen process)
def _tal(v):
    """Ett egenskapsvärde som JSON: tal, text och sant/falskt behålls, allt annat blir text. Långa texter kapas."""
    if isinstance(v, float) and not math.isfinite(v):
        return None            # NaN och oändligt är inte giltig JSON
    if isinstance(v, (bool, int, float)) or v is None:
        return v
    s = str(v)
    return s if len(s) <= 300 else s[:300] + "…"


def _vaning(el_util, p, djup=0):
    """Namnet på våningen (eller byggnaden/tomten) objektet ligger i, även när det hör till en vägg, en sammansättning eller fyller en öppning.
    Ligger objektet i ett rum (Revit gör så med möbler och sanitet) är det rummets våning som gäller, inte rummets nummer."""
    x = p
    for _ in range(8):
        try:
            c = el_util.get_container(x)
        except Exception:      # noqa: BLE001
            c = None
        if c is not None:
            if c.is_a("IfcSpace") and djup < 3:
                v = _vaning(el_util, c, djup + 1)
                if v:
                    return v
            return c.Name or c.is_a()
        nasta = None
        try:
            nasta = el_util.get_aggregate(x) or el_util.get_parent(x)
        except Exception:      # noqa: BLE001
            pass
        if nasta is None:
            try:
                fv = getattr(x, "FillsVoids", None) or []
                if fv:
                    op = fv[0].RelatingOpeningElement
                    vv = getattr(op, "VoidsElements", None) or []
                    nasta = vv[0].RelatingBuildingElement if vv else None
            except Exception:  # noqa: BLE001
                nasta = None
        if nasta is None:
            return ""
        if nasta.is_a("IfcBuildingStorey") or nasta.is_a("IfcBuilding") or nasta.is_a("IfcSite"):
            return nasta.Name or nasta.is_a()      # ett rum (IfcSpace) aggregeras till våningen i stället för att ligga i den
        x = nasta
    return ""


def konvertera(ifc_fil, ut_bas):
    """Läser IFC-filen och skriver <ut_bas>.bin och <ut_bas>.egen.json. Körs i en egen process (se modulens docstring)."""
    import numpy as np
    import ifcopenshell
    import ifcopenshell.geom as geom
    import ifcopenshell.util.element as el_util
    import ifcopenshell.util.unit as enhet

    t0 = time.time()
    f = ifcopenshell.open(str(ifc_fil))
    s = geom.settings()
    s.set("use-world-coords", True)
    oppningar = list(f.by_type("IfcOpeningElement"))
    it = geom.iterator(s, f, max(1, os.cpu_count() or 1), exclude=oppningar) if oppningar else geom.iterator(s, f, max(1, os.cpu_count() or 1))

    rader = []          # (id, guid, klass, namn, hornen (n,3) float64, trianglar (m,3), materialindex per triangel, material)
    if it.initialize():
        while True:
            sh = it.get()
            gm = sh.geometry
            v = np.array(gm.verts, dtype=np.float64).reshape(-1, 3)
            tri = np.array(gm.faces, dtype=np.int64).reshape(-1, 3)
            if len(v) and len(tri) and np.isfinite(v).all():
                mids = np.array(gm.material_ids, dtype=np.int64)
                mat = []
                for m in gm.materials:
                    try:
                        r_, g_, b_ = (float(x) for x in m.diffuse.components)      # inte .r/.g/.b: de ger ett objekt, inte ett tal
                        if not all(math.isfinite(x) for x in (r_, g_, b_)):
                            raise ValueError("färg saknas")
                        ta = float(m.transparency)                                  # NaN när stilen inte anger någon genomskinlighet
                        mat.append((r_, g_, b_, 1.0 - ta if math.isfinite(ta) else 1.0, m.name))
                    except Exception:      # noqa: BLE001
                        mat.append((None, None, None, 1.0, getattr(m, "name", "")))
                rader.append((sh.id, sh.guid, sh.type, sh.name or "", v, tri, mids, mat))
            if not it.next():
                break
    if not rader:
        raise ValueError("Filen har ingen geometri att visa (inga objekt med form).")

    # origo: mitt i x och y, lägsta z. Hörnen förskjuts så att float32 räcker även med SWEREF-koordinater.
    alla = np.vstack([r[4] for r in rader])
    mn, mx = alla.min(0), alla.max(0)
    origo = np.array([(mn[0] + mx[0]) / 2, (mn[1] + mx[1]) / 2, mn[2]])
    del alla

    mattab, matidx = [], {}

    def material(klass, rgb_a):
        if rgb_a[0] is None or rgb_a[4] in ("DefaultMaterial", klass):      # motorns egen standardstil (heter DefaultMaterial eller klassens namn) ersätts av klassfärgen
            r_, g_, b_, a_ = KLASSFARG.get(klass, STANDARDFARG)
        else:
            r_, g_, b_, a_ = rgb_a[0], rgb_a[1], rgb_a[2], rgb_a[3]
        nyckel = (round(r_, 3), round(g_, 3), round(b_, 3), round(a_, 3))
        if nyckel not in matidx:
            matidx[nyckel] = len(mattab)
            mattab.append(list(nyckel))
        return matidx[nyckel]

    skala = enhet.calculate_unit_scale(f)
    vaningar = {}
    for st in f.by_type("IfcBuildingStorey"):
        try:
            vaningar[st.Name or "?"] = round(float(st.Elevation or 0.0) * skala, 3)
        except Exception:      # noqa: BLE001
            vaningar[st.Name or "?"] = None

    hornen, index, poster, egen = [], [], [], {}
    nv = ni = 0
    klasser = {}
    for (eid, guid, klass, namn, v, tri, mids, mat) in rader:
        p = f.by_id(eid)
        # three.js-axlar: x, z, -y, förskjutna med origo
        w = np.empty_like(v)
        w[:, 0] = v[:, 0] - origo[0]
        w[:, 1] = v[:, 2] - origo[2]
        w[:, 2] = -(v[:, 1] - origo[1])
        # triangel -> globalt materialindex, sedan sorterat så att samma material ligger i en följd
        if len(mat) == 0:
            gm_idx = np.full(len(tri), material(klass, (None, None, None, 1.0, "")), dtype=np.int64)
        else:
            lok = np.array([material(klass, m) for m in mat], dtype=np.int64)
            ok = np.clip(mids, 0, len(lok) - 1) if len(mids) == len(tri) else np.zeros(len(tri), dtype=np.int64)
            gm_idx = lok[ok]
        ordn = np.argsort(gm_idx, kind="stable")
        tri, gm_idx = tri[ordn], gm_idx[ordn]
        grupper, start = [], 0
        for k in range(1, len(gm_idx) + 1):
            if k == len(gm_idx) or gm_idx[k] != gm_idx[start]:
                grupper.append([int(start) * 3, int(k - start) * 3, int(gm_idx[start])])
                start = k
        vaning = _vaning(el_util, p)
        tag = getattr(p, "Tag", None)
        typ = getattr(p, "ObjectType", None)
        try:
            tobj = el_util.get_type(p)
        except Exception:      # noqa: BLE001
            tobj = None
        # IFC2x3 har inga egna klasser för kabelstege, armatur eller uttag: elementet är IfcFlowSegment eller IfcFlowTerminal och det som
        # skiljer dem åt står på typobjektet (namn, klass, PredefinedType). Därför läses typobjektet och visas och söks vid sidan av klassen.
        if not typ and tobj is not None:
            typ = getattr(tobj, "Name", None)
        fordef = ""
        for kalla in (tobj, p):
            v = getattr(kalla, "PredefinedType", None) if kalla is not None else None
            if v and v not in ("NOTDEFINED", "USERDEFINED"):
                fordef = str(v)
                break
        poster.append({"id": eid, "guid": guid, "klass": klass, "namn": namn, "tag": tag or "", "typ": typ or "", "vaning": vaning,
                       "typklass": tobj.is_a() if tobj is not None else "", "fordef": fordef,
                       "lang": str(getattr(p, "LongName", None) or ""), "besk": str(getattr(p, "Description", None) or "")[:200],
                       "v0": nv, "vn": int(len(w)), "i0": ni, "in": int(tri.size), "grupper": grupper,
                       "bb": [round(float(x), 4) for x in (*w.min(0), *w.max(0))]})
        klasser[klass] = klasser.get(klass, 0) + 1
        hornen.append(w.astype(np.float32))
        index.append(tri.astype(np.uint32).reshape(-1))
        nv += len(w)
        ni += tri.size
        try:
            ps = el_util.get_psets(p)
            ps = {n: {k: _tal(x) for k, x in e.items() if k != "id"} for n, e in ps.items()}
            if ps:
                egen[str(eid)] = ps
        except Exception:      # noqa: BLE001
            pass

    try:
        app = (f.by_type("IfcApplication") or [None])[0]
        program = " ".join(x for x in (app.ApplicationFullName, app.Version) if x) if app else ""
    except Exception:      # noqa: BLE001
        program = ""
    huvud = {"format": KONV_VERSION, "fil": Path(ifc_fil).name, "schema": f.schema, "program": program,
             "origo": [round(float(x), 4) for x in origo],
             "bbox_ifc": [round(float(x), 4) for x in (*mn, *mx)],
             "nv": nv, "ni": ni, "material": mattab, "vaningar": vaningar, "klasser": klasser, "element": poster,
             "antal_produkter": len(f.by_type("IfcProduct")), "konverterad_s": round(time.time() - t0, 2)}
    hb = json.dumps(huvud, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")      # NaN skulle ge en fil webbläsaren inte kan läsa
    pad = (-(4 + len(hb))) % 4
    bas = Path(ut_bas)
    bas.parent.mkdir(parents=True, exist_ok=True)
    tmp = bas.with_suffix(".bin.tmp")
    with open(tmp, "wb") as ut:
        ut.write(struct.pack("<I", len(hb)))
        ut.write(hb)
        ut.write(b" " * pad)
        ut.write(np.concatenate(hornen).tobytes())
        ut.write(np.concatenate(index).tobytes())
    (bas.with_suffix(".egen.json")).write_text(json.dumps(egen, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    os.replace(tmp, bas.with_suffix(".bin"))       # .bin kommer sist: finns den är allt klart


# ------------------------------------------------------------------------------------------------ serverdelen (i OpenElplan)
_LAS = {}
_LAS_LAS = threading.Lock()


def _las(nyckel):
    with _LAS_LAS:
        return _LAS.setdefault(nyckel, threading.Lock())


def _ar_ifc(sokvag):
    try:
        with open(sokvag, "rb") as f:
            return f.read(32).lstrip().upper().startswith(b"ISO-10303-21")
    except OSError:
        return False


def lista(mappar):
    """IFC-filerna i de angivna mapparna (inte undermappar), nyast ändrad först, plus de uppladdade. Id:t är det sidan skickar tillbaka."""
    ut = []
    for mapp in mappar:
        try:
            for p in Path(mapp).iterdir():
                if p.is_file() and p.suffix.lower() == ".ifc":
                    st = p.stat()
                    ut.append({"id": "m:" + p.name, "namn": p.name, "mapp": Path(mapp).name, "storlek": st.st_size,
                               "andrad": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)), "_t": st.st_mtime})
        except OSError:
            continue
    upp = CACHE / "upp"
    if upp.is_dir():
        for p in upp.glob("*.ifc"):
            namnfil = p.with_suffix(".namn")
            namn = namnfil.read_text(encoding="utf-8") if namnfil.exists() else p.name
            st = p.stat()
            ut.append({"id": "u:" + p.stem, "namn": namn, "mapp": "uppladdad", "storlek": st.st_size,
                       "andrad": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)), "_t": st.st_mtime})
    ut.sort(key=lambda r: -r["_t"])
    for r in ut:
        del r["_t"]
    return ut


def los(fil_id, mappar):
    """Id från sidan -> sökväg. Bara filer i de angivna mapparna och uppladdade filer går att nå, aldrig en sökväg som skickas in."""
    if not isinstance(fil_id, str) or ":" not in fil_id:
        raise ValueError("Okänt filid")
    art, _, varde = fil_id.partition(":")
    if art == "m":
        if not varde or varde != Path(varde).name or not varde.lower().endswith(".ifc"):
            raise ValueError("Okänt filnamn")
        for mapp in mappar:
            p = Path(mapp) / varde
            if p.is_file():
                return p
        raise ValueError("Filen finns inte i modellmapparna: " + varde)
    if art == "u":
        if not varde or any(c not in "0123456789abcdef" for c in varde):
            raise ValueError("Okänt filid")
        p = CACHE / "upp" / (varde + ".ifc")
        if p.is_file():
            return p
        raise ValueError("Den uppladdade filen finns inte kvar (cachen rensas): öppna den igen")
    raise ValueError("Okänt filid")


def spara_uppladdning(namn, innehall):
    """Lägger en IFC-fil som valts i webbläsaren i cachen. Id:t är innehållets hash: samma fil två gånger blir en post."""
    if not innehall or len(innehall) > MAX_UPPLADDNING:
        raise ValueError("Filen är tom eller större än 1 GB")
    if not innehall[:32].lstrip().upper().startswith(b"ISO-10303-21"):
        raise ValueError("Det här är ingen IFC-fil (STEP-format, börjar med ISO-10303-21). IFCZIP och andra format stöds inte.")
    hs = hashlib.sha1(innehall).hexdigest()[:16]
    upp = CACHE / "upp"
    upp.mkdir(parents=True, exist_ok=True)
    (upp / (hs + ".ifc")).write_bytes(innehall)
    (upp / (hs + ".namn")).write_text(Path(namn).name or "uppladdad.ifc", encoding="utf-8")
    _rensa()
    return {"id": "u:" + hs, "namn": Path(namn).name}


def _nyckel(sokvag):
    st = Path(sokvag).stat()
    h = hashlib.sha1(f"{os.path.abspath(sokvag)}|{st.st_size}|{st.st_mtime_ns}|{KONV_VERSION}".encode("utf-8")).hexdigest()[:20]
    return h


def forbered(sokvag):
    """Sökvägen till den färdiga .bin-filen, och konverterar först om den saknas. Konverteringen går i en egen process."""
    sokvag = Path(sokvag)
    if not _ar_ifc(sokvag):
        raise ValueError("Filen är ingen IFC-fil (STEP-format)")
    nyckel = _nyckel(sokvag)
    bas = CACHE / ("k_" + nyckel)
    bin_ = bas.with_suffix(".bin")
    with _las(nyckel):
        if bin_.is_file():
            os.utime(bin_, None)
            return bin_
        CACHE.mkdir(parents=True, exist_ok=True)
        r = subprocess.run([sys.executable, "-X", "utf8", str(HER / "ifc_vy.py"), "--konvertera", str(sokvag), str(bas)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIDSGRANS)
        if r.returncode != 0 or not bin_.is_file():
            rest = (r.stderr or r.stdout or "").strip().splitlines()
            raise ValueError("IFC-filen gick inte att konvertera: " + (rest[-1] if rest else "okänt fel (kod %s)" % r.returncode))
    _rensa()
    return bin_


def egenskaper(sokvag, objekt_id):
    """Egenskaperna för ett objekt (express-id) ur den konverterade filens sidofil. Tom dict om objektet saknar egenskaper."""
    bin_ = forbered(sokvag)
    fil = bin_.with_suffix(".egen.json")
    if not fil.is_file():
        return {}
    nyckel = str(fil)
    with _LAS_LAS:
        if _EGEN.get("nyckel") != nyckel:
            _EGEN["nyckel"], _EGEN["data"] = nyckel, json.loads(fil.read_text(encoding="utf-8"))
        return _EGEN["data"].get(str(int(objekt_id)), {})


_EGEN = {"nyckel": None, "data": None}


def _rensa():
    """Behåller de BEHALL senast använda konverteringarna och uppladdade filerna, resten tas bort."""
    try:
        bins = sorted(CACHE.glob("k_*.bin"), key=lambda p: -p.stat().st_mtime)
        for p in bins[BEHALL:]:
            for s in (".bin", ".egen.json"):
                p.with_suffix(s).unlink(missing_ok=True)
        upp = sorted((CACHE / "upp").glob("*.ifc"), key=lambda p: -p.stat().st_mtime) if (CACHE / "upp").is_dir() else []
        for p in upp[BEHALL:]:
            p.unlink(missing_ok=True)
            p.with_suffix(".namn").unlink(missing_ok=True)
    except OSError:
        pass


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--konvertera":
        try:
            konvertera(sys.argv[2], sys.argv[3])
            code = 0
        except Exception as e:      # noqa: BLE001
            print("%s: %s" % (type(e).__name__, e), file=sys.stderr)
            code = 1
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(code)                  # ifcopenshell kraschar när iteratorn städas: lämna processen utan städning
    print(__doc__)
    sys.exit(2)
