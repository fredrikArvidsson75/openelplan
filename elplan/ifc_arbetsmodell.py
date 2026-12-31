# -*- coding: utf-8 -*-
"""Arbetsmodell i 3D ur planen: väggarna ur underlaget, föremål som projektet anger och elplanens objekt på sina höjder, som en IFC-fil
som visaren /modell öppnar. För att se var uttag och apparater hamnar i höjd medan de flyttas i planen. Ingen leveranshandling.

Slås på per uppdrag i elplan_projekt.json:
    "arbetsmodell": {"takhojd": 3500, "vaning": "Plan 2", "foremal": [{"namn": "Skärm", "x": 0, "y": 0, "b": 340, "d": 80, "z0": 1100, "z1": 1700}],
                     "utelamna": [[x0, y0, x1, y1]]}
Servern bygger om filen när den är äldre än placeringen, underlaget, uppdragsfilen eller det här skriptet, varje gång visaren
hämtar sin fillista.  Placeringen läses bara.

Förenklingar: alla väggar går från golv till takhöjden; apparaternas mått är schabloner; ett väggobjekt flyttas in mot väggen
som symbolens rotation pekar på (högst SNAPP_MM). Objekt utan höjd i planen tas inte med.

Körning för hand:   python ifc_arbetsmodell.py <elplan_projekt.json>"""
import firma
import kodkopplingar
import json
import math
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

SLUT = " arbetsmodell el.ifc"
SNAPP_MM = 600
VAGG_MAX_MM = 600
STANDARD_TAKHOJD = 3500
VAGG_RIKTNING = ((0, -1), (1, 0), (0, 1), (-1, 0))          # samma som _RIKT_VAGG i elplan.py: mot väggen vid rot 0, 90, 180, 270

FARG = {"vagg": (.80, .80, .78, .55), "golv": (.60, .61, .63, 0.0), "foremal": (.18, .20, .24, 0.0),
        "kraft": (.85, .22, .18, 0.0), "data": (.10, .38, .85, 0.0), "ljus": (.95, .78, .20, 0.0), "ovrigt": (.20, .60, .35, 0.0)}

# typ: (bredd, djup, höjd, färg, montage). montage: "vagg" = höjden är mitten, "tak" = höjden är översidan, "golv" = från golvet upp till höjden
MATT = {
    "uttag_dubbel": (160, 40, 80, "kraft", "vagg"), "uttag_horn": (155, 60, 84, "kraft", "vagg"), "uttag3": (130, 90, 130, "kraft", "vagg"),
    "datauttag": (80, 40, 80, "data", "vagg"), "datauttag_tak": (100, 100, 40, "data", "tak"), "wifi": (200, 200, 50, "data", "tak"),
    "brytare": (80, 30, 80, "ovrigt", "vagg"), "vaxelbrytare": (80, 30, 80, "ovrigt", "vagg"), "trappbrytare": (80, 30, 80, "ovrigt", "vagg"), "dimmer": (80, 30, 80, "ovrigt", "vagg"),
    "central": (600, 220, 2000, "ovrigt", "golv"),
    "armpanel": (600, 600, 50, "ljus", "tak"), "armpanel_ip65": (600, 600, 50, "ljus", "tak"), "armpanel_ip65_dali": (600, 600, 50, "ljus", "tak"), "armpanel_pir": (600, 600, 50, "ljus", "tak"),
    "armatur": (300, 300, 80, "ljus", "tak"), "armatur_bank": (1180, 75, 46, "ljus", "vagg"), "armatur_kok": (300, 300, 80, "ljus", "tak"), "armatur_hall": (300, 300, 80, "ljus", "tak"), "armatur_wcd": (300, 300, 80, "ljus", "tak"), "armatur_pir": (300, 300, 80, "ljus", "tak"), "armlin": (1175, 100, 80, "ljus", "tak"),
    "armatur_spegel": (600, 60, 60, "ljus", "vagg"), "armatur_spegel_enkel": (600, 60, 60, "ljus", "vagg"), "lamputtag_vagg": (100, 60, 60, "ljus", "vagg"), "rorutlopp_vagg": (100, 60, 60, "ljus", "vagg"), "nodbel": (200, 200, 50, "ovrigt", "tak"),
}
STANDARD_MATT = (100, 60, 100, "ovrigt", "vagg")


def vaggytor(bak, utelamna=()):
    """Underlagets fyllda ytor som är väggar.  En vägg har kantlinjer ritade längs minst en fjärdedel av sin omkrets, en skyltruta har inga."""
    vag, lod = [], []
    for fig in bak.get("figurer", []):
        if fig.get("k") == "vagg":
            continue
        p = fig["p"] + (fig["p"][:1] if fig.get("c") else [])
        for (ax, ay), (bx, by) in zip(p, p[1:]):
            if abs(ay - by) < 1.5 and abs(ax - bx) > 1:
                vag.append((ay, min(ax, bx), max(ax, bx)))
            if abs(ax - bx) < 1.5 and abs(ay - by) > 1:
                lod.append((ax, min(ay, by), max(ay, by)))

    def tackt(linjer, lage, a, b):
        slut, summa = a, 0.0
        for s, t in sorted((max(x0, a), min(x1, b)) for v, x0, x1 in linjer if abs(v - lage) < 3):
            if t > max(s, slut):
                summa += t - max(s, slut)
                slut = t
        return summa

    ut = []
    for fig in bak.get("figurer", []):
        if fig.get("k") != "vagg" or not fig.get("f") or len(fig["p"]) < 3:
            continue
        p = [(float(a), float(b)) for a, b in fig["p"]]
        kanter = list(zip(p, p[1:] + p[:1]))
        omkrets = sum(math.dist(a, b) for a, b in kanter)
        area = abs(sum(ax * by - bx * ay for (ax, ay), (bx, by) in kanter)) / 2.0
        if not omkrets or 2.0 * area / omkrets > VAGG_MAX_MM:
            continue
        ritad = sum(tackt(vag, ay, min(ax, bx), max(ax, bx)) if abs(ay - by) < 1.5 else tackt(lod, ax, min(ay, by), max(ay, by))
                    for (ax, ay), (bx, by) in kanter)
        if ritad < 0.25 * omkrets:
            continue
        mx, my = sum(a for a, _ in p) / len(p), sum(b for _, b in p) / len(p)
        if any(x0 <= mx <= x1 and y0 <= my <= y1 for x0, y0, x1, y1 in utelamna):
            continue
        ut.append(p)
    return ut


def vaggtraff(x, y, riktning, vaggar):
    """Avståndet från (x, y) längs riktningen till närmaste vägglinje, eller None inom SNAPP_MM. Riktningen är en av de fyra axlarna."""
    rx, ry = riktning
    bast = None
    for p in vaggar:
        for (ax, ay), (bx, by) in zip(p, p[1:] + p[:1]):
            if rx == 0:                                   # strålen är lodrät i planen: korsa kanter som spänner över x
                if min(ax, bx) - 1 > x or max(ax, bx) + 1 < x or abs(bx - ax) < 1e-6:
                    continue
                s = (ay + (by - ay) * (x - ax) / (bx - ax) - y) * ry
            else:
                if min(ay, by) - 1 > y or max(ay, by) + 1 < y or abs(by - ay) < 1e-6:
                    continue
                s = (ax + (bx - ax) * (y - ay) / (by - ay) - x) * rx
            if -50 <= s <= SNAPP_MM and (bast is None or s < bast):
                bast = s
    return bast


HOJD_FN = None          # main() sätter elplan.hojd_av: egen höjd, kompis, rumstyp, typens standard; samma höjd som på ritningen


def hojd(pl, o):
    if HOJD_FN:
        h = HOJD_FN(pl, o)
        return None if h is None else float(h)
    h = o.get("h")
    if h is None or h == "":
        h = ((pl.get("meta") or {}).get("hojder") or {}).get(o.get("typ"))
    try:
        return float(h)
    except (TypeError, ValueError):
        return None


def centralmatt(pl, o):
    """Måtten för den central objektet är (eget artikel- eller E-nummer, annars vald centralserie) ur central_matt.json, eller
    None. Filen är privat och byggs av katalog_las/central_matt.py."""
    if o.get("typ") not in ("central", "mediacentral"):
        return None
    fil = Path(__file__).with_name("central_matt.json")
    if not fil.exists():
        return None
    p = kodkopplingar.produkt(pl, o, str(o.get("id") or "").split("-")[0])
    for falt, nyckel in (("e_nr", "e_nr"), ("artikelnr", "ref")):
        sokt = str(p.get(falt) or "").replace(" ", "")
        if sokt:
            for c in json.loads(fil.read_text(encoding="utf-8"))["centraler"]:
                if str(c.get(nyckel) or "").replace(" ", "") == sokt:
                    return c
    return None


SKAP_SNAPP_MM = 250      # skåpet flyttas bara till en vägg så nära: en vägg längre bort är oftast en annan vägg


def skapsvagg(o, vaggar):
    """Avståndet från centralsymbolen till väggen i symbolens riktning, eller None."""
    s = vaggtraff(float(o["x"]), float(o["y"]), VAGG_RIKTNING[round(float(o.get("rot") or 0) / 90.0) % 4], vaggar)
    return None if s is None or s > SKAP_SNAPP_MM else s


def i_centralskapet(pl, o):
    """En mediacentral utan egen produkt som står på en central med känt skåp: den ryms i det skåpet och får ingen egen kropp."""
    if o.get("typ") != "mediacentral" or centralmatt(pl, o) or o.get("x") is None:
        return False
    return any(c.get("typ") == "central" and c.get("x") is not None and math.hypot(c["x"] - o["x"], c["y"] - o["y"]) < 100
               and centralmatt(pl, c) for c in pl.get("objekt", []))


def objektlage(pl, o, vaggar, takhojd):
    """(x, y, z_under, vridning grader, bredd, djup, höjd, färg) för ett punktobjekt, eller None om det saknar läge eller höjd."""
    h = hojd(pl, o)
    if h is None or o.get("x") is None or o.get("y") is None or o.get("dold") or o.get("typ") == "text":
        return None
    b, d, hh, farg, montage = MATT.get(o.get("typ"), STANDARD_MATT)
    rot = float(o.get("rot") or 0)
    x, y = float(o["x"]), float(o["y"])
    c = centralmatt(pl, o)
    if c:      # tillverkarens mått: höjden i ritningen är skåpets överkant, det infällda djupet ligger i väggen
        riktning = VAGG_RIKTNING[round(rot / 90.0) % 4]
        s = skapsvagg(o, vaggar)
        if s is not None:
            flytt = s + (c["i_vagg"] or 0) - c["djup"] / 2.0
            x, y = x + riktning[0] * flytt, y + riktning[1] * flytt
        return x, y, max(0.0, h - c["h"]), 0.0 if riktning[0] == 0 else 90.0, c["b"], c["djup"], c["h"], farg
    if montage == "tak" and h < takhojd - 900:            # ett takuttag som fått en vägghöjd (t.ex. 2 500) sitter på väggen
        b, d, hh, montage = 80, 40, 80, "vagg"
    elif o.get("typ") == "datauttag" and h >= takhojd - 900:      # ett datauttag på takhöjd (symbolen har ingen ring sedan 2026-12-09) sitter i taket
        b, d, hh, farg, montage = MATT["datauttag_tak"]
    if montage == "golv":
        return x, y, 0.0, rot, b, d, h, farg
    if montage == "tak":
        return x, y, h - hh, rot, b, d, hh, farg
    riktning = VAGG_RIKTNING[round(rot / 90.0) % 4]
    s = vaggtraff(x, y, riktning, vaggar)
    if s is not None:
        x += riktning[0] * (s - d / 2.0)
        y += riktning[1] * (s - d / 2.0)
    return x, y, h - hh / 2.0, 0.0 if riktning[0] == 0 else 90.0, b, d, hh, farg


IFC2X3 = {
    "IfcOutlet": ("IfcFlowTerminal", "IfcOutletType"), "IfcLightFixture": ("IfcFlowTerminal", "IfcLightFixtureType"),
    "IfcSwitchingDevice": ("IfcFlowController", "IfcSwitchingDeviceType"), "IfcFlowMeter": ("IfcFlowController", "IfcFlowMeterType"),
    "IfcJunctionBox": ("IfcFlowFitting", "IfcJunctionBoxType"), "IfcSensor": ("IfcDistributionControlElement", "IfcSensorType"),
    "IfcAlarm": ("IfcDistributionControlElement", "IfcAlarmType"), "IfcActuator": ("IfcDistributionControlElement", "IfcActuatorType"),
    "IfcUnitaryControlElement": ("IfcDistributionControlElement", "IfcControllerType"), "IfcSpaceHeater": ("IfcEnergyConversionDevice", "IfcSpaceHeaterType"),
    "IfcTransformer": ("IfcEnergyConversionDevice", "IfcTransformerType"), "IfcElectricFlowStorageDevice": ("IfcFlowStorageDevice", "IfcElectricFlowStorageDeviceType"),
    "IfcElectricDistributionBoard": ("IfcElectricDistributionPoint", None), "IfcCableFitting": ("IfcBuildingElementProxy", None),
    "IfcCommunicationsAppliance": ("IfcFlowTerminal", "IfcElectricApplianceType"), "IfcAudioVisualAppliance": ("IfcFlowTerminal", "IfcElectricApplianceType"),
    "IfcBuildingElementProxy": ("IfcBuildingElementProxy", None),
}
# Bärare som ritas som linje i planen: typ -> (förinställd typ, namn, antagen bredd, antagen profilhöjd) i mm
BARARE = {"kabelstege": ("CABLELADDERSEGMENT", "Kabelstege", 600, 100), "armranna": ("CABLETRUNKINGSEGMENT", "Armaturskena", 70, 50)}


def bsab_koder():
    """Teknikområdets BSAB-kod ur ifc_bsab.json, om filen finns (den följer inte med i den öppna versionen), annars {}."""
    fil = Path(__file__).with_name("ifc_bsab.json")
    return json.loads(fil.read_text(encoding="utf-8-sig")) if fil.exists() else {}


SAKNAS_I_2X3 = {"DATAOUTLET": "COMMUNICATIONSOUTLET"}         # närmaste värde; övriga som saknas blir USERDEFINED med namnet kvar


def ifc_klass(kod):
    """"""
    klass, _, pre = str(kod or "IfcBuildingElementProxy.NOTDEFINED").partition(".")
    return (*IFC2X3.get(klass, ("IfcBuildingElementProxy", None)), klass, pre or "NOTDEFINED")


PROJEKT_ID = ""
ELPLAN = None          # programmodulen, satt i main
UTANPA_FN = None      # elplan.monteras_utanpa, satt i main: väljer ATL-raden för montaget


def bygg(pl, bak, cfg, namn_pa_typ, ut, bip_pa_typ=None, ifc_pa_typ=None, kalla_fn=None, vaggar_med=True, omrade_pa_typ=None, bort=None):
    """Skriver modellen till ut: typobjekt per symbol, rum, grupper som kretsar och elobjekten. vaggar_med=False ger en ren elfil
    (väggarna används ändå för att sätta apparaterna mot väggen). Returnerar (antal elobjekt, antal utan höjd eller läge)."""
    import ifcopenshell
    import ifcopenshell.guid as guid

    inst = cfg.get("arbetsmodell") or {}
    takhojd = float(inst.get("takhojd") or STANDARD_TAKHOJD)
    f = ifcopenshell.file(schema="IFC2X3")
    E = f.create_entity
    org = E("IfcOrganization", Name=firma.KORT)
    po = E("IfcPersonAndOrganization", ThePerson=E("IfcPerson", FamilyName=firma.KORT), TheOrganization=org)
    app = E("IfcApplication", ApplicationDeveloper=org, Version="1", ApplicationFullName="OpenElplan", ApplicationIdentifier="elplan")
    oh = E("IfcOwnerHistory", OwningUser=po, OwningApplication=app, ChangeAction="ADDED", CreationDate=int(time.time()))

    # GlobalId ska vara detsamma vid varje export, så att mottagaren känner igen objektet: det räknas ur uppdraget och en nyckel
    # (objektets id, väggens kontur, annars klass och namn), aldrig slumpas
    ritning = str(cfg.get("_id") or "")
    ritning = "/" + ritning.split("/", 1)[1] if "/" in ritning else ""      # huvudritningens identiteter ändras inte
    rum = uuid.uuid5(uuid.NAMESPACE_URL, "elplan/ifc/" + str(cfg.get("projektnr") or cfg.get("namn") or "") + ritning)
    sedda = {}

    def rot_(klass, nyckel=None, **kw):
        nyckel = nyckel or f"{klass}:{kw.get('Name') or ''}"
        sedda[nyckel] = n = sedda.get(nyckel, 0) + 1
        return E(klass, GlobalId=guid.compress(uuid.uuid5(rum, f"{nyckel}#{n}").hex), OwnerHistory=oh, **kw)

    def pkt(*c):
        return E("IfcCartesianPoint", Coordinates=[float(v) for v in c])

    def rikt(*c):
        return E("IfcDirection", DirectionRatios=[float(v) for v in c])

    def axel(x=0, y=0, z=0, grader=0):
        a = math.radians(grader)
        return E("IfcAxis2Placement3D", Location=pkt(x, y, z), Axis=rikt(0, 0, 1), RefDirection=rikt(math.cos(a), math.sin(a), 0))

    enheter = E("IfcUnitAssignment", Units=[E("IfcSIUnit", UnitType="LENGTHUNIT", Prefix="MILLI", Name="METRE"),
                                            E("IfcSIUnit", UnitType="PLANEANGLEUNIT", Name="RADIAN")])
    ctx = E("IfcGeometricRepresentationContext", ContextType="Model", CoordinateSpaceDimension=3, Precision=1e-5, WorldCoordinateSystem=axel())
    namn = str(cfg.get("namn") or "Uppdrag")
    projekt = rot_("IfcProject", Name=namn, LongName="Elmodell ur planen, schematiska mått, ingen leveranshandling", RepresentationContexts=[ctx], UnitsInContext=enheter)

    ifc_cfg = cfg.get("ifc") or {}
    bsab = {**bsab_koder(), **(ifc_cfg.get("bsab") or {})}
    plankod = str(ifc_cfg.get("plan") or inst.get("vaning") or "Entréplan")    # samma namn på våningen och i BIP:s StoreyName
    bort = bort if bort is not None else {}                                    # skäl -> id för det som inte kommer med

    def niva(klass, n, over, **kw):
        lp = E("IfcLocalPlacement", PlacementRelTo=over, RelativePlacement=axel())
        return rot_(klass, Name=n, ObjectPlacement=lp, CompositionType="ELEMENT", **kw), lp

    tomt, tomt_lp = niva("IfcSite", namn, None)
    hus, hus_lp = niva("IfcBuilding", namn, tomt_lp)
    plan, plan_lp = niva("IfcBuildingStorey", plankod, hus_lp, Elevation=0.0)
    for hel, delar in ((projekt, tomt), (tomt, hus), (hus, plan)):
        rot_("IfcRelAggregates", RelatingObject=hel, RelatedObjects=[delar])

    stilar = {}

    def stil(nyckel):
        if nyckel not in stilar:
            r, g, b, t = FARG[nyckel]
            rendering = E("IfcSurfaceStyleRendering", SurfaceColour=E("IfcColourRgb", Red=r, Green=g, Blue=b), Transparency=t,
                          ReflectanceMethod="NOTDEFINED")
            stilar[nyckel] = E("IfcPresentationStyleAssignment",
                               Styles=[E("IfcSurfaceStyle", Name="firma_" + nyckel, Side="BOTH", Styles=[rendering])])
        return stilar[nyckel]

    def form(profil, hojd_mm, nyckel):
        kropp = E("IfcExtrudedAreaSolid", SweptArea=profil, Position=axel(), ExtrudedDirection=rikt(0, 0, 1), Depth=float(hojd_mm))
        E("IfcStyledItem", Item=kropp, Styles=[stil(nyckel)])
        return E("IfcProductDefinitionShape", Representations=[E("IfcShapeRepresentation", ContextOfItems=ctx, RepresentationIdentifier="Body",
                                                                RepresentationType="SweptSolid", Items=[kropp])])

    def rektangel(b, d):
        return E("IfcRectangleProfileDef", ProfileType="AREA", XDim=float(b), YDim=float(d),
                 Position=E("IfcAxis2Placement2D", Location=pkt(0, 0)))

    def element(klass, n, x, y, z, grader, representation, **kw):
        lp = E("IfcLocalPlacement", PlacementRelTo=plan_lp, RelativePlacement=axel(x, y, z, grader))
        return rot_(klass, Name=n, ObjectPlacement=lp, Representation=representation, **kw)

    def varde(v):
        if isinstance(v, (int, float)):
            return E("IfcLengthMeasure", float(v))
        return E("IfcLabel", str(v))

    def egenskaper(el, varden):
        ps = rot_("IfcPropertySet", nyckel="egenskaper:" + el.GlobalId, Name="OpenElplan",
                  HasProperties=[E("IfcPropertySingleValue", Name=k, NominalValue=varde(v)) for k, v in varden.items()])
        rot_("IfcRelDefinesByProperties", nyckel="rel:" + el.GlobalId, RelatedObjects=[el], RelatingPropertyDefinition=ps)

    def enkel(el, namn, varden, nyckel):
        ps = rot_("IfcPropertySet", nyckel=nyckel + "-egenskaper:" + el.GlobalId, Name=namn,
                  HasProperties=[E("IfcPropertySingleValue", Name=n, NominalValue=E("IfcIdentifier" if n == "ArticleNumber" and
                                   namn.startswith("Pset_") else "IfcLabel", str(v))) for n, v in varden.items()])
        rot_("IfcRelDefinesByProperties", nyckel=nyckel + "-rel:" + el.GlobalId, RelatedObjects=[el], RelatingPropertyDefinition=ps)

    def metadata(el, post):
        """Uppsättningarna BIP (beställarnas namn), Pset_ManufacturerTypeInformation (IFC:s standard) och Koder, ur samma post som JSON-filen."""
        if post is None:
            return
        typ = dok["typer"][post["typ_nyckel"]]
        if post["bip_egenskaper"]:
            enkel(el, "BIP", {**post["bip_egenskaper"], "IfcGUID": str(uuid.UUID(hex=ifcopenshell.guid.expand(el.GlobalId)))}, "bip")
        tillv = {n: post[f] for n, f in (("Manufacturer", "tillverkare"), ("ArticleNumber", "artikelnr")) if post[f]}
        if tillv:
            enkel(el, "Pset_ManufacturerTypeInformation", tillv, "tillverkare")
        v_ = kodkopplingar.csv_varden(typ)      # samma värden och avskiljare som i CSV-listorna
        namn_ = ("BIP", "BIPStatus", "BSABwr", "BSABwrKandidater", "ATL", "ATLKandidater", "ATLStatus")
        extra = {n: v for n, v in zip(namn_, v_) if v and n not in ("BIP", "BSABwr")}      # de fastlagda står i BIP
        if "ATL" in extra or "ATLKandidater" in extra:
            extra["ATLUtgava"] = kodkopplingar.KODSYSTEM["ATL"]
        if PROJEKT_ID:
            extra["ElplanProjekt"] = PROJEKT_ID
        if extra:
            enkel(el, "Koder", extra, "kod")
        for kod in typ["bsab"]:
            bsab_klass.setdefault(kod, []).append(el)

    bsab_klass = {}
    delar = []
    vaggar = vaggytor(bak, inst.get("utelamna") or [])
    for i, p in enumerate(vaggar if vaggar_med else [], 1):
        linje = E("IfcPolyline", Points=[pkt(a, b) for a, b in p + p[:1]])
        delar.append(element("IfcWall", f"Vägg {i}", 0, 0, 0, 0,
                             form(E("IfcArbitraryClosedProfileDef", ProfileType="AREA", OuterCurve=linje), takhojd, "vagg"),
                             nyckel="vagg:" + ";".join(f"{a:.0f},{b:.0f}" for a, b in p)))
    if vaggar and vaggar_med:
        xs, ys = [a for p in vaggar for a, _ in p], [b for p in vaggar for _, b in p]
        delar.append(element("IfcSlab", "Golv", (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, -50, 0,
                             form(rektangel(max(xs) - min(xs), max(ys) - min(ys)), 50, "golv")))
    for fm in (inst.get("foremal") or []) if vaggar_med else []:      # inredning hör inte hemma i en ren elfil
        el = element("IfcBuildingElementProxy", str(fm["namn"]), fm["x"], fm["y"], fm["z0"], fm.get("rot", 0),
                     form(rektangel(fm["b"], fm["d"]), fm["z1"] - fm["z0"], "foremal"))
        egenskaper(el, {"Underkant mm": fm["z0"], "Överkant mm": fm["z1"], "Anmärkning": fm.get("anm", "")})
        delar.append(el)

    rum_ytor = {}
    for r in (pl.get("meta") or {}).get("rum") or []:
        if r.get("kontur"):
            rum_ytor.setdefault(str(r.get("namn") or "Rum"), []).append(r)
    rum_ifc = []
    for rnamn, poster in rum_ytor.items():          # flera rektanglar med samma namn är ett vinklat rum
        kroppar = []
        for r in poster:
            x0, y0, x1, y1 = r["kontur"]
            profil = rektangel(abs(x1 - x0), abs(y1 - y0))
            kroppar.append(E("IfcExtrudedAreaSolid", SweptArea=profil, Position=axel((x0 + x1) / 2, (y0 + y1) / 2, 0),
                             ExtrudedDirection=rikt(0, 0, 1), Depth=float(r.get("takhojd") or takhojd)))
        rep = E("IfcProductDefinitionShape", Representations=[E("IfcShapeRepresentation", ContextOfItems=ctx, RepresentationIdentifier="Body",
                                                                RepresentationType="SweptSolid", Items=kroppar)])
        kod = str(poster[0].get("klasskod") or "")
        rum_ifc.append(rot_("IfcSpace", nyckel="rum:" + rnamn, Name=rnamn, LongName=rnamn, Description=kod or None, Representation=rep,
                            ObjectPlacement=E("IfcLocalPlacement", PlacementRelTo=plan_lp, RelativePlacement=axel()),
                            CompositionType="ELEMENT", InteriorOrExteriorSpace="NOTDEFINED"))
    if rum_ifc:
        rot_("IfcRelAggregates", nyckel="rum", RelatingObject=plan, RelatedObjects=rum_ifc)

    dok, per_plats = kodkopplingar.poster(ELPLAN or __import__("elplan"), pl, PROJEKT_ID, str(ifc_cfg.get("plan") or inst.get("vaning") or ""), bsab)
    med, utan = 0, 0
    antagna = []
    klassade, typade, typobjekt, kretsar = {}, {}, {}, {}
    for plats, o in enumerate(pl.get("objekt", [])):
        kod = (ifc_pa_typ or {}).get(o.get("typ"))
        if o.get("pts") or o.get("typ") == "text" or kod == "":          # "": symbolen ska inte med (våningspilar)
            continue
        if i_centralskapet(pl, o):
            bort.setdefault("ryms i centralskåpet", []).append(str(o.get("id") or o.get("typ")))
            continue
        lage = objektlage(pl, o, vaggar, takhojd)
        if lage is None:
            utan += 1
            bort.setdefault("utan höjd", []).append(str(o.get("id") or o.get("typ")))
            continue
        x, y, z, grader, b, d, h, farg = lage
        typ = namn_pa_typ.get(o.get("typ"), str(o.get("typ")))
        h_plan = hojd(pl, o)
        forekomst, typklass, klass4, pre = ifc_klass(kod)
        extra = {"IfcBuildingElementProxy": {}, "IfcElectricDistributionPoint": {"DistributionPointFunction": "DISTRIBUTIONBOARD"}}.get(forekomst, {})
        hkalla = (kalla_fn(pl, o) or "okänd") if kalla_fn else ""
        antagna.extend([str(o.get("id") or o.get("typ"))] if hkalla.startswith("antagen") else [])
        el = element(forekomst, f"{o.get('id', '')} {typ}, h {h_plan:.0f}{' (antagen)' if hkalla.startswith('antagen') else ''}".strip(), x, y, z, grader,
                     form(rektangel(b, d), h, farg), ObjectType=typ, Tag=o.get("id") or None,
                     nyckel=f"obj:{o['id']}" if o.get("id") else f"obj:{o.get('typ')}:{x:.0f},{y:.0f},{z:.0f}", **extra)
        if typklass:
            tn = f"{typ}" + (f", {o['produkt']}" if o.get("produkt") else "")
            if (typklass, tn) not in typobjekt:
                arv = ifcopenshell.ifcopenshell_wrapper.schema_by_name("IFC2X3").declaration_by_name(typklass)
                tillatna = next((a.type_of_attribute().declared_type().enumeration_items() for a in arv.all_attributes()
                                 if a.name() == "PredefinedType"), ())
                p2 = pre if pre in tillatna else SAKNAS_I_2X3.get(pre) if SAKNAS_I_2X3.get(pre) in tillatna else "USERDEFINED"
                eget = (tn if pre == "USERDEFINED" else f"{klass4}.{pre}") if p2 == "USERDEFINED" else None
                typobjekt[(typklass, tn)] = rot_(typklass, nyckel=f"typ:{typklass}:{tn}", Name=tn, ElementType=eget, PredefinedType=p2)
            typade.setdefault((typklass, tn), []).append(el)
        if o.get("grupp"):
            kretsar.setdefault(str(o["grupp"]), []).append(el)
        if (bip_pa_typ or {}).get(o.get("typ")):
            klassade.setdefault(bip_pa_typ[o.get("typ")], []).append(el)
        varden = {"Id": o.get("id", ""), "Höjd över golv": float(h_plan), "Grupp": o.get("grupp") or "ej satt", "IFC 4.3": f"{klass4}.{pre}"}
        if kalla_fn:
            varden["Höjdens källa"] = hkalla
        c = centralmatt(pl, o)
        if c:
            varden.update({"Skåp": f"{c['tillverkare']} {c['ref']}", "Skåpets E-nummer": c["e_nr"],
                           "Skåpets mått B×H×D": f"{c['b']:.0f}×{c['h']:.0f}×{c['djup']:.0f}" + ("" if c["yttre"] else " (inbyggnadsmått)"),
                           "Djup i vägg": float(c["i_vagg"] or 0), "Måttens källa": c["kalla"]})
            if c.get("osaker"):
                varden["Måtten osäkra"] = c["osaker"]
            if skapsvagg(o, vaggar) is None:
                varden["Läge"] = "väggen hittades inte: skåpet är centrerat på symbolen"
        elif o.get("typ") == "mediacentral":
            varden["Skåp"] = "inget valt: kroppens storlek är bara en markör"
        egenskaper(el, varden)
        metadata(el, per_plats.get(plats))
        delar.append(el)
        med += 1
    for plats, o in enumerate(pl.get("objekt", [])):          # kabelstegar och armaturskenor: ett segment per rak sträcka i planen
        typ_id = o.get("typ")
        if len(o.get("pts") or []) < 2 or typ_id == "text" or o.get("dold"):
            continue
        namnet = str(o.get("id") or typ_id)
        if typ_id not in BARARE or o.get("lodrat"):
            bort.setdefault("lodrät" if typ_id in BARARE else "ledning eller rör, exporteras inte", []).append(namnet)
            continue
        pre, bnamn, std_bredd, profil_h = BARARE[typ_id]
        uk = hojd(pl, o)
        if uk is None:
            utan += 1
            bort.setdefault("utan höjd", []).append(namnet)
            continue
        bredd = float(o.get("bredd") or std_bredd)
        typkod = (bip_pa_typ or {}).get(typ_id)
        tn = f"{bnamn} {bredd:.0f}"
        nyckel = ("IfcCableCarrierSegmentType", tn)
        if nyckel not in typobjekt:
            typobjekt[nyckel] = rot_(nyckel[0], nyckel=f"typ:{nyckel[0]}:{tn}", Name=tn, PredefinedType=pre)
        oid = str(o.get("id") or "")
        for i, ((x1, y1), (x2, y2)) in enumerate(zip(o["pts"], o["pts"][1:]), 1):
            langd = math.hypot(x2 - x1, y2 - y1)
            if langd < 1:
                continue
            namn_s = f"{oid or bnamn}-{i} {tn}, UK {float(uk):.0f}"
            el = element("IfcFlowSegment", namn_s, (x1 + x2) / 2, (y1 + y2) / 2, float(uk), math.degrees(math.atan2(y2 - y1, x2 - x1)),
                         form(rektangel(langd, bredd), profil_h, "foremal"), ObjectType=bnamn, Tag=oid or None,
                         nyckel=f"stege:{oid}:{i}" if oid else f"stege:{x1:.0f},{y1:.0f},{x2:.0f},{y2:.0f}")
            typade.setdefault(nyckel, []).append(el)
            if typkod:
                klassade.setdefault(typkod, []).append(el)
            egenskaper(el, {"Id": oid, "Underkant över golv": float(uk), "Bredd": bredd, "Profilhöjd (antagen)": float(profil_h),
                            "Längd": float(langd), "IFC 4.3": f"IfcCableCarrierSegment.{pre}"})
            metadata(el, per_plats.get(plats))
            delar.append(el)
            med += 1
    for (typklass, tn), lista in typade.items():
        rot_("IfcRelDefinesByType", nyckel=f"reltyp:{typklass}:{tn}", RelatedObjects=lista, RelatingType=typobjekt[(typklass, tn)])
    for grupp, lista in sorted(kretsar.items()):
        krets = rot_("IfcElectricalCircuit", nyckel="krets:" + grupp, Name=grupp)
        rot_("IfcRelAssignsToGroup", nyckel="relkrets:" + grupp, RelatedObjects=lista, RelatingGroup=krets)
    if delar:      # en tom lista är ett regelfel (ritning utan något att exportera)
        rot_("IfcRelContainedInSpatialStructure", RelatingStructure=plan, RelatedElements=delar)
    if klassade:      # BIP-koden som klassifikation, inte bara som del av id:t
        system = E("IfcClassification", Source="BIM Alliance", Edition="ej angiven", Name="BIP")
        for kod, element_lista in sorted(klassade.items()):
            ref = E("IfcClassificationReference", ItemReference=kod, ReferencedSource=system)
            rot_("IfcRelAssociatesClassification", nyckel="bip:" + kod, RelatedObjects=element_lista, RelatingClassification=ref)
    if bsab_klass:
        system = E("IfcClassification", Source="Svensk Byggtjänst", Edition=kodkopplingar.KODSYSTEM["BSAB"], Name="BSAB")
        for kod, element_lista in sorted(bsab_klass.items()):
            ref = E("IfcClassificationReference", ItemReference=kod, ReferencedSource=system)
            rot_("IfcRelAssociatesClassification", nyckel="bsab:" + kod, RelatedObjects=element_lista, RelatingClassification=ref)
    if antagna:
        bort["antagen höjd"] = antagna          # de är med i filen; redovisas så att mottagaren och användaren vet
    tmp = Path(str(ut) + ".tmp")
    f.write(str(tmp))
    os.replace(tmp, ut)
    return med, utan


def fil_for(cfg, mapp):
    namn = "".join(c for c in str(cfg.get("namn") or "Uppdrag").split("(")[0] if c not in '\\/:*?"<>|').strip()
    return Path(mapp) / (namn + SLUT)


def projektfil(E):
    """Uppdragsfilen (elplan_projekt.json) för det öppna uppdraget."""
    return next((Path(p["sokvag"]) for p in E.projektlista() if p["id"] == E.CFG.get("_id")), None)


def inaktuell(E, ut):
    """Sant när arbetsmodellen saknas eller är äldre än något den byggs ur."""
    kallor = [E.PLACERING_FIL, E.BAKGRUND_FIL, Path(__file__), Path(__file__).with_name("symboler.json"), Path(__file__).with_name("central_matt.json"), projektfil(E)]
    return not ut.exists() or any(k and Path(k).exists() and Path(k).stat().st_mtime > ut.stat().st_mtime for k in kallor)


def uppdatera(E):
    """Anropas av servern: bygger om arbetsmodellen för det öppna uppdraget när den är inaktuell, i en egen process så att
    ifcopenshell aldrig laddas i OpenElplan. Returnerar sökvägen, eller None när uppdraget inte slagit på arbetsmodellen."""
    if not E.CFG.get("arbetsmodell"):
        return None
    ut = fil_for(E.CFG, E.MODELL)
    fil = projektfil(E)
    if fil and inaktuell(E, ut):
        r = subprocess.run([sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()), str(fil)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
        if r.returncode:
            raise RuntimeError((r.stderr or r.stdout).strip()[-600:])
    return ut


def main(argv):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import elplan

    global HOJD_FN, UTANPA_FN, PROJEKT_ID, ELPLAN
    HOJD_FN = lambda p, o: elplan.hojd_for_export(p, o)[0]
    UTANPA_FN = elplan.monteras_utanpa
    elplan.oppna_projekt(str(Path(argv[0]).resolve()), spara_senaste=False)
    pl = elplan.las_placering()
    PROJEKT_ID = kodkopplingar.projekt_id(elplan, skapa=True)
    namn_pa_typ = {s["id"]: s["namn"] for s in elplan.symboler()}
    ELPLAN = elplan
    bip_pa_typ = kodkopplingar.symbol_bip()      # samma källa som listorna och metadata-filen
    ifc_pa_typ = {s["id"]: s["ifc"] for s in elplan.symboler() if "ifc" in s}
    kalla = lambda p, o: elplan.hojd_for_export(p, o)[1]
    omrade_pa_typ = {s["id"]: "tele" for s in elplan.symboler() if "TELE" in str(s.get("lager", "")).upper()}
    for t, kod in getattr(elplan, "BIP_UTAN_SYMBOL", {}).items():
        if t in BARARE:
            bip_pa_typ[t] = kod
    if "--export" in argv:                      # IFC-export för vilket uppdrag som helst, i utskriftsmappen
        ut = fil_for(elplan.CFG, elplan.UTSKRIFTER).with_name(elplan.CFG["filbas"] + ".ifc")
        bort = {}
        med, _ = bygg(pl, elplan.las_bakgrund(), elplan.CFG, namn_pa_typ, ut, bip_pa_typ, ifc_pa_typ, kalla, omrade_pa_typ=omrade_pa_typ, bort=bort,
                      vaggar_med=bool((elplan.CFG.get("ifc") or {}).get("vaggar")))      # disciplinfil: bara el om inte projektet säger annat
        utan = bort.pop("utan höjd", [])
        antagna = bort.pop("antagen höjd", [])
        planer = (elplan.CFG.get("ifc") or {}).get("plan") or (elplan.CFG.get("arbetsmodell") or {}).get("vaning")
        print(json.dumps({"ifc": str(ut), "med": med, "utan_hojd": utan, "antagna": antagna, "inte_med": bort,
                          "varning": "" if planer else "planbeteckning saknas (ifc.plan i projektfilen): våningen heter Entréplan"}))
        return
    if not elplan.CFG.get("arbetsmodell"):
        print("uppdraget har ingen arbetsmodell i uppdragsfilen")
        return
    ut = fil_for(elplan.CFG, elplan.MODELL)
    med, utan = bygg(pl, elplan.las_bakgrund(), elplan.CFG, namn_pa_typ, ut, bip_pa_typ, ifc_pa_typ, kalla, omrade_pa_typ=omrade_pa_typ)
    print(f"skrev {ut}: {med} elobjekt, {utan} utan höjd")


if __name__ == "__main__":
    main(sys.argv[1:])
