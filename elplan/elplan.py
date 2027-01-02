#!/usr/bin/env python3
"""Exporterar DXF (R12, ritprogram öppnar den
direkt) och en PDF-plan med teckenförklaring och gruppförteckning.

 DWG läses via LibreDWG (dwg2dxf, separat program, se
cad_import.py): ~/verktyg/libredwg/<version>/ eller miljövariabeln ELPLAN_LIBREDWG. DXF behöver inget.
DWG/DXF-underlag behåller filens egna koordinater (mm), så exporterad DXF hamnar över originalet.


  Äldre projekt som lagts upp lokalt i ~/elplan_projekt/<namn>/ fungerar
som förut tills de flyttats (se FLYTTAD.txt).

Koordinater: millimeter, verkligt mått, y uppåt."""
import firma
import kodkopplingar
import dxf_block
import sammanslagning
import argparse
import bisect
import contextlib
import copy
import csv
import datetime
import fnmatch
import functools
import hashlib
import json
from collections import Counter
import math
import os
import re
import shutil
import sys
import threading
import time
import urllib.parse
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import egna_symboler
import egna_regler
import strak
import belastning as effekt_modul

HERE = Path(__file__).resolve().parent
OD = Path(os.environ.get("ELPLAN_DATA") or HERE.parent / "projekt_data")     # arbetsdata för uppdrag som skiljer inställningar och filer
OD_PROJEKT = OD / "Projekt"
UPPDRAG_ROT = Path(os.environ.get("ELPLAN_PROJEKT") or HERE.parent / "projekt")        # uppdragens trädmappar: <nr>-<namn>, där varje uppdrags elplan_projekt.json bor
STANDARD_UPPDRAG = "exempel"       # öppnas när inget annat valts: --bygg och --export utan projekt, och när senaste.txt är tom
MODELL = UTSKRIFTER = OD_PROJEKT                    # sätts av satt_projekt() till aktivt uppdrags Modell och Tilläggsfiler
MALL_UPPDRAG_TRAD = HERE.parent / "_PROJEKTMALL_PROJEKTERING"     # nytt uppdrag: trädmappens filer
MALL_UPPDRAG_OD = OD_PROJEKT / "Mall uppdragsmapp"
PORT = 8765
VEM = ""         # --vem: navet (nav.py) startar en process per användare och projekt och säger vem det är
NAV = os.environ.get("ELPLAN_NAVNYCKEL", "")      # satt av nav.py: bara navet får tala med programmet, och projektet är låst
ADRESS = ""      # --adress: ett webbnamn till, för en andra användare genom en tunnel med egen inloggning

PROJEKT_ROT = Path(os.environ.get("ELPLAN_MINA_PROJEKT") or HERE.parent / "mina_projekt")
CFG_NAMN = "elplan_projekt.json"
EXTRA_PROJEKTFIL = "elplan_projekt_*.json"     # en andra ritning i samma uppdrag (t.ex. elplan_projekt_mark.json), med egen arbetsmapp

# Papper (liggande, pt). Auto-valet tar det minsta som rymmer planen + högerkolumnen.
PAPPER = {"A4": (842.0, 595.0), "A3": (1191.0, 842.0), "A2": (1684.0, 1191.0), "A1": (2384.0, 1684.0)}
MARG = 70.0
HOGERKOL_MIN = 330.0     # pt: teckenförklaring + gruppförteckning

CFG = {}
SKALA_ARK = 150          # underlagets ritningsskala (kan vara decimaltal efter kalibrering)
K_ARK = 72 / 25.4 / SKALA_ARK   # PDF-punkter per verklig mm
BAKGRUND_FIL = PLACERING_FIL = DXF_FIL = PDF_FIL = UNDERLAG_FIL = MOBLER_FIL = MODELL
_ROUTER_FEL = {"fel": None}      # felet från senaste _router som misslyckades, för varningen; None när dragningsrutnätet gick att bygga
MOBLER_NAMN = "mobler.json"       # i projektets arbetsmapp: den tänkta möbleringen som eget lager bakom planen (bygg_bakgrund med lager=)
MOBLER_LAGER = ("A-46B--CE-- Lös inredning",)      # PDF-lagret med arkitektens lösa inredning (A-49, plan med möblering)
UNDERLAG_NAMN = "underlag.json"     # i projektets arbetsmapp: aktuellt underlag och passningen mot projektets koordinater


GENERISK = {
    "namn": "", "projektnr": "", "titel": "EL – PLAN, PRELIMINÄRT UNDERLAG", "underrubrik": "",
    "projekt_rad": "", "ritning_rad": "El – plan, preliminärt underlag",
    "underlag_text": "",
    "sida": 0, "skala_ark": 100, "ritningsskala": 100, "origo": "visa_pt",
    "bakgrund_fil": "bakgrund.json", "placering_fil": "placering.json",
    "filbas": "El_plan_prelim", "papper": "auto", "forvantat": {},
}


NYTT_PROJEKT = {"ram": "ruta", "ritningsblock": True, "belysning_pa_kraft": True, "forklaringar": "under", "slips_a3": 0.7, "export_bara_e": True}


def komplettera(cfg):
    """Fyller i det en projektfil inte anger med de generiska grundvärdena. Aldrig något annat projekts värden som reserv."""
    return {**GENERISK, **{k: v for k, v in cfg.items() if v is not None}}


def _standardprojekt():
    """Projektfilen för STANDARD_UPPDRAG, med id. Står mappen inte kvar bland uppdragen (uppdraget är avslutat och flyttat till
    _avslutat, RUTINER.md → Avsluta projekt) tas det senaste uppdraget som har en projektfil. Utan reserven kraschar `import elplan`
    när standarduppdraget arkiveras, och med det servern för alla uppdrag, --bygg och --export."""
    if (UPPDRAG_ROT / STANDARD_UPPDRAG / CFG_NAMN).exists():
        cfg = las_projektfil(UPPDRAG_ROT / STANDARD_UPPDRAG)
        cfg["_id"] = STANDARD_UPPDRAG
        return cfg
    kvar = [x for x in projektlista() if Path(x["sokvag"]).is_relative_to(UPPDRAG_ROT) and Path(x["sokvag"]).name == CFG_NAMN]
    if not kvar:
        raise FileNotFoundError(f"Inget uppdrag med {CFG_NAMN} finns under {UPPDRAG_ROT} (standarduppdraget {STANDARD_UPPDRAG} saknas)")
    cfg = las_projektfil(kvar[-1]["sokvag"])
    cfg["_id"] = kvar[-1]["id"]
    return cfg


def _tomt_projekt():
    """Inget projekt finns ännu (exempelprojektet borttaget): en tom plats i PROJEKT_ROT, så att programmet startar och ett nytt
    projekt kan läggas upp. Ingenting skrivs förrän något sparas."""
    mapp = str(PROJEKT_ROT / "_tomt")
    return {"_id": "_tomt", "namn": "Inget projekt", "projektnr": "", "arbetsmapp": mapp, "utmapp": mapp}


def ifc_export_nu():
    """Skriver placeringen som IFC 2x3 i utskriftsmappen. Körs i egen process så att ifcopenshell aldrig laddas i OpenElplan."""
    import subprocess
    import ifc_arbetsmodell
    fil = CFG.get("_fil") or ifc_arbetsmodell.projektfil(sys.modules[__name__])
    if not fil:
        raise ValueError("Projektet har ingen projektfil")
    r = subprocess.run([sys.executable, "-B", "-X", "utf8", str(HERE / "ifc_arbetsmodell.py"), str(fil), "--export"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    if r.returncode:
        if "ifcopenshell" in r.stderr:
            raise ValueError("IFC-export kräver ifcopenshell: pip install ifcopenshell")
        raise RuntimeError(r.stderr.strip()[-600:])
    return json.loads(r.stdout.strip().splitlines()[-1])


def satt_projekt(cfg=None):
    """Gör cfg till aktivt projekt. Utan cfg: STANDARD_UPPDRAG."""
    global CFG, SKALA_ARK, K_ARK, MODELL, UTSKRIFTER, BAKGRUND_FIL, PLACERING_FIL, DXF_FIL, PDF_FIL, UNDERLAG_FIL, MOBLER_FIL
    CFG = komplettera(cfg or _standardprojekt())
    _ROUTER_FEL["fel"] = None
    SKALA_ARK = float(CFG["skala_ark"])
    K_ARK = 72 / 25.4 / SKALA_ARK
    MODELL = Path(CFG["arbetsmapp"])
    UTSKRIFTER = Path(CFG["utmapp"])
    BAKGRUND_FIL = MODELL / CFG["bakgrund_fil"]
    MOBLER_FIL = MODELL / MOBLER_NAMN
    PLACERING_FIL = MODELL / CFG["placering_fil"]
    DXF_FIL = MODELL / (CFG["filbas"] + ".dxf")
    PDF_FIL = UTSKRIFTER / (CFG["filbas"] + ".pdf")
    UNDERLAG_FIL = MODELL / UNDERLAG_NAMN
    CFG["_underlag"] = None
    if UNDERLAG_FIL.exists():
        try:
            CFG["_underlag"] = json.loads(UNDERLAG_FIL.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return CFG


OD_RELATIVA = ("pdf", "mobler_pdf", "kalla_fil", "armaturforteckning", "handlingsforteckning", "egenkontroll_pdf", "underlag_3d", "ifc_fil", "tb_docx")


def las_projektfil(sokvag):
    p = Path(sokvag)
    if p.is_dir():
        p = p / CFG_NAMN
    cfg = json.loads(p.read_text(encoding="utf-8"))
    cfg["_fil"] = str(p.resolve())
    if cfg.get("datamapp"):
        rot = OD_PROJEKT / cfg["datamapp"]
        cfg["_od"] = str(rot)
        for nyckel in ("arbetsmapp", "utmapp"):
            if cfg.get(nyckel) and not Path(cfg[nyckel]).is_absolute():
                cfg[nyckel] = str(rot / cfg[nyckel])
        cfg.setdefault("arbetsmapp", str(rot / "4 Genomförande" / "43 CAD" / "Modell"))
        cfg.setdefault("utmapp", str(rot / "4 Genomförande" / "43 CAD" / "Tilläggsfiler"))
        cfg.setdefault("uppdrag_md", str(p.parent / "UPPDRAG.md"))
        cfg.setdefault("krav_fil", str(p.parent / "krav.json"))                                      # krav.py: kundens krav och beslut
        cfg.setdefault("handlingsmapp", str(rot / "3 Projektgemensamt" / "33 Underlag"))           # beställarens handlingar
        cfg.setdefault("kallor_md", str(p.parent / "KALLOR.md"))                                     # beskrivning av varje underlagsfil
        cfg.setdefault("tb_md", str(p.parent / "TB.md"))                                             # källan till den tekniska beskrivningen
        if cfg.get("kortnamn"):
            cfg.setdefault("tb_docx", str(rot / "4 Genomförande" / "41 Dokument" / f"TB_El_{cfg['kortnamn']}.docx"))
        for nyckel in OD_RELATIVA:
            if cfg.get(nyckel) and not Path(cfg[nyckel]).is_absolute():
                cfg[nyckel] = str(rot / cfg[nyckel])
        return cfg
    p = p.resolve()      # en relativ sökväg lades annars till två gånger, och arbetet sparades i en undermapp
    cfg.setdefault("arbetsmapp", str(p.parent))      # mappen kan flyttas: allt utgår från projektfilens plats
    cfg.setdefault("utmapp", str(p.parent))
    for nyckel in ("pdf", "kalla_fil", "arbetsmapp", "utmapp", "handlingsmapp"):
        if cfg.get(nyckel) and not Path(cfg[nyckel]).is_absolute():
            cfg[nyckel] = str(p.parent / cfg[nyckel])
    return cfg


FLYTTAD_MARKOR = "FLYTTAD.txt"      # i en lokal projektmapp som flyttats till ett uppdrag i trädet: visas inte längre i listan


def _projektid(f):
    """Listan, oppna_projekt och /api/projekt/byt räknar alla fram id:t här, så det är detsamma överallt. En fil med annat namn ger filnamnet."""
    f = Path(f)
    if f.name == CFG_NAMN:
        return f.parent.name
    if fnmatch.fnmatch(f.name, EXTRA_PROJEKTFIL):
        return f.parent.name + "/" + f.stem[len(Path(CFG_NAMN).stem) + 1:]
    return f.name


def _trad_projektfiler():
    """Projektfilerna i uppdragens trädmappar: per mapp först elplan_projekt.json, sedan eventuella andra ritningar."""
    fil = sorted(UPPDRAG_ROT.glob("*/" + CFG_NAMN)) + sorted(UPPDRAG_ROT.glob("*/" + EXTRA_PROJEKTFIL))
    return sorted(fil, key=lambda f: (f.parent.name, f.name != CFG_NAMN, f.name))


def projektlista():
    """Uppdragen i trädet som har en projektfil (och deras andra ritningar), och lokala projekt under PROJEKT_ROT som inte flyttats."""
    ut = []
    if UPPDRAG_ROT.exists():
        for f in _trad_projektfiler():
            try:
                c = json.loads(f.read_text(encoding="utf-8"))
                nr = c.get("projektnr") or ""
                namn = c.get("namn", f.parent.name)
                ut.append({"id": _projektid(f), "namn": f"{nr} {namn}" if nr and nr not in namn else namn, "sokvag": str(f)})
            except (OSError, ValueError):
                pass
    if PROJEKT_ROT.exists():
        for f in sorted(PROJEKT_ROT.glob("*/" + CFG_NAMN)):
            if (f.parent / FLYTTAD_MARKOR).exists():
                continue
            try:
                c = json.loads(f.read_text(encoding="utf-8"))
                ut.append({"id": f.parent.name, "namn": c.get("namn", f.parent.name), "sokvag": str(f)})
            except (OSError, ValueError):
                pass
    # projekt som öppnats från en annan mapp (--projekt): utan dem visar listan ett annat namn än det öppna projektet
    kanda = {p["id"] for p in ut}
    ut += [p for i, p in OPPNADE.items() if i not in kanda]
    return ut


OPPNADE = {}


def senaste_fil():
    return PROJEKT_ROT / "senaste.txt"


def satt_standardprojekt():
    """Standardprojektet, eller en tom plats när inget projekt finns alls (exempelprojektet borttaget): programmet ska starta så att
    ett nytt kan läggas upp."""
    try:
        satt_projekt()
    except FileNotFoundError:
        satt_projekt(_tomt_projekt())


satt_standardprojekt()

# Lager och färger (ACI-index för DXF, RGB 0-1 för PDF)
LAGER = {
    "A-BAKGRUND": (8, (0.45, 0.45, 0.45)),
    "A-LACKBOX": (1, (0.75, 0.1, 0.1)),
    "E-UTTAG": (5, (0.0, 0.3, 0.8)),
    "E-BELYSNING": (40, (0.85, 0.5, 0.0)),
    "E-KRAFT": (1, (0.75, 0.0, 0.0)),
    "E-CENTRAL": (7, (0.0, 0.0, 0.0)),
    "E-KANAL": (3, (0.0, 0.5, 0.2)),
    "E-MARK": (30, (0.55, 0.3, 0.05)),
    "E-ARMRANNA": (44, (0.6, 0.4, 0.0)),
    "E-TELE": (4, (0.0, 0.55, 0.65)),
    "E-LEDNING": (6, (0.55, 0.15, 0.6)),
    "E-TEXT": (7, (0.0, 0.0, 0.0)),
    "E-PASS": (2, (0.7, 0.55, 0.0)),
    "E-BEFINTLIGT": (8, (0.38, 0.38, 0.38)),      # befintliga installationer: grå och streckade, eget lager som kan släckas
}
BEF_LAGER = "E-BEFINTLIGT"
BEF_RGB = LAGER[BEF_LAGER][1]
RITNING_SVART = (0.0, 0.0, 0.0)
UNDERLAG_RGB = (0.6, 0.6, 0.6)      # underlagets linjer, text och lackbox (var 0,45 / 0,5 före 2026-12-04)
SKRAF_RGB = (0.6, 0.6, 0.6)         # skraffens linjer i golv- och genomföringsytor; ramen och texten är svarta


def pdf_rgb(lager):
    """Färgen ett lager ritas med i PDF:en: underlaget (A-*) grått, befintligt sin grå, allt annat svart."""
    if lager.startswith("A-"):
        return UNDERLAG_RGB
    if lager == BEF_LAGER:
        return BEF_RGB
    return RITNING_SVART
BEF_STRECK_PT = "[4 3] 0"
BEF_STRECK_DXF_MM = (1.0, 0.7)      # streck och lucka i mm på papperet för befintligt i DXF: kort nog att synas på symbolernas linjer (markrörets DASHED är 4/2,5 mm)
GOLV_SKRAF_PAPPER_MM = 4.0      # avstånd mellan skraffens linjer på papperet (längs x) för en skuggad golvyta; samma värde i index.html (GOLV_SKRAF_PAPPER)
GOLV_FARG = (8, (0.5, 0.5, 0.5))      # lagret E-GOLV (ACI 8, grå). Skrivs i DXF-filens lagertabell bara när en golvyta ritas
GENOMF_SKRAF_PAPPER_MM = 3.0      # avstånd mellan korsskraffens linjer på papperet (längs x) för en genomföringsyta; samma värde i index.html (GENOMF_SKRAF_PAPPER)
GENOMF_RADAVSTAND = 1.3      # radavstånd i texthöjder för genomföringsytans text; samma värde i index.html (GENOMF_RADAVSTAND)
GENOMF_FARG = (200, (0.7, 0.0, 0.5))      # lagret E-GENOMF (ACI 200, rödviolett). Skrivs i DXF-filens lagertabell bara när en genomföringsyta ritas
GENOMF_OBEKR_FARG = GENOMF_FARG
GENOMF_BLAD = (None, "kanalisation", "kraft", "belysning")


MONTAGE_UTANPA = "utanpåliggande"


def apparatmontage():
    """Infällt när projektet inte anger något."""
    return MONTAGE_UTANPA if str(CFG.get("apparatmontage") or "").strip().lower() == MONTAGE_UTANPA else "infällt"


def utanpa_geom(geom):
    """"""
    return [["c"] + g[1:] if g[0] == "cf" else (g[:4] + [0] if g[0] == "h" else g) for g in geom]


VAGGTYP_RACKVIDD_MM = 500.0         # så långt bakom ryggstrecket letas första väggytan (uttag med kabelknippe bakom står 350 mm från ytan)
VAGGTYP_FRAMFOR_MM = 30.0           # och så långt framför det
VAGGTYP_BREDD_PAPPER_MM = 2.0       # halva bredden längs väggen som ytan ska täcka, mm på papperet
_VAGGLAGER_CACHE = {}
_UTANPA_AUTO = {}


def massiva_vaggar_lager():
    """Delarna av lagernamnen (gemener) som projektets `vaggtyper` anger som massiva väggar. Tom lista = ingen automatik."""
    v = CFG.get("vaggtyper") or {}
    return [str(x).strip().lower() for x in (v.get("massiva_lager") or []) if str(x).strip()]


def _vagglinjer_per_lager():
    """{lagernamn: (H, V)}: väggytorna per underlagslager, räknade en gång per fil.  Läser den obearbetade
    bakgrunden: dolda_lager släcker bara det som visas."""
    try:
        if not BAKGRUND_FIL.is_file():
            return {}
        nyckel = (str(BAKGRUND_FIL), BAKGRUND_FIL.stat().st_mtime_ns)
        if _VAGGLAGER_CACHE.get("m") != nyckel:
            bak = json.loads(BAKGRUND_FIL.read_text(encoding="utf-8"))
            namn = bak.get("lagernamn") or []
            ut = {}
            for i, n in enumerate(namn):
                if "vägg" in str(n).lower() and "inredning" not in str(n).lower():
                    ut[str(n)] = vagglinjer([f for f in bak.get("figurer", []) if f.get("l") == i], namn)
            _VAGGLAGER_CACHE.clear()
            _VAGGLAGER_CACHE.update({"m": nyckel, "lager": ut})
            _UTANPA_AUTO.clear()
        return _VAGGLAGER_CACHE["lager"]
    except (OSError, ValueError, AttributeError):
        return {}


def vagg_bakom(o, s=None):
    """Första väggytan bakom ryggstrecket på ett väggmonterat objekt (symbol med mot_vagg), räknad längs objektets bakåtriktning och inom
    dess egen bredd längs väggen: {"lager": underlagets lagernamn, "avstand": mm från ryggstrecket, "massiv": sant när lagret står i
    projektets massiva_lager} eller None när ingen vägg finns inom VAGGTYP_RACKVIDD_MM. Den närmaste ytan avgör, så en fasadvägg bakom en
    innervägg ger inte träff. Ligger flera lager på samma yta (inom 5 mm) vinner det massiva."""
    o = o or {}
    if not (_symbolkarta().get(o.get("typ")) or {}).get("mot_vagg") or o.get("pts") or float(o.get("rot") or 0) % 90:
        return None
    s = s or float(CFG["ritningsskala"])
    w = _RIKT_VAGG[round(float(o.get("rot") or 0) / 90.0) % 4]
    b = [o["x"] + w[0] * UTTAG_RYGG_PAPPER * s, o["y"] + w[1] * UTTAG_RYGG_PAPPER * s]
    ax, halv, traff = (0 if w[0] else 1), VAGGTYP_BREDD_PAPPER_MM * s, []
    for namn, linjer in _vagglinjer_per_lager().items():
        for lage, lo, hi in linjer[1 - ax]:                     # linjer[0] är vågräta (y), linjer[1] lodräta (x)
            d = (lage - b[ax]) * w[ax]
            if -VAGGTYP_FRAMFOR_MM <= d <= VAGGTYP_RACKVIDD_MM and min(hi, b[1 - ax] + halv) - max(lo, b[1 - ax] - halv) > 1.0:
                traff.append((d, namn))
    if not traff:
        return None
    narmast = min(d for d, _ in traff)
    lager = [n for d, n in traff if d - narmast <= 5.0]
    massiva = massiva_vaggar_lager()
    massivt = [n for n in lager if any(m in n.lower() for m in massiva)]
    return {"lager": (massivt or lager)[0], "avstand": narmast, "massiv": bool(massivt)}


def vagg_utanpa_auto(o):
    """Sant när objektet är ett uttag eller en väggarmatur med fylld_infalld vars rygg ligger mot en massiv vägg enligt projektets
    `vaggtyper` (vagg_bakom). Inget annat än lagren i projektfilen avgör; utan `massiva_lager` är svaret alltid falskt."""
    o = o or {}
    massiva = massiva_vaggar_lager()
    if not massiva or o.get("bef"):
        return False
    sym = _symbolkarta().get(o.get("typ")) or {}
    if not (sym.get("fylld_infalld") and sym.get("mot_vagg")):
        return False
    _vagglinjer_per_lager()
    nyckel = (tuple(massiva), o.get("typ"), round(float(o.get("x") or 0), 1), round(float(o.get("y") or 0), 1), o.get("rot"), CFG.get("ritningsskala"))
    if nyckel not in _UTANPA_AUTO:
        v = vagg_bakom(o)
        _UTANPA_AUTO[nyckel] = bool(v and v["massiv"])
    return _UTANPA_AUTO[nyckel]


def _montage_val(o):
    """"""
    m = str((o or {}).get("montage") or "").strip().lower()
    return MONTAGE_UTANPA if m == MONTAGE_UTANPA else ("infällt" if m in ("infällt", "infälld", "infallt") else "")


TEKNISKA_RUMTYPER = ("ELC",)      # rumschecklistor.json: ELC = elcentral, teknikrum, apparatrum (klasskoderna ELC, UCTR och APP)
_RUM_FIL = {}


def _rum_ur_filen():
    """{meta: {rum}} ur den sparade placeringsfilen, läst om när filen ändrats. Tom när den inte går att läsa."""
    try:
        nyckel = (str(PLACERING_FIL), PLACERING_FIL.stat().st_mtime_ns)
    except (OSError, AttributeError):
        return {"meta": {"rum": []}}
    if _RUM_FIL.get("m") != nyckel:
        try:
            fil = json.loads(PLACERING_FIL.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            fil = {}
        _RUM_FIL.clear()
        _RUM_FIL.update({"m": nyckel, "pl": {"meta": {"rum": ((fil.get("meta") or {}).get("rum") or []) if isinstance(fil, dict) else []}}})
    return _RUM_FIL["pl"]


def tekniska_rum(pl=None):
    """Flaggan "tekniskt_utrymme": true på rummet, eller en klasskod som rumschecklistor.json kopplar till rumstypen ELC (samma sätt som
    bostadsutrymme för kabelstegen). Utan pl läses rummen ur den sparade placeringsfilen (läses om när filen ändrats), så att
    objektsymbol, som saknar placeringen, ger samma svar som exporten."""
    pl = pl if pl is not None else _rum_ur_filen()
    kod = _rumtyper()[1]
    rutor = []
    for r in (pl.get("meta") or {}).get("rum") or []:
        try:
            x0, y0, x1, y1 = (float(v) for v in r["kontur"])
        except (KeyError, TypeError, ValueError):
            continue
        if r.get("tekniskt_utrymme") is True or kod.get(str(r.get("klasskod") or "")) in TEKNISKA_RUMTYPER:
            rutor.append((min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1), str(r.get("namn") or "")))
    return rutor


def tekniskt_utrymme_for(o, pl=None):
    """Namnet på det tekniska utrymme där en symbol med fylld_infalld står (mitten inom rummets kontur), annars ''. Befintliga objekt och
    linjer ingår inte."""
    o = o or {}
    if o.get("bef") or o.get("pts") or o.get("x") is None or o.get("y") is None:
        return ""
    if not (_symbolkarta().get(o.get("typ")) or {}).get("fylld_infalld"):
        return ""
    for x0, y0, x1, y1, namn in tekniska_rum(pl):
        if x0 <= float(o["x"]) <= x1 and y0 <= float(o["y"]) <= y1:
            return namn or "tekniskt utrymme"
    return ""


def objekt_utanpa(o, pl=None):
    """Objektet ritas utanpåliggande. Turordning:   Sidan får de automatiska ur
    /api/etiketter (`utanpa`) och ritar likadant (objektSym i index.html)."""
    m = _montage_val(o) or rum_montage(o, pl)
    if m:
        return m == MONTAGE_UTANPA
    return bool(tekniskt_utrymme_for(o, pl)) or vagg_utanpa_auto(o)


def monteras_utanpa(o, pl=None):
    """"""
    if objekt_utanpa(o, pl):
        return True
    return (apparatmontage() == MONTAGE_UTANPA and bool((_symbolkarta().get(o.get("typ")) or {}).get("fylld_infalld"))
            and (_montage_val(o) or rum_montage(o, pl)) != "infällt")


def rum_montage(o, pl):
    """Montaget för rummet (meta.rum[].montage) där ett väggobjekt med fylld_infalld står, annars ''."""
    o = o or {}
    pl = pl if pl is not None else _rum_ur_filen()
    if o.get("pts") or o.get("x") is None or o.get("y") is None or not (_symbolkarta().get(o.get("typ")) or {}).get("fylld_infalld"):
        return ""
    rum = [r for r in (pl.get("meta") or {}).get("rum") or [] if len(r.get("kontur") or []) == 4]     # ett rum utan hel kontur räknas inte
    return _montage_val(rum_post({"meta": {"rum": rum}}, o["x"], o["y"]))


def vagg_montage_varningar(pl):
    """Varningar när objektets eget montage säger emot väggen eller rummet bakom det: infällt i ett tekniskt utrymme eller mot en massiv vägg,
    utanpåliggande mot en vägg som inte är angiven som massiv. Väggvarningarna bara när projektet har `vaggtyper`; ett eget montage vinner
    alltid och varningen visar bara att datat och valet skiljer sig. Varnar även när inget av projektets massiva lager finns i underlaget
    (då ritas allt infällt)."""
    s, karta, ut = float(pl.get("ritningsskala", CFG["ritningsskala"])), _symbolkarta(), []
    for o in pl.get("objekt", []):
        rum = tekniskt_utrymme_for(o, pl) if _montage_val(o) == "infällt" else ""
        if rum and not o.get("dold"):
            ut.append(f"Montage: {karta[o['typ']]['namn']} {o.get('id') or ''} är satt infällt men står i ett tekniskt utrymme ({rum}), där allt monteras utanpåliggande.")
    massiva = massiva_vaggar_lager()
    if not massiva:
        return ut
    lager = _vagglinjer_per_lager()
    if not any(any(m in n.lower() for m in massiva) for n in lager):
        return ut + ["Väggtyper: inget lager i underlaget har något av namnen " + ", ".join(CFG["vaggtyper"]["massiva_lager"]) + " (massiva_lager i projektfilen). "
                     "Uttagen ritas infällda."]
    for o in pl.get("objekt", []):
        sym = karta.get(o.get("typ")) or {}
        m = _montage_val(o)
        if o.get("bef") or o.get("dold") or not m or not (sym.get("fylld_infalld") and sym.get("mot_vagg")):
            continue
        v = vagg_bakom(o, s)
        if v and v["massiv"] and m == "infällt":
            ut.append(f"Montage: {sym['namn']} {o.get('id') or ''} är satt infällt men står mot en massiv vägg ({v['lager']}).")
        elif v and not v["massiv"] and m == MONTAGE_UTANPA:
            ut.append(f"Montage: {sym['namn']} {o.get('id') or ''} är satt utanpåliggande men väggen bakom ({v['lager']}) är inte angiven som massiv.")
    return ut


def montage_namn(sym):
    """Namnet på symbolens rad i teckenförklaringen för objekten med eget utanpåliggande montage."""
    return f"{sym['namn']}, utanpåliggande"


def symboler_med_montage(pl):
    """Raden i teckenförklaringen och
    radräkningen går över den här listan, så att båda sorterna får en rad. Inget extra när projektet i sin helhet är
    utanpåliggande (då är alla redan ofyllda)."""
    ut = []
    for s in symboler():
        ut.append(s)
        if s.get("fylld_infalld") and apparatmontage() != MONTAGE_UTANPA and any(
                o.get("typ") == s["id"] and objekt_utanpa(o, pl) and not o.get("bef") for o in pl.get("objekt", [])):
            ut.append({**s, "namn": montage_namn(s), "_basnamn": s["namn"], "geom": utanpa_geom(s["geom"])})
    return ut


def _montera(syms):
    """Samma lista går till sidan (/api/symboler), PDF, DXF och teckenförklaringen."""
    if apparatmontage() == MONTAGE_UTANPA:
        for s in syms:
            if s.get("fylld_infalld"):
                s["geom"] = utanpa_geom(s["geom"])
    for s in syms:      # text inne i symbolen märks med ett sjätte fält, 1: den vrids med symbolen (symbol_prim, drawSymPx i index.html)
        if s.get("text_upratt"):      # bokstäverna är en beteckning, inte en bild: märke 2 = vågrätt och kvar mitt i symbolen (VV, EL)
            s["geom"] = [g[:5] + [2] if g[0] == "t" else g for g in s.get("geom") or []]
            continue
        marke = 3 if s.get("text_vrids_helt") else 1      # 3: symbolen ses från ett håll, bokstäverna vänds aldrig tillbaka (TG mot väggen)
        s["geom"] = [g[:5] + [marke] if g[0] == "t" and _text_inne(s["geom"], g) else g for g in s.get("geom") or []]
    return syms


SYMBOLTEXT_EM = 1.1          # symboltextens teckenstorlek är 1,1 × höjden i symboler.json (PDF, sidan)
SYMBOLTEXT_VERSAL = 0.72     # versalhöjd / em


def symboltext_bredd(g):
    """Symboltextens bredd i symbolens egna mått, som den ritas i PDF:en."""
    return tbredd(str(g[4]), "helv", 1.0) * SYMBOLTEXT_EM * g[3]


def _text_inne(geom, g):
    """True när symboltexten g står inne i symbolen: textrutans mitt ligger innanför ramen av symbolens linjer, cirklar och
    rektanglar. Den texten vrids med symbolen och står kvar i den; text bredvid symbolen (brytarens siffra, PIR under detektorn)
    står vågrätt."""
    ram = _sym_ram({"geom": [x for x in geom if x[0] != "t"]})
    if not ram:
        return False
    cx = g[1] + symboltext_bredd(g) / 2.0
    cy = g[2] + SYMBOLTEXT_VERSAL * SYMBOLTEXT_EM * g[3] / 2.0
    return ram[0] < cx < ram[1] and ram[2] < cy < ram[3]


_SYMBOLER_CACHE = {}


def _egna_lager(lista):
    """Lägger in ritningslager som bara egna symboler använder (till exempel för ett annat yrke). Utan det kraschade exporten.
    Symbolen får ange färgen som "farg": [r, g, b] med värden 0–1."""
    for s in lista:
        if s.get("lager") and s["lager"] not in LAGER:
            farg = s.get("farg")
            LAGER[s["lager"]] = (7, tuple(farg) if isinstance(farg, list) and len(farg) == 3 else (0.15, 0.15, 0.15))
    return lista


def symboler():
    """Symbolerna, inlästa på nytt bara när symboler.json eller projektets apparatmontage ändrats (förut en filläsning per anrop,
    57 per varningsberäkning). Varje anropare får en egen lista med egna symbolordböcker (grunda kopior): en tilldelning på en
    symbol eller en sortering av listan når inte de andra. Geometrilistorna delas och får inte ändras på plats; objektsymbol
    bygger en ny geom i stället."""
    fil = HERE / "symboler.json"
    m = (fil.stat().st_mtime_ns, egna_symboler.stampel(), apparatmontage())
    post = _SYMBOLER_CACHE.get("p")      # nyckel och värde i samma post: flera trådar läser medan en annan byter
    if not post or post[0] != m:
        post = _SYMBOLER_CACHE["p"] = (m, _egna_lager(_montera(egna_symboler.lagg_pa(json.loads(fil.read_text(encoding="utf-8")))["symboler"])))
    return [dict(s) for s in post[1]]


kodkopplingar.symbolkalla = symboler


def symbolbibliotek():
    """Symboler + kategorier, till sidans palett."""
    d = egna_symboler.lagg_pa(json.loads((HERE / "symboler.json").read_text(encoding="utf-8")))
    return {"kategorier": d.get("kategorier", []), "symboler": _egna_lager(_montera(d["symboler"]))}


# ----------------------------------------------------------------- bakgrund ur PDF
def _bezier(a, c1, c2, b, n=8):
    out = []
    for i in range(n + 1):
        t = i / n
        u = 1 - t
        out.append((u**3 * a[0] + 3 * u * u * t * c1[0] + 3 * u * t * t * c2[0] + t**3 * b[0],
                    u**3 * a[1] + 3 * u * u * t * c1[1] + 3 * u * t * t * c2[1] + t**3 * b[1]))
    return out


def _delvagar(d):
    """PDF-ritobjekt -> lista (punkter, sluten)."""
    ut, cur = [], []

    def tom():
        nonlocal cur
        if len(cur) > 1:
            sluten = len(cur) > 2 and math.dist(cur[0], cur[-1]) < 0.01
            ut.append((cur[:-1] if sluten else cur, sluten))
        cur = []

    for it in d["items"]:
        t = it[0]
        if t == "l":
            a, b = (it[1].x, it[1].y), (it[2].x, it[2].y)
            if cur and math.dist(cur[-1], a) < 0.01:
                cur.append(b)
            else:
                tom()
                cur = [a, b]
        elif t == "c":
            pts = _bezier((it[1].x, it[1].y), (it[2].x, it[2].y), (it[3].x, it[3].y), (it[4].x, it[4].y))
            if cur and math.dist(cur[-1], pts[0]) < 0.01:
                cur.extend(pts[1:])
            else:
                tom()
                cur = pts
        elif t == "re":
            tom()
            r = it[1]
            ut.append(([(r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1), (r.x0, r.y1)], True))
        elif t == "qu":
            tom()
            q = it[1]
            ut.append(([(q.ul.x, q.ul.y), (q.ur.x, q.ur.y), (q.lr.x, q.lr.y), (q.ll.x, q.ll.y)], True))
    tom()
    return ut


def _klipp_segment(a, b, box):
    """Liang-Barsky. Returnerar (a2,b2) eller None."""
    x0, y0, x1, y1 = box
    dx, dy = b[0] - a[0], b[1] - a[1]
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dy, a[1] - y0), (dy, y1 - a[1])):
        if p == 0:
            if q < 0:
                return None
        else:
            r = q / p
            if p < 0:
                t0 = max(t0, r)
            else:
                t1 = min(t1, r)
            if t0 > t1:
                return None
    return ((a[0] + t0 * dx, a[1] + t0 * dy), (a[0] + t1 * dx, a[1] + t1 * dy))


def bygg_bakgrund(pdf_sokvag=None, mal=None, cfg=None, lager=None):
    """Bakgrund (vektorlinjer i verklig mm) ur underlagets PDF, enligt aktivt projekt (CFG).
     Övriga projekt: origo =
    nedre vänstra hörnet av visa_pt (planytan i PDF-punkter), skalan = skala_ark.
    Med cfg= byggs bakgrunden ur ett annat underlag än aktivt projekts (Byt underlag); då skrivs den till mal=."""
    import pymupdf as fitz
    egen = cfg is None
    cfg = cfg or CFG
    if egen and CFG.get("origo") == "dwg":
        raise ValueError("Bakgrunden för ett DWG/DXF-underlag byggs när underlaget läggs in. Lägg upp det igen "
                         "om bakgrunden ska göras om.")
    if egen and CFG.get("_underlag"):
        raise ValueError("Underlaget är bytt med Byt underlag och bakgrunden byggs inte om ur den ursprungliga PDF:en. "
                         "Använd Byt underlag igen, eller ta bort underlag.json i arbetsmappen för att gå tillbaka.")
    pdf_sokvag = pdf_sokvag or cfg["pdf"]
    mal = mal or BAKGRUND_FIL
    skala_ark = float(cfg["skala_ark"])
    K_ARK = 72 / 25.4 / skala_ark
    sida = fitz.open(str(pdf_sokvag))[int(cfg.get("mobler_sida", 0) if lager is not None else cfg.get("sida", 0))]
    ritobj = sida.get_drawings()
    if lager is not None:
        ritobj = [d for d in ritobj if d.get("layer") in lager]
    kontroll = {}
    if cfg["origo"] == "listen_vaggar":
        visa = tuple(cfg["visa"])
        # Origo: grå väggfyllningar i tillbyggnadens område (regionen ur planbilden)
        f = 2384 / 1500
        reg = fitz.Rect(150 * f, 120 * f, 520 * f, 495 * f)
        vaggar = [d["rect"] for d in ritobj if d.get("fill") and abs((d["fill"][0]) - 0.50196) < 0.01
                  and d["rect"].intersects(reg) and d["rect"].width > 2 and d["rect"].height > 2]
        ox = min(r.x0 for r in vaggar)
        oy = max(r.y1 for r in vaggar if r.x0 < ox + 400 * K_ARK * 1000 / 1000 + 400)
        # Kontrollmått mot arkitektens mått 30 000 x 30 400 mm
        ost = [r for r in vaggar if abs(r.x0 - (ox + 30000 * K_ARK)) < 3 * K_ARK * 100]
        if ost:
            kontroll["bredd_mm"] = round((ost[0].x0 - ox) / K_ARK)
        nord = [r for r in vaggar if ox <= r.x0 <= ox + 30000 * K_ARK]
        if nord:
            kontroll["djup_mm"] = round((oy - min(r.y0 for r in nord)) / K_ARK)
    else:
        x0p, y0p, x1p, y1p = cfg["visa_pt"]
        ox, oy = x0p, y1p
        visa = (0.0, 0.0, round((x1p - x0p) / K_ARK, 1), round((y1p - y0p) / K_ARK, 1))
        if cfg.get("kalibrering"):
            kontroll["kalibrering"] = cfg["kalibrering"]

    def tillmm(p):
        return ((p[0] - ox) / K_ARK, (oy - p[1]) / K_ARK)

    box = visa
    figurer = []

    lagernr = {}        # PDF-lagrets namn -> nummer; figurer och texter bär numret så att projektets dolda_lager kan släckas vid inläsningen

    def lagg(art, pts, sluten, fyll=False):
        f = {"k": art, "f": fyll, "c": sluten, "p": [[round(x, 1), round(y, 1)] for x, y in pts]}
        if lager is None and d.get("layer"):
            f["l"] = lagernr.setdefault(d["layer"], len(lagernr))
        figurer.append(f)

    visa_rect = fitz.Rect(ox + visa[0] * K_ARK, oy - visa[3] * K_ARK, ox + visa[2] * K_ARK, oy - visa[1] * K_ARK)
    def ror_visa(r):        # inkluderande: en enstaka rak lodrät/vågrät linje har tom rektangel, och Rect.intersects
        return r.x1 >= visa_rect.x0 and r.x0 <= visa_rect.x1 and r.y1 >= visa_rect.y0 and r.y0 <= visa_rect.y1

    for d in ritobj:
        if not ror_visa(d["rect"]):             # (intersects ger alltid falskt för tom rektangel: linjerna föll bort)
            continue
        farg = d.get("color")
        art = "mobel" if lager is not None else "lack" if farg and farg[0] > 0.9 and farg[1] < 0.1 else "bak"
        fyll = bool(d.get("fill")) and "f" in d.get("type", "") and lager is None
        if fyll and d["items"] and all(it[0] == "l" for it in d["items"]):
            # triangulerad rektangel (arkitektens väggfyllningar) -> en rektangel
            r = d["rect"]
            hornen = [(q.x, q.y) for it in d["items"] for q in it[1:]]
            if all((abs(x - r.x0) < .05 or abs(x - r.x1) < .05) and (abs(y - r.y0) < .05 or abs(y - r.y1) < .05)
                   for x, y in hornen):
                a, b = tillmm((r.x0, r.y1)), tillmm((r.x1, r.y0))      # (min x, min y), (max x, max y) i mm
                x0, x1 = max(a[0], box[0]), min(b[0], box[2])
                y0, y1 = max(a[1], box[1]), min(b[1], box[3])
                if x1 - x0 > 1 and y1 - y0 > 1:
                    lagg("vagg", [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], True, True)
                continue
        for pts_pt, sluten in _delvagar(d):
            pts = [tillmm(p) for p in pts_pt]
            if fyll and sluten and len(pts) >= 4 and all(
                    abs(a[0] - b[0]) < 0.5 or abs(a[1] - b[1]) < 0.5 for a, b in zip(pts, pts[1:] + pts[:1])):
                # fylld axelparallell polygon (vägg): klampa koordinaterna till visningsområdet
                kl = [(min(max(x, box[0]), box[2]), min(max(y, box[1]), box[3])) for x, y in pts]
                xs, ys = [p[0] for p in kl], [p[1] for p in kl]
                if max(xs) - min(xs) > 1 and max(ys) - min(ys) > 1:
                    lagg("vagg", kl, True, True)
                continue
            seq = pts + ([pts[0]] if sluten else [])
            bit = []
            for a, b in zip(seq, seq[1:]):
                k = _klipp_segment(a, b, box)
                if k is None:
                    if len(bit) > 1:
                        lagg(art, bit, False)
                    bit = []
                    continue
                if bit and math.dist(bit[-1], k[0]) < 0.05:
                    bit.append(k[1])
                else:
                    if len(bit) > 1:
                        lagg(art, bit, False)
                    bit = [k[0], k[1]]
            if len(bit) > 1:
                lagg(art, bit, False)
    # Text ur underlaget (rumsnamn, mått): bara över 5 pt, annars blir planen full av småtext
    texter = []
    textlager = {}      # tecknets startpunkt -> PDF-lager (get_text ger inte lagret, det gör get_texttrace)
    for sp in (sida.get_texttrace() if lager is None else []):
        if sp.get("layer"):
            for tecken in sp["chars"]:
                textlager[(round(tecken[2][0], 1), round(tecken[2][1], 1))] = sp["layer"]
    for blk in (sida.get_text("dict")["blocks"] if lager is None else []):
        for ln in blk.get("lines", []):
            dx, dy = ln["dir"]
            for sp in ln["spans"]:
                t = sp["text"].strip()
                if not t or sp["size"] < 5.0:
                    continue
                x, y = tillmm(sp["origin"])
                if visa_rect.contains(fitz.Rect(sp["bbox"])):       # hela texten innanför planytan
                    texter.append({"t": t, "x": round(x, 1), "y": round(y, 1), "h": round(sp["size"] / K_ARK, 1),
                                   "r": round(math.degrees(math.atan2(-dy, dx)))})
                    namn = textlager.get((round(sp["origin"][0], 1), round(sp["origin"][1], 1)))
                    if namn:
                        texter[-1]["l"] = lagernr.setdefault(namn, len(lagernr))
    data = {"enhet": "mm", "visa": list(visa), "ark_skala": skala_ark, "kontroll": kontroll, "figurer": figurer,
            "texter": texter, "kalla": Path(pdf_sokvag).name, "forvantat": cfg.get("forvantat", {})}
    if lager is not None:
        data["lager"] = list(lager)
    elif lagernr:
        data["lagernamn"] = sorted(lagernr, key=lagernr.get)
    Path(mal).parent.mkdir(parents=True, exist_ok=True)
    Path(mal).write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return data


def dolj_lager(data, dolda):
    """Bakgrunden utan figurerna och texterna i de PDF-lager som anges (projektfilens dolda_lager).  Filen på disk rörs inte."""
    bort = {i for i, n in enumerate(data.get("lagernamn") or []) if n in set(dolda or ())}
    if not bort:
        return data
    return {**data, "figurer": [f for f in data["figurer"] if f.get("l") not in bort],
            "texter": [t for t in data.get("texter", []) if t.get("l") not in bort]}


INTRANG_PAPPER_MM = 0.1             # så långt får väggytan gå in framför ryggstrecket, mm på papperet
INTRANG_LANGS_PAPPER_MM = 1.0       # minsta gemensamma längd längs väggen
_INTRANG_CACHE = {}
VAGGLUCKA_PAPPER_MM = 2.0
VAGGLUCKA_TOL_PAPPER_MM = 0.2
VAGGLUCKA_SOK_PAPPER_MM = 5.0       # väggen som avses ligger högst så här långt bakom ryggstrecket (sidans radie: 2,0 + 3,0 mm)
VAGGLUCKA_TYPER = ("armatur_vagg", "armatur_vagg_dorr", "nodbel_vagg", "lamputtag_vagg")      # ytmonterade; en ny väggsymbol av det slaget läggs in här
_VAGGALLA_CACHE = {}
VAGG_LANG_MM = 800.0                # underlag utan vägglager: så lång måste en rät linje vara för att räknas (sidans UTTAG_VAGGLANGD)
VAGG_TJOCKLEK_MM = (60.0, 450.0)    # avståndet mellan en väggs två sidor
VAGGLUFT_PAPPER_MM = 0.75           # ledningen hålls så här långt utanför väggytan, mm på papperet
NIVA_MIN_PAPPER = 0.8               # närmare ryggstrecket än så syns inte biten in i uttaget
I_VAGG_PAPPER_MM = 6.0              # så lång bit längs inne i en vägg räknas som ledning i väggen


DORRBLAD_TOL_MM = 3.0               # en dörrbladslinje och dess svängbåge möts, och bågens radie är bladets längd, inom så här många mm


def dorrblad_figurer(figurer):
    """Ids (id()) på de figurer som är ett dörrblad: en rät linje med två punkter vars ena ände är mitten i en cirkelbåge (ett öppet blad med
    sin svängbåge, ritat i arkitektens vägglager). Bladet är ingen väggyta."""
    bagar = {}
    for f in figurer:
        p = f.get("p") or []
        if len(p) >= 5 and not f.get("c"):
            for ände in (p[0], p[-1]):
                bagar.setdefault((round(ände[0] / 4.0), round(ände[1] / 4.0)), []).append(p)
    ut = set()
    for f in figurer:
        p = f.get("p") or []
        if len(p) != 2:
            continue
        for ände, mitt in ((p[0], p[1]), (p[1], p[0])):
            r = math.hypot(ände[0] - mitt[0], ände[1] - mitt[1])
            if r < 300.0:
                continue
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for bage in bagar.get((round(ände[0] / 4.0) + dx, round(ände[1] / 4.0) + dy), []):
                        if (any(math.hypot(q[0] - ände[0], q[1] - ände[1]) <= DORRBLAD_TOL_MM for q in (bage[0], bage[-1]))
                                and all(abs(math.hypot(q[0] - mitt[0], q[1] - mitt[1]) - r) <= DORRBLAD_TOL_MM for q in bage)):
                            ut.add(id(f))
    return ut


def vagglinjer(figurer, lagernamn):
    """Fast inredning och dörrblad (dorrblad_figurer) räknas inte."""
    har_lager = any("vägg" in str(n).lower() for n in lagernamn)
    H, V = [], []
    dorrblad = dorrblad_figurer(figurer)
    for f in figurer:
        if id(f) in dorrblad:
            continue
        li = f.get("l")
        namn = str(lagernamn[li]).lower() if isinstance(li, int) and 0 <= li < len(lagernamn) else ""
        vagg = f.get("k") == "vagg" or "vägg" in namn
        if "inredning" in namn or (not vagg and har_lager):
            continue
        minst = 1.0 if vagg else VAGG_LANG_MM
        p = f.get("p") or []
        for a, b in zip(p, p[1:] + (p[:1] if f.get("c") else [])):
            if abs(a[1] - b[1]) < 1 and abs(a[0] - b[0]) > minst:
                H.append((a[1], min(a[0], b[0]), max(a[0], b[0])))
            elif abs(a[0] - b[0]) < 1 and abs(a[1] - b[1]) > minst:
                V.append((a[0], min(a[1], b[1]), max(a[1], b[1])))
    return H, V


def vaggband(linjer):
    """[(a, b, lo, hi)]: väggens två sidor och den sträcka de har gemensamt. Ligger en tredje linje på samma delning utanför (trappsteg,
    skraffering) är det ingen vägg."""
    L = sorted(linjer)
    lagen = [l[0] for l in L]      # L är sorterad på läget, så en tredje linje på ett visst läge slås upp med bisect i stället för att prövas mot alla
    ut = []
    for i in range(len(L)):
        a, lo, hi = L[i]
        for j in range(i + 1, len(L)):
            b, lo2, hi2 = L[j]
            d = b - a
            if d > VAGG_TJOCKLEK_MM[1]:
                break
            x, y = max(lo, lo2), min(hi, hi2)
            if d < VAGG_TJOCKLEK_MM[0] or y - x <= 50:
                continue
            tredje = False
            for lage in (a - d, b + d):      # marginal 1e-6 utöver 15: kandidaterna är en övermängd som prövas med samma villkor som förut
                for c, l3, h3 in L[bisect.bisect_left(lagen, lage - 15 - 1e-6):bisect.bisect_right(lagen, lage + 15 + 1e-6)]:
                    if min(y, h3) - max(x, l3) > 50 and (abs(c - (a - d)) < 15 or abs(c - (b + d)) < 15):
                        tredje = True
                        break
                if tredje:
                    break
            if tredje:
                continue
            ut.append((a, b, x, y))
    return ut


def _bakgrundens_vaggband():
    """(vågräta väggband, lodräta) ur bakgrunden, räknade en gång per fil."""
    H, V = _bakgrundens_vagglinjer()
    nyckel = _INTRANG_CACHE.get("m") if (H or V) else None
    if nyckel is None:
        return [], []
    if _INTRANG_CACHE.get("bm") != nyckel:
        _INTRANG_CACHE["bm"], _INTRANG_CACHE["band"], _INTRANG_CACHE["niva"] = nyckel, (vaggband(H), vaggband(V)), {}
    return _INTRANG_CACHE["band"]


def _niva_bakom(b, w, s, vaggar):
    """Ledningens avstånd bakom ryggstrecket (mitten b, riktning w mot väggen), mm i plan: ANSL_NIVA_PAPPER, men aldrig in i väggen."""
    niva = ANSL_NIVA_PAPPER * s
    ax = 0 if w[0] else 1
    halv = UTTAG_RYGG_PAPPER * s
    narmast = None
    for lage, lo, hi in vaggar[1 - ax]:
        d = (lage - b[ax]) * w[ax]
        if -0.1 * s < d < niva + VAGGLUFT_PAPPER_MM * s and min(hi, b[1 - ax] + halv) - max(lo, b[1 - ax] - halv) >= s:
            narmast = d if narmast is None else min(narmast, d)
    return niva if narmast is None else min(niva, max(narmast - VAGGLUFT_PAPPER_MM * s, NIVA_MIN_PAPPER * s))


def _langd_i_vagg(band, c, u0, u1):
    """(längd, sidor): hur mycket av biten på läget c, från u0 till u1, som går längs inne i ett väggband, och väggens yttre sidor."""
    traff = [(a, b, lo, hi) for a, b, lo, hi in band if a - 10 < c < b + 10 and min(u1, hi) > max(u0, lo)]
    mest = max((min(u1, hi) - max(u0, lo) for _, _, lo, hi in traff), default=0.0)
    traff = [x for x in traff if min(u1, x[3]) - max(u0, x[2]) >= mest / 2.0]        # en bänkkant längs en bit av väggen räknas inte
    tot, slut = 0.0, -1e18
    for lo, hi in sorted((max(u0, lo), min(u1, hi)) for _, _, lo, hi in traff):
        if hi > slut:
            tot += hi - max(lo, slut)
            slut = hi
    return tot, ((min(a for a, *_ in traff), max(b for _, b, *_ in traff)) if traff else None)


def _punkt_i_vagg(band, p, w):
    """Sant när punkten ligger inne i ett väggband tvärs riktningen w."""
    ax = 0 if w[0] else 1
    return any(a - 10 < p[ax] < b + 10 and lo <= p[1 - ax] <= hi for a, b, lo, hi in band[1 - ax])


def _fria_i_vagg(d):
    """"""
    return [(float(v[0]), float(v[1])) for v in d.get("i_vagg") or []]


def _ar_fri(p, fria):
    return any(abs(p[0] - f[0]) < 1 and abs(p[1] - f[1]) < 1 for f in fria)


def _knackar_ur_vaggen(vag, B, w, niva, band, fria=()):
    """Knäckar skrivna inne i väggen bakom ett uttag eller en väggarmatur flyttas ut till anslutningens djup. Gick biten in dit längs
    väggen läggs ett hörn till, så att den inte blir sned. Punkter i `fria` (`i_vagg`) flyttas inte."""
    djup = lambda p: (p[0] - B[0]) * w[0] + (p[1] - B[1]) * w[1]
    gamla = [djup(p) for p in vag]
    ny = [list(p) for p in vag]
    for k in range(1, len(ny) - 1):
        if niva + 1 < gamla[k] < niva + 600 and _punkt_i_vagg(band, ny[k], w) and not _ar_fri(ny[k], fria):
            ny[k] = [ny[k][0] + w[0] * (niva - gamla[k]), ny[k][1] + w[1] * (niva - gamla[k])]
    ut = [ny[0]]
    for k in range(1, len(ny)):
        a, b = ny[k - 1], ny[k]
        if abs(gamla[k - 1] - gamla[k]) < 1 and abs(djup(a) - djup(b)) >= 1:
            fast, flyttad = (a, b) if k - 1 == 0 or abs(djup(a) - gamla[k - 1]) < 1 else (b, a)
            d = djup(flyttad) - djup(fast)
            ut.append([fast[0] + w[0] * d, fast[1] + w[1] * d])
        ut.append(b)
    return ut


def _bitens_axel(a, b):
    """0 för en lodrät bit (läget är x), 1 för en vågrät, None för en sned."""
    if abs(a[0] - b[0]) < 1 and abs(a[1] - b[1]) > 1:
        return 0
    if abs(a[1] - b[1]) < 1 and abs(a[0] - b[0]) > 1:
        return 1
    return None


def _ur_vaggen(pts, hem, s, band, fria=()):
    """Flyttar de inre bitar som går längs inne i en vägg ut till väggytan, på den sida där ledningen hör hemma. hem = lägen för
    apparaterna i ledningens ändar. Ändbitarna sitter i ett objekt och rörs inte (de syns i vagg_ledning_varningar). En bit mellan två
    punkter i `fria` (`i_vagg` på sträckan) får ligga kvar inne i väggen."""
    pts = [list(p) for p in pts]
    for i in range(1, len(pts) - 2):
        a, b = pts[i], pts[i + 1]
        ax = _bitens_axel(a, b)
        if ax is None or (fria and _ar_fri(a, fria) and _ar_fri(b, fria)):
            continue
        u0, u1 = sorted((a[1 - ax], b[1 - ax]))
        langd, sidor = _langd_i_vagg(band[1 - ax], a[ax], u0, u1)
        if langd < I_VAGG_PAPPER_MM * s:
            continue
        utanfor = [p[ax] for p in list(hem) + [pts[i - 1], pts[i + 2]] if not sidor[0] - 10 < p[ax] < sidor[1] + 10]
        if not utanfor:
            continue
        luft = VAGGLUFT_PAPPER_MM * s
        nytt = sidor[0] - luft if utanfor[0] < sidor[0] else sidor[1] + luft
        gammalt = a[ax]
        for j, g in ((i, i - 1), (i + 1, i + 2)):          # grannbitarna hålls vinkelräta eller 45 grader
            d_ax, d_t = pts[g][ax] - gammalt, pts[g][1 - ax] - pts[j][1 - ax]
            pts[j][ax] = nytt
            if abs(d_t) >= 1 and abs(abs(d_ax) - abs(d_t)) < 2 and 0 < g < len(pts) - 1:
                pts[g][1 - ax] = pts[j][1 - ax] + math.copysign(abs(pts[g][ax] - nytt), d_t)
    return _utan_sporrar(pts)


def vagg_ledning_varningar(pl):
    """En varning per grupp vars enkla ledning går längs inne i en vägg."""
    if not (pl.get("meta") or {}).get("dragning") or not dragning_ritas(pl):
        return []
    s, band = _rits(pl), _bakgrundens_vaggband()
    fria = [f for rad in pl["meta"]["dragning"].values() for st in rad for f in _fria_i_vagg(st)]
    sagt = {}
    for d in ledningsdelar(pl):
        if d.get("antal", 1) > 1:
            continue
        for a, b in zip(d["pts"], d["pts"][1:]):
            ax = _bitens_axel(a, b)
            if ax is None:
                continue
            if fria and _ar_fri(a, fria) and _ar_fri(b, fria):
                continue
            u0, u1 = sorted((a[1 - ax], b[1 - ax]))
            langd = _langd_i_vagg(band[1 - ax], a[ax], u0, u1)[0]
            if langd >= I_VAGG_PAPPER_MM * s:
                sagt.setdefault(d["grupper"][0], (langd, a))
    return [f"Ledning i vägg: grupp {g} går {L:.0f} mm längs inne i en vägg vid {a[0]:.0f}, {a[1]:.0f}. Dra den på den sida den ska sitta."
            for g, (L, a) in sorted(sagt.items(), key=lambda x: _nat(x[0]))]


def _bakgrundens_vagglinjer():
    try:
        if not BAKGRUND_FIL.is_file():
            return [], []
        nyckel = (str(BAKGRUND_FIL), BAKGRUND_FIL.stat().st_mtime_ns)
        if _INTRANG_CACHE.get("m") != nyckel:
            bak = json.loads(BAKGRUND_FIL.read_text(encoding="utf-8"))
            _INTRANG_CACHE["m"], _INTRANG_CACHE["v"] = nyckel, vagglinjer(bak.get("figurer", []), bak.get("lagernamn") or [])
        return _INTRANG_CACHE["v"]
    except (OSError, ValueError, AttributeError):
        return [], []


def vagg_intrang(pl, s, vaggar):
    """[(objekt, djup mm)] för väggmonterade symboler (mot_vagg) där en väggyta går genom kroppen framför ryggstrecket, alltså symbolen är
    inskjuten i väggen. vaggar = (H, V) ur vagglinjer."""
    karta, ut = _symbolkarta(), []
    for o in pl.get("objekt", []):
        if o.get("dold") or float(o.get("rot") or 0) % 90:
            continue
        r = _ryggfast(o, karta, s)
        if not r:
            continue
        b, _, w, _t = r
        ax = 0 if w[0] else 1                                   # axeln tvärs väggen
        halv = UTTAG_RYGG_PAPPER * s
        djup = 0.0
        for lage, lo, hi in vaggar[1 - ax]:                     # vaggar[0] är vågräta (y), vaggar[1] lodräta (x)
            d = (b[ax] - lage) * w[ax]                          # hur långt framför ryggstrecket, mot rummet, väggytan ligger
            if INTRANG_PAPPER_MM * s < d < 2 * halv and min(hi, b[1 - ax] + halv) - max(lo, b[1 - ax] - halv) >= INTRANG_LANGS_PAPPER_MM * s:
                djup = max(djup, d)
        if djup:
            ut.append((o, djup))
    return ut


def vagg_intrang_varningar(pl):
    """En varning per väggmonterad symbol som är inskjuten i en vägg."""
    s = float(pl.get("ritningsskala", CFG["ritningsskala"]))
    sn = {x["id"]: x["namn"] for x in symboler()}
    return [f"Symbol i vägg: {sn.get(o['typ'], o['typ'])} {o.get('id') or ''} går {d:.0f} mm in i en vägg vid ({o['x']:.0f}, {o['y']:.0f}). "
            "Ryggstrecket ska ligga mot väggytan." for o, d in vagg_intrang(pl, s, _bakgrundens_vagglinjer())]


def _bakgrundens_langa_linjer():
    """(H, V): alla raka vågräta och lodräta linjer i underlaget som är minst VAGG_LANG_MM långa, på vilket lager som helst (sidans vaggSeg).
    Reserv för luften där inget vägglager har någon yta, till exempel i en dörröppning."""
    try:
        if not BAKGRUND_FIL.is_file():
            return [], []
        nyckel = (str(BAKGRUND_FIL), BAKGRUND_FIL.stat().st_mtime_ns)
        if _VAGGALLA_CACHE.get("m") != nyckel:
            bak = json.loads(BAKGRUND_FIL.read_text(encoding="utf-8"))
            H, V = [], []
            for f in bak.get("figurer", []):
                p = f.get("p") or []
                for a, b in zip(p, p[1:] + (p[:1] if f.get("c") and len(p) > 2 else [])):
                    if abs(a[1] - b[1]) < 0.5 and abs(a[0] - b[0]) >= VAGG_LANG_MM:
                        H.append((a[1], min(a[0], b[0]), max(a[0], b[0])))
                    elif abs(a[0] - b[0]) < 0.5 and abs(a[1] - b[1]) >= VAGG_LANG_MM:
                        V.append((a[0], min(a[1], b[1]), max(a[1], b[1])))
            _VAGGALLA_CACHE.clear()
            _VAGGALLA_CACHE.update({"m": nyckel, "v": (H, V)})
        return _VAGGALLA_CACHE["v"]
    except (OSError, ValueError, AttributeError):
        return [], []


def vagg_luft(o, s, linjer):
    """Avståndet i mm från ryggstrecket till väggytan bakom en väggsymbol, eller None när ingen vägg finns inom VAGGLUCKA_SOK_PAPPER_MM. `linjer`
    är en lista med (H, V) i turordning: första listan som har en yta bakom symbolen avgör (väggytorna, sedan underlagets långa linjer)."""
    if (o.get("dold") or o.get("bef") or o.get("pts") or float(o.get("rot") or 0) % 90
            or not (_symbolkarta().get(o.get("typ")) or {}).get("mot_vagg")):
        return None
    w = _RIKT_VAGG[round(float(o.get("rot") or 0) / 90.0) % 4]
    b = (o["x"] + w[0] * UTTAG_RYGG_PAPPER * s, o["y"] + w[1] * UTTAG_RYGG_PAPPER * s)
    ax = 0 if w[0] else 1                                       # axeln tvärs väggen
    for hv in linjer:
        narmast = None
        for lage, lo, hi in hv[1 - ax]:                         # hv[0] är vågräta (y), hv[1] lodräta (x)
            d = (lage - b[ax]) * w[ax]                          # hur långt bakom ryggstrecket ytan ligger
            if -0.5 <= d <= VAGGLUCKA_SOK_PAPPER_MM * s and lo - 1 <= b[1 - ax] <= hi + 1 and (narmast is None or d < narmast):
                narmast = max(d, 0.0)
        if narmast is not None:
            return narmast
    return None


def vagg_luft_plats(o, luft, mal):
    """Objektets x och y när luften är `mal` mm i stället för `luft`: flyttad vinkelrätt ut från väggen."""
    w = _RIKT_VAGG[round(float(o.get("rot") or 0) / 90.0) % 4]
    return o["x"] - w[0] * (mal - luft), o["y"] - w[1] * (mal - luft)


def vagg_luft_varningar(pl):
    """En varning per väggarmatur eller lamputtag vars luft mellan ryggstrecket och väggytan avviker från VAGGLUCKA_PAPPER_MM (som uttagen).
     Ett objekt med `luft_mm` har den luften medvetet
    (trångt intill, till exempel en korridor där tjockisen går tätt bredvid) och prövas mot den i stället; skälet står i projektets LOGG."""
    s = float(pl.get("ritningsskala", CFG["ritningsskala"]))
    mal_std, tol = VAGGLUCKA_PAPPER_MM * s, VAGGLUCKA_TOL_PAPPER_MM * s
    linjer = [_bakgrundens_vagglinjer(), _bakgrundens_langa_linjer()]
    sn = {x["id"]: x["namn"] for x in symboler()}
    ut = []
    for o in pl.get("objekt", []):
        if o.get("typ") not in VAGGLUCKA_TYPER or o.get("last"):
            continue
        d = vagg_luft(o, s, linjer)
        mal = float(o["luft_mm"]) if o.get("luft_mm") is not None else mal_std
        if d is None or abs(d - mal) <= tol:
            continue
        nx, ny = vagg_luft_plats(o, d, mal)
        ut.append(f"Luft mot vägg: {sn.get(o['typ'], o['typ'])} {o.get('id') or ''} har {d:.0f} mm mellan ryggstrecket och väggytan vid "
                  f"({o['x']:.0f}, {o['y']:.0f}); {'objektet har' if o.get('luft_mm') is not None else 'väggsymboler har'} {mal:.0f} mm{'' if o.get('luft_mm') is not None else ', som uttagen'}. Flytta till ({nx:.0f}, {ny:.0f}).")
    return ut


RUND_VAGG_TYPER = ("dosa", "tomdosa", "rorutlopp_kraft", "rorutlopp_vagg")    # runda symboler som ska ha luft mot väggytan; en ny rund symbol läggs in här
RUND_VAGGLUCKA_MIN_PAPPER_MM = 0.4     # minsta fria mått mellan cirkelkanten och väggytan, mm på papperet (20 mm vid 1:50)
RUND_VAGGLUCKA_MAL_PAPPER_MM = 0.8     # måttet som varningen föreslår och som flytten ger (40 mm vid 1:50)
RUND_VAGG_SOK_PAPPER_MM = 3.0          # väggytan som avses ligger högst så här långt från cirkelkanten


def _rund_radie(typ):
    """Cirkelns radie i mm på papperet för en rund symbol, ur symbolens `ring` eller första fyllda cirkel (`cf`), annars None."""
    k = _symbolkarta().get(typ) or {}
    if k.get("ring"):
        return float(k["ring"])
    for g in k.get("geom") or []:
        if g and g[0] in ("cf", "c") and len(g) >= 4:
            return float(g[3])
    return None


def rund_vagg_luft(x, y, r, linjer, sok):
    """(fritt mått mm från cirkelkanten till närmaste väggyta, riktningen bort från ytan som (dx, dy)), eller (None, None) när ingen yta ligger inom
    `sok` mm från cirkelkanten (RUND_VAGG_SOK_PAPPER_MM · skalan). `linjer` är en lista med (H, V); första listan som har en yta intill cirkeln avgör.
    Ett negativt mått är att cirkeln går över ytan."""
    for H, V in linjer:
        best = None
        for lage, lo, hi in H:
            if lo - r <= x <= hi + r:
                d = y - lage
                if best is None or abs(d) < abs(best[0]):
                    best = (d, (0, 1 if d >= 0 else -1))
        for lage, lo, hi in V:
            if lo - r <= y <= hi + r:
                d = x - lage
                if best is None or abs(d) < abs(best[0]):
                    best = (d, (1 if d >= 0 else -1, 0))
        if best is not None and abs(best[0]) - r <= sok:
            return abs(best[0]) - r, best[1]
    return None, None


def rund_vagg_varningar(pl):
    """Varningen
    anger flytten till RUND_VAGGLUCKA_MAL_PAPPER_MM, vinkelrätt ut från väggen, om det finns plats. Objekt med `last` hoppas över."""
    s = float(pl.get("ritningsskala", CFG["ritningsskala"]))
    linjer = [_bakgrundens_vagglinjer()]      # bara väggytorna: underlagets övriga långa linjer (möbler, mittlinjer) är ingen vägg för en dosa
    sn = {x["id"]: x["namn"] for x in symboler()}
    ut = []
    for o in pl.get("objekt", []):
        if o.get("typ") not in RUND_VAGG_TYPER or o.get("dold") or o.get("bef") or o.get("last"):
            continue
        rp = _rund_radie(o["typ"])
        if rp is None:
            continue
        r = rp * s
        f, rikt = rund_vagg_luft(o["x"], o["y"], r, linjer, RUND_VAGG_SOK_PAPPER_MM * s)
        if f is None or f >= RUND_VAGGLUCKA_MIN_PAPPER_MM * s:
            continue
        flytt = RUND_VAGGLUCKA_MAL_PAPPER_MM * s - f
        nx, ny = o["x"] + rikt[0] * flytt, o["y"] + rikt[1] * flytt
        f2, _ = rund_vagg_luft(nx, ny, r, linjer, RUND_VAGG_SOK_PAPPER_MM * s)
        mal = f"{RUND_VAGGLUCKA_MIN_PAPPER_MM * s:.0f} mm"
        ut.append(f"Luft mot vägg: {sn.get(o['typ'], o['typ'])} {o.get('id') or ''} "
                  + (f"går {-f:.0f} mm över väggytan" if f < 0 else f"har {f:.0f} mm mellan cirkelkanten och väggytan")
                  + f" vid ({o['x']:.0f}, {o['y']:.0f}); runda symboler hålls minst {mal} från väggytan."
                  + (f" Flytta till ({nx:.0f}, {ny:.0f})." if f2 is None or f2 >= RUND_VAGGLUCKA_MIN_PAPPER_MM * s else ""))
    return ut


NODLJUS_KEDJA_TYPER = ("nodbel", "nodbel_vagg", "skylt")      # nödljus och utrymningsskyltar; en ny typ av det slaget läggs in här
NODLJUS_KEDJA_MAX = 2                                         # så många matas genom varandra; fler ska ha en dosa och en gren var


def nodljuskedja_varningar(pl):
    """Varningen ändrar ingenting; dragningen läggs om för hand med en dosa och en gren till var och en.
     Grupper med egen dragning prövas bara av sina egna sträckor."""
    egna = (pl.get("meta") or {}).get("dragning") or {}
    objekt = {o.get("id"): o for o in pl.get("objekt", []) if o.get("id")}
    ut = []
    for g, lista in egna.items():
        grann = {}
        for d in lista:
            a, b = objekt.get(d.get("fran")), objekt.get(d.get("till"))
            if a and b and a.get("typ") in NODLJUS_KEDJA_TYPER and b.get("typ") in NODLJUS_KEDJA_TYPER:
                grann.setdefault(d["fran"], set()).add(d["till"])
                grann.setdefault(d["till"], set()).add(d["fran"])
        sedda = set()
        for start in sorted(grann):
            if start in sedda:
                continue
            rad, kvar = [], [start]
            while kvar:
                k = kvar.pop()
                if k not in sedda:
                    sedda.add(k)
                    rad.append(k)
                    kvar += sorted(grann[k])
            if len(rad) > NODLJUS_KEDJA_MAX:
                rad.sort(key=_nat)
                o = objekt[rad[0]]
                ut.append(f"Nödljus i rad: grupp {g} matar {', '.join(rad)} genom varandra utan dosa vid ({o['x']:.0f}, {o['y']:.0f}); "
                          "lägg en dosa på ledningen och en gren till var och en.")
    try:
        kedjor = _kedjor(pl)
    except Exception:
        kedjor = {}
    for g, k in sorted(kedjor.items()):
        if k.get("egen"):
            continue
        rad = []
        for n in list(k.get("noder") or []) + [None]:
            if n is not None and n.get("typ") in NODLJUS_KEDJA_TYPER:
                rad.append(n)
                continue
            if len(rad) > NODLJUS_KEDJA_MAX:
                ider = sorted((str(o.get("id") or "?") for o in rad), key=_nat)
                ut.append(f"Nödljus i rad: grupp {g} matar {', '.join(ider)} efter varandra i den automatiska kedjan utan dosa vid ({rad[0]['x']:.0f}, {rad[0]['y']:.0f}); "
                          "lägg en dosa på ledningen och en gren till var och en.")
            rad = []
    return ut


def las_bakgrund():
    if CFG.get("_id") == "_tomt":
        return {"figurer": [], "texter": [], "visa": [0, 0, 10000, 7000], "kontroll": {}}
    if not BAKGRUND_FIL.exists():
        bygg_bakgrund()
    data = json.loads(BAKGRUND_FIL.read_text(encoding="utf-8"))
    dolda = CFG.get("dolda_lager")
    if dolda and "lagernamn" not in data and CFG.get("origo") != "dwg" and not CFG.get("_underlag"):
        data = bygg_bakgrund()      # byggd före 2026-12-13, utan lagernamn
    return dolj_lager(data, dolda)


def las_mobler():
    """Projektfilens mobler_pdf är arkitektens plan med möblering (samma ark, skala och origo som planen) och
    mobler_lager de PDF-lager som är möbler (standard MOBLER_LAGER). Lagret byggs till mobler.json i arbetsmappen och byggs om när PDF:en är
    nyare eller lagren ändrats.  Lagret visas bara i Elplans skärmbild, aldrig i exporterade PDF, DXF eller IFC."""
    pdf = CFG.get("mobler_pdf")
    if not pdf:
        return {"figurer": []}
    fil = Path(pdf)
    if not fil.is_file():
        return {"figurer": [], "fel": f"Möbleringsritningen finns inte: {fil}"}
    lager = list(CFG.get("mobler_lager") or MOBLER_LAGER)
    try:
        data = json.loads(MOBLER_FIL.read_text(encoding="utf-8")) if MOBLER_FIL.is_file() else None
    except (OSError, ValueError):
        data = None
    if data is None or data.get("lager") != lager or MOBLER_FIL.stat().st_mtime < fil.stat().st_mtime:
        try:
            data = bygg_bakgrund(pdf_sokvag=fil, mal=MOBLER_FIL, lager=tuple(lager))
        except Exception as e:      # en trasig eller felaktig PDF får inte stoppa OpenElplan: planen laddas, lagret saknas och felet visas
            return {"figurer": [], "fel": f"Möbleringen kunde inte läsas: {e}"}
    return data


STANDARDHOJDER_MM = {"brytare": 1000, "vaxelbrytare": 1000, "trappbrytare": 1000, "dimmer": 1000, "tryckknapp": 1000, "tryckknapp4": 1000,
                     "termostat": 1000, "golvgivare": 0, "central": 2000, "telestativ": 2000, "gateway": 1500, "insamlingsenhet_imd": 1500,
                     "tempgivare_imd": 1500, "armatur_vagg": 1700}


def tom_placering():
    return {"projekt": (CFG["projektnr"] + " " + CFG["namn"]).strip(), "ritningsskala": CFG["ritningsskala"],
            "objekt": [], "grupper": {},
            "meta": {"ritad_av": firma.NAMN, "status": "Preliminär",
                     "datum": datetime.date.today().isoformat(), "hojder": dict(STANDARDHOJDER_MM),
                     "hojdregler": True, "regelverk": True}}      # hojdregler: punkterna med "standard" i rumschecklistor.json sätter höjden (standardregel_hojd); en placering som redan finns saknar flaggan


NY_PLACERING_ENLINJE = {"pus_standard": True, "oss_standard": True}


def ny_placering():
    pl = tom_placering()
    pl["meta"]["enlinje"] = dict(NY_PLACERING_ENLINJE)
    return pl


def stada_placering(pl, namn="placering.json"):
    """En handredigerad fil: saknade fält och null blir tomma. Det som inte går att rita stoppas med ett begripligt fel, så att
    ingen export eller sparning går vidare på halva innehållet."""
    if not isinstance(pl, dict):
        raise ValueError(f"{namn} ska börja med {{ och sluta med }}")
    for nyckel, typ in (("objekt", list), ("grupper", dict), ("meta", dict)):
        if nyckel not in pl and nyckel != "objekt":
            continue
        if pl.get(nyckel) is None:
            pl[nyckel] = typ()
        elif not isinstance(pl[nyckel], typ):
            raise ValueError(f"{namn}: «{nyckel}» har fel form")
    for nyckel in [k for k, v in pl.get("meta", {}).items() if v is None]:
        del pl["meta"][nyckel]
    for i, o in enumerate(pl["objekt"], 1):
        if not isinstance(o, dict) or not (o.get("pts") or all(isinstance(o.get(k), (int, float)) for k in ("x", "y"))):
            raise ValueError(f"{namn}: objekt {i} ({o.get('typ') if isinstance(o, dict) else o}) saknar x och y i mm")
        if "rot" in o and o["rot"] is None:
            del o["rot"]
    return pl


def _andligt_tal(v):
    return isinstance(v, (int, float)) and math.isfinite(v)


def _punkt(p):
    return isinstance(p, (list, tuple)) and len(p) >= 2 and _andligt_tal(p[0]) and _andligt_tal(p[1])


def kontrollera_fore_sparning(pl):
    """Allt som sparas prövas först: ett trasigt värde i filen låser projektet (2027-01-01: text i x gick att spara, sedan gick
    projektet inte att öppna, kontrollera eller exportera). Strängare än läsningen, så att gamla filer fortfarande öppnas."""
    stada_placering(pl, "Sparningen stoppades: placeringen")
    for i, o in enumerate(pl["objekt"], 1):
        pts = o.get("pts")
        if pts:
            ok = isinstance(pts, list) and all(_punkt(p) for p in pts)
        else:
            ok = _andligt_tal(o.get("x")) and _andligt_tal(o.get("y"))
        if not ok:
            raise ValueError(f"Sparningen stoppades: objekt {i} ({o.get('typ')}) har ett läge som inte är tal i mm")
    for g, info in (pl.get("grupper") or {}).items():
        if not isinstance(info, dict):
            raise ValueError(f"Sparningen stoppades: grupp {g} ska skrivas inom {{}}")
    rum = (pl.get("meta") or {}).get("rum")
    if rum is not None and not isinstance(rum, list):
        raise ValueError("Sparningen stoppades: meta.rum ska vara en lista")
    for r in rum or []:
        k = r.get("kontur") if isinstance(r, dict) else None
        if not (isinstance(k, list) and len(k) == 4 and all(_andligt_tal(v) for v in k)):
            raise ValueError(f"Sparningen stoppades: rum ska ha kontur [x0, y0, x1, y1]: {r}")


def las_placering():
    till_databas()      # en direktändring i filen (skript, AI) noteras
    if PLACERING_FIL.exists():
        try:
            pl = json.loads(PLACERING_FIL.read_text(encoding="utf-8"))
        except ValueError as e:
            raise ValueError(f"{PLACERING_FIL.name} går inte att läsa ({e}). Med databas: lägg tillbaka en version med "
                             "--historik och --aterstall NR")
        pl = stada_placering(pl, PLACERING_FIL.name)
        tilldela_uid(pl)      # sidan och ångringens ögonblicksbilder ska ha nycklarna från början
        return pl
    return ny_placering()


# ----------------------------------------------------------------- objekt-id och rum
# Varje nytt objekt med symbol (och varje kabelstege) har ett id: symbolens typbeteckning ur BIP-koderna plus löpnummer,
# till exempel EA201-07. Samma regel finns i index.html (tilldelaId); båda måste ge samma resultat.
BIP_UTAN_SYMBOL = {"kabelstege": "UB201", "armranna": "UB801", "kraftkabel": "WD201", "fiberkabel": "WH101", "nodsignalkabel": "NSL", "givarror": "GR", "teleror": "TR", "tomror": "TOR", "busskabel": "MBK", "datakabel": "DK", "ledlist": "LL"}
KABELLINJER = {"kraftkabel": "E-KRAFT", "fiberkabel": "E-TELE", "nodsignalkabel": "E-TELE", "givarror": "E-KRAFT", "teleror": "E-TELE", "tomror": "E-KRAFT", "busskabel": "E-TELE", "datakabel": "E-TELE", "ledlist": "E-BELYSNING"}


def id_prefix(typ, syms):
    """Prefix för objektets id, eller None när typen inte får id (text, markrör). Symbolens id_prefix går före BIP-koden
    (tryckknappen heter TK utan att TK är en BIP-kod)."""
    if typ in BIP_UTAN_SYMBOL:
        return BIP_UTAN_SYMBOL[typ]
    s = syms.get(typ)
    if not s:
        return None
    return s.get("id_prefix") or s.get("bip") or typ.upper()


def id_sep(typ, syms):
    """"""
    s = syms.get(typ)
    return s["id_sep"] if s and isinstance(s.get("id_sep"), str) else "-"


def tilldela_id(pl):
    """Ger objekt som saknar id ett id, och numrerar om dubbletter (första förekomsten behåller sitt, de senare får nya).
    Ett id som inte längre passar objektets typ (typen byttes) får också ett nytt. Räknaren ligger i meta.id_nasta, per prefix,
    och går aldrig tillbaka: ett nummer som delats ut används inte igen, inte ens när objektet raderats. Befintliga objekt (bef)
    får inget id. Idempotent. Returnerar antalet objekt som fick nytt id."""
    syms = {s["id"]: s for s in symboler()}
    nasta = pl.setdefault("meta", {}).setdefault("id_nasta", {})
    anvanda, behov, hogsta = set(), [], {}
    for o in pl.get("objekt", []):
        if o.get("bef"):
            continue
        p = id_prefix(o.get("typ"), syms)
        if p is None:
            continue
        i = o.get("id")
        q = id_sep(o.get("typ"), syms)
        m = re.fullmatch(re.escape(p) + re.escape(q) + r"(\d+)", i) if isinstance(i, str) else None
        if m and i not in anvanda:
            anvanda.add(i)
            hogsta[p] = max(hogsta.get(p, 0), int(m.group(1)))
        else:
            behov.append((o, p, q))
    byt = {}
    for o, p, q in behov:
        n = max(nasta.get(p, 1), hogsta.get(p, 0) + 1)
        gl = o.get("id")
        o["id"] = f"{p}{q}{n:02d}"
        hogsta[p] = n
        if isinstance(gl, str) and gl.strip() and gl not in anvanda:      # id:t byttes för att typens prefix ändrats: det som pekar på det följer med
            byt[gl] = o["id"]
    if byt:
        for o in pl.get("objekt", []):
            styr = (o.get("egenskaper") or {}).get("styr")          # brytarens Styr pekar på lampans id
            if styr:
                o["egenskaper"]["styr"] = ",".join(byt.get(i.strip(), i.strip()) for i in str(styr).split(","))
            if str(o.get("matas_fran") or "").strip() in byt:
                o["matas_fran"] = byt[str(o["matas_fran"]).strip()]
        for g in (pl.get("grupper") or {}).values():
            if isinstance(g, dict) and g.get("central") in byt:
                g["central"] = byt[g["central"]]
        for strackor in ((pl.get("meta") or {}).get("dragning") or {}).values():
            for d in strackor:
                d.update({k: byt[d[k]] for k in ("fran", "till") if d.get(k) in byt})
                if d.get("genom"):
                    d["genom"] = [byt.get(i, i) for i in d["genom"]]
    for p, n in hogsta.items():
        nasta[p] = max(nasta.get(p, 1), n + 1)
    tilldela_uid(pl)
    return len(behov)


def tilldela_uid(pl):
    """Varje objekt får en dold fast nyckel (uid) som aldrig visas och aldrig ändras. Namnet (id) kan bytas, av typbyte eller dubblett;
    nyckeln säger att det är samma sak. Första nyckeln är objektets eget id, samma regel som på sidan (tilldelaUid), så att en fil
    utan nycklar ger samma nyckel överallt. Är den upptagen, eller saknas id, räknas den ur objektet."""
    tagna, utan = set(), []
    for i, o in enumerate(pl.get("objekt", [])):
        u = o.get("uid")
        if isinstance(u, str) and u and u not in tagna:
            tagna.add(u)
        else:
            utan.append((i, o))
    for i, o in utan:
        u, k = o.get("id"), 0
        while not isinstance(u, str) or not u or u in tagna:
            u = hashlib.sha1(f"{o.get('id')}|{o.get('typ')}|{o.get('x')}|{o.get('y')}|{o.get('pts')}|{i}|{k}".encode()).hexdigest()[:10]
            k += 1
        o["uid"] = u
        tagna.add(u)


def rum_for(pl, x, y):
    """Rummet som punkten (mm) ligger i, ur meta.rum = [{namn, kontur: [x0, y0, x1, y1]}] (samma kontur som generatorns rum).
    Flera rektanglar med samma namn bildar ett vinklat rum. Kanten räknas som innanför; ligger punkten i flera rektanglar
    gäller den minsta. Utanför alla rektanglar: tom sträng. Närmaste rum gissas aldrig."""
    r = rum_post(pl, x, y)
    return str(r.get("namn", "")) if r else ""


def rum_post(pl, x, y):
    """Posten i meta.rum som punkten (mm) ligger i (samma regel som rum_for: den minsta rektangeln), eller None."""
    bast = None
    for r in (pl.get("meta") or {}).get("rum") or []:
        x0, y0, x1, y1 = r["kontur"]
        if min(x0, x1) <= x <= max(x0, x1) and min(y0, y1) <= y <= max(y0, y1):
            yta = abs(x1 - x0) * abs(y1 - y0)
            if bast is None or yta < bast[0]:
                bast = (yta, r)
    return bast[1] if bast else None


OBJEKT_UTAN_SYMBOL = {"text", "markror"} | set(BIP_UTAN_SYMBOL)


def okanda_typer(pl):
    """Varningar för objekt vars typ inte finns bland symbolerna: de ritas inte och räknas inte."""
    kanda = {s["id"] for s in symboler()} | OBJEKT_UTAN_SYMBOL
    fel = Counter(str(o.get("typ")) for o in pl.get("objekt", []) if o.get("typ") not in kanda)
    return [f"Okänd typ «{t}» på {n} objekt: de ritas inte. Giltiga typer: --symboler." for t, n in sorted(fel.items())]


def lagg_in(pl, ny):
    """Lägger rum, objekt och grupper ur en JSON-fil till placeringen. Fel typ eller saknade fält stoppar allt."""
    if not isinstance(ny, dict):
        raise ValueError("filen ska vara {\"rum\": [...], \"objekt\": [...], \"grupper\": {...}}")
    kanda = {s["id"] for s in symboler()} | OBJEKT_UTAN_SYMBOL
    for nyckel, typ in (("rum", list), ("objekt", list), ("grupper", dict)):
        if ny.get(nyckel) is not None and not isinstance(ny[nyckel], typ):
            raise ValueError(f"«{nyckel}» har fel form: filen ska vara {{\"rum\": [...], \"objekt\": [...], \"grupper\": {{...}}}}")
    if not all(isinstance(x, dict) for x in [*(ny.get("rum") or []), *(ny.get("objekt") or []), *(ny.get("grupper") or {}).values()]):
        raise ValueError("varje rum, objekt och grupp ska skrivas inom {}")
    for r in ny.get("rum") or []:
        k = r.get("kontur")
        if not r.get("namn") or not (isinstance(k, list) and len(k) == 4 and all(isinstance(v, (int, float)) for v in k)):
            raise ValueError(f"rum ska ha namn och kontur [x0, y0, x1, y1]: {r}")
    for o in ny.get("objekt") or []:
        if o.get("typ") not in kanda:
            raise ValueError(f"okänd typ «{o.get('typ')}», se --symboler")
        if not o.get("pts") and not all(isinstance(o.get(k), (int, float)) for k in ("x", "y")):
            raise ValueError(f"objekt ska ha x och y i mm: {o}")
    namn = {r.get("namn") for r in ny.get("rum") or []}
    meta = pl.setdefault("meta", {})
    if namn:
        ersatta = sorted({r.get("namn") for r in meta.get("rum") or [] if r.get("namn") in namn})
        if ersatta:
            print(f"Ersatte rum med samma namn: {', '.join(ersatta)}. Två olika rum ska ha olika namn.")
        meta["rum"] = [r for r in meta.get("rum") or [] if r.get("namn") not in namn] + ny["rum"]
    pl.setdefault("objekt", []).extend(dict(o, rot=o.get("rot", 0)) for o in ny.get("objekt") or [])
    pl.setdefault("grupper", {}).update(ny.get("grupper") or {})
    return len(namn), len(ny.get("objekt") or [])


# ----------------------------------------------------------------- databasen (valfri): historik och frågor, filen är arbetskopian
DATABAS = None
_VEM = threading.local()      # vem som sparar: sätts per förfrågan i servern, annars är det ett kommando
_DB_SEDD = {}                 # placeringsfil -> ändringstid som redan står i databasen


def oppna_databas(sokvag):
    global DATABAS
    import lagring
    DATABAS = lagring.oppna(sokvag)


def db_nyckel():
    """Projektets id i databasen: det ständiga id:t i projekt_id.txt. En kopierad mapp får ett eget, så att historiken inte blandas."""
    pid = kodkopplingar.projekt_id(sys.modules[__name__], skapa=True)
    gammal = DATABAS.mapp(pid)
    if gammal and Path(gammal) != MODELL:
        fil = Path(gammal) / "projekt_id.txt"
        if fil.exists() and fil.read_text(encoding="utf-8").strip() == pid:
            PLACERING_FIL.with_name("projekt_id.txt").unlink()
            pid = kodkopplingar.projekt_id(sys.modules[__name__], skapa=True)
    return pid


def till_databas(vem=None):
    """Skriver filens innehåll till databasen om det är nytt. Ett fel här får aldrig stoppa ritandet."""
    if DATABAS is None or CFG.get("_id") == "_tomt" or not PLACERING_FIL.exists():
        return
    with _SPARA_LAS:
        try:
            m = mtime()
            if _DB_SEDD.get(PLACERING_FIL) == m and vem is None:
                return
            pl = json.loads(PLACERING_FIL.read_text(encoding="utf-8"))
            DATABAS.spara(db_nyckel(), pl, vem or "ändrat i filen", CFG.get("namn", ""), MODELL)
            _DB_SEDD[PLACERING_FIL] = m
        except Exception as e:      # noqa: BLE001
            print(f"Varning: ritningen kom inte in i databasen ({e})", file=sys.stderr, flush=True)


def historik(antal=100):
    till_databas()
    return DATABAS.historik(db_nyckel(), antal) if DATABAS else []


def aterstall(nr):
    """Lägger tillbaka ritningen så som den var i version nr. Det som fanns före ligger kvar i historiken."""
    if DATABAS is None:
        raise ValueError("Ingen databas är kopplad (starta med --databas)")
    with skrivlas():
        trasig = False
        try:
            json.loads(PLACERING_FIL.read_text(encoding="utf-8"))
        except FileNotFoundError:
            pass
        except ValueError:
            trasig = True
        if not trasig:
            till_databas()
        data = DATABAS.las(db_nyckel(), nr)
        if data is None:
            raise ValueError(f"Version {nr} finns inte")
        if trasig:      # den oläsliga filen sparas för felsökning
            ersatt_fil(PLACERING_FIL, PLACERING_FIL.with_name(f"placering.trasig-{time.strftime('%Y%m%d-%H%M%S')}.json"))
            nu = {}
        else:
            nu = las_placering()
        nasta = (nu.get("meta") or {}).get("id_nasta") or {}
        for k, v in nasta.items():      # ett utdelat nummer används inte igen
            d = data.setdefault("meta", {}).setdefault("id_nasta", {})
            d[k] = max(v, d.get(k, 0))
        spara_placering(data)
        return nu, data


def mangder():
    """Antal per symbol och projekt, över alla projekt i databasen."""
    till_databas()
    namn = {s["id"]: s.get("namn", s["id"]) for s in symboler()}
    return [{**m, "namn": namn.get(m["typ"], m["typ"])} for m in DATABAS.mangder()] if DATABAS else []


def behall_kabellas(data):
    """Det som bundits försvinner inte vid en sparning: Ctrl+Z, en återställd version eller en gammal sida saknar det, och då förs
    det över från filen på disken. Samma sak för objektens fasta nyckel."""
    try:
        disk = json.loads(PLACERING_FIL.read_text(encoding="utf-8"))
        meta = disk.get("meta") or {}
        uid = {o["id"]: o["uid"] for o in disk.get("objekt", []) if o.get("id") and o.get("uid")}
    except (OSError, ValueError, AttributeError, TypeError):
        return
    for o in data.get("objekt", []):
        if not o.get("uid") and o.get("id") in uid:
            o["uid"] = uid[o["id"]]
    for p, n in (meta.get("id_nasta") or {}).items():      # ett utdelat namn delas inte ut igen, inte heller efter Ctrl+Z
        m = data.setdefault("meta", {}).setdefault("id_nasta", {})
        m[p] = max(n, m.get(p, 0))
    for g, d in (meta.get("kabel_las") or {}).items():
        data.setdefault("meta", {}).setdefault("kabel_las", {}).setdefault(g, {}).update(d)
    for g, d in (meta.get("kabel_ordning") or {}).items():
        m = data.setdefault("meta", {}).setdefault("kabel_ordning", {})
        m[g] = d + [u for u in m.get(g, []) if u not in d]


def spara_placering(data):
    kontrollera_fore_sparning(data)
    behall_kabellas(data)
    tilldela_id(data)
    PLACERING_FIL.parent.mkdir(parents=True, exist_ok=True)
    tmp = PLACERING_FIL.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    ersatt_fil(tmp, PLACERING_FIL)
    till_databas(getattr(_VEM, "namn", "kommando"))


def ersatt_fil(tmp, mal, forsok=20, paus=0.25):
    """os.replace med nya försök. 
    Efter det sista försöket kastas felet vidare, så att sidan visar att sparningen inte gick."""
    for i in range(forsok):
        try:
            os.replace(tmp, mal)
            return
        except PermissionError:
            if i == forsok - 1:
                raise
            time.sleep(paus)


def mtime():
    return PLACERING_FIL.stat().st_mtime_ns if PLACERING_FIL.exists() else 0


_SPARA_LAS = threading.RLock()
_FILLAS = {"djup": 0, "fil": None}


@contextlib.contextmanager
def skrivlas(vanta=90):
    """Bara en i taget läser och skriver placeringen: trådarna i servern, och ett kommando i en annan process (en AI:s --lagg-in)
    mot den server som är igång. Återinträde går bra."""
    with _SPARA_LAS:
        if not _FILLAS["djup"]:
            PLACERING_FIL.parent.mkdir(parents=True, exist_ok=True)
            f = open(PLACERING_FIL.with_suffix(".las"), "a+b")
            slut = time.time() + vanta
            while True:
                try:
                    f.seek(0)
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.time() > slut:
                        f.close()
                        raise OSError("placeringen är upptagen av ett annat program, försök igen")
                    time.sleep(0.05)
            _FILLAS["fil"] = f
        _FILLAS["djup"] += 1
        try:
            yield
        finally:
            _FILLAS["djup"] -= 1
            if not _FILLAS["djup"]:
                f = _FILLAS.pop("fil")
                if os.name == "nt":
                    import msvcrt
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                f.close()


def las_med_tid():
    """Placeringen och den ändringstid den hör till. Sparar någon medan den läses (eller nekar Windows läsningen mitt i
    filbytet) läses den om."""
    for i in range(40):
        try:
            m = mtime()
            d = las_placering()
            if mtime() == m:
                return {"data": d, "mtime": m}
        except PermissionError:
            if i == 39:
                raise
        time.sleep(0.05)
    return {"data": las_placering(), "mtime": 0}      # skrivs hela tiden: 0 gör att sidan hämtar igen


class FelProjekt(Exception):
    """Sidan har ett annat projekt öppet än servern (någon annan har bytt)."""


def kontrollera_projekt(projekt):
    if projekt and projekt != CFG.get("_id", STANDARD_UPPDRAG):
        raise FelProjekt("Projektet byttes av någon annan. Sidan läser om det nya; din senaste ändring sparades inte")


def spara_sammanslaget(data, bas):
    """Ligger något annat i filen slås de ihop. Ger (hopslaget eller None, byten, notiser)."""
    with skrivlas():
        deras = las_placering()
        if deras == bas:
            spara_placering(data)
            return None, {}, []
        ut, byt, notiser = sammanslagning.slaihop(bas, data, deras)
        spara_placering(ut)
        return ut, byt, notiser


# ----------------------------------------------------------------- arbetskopia: flera AI-modeller och skript i samma ritning
def _basfil(kopia):
    return Path(f"{kopia}.bas")


def _skriv_kopia(kopia, data):
    text = json.dumps(data, ensure_ascii=False, indent=1)
    for fil in (Path(kopia), _basfil(kopia)):
        fil.parent.mkdir(parents=True, exist_ok=True)
        fil.write_text(text, encoding="utf-8")


def hamta_arbetskopia(kopia):
    """En egen kopia av ritningen att ändra i, med utgångsläget sparat bredvid. Ingen annan skriver i den."""
    with skrivlas():
        data = las_placering()
    _skriv_kopia(kopia, data)
    return data


def dubbletter(bas, mitt, deras, grans=100):
    """Samma sorts objekt inlagt av båda, på nästan samma plats: troligen samma sak gjord två gånger. Ingenting tas bort."""
    fanns = {o.get("id") for o in bas.get("objekt") or []}
    nya = lambda pl: [o for o in pl.get("objekt") or [] if o.get("id") not in fanns and o.get("x") is not None]
    andras = nya(deras)
    ut = []
    for o in nya(mitt):
        for p in andras:
            if o != p and o.get("typ") == p.get("typ") and math.hypot(o["x"] - p["x"], o["y"] - p["y"]) <= grans:
                ut.append(f"möjlig dubblett: {o.get('typ')} {o.get('id')} ligger inom {grans} mm från {p.get('id')} som någon annan lagt in")
                break
    return ut


def lamna_arbetskopia(kopia):
    """Slår ihop det som ändrats i kopian med vad andra gjort sedan den hämtades. Kopian blir sedan det nya gemensamma läget.
    Ger (antal åtgärder, byten, notiser)."""
    import operationer
    kopia = Path(kopia)
    if not kopia.is_file() or not _basfil(kopia).is_file():
        raise ValueError(f"{kopia.name} hämtades inte med --hamta (utgångsläget saknas)")
    mitt = json.loads(kopia.read_text(encoding="utf-8"))
    bas = json.loads(_basfil(kopia).read_text(encoding="utf-8"))
    with skrivlas():
        fore = las_placering()
        ut, byt, notiser = spara_sammanslaget(copy.deepcopy(mitt), bas)
        nu = las_placering()
        notiser = list(notiser) + dubbletter(bas, mitt, fore)
    _skriv_kopia(kopia, nu)
    logga_andringar(fore, nu, kalla=getattr(_VEM, "namn", "arbetskopia"))
    return len(operationer.skillnad(fore, nu)), byt, notiser


def spara_om_oforandrad(data, last_mtime):
    """Sparar placeringen bara om filen har den ändringstid sidan läste den med (last_mtime). Annars skrivs ingenting och svaret är False:
    någon annan (ett skript, en annan flik) har ändrat filen sedan dess och sidans version skulle skriva över det. last_mtime None
    sparar utan kontroll (curl, skript). Jämförelsen sker som flyttal, för sidan (JavaScript) kan inte bära ett nanosekundstal exakt."""
    with skrivlas():
        if last_mtime is not None:
            try:
                ok = float(last_mtime) == float(mtime())
            except (TypeError, ValueError):
                ok = False
            if not ok:
                return False
        spara_placering(data)
        return True


FOKUS_MAX_ANDRINGAR = 40         # så många ändringar sparas i filen, de nyaste först
FOKUS_MAX_MARKERINGAR = 100
FOKUS_VISA_MARKERINGAR = 30      # så många av dem skriver --fokus ut (de nyaste), resten finns kvar i filen
FOKUS_MAX_PER_SPARNING = 25
_FOKUS_LAS = threading.Lock()
_FLYTT_FALT = {"x", "y", "pts", "etikett"}      # skiljer sig bara dessa mellan två versioner av ett objekt är det en flytt


def fokus_fil():
    return PROJEKT_ROT / "fokus.json"


def _pos_av(o):
    if o.get("pts"):
        return [round(o["pts"][0][0]), round(o["pts"][0][1])]
    if "x" in o and "y" in o:
        return [round(o["x"]), round(o["y"])]
    return None


def _namn_av(o, syms):
    t = o.get("typ", "")
    return {"kabelstege": "Kabelstege", "armranna": "Armaturskena", "markror": "Markrör", "kraftkabel": "Kraftkabel", "fiberkabel": "Fiberkabel", "nodsignalkabel": "Nödsignalledning", "givarror": "Rör för golvgivare", "teleror": "Rör för tele och data", "tomror": "Tomrör", "busskabel": "M-Bus-kabel", "ledlist": "LED-list", "datakabel": "Datakabel", "text": "Text"}.get(t) \
        or syms.get(t, {}).get("namn", t)


def _kort(v):
    s = json.dumps(v, ensure_ascii=False)
    return v if len(s) <= 60 else s[:57] + "..."


def _andring(vad, o, syms, **extra):
    d = {"vad": vad, "typ": o.get("typ"), "namn": _namn_av(o, syms)}
    if o.get("id"):
        d["id"] = o["id"]
    if o.get("grupp"):
        d["grupp"] = o["grupp"]
    d.update({k: v for k, v in extra.items() if v is not None})
    return d


def _par_andring(a, b, syms):
    """Vad som skiljer objektets förra version a från den nya b, eller None när de är lika."""
    falt = sorted(k for k in set(a) | set(b) if k != "id" and a.get(k) != b.get(k))   # ett nytt id är ingen ändring
    if not falt:
        return None
    if set(falt) <= _FLYTT_FALT:
        return _andring("flyttad", b, syms, fran=_pos_av(a), till=_pos_av(b))
    ovr = {k: [_kort(a.get(k)), _kort(b.get(k))] for k in falt if k not in _FLYTT_FALT}
    return _andring("ändrad", b, syms, falt=dict(list(ovr.items())[:6]),
                    fran=_pos_av(a) if _pos_av(a) != _pos_av(b) else None, till=_pos_av(b) if _pos_av(a) != _pos_av(b) else None)


def placering_diff(gammal, ny):
    """Skillnaden mellan två versioner av en placering som en lista av {vad, typ, namn, id, grupp, ...}.   Ett objekt som bara fått sitt id tilldelat räknas inte som
    ändrat. Grupperna jämförs fält för fält."""
    syms = {s["id"]: s for s in symboler()}
    go, no = list(gammal.get("objekt", [])), list(ny.get("objekt", []))
    gid = {o["id"]: o for o in go if o.get("id")}
    nid = {o["id"]: o for o in no if o.get("id")}
    ut = []
    for i, b in nid.items():
        d = _par_andring(gid[i], b, syms) if i in gid else None
        if d:
            ut.append(d)
    rest_g = [o for o in go if not o.get("id") or o["id"] not in nid]
    rest_n = [o for o in no if not o.get("id") or o["id"] not in gid]

    def utan_id(o):
        return json.dumps({k: v for k, v in o.items() if k != "id"}, sort_keys=True, ensure_ascii=False)
    kvar = {}
    for o in rest_n:
        kvar.setdefault(utan_id(o), []).append(o)
    rg = []
    for o in rest_g:                                  # identiska (bortsett från id) i båda versionerna: oförändrat
        lista = kvar.get(utan_id(o))
        if lista:
            lista.pop()
        else:
            rg.append(o)
    rn = [o for lista in kvar.values() for o in lista]
    for o in rg:
        if o.get("id"):
            ut.append(_andring("borttagen", o, syms, fran=_pos_av(o)))
    gl = [o for o in rg if not o.get("id")]
    # även nya med id: ett objekt som saknade id förra gången och fick ett vid sparningen är samma objekt, flyttat.
    # Utan id först (befintliga och text får aldrig id), så att en flyttad bef-symbol inte paras med ett nytt uttag.
    nl = sorted(rn, key=lambda o: bool(o.get("id")))
    for t in sorted({o.get("typ", "") for o in gl + nl}):
        gg = [o for o in gl if o.get("typ", "") == t]
        nn = [o for o in nl if o.get("typ", "") == t]
        for a, b in zip(gg, nn):
            d = _par_andring(a, b, syms)
            if d:
                ut.append(d)
        for a in gg[len(nn):]:
            ut.append(_andring("borttagen", a, syms, fran=_pos_av(a)))
        for b in nn[len(gg):]:
            ut.append(_andring("ny", b, syms, till=_pos_av(b)))
    g0, g1 = gammal.get("grupper") or {}, ny.get("grupper") or {}
    for k in sorted(set(g0) | set(g1), key=_nat):
        if k not in g0:
            ut.append({"vad": "grupp ny", "grupp": k})
        elif k not in g1:
            ut.append({"vad": "grupp borttagen", "grupp": k})
        elif g0[k] != g1[k]:
            a, b = (g0[k] if isinstance(g0[k], dict) else {}), (g1[k] if isinstance(g1[k], dict) else {})
            ut.append({"vad": "grupp ändrad", "grupp": k,
                       "falt": {f: [_kort(a.get(f)), _kort(b.get(f))] for f in sorted(set(a) | set(b)) if a.get(f) != b.get(f)}})
    if len(ut) > FOKUS_MAX_PER_SPARNING:
        ut = ut[:FOKUS_MAX_PER_SPARNING] + [{"vad": f"och {len(ut) - FOKUS_MAX_PER_SPARNING} till"}]
    return ut


def _fokus_las_fil():
    """Filens innehåll om den hör till det aktiva projektet, annars en tom post: ändringar och markering från ett annat
    projekt blandas aldrig in."""
    f = {"projekt": CFG.get("_id", STANDARD_UPPDRAG), "projektnamn": CFG.get("namn", ""), "placering": str(PLACERING_FIL),
         "markerat": None, "markerat_tid": None, "markeringar": [], "andringar": []}
    try:
        gammal = json.loads(fokus_fil().read_text(encoding="utf-8"))
        if gammal.get("placering") == f["placering"]:
            f.update({k: gammal[k] for k in ("markerat", "markerat_tid", "markeringar", "andringar") if k in gammal})
    except (OSError, ValueError):
        pass
    return f


def _fokus_skriv_fil(f):
    f["uppdaterad"] = datetime.datetime.now().isoformat(timespec="seconds")
    f["obs"] = ("Skrivs av elplan-sidan. Läs uppdaterad och markerat_tid innan filen används: en markering från ett annat projekt eller "
                "från en annan dag styr ingen ändring. markeringar är klicken i den ordning de gjordes (äldst först, med tid); markerat är "
                "det sista. Ändringar som skrivs direkt i placeringsfilen syns inte här.")
    fokus_fil().parent.mkdir(parents=True, exist_ok=True)
    tmp = fokus_fil().with_suffix(".tmp")
    tmp.write_text(json.dumps(f, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, fokus_fil())


def skriv_fokus(o, ny=None):
    """Varje NY markering läggs dessutom sist i markeringar (med tid, högst FOKUS_MAX_MARKERINGAR), så att flera klick i följd inte
    skriver över varandra. ny är True när sidan har klickat på ett annat objekt, False när samma objekt flyttats eller ändrats
    (då uppdateras den sista posten och behåller sin tid). Utan ny (en sida som inte skickar den) avgör typ och id: samma som
    förra markeringen är samma markering. Att ta bort markeringen (None) rör inte listan."""
    with _FOKUS_LAS:
        f = _fokus_las_fil()
        if o is None:
            f["markerat"] = None
        else:
            syms = {s["id"]: s for s in symboler()}
            m = {"id": o.get("id"), "typ": o.get("typ"), "namn": _namn_av(o, syms)}
            try:
                pl = las_placering()
                lit = littera_for(pl, littera_nyckel(o))
                if lit:
                    m["littera"] = lit
                g = (pl.get("grupper") or {}).get(o.get("grupp") or "")
                if g:
                    m["grupp_info"] = {k: g[k] for k in ("sakring", "matar", "kabel") if g.get(k)}
                    if grupp_kabeltext(g):
                        m["grupp_info"]["kabel"] = grupp_kabeltext(g)
            except Exception:
                pass
            for k in ("grupp", "rum", "x", "y", "pts", "rot", "bredd", "dim", "antal", "text", "etikett", "anm", "regel"):
                if o.get(k) not in (None, ""):
                    m[k] = o[k]
            for k in ("forslag", "bef"):
                if o.get(k):
                    m[k] = True
            f["markerat"] = {k: v for k, v in m.items() if v is not None}
        nu = datetime.datetime.now().isoformat(timespec="seconds")
        f["markerat_tid"] = nu
        if o is not None:
            mk = list(f.get("markeringar") or [])
            sist = mk[-1] if mk else None
            samma = ny is not True and sist is not None and sist.get("typ") == f["markerat"].get("typ") and sist.get("id") == f["markerat"].get("id")
            if samma:
                mk[-1] = {**f["markerat"], "tid": sist.get("tid") or nu}
            else:
                mk.append({**f["markerat"], "tid": nu})
            f["markeringar"] = mk[-FOKUS_MAX_MARKERINGAR:]
        _fokus_skriv_fil(f)


def logga_andringar(gammal, ny, kalla="sidan"):
    """Lägger skillnaden mellan gammal och ny placering först i fokusfilens ändringslista, märkt med tid och källa. Ett fel här
    får aldrig stoppa en sparning."""
    try:
        d = placering_diff(gammal, ny)
        if not d:
            return []
        tid = datetime.datetime.now().isoformat(timespec="seconds")
        for x in d:
            x["tid"], x["kalla"] = tid, kalla
        with _FOKUS_LAS:
            f = _fokus_las_fil()
            f["andringar"] = (d + f.get("andringar", []))[:FOKUS_MAX_ANDRINGAR]
            _fokus_skriv_fil(f)
        return d
    except Exception:
        return []


def las_fokus():
    """Fokusfilen med ålder i sekunder (alder_s, markerat_alder_s), eller None när den inte finns."""
    try:
        f = json.loads(fokus_fil().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    nu = datetime.datetime.now()
    for k, nyckel in (("uppdaterad", "alder_s"), ("markerat_tid", "markerat_alder_s")):
        try:
            f[nyckel] = round((nu - datetime.datetime.fromisoformat(f[k])).total_seconds())
        except (KeyError, TypeError, ValueError):
            f[nyckel] = None
    for x in f.get("markeringar") or []:
        try:
            x["alder_s"] = round((nu - datetime.datetime.fromisoformat(x["tid"])).total_seconds())
        except (KeyError, TypeError, ValueError):
            x["alder_s"] = None
    return f


def _alder_text(s):
    if s is None:
        return "okänd tid"
    return f"{s} s" if s < 90 else f"{round(s / 60)} min" if s < 5400 else f"{round(s / 3600)} h" if s < 172800 else f"{round(s / 86400)} dygn"


def _markering_text(m):
    """Ett markerat objekt på en rad: namn, id, littera, grupp, rum och läge."""
    if m.get("typ") == "granskning":      # en granskningsruta vald i sidans panel (index.html, grVisa)
        return f"granskningsruta {m.get('id')}" + (f", rum {m['rum']}" if m.get("rum") else "") + (f": {m['anm']}" if m.get("anm") else "")
    rad = [m.get("namn", m.get("typ")), "id " + str(m["id"]) if m.get("id") else "inget id än"]
    for k, t in (("littera", "littera"), ("grupp", "grupp"), ("rum", "rum")):
        if m.get(k):
            rad.append(f"{t} {m[k]}")
    pos = f"läge {m['x']}, {m['y']} mm" if "x" in m else f"första punkt {m['pts'][0][0]}, {m['pts'][0][1]} mm" if m.get("pts") else ""
    return ", ".join(rad) + (", " + pos if pos else "")


def visa_fokus():
    """`python elplan.py --fokus`: skriver ut fokusfilen kort. Returnerar 1 när den saknas."""
    f = las_fokus()
    if not f:
        print(f"Ingen fokusfil ({fokus_fil()}). OpenElplan-sidan har inte varit öppen sedan funktionen kom.")
        return 1
    print(f"Fokus för projektet {f.get('projekt')} ({f.get('projektnamn')}), placering {f.get('placering')}")
    print(f"Filen skrevs för {_alder_text(f['alder_s'])} sedan. Markeringen sattes för {_alder_text(f['markerat_alder_s'])} sedan.")
    m = f.get("markerat")
    if not m:
        print("Markerat: inget objekt.")
    else:
        print("Markerat: " + _markering_text(m))
        if m.get("grupp_info"):
            print("  grupp: " + ", ".join(f"{k} {v}" for k, v in m["grupp_info"].items()))
        if m.get("anm"):
            print(f"  anm: {m['anm']}")
        if m.get("forslag"):
            print("  Förslag ur generatorn, ej granskat.")
    mk = f.get("markeringar") or []
    if mk:
        visa = mk[-FOKUS_VISA_MARKERINGAR:]
        forst = len(mk) - len(visa) + 1
        print(f"Klick på ritningen i den ordning de gjordes ({len(mk)} st, äldst först; här de {len(visa)} nyaste, resten ligger i filen). Para ihop dem med "
              f"meningarna i samma ordning; klick som är gamla eller före förra genomgången hör inte hit:")
        for i, x in enumerate(visa, forst):
            print(f"  {i}. {(x.get('tid') or '')[11:19]} (för {_alder_text(x.get('alder_s'))} sedan) {_markering_text(x)}"
                  + (f" · anm: {x['anm']}" if x.get("anm") else ""))
    an = f.get("andringar") or []
    print(f"Senaste ändringar sidan sparat ({len(an)} st, nyaste först):")
    for x in an[:12]:
        t = (x.get("tid") or "")[11:19]
        vad = x.get("vad", "")
        etikett = " ".join(str(p) for p in (x.get("namn"), x.get("id"), ("grupp " + x["grupp"]) if x.get("grupp") and "namn" not in x else "") if p)
        flytt = f" {x['fran']} → {x['till']}" if x.get("fran") and x.get("till") else f" vid {x['till']}" if x.get("till") else ""
        falt = " " + json.dumps(x["falt"], ensure_ascii=False) if x.get("falt") else ""
        print(f"  {t} {vad} {etikett}{flytt}{falt}".rstrip())
    return 0


# ----------------------------------------------------------------- geometri för symboler
def _rot(x, y, grader):
    a = math.radians(grader)
    return (x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a))


HALVCIRKEL_DELAR = 12


SLINGA_DELNING_MM = 250.0


def objektsymbol(sym, o, s):
    """Symbolen för just det här objektet."""
    if objekt_utanpa(o) and sym.get("fylld_infalld") and apparatmontage() != MONTAGE_UTANPA:
        sym = {**sym, "geom": utanpa_geom(sym["geom"])}
    yta = o.get("yta")
    if not yta or not sym.get("yta_slinga"):
        return sym
    p, w, h = planskala(sym, s), float(yta[0]), float(yta[1])
    n = max(2, int(w / float(o.get("delning") or SLINGA_DELNING_MM) + 0.5))      # objektets delning (mm) går före standarden
    xs = [-w / 2 + i * w / n for i in range(n + 1)]
    geom = []
    for i, x in enumerate(xs):
        geom.append(["l", x / p, -h / 2 / p, x / p, h / 2 / p])
        if i < n:
            y = (h if i % 2 == 0 else -h) / 2
            geom.append(["l", x / p, y / p, xs[i + 1] / p, y / p])
    return {**sym, "geom": geom, "textlage": [(-w / 2 + 40) / p, (h / 2 - 150) / p]}


DOSPRICK_UTOM_TJOCKIS_MM = 0.5      # så långt utanför tjockisens kant når en dosas prick (mm på papperet)


def prick_pa_tjockis(sym, o, delar):
    """En kopplingsdosa som sitter på en tjockis ritas med en prick som når utanför linjen (2026-12-13): symbolens egen prick är
    lika bred som en tjockis med fem ledningar och försvinner i den. Samma i index.html (objektSym)."""
    if o.get("typ") != "dosa":
        return sym
    antal = max((d["antal"] for d in delar if d.get("antal", 1) > 1 and _avstand_till_linje((o["x"], o["y"]), d["pts"]) < 5), default=0)
    if not antal:
        return sym
    r = max(sym["geom"][0][3], tjockis_bredd_mm(antal) / 2.0 + DOSPRICK_UTOM_TJOCKIS_MM)
    return {**sym, "geom": [["cf", 0, 0, r]]}


def planskala(sym, s):
    """Skalan symbolens geometri ritas med i planen, mm i verkligheten per enhet i geom: normalt ritningsskalan s (symbolen har samma
    storlek på papperet i alla skalor). En symbol med geom_skala har verklig storlek i stället (takpanelen 600×600: 6 enheter gånger
    100), så att den inte halveras vid 1:50 (2026-12-08). Samma i index.html."""
    return float((sym or {}).get("geom_skala") or s)


def symbol_prim(sym, x, y, rot, skala):
    """Symbolens primitiver i verklig mm:"""
    ut = []
    for g in sym["geom"]:
        t = g[0]
        if t == "l":
            a, b = _rot(g[1], g[2], rot), _rot(g[3], g[4], rot)
            ut.append(("l", x + a[0] * skala, y + a[1] * skala, x + b[0] * skala, y + b[1] * skala))
        elif t in ("c", "cf"):
            c = _rot(g[1], g[2], rot)
            ut.append(("c", x + c[0] * skala, y + c[1] * skala, g[3] * skala, t == "cf"))
        elif t == "r":
            hj = [(g[1], g[2]), (g[1] + g[3], g[2]), (g[1] + g[3], g[2] + g[4]), (g[1], g[2] + g[4])]
            hj = [_rot(px, py, rot) for px, py in hj]
            for i in range(4):
                a, b = hj[i], hj[(i + 1) % 4]
                ut.append(("l", x + a[0] * skala, y + a[1] * skala, x + b[0] * skala, y + b[1] * skala))
        elif t == "h":
            # halvcirkel (ett U): bågen åt -y i symbolens eget led, den platta sidan åt +y; 12 delar räcker, avvikelsen är < 0,02 r
            pts = []
            for i in range(HALVCIRKEL_DELAR + 1):
                v = math.pi + math.pi * i / HALVCIRKEL_DELAR
                c = _rot(g[1] + g[3] * math.cos(v), g[2] + g[3] * math.sin(v), rot)
                pts.append((x + c[0] * skala, y + c[1] * skala))
            ut.append(("p", pts, bool(g[4]) if len(g) > 4 else False))
        elif t == "pf":
            # fylld månghörning: ["pf", x1, y1, x2, y2, ...]; den sista kanten sluter mot den första (konvex, mitten av sista kanten
            # ligger då på kanten som SOLID-fanen i DXF utgår från)
            pts = []
            for i in range(1, len(g) - 1, 2):
                c = _rot(g[i], g[i + 1], rot)
                pts.append((x + c[0] * skala, y + c[1] * skala))
            ut.append(("p", pts, True))
        elif t == "t":
            if len(g) > 5 and g[5] == 2:      # upprätt: textrutans mitt vrids med symbolen, bokstäverna vrids inte
                b, h = symboltext_bredd(g), SYMBOLTEXT_VERSAL * SYMBOLTEXT_EM * g[3]
                c = _rot(g[1] + b / 2.0, g[2] + h / 2.0, rot)
                ut.append(("t", x + (c[0] - b / 2.0) * skala, y + (c[1] - h / 2.0) * skala, g[3] * skala, g[4]))
                continue
            v = (rot or 0) % 360.0 if len(g) > 5 and g[5] else 0.0      # text inne i symbolen följer vridningen (_text_inne)
            lx, ly = g[1], g[2]
            if 90.0 < v <= 270.0 and g[5] != 3:      # läsbar: vänds ett halvt varv och förankras i textrutans motsatta hörn, så den står kvar i symbolen
                lx, ly = g[1] + symboltext_bredd(g), g[2] + SYMBOLTEXT_VERSAL * SYMBOLTEXT_EM * g[3]
                v = (v + 180.0) % 360.0
            c = _rot(lx, ly, rot)
            pr = ("t", x + c[0] * skala, y + c[1] * skala, g[3] * skala, g[4])
            ut.append(pr + (v,) if v else pr)
    return ut


# ----------------------------------------------------------------- symboler som ritas i verklig storlek (fotavtryck)
# Ställverket, växelriktaren och batterilagret ritas i planen i verklig storlek, oberoende av ritningsskalan. Ställverkets mått är
# sektionernas bredd, summerad, gånger djupet, båda ur meta.stallverk (samma tal som centralritningen, stallverk.geometri); de andra
# har sitt fotavtryck i symboler.json (fältet fotavtryck: bredd, djup, text, fram). geom i symboler.json är bara den lilla bilden i
# paletten och teckenförklaringen, och reservbilden för ett ställverk utan mått. Fotavtrycket är centrerat på objektets punkt.
# Frontsidan märks med en andra linje strax innanför kanten: lokalt -y för ställverket (nedåt vid rot 0, som i planvyn på
# centralritningen), lokalt +y för växelriktare och batterilager (fram = 1; så ritades de före fotavtrycket).
FOTAVTRYCK_INSTRYCK_MM = 60.0    # frontlinjens avstånd innanför kanten (högst en tiondel av djupet)
FOTAVTRYCK_TEXT_PAPPER_MM = 1.6  # textens höjd på papperet, begränsad till 45 % av djupet


def stallverk_fotavtryck(pl):
    """Fotavtrycket i mm ur meta.stallverk: {bredd, djup, sektioner: [(x0, bredd)]} med x0 från vänsterkanten. None när sektion eller
    djup saknas, eller när underlaget inte går att räkna (okänt system, saknad skåphöjd). Inget fylls i."""
    import stallverk
    s = (pl.get("meta") or {}).get("stallverk") or {}
    if not s.get("sektioner"):
        return None
    try:
        g = stallverk.geometri(s)
    except ValueError:
        return None
    if not g["sektioner"] or not g["djup"]:
        return None
    return {"bredd": g["total_bredd"], "djup": float(g["djup"]), "sektioner": [(se["x0"], se["bredd"]) for se in g["sektioner"]]}


def objekt_fotavtryck(o, sym, fa_stv):
    """Fotavtrycket för ett objekt som ritas i verklig storlek, annars None (då ritas symbolens lilla bild). Ställverkets kommer ur
    meta.stallverk (fa_stv, None när mått saknas), övrigas ur symbolens fotavtryck i symboler.json."""
    if o["typ"] == "stallverk":
        bet = _central_egenskap(o, "beteckning")
        return {**fa_stv, "text": bet} if fa_stv and bet else fa_stv
    f = (sym or {}).get("fotavtryck")
    if not f:
        return None
    return {"bredd": float(f["bredd"]), "djup": float(f["djup"]), "sektioner": [(0.0, float(f["bredd"]))],
            "text": f.get("text", ""), "fram": f.get("fram", -1), "punkt": f.get("punkt")}


def fotavtryck_prim(o, s, fa):
    """Primitiver i verklig mm (som symbol_prim) för ett objekt med fotavtrycket fa; None när fa saknas."""
    if not fa:
        return None
    W, D = fa["bredd"], fa["djup"]
    rot = o.get("rot", 0)

    def P(lx, ly):
        r = _rot(lx, ly, rot)
        return o["x"] + r[0], o["y"] + r[1]

    def lin(a, b):
        return ("l",) + P(*a) + P(*b)
    x0, x1, y0, y1 = -W / 2.0, W / 2.0, -D / 2.0, D / 2.0
    ut = [lin((x0, y0), (x1, y0)), lin((x1, y0), (x1, y1)), lin((x1, y1), (x0, y1)), lin((x0, y1), (x0, y0))]
    for xs, _ in fa["sektioner"][1:]:
        ut.append(lin((x0 + xs, y0), (x0 + xs, y1)))
    inn = min(FOTAVTRYCK_INSTRYCK_MM, D * 0.1)
    if fa.get("fram", -1) < 0:
        yl = y0 + inn
        ylo, yhi = yl, y1
    else:
        yl = y1 - inn
        ylo, yhi = y0, yl
    ut.append(lin((x0, yl), (x1, yl)))
    if fa.get("punkt"):                      # anslutningspunkten mitt i objektet (bänkarmaturens rörutlopp), radie i mm på papperet
        ut.append(("c", o["x"], o["y"], fa["punkt"] * s, True))
    text = fa.get("text", "STV")
    if text:
        h = min(FOTAVTRYCK_TEXT_PAPPER_MM * s, D * 0.45)
        v = rot % 360.0                      # texten följer rutans rotation; läsbar: vinklar över 90 till och med 270 grader vänds ett halvt varv
        if 90.0 < v <= 270.0:                # och förankras vid rutans högra ände (lokalt), så den ligger kvar i samma yta
            tx, ty = P(x1 - 80.0, (ylo + yhi) / 2.0 + h * 0.36)
            v = (v + 180.0) % 360.0
        else:
            tx, ty = P(x0 + 80.0, (ylo + yhi) / 2.0 - h * 0.36)
        ut.append(("t", tx, ty, h, text, v) if v else ("t", tx, ty, h, text))
    return ut


def fotavtryck_etikettpunkt(o, s, fa):
    """Var id-etiketten står: strax ovanför fotavtryckets övre vänstra hörn i världen (oberoende av rotationen)."""
    W, D = fa["bredd"], fa["djup"]
    hj = [_rot(sx * W / 2.0, sy * D / 2.0, o.get("rot", 0)) for sx in (-1, 1) for sy in (-1, 1)]
    return o["x"] + min(p[0] for p in hj), o["y"] + max(p[1] for p in hj) + 0.6 * s


# ----------------------------------------------------------------- underlagets koordinatsystem
# Projektets koordinater (P) är de som objekten och bakgrunden ligger i. Ett underlag har sitt eget koordinatsystem (U)
# i sin fil. T är passningen P -> U: u = R(θ)·p + t, bara vridning och förflyttning (a = cos θ, b = sin θ). Skalan ska
# vara 1: den kontrolleras när passningen beräknas. Placeringen skrivs aldrig om; T tillämpas först vid export.
TIDENT = {"a": 1.0, "b": 0.0, "tx": 0.0, "ty": 0.0}


def t_ar_ident(T):
    return not T or (abs(T["a"] - 1) < 1e-9 and abs(T["b"]) < 1e-9 and abs(T["tx"]) < 1e-6 and abs(T["ty"]) < 1e-6)


def t_pa(T, x, y):
    """P -> U."""
    return (T["a"] * x - T["b"] * y + T["tx"], T["b"] * x + T["a"] * y + T["ty"])


def t_inv(T, x, y):
    """U -> P."""
    dx, dy = x - T["tx"], y - T["ty"]
    return (T["a"] * dx + T["b"] * dy, -T["b"] * dx + T["a"] * dy)


def t_grader(T):
    return math.degrees(math.atan2(T["b"], T["a"]))


# ----------------------------------------------------------------- DXF (R12, ASCII)
DXF_VERSAL = 0.72 * 1.1      # Arials versalhöjd gånger PDF:ens teckenstorlek 1,1 h: DXF-texten blir lika stor som i PDF:en

class Dxf:
    def __init__(self, skala=100.0, T=None):
        self.rader = []
        self.skala = skala
        self.T = None if t_ar_ident(T) else T      # koordinatsystemet filen skrivs i; bara placeringen av punkter ändras
        self.projekt = ""
        self.objekt = None      # id för objektet som ritas just nu: skrivs som XDATA på varje entitet (pekar in i metadata-JSON)
        self.data = None

    def g(self, kod, varde):
        self.rader.append(f"{kod}\r\n{varde}")

    def f(self, v):
        return f"{v:.3f}"

    def x(self):
        if self.objekt or self.data:
            self.g("1001", "ELPLAN")
            if self.objekt:
                self.g("1000", f"id={self.objekt}")
            for rad in self.data or ():
                self.g("1000", rad[:255])      # en XDATA-sträng rymmer högst 255 tecken
            if self.projekt:
                self.g("1000", f"projekt={self.projekt}")

    def _p(self, p):
        return t_pa(self.T, p[0], p[1]) if self.T else (p[0], p[1])

    def linje(self, lager, a, b, lt=None):
        a, b = self._p(a), self._p(b)
        for k, v in (("0", "LINE"), ("8", lager)) + ((("6", lt),) if lt else ()) + (("10", self.f(a[0])), ("20", self.f(a[1])), ("30", "0.0"),
                     ("11", self.f(b[0])), ("21", self.f(b[1])), ("31", "0.0")):
            self.g(k, v)
        self.x()

    def cirkel(self, lager, c, r, lt=None):
        c = self._p(c)
        for k, v in (("0", "CIRCLE"), ("8", lager)) + ((("6", lt),) if lt else ()) + (("10", self.f(c[0])), ("20", self.f(c[1])), ("30", "0.0"),
                     ("40", self.f(r))):
            self.g(k, v)
        self.x()

    def solid(self, lager, a, b, c):
        """Fylld triangel (SOLID); a, b, c i ritningens koordinater."""
        a, b, c = self._p(a), self._p(b), self._p(c)
        for k, v in (("0", "SOLID"), ("8", lager),
                     ("10", self.f(a[0])), ("20", self.f(a[1])), ("30", "0.0"),
                     ("11", self.f(b[0])), ("21", self.f(b[1])), ("31", "0.0"),
                     ("12", self.f(c[0])), ("22", self.f(c[1])), ("32", "0.0"),
                     ("13", self.f(c[0])), ("23", self.f(c[1])), ("33", "0.0")):
            self.g(k, v)
        self.x()

    def text(self, lager, p, h, txt, rot=0):
        p = self._p(p)
        if self.T:
            rot = rot + t_grader(self.T)
        for k, v in (("0", "TEXT"), ("8", lager), ("10", self.f(p[0])), ("20", self.f(p[1])), ("30", "0.0"),
                     ("40", self.f(h)), ("1", txt), ("50", self.f(rot))):
            self.g(k, v)
        self.x()

    def textm(self, lager, p, h, txt, rot=0):
        """Text med h i motorns mått, samma h som PDF:en får (teckenstorleken 1,1 h). DXF:ens höjd är versalhöjden."""
        self.text(lager, p, h * DXF_VERSAL, txt, rot)

    def poly(self, lager, pts, sluten=False, lt=None, bredd=None):
        """lt='DASHED' ger streckad linje; bredd är linjebredd i ritningsenheter (mm i verkligt mått)."""
        rubrik = [("0", "POLYLINE"), ("8", lager)]
        if lt:
            rubrik.append(("6", lt))
        rubrik += [("66", "1"), ("70", "1" if sluten else "0")]
        if bredd:
            rubrik += [("40", self.f(bredd)), ("41", self.f(bredd))]
        for k, v in rubrik:
            self.g(k, v)
        self.x()
        for pt in pts:
            x, y = self._p(pt)
            for k, v in (("0", "VERTEX"), ("8", lager), ("10", self.f(x)), ("20", self.f(y)), ("30", "0.0")):
                self.g(k, v)
        self.g("0", "SEQEND")
        self.g("8", lager)

    def tillbaka(self, lager_def, blockrader=()):
        h = []
        for k, v in (("0", "SECTION"), ("2", "HEADER"), ("9", "$ACADVER"), ("1", "AC1009"),
                     ("9", "$DWGCODEPAGE"), ("3", "ANSI_1252"), ("9", "$INSUNITS"), ("70", "4"), ("0", "ENDSEC"),
                     ("0", "SECTION"), ("2", "TABLES"),
                     ("0", "TABLE"), ("2", "LTYPE"), ("70", "3"), ("0", "LTYPE"), ("2", "CONTINUOUS"), ("70", "0"),
                     ("3", "Solid line"), ("72", "65"), ("73", "0"), ("40", "0.0"),
                     ("0", "LTYPE"), ("2", "DASHED"), ("70", "0"), ("3", "Dashed"), ("72", "65"), ("73", "2"),
                     ("40", self.f((MARKROR_STRECK_PAPPER_MM[0] + MARKROR_STRECK_PAPPER_MM[1]) * self.skala)),
                     ("49", self.f(MARKROR_STRECK_PAPPER_MM[0] * self.skala)),
                     ("49", self.f(-MARKROR_STRECK_PAPPER_MM[1] * self.skala)),
                     ("0", "LTYPE"), ("2", "BEFSTRECK"), ("70", "0"), ("3", "Befintligt, kort streck"), ("72", "65"), ("73", "2"),
                     ("40", self.f((BEF_STRECK_DXF_MM[0] + BEF_STRECK_DXF_MM[1]) * self.skala)),
                     ("49", self.f(BEF_STRECK_DXF_MM[0] * self.skala)),
                     ("49", self.f(-BEF_STRECK_DXF_MM[1] * self.skala)), ("0", "ENDTAB"),
                     ("0", "TABLE"), ("2", "APPID"), ("70", "2"), ("0", "APPID"), ("2", "ACAD"), ("70", "0"),
                     ("0", "APPID"), ("2", "ELPLAN"), ("70", "0"), ("0", "ENDTAB"),
                     ("0", "TABLE"), ("2", "LAYER"), ("70", str(len(lager_def) + 1)),
                     ("0", "LAYER"), ("2", "0"), ("70", "0"), ("62", "7"), ("6", "CONTINUOUS")):
            h.append(f"{k}\r\n{v}")
        for namn, (aci, _) in lager_def.items():
            for k, v in (("0", "LAYER"), ("2", namn), ("70", "0"), ("62", str(aci)), ("6", "CONTINUOUS")):
                h.append(f"{k}\r\n{v}")
        for k, v in (("0", "ENDTAB"),
                     ("0", "TABLE"), ("2", "STYLE"), ("70", "1"), ("0", "STYLE"), ("2", "STANDARD"), ("70", "0"),
                     ("40", "0.0"), ("41", "1.0"), ("50", "0.0"), ("71", "0"), ("42", "2.5"), ("3", "arial.ttf"), ("4", ""),
                     ("0", "ENDTAB"), ("0", "ENDSEC")):
            h.append(f"{k}\r\n{v}")
        if blockrader:
            h += ["0\r\nSECTION", "2\r\nBLOCKS", *blockrader, "0\r\nENDSEC"]
        h += ["0\r\nSECTION", "2\r\nENTITIES"]
        s = "\r\n".join(h + self.rader + ["0\r\nENDSEC", "0\r\nEOF"]) + "\r\n"
        return s.encode("cp1252", errors="replace")


def _nya(pl):
    """Placeringen utan befintliga objekt (o['bef']). Befintligt ritas grått och streckat men är inget nytt material:
    det räknas inte i antal, materialförteckning, teckenförklaring, grupper, höjdvarningar eller ledningslängder."""
    return {**pl, "objekt": [o for o in pl["objekt"] if not o.get("bef")]}


def _grupptext(o):
    return " ".join(x for x in (o.get("grupp") or "", o.get("text") or "") if x)


def golvytor(pl):
    """Returnerar
    [{namn, kontur: (x0, y0, x1, y1) i mm, text}]. Ett rum utan golv eller utan fyra mått ritas inte skuggat."""
    ut = []
    for r in (pl.get("meta") or {}).get("rum") or []:
        k, g = r.get("kontur") or [], str(r.get("golv") or "").strip()
        if g and len(k) == 4:
            post = {"namn": str(r.get("namn", "")), "kontur": (min(k[0], k[2]), min(k[1], k[3]), max(k[0], k[2]), max(k[1], k[3])), "text": g}
            if _ar_punkt(r.get("text_pos")):
                post["text_pos"] = (float(r["text_pos"][0]), float(r["text_pos"][1]))
            ut.append(post)
    return ut


def golv_skraf(kontur, avstand):
    """Skraffens linjer ((x, y), (x, y)) i 45° inom rektangeln kontur, med avstand mm mellan linjerna längs x. Samma algoritm i
    index.html (golvSkraf)."""
    x0, y0, x1, y1 = kontur
    ut = []
    k = 1
    while True:
        c = x0 - y1 + k * avstand                 # linjen y = x - c
        if c >= x1 - y0:
            break
        lo, hi = max(x0, y0 + c), min(x1, y1 + c)
        if hi - lo > 1e-6:
            ut.append(((lo, lo - c), (hi, hi - c)))
        k += 1
    return ut


def golv_etikett(g):
    return f"{g['namn']}: {g['text']}" if g["namn"] else g["text"]


def golv_text_pos(g, h):
    """Textens startpunkt och vinkel för en golvyta: i mitten av ytan, längs den långa sidan (uppåt i en hög yta). h är texthöjden i mm.
    
    Samma regel i index.html (golvTextPos)."""
    x0, y0, x1, y1 = g["kontur"]
    n = len(golv_etikett(g)) * 0.55 * h            # textens ungefärliga längd
    xc, yc = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    hog = y1 - y0 > x1 - x0
    if g.get("text_pos"):
        return g["text_pos"][0], g["text_pos"][1], 90 if hog else 0
    if hog:
        return xc + 0.36 * h, yc - n / 2.0, 90
    return xc - n / 2.0, yc - 0.36 * h, 0


def genomforingar(pl):
    """Genomföringsytor ur meta.genomforingar ([{kontur: [x0, y0, x1, y1] i mm, text}]): en yta där genomföringar ska göras, skuggad med
    korsskraff och med en fri text bredvid. Returnerar [{kontur: (x0, y0, x1, y1), text}] med konturen sorterad; en post utan fyra mått
    hoppas över. Diametertecknet ⌀ (U+2300) saknas i DXF-filens teckentabell och i PDF:ens teckensnitt och skrivs därför som Ø (U+00D8),
    samma som i index.html. Ritas bara på de blad som står i GENOMF_BLAD (pl['_blad'] sätts av blad_urval)."""
    if pl.get("_blad") not in GENOMF_BLAD:
        return []
    ut = []
    for g in (pl.get("meta") or {}).get("genomforingar") or []:
        k = g.get("kontur") or []
        if len(k) == 4:
            post = {"kontur": (min(k[0], k[2]), min(k[1], k[3]), max(k[0], k[2]), max(k[1], k[3])),
                    "text": str(g.get("text") or "").replace("\r", "").replace("⌀", "Ø").strip()}
            try:
                v = float(g.get("vinkel") or 0.0)
            except (TypeError, ValueError):
                v = 0.0
            if math.isfinite(v) and v:
                post["vinkel"] = v                  # grader moturs runt ytans mitt; saknas fältet är ytan rak som förut
            if g.get("obekraftad"):
                post["obekraftad"] = True           # läget är ett antagande tills beställaren svarat (ytans text säger det)
            tp = g.get("text_pos")
            if isinstance(tp, (list, tuple)) and len(tp) == 2:
                try:
                    post["text_pos"] = (float(tp[0]), float(tp[1]))
                except (TypeError, ValueError):                         # texten utanför huset, inte inne i elrummet)
                    pass
            try:
                tv = float(g.get("text_vinkel") or 0.0)
            except (TypeError, ValueError):
                tv = 0.0
            if math.isfinite(tv) and tv:
                post["text_vinkel"] = tv            # textens vinkel i grader moturs; 90 = lodrätt, läses nerifrån som arkitektens INGÅNG
            if _ar_punkt(g.get("boll")):
                post["boll"] = (float(g["boll"][0]), float(g["boll"][1]))      # kan man tydligare beskriva vad den innehåller»)
                post["boll_text"] = str(g.get("boll_text") or "").replace("\r", "").replace("⌀", "Ø").strip()
            if _ar_punkt(g.get("ror_boll")):       # boll vid sammantagningslinjen med alla rör som går genom ytan, räknade ur markrören (genomf_ror)
                post["ror_boll"] = (float(g["ror_boll"][0]), float(g["ror_boll"][1]))
            ut.append(post)
    return ut


def genomf_vrid(g, p):
    """Punkten p = (x, y) i ytans egna axlar flyttad till världen: vriden g['vinkel'] grader moturs runt ytans mitt. Utan vinkel
    samma punkt. Används när en yta ligger längs en snett ritad vägg (situationsplanen står 29° vriden). Samma i index.html (genomfVrid)."""
    v = g.get("vinkel") or 0.0
    if not v:
        return p
    x0, y0, x1, y1 = g["kontur"]
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    c, sn = math.cos(math.radians(v)), math.sin(math.radians(v))
    dx, dy = p[0] - cx, p[1] - cy
    return (cx + dx * c - dy * sn, cy + dx * sn + dy * c)


def genomf_hornen(g):
    """Ytans fyra hörn i världen, samma ordning som konturen: (x0, y0), (x1, y0), (x1, y1), (x0, y1)."""
    x0, y0, x1, y1 = g["kontur"]
    return [genomf_vrid(g, q) for q in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]


def genomf_skraf_g(g, avstand):
    """genomf_skraf för ytan g, vriden som ytan: linjerna ((x, y), (x, y)) i världen."""
    return [(genomf_vrid(g, a), genomf_vrid(g, b)) for a, b in genomf_skraf(g["kontur"], avstand)]


def genomf_skraf(kontur, avstand):
    """Korsskraff: golv_skraf (45°) och samma linjer speglade i x (135°), så att ytan går att skilja från en golvyta. Samma algoritm i
    index.html (genomfSkraf)."""
    x0, y0, x1, y1 = kontur
    ut = list(golv_skraf(kontur, avstand))
    for a, b in golv_skraf((-x1, y0, -x0, y1), avstand):
        ut.append(((-a[0], a[1]), (-b[0], b[1])))
    return ut


def genomf_text(g, h):
    """Textens rader med baslinjens startpunkt: [(x, y, rad)]. Texten står till höger om ytan med första raden vid ytans överkant;
    h är texthöjden i mm. Ny rad där texten har radbrytning. En yta med boll har ingen text vid sig. Samma regel i index.html (genomfText)."""
    x0, y0, x1, y1 = g["kontur"]
    if not g["text"] or g.get("boll"):      # med boll står texten i förklaringen, inte vid ytan
        return []
    if g.get("text_pos"):
        px, py = g["text_pos"]     # egen riktning; lodrät text (text_vinkel 90) läses nerifrån och nästa rad står till höger
        v = math.radians(g.get("text_vinkel") or 0.0)
        sx, sy = math.sin(v) * GENOMF_RADAVSTAND * h, -math.cos(v) * GENOMF_RADAVSTAND * h
        return [(px + i * sx, py + i * sy, rad) for i, rad in enumerate(g["text"].split("\n"))]
    px, py = genomf_vrid(g, (x1 + 0.8 * h, y1 - h))       # första radens start; en vriden yta har sin text vågrät, så raderna staplas nedåt i världen
    return [(px, py - i * GENOMF_RADAVSTAND * h, rad) for i, rad in enumerate(g["text"].split("\n"))]


PINN_PAPPER_MM = 3.0
STEGE_RAT_TOL = 0.0262      # hur nära rät vinkel ett hörn ska vara för att ritas som stumt hörn (sin 1,5°); samma värde i index.html


def stege_geom(pts, bredd, pinn):
    """Kabelstegens linjer i verklig mm: (kanter, linjer). kanter är kantlinjerna, en tvåpunktslinje per sträcka och sida; linjer är
    ändstreck och tvärstreck.  Andra
    vinklar (mer än STEGE_RAT_TOL från rät) får geringsfog som förut (hörnzonen utan tvärstreck). Ett ben kortare än det som kapas bort
    ritas inte. Fria ändar får ett ändstreck. Samma algoritm finns i index.html
    (stegeGeom) och de två ska ge samma bild."""
    p = []
    for q in pts:
        if not p or (p[-1][0], p[-1][1]) != (q[0], q[1]):
            p.append((float(q[0]), float(q[1])))
    if len(p) < 2 or not bredd or bredd <= 0:
        return [], []
    h = bredd / 2.0
    seg = []
    for a, b in zip(p, p[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        L = math.hypot(dx, dy)
        seg.append((dx / L, dy / L, -dy / L, dx / L))          # riktning, vänsternormal
    n = len(seg)

    def par(x, y, nx, ny):
        return ((x + nx * h, y + ny * h), (x - nx * h, y - ny * h))

    start = [par(p[i][0], p[i][1], seg[i][2], seg[i][3]) for i in range(n)]        # (vänster, höger) vid sträckans början
    slut = [par(p[i + 1][0], p[i + 1][1], seg[i][2], seg[i][3]) for i in range(n)]
    ands, andl = [True] * n, [True] * n                                             # ändstreck vid början och slut
    gers, gerl = [False] * n, [False] * n                                           # geringsfog vid början och slut
    for v in range(1, len(p) - 1):
        a, b = seg[v - 1], seg[v]
        x, y = p[v]
        dot = a[0] * b[0] + a[1] * b[1]
        if abs(dot) < STEGE_RAT_TOL:
            if abs(a[0]) >= abs(a[1]):                  # a är det vågräta benet: det går igenom, b börjar vid dess kant
                slut[v - 1] = par(x + a[0] * h, y + a[1] * h, a[2], a[3])
                start[v] = par(x + b[0] * h, y + b[1] * h, b[2], b[3])
                andl[v - 1], ands[v] = True, False
            else:                                        # b är det vågräta benet: det börjar före hörnet, a stannar mot dess kant
                slut[v - 1] = par(x - a[0] * h, y - a[1] * h, a[2], a[3])
                start[v] = par(x - b[0] * h, y - b[1] * h, b[2], b[3])
                andl[v - 1], ands[v] = False, True
        else:
            ndot = a[2] * b[2] + a[3] * b[3]
            if 1 + ndot < 1e-3:
                nx, ny = a[2] * h, a[3] * h
            else:
                nx, ny = (a[2] + b[2]) / (1 + ndot) * h, (a[3] + b[3]) / (1 + ndot) * h
            fog = ((x + nx, y + ny), (x - nx, y - ny))
            slut[v - 1] = start[v] = fog
            andl[v - 1], ands[v] = False, True
            gerl[v - 1], gers[v] = True, True
    kanter, linjer = [], []
    for i in range(n):
        (vs, hs), (ve, he) = start[i], slut[i]
        a = ((vs[0] + hs[0]) / 2.0, (vs[1] + hs[1]) / 2.0)
        b = ((ve[0] + he[0]) / 2.0, (ve[1] + he[1]) / 2.0)
        dx, dy, nx, ny = seg[i]
        le = (b[0] - a[0]) * dx + (b[1] - a[1]) * dy                     # längd längs benet; <= 0 när benet kortats bort helt
        if le <= 1e-6:
            continue
        kanter.append((vs, ve))
        kanter.append((hs, he))
        if ands[i]:
            linjer.append((vs, hs))
        if andl[i]:
            linjer.append((ve, he))
        celler = max(1, int(math.floor(le / pinn + 0.5)))
        for k in range(1, celler):
            t = le * k / celler
            if (gers[i] and t < h + 0.4 * pinn) or (gerl[i] and le - t < h + 0.4 * pinn):
                continue
            qx, qy = a[0] + dx * t, a[1] + dy * t
            linjer.append(((qx + nx * h, qy + ny * h), (qx - nx * h, qy - ny * h)))
    return kanter, linjer


KOMPIS_TYPER = {"datauttag": ("uttag1", "uttag3", "uttag_dubbel")}      # typ -> vägguttagen som kan vara kompis (uttrycklig lista, inte ur symbolernas bip)
KOMPIS_MAX_MM = 300
TAK_ARMATUR_TYPER = ("armatur", "armatur_pir", "armatur_kok", "armatur_hall", "armatur_wcd", "armpanel", "armpanel_ip65", "armpanel_ip65_dali",
                     "armpanel_pir", "nodbel", "lamputtag")


def _hojd_tal(h):
    """h som tal (int när heltal), None när den saknas eller inte är ett tal."""
    if h is None or h == "":
        return None
    try:
        h = float(h)
    except (TypeError, ValueError):
        return None
    return int(h) if h == int(h) else h


def _hojd_eller_standard(pl, o):
    """Objektets egen höjd, annars typens standard i meta.hojder, annars None (ingen kompis eller rumstyp)."""
    h = _hojd_tal(o.get("h"))
    if h is not None:
        return h
    p = regelverk_hojd(pl, o)
    if p is None:
        h, _ = standardregel_hojd(pl, o)
        if h is not None:
            return h
    else:
        return p["varde"]
    return _hojd_tal(((pl or {}).get("meta", {}).get("hojder") or {}).get(o.get("typ")))


def rum_takhojd(pl, o):
    """Takhöjden i mm för rummet där en takarmatur (TAK_ARMATUR_TYPER) står, ur meta.rum[].takhojd, annars None."""
    if o.get("typ") not in TAK_ARMATUR_TYPER or "x" not in o or "y" not in o:
        return None
    r = rum_post(pl, o["x"], o["y"])
    return _hojd_tal(r.get("takhojd")) if r else None


def kompis_for(pl, o):
    """Vägguttaget som är objektets kompis (närmast, högst KOMPIS_MAX_MM från objektets mitt, samma rotation = samma vägg, med en
    höjd), eller None. Bara typerna i KOMPIS_TYPER; befintliga och dolda uttag och uttag utan läge räknas inte. Kompisens höjd är
    dess egen h eller typens standard, aldrig kompis av kompis."""
    typer = KOMPIS_TYPER.get(o.get("typ"))
    if not typer or o.get("x") is None or o.get("y") is None:
        return None
    rot = float(o.get("rot") or 0) % 360
    bast = None
    for u in (pl or {}).get("objekt", []):
        if u.get("typ") not in typer or u.get("bef") or u.get("dold") or u.get("x") is None or u.get("y") is None:
            continue
        if float(u.get("rot") or 0) % 360 != rot or _hojd_eller_standard(pl, u) is None:
            continue
        d = math.hypot(u["x"] - o["x"], u["y"] - o["y"])
        if d <= KOMPIS_MAX_MM and (bast is None or d < bast[0]):
            bast = (d, u)
    return bast[1] if bast else None


_RUMTYPER = {}


def _rumtyper():
    """rumschecklistor.json: (rumstyper, klasskod -> rumstyp), läst en gång. Tomt när filen inte går att läsa."""
    if not _RUMTYPER:
        try:
            rt = egna_regler.checklistor().get("rumstyper") or {}
        except (OSError, ValueError):
            rt = {}
        _RUMTYPER["rt"] = rt
        _RUMTYPER["kod"] = {k: g for g, v in rt.items() for k in v.get("klasskod", [])}
    return _RUMTYPER["rt"], _RUMTYPER["kod"]


def rumtyp_hojd(pl, o):
    """(höjd, rumstyp) ur rumschecklistor.json för objektets rum, eller (None, ""). Rummet ur meta.rum, rumstypen ur rummets klasskod
    (samma koppling som forslag_el.py); höjden är en punkt på rumstypen med symbol = objektets typ och hojd_mm."""
    if o.get("x") is None or o.get("y") is None:
        return None, ""
    rum = rum_post(pl or {}, o["x"], o["y"])
    rt, kod = _rumtyper()
    g = kod.get(str((rum or {}).get("klasskod") or ""))
    for pu in (rt.get(g) or {}).get("punkter", []) if g else []:
        if pu.get("symbol") == o.get("typ") and _hojd_tal(pu.get("hojd_mm")) is not None:
            return _hojd_tal(pu["hojd_mm"]), g
    return None, ""


def regler_punkter():
    """Punkterna i rumschecklistor.json per id (för skälet bakom ett objekt)."""
    try:
        import bostad                      # lägenhetsbyggaren följer inte med alla utgåvor
    except ImportError:
        return {}
    return bostad.punkter()


def varfor(pl, vad):
    """"""
    import regler
    meta = (pl or {}).get("meta") or {}
    objekt = pl.get("objekt") or []
    post = regler.poster(meta).get(vad)
    pid = vad[len("produkt."):] if vad.startswith("produkt.") else vad
    produkt = regler.produkter().get(pid)
    if post is not None and post.get("vad") == "matt":
        return (f"Regel {vad}: {post.get('varde'):g} mm, nivå {post.get('niva')}. Källa: {post.get('kalla', 'ingen angiven')}\n"
                "Ett utplaceringsmått: det används när objekt placeras ut, så enskilda objekt listas inte.")
    if post is not None:
        styr, egna = [], []
        for o in objekt:
            if "x" not in o:
                continue
            if hojd_med_kalla(pl, o)[1].startswith(f"regel {vad} "):
                styr.append(str(o.get("id")))
            elif _hojd_tal(o.get("h")) is not None:
                prov = {**pl, "meta": {**meta, "regelverk": True}}
                if hojd_med_kalla(prov, {k: v for k, v in o.items() if k != "h"})[1].startswith(f"regel {vad} "):
                    egna.append(str(o.get("id")))
        ut = [f"Regel {vad}: {post.get('varde'):g} mm, nivå {post.get('niva')}. Källa: {post.get('kalla', 'ingen angiven')}",
              f"Styr {len(styr)} objekt: {', '.join(styr) or 'inga'}"]
        if egna:
            ut.append(f"{len(egna)} objekt har egen höjd och följer inte regeln: {', '.join(egna[:20])}" + (" …" if len(egna) > 20 else ""))
        return "\n".join(ut)
    if produkt is not None:
        har = [str(o.get("id")) for o in objekt if o.get("produkt") == pid]
        h = produkt.get("hojd_mm")
        return (f"Produkt {pid}: {produkt.get('namn')}, " + (f"{h:g} mm" if h is not None else "höjd saknas") + f". Källa: {produkt.get('kalla', 'ingen angiven')}\n"
                f"Objekt med produkten: {', '.join(har) or 'inga'}")
    o = next((o for o in objekt if str(o.get("id")) == vad), None)
    if o is None:
        return f"Hittar varken objekt, regel eller produkt «{vad}»."
    skal = []
    for nyckel, rubrik in (("finns", "Finns"), ("plats", "Står där"), ("hojd", "Höjd"), ("grupp", "Grupp")):
        s = (o.get("skal") or {}).get(nyckel)
        if s:
            try:
                import bostad
                antaganden = bostad.ANTAGANDEN
            except ImportError:
                antaganden = {}
            text = (regler_punkter().get(s[0]) or {}).get("text") or antaganden.get(s[0], (None, ""))[1]
            skal.append(f"{rubrik}: {s[0]} ({s[1]})" + (f" {text[:110]}" if text else ""))
    plats = o.get("regelplats")
    if plats and o.get("x") is not None and math.dist(plats, (o["x"], o["y"])) > 35:
        skal.append(f"Flyttad sedan regeln placerade den (regeln gav {plats[0]}, {plats[1]}): skälet för platsen gäller inte längre.")
    rum = rum_post(pl, o["x"], o["y"]) if o.get("x") is not None else None
    ut = [f"{vad}: {o.get('typ')}" + (f", produkt {o['produkt']}" if o.get("produkt") else ""),
          f"Rum: {rum.get('namn') or '?'} (klasskod {rum.get('klasskod') or 'saknas'}, typ {', '.join(sorted(rum_typer(rum))) or 'okänd'})" if rum else "Rum: inget",
          f"Verksamhet: {CFG.get('verksamhet') or 'inte angiven'}"]
    h, kalla = hojd_med_kalla(pl, o) if "x" in o else (None, "")
    namn = lambda k: {"egen": "objektets egen höjd", "standard": "projektets standardhöjd för symbolen"}.get(k, k)
    ut.append(f"Gäller: {h:g} mm, {namn(kalla)}" if h is not None else "Ingen källa anger någon höjd.")
    if kalla == "egen":
        h2, k2 = hojd_med_kalla(pl, {k: v for k, v in o.items() if k != "h"})
        if h2 is not None:
            ut.append(f"Utan den: {h2:g} mm, {namn(k2)}")
    if not meta.get("regelverk"):
        ut.append("Projektet har inte regelverket påslaget, så reglerna i regler.json används inte här.")
    return "\n".join(ut + skal)


def standardregel_hojd(pl, o):
    """Punkterna i objektets rumstyp (rummets klasskod) och i grupper med
    "galler_alla_rum" gäller objektets symbol (symbol eller symboler). Absolut höjd: hojd_mm. Relativ höjd mot "tak": rummets takhojd plus
    avstand_mm, och ingen höjd när rummet saknar takhojd. Andra referenser räknas inte. Utan flagga, utan rum eller utan träff: (None, "")."""
    if not ((pl or {}).get("meta") or {}).get("hojdregler") or o.get("x") is None or o.get("y") is None:
        return None, ""
    typ = o.get("typ")
    rum = rum_post(pl or {}, o["x"], o["y"])
    rt, kod = _rumtyper()
    g = kod.get(str((rum or {}).get("klasskod") or ""))
    for namn, blk in rt.items():
        if namn != g and not blk.get("galler_alla_rum"):
            continue
        for pu in blk.get("punkter", []):
            if not pu.get("standard") or typ not in {pu.get("symbol"), *(pu.get("symboler") or [])}:
                continue
            if pu.get("referens") is None and _hojd_tal(pu.get("hojd_mm")) is not None:
                hojd = _hojd_tal(pu["hojd_mm"])
                if pu.get("regel_id"):                  # värdet bor i regler.json (och kundens/projektets meta.regler)
                    import regler
                    post = regler.poster(pl.get("meta"), rum_post(pl, o["x"], o["y"])).get(pu["regel_id"])
                    hojd = post["varde"] if post else hojd
                return hojd, f"regel {pu['id']}"
            if pu.get("referens") == "tak" and isinstance(pu.get("avstand_mm"), int):
                th = _hojd_tal((rum or {}).get("takhojd"))
                if th is not None:
                    return th + pu["avstand_mm"], f"regel {pu['id']}"
    return None, ""


def regelverk_hojd(pl, o):
    """Höjdposten ur regler.py för objektet, eller None. Bara i en placering med meta.regelverk; ett objekt med eget
    `andamal` (uttag för en viss apparat) följer ingen allmän regel. Rumstypen ur klasskoden, annars ur rummets namn."""
    meta = (pl or {}).get("meta") or {}
    if not meta.get("regelverk") or o.get("x") is None or o.get("y") is None:
        return None
    import regler
    if o.get("produkt") and o["produkt"] != "vagg":            # produktens höjd går före rummets
        i = "produkt." + o["produkt"]
        egen = regler.poster(meta, rum_post(pl, o["x"], o["y"])).get(i)      # kundens, projektets eller rummets värde
        if egen:
            return egen
        d = regler.produkter().get(o["produkt"]) or {}
        if d.get("hojd_mm") is None:
            return None
        return {"id": i, "varde": d["hojd_mm"], "niva": d.get("status") or "katalog"}
    if o.get("andamal") or o.get("forbrukare"):
        return None
    rum = rum_post(pl, o["x"], o["y"])
    if rum is None:
        return None
    typer = rum_typer(rum)
    if o.get("typ") == "uttag1" and "KOK" in typer and not o.get("produkt"):
        return None                                            # ett omärkt enkeluttag i ett kök kan vara en apparats
    return regler.hojdregel(meta, rum, o.get("typ"), typer)


def rum_typer(rum):
    """Rumstyperna för en post i meta.rum: ur klasskoden, annars ur namnet; BOSTADSRUM för sovrum, vardagsrum och allrum."""
    import rumskrav
    kod = str(rum.get("klasskod") or "").upper()
    typer = rumskrav._typer(str(rum.get("namn") or ""), {kod} if kod else set(), False, _rumtyper()[0])
    typer = set(typer)
    typer |= {t for t, blk in _rumtyper()[0].items() if kod and kod in (blk.get("klasskod") or [])}   # registret gäller, även utan namnmönster
    namn = str(rum.get("namn") or "").lower()
    if kod in ("SOV", "ALL", "VARD") or re.search(r"\b(sovrum|vardagsrum|allrum)\b", namn):
        typer.add("BOSTADSRUM")
    if re.search(r"\b(balkong|uteplats|altan|terrass)", namn):
        typer.add("UTE")
    return typer


def produkt_varningar(pl):
    """En rad per objekt vars produkt inte finns, har fel symbol eller står i ett rum produkten inte hör hemma i."""
    import regler
    P, ut = regler.produkter(), []
    for o in pl.get("objekt", []):
        if not o.get("produkt") or o.get("bef") or o.get("dold"):
            continue
        vem, d = o.get("id") or o.get("typ"), P.get(o["produkt"])
        if d is None:
            ut.append(f"Produkt: {vem} har okänd produkt «{o['produkt']}».")
            continue
        symboler = d["symbol"] if isinstance(d["symbol"], list) else [d["symbol"]]
        if o.get("typ") not in symboler:
            ut.append(f"Produkt: {vem} är {d['namn'].lower()} men ritat med symbolen {o.get('typ')}.")
        rum = rum_post(pl, o["x"], o["y"]) if o.get("x") is not None else None
        if d.get("rum") and rum is not None and not set(d["rum"]) & rum_typer(rum):
            ut.append(f"Produkt: {vem} är {d['namn'].lower()} men står i {rum.get('namn')}.")
    return ut


def skap_uttag(pl):
    """Uttag vid skåpen på arkitektens plan (skap.py). Ändrar pl."""
    import regler
    import skap
    if not CFG.get("pdf") or not CFG.get("visa_pt"):
        raise SystemExit("Skåpen läses ur underlagets PDF; projektet saknar pdf eller visa_pt.")
    meta = pl.get("meta") or {}
    bak = json.loads(BAKGRUND_FIL.read_text(encoding="utf-8"))
    H, V = vagglinjer(bak.get("figurer", []), bak.get("lagernamn") or [])
    s = float(pl.get("ritningsskala", CFG["ritningsskala"]))
    avstand = (UTTAG_RYGG_PAPPER + UTTAG_VAGGLUCKA_PAPPER) * s
    P = regler.produkter()
    grannar = {d["granne"] for d in P.values() if d.get("granne")}
    return skap.uttag(pl, skap.las(CFG["pdf"], CFG, int(CFG.get("sida", 0)), meta, grannar), P, H, V, avstand)


KLASSKOD_ORD = (("KÖK", r"kök|kokvrå|pentry"), ("SOV", r"sovrum"), ("VARD", r"vardagsrum"), ("ALL", r"allrum"), ("WCD", r"wc/d"),
                ("BAD", r"badrum"), ("WC", r"wc(?!/)"), ("KORR", r"\w*korridor\w*|loftgång"), ("HALL", r"hall"), ("TRAPP", r"trapphus"),
                ("FRD", r"förråd|lager"), ("ELC", r"elcentral|elrum|teknikrum|undercentral"),
                ("RWC", r"rwc"), ("OMKL", r"omkl\w*"), ("PERS", r"personal\w*"), ("PASS", r"passage"), ("KYL", r"kyl\w*|frys\w*"),
                ("STÄD", r"st|städ\w*"), ("LEK", r"lek\w*"), ("MAT", r"matsal|sittdel"), ("DISK", r"disk|diskrum"))


def klasskoder_ur_namn(pl):
    """Sätter meta.rum[].klasskod där den saknas och namnet pekar ut exakt en rumstyp. Ett sammanslaget rum lämnas utan.
    Returnerar {satta: {namn: kod}, utan: [namn]}."""
    satta, utan = {}, []
    for r in (pl.get("meta") or {}).get("rum") or []:
        if r.get("klasskod"):
            continue
        namn = str(r.get("namn") or "")
        koder = {kod for kod, m in KLASSKOD_ORD if re.search(rf"(?<!\w)(?:{m})(?!\w)", namn, re.I)}
        if "HALL" in koder and not re.search(r"lgh|lägenhet|bostad", namn, re.I):
            koder.discard("HALL")
        if len(koder) == 1:
            r["klasskod"] = satta[namn] = koder.pop()
        else:
            utan.append(namn)
    return {"satta": satta, "utan": utan}


RECEPT_FIL = Path(__file__).resolve().parent / "rumsrecept.json"


def _plan_ord(beteckningar, meta):
    import skap
    if not CFG.get("pdf") or not CFG.get("visa_pt"):
        raise SystemExit("Beteckningarna läses ur underlagets PDF; projektet saknar pdf eller visa_pt.")
    return [s for s in skap.las(CFG["pdf"], CFG, int(CFG.get("sida", 0)), meta, set(beteckningar)) if s["bet"] in beteckningar]


def _ankare(rum, ord_):
    x0, y0, x1, y1 = rum["kontur"]
    i = [s for s in ord_ if min(x0, x1) <= s["x"] <= max(x0, x1) and min(y0, y1) <= s["y"] <= max(y0, y1)]
    return (i[0]["x"], i[0]["y"]) if len(i) == 1 else None


def recept_lar(pl, rumsnamn, namn, bet="KM"):
    """Sparar receptet `namn` i rumsrecept.json ur rummet `rumsnamn`. Hållpunkten är beteckningen `bet` i rummet."""
    import recept
    klasskoder_ur_namn(pl)
    rum = next((r for r in (pl.get("meta") or {}).get("rum") or [] if r.get("namn") == rumsnamn), None)
    if rum is None:
        raise SystemExit(f"Inget rum heter «{rumsnamn}».")
    a = _ankare(rum, _plan_ord([bet], pl.get("meta")))
    if a is None:
        raise SystemExit(f"Rummet har inte exakt en beteckning «{bet}» på arkitektens plan.")
    try:
        alla = json.loads(RECEPT_FIL.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        alla = {"_om": "Rumsrecept: vad ett rum innehåller, lärt ur ett färdigt rum (recept.py).", "recept": {}}
    for p in (r_ := recept.lar(pl, rum, a, bet, namn))["objekt"]:
        _satt_produkt(p, rum)
    alla["recept"][namn] = {**r_, "kalla": f"{pl.get('projekt', '')}, rummet {rumsnamn}"}
    RECEPT_FIL.write_text(json.dumps(alla, ensure_ascii=False, indent=1), encoding="utf-8")
    return alla["recept"][namn]


def _satt_produkt(p, rum):
    """Sätter `produkt` i en receptpost när exakt en produkt i produkter.json har symbolen, höjden och får stå i rummet."""
    import regler
    if p.get("produkt") or p.get("h") in (None, ""):
        return
    typer = rum_typer(rum)
    k = [i for i, d in regler.produkter().items() if d.get("hojd_mm") == p["h"] and (not d.get("rum") or set(d["rum"]) & typer)
         and p["typ"] in (d["symbol"] if isinstance(d["symbol"], list) else [d["symbol"]])]
    if len(k) == 1:
        p["produkt"] = k[0]


def recept_fyll(pl, namn):
    """Lägger receptet i alla rum med samma klasskod. Ändrar pl (rummens klasskod sätts inte i filen)."""
    import recept
    r = json.loads(RECEPT_FIL.read_text(encoding="utf-8"))["recept"].get(namn)
    if r is None:
        raise SystemExit(f"Receptet «{namn}» finns inte i {RECEPT_FIL.name}.")
    prov = copy.deepcopy(pl)
    klasskoder_ur_namn(prov)
    ord_ = _plan_ord([r["ankare"]["bet"]], pl.get("meta"))
    ut = {"fyllda": {}, "inget_att_lagga": [], "gar_inte_att_vanda": []}
    for rum in (prov.get("meta") or {}).get("rum") or []:
        if rum.get("klasskod") != r.get("klasskod"):
            continue
        n = recept.fyll(pl, rum, r, _ankare(rum, ord_))
        if n is None:
            ut["gar_inte_att_vanda"].append(rum["namn"])
        elif n:
            ut["fyllda"][rum["namn"]] = n
        else:
            ut["inget_att_lagga"].append(rum["namn"])
    if ut["fyllda"]:
        tilldela_id(pl)
        recept.koppla(pl)
        klass = {x.get("namn"): x.get("klasskod") for x in (prov.get("meta") or {}).get("rum") or []}
        pm = {**pl, "meta": {**(pl.get("meta") or {}), "rum": [{**x, "klasskod": klass.get(x.get("namn"))} for x in (pl.get("meta") or {}).get("rum") or []]}}
        for o in pl["objekt"]:                      # en höjd som en regel ändå ger ska inte låsas på objektet
            if o.get("anm") == f"Ur rumsreceptet {r['namn']}." and o.get("h") not in (None, "") and "x" in o:
                p = regelverk_hojd(pm, {k: v for k, v in o.items() if k != "h"})
                if p and p["varde"] == _hojd_tal(o["h"]):
                    del o["h"]
    return ut


def dorrar_in(pl):
    """Sätter meta.rum[].dorr ur beteckningarna på planen och projektfilens dorrtyper."""
    import recept
    typer = CFG.get("dorrtyper") or {}
    if not typer:
        raise SystemExit("Projektfilen saknar dorrtyper, till exempel {\"D9\": {\"bredd\": 900, \"hojd\": 2100}}.")
    ord_ = _plan_ord(list(typer), pl.get("meta"))
    ut = {}
    for rum in (pl.get("meta") or {}).get("rum") or []:
        bet = recept.dorr_for_rum(rum, ord_)
        if bet:
            rum["dorr"] = ut[rum["namn"]] = recept.dorruppgift(rum, bet, typer)
    return ut


def forutsattningar_rapport(pl):
    """(poster, text): saknade mått, antagandena i stället och frågorna (forutsattningar.py)."""
    import forutsattningar
    import regler
    if not CFG.get("pdf") or not CFG.get("visa_pt"):
        ord_ = []
    else:
        import re as _re
        import skap
        alla = {s for s in (CFG.get("dorrtyper") or {})}
        alla |= {w[4] for w in _pdf_ord() if _re.fullmatch(CFG.get("dorr_monster") or r">?F?D\d{1,2}", w[4])}
        ord_ = [dict(s, bet=s["bet"].lstrip(">")) for s in skap.las(CFG["pdf"], CFG, int(CFG.get("sida", 0)), pl.get("meta"), alla) if s["bet"] in alla]
    if not ord_:          # PDF:en saknar beteckningarna som text: läs dem ur ritningens bakgrund
        import re as _re
        monster = CFG.get("dorr_monster") or r">?F?D\d{1,2}"
        ord_ = [{"bet": t["t"].lstrip(">")} for t in (las_bakgrund() or {}).get("texter") or [] if _re.fullmatch(monster, str(t.get("t")))]
    egna = list(CFG.get("fragor") or [])
    if not ord_ and CFG.get("dorrtyper") and not CFG.get("dorrar_saknas_pa_plan"):
        egna.append("Dörrbeteckningarna kunde inte läsas ur planen; dörrarna är inte räknade.")
    tak = (CFG.get("arbetsmodell") or {}).get("takhojd")          # projektets takhöjd gäller rum utan egen
    rum = [dict(r, takhojd=r.get("takhojd") or tak) for r in (pl.get("meta") or {}).get("rum") or []
           if r.get("namn") not in (CFG.get("takhojd_fragad") or [])]
    p = forutsattningar.lista(ord_, CFG.get("dorrtyper") or {}, rum, regler.matt(pl.get("meta")), egna)
    utan = [(namn, antagen_hojd(pl, o), o.get("typ") in TAK_ARMATUR_TYPER) for o, namn in utan_hojd(pl)]
    har_rum, antag = bool((pl.get("meta") or {}).get("rum")), regler.matt(pl.get("meta"))
    har_dorrar = bool(ord_ or CFG.get("dorrtyper") or CFG.get("dorrar_saknas_pa_plan"))
    under = forutsattningar.underlagsposter(har_rum, har_dorrar, antag)
    takfraga = not har_rum or any(x["vad"] == "Jag hittar inte takhöjden." for x in p)
    p = under + p + (forutsattningar.hojdposter(utan, har_rum, takfraga) if utan or not har_rum else [])
    return p, forutsattningar.text(p)


def underlag_fil():
    return Path(PLACERING_FIL).with_name("underlag_lage.json")


def nyare_underlagsfiler():
    """Ritningar i underlagsmappen som är nyare än det sparade läget: kommit men inte inlagda."""
    if not underlag_fil().exists() or not CFG.get("pdf"):
        return []
    mapp = Path(CFG["pdf"]).parent
    t = underlag_fil().stat().st_mtime
    return sorted(f.name for f in mapp.rglob("*") if f.suffix.lower() in (".pdf", ".dwg", ".dxf", ".ifc") and f.stat().st_mtime > t)


def underlag_andring():
    """(jämförelse, sparad bild, nuläget) mot det sparade underlagsläget, eller None när inget är sparat."""
    import underlagsbevakning as u
    if not underlag_fil().exists():
        return None
    fore = json.loads(underlag_fil().read_text(encoding="utf-8"))
    nu = u.lage(las_bakgrund(), CFG)
    nu = json.loads(json.dumps(nu))          # samma form som den sparade
    return u.jamfor(fore, nu), fore, nu


def underlag_rapport(tillampa=False, spara=False):
    """Text om vad underlaget ändrat. tillampa flyttar det som har en tydlig koppling (med säkerhetskopia) och sparar det nya läget."""
    import regler
    import underlagsbevakning as u
    pl = las_placering()
    r = underlag_andring()
    nu = json.loads(json.dumps(u.lage(las_bakgrund(), CFG)))
    skriv = lambda: underlag_fil().write_text(json.dumps(nu, ensure_ascii=False), encoding="utf-8")
    if r is None or spara:
        skriv()
        return f"Underlagsläget sparat: {len(nu['dorrar'])} dörrar, {len(nu['vaggar'])} väggytor, {len(nu['rum'])} rumsnamn."
    j, fore, _ = r
    nyare = nyare_underlagsfiler()
    obs = f" Nyare filer i underlagsmappen, ännu inte inlagda: {', '.join(nyare[:6])}." if nyare else ""
    if not u.andrat(j):
        return "Underlaget är oförändrat sedan läget sparades." + obs
    if tillampa and (skal := u.misstankt(j, fore)):
        return f"Inget ändrat: {skal}. Kontrollera att det nya underlaget har samma origo och skala, och kör --underlag."
    ut, gjort, fragor = u.atgarder(pl, fore, nu, over_dorr=regler.matt(pl.get("meta")).get("larm.lampa_over_dorr", u.OVER_DORR))
    d, v = j["dorrar"], j["vaggar"]
    rader = [f"Ändrat underlag: dörrar {len(d['flyttade'])} flyttade, {len(d['andrade'])} med nya mått, {len(d['borta'])} borta, {len(d['nya'])} nya; "
             f"väggytor {len(v['borta'])} borta, {len(v['nya'])} nya" + (f"; takhöjd {j['takhojd'][0]} → {j['takhojd'][1]}" if j["takhojd"] else "") + "."]
    rader += [("Gjort:" if tillampa else "Skulle göras:")] + [f"  {x}" for x in gjort or ["inget"]]
    rader += ["Frågor:"] + [f"  {i}. {x}" for i, x in enumerate(fragor, 1)]
    import antaganden
    mapp, plan = UPPDRAG_ROT / str(CFG.get("_id") or "").split("/")[0], (CFG.get("arbetsmodell") or {}).get("vaning") or "planen"
    status = antaganden.las_status(mapp) if CFG.get("_id") else {}
    oppna = [r for r in antaganden.lista(antaganden.poster({plan: CFG}, {plan: pl}), status) if r[2] != "bekräftat"]
    rader += ["Inte bekräftat, stäm av mot det nya underlaget:"] + [f"  {n}: {v} ({st})" for n, v, st, _, _ in oppna] if oppna else []
    if tillampa:
        fil = Path(PLACERING_FIL)
        (fil.parent / "_backup").mkdir(exist_ok=True)
        shutil.copy2(fil, fil.parent / "_backup" / f"{fil.stem}_{time.strftime('%Y-%m-%d_%H%M%S')}_fore_nytt_underlag.json")
        fil.write_text(json.dumps(ut, ensure_ascii=False, indent=1), encoding="utf-8")
        skriv()
    return "\n".join(rader)


def _pdf_ord():
    import pymupdf
    return pymupdf.open(str(CFG["pdf"]))[int(CFG.get("sida", 0))].get_text("words")


def regler_rapport(pl, slapp=False):
    """Vilka uttag som följer en höjdregel. `slapp` slår på meta.regelverk och tar bort den egna höjden där den är lika
    med regelns, så att uttaget sedan följer regeln. Allt annat behåller sin egen höjd."""
    prov = {**pl, "meta": {**(pl.get("meta") or {}), "regelverk": True}}
    ut = {"foljer_regeln": [], "lika_med_regeln": [], "egen_hojd_annan": [], "utan_regel": []}
    for o in pl.get("objekt", []):
        if not str(o.get("typ", "")).startswith("uttag") or o.get("bef") or o.get("dold"):
            continue
        p, h = regelverk_hojd(prov, o), _hojd_tal(o.get("h"))
        if p is None:
            ut["utan_regel"].append(o.get("id"))
        elif h is None:
            ut["foljer_regeln"].append(o.get("id"))
        elif h == p["varde"]:
            ut["lika_med_regeln"].append(o.get("id"))
            if slapp:
                del o["h"]
        else:
            ut["egen_hojd_annan"].append(o.get("id"))
    if slapp:
        pl.setdefault("meta", {})["regelverk"] = True
    return {"antal": {k: len(v) for k, v in ut.items()}, "slappta": slapp, "id": ut}


def hojd_med_kalla(pl, o):
    """(höjd i mm eller None, källa): 'egen', 'kompis XD101-37', 'rumstyp BOSTADSRUM', 'regel BR-4', 'takhöjd i rummet', 'standard' eller ''."""
    h = _hojd_tal(o.get("h"))
    if h is not None:
        return h, "egen"
    if o.get("typ") in KOMPIS_TYPER:
        u = kompis_for(pl, o)
        if u is not None:
            return _hojd_eller_standard(pl, u), f"kompis {u.get('id') or u.get('typ')}"
        h, g = rumtyp_hojd(pl, o)
        if h is not None:
            return h, f"rumstyp {g}"
    p = regelverk_hojd(pl, o)
    if p is not None:
        return p["varde"], f"regel {p['id']} ({p['niva']})"
    h, kalla = standardregel_hojd(pl, o)
    if h is not None:
        return h, kalla
    h = rum_takhojd(pl, o)
    if h is not None:
        return h, "takhöjd i rummet"
    h = _hojd_tal(((pl or {}).get("meta", {}).get("hojder") or {}).get(o.get("typ")))
    return (h, "standard") if h is not None else (None, "")


def utan_hojd(pl):
    """[(objekt, symbolens namn)] för apparaterna som saknar höjd (inte linjer, texter, dolda eller symboler som inte exporteras)."""
    sy = {s["id"]: s for s in symboler()}
    return [(o, sy.get(o.get("typ"), {}).get("namn") or str(o.get("typ"))) for o in (pl or {}).get("objekt") or []
            if not (o.get("pts") or o.get("typ") == "text" or o.get("dold") or sy.get(o.get("typ"), {}).get("ifc") == "")
            and hojd_av(pl, o) is None]


def antagen_hojd(pl, o):
    """Antagen höjd för ett objekt utan höjd (forutsattningar.antagen_hojd), eller None."""
    import forutsattningar
    import regler
    return forutsattningar.antagen_hojd(o.get("typ"), regler.matt((pl or {}).get("meta")), STANDARDHOJDER_MM, TAK_ARMATUR_TYPER)


def hojd_for_export(pl, o):
    """(höjd, källa) för IFC-filen: som på ritningen, och annars den antagna höjden märkt som antagen."""
    h, kalla = hojd_med_kalla(pl, o)
    if h is None:
        import forutsattningar
        h = antagen_hojd(pl, o)
        kalla = "" if h is None else forutsattningar.ANTAGEN
    return h, kalla


def hojd_av(pl, o):
    """Höjd i mm över golv för objektet enligt rangordningen ovan (egen höjd, kompis, rumstyp, rummets takhöjd, typens standard), eller None."""
    return hojd_med_kalla(pl, o)[0]


def tusental(n):
    """5000 -> '5 000' (vanligt blanksteg, så att PDF-typsnittet klarar det)."""
    return f"{int(round(n)):,}".replace(",", " ")


HOJD_REF = "ÖG"


def uk_text(h):
    """' UK 5 000 ÖG' för en etikett, tom sträng utan höjd."""
    return f" UK {tusental(h)} {HOJD_REF}" if h is not None else ""


def stege_etikett(o, s, h=None):
    """(x, y, text) för kabelstegens etikett, eller None.  Läget står i o['etikett'] om
    generatorn satt det, annars ovanför första punkten. h = underkantens höjd i mm över golv (hojd_av), läggs
    till som ' UK 5 000 ÖG'."""
    if not o.get("bredd"):
        if o.get("text") or o.get("grupp"):
            p = o["pts"][0]
            return (p[0], p[1] + 1.2 * s, "KABELSTEGE " + _grupptext(o))
        return None
    if o.get("lodrat"):
        txt = "KS " + str(int(o["bredd"])) + (" " + _grupptext(o) if _grupptext(o) else "") + " VERTIKAL"
    else:
        txt = "KS " + str(int(o["bredd"])) + (" " + _grupptext(o) if _grupptext(o) else "") + uk_text(h)
    if o.get("etikett"):
        return (o["etikett"][0], o["etikett"][1], txt)
    p = o["pts"][0]
    return (p[0], p[1] + o["bredd"] / 2 + 0.6 * s, txt)


KS_STANDARD_BREDD = 600       # mm


def ks_standard(pl):
    """"""
    if not CFG.get("ritningsblock"):
        return None
    m = (pl or {}).get("meta") or {}
    uk = hojd_av(pl, {"typ": "kabelstege"})
    if uk is None:
        return None
    try:
        bredd = int(float(m.get("ks_standard_bredd") or KS_STANDARD_BREDD))
    except (TypeError, ValueError):
        return None
    return bredd, uk


def ks_ar_standard(pl, o):
    """Sant när kabelstegen har standardens bredd och höjd (ks_standard) och därför ingen text i planen. En lodrät stege är aldrig standard."""
    std = ks_standard(pl)
    if not std or o.get("typ") != "kabelstege" or o.get("lodrat") or not o.get("bredd"):
        return False
    return int(float(o["bredd"])) == std[0] and hojd_av(pl, o) == std[1]


def stege_etikett_i_plan(pl, o, s):
    """(x, y, text) som ritas vid stegen i planen, eller None: en standardstege (ks_ar_standard) och en stege med boll har ingen text vid sig."""
    if har_boll(o) or ks_ar_standard(pl, o):
        return None
    return stege_etikett(o, s, hojd_av(pl, o))


BOLL_DIAMETER_PAPPER_MM = 3.5
BOLL_SIFFRA_PAPPER_MM = 2.7        # siffrans teckenstorlek; versalhöjden 0,72 × 2,7 = 1,9 mm
BOLL_LINJE_PT = 0.72               # ringens, linjens och snedstreckets bredd
BOLL_LINJE_PAPPER_MM = 3.0         # linjen från ringens kant till objektet
BOLL_STRECK_PAPPER_MM = 1.5        # snedstrecket där linjen möter en ledning
BOLL_FRI_PAPPER_MM = 0.5           # minsta glipa mellan en ring och en annan linje, symbol eller ring
BOLL_LINJE_MAX_PAPPER_MM = 15.0
BOLL_STOR_PAPPER_MM = 1.0          # en linje (ledning, symbolkant, vägg i underlaget) eller ring vars avstånd till ringens kant är mindre än så stör ringen: den läses som att ringen hör till linjen
BOLL_STEG_PAPPER_MM = 0.5          # steget när ringen provas längre ut efter en plats med mindre omkring sig
BOLL_KORS_VIKT = 25.0              # kostnaden för att bollens linje går över n ledningar är BOLL_KORS_VIKT · n²: 25, 100, 225 (en ledning tätt intill ringen kostar 10)
BOLL_ALT_ANTAL = 24                # så många platser längs objektets kant prövas när linjen från den första platsen går över en ledning
BOLL_ALT_LINJE_MAX_PAPPER_MM = 10.0
BOLL_LUFT_PAPPER_MM = 0.8
BOLL_GLAPP_PAPPER_MM = 0.6
BOLL_GLAPP_MIN_LINJE_PAPPER_MM = 4.0      # en linje kortare än så (4 mm på papperet, 200 mm vid 1:50) får inget glapp: bitarna blir streck på ett par mm, och en kort pinne över en kabel läses bättre hel
BOLL_MIN_BIT_PAPPER_MM = 0.8
BOLL_GRANNE_PAPPER_MM = 16.0


def boll_text(pl, o, s):
    """Texten som bollen står för: det som annars hade stått vid objektet. En lodrät stege får sina höjder (h till h_ovre) med i texten."""
    if o.get("typ") == "kabelstege":
        e = stege_etikett(o, s, hojd_av(pl, o))
        t = e[2] if e else ""
        if t and o.get("lodrat") and o.get("h_ovre") not in (None, ""):
            t += f" {tusental(float(o.get('h') or 0))} till {tusental(float(o['h_ovre']))} {HOJD_REF}"
        return t
    sym = next((x for x in symboler() if x["id"] == o.get("typ")), None)
    return str(o.get("text") or (sym or {}).get("namn") or "").strip()


def _narmast_pa_linje(p, pts):
    """Punkten på polylinjen pts som ligger närmast p."""
    bast, bp = float("inf"), (pts[0][0], pts[0][1])
    for a, b in zip(pts, pts[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2))
        q = (a[0] + t * dx, a[1] + t * dy)
        d = math.hypot(p[0] - q[0], p[1] - q[1])
        if d < bast:
            bast, bp = d, q
    return bp


def linje_streckad(o):
    """"""
    return bool(o.get("streckad")) and o.get("typ") != "busskabel"


KABELMARKEN = {"datakabel": "64", "busskabel": "81"}      # BSAB-systemkoden: 64 telesystem, 81 styr- och övervakningssystem
KABELMARKE_PAPPER_MM = 1.8           # siffrans höjd
KABELMARKE_LUFT_PAPPER_MM = 0.5      # luft mellan siffran och linjens ändar i glappet
KABELMARKE_REST_PAPPER_MM = 1.5      # så mycket linje ska synas på var sida om glappet
KABELMARKE_GLES_PAPPER_MM = 40.0     # samma nummer i rak fortsättning närmare än så skrivs en gång


def busskablar(pl):
    """Kablarna som M-Bus-linjerna på planen anger; ett rör med en av dem bär M-Bus-kabeln."""
    return {o.get("kabel") for o in pl.get("objekt", []) if o.get("typ") == "busskabel" and o.get("kabel")}


def kabelmarke(o, buss=()):
    """Numret i ledningens glapp, "" för ingen siffra. Objektets `kabelmarke` går före (ett rör för data får "64"); datakabel och
    M-Bus-kabel har sina nummer av typen och ett teleror med M-Bus-kabeln (`buss`, busskablar) får M-Bus-numret."""
    if o.get("typ") not in KABELLINJER or o.get("bef") or o.get("dold") or len(o.get("pts") or []) < 2:
        return ""
    if o.get("kabelmarke") is not None:
        return str(o["kabelmarke"]).strip()
    if o["typ"] in KABELMARKEN:
        return KABELMARKEN[o["typ"]]
    if o["typ"] == "teleror" and o.get("kabel") in buss:
        return KABELMARKEN["busskabel"]
    return ""


def _kabelmarke_kablar(pl):
    """{nummer: [kabeltexter]} för ledningarna i pl. Datakabelns typ står i projektfilen (datakabel_typ), de andras i fältet kabel;
    projektfilens `kabelmarken` {nummer: text} går före."""
    buss, ut = busskablar(pl), {}
    for o in pl.get("objekt", []):
        nr = kabelmarke(o, buss)
        if not nr:
            continue
        text = str((CFG.get("kabelmarken") or {}).get(nr) or "").strip()
        if not text:
            if nr == KABELMARKEN["datakabel"]:
                text = str(CFG.get("datakabel_typ") or "Datakabel").strip()
            elif o.get("kabel"):
                text = f"IMD-kabel {o['kabel']}" if nr == KABELMARKEN["busskabel"] else str(o["kabel"])
        lista = ut.setdefault(nr, [])
        if text and text not in lista:
            lista.append(text)
    return ut


def kabelmarke_forklaring(pl):
    """[(nummer, kabeltext)] till förklaringen, i nummerordning."""
    ut = _kabelmarke_kablar(pl)
    return [(nr, " / ".join(ut[nr])) for nr in sorted(ut, key=lambda n: (len(n), n))]


def dold_ledning_varningar(pl):
    """M-Bus-kabeln under datatjockisen)."""
    delade, delar = linje_sammantagning(pl)
    tjocka = [(d["pts"][0], d["pts"][-1]) for d in delar if d["antal"] > 1]
    ut = []
    for o in pl.get("objekt", []):
        if o.get("typ") not in KABELLINJER or o.get("dold") or o.get("bef") or id(o) in delade:
            continue
        for a, b in zip(o.get("pts") or [], (o.get("pts") or [])[1:]):
            L = math.hypot(b[0] - a[0], b[1] - a[1])
            if L < 1.0:
                continue
            ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
            tvars = lambda q: abs((q[0] - a[0]) * uy - (q[1] - a[1]) * ux)
            langs = lambda q: (q[0] - a[0]) * ux + (q[1] - a[1]) * uy
            if any(tvars(c) < 1.0 and tvars(e) < 1.0 and min(L, max(langs(c), langs(e))) - max(0.0, min(langs(c), langs(e))) > 200.0 for c, e in tjocka):
                ut.append(f"Dold ledning under tjockisen: {o.get('id') or o.get('typ')}. Lägg den bredvid.")
                break
    return ut


def kabelmarke_varningar(pl):
    """Ett nummer ska stå för en kabel, annars säger förklaringen inte vilken det är."""
    ut = []
    for nr, texter in sorted(_kabelmarke_kablar(pl).items()):
        if len(texter) > 1:
            ut.append(f"Kabelmärke {nr} står för olika kablar: {' och '.join(texter)}.")
        elif not texter:
            ut.append(f"Kabelmärke {nr} saknar kabeltyp: ange fältet kabel på ledningen.")
    return ut


def klipp_lucka(pts, marken):
    """Polylinjen pts delad vid märkenas glapp: en lista av polylinjer."""
    bitar = [[tuple(q) for q in pts]]
    for m in marken:
        ny = []
        for bit in bitar:
            for i, (a, b) in enumerate(zip(bit, bit[1:])):
                L = math.hypot(b[0] - a[0], b[1] - a[1])
                if L < 1e-6:
                    continue
                ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
                t0 = (m["x"] - a[0]) * ux + (m["y"] - a[1]) * uy
                if abs((m["x"] - a[0]) * uy - (m["y"] - a[1]) * ux) < 1.0 and m["halv"] < t0 < L - m["halv"]:
                    ny.append(bit[:i + 1] + [(a[0] + ux * (t0 - m["halv"]), a[1] + uy * (t0 - m["halv"]))])
                    ny.append([(a[0] + ux * (t0 + m["halv"]), a[1] + uy * (t0 + m["halv"]))] + bit[i + 1:])
                    break
            else:
                ny.append(bit)
        bitar = ny
    return bitar


def kabelmarke_text(m, s):
    """(x, y, vinkel) för siffrans baslinjestart, mitt i glappet: vågrätt, eller nerifrån och upp på en lodrät ledning."""
    f = KABELMARKE_PAPPER_MM * s * 1.1
    halv = tbredd(m["nr"], "helv", f) / 2.0
    if m["lodrat"]:
        return (m["x"] + 0.36 * f, m["y"] - halv, 90.0)
    return (m["x"] - halv, m["y"] - 0.36 * f, 0.0)


def kabellinje_lager(o):
    """Lagret en kabellinje ritas på:"""
    if o.get("typ") == "tomror" and o.get("blad") == "kanalisation":
        return "E-KANAL"
    return KABELLINJER[o["typ"]]


def objekt_lager(o):
    """Lagret ett objekt ritas på (färgen i LAGER), eller None för en typ utan symbol."""
    if o.get("typ") in VANING_TYPER and o.get("blad") == "tele":
        return "E-TELE"
    if o.get("typ") in KABELLINJER:
        return kabellinje_lager(o)
    fast = {"kabelstege": "E-KANAL", "armranna": "E-ARMRANNA", "markror": "E-MARK", **KABELLINJER}
    if o.get("typ") in fast:
        return fast[o["typ"]]
    sym = next((x for x in symboler() if x["id"] == o.get("typ")), None)
    return (sym or {}).get("lager")


def lodrat_kontur(o):
    """En lodrät steges rektangel i planen (fyra hörn, sluten): mittlinjen pts[0]–pts[1] med halva bredden åt båda sidor."""
    (x0, y0), (x1, y1) = o["pts"][0], o["pts"][1]
    L = math.hypot(x1 - x0, y1 - y0) or 1.0
    nx, ny = -(y1 - y0) / L * (o.get("bredd") or 0) / 2.0, (x1 - x0) / L * (o.get("bredd") or 0) / 2.0
    h = [[x0 + nx, y0 + ny], [x1 + nx, y1 + ny], [x1 - nx, y1 - ny], [x0 - nx, y0 - ny]]
    return h + [h[0]]


def _ar_punkt(b):
    """Sant när b är ett läge [x, y] med två tal."""
    return isinstance(b, (list, tuple)) and len(b) == 2 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in b)


def har_boll(o):
    """Sant när objektet har en boll: o["boll"] = [x, y]."""
    return _ar_punkt(o.get("boll"))


def _sym_ram(sym):
    """Symbolens utsträckning i symbolens egna mått: (minx, maxx, miny, maxy), None utan geometri. Samma som symBox i index.html."""
    xs, ys = [], []
    for g in sym.get("geom") or []:
        if g[0] == "l":
            xs += [g[1], g[3]]; ys += [g[2], g[4]]
        elif g[0] in ("c", "cf"):
            xs += [g[1] - g[3], g[1] + g[3]]; ys += [g[2] - g[3], g[2] + g[3]]
        elif g[0] == "r":
            xs += [g[1], g[1] + g[3]]; ys += [g[2], g[2] + g[4]]
        elif g[0] == "h":
            xs += [g[1] - g[3], g[1] + g[3]]; ys += [g[2] - g[3], g[2]]
        elif g[0] == "pf":
            xs += list(g[1:len(g) - 1:2]); ys += list(g[2:len(g):2])
        elif g[0] == "t":
            xs += [g[1], g[1] + 0.62 * g[3] * len(str(g[4]))]; ys += [g[2], g[2] + g[3]]
    return (min(xs), max(xs), min(ys), max(ys)) if xs else None


def _narmast_pa_ytterlinjer(p, linjer):
    """Punkten närmast p på någon av polylinjerna i linjer."""
    return min((_narmast_pa_linje(p, l) for l in linjer), key=lambda q: math.hypot(p[0] - q[0], p[1] - q[1]))


def boll_riktningar(anv, linjer, inre=None, andar=False):
    """(fast, riktningar) för en boll med anvisningen anv (o["boll"]), i verklig mm. fast är punkten närmast anv på någon av polylinjerna i
    linjer; riktningarna är de enhetsvektorer ringen får stå i från fast, den som ligger närmast riktningen mot anv först.  Ligger
    anv på objektet står riktningarna i den ordning de hittades. Samma i index.html (bollRiktningar)."""
    eps = 1e-6
    q = _narmast_pa_ytterlinjer(anv, [l for l in linjer if l])
    c = None if inre is None else _narmast_pa_linje(q, inre)      # en punkt ger sig själv
    kand = []
    for l in linjer:
        for a, b in zip(l, l[1:]):
            dx, dy = b[0] - a[0], b[1] - a[1]
            L = math.hypot(dx, dy)
            p = _narmast_pa_linje(q, [a, b])
            if L < eps or math.hypot(q[0] - p[0], q[1] - p[1]) > 1e-3:
                continue
            for n in ((-dy / L, dx / L), (dy / L, -dx / L)):
                if c is None or n[0] * (q[0] - c[0]) + n[1] * (q[1] - c[1]) > eps:
                    kand.append(n)
        if andar and len(l) >= 2:
            for e, f in ((l[0], l[1]), (l[-1], l[-2])):
                L = math.hypot(e[0] - f[0], e[1] - f[1])
                if L > eps and math.hypot(q[0] - e[0], q[1] - e[1]) < 1e-3:
                    kand.append(((e[0] - f[0]) / L, (e[1] - f[1]) / L))
    vx, vy = anv[0] - q[0], anv[1] - q[1]
    V = math.hypot(vx, vy)
    if not kand:
        kand = [(vx / V, vy / V) if V > eps else (0.0, 1.0)]
    if V >= 1e-3:
        kand = sorted(kand, key=lambda k: -(k[0] * vx + k[1] * vy))      # stabil: lika bra behåller sin ordning
    return (q[0], q[1]), kand


def boll_lage(anv, linjer, s, inre=None, andar=False):
    """(ring, fast) i verklig mm för en boll med anvisningen anv: ringens mitt BOLL_LINJE_PAPPER_MM + ringens radie från fast (s är
    verkliga mm per papperets mm), i den första av boll_riktningar. Samma i index.html (bollLage)."""
    q, kand = boll_riktningar(anv, linjer, inre, andar)
    d = (BOLL_LINJE_PAPPER_MM + BOLL_DIAMETER_PAPPER_MM / 2.0) * s
    return (q[0] + kand[0][0] * d, q[1] + kand[0][1] * d), q


def _mitt(h):
    """Medelpunkten av en sluten polygons hörn (sista hörnet lika med det första räknas en gång)."""
    h = h[:-1] if len(h) > 1 and tuple(h[0]) == tuple(h[-1]) else h
    return [(sum(p[0] for p in h) / len(h), sum(p[1] for p in h) / len(h))]


def boll_fastyta(o, s, fa_stv=None):
    """Det bollens linje får fästa i: {linjer, inre, andar, streck} till boll_lage.   Samma i index.html (bollFastyta)."""
    if len(o.get("pts") or []) >= 2:
        if o.get("lodrat") and o.get("bredd"):
            h = lodrat_kontur(o)
            return {"linjer": [h], "inre": _mitt(h), "andar": False, "streck": False, "luft": True}
        if o.get("typ") == "kabelstege" and o.get("bredd"):
            kanter, _ = stege_geom(o["pts"], o["bredd"], PINN_PAPPER_MM * s)
            if kanter:
                return {"linjer": [list(k) for k in kanter], "inre": [tuple(p) for p in o["pts"]], "andar": False, "streck": True}
        return {"linjer": [[tuple(p) for p in o["pts"]]], "inre": None, "andar": True, "streck": True}
    x, y, rot = float(o.get("x", 0)), float(o.get("y", 0)), o.get("rot", 0) or 0
    sym = next((q for q in symboler() if q["id"] == o.get("typ")), None)
    fa = objekt_fotavtryck(o, sym, fa_stv) if sym or o.get("typ") == "stallverk" else None
    if fa:
        W, D = fa["bredd"], fa["djup"]
        hj = [(-W / 2.0, -D / 2.0), (W / 2.0, -D / 2.0), (W / 2.0, D / 2.0), (-W / 2.0, D / 2.0)]
        hj = [(x + r[0], y + r[1]) for r in (_rot(px, py, rot) for px, py in hj)]
        return {"linjer": [hj + [hj[0]]], "inre": _mitt(hj), "andar": False, "streck": False, "luft": True}
    if sym:
        sym = objektsymbol(sym, o, s)      # en slinga utlagd över en golvyta: bollen fäster på ytans kant, som i index.html
    ram = _sym_ram(sym) if sym else None
    if ram:
        a, b, c, d = ram
        k = planskala(sym, s)
        hj = [(x + r[0] * k, y + r[1] * k) for r in (_rot(px, py, rot) for px, py in ((a, c), (b, c), (b, d), (a, d)))]
        return {"linjer": [hj + [hj[0]]], "inre": _mitt(hj), "andar": False, "streck": False, "luft": True}
    return {"linjer": [[(x, y)]], "inre": None, "andar": False, "streck": False, "luft": True}


def boll_ankare(o, s, fa_stv=None):
    """Bara bollens egen linje; som hinder för andra ringar och etiketter är slingan fortfarande hela ytan.
    Samma i index.html (bollAnkare)."""
    sym = next((q for q in symboler() if q["id"] == o.get("typ")), None)
    if sym and sym.get("yta_slinga") and o.get("yta"):
        sg = objektsymbol(sym, o, s)
        delar = [[(p[1], p[2]), (p[3], p[4])] for p in symbol_prim(sg, float(o["x"]), float(o["y"]), o.get("rot") or 0, planskala(sg, s))
                 if p[0] == "l"]
        if delar:
            return {"linjer": delar, "inre": None, "andar": False, "streck": False}
    return boll_fastyta(o, s, fa_stv)


def boll_fast(o, ring, s, fa_stv=None):
    """Punkten där bollens linje fäster i objektet när anvisningen är ring (se boll_fastyta och boll_lage)."""
    y = boll_ankare(o, s, fa_stv)
    return boll_lage(ring, y["linjer"], s, y["inre"], y["andar"])[1]


def _sluten(l):
    """Sant när polylinjen l är sluten (minst tre hörn, sista lika med det första)."""
    return len(l) >= 4 and tuple(l[0]) == tuple(l[-1])


def _inne_i(p, h):
    """Sant när punkten p ligger inne i den slutna polygonen h (jämn-udda-regeln)."""
    inne = False
    for a, b in zip(h, h[1:]):
        if (a[1] > p[1]) != (b[1] > p[1]) and p[0] < a[0] + (p[1] - a[1]) * (b[0] - a[0]) / (b[1] - a[1]):
            inne = not inne
    return inne


_BOLL_LEDN_CACHE = {}


def boll_ledningar(pl, s):
    """[(punkter, halv, grupp)] i verklig mm: gruppledningarna med egen dragning (meta.dragning) som ritas på bladet pl, som de ritas i PDF:en
    (egen_dragning_ritning); en tjockis (flera ledningar längs samma väg) med halva sin bredd."""
    hela = pl.get("_hela") or pl
    egna = (hela.get("meta") or {}).get("dragning") or {}
    grupper = {g for g in _grupper_pa_bladet(pl) if g in egna}
    if not grupper:
        return []
    try:
        nyckel = (_dragningsnyckel(hela, s), _dragningsnyckel(pl, s), BAKGRUND_FIL.stat().st_mtime, tuple(sorted(grupper)))
    except Exception:
        nyckel = None
    if nyckel and _BOLL_LEDN_CACHE.get("n") == nyckel:
        delar = _BOLL_LEDN_CACHE["v"]
    else:
        delar = egen_dragning_ritning(hela, s, grupper, pl)["delar"]
        if nyckel:
            _BOLL_LEDN_CACHE["n"], _BOLL_LEDN_CACHE["v"] = nyckel, delar
    return [([(float(p[0]), float(p[1])) for p in d["pts"]], tjockis_bredd_mm(d["antal"]) / 2.0 * s if d["antal"] > 1 else 0.0, ",".join(d["grupper"]))
            for d in delar if len(d["pts"]) >= 2]


def boll_vaggar(pl, s):
    """[(linje, 0.0)] väggytorna i underlaget (vägglagren, eller räta linjer när underlaget saknar lagernamn), två punkter vardera."""
    H, V = _bakgrundens_vagglinjer()
    return [([(float(x0), float(y)), (float(x1), float(y))], 0.0) for y, x0, x1 in H] + \
           [([(float(x), float(y0)), (float(x), float(y1))], 0.0) for x, y0, y1 in V]


def _boll_nara(l, h, p, avst):
    """Sant när linjen l (med halva bredden h) kan ligga närmare än avst från p: ramen runt linjen, utökad med h, rör kvadraten kring p."""
    return (min(q[0] for q in l) - h <= p[0] + avst and max(q[0] for q in l) + h >= p[0] - avst
            and min(q[1] for q in l) - h <= p[1] + avst and max(q[1] for q in l) + h >= p[1] - avst)


def _boll_lador(lista):
    """[(x0, y0, x1, y1, post)] för posterna (linje, halv, …): ramen runt linjen, utökad med halva bredden."""
    ut = []
    for post in lista:
        l, h = post[0], post[1]
        xs, ys = [q[0] for q in l], [q[1] for q in l]
        ut.append((min(xs) - h, min(ys) - h, max(xs) + h, max(ys) + h, post))
    return ut


def _boll_narmare(lador, p, tr):
    """Posterna ur _boll_lador (i samma ordning) vars avstånd till p kan vara mindre än tr: de vars ram ligger tr eller mer från p utesluts, för
    där är avståndet (_boll_avstand) minst tr och prövningen < tr kan inte slå till. Marginalen 1e-6 gör att en post på gränsen alltid följer med."""
    px, py, g = p[0], p[1], tr + 1e-6
    return [post for x0, y0, x1, y1, post in lador if x0 - px < g and px - x1 < g and y0 - py < g and py - y1 < g]


def boll_hinder(pl, s, fa_stv=None):
    """[(linje, halv, ägare)] i verklig mm för det en ring inte får hamna på: bladets objekt och genomföringsytornas ramar. En stege med
    bredd är sin mittlinje med halva bredden (halv), allt annat linjerna ur boll_fastyta med halv 0: ledningarna, och symbolernas och
    fotavtryckens kanter som slutna polylinjer. ägare är ("o", objektets plats i listan) eller ("g", ytans plats i genomforingar), så att
    det bollen fäster i kan räknas bort. Samma i index.html (bollHinder)."""
    ut = []
    for i, o in enumerate(pl.get("objekt", [])):
        if o.get("dold"):
            continue
        if o.get("typ") == "kabelstege" and o.get("bredd") and not o.get("lodrat") and len(o.get("pts") or []) >= 2:
            ut.append(([(float(p[0]), float(p[1])) for p in o["pts"]], float(o["bredd"]) / 2.0, ("o", i)))
        else:
            ut += [([(float(p[0]), float(p[1])) for p in l], 0.0, ("o", i)) for l in boll_fastyta(o, s, fa_stv)["linjer"] if l]
    for j, g in enumerate(genomforingar(pl)):
        h = [(float(p[0]), float(p[1])) for p in genomf_hornen(g)]
        ut.append((h + [h[0]], 0.0, ("g", j)))
    for d in linje_sammantagning(pl)[1]:
        if d["antal"] > 1:
            ut.append(([(float(p[0]), float(p[1])) for p in d["pts"]], tjockis_bredd_mm(d["antal"]) / 2.0 * s, ("t", 0)))
    for pts, halv, g in boll_ledningar(pl, s):      # gruppledningarna i egen dragning, också de enkla (ring 17 vid XD101-164 låg på en)
        ut.append((pts, halv, ("l", g)))
    return ut


def _boll_avstand(p, l, halv):
    """Avståndet från p till linjen l minus halv; -1 när p ligger inne i en sluten l."""
    if _sluten(l) and _inne_i(p, l):
        return -1.0
    q = _narmast_pa_linje(p, l)
    return math.hypot(p[0] - q[0], p[1] - q[1]) - halv


def _boll_korsningar(a, b, linjer, tol, fin=False):
    """Antal av linjerna [(linje, halv)] som linjen från a till b går över eller förbi närmare än tol: punkterna längs a–b i steg om tol."""
    mitt, rad = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0), max(abs(b[0] - a[0]), abs(b[1] - a[1])) / 2.0 + tol
    linjer = [(l, h) for l, h in linjer if _boll_nara(l, h, mitt, rad)]      # bara det som kan ligga vid sträckan
    if not linjer:
        return 0
    L = math.hypot(b[0] - a[0], b[1] - a[1])
    n = (max(2, int(L / max(1.8 * tol, 1e-6)) + 2) if fin      # en linje som går över sträckan ligger inom tol från någon punkt när punkterna är högst 1,8·tol isär
         else max(2, int(L / max(2 * tol, 1e-6)) + 1))      # grovt (n avrundat nedåt, punkterna kan ligga upp till 2,25·tol isär): ringarna som redan är lagda räknas som förut
    pp = [(a[0] + (b[0] - a[0]) * i / (n - 1), a[1] + (b[1] - a[1]) * i / (n - 1)) for i in range(n)]
    return sum(1 for l, h in linjer if any(_boll_avstand(p, l, h) < tol for p in pp))


def _boll_rutnat(lista, cell):
    """{(i, j): [index]} över [(linje, halv, …)]: varje linje står i de rutor (sidan cell mm) som dess ram, utökad med halva bredden, rör."""
    nat = {}
    for k, post in enumerate(lista):
        l, h = post[0], post[1]
        xs, ys = [q[0] for q in l], [q[1] for q in l]
        for i in range(int(math.floor((min(xs) - h) / cell)), int(math.floor((max(xs) + h) / cell)) + 1):
            for j in range(int(math.floor((min(ys) - h) / cell)), int(math.floor((max(ys) + h) / cell)) + 1):
                nat.setdefault((i, j), []).append(k)
    return nat


def _boll_i_rutor(nat, p, avst, cell):
    """Index (i ordning) för linjerna i rutorna som kvadraten p ± avst rör."""
    ut = set()
    for i in range(int(math.floor((p[0] - avst) / cell)), int(math.floor((p[0] + avst) / cell)) + 1):
        for j in range(int(math.floor((p[1] - avst) / cell)), int(math.floor((p[1] + avst) / cell)) + 1):
            ut.update(nat.get((i, j), ()))
    return sorted(ut)


def boll_fri(fast, riktningar, hinder, lagda, s, mjuka=(), egna=(), alt=()):
    """Ringens mitt, se boll_fri_fast."""
    return boll_fri_fast(fast, riktningar, hinder, lagda, s, mjuka, egna, alt)[0]


def boll_alternativ(y, fast, s, antal=None):
    """[(fästpunkt, riktningar)] för platser längs kanten av objektet y (en post i bollar(): linjer, inre) utanför ytterlinjen: antal punkter
    jämnt längs kanten, med riktningarna rakt ut från objektets mitt (normalerna till kanten). De som ligger i rät vinkel mot axlarna
    kommer först, sedan de närmast fast, så att en plats vid sidan av objektet väljs framför en snett upp. Tom lista när objektet inte har
    någon sluten kontur (en ledning, ett rör, en stege)."""
    antal = antal or BOLL_ALT_ANTAL
    linjer = [[tuple(q) for q in l] for l in y["linjer"] if l and len(l) >= 2]
    alla = [q for l in linjer for q in l]
    if not alla or not any(_sluten(l) for l in linjer):
        return []
    cx, cy = sum(q[0] for q in alla) / len(alla), sum(q[1] for q in alla) / len(alla)
    langder = [sum(math.dist(a, b) for a, b in zip(l, l[1:])) for l in linjer]
    tot = sum(langder)
    if tot < 1e-6:
        return []
    punkter = []
    for l, L in zip(linjer, langder):
        n = max(1, int(round(L / tot * antal)))
        for k in range(n):
            m, t = L * k / n, 0.0
            for a, b in zip(l, l[1:]):
                d = math.dist(a, b)
                if m <= t + d + 1e-9:
                    f = (m - t) / d if d > 1e-9 else 0.0
                    punkter.append((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f))
                    break
                t += d
    ut, sett = [], set()
    for q in punkter:
        qq, kand = boll_riktningar(q, linjer, y.get("inre"), False)
        if math.dist(qq, fast) < 1e-3 * s:
            continue
        kand = [k for k in kand if k[0] * (qq[0] - cx) + k[1] * (qq[1] - cy) > 1e-6]      # bort från objektets mitt
        nyckel = (round(qq[0], 1), round(qq[1], 1))
        if kand and nyckel not in sett:
            sett.add(nyckel)
            ut.append((qq, kand))
    rak = lambda r: any(abs(k[0]) > 0.999 or abs(k[1]) > 0.999 for k in r)
    ut.sort(key=lambda a: (not rak(a[1]), math.dist(a[0], fast)))
    return ut


def boll_fri_fast(fast, riktningar, hinder, lagda, s, mjuka=(), egna=(), alt=(), ledn=()):
    """Ringens mitt för en boll som fäster i fast, när ringen inte får hamna på hindren [(linje, halv)] (boll_hinder utan det bollen
    fäster i) eller på bollarna som redan lagts, lagda = [(ring, fast)].  En tunn linje som går genom fast räknas inte (där fäster linjen, eller en ledning i
    samma sträckning). Riktningen duger när ringen går fri inom BOLL_LINJE_MAX_PAPPER_MM och linjen inte går genom en annan ring; annars
    prövas nästa. Duger ingen står ringen BOLL_LINJE_PAPPER_MM ut i den första.
     En plats väljs bara när den har färre störande än den första; lika många låter ringen stå. Samma i
    index.html (bollFri), utom mjuka och sökningen efter en lugnare plats. egna = linjerna i objektet ringen hör till: en plats inne i en
    sluten av dem (ringen mitt i objektets yta) väljs aldrig av sökningen.
     För övriga objekt (kablar, rör, stegar) kostar en korsning 1, som förut. Går
    linjen från den bästa platsen fortfarande över en ledning prövas platser
    längs objektets kant, alt = [(fästpunkt, riktningar)] ur boll_alternativ, med en linje på högst BOLL_ALT_LINJE_MAX_PAPPER_MM: ringen
    går till den tomma ytan vid sidan av objektet. boll_fri_fast ger (ring, fästpunkt); fästpunkten är en annan än fast när en alt väljs.
    ledn = de av hindren som är gruppledningar (boll_ledningar)."""
    R, fri = BOLL_DIAMETER_PAPPER_MM / 2.0 * s, BOLL_FRI_PAPPER_MM * s
    d0 = BOLL_LINJE_PAPPER_MM * s + R
    nar = (BOLL_LINJE_MAX_PAPPER_MM + BOLL_DIAMETER_PAPPER_MM + BOLL_STOR_PAPPER_MM + 1.0) * s + (10.0 * s if alt else 0.0)
    led_id = {id(l) for l, _ in ledn}      # gruppledningarna; objektet för sig stryker de som går genom fästpunkten, utom för ett med sidoplatser
    lin0 = list(hinder) + [(list(bl), 0.0) for bl in (boll_linje({"ring": r, "fast": f}, s) for r, f in lagda) if bl]
    lin0 = [(l, h) for l, h in lin0 if _boll_nara(l, h, fast, nar)]      # det som ligger längre bort kan inte nå någon plats ringen prövar
    stor0 = [(l, h) for l, h in mjuka if _boll_nara(l, h, fast, nar)]

    def utan_fast(f):
        """(lin, stor) när linjen fäster i f: en tunn linje som går genom f räknas inte (där fäster linjen, eller en ledning i samma sträckning)."""
        return ([(l, h) for l, h in lin0 if h > 0 or _sluten(l) or _boll_avstand(f, l, h) > 1e-3 * s or (alt and id(l) in led_id)],
                [(l, h) for l, h in stor0 if _boll_avstand(f, l, h) > 1e-3 * s])

    lin, stor = utan_fast(fast)
    zon = BOLL_STOR_PAPPER_MM * s

    def poangare(f, lin_, stor_):
        alla_ = lin_ + stor_
        lad_lin = _boll_lador(lin_)      # ramarna runt hindren, en gång per fästpunkt: varje provad plats prövar bara de hinder vars ram ligger nära
        lad_alla = lad_lin + _boll_lador(stor_)
        def poang(p, nx, ny, d, mest=1e18):
            """1000 per hinder ringen ligger på (en linje eller ring, eller en linje som går genom en annan ring), 10 per linje eller ring tätt
            intill, BOLL_KORS_VIKT · n² när linjen från f går över n ledningar, symbolkanter eller andra ringars linjer, och 1 per vägg den går över."""
            kant = (f[0] + nx * (d - R), f[1] + ny * (d - R))
            seg, gr = [f, kant], R + fri + 1e-6      # en ring närmare än R + fri från sträckan f–kant ligger inom dess ram utökad med R + fri
            sx0, sx1, sy0, sy1 = min(f[0], kant[0]) - gr, max(f[0], kant[0]) + gr, min(f[1], kant[1]) - gr, max(f[1], kant[1]) + gr
            hard = (sum(1 for l, h in _boll_narmare(lad_lin, p, R + fri) if _boll_avstand(p, l, h) < R + fri)
                    + sum(1 for r, _ in lagda if math.hypot(r[0] - p[0], r[1] - p[1]) < 2 * R + fri)
                    + sum(1 for r, _ in lagda if sx0 <= r[0] <= sx1 and sy0 <= r[1] <= sy1 and _boll_avstand(r, seg, 0.0) < R + fri)
                    + sum(1 for l in egna if _sluten(l) and _inne_i(p, l)))
            stor_n = (sum(1 for l, h in _boll_narmare(lad_alla, p, R + zon) if _boll_avstand(p, l, h) < R + zon)
                      + sum(1 for r, _ in lagda if math.hypot(r[0] - p[0], r[1] - p[1]) < 2 * R + zon))
            grund = 1000 * hard + 10 * stor_n
            if grund >= mest:      # korsningarna räknas bara när platsen kan slå den bästa
                return grund
            if alt:      # ett objekt med sidoplatser (symbol, fotavtryck): en korsning är en varningsklocka, och en vägg räknas som förut
                return grund + BOLL_KORS_VIKT * _boll_korsningar(f, kant, lin_, fri, True) ** 2 + _boll_korsningar(f, kant, stor_, fri)
            return grund + _boll_korsningar(f, kant, alla_, fri)
        return poang
    poang = poangare(fast, lin, stor)
    forsta = None
    for nx, ny in riktningar:
        t = lambda p: (p[0] - fast[0]) * nx + (p[1] - fast[1]) * ny
        d, c = d0, None
        while d - R <= BOLL_LINJE_MAX_PAPPER_MM * s + 1e-9:
            p = (fast[0] + nx * d, fast[1] + ny * d)
            mal = None
            for l, h in lin:
                if _boll_avstand(p, l, h) < R + fri:
                    m = max(t(v) for v in l) if _sluten(l) else t(_narmast_pa_linje(p, l)) + h
                    mal = m if mal is None else max(mal, m)
            for r, _ in lagda:
                if math.hypot(r[0] - p[0], r[1] - p[1]) < 2 * R + fri:
                    m = t(r) + R
                    mal = m if mal is None else max(mal, m)
            if mal is None:
                c = p
                break
            d = max(d + fri, mal + d0)
        if c is None:
            continue
        kant = (fast[0] + nx * (d - R), fast[1] + ny * (d - R))
        if any(_boll_avstand(r, [fast, kant], 0.0) < R + fri for r, _ in lagda):
            continue
        forsta = c
        break
    if forsta is None:      # ingen riktning går fri (först utåt förbi det som ligger i vägen): provar platserna mellan, som mellan två ledningar
        nx, ny = riktningar[0]
        bast = (fast[0] + nx * d0, fast[1] + ny * d0)
        bast_n = poang(bast, nx, ny, d0)
    else:
        bast = forsta
        nx, ny = next((q for q in riktningar if abs((forsta[0] - fast[0]) * q[1] - (forsta[1] - fast[1]) * q[0]) < 1e-6
                       and (forsta[0] - fast[0]) * q[0] + (forsta[1] - fast[1]) * q[1] > 0), riktningar[0])
        bast_n = poang(forsta, nx, ny, math.hypot(forsta[0] - fast[0], forsta[1] - fast[1]))
    if bast_n < 10:      # inget hinder, inget tätt intill ringen och ingen ledning som linjen går över
        return bast, fast
    steg = BOLL_STEG_PAPPER_MM * s
    for nx, ny in riktningar:
        d = d0
        while d - R <= BOLL_LINJE_MAX_PAPPER_MM * s + 1e-9:
            p = (fast[0] + nx * d, fast[1] + ny * d)
            n = poang(p, nx, ny, d, bast_n)
            if n < bast_n:
                bast, bast_n = p, n
            d += steg
    bast_f = fast
    kant_b = (fast[0] + (bast[0] - fast[0]) * (1 - R / max(math.dist(bast, fast), 1e-9)), fast[1] + (bast[1] - fast[1]) * (1 - R / max(math.dist(bast, fast), 1e-9)))
    if alt and _boll_korsningar(fast, kant_b, lin, fri, True):      # linjen går fortfarande över en ledning: prova platserna vid sidan av objektet
        for fa, ra in alt:
            lin_a, stor_a = utan_fast(fa)
            poang_a = poangare(fa, lin_a, stor_a)
            for nx, ny in ra:
                d = d0
                while d - R <= BOLL_ALT_LINJE_MAX_PAPPER_MM * s + 1e-9:
                    p = (fa[0] + nx * d, fa[1] + ny * d)
                    n = poang_a(p, nx, ny, d, bast_n)
                    if n < bast_n:
                        bast, bast_n, bast_f = p, n, fa
                    d += steg
    return bast, bast_f




def _bollar_rakna(pl, s, bara_lista=False):
    """[{nr, text, ring: (x, y), fast: (x, y), lager, streck}] för bladets objekt med boll, i objektlistans ordning. fast är punkten där
    linjen fäster i objektets sida och ring ringens mitt, båda ur anvisningen o["boll"] (boll_lage), och ringen utanför andra ledningar,
    symboler och ringar (boll_fri); streck när linjen möter en ledning. Ett objekt med o["boll_fler"] ger en post per ring, alla med samma
    siffra. Texten är o["boll_text"] när den är satt (flera objekt som delar ring och text, t.ex. två stegar i samma väg på olika höjd),
    annars boll_text(). Med o["boll_exakt"] = True är anvisningen ringens mitt: ringen står exakt där (för ringar på en gemensam linje,
    en rad uttag längs en vägg), och fästpunkten är den närmaste på objektet; inget flyttas för det som ligger i vägen, så ett
    krockande läge väljer den som skriver placeringen. Objekt med samma text och samma anvisning delar en ring: den läggs från det objekt vars fästpunkt ligger närmast
    anvisningen, och de andras linjer går från ringen till deras närmaste punkt.  Befintliga objekt och objekt utan text får ingen boll. En genomföringsyta i
    meta.genomforingar kan också ha boll (boll, boll_text; utan boll_text ytans text på en rad), på de blad där ytan ritas; linjen fäster
    på ytans ram."""
    if pl.get("_bollar_del") is not None:      # ett delplansblad: bollarna är räknade på hela bladet (exportera_delplaner)
        return pl["_bollar_del"]
    alla = pl.get("objekt", [])
    fa_stv = stallverk_fotavtryck(pl) if any(o.get("typ") == "stallverk" for o in alla) else None
    poster, grupp = [], {}
    for io, o in enumerate(alla):
        if o.get("bef") or not har_boll(o):
            continue
        t = str(o.get("boll_text") or "").strip() or boll_text(pl, o, s)
        if not t:
            continue
        y = {**boll_ankare(o, s, fa_stv), "lager": objekt_lager(o) or "E-KANAL"}
        exakt = o.get("boll_exakt") is True      # anvisningen är ringens mitt: ringen står där, utan hänsyn till vad som ligger i vägen
        for b in [o["boll"]] + [b for b in (o.get("boll_fler") or []) if _ar_punkt(b)]:
            anv = (float(b[0]), float(b[1]))
            k = (t, round(anv[0], 3), round(anv[1], 3), exakt)
            if k not in grupp:
                grupp[k] = {"text": t, "anv": anv, "led": [], "agare": set(), "exakt": exakt}
                poster.append(grupp[k])
            grupp[k]["led"].append(y)
            grupp[k]["agare"].add(("o", io))
    for ig, g in enumerate(genomforingar(pl)):      # genomföringsytor med boll, efter objekten; linjen fäster på ytans ram
        t = (g.get("boll_text") or ", ".join(r.strip() for r in g["text"].split("\n") if r.strip())) if g.get("boll") else ""
        if t:
            h = genomf_hornen(g)
            poster.append({"text": t, "anv": (float(g["boll"][0]), float(g["boll"][1])), "led": [
                {"linjer": [h + [h[0]]], "inre": _mitt(h), "andar": False, "streck": False, "luft": True, "lager": "E-GENOMF"}], "agare": {("g", ig)}})
        rader, linjer = genomf_ror(pl, g) if g.get("ror_boll") else ([], [])
        if rader:                    # rören genom ytan, summerade: linjen fäster i markrören (sammantagningslinjen); linjerna är bitar av
            poster.append({"text": "\n".join(rader), "anv": (float(g["ror_boll"][0]), float(g["ror_boll"][1])), "led": [      # längre rör,
                {"linjer": [[tuple(p) for p in l] for l in linjer], "inre": None, "andar": False, "streck": True, "lager": "E-MARK"}],  # så
                "agare": set()})                                                                                   # inga ändar
    if pl.get("_boll_som_text"):
        poster = sla_ihop_bolltexter(poster, s)
        if pl.get("_boll_underlag"):      # den största rutan först, så att de små hittar plats runt den i den smala fria remsan utanför huset
            poster.sort(key=lambda q: -(lambda m: m[1] * m[2])(bolltext_matt(q["text"], s)))
    if bara_lista:      # förklaringen behöver siffra, text och lager, inte ringarnas läge: samma nummer och ordning som nedan, utan hinder och ringsökning
        nr = {}
        return [{"nr": nr.setdefault(p["text"], len(nr) + 1), "text": p["text"], "lager": y["lager"]} for p in poster for y in p["led"]]
    hinder = boll_hinder(pl, s, fa_stv) if poster else []
    led_alla = [(l, h) for l, h, a in hinder if a[0] == "l"]      # gruppledningarna, för glappen i bollinjerna
    vaggar = boll_vaggar(pl, s) if poster and not pl.get("_boll_som_text") else []
    cell = (BOLL_LINJE_MAX_PAPPER_MM + BOLL_DIAMETER_PAPPER_MM + BOLL_STOR_PAPPER_MM + 1.0) * s      # så långt från fästpunkten ringen kan prövas (boll_fri)
    nat_h, nat_v = _boll_rutnat(hinder, cell), _boll_rutnat(vaggar, cell)      # bara det som ligger nära tas med per ring: planen har tusentals linjer
    nr, ut, lagda = {}, [], []
    text_lage, rutor = bool(pl.get("_boll_som_text")), []      # delplaner med text_pa_ritning: bolltexten som ruta vid objektet, ingen ring (boll_text_fri)
    if text_lage:      # en hänvisning vid slutstrecket står kvar där den står; bolltexterna läggs runt den
        rutor = [tuple(sh["ruta"]) for sh in hanvisningar(alla, s).values() if sh.get("ruta")]
    for p in poster:
        lagen = [boll_riktningar(p["anv"], y["linjer"], y["inre"], y["andar"]) for y in p["led"]]
        i = min(range(len(lagen)), key=lambda j: math.hypot(lagen[j][0][0] - p["anv"][0], lagen[j][0][1] - p["anv"][1]))
        kand = [k for k in (_boll_i_rutor(nat_h, lagen[i][0], cell, cell) if not text_lage else range(len(hinder))) if hinder[k][2] not in p["agare"]]
        fria = [(hinder[k][0], hinder[k][1]) for k in kand]
        ledn = [(hinder[k][0], hinder[k][1]) for k in kand if hinder[k][2][0] == "l"]      # gruppledningarna bland hindren
        if text_lage:
            rikt, langs = bolltext_riktningar(lagen[i][0], [l for l in p["led"][i]["linjer"] if l], lagen[i][1], p["anv"])
            alt = [bolltext_matt(p["text"], s)]
            if pl.get("_boll_underlag"):      # smalare rutor som reserv när den breda inte går fri från underlaget
                alt += [m for m in (bolltext_matt(p["text"], s, b) for b in BOLLTEXT_SMALA_PAPPER_MM) if m[1] < alt[-1][1] - 1e-6]
            ring, ruta, just = boll_text_fri(lagen[i][0], rikt, fria, rutor, [(r, f) for r, f in lagda], [(m[1], m[2]) for m in alt], s,
                                             pl.get("_boll_visa"), pl.get("_boll_underlag"), langs)
            rader, bw, bh = next((m for m in alt if abs(m[1] - (ruta[2] - ruta[0])) < 1e-6), alt[0])
            rutor.append(ruta)
        elif p.get("exakt"):
            ring = p["anv"]
        else:
            yi = p["led"][i]
            alt = (boll_alternativ(yi, lagen[i][0], s) if not (yi.get("andar") or yi.get("streck") or any(a[0] == "g" for a in p["agare"]))
                   else [])      # platserna vid sidan av en symbol eller ett fotavtryck (inte en genomföringsyta, vars linje över en kabel är avsedd)
            ring, fast_i = boll_fri_fast(lagen[i][0], lagen[i][1], fria, lagda, s, [vaggar[k] for k in _boll_i_rutor(nat_v, lagen[i][0], cell, cell)],
                                         [l for l, h, a in hinder if a in p["agare"] and _sluten(l)], alt, ledn)      # objektets egen kontur ur hindren (inte ankarets linjer)
            lagen[i] = (fast_i, lagen[i][1])
        for j, y in enumerate(p["led"]):
            fast = lagen[j][0] if j == i else _narmast_pa_ytterlinjer(ring, [l for l in y["linjer"] if l])
            post = {"nr": nr.setdefault(p["text"], len(nr) + 1), "text": p["text"], "ring": ring, "fast": fast, "lager": y["lager"],
                    "streck": y["streck"], "luft": bool(y.get("luft")), "agare": sorted(p["agare"])}
            if post["luft"] and not text_lage and not any(a[0] == "g" for a in p["agare"]):      # linjen till en symbol bryts där den går över en gruppledning
                gl = boll_glapp(post, s, led_alla)
                if gl:
                    post["glapp"] = gl
                elif boll_glapp_helt(post, s, led_alla):
                    post["glapp_helt"] = True      # linjen får inget glapp och går hel över en ledning: boll_varningar
            if text_lage:      # bara första posten bär rutan; de andra har bara sin linje till samma ankare
                post.update({"ruta": ruta if j == 0 else None, "rader": rader, "just": just, "textlage": True})
            ut.append(post)
            lagda.append((ring, fast))
    return ut


_MINNE = threading.local()


def med_berakningsminne(f):
    """Dekorator: allt som slår upp bollar() under f återanvänder resultatet för samma plan och skala. Kapslade anrop delar ett minne."""
    @functools.wraps(f)
    def inre(*a, **k):
        egen = getattr(_MINNE, "d", None) is None
        if egen:
            _MINNE.d = {}
        try:
            return f(*a, **k)
        finally:
            if egen:
                _MINNE.d = None
    return inre


@contextlib.contextmanager
def berakningsminne():
    """Som med_berakningsminne, för en with-sats: `with E.berakningsminne(): …` (exportera_serie.py har en hel körning i ett minne)."""
    egen = getattr(_MINNE, "d", None) is None
    if egen:
        _MINNE.d = {}
    try:
        yield
    finally:
        if egen:
            _MINNE.d = None


def _minnes(namn, pl, rakna, extra=None):
    """rakna() för planen pl, räknad en gång per innehåll inom ett beräkningsminne; anroparen får en egen kopia. Utanför ett minne, eller när planen
    inte går att serialisera, räknas det som förut."""
    minne = getattr(_MINNE, "d", None)
    fa = _fingeravtryck(pl) if minne is not None else None
    if fa is None:
        return rakna()
    nyckel = (namn, extra, fa)
    if nyckel not in minne:
        minne[nyckel] = rakna()
    return copy.deepcopy(minne[nyckel])


def _fingeravtryck(pl):
    """Kort sammanfattning av planens innehåll, eller None när den inte går att serialisera (då räknas det om, aldrig gissas)."""
    try:
        return hashlib.blake2b(json.dumps(pl, sort_keys=True, default=repr).encode("utf-8"), digest_size=16).hexdigest()
    except (TypeError, ValueError):
        return None


def bollar(pl, s, bara_lista=False):
    """Se _bollar_rakna. Inom med_berakningsminne() räknas samma plan och skala bara en gång; anroparen får en egen kopia.
    bara_lista: posterna har bara nr, text och lager (för förklaringen), utan ringsökning."""
    minne = getattr(_MINNE, "d", None)
    if minne is None or pl.get("_bollar_del") is not None:
        return _bollar_rakna(pl, s, bara_lista)
    fa = _fingeravtryck(pl)
    if fa is None:
        return _bollar_rakna(pl, s, bara_lista)
    nyckel = ("bollar", float(s), bool(bara_lista), fa)
    if nyckel not in minne:
        minne[nyckel] = _bollar_rakna(pl, s, bara_lista)
    return copy.deepcopy(minne[nyckel])


BOLL_KROCK_MARGINAL_PAPPER_MM = 0.25      # en ring vars kant ligger närmare än så en annan linje eller symbol räknas som att den ligger på den


def _boll_agarnamn(pl, a):
    """Namnet på det ett hinder i boll_hinder hör till: objektets id (eller typ), genomföringsytan eller tjockisen."""
    if a[0] == "o":
        o = pl.get("objekt", [])[a[1]]
        return str(o.get("id") or o.get("typ"))
    if a[0] == "l":
        return "ledningen " + str(a[1])
    return "genomföringsytan" if a[0] == "g" else "den samlade ledningen"


def boll_krockar(pl, s):
    """[{nr, text, ring, vad}] för ringar på bladet pl som ligger på en linje eller en symbol (ringens mitt inne i symbolen eller ringens kant
    närmare än BOLL_KROCK_MARGINAL_PAPPER_MM), på en annan ring, eller vars linje går genom en annan ring.  Tjockisen räknas med
    sin bredd (boll_hinder). En ring som står på det objekt den själv pekar på kontrolleras bara mot objektets inre, inte mot dess kant."""
    R, marg = BOLL_DIAMETER_PAPPER_MM / 2.0 * s, BOLL_KROCK_MARGINAL_PAPPER_MM * s
    poster = [b for b in bollar(pl, s) if not b.get("textlage")]
    if not poster:
        return []
    hinder = boll_hinder(pl, s)
    ringar = {}
    for b in poster:      # en delad ring har flera poster med samma ring
        ringar.setdefault((round(b["ring"][0], 1), round(b["ring"][1], 1)), []).append(b)
    cell = (BOLL_LINJE_MAX_PAPPER_MM + BOLL_DIAMETER_PAPPER_MM + BOLL_STOR_PAPPER_MM + 1.0) * s      # samma rutnät som bollar()
    nat_h = _boll_rutnat(hinder, cell)      # varje ring prövas bara mot hinder i rutorna intill, inte mot alla på bladet
    rc = max(2 * R, 1e-6)      # ringarna i ett rutnät med rutor 2R breda: en ring närmare än 2R ligger i samma ruta eller en granne
    ring_nat = {}
    for n2, bs2 in ringar.items():
        q = bs2[0]["ring"]
        ring_nat.setdefault((int(math.floor(q[0] / rc)), int(math.floor(q[1] / rc))), []).append(n2)

    def ringar_nara(x0, y0, x1, y1):
        """Nycklarna (i ordning) till ringarna vars mitt ligger i rutorna som ramen (x0, y0)–(x1, y1) rör."""
        ut_ = []
        for i in range(int(math.floor(x0 / rc)), int(math.floor(x1 / rc)) + 1):
            for j in range(int(math.floor(y0 / rc)), int(math.floor(y1 / rc)) + 1):
                ut_ += ring_nat.get((i, j), ())
        return ut_
    ut = []
    for nyckel, bs in ringar.items():
        r = bs[0]["ring"]
        agare = {tuple(a) for b in bs for a in b.get("agare", [])}
        vad = []
        for k in _boll_i_rutor(nat_h, r, R + marg + 1e-6, cell):
            l, h, a = hinder[k]
            d = _boll_avstand(r, l, h)
            if (d < R + marg and a not in agare) or (d < 0 and a in agare):
                vad.append("på " + _boll_agarnamn(pl, a))
        for n2 in ringar_nara(r[0] - 2 * R - 1e-6, r[1] - 2 * R - 1e-6, r[0] + 2 * R + 1e-6, r[1] + 2 * R + 1e-6):
            bs2 = ringar[n2]
            if n2 != nyckel and math.hypot(r[0] - bs2[0]["ring"][0], r[1] - bs2[0]["ring"][1]) < 2 * R:
                vad.append("i ringen för " + bs2[0]["text"][:30])
        for b in bs:
            lin = boll_linje(b, s)
            if not lin:
                continue
            lin_l = list(lin)
            lx, ly = [q[0] for q in lin_l], [q[1] for q in lin_l]
            for n2 in ringar_nara(min(lx) - R - 1e-6, min(ly) - R - 1e-6, max(lx) + R + 1e-6, max(ly) + R + 1e-6):      # en ring närmare än R från linjen ligger inom dess ram utökad med R
                bs2 = ringar[n2]
                if n2 != nyckel and _boll_avstand(bs2[0]["ring"], lin_l, 0.0) < R:
                    vad.append("med linjen genom ringen för " + bs2[0]["text"][:30])
        if vad:
            ut.append({"nr": bs[0]["nr"], "text": bs[0]["text"], "ring": r, "vad": sorted(set(vad))})
    return ut


def boll_grannar(pl, s):
    """[(text, nr, avstånd mm, ring a, ring b)] för par av ringar på bladet pl med samma text (samma siffra) och olika objekt som står närmare
    än BOLL_GRANNE_PAPPER_MM på papperet utan att dela ring.  Två ringar för samma objekt (en lång stege, en ring per sträcka) räknas inte, och inte
    heller två med en annan ring emellan sig på raden."""
    grans = BOLL_GRANNE_PAPPER_MM * s
    ringar = {}
    for b in bollar(pl, s):
        if not b.get("textlage"):
            ringar.setdefault((round(b["ring"][0], 1), round(b["ring"][1], 1)), []).append(b)
    nycklar = list(ringar)
    ut = []
    for i, a in enumerate(nycklar):
        for c in nycklar[i + 1:]:
            ba, bc = ringar[a][0], ringar[c][0]
            d = math.hypot(a[0] - c[0], a[1] - c[1])
            if ba["text"] == bc["text"] and d <= grans and not ({tuple(x) for q in ringar[a] for x in q.get("agare", [])}
                                                                 & {tuple(x) for q in ringar[c] for x in q.get("agare", [])}):
                if any(m != a and m != c and _punkt_segment_avstand(m, a, c) <= BOLL_DIAMETER_PAPPER_MM * s for m in nycklar):
                    continue        # en annan ring ligger mellan dem på raden: de står inte bredvid varandra, och en gemensam ring skulle korsa den
                ut.append((ba["text"], ba["nr"], d, a, c))
    return ut


def boll_avstand(pl, s):
    """"""
    gran = BOLL_LINJE_MAX_PAPPER_MM * s
    ut, sedda = [], set()
    for b in bollar(pl, s):
        if b.get("textlage"):
            continue
        agare = [a for a in b.get("agare", []) if a[0] == "o"]
        namn = _boll_agarnamn(pl, agare[0]) if agare else "genomföringsytan"
        vad = []
        lin = boll_linje(b, s)
        if lin:
            L = math.hypot(lin[1][0] - lin[0][0], lin[1][1] - lin[0][1])
            if L > gran + 1e-6:
                vad.append(f"linjen till {namn} är {L:.0f} mm ({L / s:.1f} mm på papperet), längsta är {BOLL_LINJE_MAX_PAPPER_MM:.0f} mm")
        la, lb = _lagenhet_vid(pl, *b["ring"]), _lagenhet_vid(pl, *b["fast"])
        if la and lb and la != lb:
            vad.append(f"ringen står i lgh {la} men {namn} i lgh {lb}")
        k = (round(b["ring"][0]), round(b["ring"][1]), namn)
        if vad and k not in sedda:
            sedda.add(k)
            ut.append({"nr": b["nr"], "text": b["text"], "ring": b["ring"], "objekt": namn, "vad": vad})
    return ut


_LGH_RUM_RE = re.compile(r"\bLgh\s*(\d+)", re.I)


def _lagenhet_vid(pl, x, y):
    """"""
    r = rum_post(pl, x, y)
    m = _LGH_RUM_RE.search(str(r.get("namn") or "")) if r else None
    return m.group(1) if m else None


def _punkt_segment_avstand(p, a, c):
    """Avståndet från punkten p till sträckan a–c."""
    dx, dy = c[0] - a[0], c[1] - a[1]
    L2 = dx * dx + dy * dy
    u = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2))
    return math.hypot(p[0] - (a[0] + u * dx), p[1] - (a[1] + u * dy))


def boll_varningar(pl):
    """En varning per ring som ligger på något (boll_krockar) och per par ringar med samma siffra som står bredvid varandra (boll_grannar), med
    bladen de syns på. Samma plats på flera blad (centralens boll) är en varning."""
    s = float(pl.get("ritningsskala", CFG["ritningsskala"]))
    krock, grann, avst = {}, {}, {}
    for blad in BLAD:
        bp = {**blad_urval(pl, blad), "_hela": pl}
        for k in boll_avstand(bp, s):
            avst.setdefault((round(k["ring"][0]), round(k["ring"][1]), k["objekt"]), [k, []])[1].append(blad)
        for k in boll_krockar(bp, s):
            krock.setdefault((round(k["ring"][0]), round(k["ring"][1]), k["text"]), [k, []])[1].append(blad)
        for text, nr, d, a, c in boll_grannar(bp, s):
            grann.setdefault((round(a[0]), round(a[1]), round(c[0]), round(c[1]), text), [(text, nr, d, a, c), []])[1].append(blad)
    helt = {}
    for blad in BLAD:
        bp = {**blad_urval(pl, blad), "_hela": pl}
        for b in bollar(bp, s):
            if b.get("glapp_helt"):
                helt.setdefault((round(b["ring"][0]), round(b["ring"][1]), b["text"]), [b, []])[1].append(blad)
    ut = []
    for b, blad in helt.values():
        var = "bladen " + ", ".join(blad) if len(blad) > 1 else "bladet " + blad[0]
        ut.append(f"Bollens linje går hel över en ledning på {var}: boll {b['nr']} ({b['text'][:40]}) vid ({b['ring'][0]:.0f}; {b['ring'][1]:.0f}). "
                  "Glappet skulle ta hela linjen, så ringen eller objektet behöver flyttas.")
    for k, blad in avst.values():
        var = "bladen " + ", ".join(blad) if len(blad) > 1 else "bladet " + blad[0]
        ut.append(f"Boll långt från sitt objekt på {var}: boll {k['nr']} ({k['text'][:40]}) vid ({k['ring'][0]:.0f}; {k['ring'][1]:.0f}): "
                  + " och ".join(k["vad"]) + ". Anvisningen boll följer inte med när objektet flyttas: flytta ringen till objektet.")
    for k, blad in krock.values():
        var = "bladen " + ", ".join(blad) if len(blad) > 1 else "bladet " + blad[0]
        ut.append(f"Boll som krockar på {var}: boll {k['nr']} ({k['text'][:40]}) vid ({k['ring'][0]:.0f}; {k['ring'][1]:.0f}) ligger "
                  + " och ".join(k["vad"]) + ". Ringar hålls fria från ledningar, symboler och andra ringar.")
    for (text, nr, d, a, c), blad in grann.values():
        var = "bladen " + ", ".join(blad) if len(blad) > 1 else "bladet " + blad[0]
        ut.append(f"Samma siffra bredvid varandra på {var}: boll {nr} ({text[:40]}) vid ({a[0]:.0f}; {a[1]:.0f}) och ({c[0]:.0f}; {c[1]:.0f}), "
                  f"{d:.0f} mm isär. Lägg dem på en ring med en linje till vardera objektet.")
    return ut


def _rektangel_traff(a, b, x0, y0, x1, y1):
    """(t_in, t_ut) för den del av sträckan a-b (t från 0 till 1) som ligger inne i rektangeln, eller None. Kanten räknas inte som inne:
    en sträcka som börjar på kanten och går ut, eller ligger längs kanten, ger None (Liang-Barsky)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    lo, hi = 0.0, 1.0
    for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dy, a[1] - y0), (dy, y1 - a[1])):
        if abs(p) < 1e-12:
            if q <= 0:
                return None
            continue
        r = q / p
        if p < 0:
            lo = max(lo, r)
        else:
            hi = min(hi, r)
    return (lo, hi) if hi - lo > 1e-9 else None


def genomf_ror(pl, g):
    """(rader, linjer) för genomföringsytan g: rören i de markrör på bladet som går genom ytan, summerade per diameter och färg, och
    linjerna bollen får fästa i: stammen där alla rören genom ytan går tillsammans, annars rörens sträckor inne i ytan (en vriden yta
    prövas mot sin omskrivna rektangel).    Tomma listor när inget markrör går genom ytan."""
    h = genomf_hornen(g)
    xs, ys = [p[0] for p in h], [p[1] for p in h]
    ruta = (min(xs), min(ys), max(xs), max(ys))
    summa, linjer, korsande = {}, [], []
    for o in pl.get("objekt", []):
        if o.get("typ") != "markror" or o.get("bef") or len(o.get("pts") or []) < 2:
            continue
        inne = [(a, b, tr) for a, b in zip(o["pts"], o["pts"][1:]) for tr in [_rektangel_traff(a, b, *ruta)] if tr]
        if not inne:
            continue
        korsande.append(o)
        for a, b, (lo, hi) in inne:
            linjer.append([(a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u) for u in (lo, hi)])
        ror = o.get("ror") if isinstance(o.get("ror"), list) else [[markror_antal(o), o.get("dim"), ""]]
        for r in ror:
            try:
                n, dim, farg = int(r[0]), int(float(r[1])), str(r[2] if len(r) > 2 else "").strip()
            except (TypeError, ValueError, IndexError):
                continue
            summa[(dim, farg)] = summa.get((dim, farg), 0) + n
    if len(korsande) > 1:
        stam = [d["pts"] for d in linje_sammantagning({"objekt": korsande})[1] if d["antal"] == len(korsande)]      # strax utanför ytan)
        linjer = stam or linjer
    nycklar = sorted(summa, key=lambda k: (-k[0], k[1]))      # grövst först, färgerna i bokstavsordning: samma text på alla blad
    return [f"{summa[k]} × {k[0]} mm elrör {k[1]}".strip() for k in nycklar if summa[k] > 0], linjer


BOLL_FORKL_TEXT_X = 70.0      # pt: förklaringstextens början från kolumnens vänsterkant; ringen står före
BOLL_FORKL_RADH = 11.0        # pt: radavstånd när en bolltext bryts
RORFARGER = ("gul", "grön", "gula", "gröna", "röd", "röda", "blå", "svart", "svarta", "grå", "orange", "vit", "vita")   # följer diametern


def boll_forklaring_rader(txt):
    """En kort text blir en rad."""
    ut = []
    for del_ in str(txt).split("\n"):
        if del_.strip():
            ut += _boll_bryt(del_.strip())
    return ut or [""]


def _boll_bryt(txt, bredd=None, pt=10.0):
    """En rad ur bolltexten bruten på kolumnens bredd (se boll_forklaring_rader), eller på bredd pt vid storleken pt (bolltext_rader)."""
    bredd = bredd if bredd is not None else RUTA_HOGERKOL_MIN - BOLL_FORKL_TEXT_X - 8.0
    ord_ = []
    for w in (w for w in str(txt).split(" ") if w):
        if ord_ and (w == "×" or ord_[-1].endswith("×") or (w.isdigit() and len(w) == 3 and ord_[-1][-1:].isdigit())
                     or (w.rstrip(",.;") in RORFARGER and ord_[-1][-1:].isdigit())
                     or (w.rstrip(",.;") == "mm" and ord_[-1][-1:].isdigit()) or (w.rstrip(",.;") == HOJD_REF and ord_[-1].endswith("mm"))):
            ord_[-1] += " " + w
        else:
            ord_.append(w)
    ut, rad = [], ""
    for w in ord_:
        prov = (rad + " " + w).strip()
        if rad and tbredd(prov, "helv", pt) > bredd:
            ut.append(rad)
            rad = w
        else:
            rad = prov
    return ut + [rad] if rad else (ut or [""])


BOLLTEXT_PT = 7.0                      # pt: textstorleken
BOLLTEXT_RADBREDD_PAPPER_MM = 40.0     # längsta rad på papperet innan texten bryts
BOLLTEXT_MARG_PAPPER_MM = 0.6          # luft runt texten inne i den vita rutan
BOLLTEXT_FRI_PAPPER_MM = 0.4           # minsta glipa mellan rutan och en ledning, symbol eller annan ruta
BOLLTEXT_MAX_PAPPER_MM = 40.0          # längsta linjen från objektet till rutan
BOLLTEXT_SMALA_PAPPER_MM = (20.0, 14.0)      # smalare radbredder som prövas när den breda rutan inte går fri från underlaget (en smal fri remsa utanför huset)
BOLLTEXT_KORS_STRAFF_PAPPER_MM = 8.0   # en linje som går över en ledning får så här mycket längre linje på köpet, per korsning (bara i underlagsläget)
BOLLTEXT_UTANFOR_PAPPER_MM = 3.0       # en ruta som går fri från underlaget får ligga så här långt utanför planens fönster, i bladets marginal
BOLLTEXT_STEG_PAPPER_MM = 1.0          # linjens förlängning per försök
BOLLTEXT_OVRIGA_STRAFF_PAPPER_MM = 3.0
BOLLTEXT_VINKEL_MIN_GRAD = 12.0        # linjen får inte gå närmare än så här (grader) längs en av objektets sträckor i fästpunkten; i ett hörn blir det en diagonal
BOLLTEXT_GLAPP_PAPPER_MM = BOLL_LUFT_PAPPER_MM         # linjen slutar så här långt före objektet; en linje som möter en ledning eller stege (streck) går ända fram och får sitt snedstreck


def delar_text_pa_ritning():
    """Sant när delplanerna ritar bollarna som text vid objektet och inte har någon förklaringskolumn (CFG['delplaner']['text_pa_ritning'])."""
    return bool((delplaner_cfg() or {}).get("text_pa_ritning"))


def bolltext_rader(txt, bredd_mm=None):
    """Bolltextens rader som de står i rutan på ritningen: en radbrytning i texten börjar en ny rad, och en rad bryts på BOLLTEXT_RADBREDD_PAPPER_MM."""
    ut = []
    for del_ in str(txt).split("\n"):
        if del_.strip():
            ut += _boll_bryt(del_.strip(), (bredd_mm or BOLLTEXT_RADBREDD_PAPPER_MM) / 25.4 * 72, BOLLTEXT_PT)
    return ut or [""]


def bolltext_matt(txt, s, bredd_mm=None):
    """(rader, bredd, höjd): bolltextens rader och rutans mått i verklig mm (s mm verkligt per mm på papperet), med luft runt texten."""
    rader = bolltext_rader(txt, bredd_mm)
    mm = 25.4 / 72 * s
    marg = BOLLTEXT_MARG_PAPPER_MM * s
    return rader, max(tbredd(r, "helv", BOLLTEXT_PT) for r in rader) * mm + 2 * marg, len(rader) * BOLLTEXT_PT * 1.2 * mm + 2 * marg


def _segment_korsar(p, q, u, v):
    """Sant när sträckorna p-q och u-v korsar varandra i en punkt som ligger innanför båda ändarna (en sträcka som bara rör vid en ände räknas inte)."""
    def o(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    d1, d2, d3, d4 = o(p, q, u), o(p, q, v), o(u, v, p), o(u, v, q)
    return d1 * d2 < 0 and d3 * d4 < 0


BOLLTEXT_SAMMAN_PAPPER_MM = 30.0       # bolltexter med samma text vars anvisningar ligger så nära varandra (i kedja) blir en ruta med en linje till varje


def sla_ihop_bolltexter(poster, s):
    """Anvisningen
    för den gemensamma rutan är medelpunkten av de ingående. Poster som inte slås ihop är oförändrade och i samma ordning."""
    lim = BOLLTEXT_SAMMAN_PAPPER_MM * s
    ut = []
    for p in poster:
        q = next((x for x in ut if x["text"] == p["text"] and any(math.hypot(a[0] - p["anv"][0], a[1] - p["anv"][1]) <= lim for a in x["_anvs"])), None)
        if q is None:
            ut.append({**p, "_anvs": [p["anv"]], "led": list(p["led"]), "agare": set(p["agare"])})
        else:
            q["_anvs"].append(p["anv"])
            q["led"] += p["led"]
            q["agare"] |= p["agare"]
            q["anv"] = (sum(a[0] for a in q["_anvs"]) / len(q["_anvs"]), sum(a[1] for a in q["_anvs"]) / len(q["_anvs"]))
    for q in ut:
        if len(q["_anvs"]) == 1:
            q["anv"] = q["_anvs"][0]
        q.pop("_anvs")
    return ut


def boll_underlag(pl, bak):
    """{"tung": [(linje, 0.0)], "alla": [(linje, 0.0)]} i verklig mm för det en bolltext inte ska täcka (boll_text_fri).  Alla är dessutom arkitektens svaga linjer (gränser, trappor, text).
    En yta är en sluten polylinje."""
    tung, alla = [], []
    for g in bak.get("figurer", []):
        pts = [(float(a), float(b)) for a, b in g["p"]]
        if len(pts) < 2:
            continue
        lin = (pts + [pts[0]] if (g.get("c") or g.get("f")) and len(pts) >= 3 else pts, 0.0)
        alla.append(lin)
        if g.get("k") in ("vagg", "lack") or g.get("f"):
            tung.append(lin)
    for v in golvytor(pl):
        x0, y0, x1, y1 = v["kontur"]
        lin = ([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)], 0.0)
        tung.append(lin)
        alla.append(lin)
    return {"tung": tung, "alla": alla}


def _ruta_krockar(r, hinder, lagda_rutor, lagda_led, fri):
    """Sant när rutan r = (x0, y0, x1, y1) går över en ledning eller symbol i hinder [(linje, halv)], en ruta i lagda_rutor eller en linje i
    lagda_led [(a, b)] som redan lagts. Rutan vidgas med fri (och halv för en bred linje); en sluten linje räknas också när rutans mitt ligger inne i den."""
    x0, y0, x1, y1 = r
    mitt = ((x0 + x1) / 2.0, (y0 + y1) / 2.0)
    for l, h in hinder:
        v = (x0 - h - fri, y0 - h - fri, x1 + h + fri, y1 + h + fri)
        if _sluten(l) and _inne_i(mitt, l):
            return True
        if any(_rektangel_traff(a, b, *v) for a, b in zip(l, l[1:])) or (len(l) == 1 and _i_fonster(l[0], v)):
            return True
    for q in lagda_rutor:
        if q[0] < x1 + fri and x0 < q[2] + fri and q[1] < y1 + fri and y0 < q[3] + fri:
            return True
    v = (x0 - fri, y0 - fri, x1 + fri, y1 + fri)
    return any(_rektangel_traff(a, b, *v) for a, b in lagda_led)


def bolltext_riktningar(fast, linjer, rikt, anv=None):
    """(riktningar, längs) för en bolltext vid fast: rikt (boll_riktningar) utan de riktningar som går längs en av objektets sträckor i fast
    (närmare än BOLLTEXT_VINKEL_MIN_GRAD), och längs = sträckornas enhetsvektorer. En linje i förlängningen av objektets egen linje ser ut som
    en del av objektet. Ersättare är diagonalen mellan den bortvalda riktningen och en annan av rikt: i ett hörn av en yta (normalerna åt två
    håll) blir det diagonalen utåt, vid en ledningsände (förlängningen och de två normalerna) 45° ut från ledningen. Utan sträcka längs någon
    riktning är allt oförändrat; riktningarna står i ordning närmast anv först som i boll_riktningar."""
    langs = []
    for l in linjer:
        for a, b in zip(l, l[1:]):
            L = math.hypot(b[0] - a[0], b[1] - a[1])
            if L < 1e-6:
                continue
            p = _narmast_pa_linje(fast, [a, b])
            if math.hypot(fast[0] - p[0], fast[1] - p[1]) <= 1e-3:
                langs.append(((b[0] - a[0]) / L, (b[1] - a[1]) / L))
    smin = math.sin(math.radians(BOLLTEXT_VINKEL_MIN_GRAD))

    def ar_langs(n):
        return any(abs(n[0] * u[1] - n[1] * u[0]) < smin for u in langs)
    bort = [n for n in rikt if ar_langs(n)]
    if not bort:
        return list(rikt), langs
    diag = []
    for c in bort:
        for o in rikt:
            sx, sy = c[0] + o[0], c[1] + o[1]
            L = math.hypot(sx, sy)
            if o is c or L < 0.3:      # den bortvalda själv, eller motsatta riktningar
                continue
            d = (sx / L, sy / L)
            if not ar_langs(d) and not any(math.hypot(d[0] - k[0], d[1] - k[1]) < 1e-6 for k in diag):
                diag.append(d)
    ut = diag + [n for n in rikt if not ar_langs(n)]
    if anv is not None:
        vx, vy = anv[0] - fast[0], anv[1] - fast[1]
        if math.hypot(vx, vy) >= 1e-3:
            ut = sorted(ut, key=lambda k: -(k[0] * vx + k[1] * vy))
    return ut, langs


def boll_text_fri(fast, riktningar, hinder, lagda_rutor, lagda_led, matt, s, visa=None, underlag=None, langs=()):
    """(ankare, ruta, justering) för en bolltext som fäster i fast: ankaret är där linjen från fast möter rutans kant, rutan (x0, y0, x1, y1) i
    verklig mm med måtten matt = (bredd, höjd) och justeringen 'v' (texten vänsterställd), 'h' (högerställd) eller 'c' (centrerad). I varje
    riktning ur riktningar, sedan de åtta väderstrecken, flyttas rutan ut från fast tills den går fri från hinder, lagda rutor och linjer och ligger
    inom visa; den riktning där linjen blir kortast vinner, en riktning som inte står rät mot objektet med BOLLTEXT_OVRIGA_STRAFF_PAPPER_MM på köpet.
    Går ingen fri står rutan BOLL_LINJE_PAPPER_MM ut i den första riktningen. Linjen från fast till ankaret får inte gå genom en lagd ruta.
     I det läget får
    linjen inte korsa en linje som redan lagts och kostar BOLLTEXT_KORS_STRAFF_PAPPER_MM för varje ledning den går över, och rutan får också stå med hörnet mot objektet (diagonal), och vara smalare (matt är då
    en lista med den bredaste först). langs: enhetsvektorer längs objektets sträckor i fast (bolltext_riktningar); ingen riktning inom
    BOLLTEXT_VINKEL_MIN_GRAD från en av dem prövas, och en diagonal riktning har rutans hörn mot objektet så att texten står snett över det den pekar på."""
    alt = list(matt) if isinstance(matt, list) else [tuple(matt)]
    w, h = alt[0]
    fri, d0 = BOLLTEXT_FRI_PAPPER_MM * s, BOLL_LINJE_PAPPER_MM * s
    smin = math.sin(math.radians(BOLLTEXT_VINKEL_MIN_GRAD))

    def langs_(n):      # riktningen går längs en av objektets sträckor
        return any(abs(n[0] * u[1] - n[1] * u[0]) < smin for u in langs)

    kand = [(tuple(n), 0.0) for n in riktningar if not langs_(n)]
    for a in range(0, 360, 45):
        n = (round(math.cos(math.radians(a)), 6), round(math.sin(math.radians(a)), 6))
        if not langs_(n) and not any(abs(n[0] - k[0][0]) < 0.2 and abs(n[1] - k[0][1]) < 0.2 for k in kand):
            kand.append((n, BOLLTEXT_OVRIGA_STRAFF_PAPPER_MM * s))

    def lage(n, d, w=w, h=h):
        ax, ay = fast[0] + n[0] * d, fast[1] + n[1] * d
        if abs(n[0]) >= abs(n[1]) - 1e-9:
            r = (ax, ay - h / 2.0, ax + w, ay + h / 2.0) if n[0] > 0 else (ax - w, ay - h / 2.0, ax, ay + h / 2.0)
            return (ax, ay), r, ("v" if n[0] > 0 else "h")
        r = (ax - w / 2.0, ay, ax + w / 2.0, ay + h) if n[1] > 0 else (ax - w / 2.0, ay - h, ax + w / 2.0, ay)
        return (ax, ay), r, "c"

    def lage_horn(n, d, w, h):      # diagonal: linjen möter rutans närmaste hörn
        ax, ay = fast[0] + n[0] * d, fast[1] + n[1] * d
        return (ax, ay), (ax if n[0] > 0 else ax - w, ay if n[1] > 0 else ay - h, ax + w if n[0] > 0 else ax, ay + h if n[1] > 0 else ay), ("v" if n[0] > 0 else "h")

    def sok(hind, w, h, ute_mm=0.0, horn=False, kors=None, ned=True):
        bast = None
        vv = None if visa is None else (visa[0] - ute_mm, visa[1] - ute_mm, visa[2] + ute_mm, visa[3] + ute_mm)
        kk = [(n, straff, False) for n, straff in kand] + ([((sx * math.cos(math.radians(v)), sy * math.sin(math.radians(v))), BOLLTEXT_OVRIGA_STRAFF_PAPPER_MM * s, True)
                                                           for v in (15, 30, 45, 60, 75) for sx in (-1, 1) for sy in (-1, 1)
                                                           if not langs_((sx * math.cos(math.radians(v)), sy * math.sin(math.radians(v))))] if horn else [])
        for n, straff, hr in kk:
            if not ned and n[1] < -0.4 and abs(n[0]) > 0.3:      # en diagonal åt nedre hållet: texten hamnar under det den pekar på
                continue
            d = d0
            while d <= BOLLTEXT_MAX_PAPPER_MM * s + 1e-9:
                a, r, j = (lage_horn if hr or (abs(n[0]) > 0.3 and abs(n[1]) > 0.3) else lage)(n, d, w, h)      # en diagonal har rutans hörn mot objektet
                ute = vv is not None and not (vv[0] <= r[0] and vv[1] <= r[1] and r[2] <= vv[2] and r[3] <= vv[3])
                if not ute and not _ruta_krockar(r, hind, lagda_rutor, lagda_led, fri) and not any(
                        _rektangel_traff(fast, a, q[0] - fri, q[1] - fri, q[2] + fri, q[3] + fri) for q in lagda_rutor) and not (
                        kors is not None and any(_segment_korsar(fast, a, c, e) for c, e in lagda_led)):
                    kost = d + straff
                    if kors is not None:      # en linje över en ledning kostar BOLLTEXT_KORS_STRAFF_PAPPER_MM per korsning
                        kost += BOLLTEXT_KORS_STRAFF_PAPPER_MM * s * sum(1 for l, _ in kors for c, e in zip(l, l[1:]) if _segment_korsar(fast, a, c, e))
                    if bast is None or kost < bast[0] - 1e-9:
                        bast = (kost, a, r, j)
                    break
                d += BOLLTEXT_STEG_PAPPER_MM * s
        return bast

    bast = None
    if underlag:
        rad = BOLLTEXT_MAX_PAPPER_MM * s + max(max(m) for m in alt) + fri      # bara det som kan nås av en ruta inom räckvidden prövas
        if not isinstance(underlag, dict):
            underlag = {"alla": list(underlag), "tung": list(underlag)}
        nara = {k: [] for k in ("alla", "tung")}
        for k in nara:
            for l, hh in underlag.get(k, []):
                xs, ys = [q[0] for q in l], [q[1] for q in l]
                if min(xs) - hh <= fast[0] + rad and max(xs) + hh >= fast[0] - rad and min(ys) - hh <= fast[1] + rad and max(ys) + hh >= fast[1] - rad:
                    nara[k].append((l, hh))
        for ned in (False, True):
            for niva in ("alla", "tung"):      # först fri från allt underlag, sedan bara från det tunga (väggar, skraffering, golv)
                for aw, ah in alt:      # den bredaste rutan först; den första som går fri vinner
                    bast = sok(list(hinder) + nara[niva], aw, ah, BOLLTEXT_UTANFOR_PAPPER_MM * s, True, hinder, ned)
                    if bast:
                        break
                if bast:
                    break
            if bast:
                break
    if bast is None:
        bast = sok(hinder, w, h, 0.0, False, None, False) or sok(hinder, w, h)
    if bast:
        return bast[1], bast[2], bast[3]
    return lage(kand[0][0], d0, w, h)


MARKROR_FARG_T = {"gul": "gult", "grön": "grönt", "röd": "rött", "blå": "blått", "svart": "svart", "grå": "grått",
                  "orange": "orange", "vit": "vitt"}       # färgen i markrörets förklaringsrad (gult markrör)


def markror_forklaring(objekt):
    """[(diameter, text)] för teckenförklaringen: en rad per diameter och färg bland bladets markrör, störst först,
    t.ex.  Färgen står i o["farg"] och är gul (kraft) när den saknas; diametern None när inget
    markrör har en."""
    mr = [o for o in objekt if o.get("typ") == "markror"]
    par = {(int(o["dim"]) if o.get("dim") else None, str(o.get("farg") or "gul").strip().lower()) for o in mr}
    return [(d, f"{MARKROR_FARG_T.get(f, f)} markrör{f' {d} mm' if d else ''}".upper())
            for d, f in sorted(par, key=lambda p: (-(p[0] or 0), p[1]))]


def boll_forklaring_hojd(txt):
    """Höjden i pt som en rad i bollförklaringen tar: 26, och BOLL_FORKL_RADH mer för varje rad texten bryts till därutöver."""
    return 26.0 + BOLL_FORKL_RADH * (len(boll_forklaring_rader(txt)) - 1)


def boll_forklaring(pl, s):
    """[(nr, text, lager)] för förklaringen: en rad per siffra på bladet."""
    return _en_rad_per_siffra(bollar(pl, s, bara_lista=True))


def _en_rad_per_siffra(poster):
    """"""
    sett, ut = set(), []
    for b in poster:
        if b["nr"] not in sett:
            sett.add(b["nr"])
            ut.append((b["nr"], b["text"], b["lager"]))
    return ut


def _boll_ring(shape, mitt, rgb):
    """Bollens ring kring mitt (fitz.Point) i papperets mått, vit inuti. Samma ring på planen och i förklaringen."""
    shape.draw_circle(mitt, BOLL_DIAMETER_PAPPER_MM / 2.0 * 72 / 25.4)
    shape.finish(color=rgb, fill=(1, 1, 1), width=BOLL_LINJE_PT)


def _boll_siffra(sida, mitt, nr, rgb):
    """Bollens siffra centrerad i ringen kring mitt (fitz.Point)."""
    import pymupdf as fitz
    pt = BOLL_SIFFRA_PAPPER_MM * 72 / 25.4
    t = str(nr)
    sida.insert_text(fitz.Point(mitt.x - tbredd(t, "helv", pt) / 2.0, mitt.y + pt * 0.36), t, fontsize=pt, fontname="helv", color=rgb)


def boll_linje(b, s):
    """(a, b) för bollens linje i verklig mm: från ringens kant till fästpunkten. None när fästpunkten ligger inne i ringen. 
    Är linjen inte längre än luften och ringen ritas den som förut."""
    (rx, ry), (fx, fy) = b["ring"], b["fast"]
    r = 0.0 if b.get("textlage") else BOLL_DIAMETER_PAPPER_MM / 2.0 * s      # i textläget går linjen hela vägen till rutans kant
    L = math.hypot(fx - rx, fy - ry)
    if L <= r + 1e-9:
        return None
    if (b.get("textlage") or b.get("luft")) and not b.get("streck"):
        g = BOLL_LUFT_PAPPER_MM * s
        if L > r + g + 1e-9:
            fx, fy = fx - (fx - rx) / L * g, fy - (fy - ry) / L * g
    return (rx + (fx - rx) / L * r, ry + (fy - ry) / L * r), (fx, fy)


def boll_glapp(b, s, ledningar):
    """[(t0, t1)] i mm längs bollens linje (boll_linje, från ringens kant), där linjen går över en av ledningarna [(punkter, halv)]: halva
    ledningens bredd plus BOLL_GLAPP_PAPPER_MM på var sida, delat med sinus för korsningsvinkeln (högst en fördubbling). Ligger ledningen
    längs linjen, eller möter bara linjens ände, ger den inget glapp (placeringen väljer då en annan plats). En bit av linjen kortare än
    BOLL_MIN_BIT_PAPPER_MM (före, efter eller mellan glapp) tas bort genom att glappet förlängs över den: en kort stump ser ut som ett streck eller en hake.
    En linje kortare än BOLL_GLAPP_MIN_LINJE_PAPPER_MM får inget glapp och ritas hel (en kort pinne med glapp blir två streck).
    Täcker glappen hela linjen ges ingen lista och linjen ritas hel (boll_glapp_helt, boll_varningar varnar). Tom lista utan korsning."""
    sam, L = _boll_glapp_sam(b, s, ledningar)
    return [] if any(t0 <= 1e-9 and t1 >= L - 1e-9 for t0, t1 in sam) else [(round(t0, 3), round(t1, 3)) for t0, t1 in sam]


def boll_glapp_helt(b, s, ledningar):
    """Sant om ledningarna täcker hela bollens linje (eller så mycket att resten blir kortare än BOLL_MIN_BIT_PAPPER_MM): då finns inget glapp att rita
    och linjen går hel över ledningen. Placeringen ska då flytta ringen eller objektet; boll_varningar meddelar det."""
    sam, L = _boll_glapp_sam(b, s, ledningar)
    return any(t0 <= 1e-9 and t1 >= L - 1e-9 for t0, t1 in sam)


def _boll_glapp_sam(b, s, ledningar):
    """([(t0, t1)], längd) för boll_glapp: glappen sammanslagna och med bitar kortare än BOLL_MIN_BIT_PAPPER_MM borttagna, före avvisning av helt täckt linje."""
    lin = boll_linje(b, s)
    if not lin:
        return [], 0.0
    (ax, ay), (cx, cy) = lin
    L = math.hypot(cx - ax, cy - ay)
    if L < 1e-9 or L < BOLL_GLAPP_MIN_LINJE_PAPPER_MM * s:
        return [], L
    ux, uy = (cx - ax) / L, (cy - ay) / L
    mx, my, rad = (ax + cx) / 2.0, (ay + cy) / 2.0, L / 2.0
    g = BOLL_GLAPP_PAPPER_MM * s
    ut = []
    for pts, halv in ledningar:
        if not _boll_nara(pts, halv, (mx, my), rad):
            continue
        for p, q in zip(pts, pts[1:]):
            vx, vy = q[0] - p[0], q[1] - p[1]
            lv = math.hypot(vx, vy)
            kryss = ux * vy - uy * vx
            if lv < 1e-9 or abs(kryss) < 0.05 * lv:
                continue      # längs linjen
            t = ((p[0] - ax) * vy - (p[1] - ay) * vx) / kryss
            u = ((p[0] - ax) * uy - (p[1] - ay) * ux) / kryss
            if not (0.0 <= u <= 1.0 and 0.0 <= t <= L):
                continue
            h = (halv + g) / max(abs(kryss) / lv, 0.5)
            ut.append((max(0.0, t - h), min(L, t + h)))
    ut.sort()
    ut_ = []
    for t0, t1 in ut:
        if ut_ and t0 <= ut_[-1][1] + 1e-9:
            ut_[-1] = (ut_[-1][0], max(ut_[-1][1], t1))
        else:
            ut_.append((t0, t1))
    m = BOLL_MIN_BIT_PAPPER_MM * s
    sam = []
    for t0, t1 in ut_:
        if sam and t0 - sam[-1][1] < m:
            sam[-1] = (sam[-1][0], max(sam[-1][1], t1))
        else:
            sam.append((t0, t1))
    if sam and sam[0][0] < m:
        sam[0] = (0.0, sam[0][1])
    if sam and L - sam[-1][1] < m:
        sam[-1] = (sam[-1][0], L)
    return sam, L


def boll_linjer(b, s):
    """Bollens linje som bitar [(a, b)] i verklig mm: boll_linje utan glappen b["glapp"] (boll_glapp). Utan glapp en bit, utan linje en tom lista."""
    lin = boll_linje(b, s)
    if not lin:
        return []
    gl = b.get("glapp") or []
    if not gl:
        return [lin]
    (ax, ay), (cx, cy) = lin
    L = math.hypot(cx - ax, cy - ay)
    ux, uy = (cx - ax) / L, (cy - ay) / L
    ut, t = [], 0.0
    for t0, t1 in sorted(gl):
        if t0 > t + 1e-9:
            ut.append(((ax + ux * t, ay + uy * t), (ax + ux * t0, ay + uy * t0)))
        t = max(t, t1)
    if t < L - 1e-9:
        ut.append(((ax + ux * t, ay + uy * t), (cx, cy)))
    return ut


def boll_snedstreck(b, s):
    """(a, b) i verklig mm för snedstrecket där bollens linje möter en ledning, eller None:  Bara när b["streck"]."""
    if not b.get("streck"):
        return None
    (rx, ry), (fx, fy) = b["ring"], b["fast"]
    L = math.hypot(fx - rx, fy - ry)
    if L < 1e-9:
        return None
    ux, uy = (fx - rx) / L, (fy - ry) / L
    c = math.sqrt(0.5)
    tx, ty = ux * c + uy * c, -ux * c + uy * c      # 45° medurs (y uppåt)
    h = BOLL_STRECK_PAPPER_MM / 2.0 * s
    return (fx - tx * h, fy - ty * h), (fx + tx * h, fy + ty * h)


CENTRAL_TEXT_PAPPER_MM = 1.5       # största texthöjd på papperet
CENTRAL_TEXT_MARGINAL = 0.85       # andel av rektangelns längd som texten får ta


def central_beteckning(o):
    """Beteckningen som står i centralens symbol: egenskapen beteckning, annars id. Samma som enlinjeschemats rubrik."""
    return _central_egenskap(o, "beteckning") or str(o.get("id") or "").strip()


def id_i_symbolen(sym, o, s):
    """"""
    if sym.get("utan_id"):      # våningspilen: ett tecken, ingen apparat
        return True
    return o.get("typ") in ENLINJE_TYPER and central_beteckning(o) == str(o.get("id") or "") and bool(central_text_prim(sym, o, s, str(o.get("id") or "")))


def central_text_prim(sym, o, s, txt):
    """('t', x, y, h, text[, vinkel]) i verklig mm för texten mitt i centralsymbolens rektangel, eller None (ingen rektangel, ingen text).
    h krymps tills textens bredd ryms på CENTRAL_TEXT_MARGINAL av rektangelns längd."""
    rek = [g for g in sym.get("geom", []) if g[0] == "r"]
    if not txt or not rek:
        return None
    _, gx, gy, gw, gh = rek[0][:5]
    cx, cy = (gx + gw / 2.0) * s, (gy + gh / 2.0) * s           # rektangelns mitt, lokalt
    h = min(CENTRAL_TEXT_PAPPER_MM, abs(gh) * 0.6) * s
    kk = 72 / 25.4 / s

    def bredd(hh):
        return tbredd(txt, "helv", hh * kk * 1.1) / kk

    while h > 0.5 * s and bredd(h) > abs(gw) * s * CENTRAL_TEXT_MARGINAL:
        h *= 0.95
    rot = o.get("rot", 0) or 0
    v = rot % 360.0
    w = bredd(h)
    if 90.0 < v <= 270.0:            # vänd ett halvt varv så att texten inte står på huvudet
        lx, ly, v = cx + w / 2.0, cy + h * 0.36, (v + 180.0) % 360.0
    else:
        lx, ly = cx - w / 2.0, cy - h * 0.36
    r = _rot(lx, ly, rot)
    x, y = o["x"] + r[0], o["y"] + r[1]
    return ("t", x, y, h, txt, v) if v else ("t", x, y, h, txt)


MARKROR_STRECK_PAPPER_MM = (4.0, 2.5)       # streck och lucka i mm på papperet


def _langsta_etikett(pts, txt, s):
    """(x, y, text) för en linjes etikett: vid mitten av den längsta sträckan. Vågrät sträcka: texten ovanför
    linjen, lodrät: till höger om den. Samma regel i index.html (langstaEtikett)."""
    bast = None
    for a, b in zip(pts, pts[1:]):
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        if bast is None or L > bast[0]:
            bast = (L, a, b)
    if bast is None:
        return None
    _, a, b = bast
    mx, my = (a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0
    if abs(b[0] - a[0]) >= abs(b[1] - a[1]):
        return (mx, my + 0.8 * s, txt)
    return (mx + 1.0 * s, my, txt)


def markror_antal(o):
    """Antal rör i markrörets sträcka: fältet antal, saknas det är det ett rör. Alltid ett heltal, minst 1. Samma regel i
    index.html (markrorAntal). Flera rör på samma sträcka ritas som en linje med antalet i etiketten, inte som parallella linjer."""
    try:
        return max(1, int(o.get("antal") or 1))
    except (TypeError, ValueError):
        return 1


MARKROR_ETIKETT_MIN_MM = 3000      # varje sträcka på minst så här många mm i verkligt mått får en egen etikett


def markror_etiketter(o, s):
    """En etikett på varje sträcka som är minst
    MARKROR_ETIKETT_MIN_MM lång, så att den syns där man tittar och inte bara på den längsta sträckan; är ingen sträcka så lång får den
    längsta en. Texten ligger centrerad på sträckans mitt, vinkel 0 till och med 90 grader åt vänster och lodrätt underifrån och upp, så att
    den läses från höger eller nerifrån och aldrig står på huvudet. Baslinjen ligger 0,8 mm (på papperet) åt vänster om linjen i dess
    riktning: ovanför en vågrät linje, till vänster om en lodrät. (x, y) är textens startpunkt; längden räknas som 0,55 gånger texthöjden
    per tecken, samma som golv_text_pos.  Samma
    regel i index.html (markrorEtiketter)."""
    if o.get("etikett") is False or har_boll(o):
        return []
    dim = str(int(o["dim"])) if o.get("dim") else "?"
    n = markror_antal(o)
    txt = f"{n}×{dim}" if n > 1 else dim
    sträckor = [(math.hypot(b[0] - a[0], b[1] - a[1]), a, b) for a, b in zip(o["pts"], o["pts"][1:])]
    sträckor = [x for x in sträckor if x[0] > 0]
    if not sträckor:
        return []
    valda = [x for x in sträckor if x[0] >= MARKROR_ETIKETT_MIN_MM] or [max(sträckor, key=lambda x: x[0])]
    ut = []
    h = 2.0 * s
    halv = len(txt) * 0.55 * h / 2.0
    for L, a, b in valda:
        dx, dy = b[0] - a[0], b[1] - a[1]
        if dx < 0 or (dx == 0 and dy < 0):             # linjen vänds så att texten aldrig står på huvudet
            a, b, dx, dy = b, a, -dx, -dy
        ux, uy = dx / L, dy / L
        mx, my = (a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0
        ut.append((mx - ux * halv - uy * 0.8 * s, my - uy * halv + ux * 0.8 * s, txt, math.degrees(math.atan2(uy, ux))))
    return ut


LINJE_ID_MINST_PAPPER_MM = 4.0      # linjens längsta sträcka på papperet för att få sin id-text
LINJE_ID_TYPER = ("kabelstege", "armranna", "markror") + tuple(t for t in KABELLINJER if t != "datakabel")      # linjeobjekt som märks med sitt id när meta.id_pa_ritning är på;
                                                    # datakablarna går i ett stråk och märks inte en och en


BUSSTUMP_PAPPER_MM = 10.0      # kortare M-Bus-linje än så får inget id på ritningen


LINJE_LITTERA_TYPER = ("ledlist",)


def linje_littera(o):
    """Armaturlittrat för en LED-list, annars tom sträng."""
    return littera_for({}, o.get("typ")) if o.get("typ") in LINJE_LITTERA_TYPER else ""


def linje_text_delar(e, s):
    """[(x, y, text, teckenhöjd mm på papperet, vinkel)] för en linjetext (x, y, id, vinkel[, littera]): littrat först i armaturlittrans
    storlek och id:t efter det, i linjens riktning."""
    x, y, txt, v = e[:4]
    litt = e[4] if len(e) > 4 else ""
    if not litt:
        return [(x, y, txt, 1.1, v)]
    a = math.radians(v or 0)
    w = tbredd(litt, "helv", LITTERA_PAPPER_MM * s * 1.1) + 0.8 * s
    return [(x, y, litt, LITTERA_PAPPER_MM, v), (x + w * math.cos(a), y + w * math.sin(a), txt, 1.1, v)]


def linje_id_etikett(o, s):
    """(x, y, text, vinkel) för id-texten på ett linjeobjekt (kabelstege, armaturränna, markrör, kabellinje), eller None utan id eller linje.
    
    Texten ligger på mitten av den längsta sträckan, åt vänster om linjens riktning, utanför bandet hos en stege (halva bredden + 0,8 mm på
    papperet), och följer linjen på samma sätt som markrörets etikett: aldrig på huvudet."""
    txt = str(o.get("id") or "").strip()
    pts = o.get("pts") or []
    if not txt or len(pts) < 2 or o.get("koppling"):      # fortsättningen från en våningspil är ledningen från andra planet, ingen egen
        return None
    sträckor = [(math.hypot(b[0] - a[0], b[1] - a[1]), a, b) for a, b in zip(pts, pts[1:])]
    if o.get("typ") == "busskabel" and sum(x[0] for x in sträckor) < BUSSTUMP_PAPPER_MM * s:
        return None      # stumpen mellan dosa och mätare: id-texten skulle ligga över linjen och symbolerna
    L, a, b = max(sträckor, key=lambda x: x[0])
    if L < LINJE_ID_MINST_PAPPER_MM * s:
        return None
    dx, dy = b[0] - a[0], b[1] - a[1]
    if dx < 0 or (dx == 0 and dy < 0):
        a, b, dx, dy = b, a, -dx, -dy
    ux, uy = dx / L, dy / L
    litt = linje_littera(o)
    if o.get("text_pos"):                                  # fast textplats, som för symboler: texten börjar där och följer linjen
        ut = (float(o["text_pos"][0]), float(o["text_pos"][1]), txt, math.degrees(math.atan2(uy, ux)))
        return ut + (litt,) if litt else ut
    halv = (text_bredd_ca(txt, 1.1 * s) + (text_bredd_ca(litt, LITTERA_PAPPER_MM * s) + 0.8 * s if litt else 0.0)) / 2.0
    av = (float(o.get("bredd") or 0) / 2.0 if o["typ"] in ("kabelstege", "armranna") else 0.0) + 0.8 * s
    mx, my = (a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0
    ut = (mx - ux * halv - uy * av, my - uy * halv + ux * av, txt, math.degrees(math.atan2(uy, ux)))
    return ut + (litt,) if litt else ut


ETIKETT_RADAVSTAND_PAPPER_MM = 1.8      # mellan radernas baslinjer i ett block (som id under littera förut: 1,8 mm)
ETIKETT_LUFT_PAPPER_MM = 0.6            # luft mellan symbolen och blocket
SYMBOLTEXT_PAPPER_MM = 1.4              # teckenhöjd för texten vid en symbol (typsnittet ritas 1,1 gånger så stort)
LITTERA_PAPPER_MM = 2.8
ETIKETT_VIKT = {"text": 100.0, "symbol": 100.0, "etikett": 100.0, "vagg": 60.0, "ledning": 30.0}
ETIKETT_TUNN_STEG = 3.0                 # tunna ritlinjer i underlaget (dörrbågar, inredning) under texten: så mycket per linje ...
ETIKETT_TUNN_MAX = 9.0                  # ... högst så här mycket: en text som bara korsar sådana står kvar (de finns överallt i underlaget)
ETIKETT_OK = 10.0                       # största kostnad som räknas som fritt läge
ETIKETT_RAPPORT = {}                    # blad -> [(objekt, kostnad)]: etiketter som inte fick ett fritt läge vid senaste ritningen


def _poly_rect(pts, r):
    """True när polygonen pts och rektangeln r (x0, y0, x1, y1) har yta gemensamt (kantkontakt räknas inte)."""
    x0, y0, x1, y1 = r
    n = len(pts)
    if n < 3:
        return False
    for p in pts:
        if x0 < p[0] < x1 and y0 < p[1] < y1:
            return True
    for k in range(n):
        if _rektangel_traff(pts[k], pts[(k + 1) % n], x0, y0, x1, y1) is not None:
            return True
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    inne, j = False, n - 1
    for i in range(n):
        xi, yi = pts[i]
        xj, yj = pts[j]
        if (yi > cy) != (yj > cy) and cx < (xj - xi) * (cy - yi) / (yj - yi) + xi:
            inne = not inne
        j = i
    return inne


class _EtikettHinder:
    """Rutnät över det en etikett inte ska ligga i: rektanglar (text, symboler), polygoner (väggytor) och sträckor (ledningar, tunna ritlinjer)."""
    CELL = 2000.0

    def __init__(self):
        self.rutor, self.n = {}, 0

    def _lagg(self, post, bb):
        self.n += 1
        post = (self.n,) + post + (bb,)      # bb = omskrivande rektangel: kostnad() avvisar med den innan själva träfftestet
        c = self.CELL
        for i in range(int(bb[0] // c), int(bb[2] // c) + 1):
            for j in range(int(bb[1] // c), int(bb[3] // c) + 1):
                self.rutor.setdefault((i, j), []).append(post)

    def rect(self, slag, r):
        self._lagg((slag, "r", r), r)

    def poly(self, slag, pts):
        self._lagg((slag, "p", pts), (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)))

    def seg(self, slag, a, b):
        self._lagg((slag, "s", (a, b)), (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])))

    def kostnad(self, r, eps):
        """Summan av vikterna för det rektangeln r (krympt med eps) ligger i."""
        ri = (r[0] + eps, r[1] + eps, r[2] - eps, r[3] - eps)
        if ri[2] <= ri[0] or ri[3] <= ri[1]:
            return 0.0
        c, sett, summa, tunn = self.CELL, set(), 0.0, 0.0
        for i in range(int(ri[0] // c), int(ri[2] // c) + 1):
            for j in range(int(ri[1] // c), int(ri[3] // c) + 1):
                for post in self.rutor.get((i, j), ()):
                    bb = post[4]
                    if not (bb[0] < ri[2] and ri[0] < bb[2] and bb[1] < ri[3] and ri[1] < bb[3]):
                        continue      # rektanglarna har ingen yta gemensamt: varken sträcka, polygon eller rektangel kan träffa
                    if post[0] in sett:
                        continue
                    sett.add(post[0])
                    slag, typ, g = post[1], post[2], post[3]
                    if typ == "r":
                        traff = ri[0] < g[2] and g[0] < ri[2] and ri[1] < g[3] and g[1] < ri[3]
                    elif typ == "s":
                        traff = _rektangel_traff(g[0], g[1], *ri) is not None
                    else:
                        traff = _poly_rect(g, ri)
                    if traff:
                        if slag == "tunn":
                            tunn += ETIKETT_TUNN_STEG
                        else:
                            summa += ETIKETT_VIKT[slag]
        return summa + min(tunn, ETIKETT_TUNN_MAX)


def _rad_rect(x, y, txt, hf, s):
    """Rektangeln en textrad tar i verklig mm: baslinje (x, y), teckenhöjd hf mm på papperet (typsnittet ritas 1,1 gånger så stort, som i PDF:en)."""
    f = hf * s * 1.1
    return (x, y - 0.2 * f, x + tbredd(str(txt), "helv", f), y + 0.75 * f)


def _symbol_rutor(o, sym, s, fa_stv):
    """(bbox, polygon eller None, [textrektanglar]) för symbolen: ramen (boll_fastyta) och symbolens egna texter (EXIT, T, PIR i geometrin)."""
    f = boll_fastyta(o, s, fa_stv)
    k = f["linjer"][0] if f.get("linjer") else []
    k = [tuple(p) for p in k]
    x, y = float(o.get("x", 0)), float(o.get("y", 0))
    if len(k) >= 3:
        pol = k[:-1] if k[0] == k[-1] else k
        bb = [min(p[0] for p in pol), min(p[1] for p in pol), max(p[0] for p in pol), max(p[1] for p in pol)]
    else:
        pol, bb = None, [x - 0.8 * s, y - 0.8 * s, x + 0.8 * s, y + 0.8 * s]
    texter = []
    for pr in symbol_prim(objektsymbol(sym, o, s), x, y, o.get("rot", 0), planskala(sym, s)):
        if pr[0] == "t" and not (len(pr) > 5 and pr[5]):
            texter.append(_rad_rect(pr[1], pr[2], pr[4], pr[3] / s, s))
    for r in texter:
        bb = [min(bb[0], r[0]), min(bb[1], r[1]), max(bb[2], r[2]), max(bb[3], r[3])]
    return bb, pol, texter


def etikett_radsteg(h_ovre, h_nedre):
    """mm på papperet mellan baslinjerna för två rader i ett block:"""
    return max(ETIKETT_RADAVSTAND_PAPPER_MM, (0.2 * h_ovre + 0.75 * h_nedre) * 1.1 + 0.1)


UNDERLAG_TEXT_LUFT = 0.3       # i underlagstextens höjd


def kabelmarken(pl, s, bak, syms, fa_stv, hanv, samm_delade, samm_delar, fasta=()):
    """Var kabelmärkena står på bladet: [{"nr", "x", "y", "halv", "lodrat", "obj"}]. x, y är glappets mitt och halv dess halva längd,
    i planens mm; obj är id() för ledningens objekt, None på tjockisen. En siffra per ledning, på den längsta fria vågräta eller lodräta
    sträckan, fri från andra ledningar, symboler, bollar, hänvisningar och underlagets text. Tjockisen får en siffra bara när ingen
    enskild ledning på bladet bär numret. fasta = korsningsglappen (kabel_korsningar): siffran ligger KORS_MARKE_AVSTAND_PAPPER_MM från dem."""
    buss = busskablar(pl)
    med = [(o, kabelmarke(o, buss)) for o in pl.get("objekt", [])]
    med = [(o, nr) for o, nr in med if nr]
    if not med:
        return []
    hind = _EtikettHinder()
    for tx in bak.get("texter", []):
        if int(round(tx.get("r", 0) / 90.0)) % 4 == 0:
            hind.rect("text", (tx["x"], tx["y"] - 0.2 * tx["h"], tx["x"] + tbredd(str(tx["t"]), "helv", tx["h"]), tx["y"] + 0.75 * tx["h"]))
    linjer = []      # (a, b, halva bredden, objektets id)
    for o in pl.get("objekt", []):
        if o.get("dold"):
            continue
        t = o.get("typ")
        if t in KABELLINJER or t in ("kabelstege", "armranna", "markror"):
            if id(o) not in samm_delade:
                pts = o.get("pts") or []
                linjer += [(tuple(a), tuple(b), 0.0, id(o)) for a, b in zip(pts, pts[1:])]
        elif syms.get(t):
            bb, pol, _ = _symbol_rutor(o, syms[t], s, fa_stv)
            if pol:
                hind.poly("symbol", pol)
            else:
                hind.rect("symbol", tuple(bb))
    for dl in samm_delar:
        halv = tjockis_bredd_mm(dl["antal"]) / 2.0 * s if dl["antal"] > 1 else 0.0
        linjer += [(tuple(a), tuple(b), halv, id(dl["obj"]) if dl["obj"] is not None else None) for a, b in zip(dl["pts"], dl["pts"][1:])]
    for sh in (hanv or {}).values():
        if not sh:
            continue
        for (x, y, txt) in sh.get("rader") or []:
            hind.rect("text", _rad_rect(x, y, txt, 2.0, s))
        if sh.get("streck"):
            linjer.append((tuple(sh["streck"][0]), tuple(sh["streck"][1]), 0.0, None))
    try:
        for b in bollar(pl, s):
            rr = BOLL_DIAMETER_PAPPER_MM / 2.0 * s
            hind.rect("text", (b["ring"][0] - rr, b["ring"][1] - rr, b["ring"][0] + rr, b["ring"][1] + rr))
            lin = boll_linje(b, s)
            if lin:
                linjer.append((tuple(lin[0]), tuple(lin[1]), 0.0, None))
    except (KeyError, ValueError, TypeError):
        pass
    h = KABELMARKE_PAPPER_MM * s
    ut = []

    def lagg(obj, nr, a, b, linjebredd):
        """Första fria läget på sträckan a-b, eller False."""
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        lodrat = abs(b[0] - a[0]) < 1.0
        if L < 1.0 or not (lodrat or abs(b[1] - a[1]) < 1.0):
            return False
        ext = tbredd(nr, "helv", h * 1.1) / 2.0 + KABELMARKE_LUFT_PAPPER_MM * s
        halv = ext + linjebredd      # tjockisens fyrkantiga ände går en halv bredd in i glappet
        rest = halv + KABELMARKE_REST_PAPPER_MM * s
        if L < 2 * rest:
            return False
        for andel in (0.5, 0.33, 0.67, 0.2, 0.8):
            d = min(max(andel * L, rest), L - rest)
            x, y = a[0] + (b[0] - a[0]) * d / L, a[1] + (b[1] - a[1]) * d / L
            tvars = 0.55 * h + 0.2 * s
            r = (x - tvars, y - ext, x + tvars, y + ext) if lodrat else (x - ext, y - tvars, x + ext, y + tvars)
            if hind.kostnad(r, 0.05 * s):
                continue
            egen = lambda p_, q_: (abs(p_[0] - a[0]) < 1.0 and abs(q_[0] - a[0]) < 1.0) if lodrat else (abs(p_[1] - a[1]) < 1.0 and abs(q_[1] - a[1]) < 1.0)
            if any(not egen(p_, q_) and _rektangel_traff(p_, q_, r[0] - hb, r[1] - hb, r[2] + hb, r[3] + hb) is not None for p_, q_, hb, _ in linjer):
                continue
            luft = 1.0 * s
            if any(abs(m["x"] - x) < m["rx"] + (r[2] - r[0]) / 2 + luft and abs(m["y"] - y) < m["ry"] + (r[3] - r[1]) / 2 + luft for m in ut):
                continue
            av = KORS_MARKE_AVSTAND_PAPPER_MM * s
            if any(abs(m["x"] - x) < m["rx"] + (r[2] - r[0]) / 2 + av and abs(m["y"] - y) < m["ry"] + (r[3] - r[1]) / 2 + av for m in fasta):
                continue
            gles = KABELMARKE_GLES_PAPPER_MM * s
            if any(m["nr"] == nr and m["lodrat"] == lodrat and abs((m["x"] - x) if lodrat else (m["y"] - y)) < s
                   and abs((m["y"] - y) if lodrat else (m["x"] - x)) < gles for m in ut):
                continue
            ut.append({"nr": nr, "x": x, "y": y, "halv": halv, "lodrat": lodrat, "obj": obj,
                       "rx": (r[2] - r[0]) / 2, "ry": (r[3] - r[1]) / 2})
            return True
        return False

    langd = lambda ab: math.hypot(ab[1][0] - ab[0][0], ab[1][1] - ab[0][1])
    for o, nr in sorted(med, key=lambda q: -sum(langd(ab) for ab in zip(q[0]["pts"], q[0]["pts"][1:]))):
        for a, b in sorted([(p_, q_) for p_, q_, hb, i in linjer if i == id(o) and not hb], key=langd, reverse=True):
            if lagg(id(o), nr, a, b, 0.0):
                break
    saknas = {nr for _, nr in med} - {m["nr"] for m in ut}
    tjocka = sorted([(p_, q_, hb) for p_, q_, hb, i in linjer if hb], key=lambda x: -langd(x[:2]))
    for typ, nr in KABELMARKEN.items():
        if nr not in saknas or not any(dl["typ"] == typ and dl["antal"] > 1 for dl in samm_delar):
            continue
        for a, b, hb in tjocka:
            if lagg(None, nr, a, b, hb):
                break
    return ut


KORS_TYPER = ("teleror", "busskabel", "datakabel", "fiberkabel", "nodsignalkabel")      # ledningar på telebladet som korsningsglappen gäller
KORS_MARKE_AVSTAND_PAPPER_MM = 3.0
KORS_SIDO_PAPPER_MM = 0.45             # glappets halva tvärmått i skärmbilden (bakgrundsfärgad ruta över ledningen)


def _kors_rang(typ, o, buss):
    """Vem som viker för vem på telebladet: datakabeln (tjockisen och enkla) går först, sedan IMD-kabeln, sist rör. Den lägre rangen får glappet."""
    if typ == "datakabel":
        return 3
    if typ == "busskabel" or (typ == "teleror" and o is not None and o.get("kabel") in buss):
        return 2
    return 1


def kabel_korsningar(pl, s, samm_delade, samm_delar):
    """Där två ledningar
    korsar varandra får den med lägre rang (`_kors_rang`) ett glapp, så att man ser att den går förbi; lika rang: den lodräta, som för kraft. En tjockis
    (sammantagen datakabel) klipps aldrig, och glappet blir lika brett som tjockisen plus GLAPP_FRITT_PAPPER_MM på var sida. Glappet är ett kabelmärke
    utan siffra (`nr` ""), så PDF, DXF och skärmbild klipper ledningen på samma ställe som vid ett kabelmärke (`klipp_lucka`). Ändar som möts och
    ledningar i samma linje räknas inte. problem = korsningar som inte fick glapp: ingen av ledningarna är rak och fri nog, eller glappet fick inte
    plats i en rät bit (kortas till det som ryms, dock inte under 0,3 mm på papperet)."""
    if str(pl.get("_blad") or "") != "tele":
        return [], []
    buss = busskablar(pl)
    kant = 0.005 * s + 1e-6
    seg = []      # (a, b, bredd mm i planen, id eller None, rang, objekt eller None, tjockis?)
    for o in pl.get("objekt", []):
        if o.get("typ") in KORS_TYPER and not o.get("dold") and not o.get("bef") and len(o.get("pts") or []) >= 2 and id(o) not in samm_delade:
            r = _kors_rang(o["typ"], o, buss)
            seg += [(tuple(a), tuple(b), TJOCKIS_BREDD_PAPPER_MM * s, id(o), r, o, False) for a, b in zip(o["pts"], o["pts"][1:])]
    for dl in samm_delar:
        if dl["typ"] in KORS_TYPER:
            tj = dl["antal"] > 1
            o = dl["obj"] if dl["antal"] == 1 else None
            seg += [(tuple(a), tuple(b), tjockis_bredd_mm(dl["antal"]) * s, id(o) if o is not None else None, _kors_rang(dl["typ"], o, buss), o, tj)
                    for a, b in zip(dl["pts"], dl["pts"][1:])]
    namn = lambda o: str(o.get("id") or o.get("typ")) if o is not None else "datakabeln (tjockis)"
    ut, problem, sedda = [], [], set()
    for i, (a, b, wa, ia, ra, oa, ta) in enumerate(seg):
        for j in range(i + 1, len(seg)):
            c, e, wc, ic, rc, oc, tc = seg[j]
            if ia is not None and ia == ic:
                continue
            L, M = math.dist(a, b), math.dist(c, e)
            det = (b[0] - a[0]) * (e[1] - c[1]) - (b[1] - a[1]) * (e[0] - c[0])
            if L < 1e-6 or M < 1e-6 or abs(det) < 1e-6 * L * M:
                continue
            u = ((c[0] - a[0]) * (e[1] - c[1]) - (c[1] - a[1]) * (e[0] - c[0])) / det
            v = ((c[0] - a[0]) * (b[1] - a[1]) - (c[1] - a[1]) * (b[0] - a[0])) / det
            if not (kant / L < u < 1 - kant / L and kant / M < v < 1 - kant / M):
                continue
            px, py = a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u
            sin = abs(det) / (L * M)
            rak = lambda p, q: (abs(p[0] - q[0]) < 1e-6) != (abs(p[1] - q[1]) < 1e-6)
            kand = []
            for (p, q, w, idn, r, o, tj), (w2, ar, br) in (((a, b, wa, ia, ra, oa, ta), (wc, c, e)), ((c, e, wc, ic, rc, oc, tc), (wa, a, b))):
                if idn is None or tj or not rak(p, q):
                    continue
                kand.append((r, 0 if abs(p[0] - q[0]) < 1e-6 else 1, p, q, w2, idn, o))
            kand.sort(key=lambda k: (k[0], k[1]))      # lägre rang först; lika rang: den lodräta (0) före den vågräta (1)
            if not kand:
                problem.append(f"Korsning utan glapp: {namn(oa)} och {namn(oc)} vid ({px:.0f}, {py:.0f}): ingen av dem är en rak, enkel ledning som kan ta glappet.")
                continue
            r, orient, p, q, wannan, idn, o = kand[0]
            lodrat = abs(p[0] - q[0]) < 1e-6
            Lp = math.dist(p, q)
            t0 = abs(py - p[1]) if lodrat else abs(px - p[0])
            g = max(GLAPP_PAPPER * s, wannan + 2 * GLAPP_FRITT_PAPPER * s) / max(sin, 0.5)
            halv = g / 2.0
            ok_halv = min(halv, t0, Lp - t0)
            if ok_halv <= 0.3 * s:
                problem.append(f"Korsning utan glapp: {namn(oa)} och {namn(oc)} vid ({px:.0f}, {py:.0f}): glappet får inte plats i en rät bit av {namn(o)}.")
                continue
            if ok_halv < halv:      # glappet kortas till det som ryms, med en liten rest så att det ligger strikt inne i den raka biten
                halv = ok_halv - 0.05 * s
            nyckel = (idn, round(px, 0), round(py, 0))
            if nyckel in sedda:
                continue
            sedda.add(nyckel)
            ut.append({"nr": "", "x": px, "y": py, "halv": halv, "lodrat": lodrat, "obj": idn, "kors": True,
                       "rx": (KORS_SIDO_PAPPER_MM * s if lodrat else halv), "ry": (halv if lodrat else KORS_SIDO_PAPPER_MM * s)})
    return ut, problem


def kabelkorsning_varningar(pl):
    """Korsningar på telebladet som inte fick glapp (kabel_korsningar)."""
    ut = []
    for b, pb in skarmens_blad(pl):
        if b != "tele":
            continue
        s = float(pb.get("ritningsskala", CFG["ritningsskala"]))
        _, problem = kabel_korsningar({**pb, "_blad": "tele"}, s, *linje_sammantagning(pb, s))
        ut += problem
    return list(dict.fromkeys(ut))


def placera_etiketter(pl, s, bak, syms, fa_stv, hanv, samm_delar, litt_fn, id_pa, namn_vid=(), littera=None, bokstaver=None, marken=(), kmarken=()):
    """({id(objekt): {"over"|"litt"|"id": (x, y, text, teckenhöjd mm på papperet)}}, [(objekt, kostnad)]) för bladet pl."""
    kk = 72 / 25.4 / s
    hind = _EtikettHinder()
    eps = 0.12 * s
    for g in bak.get("figurer", []):      # underlaget: väggytor väger tungt, övriga linjer är tunna
        p = [tuple(q) for q in g["p"]]
        if g.get("f") and g.get("c") and len(p) >= 3:
            hind.poly("vagg", p)
        elif len(p) >= 2:
            for a, b in zip(p, p[1:] + ([p[0]] if g.get("c") else [])):
                hind.seg("tunn", a, b)
    for tx in bak.get("texter", []):      # underlagets text (rumsnamn, mått)
        hh = tx["h"] * 0.97
        w = tbredd(str(tx["t"]), "helv", hh)
        q = int(round(tx.get("r", 0) / 90.0)) % 4
        x, y = tx["x"], tx["y"]
        a = UNDERLAG_TEXT_LUFT * hh
        hind.rect("text", [(x - a, y - 0.2 * hh, x + w + a, y + 0.75 * hh), (x - 0.75 * hh, y - a, x + 0.2 * hh, y + w + a),
                           (x - w - a, y - 0.75 * hh, x + a, y + 0.2 * hh), (x - 0.2 * hh, y - w - a, x + 0.75 * hh, y + a)][q])
    info = {}
    for o in pl["objekt"]:
        if o.get("dold"):
            continue
        t = o.get("typ")
        if t == "text":
            f = 9.0 / kk
            hind.rect("text", (o["x"], o["y"] - 0.2 * f, o["x"] + tbredd(str(o.get("text", "")), "helv", f), o["y"] + 0.75 * f))
        elif t == "kabelstege" and o.get("bredd") and len(o.get("pts") or []) >= 2:
            kanter, linjer = stege_geom(o["pts"], o["bredd"], PINN_PAPPER_MM * s)
            for a, b in list(kanter) + list(linjer):
                hind.seg("ledning", tuple(a), tuple(b))
        elif t in ("kabelstege", "armranna", "markror") or t in KABELLINJER:
            pts = [tuple(p) for p in (o.get("pts") or [])]
            for a, b in zip(pts, pts[1:]):
                hind.seg("ledning", a, b)
        else:
            sym = syms.get(t)
            if not sym:
                continue
            bb, pol, texter = _symbol_rutor(o, sym, s, fa_stv)
            info[id(o)] = bb
            if pol:
                hind.poly("symbol", pol)
            else:
                hind.rect("symbol", tuple(bb))
            for r in texter:
                hind.rect("text", r)
    for dl in samm_delar or []:
        halv = tjockis_bredd_mm(dl["antal"]) / 2.0 * s if dl.get("antal", 1) > 1 else 0.0      # tjockisen har en bredd: en text under den syns inte
        for a, b in zip(dl["pts"], dl["pts"][1:]):
            hind.seg("ledning", tuple(a), tuple(b))
            if halv:
                dx, dy = b[0] - a[0], b[1] - a[1]
                langd = math.hypot(dx, dy) or 1.0
                nx, ny = -dy / langd * halv, dx / langd * halv
                hind.poly("symbol", [(a[0] + nx, a[1] + ny), (b[0] + nx, b[1] + ny), (b[0] - nx, b[1] - ny), (a[0] - nx, a[1] - ny)])
    for sh in (hanv or {}).values():
        if not sh:
            continue
        for (x, y, txt) in sh.get("rader") or []:
            hind.rect("text", _rad_rect(x, y, txt, 2.0, s))
        if sh.get("streck"):
            hind.seg("ledning", tuple(sh["streck"][0]), tuple(sh["streck"][1]))
    try:
        for b in bollar(pl, s):
            rr = BOLL_DIAMETER_PAPPER_MM / 2.0 * s
            hind.rect("text", (b["ring"][0] - rr, b["ring"][1] - rr, b["ring"][0] + rr, b["ring"][1] + rr))
            lin = boll_linje(b, s)
            if lin:
                hind.seg("ledning", tuple(lin[0]), tuple(lin[1]))
    except (KeyError, ValueError, TypeError):
        pass      # bollarna är en bonus i hindret; en bolls fel ska inte stoppa ritningen
    ut, rest = {}, []
    rad = ETIKETT_RADAVSTAND_PAPPER_MM * s
    luft = ETIKETT_LUFT_PAPPER_MM * s
    for m in kmarken:      # kabelmärkena står i ledningens glapp; texterna går runt dem
        hind.rect("text", (m["x"] - m["rx"], m["y"] - m["ry"], m["x"] + m["rx"], m["y"] + m["ry"]))
    for m in marken:
        h_ = LEDARTAL_PAPPER_MM * s
        b_ = 0.3 * h_ * len(str(m["n"]))
        hind.rect("text", (m["tx"] - b_, m["ty"] - h_ / 2.0, m["tx"] + b_, m["ty"] + h_ / 2.0))
    f_bok = 1.1 * BRYTARBOKSTAV_PAPPER_MM * s
    bokst = {}      # brytarnas bokstäver har fast plats vid flaggan; allt annat går runt dem
    if bokstaver and bokstaver.get("brytare"):
        ramar_av = {id(o): r for r in brytarramar(pl.get("objekt", []), s) for o in r}
        for o in pl.get("objekt", []):
            t_, sym = bokstaver["brytare"].get(str(o.get("id") or "")), syms.get(o.get("typ"))
            if t_ and sym and id(o) in ramar_av:
                x_, y_ = brytarbokstav_baslinje(o, sym, s, ramar_av[id(o)], t_)
                bokst[id(o)] = (x_, y_, t_, BRYTARBOKSTAV_PAPPER_MM)
                hind.rect("etikett", _rad_rect(x_, y_, t_, BRYTARBOKSTAV_PAPPER_MM, s))
    ordning_ = sorted(pl["objekt"], key=lambda o_: 0 if (o_.get("text_pos") or (syms.get(o_.get("typ")) or {}).get("etikettlage")) else 1)      # uttalade önskemål (text_pos, etikettlage) först: andra etiketter viker för dem
    for o in ordning_:
        sym = syms.get(o.get("typ"))
        if not sym or o.get("dold") or o.get("bef") or id(o) not in info or o["typ"] in namn_vid:
            continue
        x, y = float(o["x"]), float(o["y"])
        litt = str(litt_fn(o, sym) or "")
        over = str(sym.get("over_text") or "")
        idt = str(o.get("id") or "") if id_pa else ""
        if idt and id_i_symbolen(sym, o, s):
            idt = ""
        if not (litt or over or idt):
            continue
        fa_o = objekt_fotavtryck(o, sym, fa_stv)
        k = planskala(sym, s)
        tl = sym.get("textlage")
        man = o.get("text_pos")
        if man:
            lx, ly = float(man[0]), float(man[1])
        elif tl:
            lx, ly = x + tl[0] * k, y + tl[1] * k
        else:
            lx, ly = x + 2.4 * s, y - 2.8 * s
        fast_id = None      # id som har en egen plats: fotavtryckets hörn
        if idt and fa_o and not man:      # en satt textplats (text_pos) gäller även id:t
            fast_id = fotavtryck_etikettpunkt(o, s, fa_o)
        if idt and not fast_id:
            idleg = (lx, ly - rad) if (man or sym.get("geom_skala")) else (x + 2.4 * s, y - 4.6 * s)
        else:
            idleg = None
        h_litt = LITTERA_PAPPER_MM if litt and (littera or {}).get(o.get("typ")) else SYMBOLTEXT_PAPPER_MM
        rader = [(n_, t_, h_) for n_, t_, h_ in (("over", over, 1.1), ("litt", litt, h_litt), ("id", idt if not fast_id else "", 1.1)) if t_]
        leg = {}
        if over:
            leg["over"] = (lx, ly + etikett_radsteg(1.1, h_litt) * s)
        if litt:
            leg["litt"] = (lx, ly)
        if idt and not fast_id:
            leg["id"] = idleg
        val = {}
        if fast_id:
            hind.rect("etikett", _rad_rect(fast_id[0], fast_id[1], idt, 1.1, s))
            val["id"] = (fast_id[0], fast_id[1], idt, 1.1)

        def rektar(plats):
            return [(n_, _rad_rect(plats[n_][0], plats[n_][1], t_, h_, s)) for n_, t_, h_ in rader if n_ in plats]

        def kost(plats):
            return sum(hind.kostnad(r_, eps) for _, r_ in rektar(plats))

        bb = info[id(o)]
        best, bkost = None, None
        if rader:
            kand = []
            pref = sym.get("etikettlage")
            f_top = rader[0][2] * s * 1.1
            f_bot = rader[-1][2] * s * 1.1
            W = max(_rad_rect(0, 0, t_, h_, s)[2] for _, t_, h_ in rader)
            steg = [0.0]      # baslinjernas avstånd från blockets översta rad
            for (_, _, h_ovre), (_, _, h_nedre) in zip(rader, rader[1:]):
                steg.append(steg[-1] + etikett_radsteg(h_ovre, h_nedre) * s)
            H = steg[-1] + 0.75 * f_top + 0.2 * f_bot
            cx, cy = (bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0
            for a in (1.0, 3.0):      # ring 1 intill symbolen, ring 2 med mer luft
                g = luft * a
                R, Lx, Up, Dn = bb[2] + g, bb[0] - g - W, bb[3] + g + H, bb[1] - g
                lage = {"hoger_mitt": (R, cy + H / 2), "hoger_ovan": (R, bb[3]), "hoger_under": (R, bb[1] + H),
                        "over_mitt": (cx - W / 2, Up), "over_vanster": (bb[0], Up), "over_hoger": (bb[2] - W, Up),
                        "vanster_mitt": (Lx, cy + H / 2), "vanster_ovan": (Lx, bb[3]), "vanster_under": (Lx, bb[1] + H),
                        "under_mitt": (cx - W / 2, Dn), "under_vanster": (bb[0], Dn), "under_hoger": (bb[2] - W, Dn),
                        "diag_hoger_over": (R, Up), "diag_vanster_over": (Lx, Up), "diag_hoger_under": (R, Dn), "diag_vanster_under": (Lx, Dn)}
                ordning = ["hoger_mitt", "hoger_ovan", "hoger_under", "over_mitt", "over_vanster", "over_hoger", "under_mitt", "under_vanster",
                           "under_hoger", "vanster_mitt", "vanster_ovan", "vanster_under", "diag_hoger_over", "diag_hoger_under",
                           "diag_vanster_over", "diag_vanster_under"]
                if pref == "ovan":
                    ordning = ["over_mitt", "over_vanster", "over_hoger"] + [n_ for n_ in ordning if not n_.startswith("over_")]
                elif pref == "hoger":
                    ordning = ["hoger_mitt", "hoger_ovan", "hoger_under"] + [n_ for n_ in ordning if not n_.startswith("hoger_")]
                for n_ in ordning:
                    kand.append(lage[n_])
            kandplatser = []
            for (bx, by) in kand:
                top = by - 0.75 * f_top
                kandplatser.append({n_: (bx, top - steg[i]) for i, (n_, _, _) in enumerate(rader)})
            if h_litt == LITTERA_PAPPER_MM:      # en vågrät ledning in i armaturen: littran strax över den och id under, till vänster eller höger
                y_litt = cy + (0.2 * h_litt * 1.1 + 0.13) * s
                i_litt = next(i for i, (n_, _, _) in enumerate(rader) if n_ == "litt")
                for bx in (bb[0] - luft - W, bb[2] + luft):
                    kandplatser.append({n_: (bx, y_litt + steg[i_litt] - steg[i]) for i, (n_, _, _) in enumerate(rader)})
            forsta = [leg] if (not pref or man) else []
            for plats in forsta + kandplatser + ([] if (not pref or man) else [leg]):
                c = kost(plats)
                if bkost is None or c < bkost:
                    best, bkost = plats, c
                if c <= ETIKETT_OK or man:
                    best, bkost = plats, c
                    break
        else:
            best, bkost = {}, 0.0
        for n_, r_ in rektar(best):
            hind.rect("etikett", r_)
        for n_, t_, h_ in rader:
            val[n_] = (best[n_][0], best[n_][1], t_, h_)
        ut[id(o)] = val
        if bkost is not None and bkost > ETIKETT_OK and not man:
            rest.append((o.get("id") or o.get("typ"), bkost))
    for o in pl.get("objekt", []):      # lampans bokstav: en ledig plats intill symbolen, sedan lampans egna texter fått sina
        t_ = (bokstaver or {}).get("ljus", {}).get(str(o.get("id") or ""))
        if not t_ or id(o) not in info or o.get("dold") or o.get("bef"):
            continue
        bb = info[id(o)]
        cx_, cy_ = (bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0
        w_, h_ = tbredd(t_, "hebo", f_bok), 0.718 * f_bok
        kand = []
        for g in (luft, 3.0 * luft, 6.0 * luft):
            hoger, vanster = bb[2] + g, bb[0] - g - w_
            kand += [(hoger, bb[3] - 0.3 * h_), (vanster, bb[3] - 0.3 * h_), (hoger, cy_ + 0.5 * s), (vanster, cy_ + 0.5 * s),
                     (hoger, bb[1] - 0.7 * h_), (vanster, bb[1] - 0.7 * h_), (cx_ - w_ / 2.0, bb[3] + g), (cx_ - w_ / 2.0, bb[1] - g - h_)]
        bast = None
        for x_, y_ in kand:
            c = hind.kostnad(_rad_rect(x_, y_, t_, BRYTARBOKSTAV_PAPPER_MM, s), eps)
            if bast is None or c < bast[0]:
                bast = (c, x_, y_)
            if c <= ETIKETT_OK:
                break
        bokst[id(o)] = (bast[1], bast[2], t_, BRYTARBOKSTAV_PAPPER_MM)
        hind.rect("etikett", _rad_rect(bast[1], bast[2], t_, BRYTARBOKSTAV_PAPPER_MM, s))
        if bast[0] > ETIKETT_OK:
            rest.append((f"{o.get('id')} bokstav", bast[0]))
    for k_, v_ in bokst.items():
        ut.setdefault(k_, {})["bokstav"] = v_
    if id_pa:      # id på linjeobjekten (kabelstege, kabellinje, markrör, armaturränna): flyttas längs linjen eller till andra sidan vid en krock
        for o in pl["objekt"]:
            if o.get("typ") not in LINJE_ID_TYPER or o.get("bef") or o.get("dold"):
                continue
            kand = linje_id_kandidater(o, s)
            if not kand:
                continue
            best, bkost = None, None
            for e in kand:
                c = hind.kostnad(_roterad_rect(e, 1.1, s), eps)
                if bkost is None or c < bkost:
                    best, bkost = e, c
                if c <= ETIKETT_OK:
                    break
            hind.rect("etikett", _roterad_rect(best, 1.1, s))
            ut[id(o)] = {"linje": best}
            if bkost > ETIKETT_OK:
                rest.append((o.get("id") or o.get("typ"), bkost))
    return ut, rest


def linje_id_kandidater(o, s):
    """Platser för id-texten på ett linjeobjekt, [(x, y, text, vinkel)], den första är linje_id_etikett (mitten av längsta sträckan, vänster
    sida)."""
    forsta = linje_id_etikett(o, s)
    if not forsta:
        return []
    if o.get("text_pos"):
        return [forsta]
    txt = forsta[2]
    pts = o.get("pts") or []
    halvbredd = float(o.get("bredd") or 0) / 2.0 if o["typ"] in ("kabelstege", "armranna") else 0.0
    av = halvbredd + 0.8 * s
    litt = linje_littera(o)
    hh = 0.9 * (LITTERA_PAPPER_MM if litt else 1.1) * s                       # textens höjd (versaler) i mm
    ut = [forsta]
    sträckor = sorted(((math.hypot(b[0] - a[0], b[1] - a[1]), a, b) for a, b in zip(pts, pts[1:])), key=lambda x: -x[0])[:3]
    for L, a, b in sträckor:
        if L <= 0:
            continue
        dx, dy = b[0] - a[0], b[1] - a[1]
        if dx < 0 or (dx == 0 and dy < 0):
            a, b, dx, dy = b, a, -dx, -dy
        ux, uy = dx / L, dy / L
        halv = (text_bredd_ca(txt, 1.1 * s) + (text_bredd_ca(litt, LITTERA_PAPPER_MM * s) + 0.8 * s if litt else 0.0)) / 2.0
        if L < 2 * halv:
            continue
        for f in (0.5, 0.25, 0.75):
            mx, my = a[0] + dx * f, a[1] + dy * f
            for sida in (1, -1):
                d = av if sida == 1 else -(av + hh)
                ut.append((mx - ux * halv - uy * d, my - uy * halv + ux * d, txt, math.degrees(math.atan2(uy, ux))) + ((litt,) if litt else ()))
    return ut


def _roterad_rect(e, hf, s):
    """Rektangeln (x0, y0, x1, y1) som en roterad text (x, y, text, vinkel) tar i verklig mm, teckenhöjd hf mm på papperet."""
    x, y, txt, v = e[:4]
    if len(e) > 4 and e[4]:      # littera före id:t: bredden och höjden är littrans
        txt, hf = f"{e[4]}  {txt}", LITTERA_PAPPER_MM * 0.8
    f = hf * s * 1.1
    w = tbredd(str(txt), "helv", f)
    c, sn = math.cos(math.radians(v or 0)), math.sin(math.radians(v or 0))
    hh = [(0.0, -0.2 * f), (w, -0.2 * f), (w, 0.75 * f), (0.0, 0.75 * f)]
    xs = [x + a * c - b * sn for a, b in hh]
    ys = [y + a * sn + b * c for a, b in hh]
    return (min(xs), min(ys), max(xs), max(ys))


SLUTSTRECK_PAPPER_MM = 3.0       # tvärstrecket där en linje fortsätter på en annan ritning, hela längden på papperet


def text_bredd_ca(txt, h):
    """Textens ungefärliga bredd i samma enhet som h: 0,55 gånger texthöjden per tecken (samma tal som markror_etiketter och
    golv_text_pos). Används för radbrytning och textrutor, så att Python och index.html räknar lika."""
    return len(txt) * 0.55 * h


def bryt_rader(txt, h, maxb):
    """Ordvis radbrytning: rader som var och en är högst maxb bred (text_bredd_ca); ett ord som är bredare står ensamt på sin rad."""
    rader, rad = [], ""
    for ordet in txt.split():
        prov = f"{rad} {ordet}" if rad else ordet
        if rad and text_bredd_ca(prov, h) > maxb:
            rader.append(rad)
            rad = ordet
        else:
            rad = prov
    if rad:
        rader.append(rad)
    return rader


LEDTEXT_RADBREDD_PAPPER_MM = 18.0   # en hänvisning bryts på flera rader när den blir bredare än så på papperet
LEDTEXT_RADAVSTAND = 1.4            # avstånd mellan raderna i texthöjder
LEDTEXT_LUCKA_PAPPER_MM = 0.8       # luckan mellan linjens ände och textrutan
LEDTEXT_AVSTAND_PAPPER_MM = 1.0     # avståndet från tvärstrecket till texten när den står kvar vid slutpunkten
LEDTEXT_ANKARE_PAPPER_MM = 3.0      # en flyttad hänvisnings linje börjar så här långt in på linjen från slutpunkten (högst halva sträckan)


def ledtext(rader, h, x0, topp, ankare=None, lucka=0.0):
    """Linjen slutar lucka från rutan; ligger ankaret i rutan blir det ingen linje.
    {"rader": [(x, y, text)] med baslinjens startpunkt, "linje": (a, b) eller None, "ruta": (x0, y0, x1, y1)}. Samma regel i
    index.html (ledtext)."""
    w = max([text_bredd_ca(r, h) for r in rader] or [0.0])
    ut = [(x0, topp - 0.8 * h - i * LEDTEXT_RADAVSTAND * h, r) for i, r in enumerate(rader)]
    ruta = (x0, topp - 0.8 * h - max(len(rader) - 1, 0) * LEDTEXT_RADAVSTAND * h - 0.25 * h, x0 + w, topp)
    linje = None
    if ankare is not None and rader:
        ax, ay = float(ankare[0]), float(ankare[1])
        px = min(max(ax, ruta[0] - lucka), ruta[2] + lucka)
        py = min(max(ay, ruta[1] - lucka), ruta[3] + lucka)
        if math.hypot(px - ax, py - ay) > 1e-6:
            linje = ((ax, ay), (px, py))
    return {"rader": ut, "linje": linje, "ruta": ruta}


def slut_hanvisning(o, s):
    """Gäller ett objekt med `slutstreck: true`
    eller en text i `hanvisning`. None utan något av dem eller utan en sträcka med längd. Annars {"streck": (a, b), "rader":
    [(x, y, text)], "linje": (a, b) eller None}. Strecket står vinkelrätt mot sista sträckan med längd, mitt på slutpunkten,
    SLUTSTRECK_PAPPER_MM långt på papperet.  Med `hanvisning_pos` = [x, y] står blocket med övre vänstra
    hörnet där och en enkel linje går till det (ledtext) från en punkt LEDTEXT_ANKARE_PAPPER_MM in på linjen; annars står blocket LEDTEXT_AVSTAND_PAPPER_MM bortom
    strecket i linjens riktning, utan linje. Samma regel i index.html (slutHanvisning)."""
    txt = str(o.get("hanvisning") or "").strip()
    if not (o.get("slutstreck") or txt):
        return None
    pts = o.get("pts") or []
    a = b = None
    for i in range(len(pts) - 1, 0, -1):
        L = math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1])
        if L > 0:
            a, b = pts[i - 1], pts[i]
            break
    if b is None:
        return None
    ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
    vx, vy = -uy, ux
    halv = SLUTSTRECK_PAPPER_MM / 2.0 * s
    streck = ((b[0] - vx * halv, b[1] - vy * halv), (b[0] + vx * halv, b[1] + vy * halv))
    if not txt:
        return {"streck": streck, "rader": [], "linje": None, "ruta": None}
    h = 2.0 * s
    rader = bryt_rader(txt, h, LEDTEXT_RADBREDD_PAPPER_MM * s)
    w = max(text_bredd_ca(r, h) for r in rader)
    hojd = 0.8 * h + (len(rader) - 1) * LEDTEXT_RADAVSTAND * h
    pos = o.get("hanvisning_pos")
    if _ar_punkt(pos):      # linjen börjar en bit in på linjen, så att den inte förlänger tvärstrecket
        d = min(LEDTEXT_ANKARE_PAPPER_MM * s, L / 2.0)
        lt = ledtext(rader, h, float(pos[0]), float(pos[1]), (b[0] - ux * d, b[1] - uy * d), LEDTEXT_LUCKA_PAPPER_MM * s)
    else:
        g = LEDTEXT_AVSTAND_PAPPER_MM * s
        if abs(ux) >= abs(uy):                            # vågrät linje: texten bortom strecket, mitt för linjen
            x0, topp = (b[0] + g if ux > 0 else b[0] - g - w), b[1] + hojd / 2.0
        else:                                             # lodrät linje: texten ovanför eller nedanför strecket, centrerad
            x0, topp = b[0] - w / 2.0, (b[1] + g + hojd if uy > 0 else b[1] - g)
        lt = ledtext(rader, h, x0, topp)
    return {"streck": streck, "rader": lt["rader"], "linje": lt["linje"], "ruta": lt["ruta"]}


HANVISNING_SAMMAN_PAPPER_MM = 15.0     # ledningar med samma hänvisningstext vars slutpunkter ligger så nära varandra (i kedja) får en gemensam text


def hanvisningar(objekt, s):
    """{id(o): slut_hanvisning(o, s)} för objekten med slutstreck eller hänvisning.  Blocket står bortom den yttersta slutpunkten i den första
    ledningens riktning och mitt för slutpunkterna; en `hanvisning_pos` på någon av dem gäller inte i en sådan grupp. Den första ledningen i
    gruppen bär raderna, alla bär sin linje, och alla har gruppen (medl) och raderna (gemensam). Skärmen hämtar samma data (skarmhanvisningar)."""
    ut, grupper = {}, {}
    for o in objekt:
        sh = slut_hanvisning(o, s)
        if not sh:
            continue
        ut[id(o)] = sh
        txt = str(o.get("hanvisning") or "").strip()
        if txt and sh["rader"]:
            grupper.setdefault(txt, []).append(o)

    def slut(o):
        pts = o.get("pts") or []
        for i in range(len(pts) - 1, 0, -1):
            L = math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1])
            if L > 0:
                return pts[i], ((pts[i][0] - pts[i - 1][0]) / L, (pts[i][1] - pts[i - 1][1]) / L), L
        return None

    lim = HANVISNING_SAMMAN_PAPPER_MM * s
    for txt, lista in grupper.items():
        if len(lista) < 2:
            continue
        rest, kedjor = list(lista), []
        while rest:
            kedja = [rest.pop(0)]
            vaxer = True
            while vaxer:
                vaxer = False
                for o in list(rest):
                    if any(math.hypot(slut(o)[0][0] - slut(q)[0][0], slut(o)[0][1] - slut(q)[0][1]) <= lim for q in kedja):
                        kedja.append(o)
                        rest.remove(o)
                        vaxer = True
            if len(kedja) > 1:
                kedjor.append(kedja)
        for kedja in kedjor:
            kedja.sort(key=lambda o: lista.index(o))
            ender = [slut(o) for o in kedja]
            ux, uy = sum(e[1][0] for e in ender), sum(e[1][1] for e in ender)      # ledningarnas medelriktning (de kan sluta i olika vinklar)
            n_ = math.hypot(ux, uy) or 1.0
            ux, uy = ux / n_, uy / n_
            h = 2.0 * s
            rader = bryt_rader(txt, h, LEDTEXT_RADBREDD_PAPPER_MM * s)
            w = max(text_bredd_ca(r, h) for r in rader)
            hojd = 0.8 * h + (len(rader) - 1) * LEDTEXT_RADAVSTAND * h
            g = LEDTEXT_AVSTAND_PAPPER_MM * s
            xs, ys = [e[0][0] for e in ender], [e[0][1] for e in ender]
            if abs(ux) >= abs(uy):
                x0 = (max(xs) + g) if ux > 0 else (min(xs) - g - w)
                topp = sum(ys) / len(ys) + hojd / 2.0
            else:
                x0 = sum(xs) / len(xs) - w / 2.0
                topp = (max(ys) + g + hojd) if uy > 0 else (min(ys) - g)
            for k, o in enumerate(kedja):
                (ex, ey), (vx, vy), L = ender[k]
                d = min(LEDTEXT_ANKARE_PAPPER_MM * s, L / 2.0)
                lt = ledtext(rader, h, x0, topp, (ex - vx * d, ey - vy * d), LEDTEXT_LUCKA_PAPPER_MM * s)
                ut[id(o)] = {"streck": ut[id(o)]["streck"], "rader": lt["rader"] if k == 0 else [], "linje": lt["linje"], "ruta": lt["ruta"] if k == 0 else None,
                             "medl": [id(q) for q in kedja], "gemensam": lt["rader"]}
    return ut


def _pdf_ledtext(sida, sh, P, lt, rgb, fs):
    """Ritar en ledtext (rader och linje, se ledtext) i PDF:en: vågräta rader och en tunn linje, lika bred som bollens."""
    if lt.get("linje"):
        sh.draw_line(P(*lt["linje"][0]), P(*lt["linje"][1]))
        sh.finish(color=rgb, width=BOLL_LINJE_PT)
    for x, y, t in lt.get("rader", []):
        sida.insert_text(P(x, y), t, fontsize=fs, fontname="helv", color=rgb)


def _dxf_ledtext(d, lager, lt, h, LT=None):
    """Samma ledtext i DXF:en, på objektets lager."""
    if lt.get("linje"):
        d.linje(lager, lt["linje"][0], lt["linje"][1], lt=LT)
    for x, y, t in lt.get("rader", []):
        d.textm(lager, (x, y), h, t)


ARMRANNA_BREDD_STD = 70          # mm; W70 finns i Fzv i 50, 70 och 100 mm
ARMRANNA_LANGD_MM = 3000


def armranna_bredd(o):
    return int(o.get("bredd") or ARMRANNA_BREDD_STD)


def armranna_forklaring(objekt):
    """Förklaringsradens text för armaturskenan: 'ARMATURSKENA AS 70', med flera bredder 'ARMATURSKENA AS 70, AS 100'.
      AS då»); typen heter armranna i koden och lagret E-ARMRANNA."""
    bredder = sorted({armranna_bredd(o) for o in objekt if o.get("typ") == "armranna"})
    return "ARMATURSKENA " + ", ".join(f"AS {b}" for b in bredder)


ARM_PA_RANNA_TOLERANS_MM = 150      # en armatur räknas ligga på en ränna när dess mitt är högst så långt från rännans linje


def _avstand_till_linje(p, pts):
    """Kortaste avstånd i mm från punkten p till polylinjen pts."""
    bast = float("inf")
    for a, b in zip(pts, pts[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2))
        bast = min(bast, math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy)))
    return bast


def armatur_pa_ranna(pl, typ):
    """(antal på ränna, antal) för punktobjekt av typen: en armatur ligger på rännan när dess mitt är högst
    ARM_PA_RANNA_TOLERANS_MM från en armaturrännas linje."""
    alla = pl.get("_objekt_alla", pl["objekt"])         # ett blad har bara sitt urval; rännan ligger på kanalisationsbladet
    rannor = [o["pts"] for o in alla if o.get("typ") == "armranna" and len(o.get("pts", [])) >= 2]
    ob = [o for o in pl["objekt"] if o.get("typ") == typ and "x" in o and not o.get("bef")]
    pa = sum(1 for o in ob if any(_avstand_till_linje((o["x"], o["y"]), r) <= ARM_PA_RANNA_TOLERANS_MM for r in rannor))
    return pa, len(ob)


def littera_for(pl, typ):
    """Armaturtypens littera enligt Armaturförteckningens mall, sid 2: bokstav och löpnummer ur CFG['littera'] ('L1', 'N2')
    plus montagebokstav ur CFG['montage'] för L-armaturer.  Tom sträng för typer utan littera.
    Numren i CFG['littera'] ska bilda 1..N utan luckor över typerna med placerade objekt; littera.py kontrollerar det
    och skriver numren (ELPLAN_REGLER.md → Armaturlittera)."""
    if pl.get("_littera") is not None:                  # ett delblad: littran räknas på hela bladet, inte på delens urval
        return pl["_littera"].get(typ, "")
    bas = (CFG.get("littera") or {}).get(typ, "")
    if not bas.startswith("L"):
        return bas
    bastyp = typ.split("@")[0]
    m = (CFG.get("montage") or {}).get(bastyp, "")
    if bastyp in (CFG.get("montage_ranna") or []):
        pa, n = armatur_pa_ranna(pl, bastyp)
        if n and pa == n:
            m = "S"
    return bas + m


def littera_nyckel(o):
    """Samma i index.html (litNyckel) och littera.py."""
    h = _hojd_tal(o.get("h"))
    k = f'{o.get("typ", "")}@{h}'
    return k if h is not None and k in (CFG.get("littera") or {}) else o.get("typ", "")


def littera_alla(pl):
    """{typ: littera} för alla typer som har littera i projektet. Samma värden går till ritningen, teckenförklaringen
    och skärmen (index.html, /api/littera)."""
    return {t: littera_for(pl, t) for t in (CFG.get("littera") or {})}


def symboltext(o, lit):
    """Texten vid en symbol på ritningen: armaturens littera (lit) följt av objektets egen text."""
    return " ".join(x for x in (lit or "", o.get("text") or "") if x)


def symbolnamn_text(sym, o):
    """"""
    namn, egen = str(sym.get("namn") or "").strip(), str(o.get("text") or "").strip()
    if not egen:
        return namn
    forsta = namn.split(" ")[0].lower() if namn else ""
    return egen if (not namn or egen.lower().startswith(forsta)) else f"{namn} {egen}"


def tbredd(txt, font="helv", pt=10.0):
    """Textens bredd i pt, mätt som den ritas (fitz.get_text_length mäter å, ä, ö för smalt). Se enlinje.tbredd."""
    import enlinje
    return enlinje.tbredd(txt, font, pt)


LITTERA_KOL = 24        # pt: bredden på littera-kolumnen i teckenförklaringen
EXTRA_RAD = 10          # pt: extra höjd för en symbolrad som har en andra rad (montage, höjd)


def teckenforklaring_extra(pl, sym):
    """Andra raden under en symbol i teckenförklaringen: montage på armaturränna (räknat ur placeringen) och höjd
    över golv. Tom sträng när inget finns att redovisa eller projektet inte har ritningsblock."""
    if not CFG.get("ritningsblock") or sym.get("_basnamn"):
        return ""
    delar = []
    if sym["id"] in (CFG.get("montage_ranna") or []):
        pa, n = armatur_pa_ranna(pl, sym["id"])
        if n and pa == n:
            delar.append("på armaturskena")
        elif pa:
            delar.append(f"{pa} av {n} på armaturskena")
    typer = [x["id"] for x in symboler() if x["namn"] == sym["namn"]] if sym.get("namn") else [sym["id"]]      # samma namn är en rad i förklaringen
    h, saknas, n = hojdsammanfattning(pl, typer)
    if h == f"h {tusental(STANDARDHOJD_MM)} mm" and set(typer) <= set(STANDARDHOJD_TYPER):
        h = ""
    if h and not saknas and "-" not in h:
        delar.append(h)
    return ", ".join(delar)


def hojdsammanfattning(pl, typ, prefix="h "):
    """(text, saknas, antal) för alla objekt av typen: 'h 1 200 mm' eller 'h 900-1 200 mm' (prefix 'UK ' för
    kabelstege och armaturränna). Texten är tom när ingen har höjd; saknas = antal objekt utan höjd."""
    typer = (typ,) if isinstance(typ, str) else tuple(typ)
    hs = [hojd_av(pl, o) for o in pl["objekt"] if o.get("typ") in typer and not o.get("bef") and not o.get("lodrat")]      # lodräta stegar har ingen underkant i planen
    satta = [h for h in hs if h is not None]
    if not satta:
        return "", len(hs), len(hs)
    lo, hi = min(satta), max(satta)
    txt = f"{prefix}{tusental(lo)} mm" if lo == hi else f"{prefix}{tusental(lo)}-{tusental(hi)} mm"
    return txt, len(hs) - len(satta), len(hs)


def ks_ar_hojdtext(pl, typ):
    """Underkantshöjd för KS eller AS till teckenförklaringen ('UK 5 000 mm ÖG'), tom utan höjd."""
    if not CFG.get("ritningsblock"):
        return ""
    h, saknas, n = hojdsammanfattning(pl, typ, "UK ")
    return f"{h} {HOJD_REF}" if h and not saknas else ""      # som teckenforklaring_extra: bara när alla har höjd


def stampeldatum(pl):
    """Ritningens stämpeldatum ur meta.stampeldatum (ÅÅÅÅ-MM-DD), None när det inte är satt eller inte är ett datum."""
    d = str((pl.get("meta") or {}).get("stampeldatum") or "").strip()
    try:
        return datetime.date.fromisoformat(d).isoformat()
    except ValueError:
        return None


def ritningsdatum(pl):
    """Datum i namnrutan: stämpeldatumet när det är satt, annars dagens datum vid export (meta['datum_fast'] för prov).
    Placeringens meta.datum sattes när filen skapades och blir gammalt."""
    return stampeldatum(pl) or pl.get("meta", {}).get("datum_fast") or datetime.date.today().isoformat()


def _langd_pts(pts):
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))


def passpunkter(bak):
    """Upp till tre hörnpunkter i bakgrunden (projektets koordinater) att passa in mot i ett annat underlag: det
    verkliga hörn som ligger närmast byggnadens nedre vänstra, nedre högra och övre vänstra hörn. Väggfyllningar går
    före övriga linjer. Punkter på visningsrutans kant uteslutas: där är väggen avklippt och hörnet inte verkligt.
    Returnerar [(namn, (x, y))]."""
    figs = [f for f in bak.get("figurer", []) if f["k"] != "lack"]
    vx0, vy0, vx1, vy1 = bak.get("visa") or (-1e12, -1e12, 1e12, 1e12)

    def pa_kant(p):
        return min(abs(p[0] - vx0), abs(p[0] - vx1), abs(p[1] - vy0), abs(p[1] - vy1)) < 1.0

    for urval in ([f for f in figs if f.get("f")], figs):
        pts = list({(p[0], p[1]) for f in urval for p in f["p"] if not pa_kant(p)})
        if len(pts) >= 3:
            break
    else:
        return []
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    ut = []
    for namn, (cx, cy) in (("P1", (x0, y0)), ("P2", (x1, y0)), ("P3", (x0, y1))):
        p = min(pts, key=lambda q: ((q[0] - cx) ** 2 + (q[1] - cy) ** 2, q))
        if all(p != q for _, q in ut):
            ut.append((namn, p))
    return ut


def export_ram(pl):
    """Vilket koordinatsystem DXF:en skrivs i: (namn, T). 'projekt' = projektets egna; 'underlag' = underlagets
    (filens koordinater, så att exporten hamnar över DWG:n). Automatiskt: underlagets när det är en DWG/DXF."""
    u = CFG.get("_underlag")
    if not u:
        return "projekt", TIDENT
    val = (pl.get("meta") or {}).get("export_ram") or "auto"
    if val == "auto":
        val = "underlag" if u.get("typ") in ("dwg", "dxf") else "projekt"
    return val, (u["T"] if val == "underlag" else TIDENT)


def bara_el(pl):
    """Ska DXF:en bara bära elen, utan underlaget? Projektets val i meta gäller.  Ett PDF-underlag har ingen fil att
    referera till och kopieras in som förut."""
    meta = pl.get("meta") or {}
    if "export_bara_e" in meta:
        return bool(meta["export_bara_e"])
    cad = CFG.get("origo") == "dwg" or (CFG.get("_underlag") or {}).get("typ") in ("dwg", "dxf")
    return bool(CFG.get("export_bara_e")) and cad


def dxf_kabeldata(pl):
    """Kabellistans uppgifter för linjerna i DXF:en: ({(grupp, sträcka i gruppledningar): fält}, {objektets id: fält eller lista av
    fält}). Den andra gäller ritade kabellinjer och rör. Kabel-id är uppdragets: en kompletterande ritning numrerar efter värdens."""
    per_stracka, per_objekt = {}, {}
    egna = _numrera_efter(_kabellista_egen(pl, data=False), _nummerforskjutning())
    for r in _lasta_nummer(egna, pl, Path(CFG.get("_fil") or "").name):
        falt = {"kabel_id": r["id"], "grupp": r["grupp"], "kabel": r["kabel"],
                "sakring": r["sakring"], "fran": r["fran"], "till": r["till"],
                "kabel_langd_m": _sv(r["langd_m"]) if r.get("langd_m") is not None else ""}      # hela kabeln, inte strecket
        falt = {k: v for k, v in falt.items() if v and v != "ej angiven"}
        if r["grupp"]:
            for i in r.get("strackor") or []:
                per_stracka[(r["grupp"], i)] = falt
        else:
            per_objekt[r["id"]] = falt
    per_objekt.update(_dxf_stigare(pl))
    return per_stracka, per_objekt


def _dxf_stigare(pl):
    """{linjens id: fält} för den ritade kraftkabeln till en våningspil: den är samma kabel som värdritningens, med dess kabel-id.
    Längden står på värdritningens streck och i kabellistan."""
    vard = _nummervard()
    if not vard:
        return {}
    p = vard[1]
    har = {o.get("id"): o for o in pl.get("objekt", []) if o.get("typ") in FORDELNINGSTYPER and not o.get("dold")}
    antal = _gruppkablar(p)
    ut = {}
    for o in pl.get("objekt", []):
        g = str(o.get("leder") or "").strip()
        if o.get("typ") != "kraftkabel" or not o.get("koppling") or g not in antal or antal[g][2] not in har:
            continue
        info = p.get("grupper", {}).get(g, {})
        las = kabellas(pl).get(g, {})

        def numret(nr):      # samma kabel som i kabellistan: det låsta numret går före
            return next((v for n, v in las.items() if n.endswith("|" + antal[g][3][nr - 1])), nr)

        kablar = [{"kabel_id": f"{g}-{numret(nr)}", "grupp": g, "kabel": grupp_kabeltext(info), "fran": antal[g][2]} for nr in antal[g][1]]
        ut[o.get("id")] = [{k: v for k, v in f.items() if v} for f in kablar]
    return ut


def dxf_xdata(kablar):
    """XDATA-strängarna för ett streck. En kabel: alla dess uppgifter. Flera i samma sträckning (tjockisen): antalet, och varje kabels
    id och grupp; typ och längd står på kabelns egna streck."""
    if len(kablar) == 1:
        return [f"{k}={v}" for k, v in kablar[0].items()]
    if not kablar:
        return []
    return [f"antal={len(kablar)}"] + [f"{k}={f[k]}" for f in kablar for k in ("kabel_id", "grupp") if f.get(k)]


def dxf_attribut(pl):
    """{id(objekt): egenskaperna i IFC-uppsättningen BIP}: samma källa och samma plan och BSABe som IFC-exporten."""
    import ifc_arbetsmodell
    ifc, inst = CFG.get("ifc") or {}, CFG.get("arbetsmodell") or {}
    dok, per_plats = kodkopplingar.poster(sys.modules[__name__], pl, kodkopplingar.projekt_id(sys.modules[__name__], skapa=True),
                                          str(ifc.get("plan") or inst.get("vaning") or ""), ifc_arbetsmodell.bsab_koder())
    return {id(o): per_plats[i]["bip_egenskaper"] for i, o in enumerate(pl.get("objekt", [])) if i in per_plats}


def exportera_dxf(pl, bak, mal=None):
    """Skriver DXF och returnerar sökvägen.  Prov och skript anger ALLTID mal=
    (se svarta boken 2026-11-20).

    Befintliga objekt (o['bef']) skrivs på lagret E-BEFINTLIGT i grått och med linjetypen BEFSTRECK (kort streck); export_utan_befintligt
    utelämnar dem. Val i pl['meta']: export_bara_e (inga A-lager: bakgrund och lackbox utelämnas, för inklistring i annat underlag),
    export_passmarken (lagret E-PASS: tre hörnmärken med koordinater), export_ram (projekt | underlag | auto)."""
    mal = mal or DXF_FIL
    meta = pl.get("meta") or {}
    s = float(pl.get("ritningsskala", CFG["ritningsskala"]))
    syms = {x["id"]: x for x in symboler()}
    ram, T = export_ram(pl)
    id_pa = bool(meta.get("id_pa_ritning"))
    samm_delade, samm_delar = linje_sammantagning(pl, s)
    etik_d, hanv, littera_d, km_d = bladens_texter(pl, bak)      # texterna och hänvisningarna räknade per blad, med littera: samma platser som PDF:en
    d = Dxf(s, T)
    block = dxf_block.Block() if meta.get("export_block", True) else None      # symbolerna som block med attribut
    attribut = dxf_attribut(pl) if block else {}
    egen = egen_dragning_ritning(pl, s)
    if not bara_el(pl):
        for fig in bak["figurer"]:
            lager = "A-LACKBOX" if fig["k"] == "lack" else "A-BAKGRUND"
            d.poly(lager, fig["p"], fig["c"])
        for tx in bak.get("texter", []):
            d.text("A-BAKGRUND", (tx["x"], tx["y"]), tx["h"] * 0.72, tx["t"], tx.get("r", 0))     # 0,72 = versalhöjd/em
    if meta.get("export_passmarken"):
        for namn, p in passpunkter(bak):
            u = t_pa(T, p[0], p[1])
            d.cirkel("E-PASS", p, 2.5 * s)
            d.linje("E-PASS", (p[0] - 4 * s, p[1]), (p[0] + 4 * s, p[1]))
            d.linje("E-PASS", (p[0], p[1] - 4 * s), (p[0], p[1] + 4 * s))
            d.text("E-PASS", (p[0] + 3 * s, p[1] + 3 * s), 2.0 * s, f"{namn} X={u[0]:.0f} Y={u[1]:.0f}")
    golv = golvytor(pl)
    for g in golv:      # skuggad golvyta ur meta.rum: ram, skraff och text på lagret E-GOLV
        gx0, gy0, gx1, gy1 = g["kontur"]
        d.poly("E-GOLV", [(gx0, gy0), (gx1, gy0), (gx1, gy1), (gx0, gy1)], True)
        for a, b in golv_skraf(g["kontur"], GOLV_SKRAF_PAPPER_MM * s):
            d.linje("E-GOLV", a, b)
        tx, ty, trot = golv_text_pos(g, 2.0 * s)
        d.textm("E-GOLV", (tx, ty), 2.0 * s, golv_etikett(g), trot)
    genomf = genomforingar(pl)
    for g in genomf:      # genomföringsyta ur meta.genomforingar: ram, korsskraff och text på lagret E-GENOMF (obekräftad: eget lager)
        lg = "E-GENOMF-OBEKR" if g.get("obekraftad") else "E-GENOMF"
        d.poly(lg, genomf_hornen(g), True)
        for a, b in genomf_skraf_g(g, GENOMF_SKRAF_PAPPER_MM * s):
            d.linje(lg, a, b)
        for tx, ty, rad in genomf_text(g, 2.0 * s):
            if rad.strip():
                d.textm(lg, (tx, ty), 2.0 * s, rad, g.get("text_vinkel") or 0)
    fa_stv = stallverk_fotavtryck(pl)
    numrerad = copy.deepcopy(pl)
    tilldela_id(numrerad)
    dxf_id = {id(o): n.get("id") for o, n in zip(pl["objekt"], numrerad["objekt"])}
    d.projekt = kodkopplingar.projekt_id(sys.modules[__name__], skapa=True)
    kab_stracka, kab_obj = dxf_kabeldata(pl)

    def kabeldata(dl):
        return dxf_xdata([kab_stracka.get(k, {"grupp": k[0]}) for k in dl.get("kablar") or []])
    for o in pl["objekt"]:
        d.objekt = None if o.get("typ") in ("moln", "text") else dxf_id.get(id(o))      # anteckningar är inga objekt i metadata
        linje = o.get("typ") in KABELLINJER or o.get("typ") == "markror"
        d.data = dxf_xdata(kab_obj[d.objekt] if isinstance(kab_obj[d.objekt], list) else [kab_obj[d.objekt]]) if linje and d.objekt in kab_obj else None
        bef = bool(o.get("bef"))
        if (bef and meta.get("export_utan_befintligt")) or o.get("dold"):      # dold: räknas men ritas inte (se blad_urval)
            continue
        K = (lambda l: BEF_LAGER) if bef else (lambda l: l)       # befintligt: eget lager, grått, streckat
        LT = "BEFSTRECK" if bef else None
        if o["typ"] == "kabelstege":
            if o.get("bredd"):
                kanter, linjer = stege_geom(o["pts"], o["bredd"], PINN_PAPPER_MM * s)
                for a, b in kanter:
                    d.poly(K("E-KANAL"), [a, b], False, lt=LT)
                for a, b in linjer:
                    d.linje(K("E-KANAL"), a, b, lt=LT)
            else:
                d.poly(K("E-KANAL"), o["pts"], False, lt=LT)
            e = stege_etikett_i_plan(pl, o, s)      # standardstegen och stegen med boll har ingen text vid sig
            if e:
                d.textm(K("E-KANAL"), (e[0], e[1]), 2.0 * s, e[2])      # etiketten ligger på stegens lager och släcks med den
            continue
        if o["typ"] == "armranna":
            d.poly(K("E-ARMRANNA"), o["pts"], False, lt=LT, bredd=armranna_bredd(o))      # verklig bredd i mm, ingen text
            continue
        if o["typ"] == "markror":
            if id(o) not in samm_delade:          # delad sträcka ritas efter slingan, som sammantagningslinje
                d.poly(K("E-MARK"), o["pts"], False, lt=LT or "DASHED")
            for e in markror_etiketter(o, s):
                d.textm(K("E-MARK"), (e[0], e[1]), 2.0 * s, e[2], rot=e[3])      # texten följer linjen
            sh = hanv.get(id(o))
            if sh:
                if not o.get("utan_streck"):
                    d.linje(K("E-MARK"), sh["streck"][0], sh["streck"][1], lt=LT)
                _dxf_ledtext(d, K("E-MARK"), sh, 2.0 * s, LT)
            continue
        if o["typ"] in KABELLINJER:
            kl = kabellinje_lager(o)
            if id(o) not in samm_delade:
                for bit in klipp_lucka(o["pts"], km_d.get(id(o), [])):
                    d.poly(K(kl), bit, False, lt=LT or ("DASHED" if linje_streckad(o) else None))
            sh = hanv.get(id(o))
            if sh:
                if not o.get("utan_streck"):
                    d.linje(K(kl), sh["streck"][0], sh["streck"][1], lt=LT)
                _dxf_ledtext(d, K(kl), sh, 2.0 * s, LT)
            continue
        if o["typ"] == "text":
            d.textm(K("E-TEXT"), (o["x"], o["y"]), 2.0 * s, o.get("text", ""))
            continue
        sym = syms.get(o["typ"])
        if not sym:
            continue
        lager = K(sym["lager"])
        fa_o = objekt_fotavtryck(o, sym, fa_stv)
        fot = fotavtryck_prim(o, s, fa_o)
        if not fot and not bef and CFG.get("ritningsblock") and o["typ"] in ENLINJE_TYPER:      # beteckningen mitt i centralsymbolen, som i PDF:en
            bet = central_text_prim(sym, o, s, central_beteckning(o))
            fot = symbol_prim(sym, o["x"], o["y"], o.get("rot", 0), s) + ([bet] if bet else [])
        with block.symbol(d, o["typ"], lager, (o["x"], o["y"]), float(o.get("rot") or 0), attribut.get(id(o), {})) if block else contextlib.nullcontext():
            for pr in fot or symbol_prim(prick_pa_tjockis(objektsymbol(sym, o, s), o, egen["delar"]), o["x"], o["y"], o.get("rot", 0), planskala(sym, s)):
                if pr[0] == "l":
                    d.linje(lager, (pr[1], pr[2]), (pr[3], pr[4]), lt=LT)
                elif pr[0] == "c":
                    d.cirkel(lager, (pr[1], pr[2]), pr[3], lt=LT)
                    if pr[4]:
                        d.cirkel(lager, (pr[1], pr[2]), pr[3] * 0.5, lt=LT)
                elif pr[0] == "p":
                    d.poly(lager, pr[1], True, lt=LT)
                    if pr[2]:                                  # fylld: SOLID-fan från mitten av den platta sidan
                        m = ((pr[1][0][0] + pr[1][-1][0]) / 2, (pr[1][0][1] + pr[1][-1][1]) / 2)
                        for i in range(len(pr[1]) - 1):
                            d.solid(lager, m, pr[1][i], pr[1][i + 1])
                elif pr[0] == "t":
                    d.textm(lager, (pr[1], pr[2]), pr[3], pr[4], rot=pr[5] if len(pr) > 5 else 0)
        e_d = etik_d.get(id(o)) if not bef else None
        for n_ in ("over", "litt", "id", "bokstav"):
            if e_d and n_ in e_d:
                d.textm("E-TEXT", (e_d[n_][0], e_d[n_][1]), e_d[n_][3] * s, e_d[n_][2])
        sym_txt = symboltext(o, littera_d.get(littera_nyckel(o))) if sym.get("grupptext") else ""      # littera och egen text, aldrig gruppen
        if sym_txt and not bef and e_d is None:      # reservplatsen, som i PDF:en
            sym_r = objektsymbol(sym, o, s)
            tl_d = sym_r.get("textlage") or (2.4, -2.8)
            h_d = LITTERA_PAPPER_MM if littera_d.get(o["typ"]) else SYMBOLTEXT_PAPPER_MM
            d.textm("E-TEXT", (o["x"] + tl_d[0] * planskala(sym_r, s), o["y"] + tl_d[1] * planskala(sym_r, s)), h_d * s, sym_txt)
        if id_pa and o.get("id") and not bef and e_d is None and not id_i_symbolen(sym, o, s):
            d.textm("E-TEXT", fotavtryck_etikettpunkt(o, s, fa_o) if fa_o else (o["x"] + 2.4 * s, o["y"] - 4.6 * s), 1.1 * s, o["id"])
    d.objekt = d.data = None
    if id_pa:      # id på linjeobjekten, som på symbolerna
        for o in pl["objekt"]:
            e = ((etik_d.get(id(o)) or {}).get("linje") or linje_id_etikett(o, s)) if o.get("typ") in LINJE_ID_TYPER and not o.get("bef") else None
            for x_, y_, t_, h_, v_ in (linje_text_delar(e, s) if e else []):
                d.textm("E-TEXT", (x_, y_), h_ * s, t_, v_)
    for b in skarmbollar(pl):      # bollarna på objektets lager, med bladets siffra som i PDF:ens förklaring (den finns bara där)
        for lin in [*boll_linjer(b, s), boll_snedstreck(b, s)]:
            if lin:
                d.linje(b["lager"], lin[0], lin[1])
        d.cirkel(b["lager"], b["ring"], BOLL_DIAMETER_PAPPER_MM / 2.0 * s)
        h = BOLL_SIFFRA_PAPPER_MM * 0.72 * s      # versalhöjd, som bakgrundens texter
        d.text(b["lager"], (b["ring"][0] - 0.3 * h * len(str(b["nr"])), b["ring"][1] - h / 2.0), h, str(b["nr"]))
    for dl in samm_delar:      # sammantagningslinjen, som i PDF:en: tjockisens bredd där flera går
        streckad = dl["typ"] == "markror" or (dl["antal"] == 1 and linje_streckad(dl["obj"]))
        km_dl = km_d.get(id(dl["obj"]) if dl["antal"] == 1 and dl["obj"] is not None else None, []) if dl["typ"] != "markror" else []
        agare = [dxf_id.get(id(o)) for o in dl.get("agare") or []]
        dess = [f for i in agare if i in kab_obj for f in (kab_obj[i] if isinstance(kab_obj[i], list) else [kab_obj[i]])]
        if len(agare) == 1:
            kablar = dxf_xdata(dess)
        else:       # flera linjer i samma sträckning: varje kabels id och grupp
            kablar = [f"{k}={f[k]}" for f in dess for k in ("kabel_id", "grupp") if f.get(k)]
        d.data = ([f"antal={len(agare)}"] if len(agare) > 1 else []) + [f"id={i}" for i in agare if i] + kablar
        for bit in klipp_lucka(dl["pts"], km_dl):
            d.poly("E-MARK" if dl["typ"] == "markror" else KABELLINJER.get(dl["typ"], "E-KRAFT"), bit, False, lt="DASHED" if streckad else None,
                   bredd=tjockis_bredd_mm(dl["antal"]) * s if dl["antal"] > 1 else None)
    if not pl.get("meta", {}).get("ledningar_i_export"):
        for dl in egen["delar"]:
            d.data = kabeldata(dl)
            d.poly("E-LEDNING", dl["pts"], False, bredd=tjockis_bredd_mm(dl["antal"]) * s if dl["antal"] > 1 else None)
    d.data = None
    for m in [m for lista in km_d.values() for m in lista]:      # kabelmärket: siffran i ledningens glapp
        x_, y_, v_ = kabelmarke_text(m, s)
        if m["nr"]:
            d.textm("E-TELE", (x_, y_), KABELMARKE_PAPPER_MM * s, m["nr"], rot=v_)
    for m in egen["marken"]:
        h = LEDARSTRECK_PAPPER_MM / 2.0 * s
        d.linje("E-LEDNING", (m["x"] - h, m["y"] - h), (m["x"] + h, m["y"] + h))
        th = LEDARTAL_PAPPER_MM * s
        d.text("E-LEDNING", (m["tx"] - 0.3 * th * len(str(m["n"])), m["ty"] - th / 2.0), th, str(m["n"]))
    if pl.get("meta", {}).get("ledningar_i_export"):
        for dl in ledningsdelar(pl):
            d.data = kabeldata(dl)
            d.poly("E-LEDNING", dl["pts"], False, bredd=tjockis_bredd_mm(dl["antal"]) * s if dl["antal"] > 1 else None)
            d.data = None
            e = tjockis_etikett(dl, s)
            if e:
                d.textm("E-LEDNING", (e[0], e[1]), 1.6 * s, e[2])
    mal.parent.mkdir(parents=True, exist_ok=True)
    lager = {**LAGER, **({"E-GOLV": GOLV_FARG} if golv else {}), **({"E-GENOMF": GENOMF_FARG} if genomf else {}),
             **({"E-GENOMF-OBEKR": GENOMF_OBEKR_FARG} if any(g.get("obekraftad") for g in genomf) else {})}
    if meta.get("export_sb11", CFG.get("lagerstandard") == "sb11"):
        import sb11
        antal = len(block.rader) if block else 0
        rader, lager = sb11.oversatt((block.rader if block else []) + d.rader, lager)
        d.rader = rader[antal:]
        if block:
            block.rader = rader[:antal]
    mal.write_bytes(d.tillbaka(lager, block.rader if block else []))
    return mal


# ----------------------------------------------------------------- PDF (PyMuPDF)
def raknare(pl):
    syms = {x["id"]: x for x in symboler()}
    per_grupp, totalt = {}, {}
    for o in pl["objekt"]:
        if o.get("bef"):
            continue
        if o["typ"] in ("text", "moln", "armranna") + tuple(KABELLINJER):     # armaturrännan har egen rad i förklaringen och materialförteckningen; kraftkabeln
            continue                                          # är en linje med hänvisning, ingen apparat
        if o["typ"] == "markror":
            totalt["Markrör"] = totalt.get("Markrör", 0) + 1
            continue
        namn = "Kabelstege" if o["typ"] == "kabelstege" else syms.get(o["typ"], {}).get("namn", o["typ"])
        ut_namn = montage_namn(syms[o["typ"]]) if objekt_utanpa(o, pl) and syms.get(o["typ"], {}).get("fylld_infalld") and apparatmontage() != MONTAGE_UTANPA else namn
        totalt[ut_namn] = totalt.get(ut_namn, 0) + 1      # eget utanpåliggande montage: egen rad i förklaringen; grupptabellen räknar grundnamnet
        g = o.get("grupp") or ""
        per_grupp.setdefault(g, {})
        per_grupp[g][namn] = per_grupp[g].get(namn, 0) + 1
    return per_grupp, totalt


UTTAG_RYGG_PAPPER = 1.5     # ryggstreckets avstånd från uttagets mitt, mm på papperet (symboler.json)
ANSL_NIVA_PAPPER = 4.0
ANSL_SKILJ_PAPPER = 0.75    # uttag med två ledningar: ingående och utgående går rakt in i ryggen så här långt åt vardera sidan om mitten
ANSL_STUBBE_PAPPER = 1.5
ANSL_VINKEL_PAPPER = 2.0
ANSL_VINKEL_MIN_PAPPER = 0.6  # kortare än så syns den inte; då lämnas hörnet rätvinkligt
GLAPP_PAPPER = 2.0          # glapp i den lodräta ledningen där två ledningar korsar varandra (streckens luckor är 1,06 mm: 1 mm syntes inte)
GLAPP_FRITT_PAPPER = 0.8    # fritt på var sida om en tjockis där en enkel ledning korsar den, mm på papperet
GLAPP_NARA_ANDE_PAPPER = 5.0  # korsning så nära en lodrät lednings ände får glappet i den vågräta
_RIKT_VAGG = ((0, -1), (1, 0), (0, 1), (-1, 0))     # från uttagets mitt mot väggen vid rot 0, 90, 180, 270
_RIKT_LANGS = ((1, 0), (0, 1), (-1, 0), (0, -1))    # längs väggen vid rot 0, 90, 180, 270
_SYMKARTA = {}


def _rits(pl):
    """Ritningsskalan: verkliga mm per mm på papperet."""
    return float(pl.get("ritningsskala", CFG.get("ritningsskala", 100)))


def _symbolkarta():
    """{id: symbol}, inläst på nytt när symboler.json eller projektets apparatmontage ändrats."""
    fil = HERE / "symboler.json"
    m = (fil.stat().st_mtime, egna_symboler.stampel(), apparatmontage())
    if _SYMKARTA.get("m") != m:
        _SYMKARTA["m"] = m
        _SYMKARTA["k"] = {x["id"]: x for x in symboler()}
    return _SYMKARTA["k"]


def _ryggfast(o, karta, s):
    """Uttag med rygg (flaggan mot_vagg): (B, T, w, t) = ryggstreckets mitt, ledningens punkt bakom ryggen,
    riktning mot väggen och riktning längs väggen. None för det som ansluts i mitten."""
    if not (karta.get(o["typ"]) or {}).get("mot_vagg") or o.get("pts"):
        return None
    r = round(float(o.get("rot") or 0) / 90.0) % 4
    w, t = _RIKT_VAGG[r], _RIKT_LANGS[r]
    b = [o["x"] + w[0] * UTTAG_RYGG_PAPPER * s, o["y"] + w[1] * UTTAG_RYGG_PAPPER * s]
    niva = _niva_bakom(b, w, s, _bakgrundens_vagglinjer())
    return b, [b[0] + w[0] * niva, b[1] + w[1] * niva], w, t


def _enkel(pts):
    """Punktlistan utan upprepade punkter och utan mittpunkter som ligger på en rät linje."""
    ut = []
    for p in pts:
        p = [p[0], p[1]]
        if ut and abs(ut[-1][0] - p[0]) < 1e-6 and abs(ut[-1][1] - p[1]) < 1e-6:
            continue
        while len(ut) >= 2:
            a, b = ut[-2], ut[-1]
            kors = (b[0] - a[0]) * (p[1] - b[1]) - (b[1] - a[1]) * (p[0] - b[0])
            fram = (b[0] - a[0]) * (p[0] - b[0]) + (b[1] - a[1]) * (p[1] - b[1])
            if abs(kors) < 1e-3 and fram > 0:
                ut.pop()
            else:
                break
        ut.append(p)
    return ut


def _dra(a, b, ta, tb):
    """Vinkelrät ledning från a till b. ta och tb är axelräta riktningar som ledningen ska lämna a respektive komma in
    i b längs, eller None. Utan krav: först i x, sedan i y (som tidigare). Parallella krav på olika linjer ger ett Z."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    if ta and tb:
        if ta[0] * tb[0] + ta[1] * tb[1] == 0:
            k = dx * ta[0] + dy * ta[1]
            return _enkel([a, [a[0] + ta[0] * k, a[1] + ta[1] * k], b])
        sida = (-ta[1], ta[0])
        av = dx * sida[0] + dy * sida[1]
        if abs(av) < 1e-6:
            return _enkel([a, b])
        k = (dx * ta[0] + dy * ta[1]) / 2.0
        m = [a[0] + ta[0] * k, a[1] + ta[1] * k]
        return _enkel([a, m, [m[0] + sida[0] * av, m[1] + sida[1] * av], b])
    if ta:
        k = dx * ta[0] + dy * ta[1]
        return _enkel([a, [a[0] + ta[0] * k, a[1] + ta[1] * k], b])
    if tb:
        k = -dx * tb[0] - dy * tb[1]
        return _enkel([a, [b[0] + tb[0] * k, b[1] + tb[1] * k], b])
    return _enkel([a, [b[0], a[1]], b])


RUNT_VANSTER_PAPPER = 5.0   # ledningen som kommer rakt framifrån går inte genom uttaget eller dess text (till vänster om symbolen)
RUNT_HOGER_PAPPER = 2.5     # och flyttas då hit, åt höger om symbolen (rot 0: texten sitter till vänster)


def _runt(ben, r, s):
    """Kommer ledningen vinkelrätt mot väggen framifrån och rakt mitt för uttaget går den genom symbolen. Då flyttas
    den åt sidan, till RUNT_HOGER_PAPPER längs väggen, så att den kommer in längs väggen som i övriga fall."""
    b, tp, w, t = r
    if len(ben) < 2:
        return ben
    q = ben[-2]
    dx, dy = tp[0] - q[0], tp[1] - q[1]
    if abs(dx * t[0] + dy * t[1]) > 1e-6 or dx * w[0] + dy * w[1] <= 1e-6:
        return ben
    u = (q[0] - tp[0]) * t[0] + (q[1] - tp[1]) * t[1]
    if not -RUNT_VANSTER_PAPPER * s < u < RUNT_HOGER_PAPPER * s:
        return ben
    off = RUNT_HOGER_PAPPER * s
    return _enkel(ben[:-1] + [[q[0] + t[0] * (off - u), q[1] + t[1] * (off - u)], [tp[0] + t[0] * off, tp[1] + t[1] * off], tp])


_STEGE_FEL = {"grupper": []}    # grupper vars matare inte kunde dras längs kabelstegarna vid senaste beräkningen; nämns i varningar()
INLEDNING_MARGINAL_MM = 150     # luft mellan centralens kant och matarens inledning när den går runt skåpet mot en stege bakom det


def _central_fri(c, n, s):
    """Hur långt åt sidan (mm) en matare från centralens anslutning ska gå för att komma runt skåpet: skåpets halva utsträckning längs
    kanten ledningen lämnar (tangenten till n) plus INLEDNING_MARGINAL_MM. 0 om centralen saknar hindersavtryck."""
    fa = _fotavtryck().get("central")
    if not fa or not c or not n:
        return 0.0
    udda = round(float(c.get("rot") or 0) / 90.0) % 2
    wx, wy = ((fa[1], fa[0]) if udda else (fa[0], fa[1]))
    return (abs(n[1]) * wx + abs(n[0]) * wy) * s + INLEDNING_MARGINAL_MM


def _centralstart(c, karta, s):
    """Matningen sitter åt symbolens -y (_RIKT_VAGG), alltså är motsatta
    långsidan symbolens +y-kant. Returnerar (punkt, riktning ut från centralen). Utan rektangel i symbolen: centralens mitt, ingen riktning."""
    rek = [g for g in (karta.get("central") or {}).get("geom", []) if g[0] == "r"]
    if not rek or c.get("typ") == "ucentral":
        return (c["x"], c["y"]), None
    kant = max(rek[0][2], rek[0][2] + rek[0][4])               # rektangelns +y-kant i symbolens eget led, papperets mm
    w = _RIKT_VAGG[round(float(c.get("rot") or 0) / 90.0) % 4]
    n = (-w[0], -w[1])
    return (c["x"] + n[0] * kant * s, c["y"] + n[1] * kant * s), n


def _egen_kedja(pl, strackor, c):
    """Gruppens egna sträckor ordnade ut från centralen c, matningen först. En sträcka vars ände saknas eller som inte hänger ihop med
    centralen faller bort (dragning_varningar säger det). None när ingen sträcka återstår."""
    obj = {o.get("id"): o for o in pl.get("objekt", []) if o.get("id")}
    kvar = [d for d in strackor or [] if isinstance(d, dict) and d.get("fran") in obj and d.get("till") in obj]
    nadda, ordnade = {c.get("id")}, []
    while kvar:
        d = next((d for d in kvar if d["fran"] in nadda), None)
        if d is None:
            break
        kvar.remove(d)
        ordnade.append(d)
        nadda.add(d["till"])
    if not ordnade:
        return None
    return {"egen": True, "stracka": ordnade, "noder": [obj[d["till"]] for d in ordnade], "fran": [obj[d["fran"]] for d in ordnade],
            "genom": [[obj[i] for i in d.get("genom") or [] if i in obj] for d in ordnade],
            "kabel": [str(d.get("kabel") or "").strip() for d in ordnade]}   # sträckans egen kabel när den skiljer sig från gruppens


LEDARE_STANDARD = 3
LEDARE_CENTRALMATNING = 5


def _fram_till_central(k):
    """Numren på de sträckor i en egen kedja som leder fram till en central, direkt eller vidare genom andra sträckor."""
    nr, fram = set(), set()
    for i in range(len(k["noder"]) - 1, -1, -1):      # sträckorna är ordnade ut från centralen: bakifrån kommer grenarna först
        b = k["noder"][i]
        if b.get("typ") in FORDELNINGSTYPER or id(b) in fram:
            nr.add(i)
            fram.add(id(k["fran"][i]))
    return nr


def _ledarmarke(p, q, n, s, text_pos=None):
    """Märket mitt på biten p–q: snedstrecket i x, y och talet i tx, ty."""
    mx, my = (p[0] + q[0]) / 2.0, (p[1] + q[1]) / 2.0
    lodrat = abs(q[1] - p[1]) > abs(q[0] - p[0])
    tx, ty = text_pos or ((mx + 1.6 * s, my) if lodrat else (mx, my + 1.6 * s))
    return {"x": mx, "y": my, "tx": tx, "ty": ty, "n": n, **({"fast": True} if text_pos else {})}


def _ledare_i_grupp(info, apparater):
    """Antal ledare i gruppens kabel: ur kabeltexten (5G2,5 eller 5 × 2,5 mm²), annars 5 för en trefasgrupp (angiven fas eller en
    trefassymbol), annars standardkabelns."""
    text = str((info or {}).get("kabel") or "")
    m = re.search(r"(\d+)\s*G\s*\d", text) or re.search(r"(\d+)\s*[x×]\s*\d", text)
    if m:
        return int(m.group(1))
    if _grupp_fas(info) == "3" or any(o.get("typ") in TREFAS_TYPER for o in apparater):
        return 5
    return LEDARE_STANDARD


def _ledare_per_grupp(pl, ut, s):
    """Märker ledningarna i grupper utan egen dragning (de med egen har sina tal per sträcka). Märket sitter på sista biten före
    apparaten, där kabeln ligger för sig: närmare centralen går flera kablar i samma stråk. Görs utanför cachen, så att en ändrad
    grupptabell slår igenom."""
    for g, r in ut.items():
        if "ledare" in r:
            continue
        apparater = [o for o in pl.get("objekt", []) if o.get("grupp") == g and not o.get("bef")]
        n = _ledare_i_grupp((pl.get("grupper") or {}).get(g), apparater)
        r["ledare"] = []
        underforstatt = n == LEDARE_CENTRALMATNING and any(o.get("typ") in FORDELNINGSTYPER for o in apparater)
        for ben in r["seg"] if n != LEDARE_STANDARD and not underforstatt else []:
            bitar = list(zip(ben, ben[1:]))
            if bitar:
                bit = next((pq for pq in reversed(bitar) if math.dist(*pq) >= 3.0 * s), max(bitar, key=lambda pq: math.dist(*pq)))
                r["ledare"].append(_ledarmarke(*bit, n, s))
    marken_bort_fran_ledningar(ut, s)
    marken_runt_bokstaver(pl, s, [m for r in ut.values() for m in r.get("ledare") or []])
    return ut


def _halvbredd(sym, s):
    """Halva symbolens bredd längs väggen i plan, mm, utan dess text, plus 1 mm på papperet: så nära får en ledning gå förbi."""
    xs = []
    for p in (sym or {}).get("geom") or []:
        if p[0] == "l":
            xs += [p[1], p[3]]
        elif p[0] in ("c", "cf", "h"):
            xs += [p[1] - p[3], p[1] + p[3]]
        elif p[0] == "r":
            xs += [p[1], p[1] + p[3]]
    return (max((abs(x) for x in xs), default=1.5) + 1.0) * planskala(sym, s)


def _utan_sporrar(pts):
    """Punktlistan utan stickspår (ledningen går ut och sedan tillbaka samma väg) och utan onödiga punkter."""
    pts = _enkel(pts)
    i = 1
    while i < len(pts) - 1:
        a, b, c = pts[i - 1], pts[i], pts[i + 1]
        u, v = (b[0] - a[0], b[1] - a[1]), (c[0] - b[0], c[1] - b[1])
        if abs(u[0] * v[1] - u[1] * v[0]) < max(math.hypot(*u), math.hypot(*v)) and u[0] * v[0] + u[1] * v[1] < 0:      # inom 1 mm i plan: tillbaka samma väg
            pts.pop(i)
            pts = _enkel(pts)
            i = max(1, i - 1)
        else:
            i += 1
    return pts


def _fasa_spetsar(pts):
    """En spetsig vändning efter en sned bit (ur dosan snett åt ena hållet och sedan tillbaka) ersätts av en 45°-bit in på
    linjen som ledningen ändå ska följa."""
    pts = [list(p) for p in pts]
    i = 1
    while i < len(pts) - 2:
        a, b, c, e_ = pts[i - 1], pts[i], pts[i + 1], pts[i + 2]
        u, v, w = (b[0] - a[0], b[1] - a[1]), (c[0] - b[0], c[1] - b[1]), (e_[0] - c[0], e_[1] - c[1])
        lu, lv, lw = math.hypot(*u), math.hypot(*v), math.hypot(*w)
        if lu and lv and lw and u[0] * v[0] + u[1] * v[1] < -0.2 * lu * lv and abs(abs(u[0]) - abs(u[1])) < 1.0 and min(abs(w[0]), abs(w[1])) < 1e-6:
            f = (w[0] / lw, w[1] / lw)
            n = (-f[1], f[0])
            sid = (c[0] - a[0]) * n[0] + (c[1] - a[1]) * n[1]
            p = [a[0] + n[0] * sid + f[0] * abs(sid), a[1] + n[1] * sid + f[1] * abs(sid)]
            if (e_[0] - p[0]) * f[0] + (e_[1] - p[1]) * f[1] > 0:
                pts[i:i + 2] = [p]
                continue
        i += 1
    return _enkel(pts)


def _bakifran(pts, rygg, w, t, d, halv, stubbe, sned=None):
    """Gäller vad sträckorna än säger (rak, via) och hur objekten än flyttas. Tillåtet in
    i ryggen: från väggsidan, rakt eller högst 45° snett, och aldrig genom symbolen. Det som redan uppfyller det lämnas orört."""
    pts = _utan_sporrar([list(p) for p in pts])      # en knäck skriven på ryggstrecket ger annars en död stump och en ledning in från sidan
    if len(pts) < 2:
        return pts

    def lage(p):
        """(djup bakom ryggstrecket, läge i sidled)."""
        return ((p[0] - rygg[0]) * w[0] + (p[1] - rygg[1]) * w[1], (p[0] - rygg[0]) * t[0] + (p[1] - rygg[1]) * t[1])

    def punkt(djup, sida):
        return [rygg[0] + w[0] * djup + t[0] * sida, rygg[1] + w[1] * djup + t[1] * sida]

    def genom(p, q):
        """Sant när biten p-q går genom symbolens kropp framför ryggstrecket."""
        for k in range(1, 40):
            h, a = lage((p[0] + (q[0] - p[0]) * k / 40.0, p[1] + (q[1] - p[1]) * k / 40.0))
            if -0.75 * d / 2.0 < h < -1.0 and abs(a) < 0.55 * halv:
                return True
        return False

    def godkand(p):
        h, a = lage(p)
        return h >= stubbe - 0.5 and abs(a) <= h + 0.5
    if len(pts) > 2:                                            # punkten rakt bakom ligger längre ut än knäcken före: ledningen
        (h2, a2), (h3, _a3) = lage(pts[-2]), lage(pts[-3])      # skulle gå förbi uttaget och vända tillbaka i en spets
        if abs(a2) <= 0.5 and stubbe - 0.5 <= h3 < h2 - 0.5:
            pts = _utan_sporrar(pts[:-2] + [punkt(h3, 0.0), pts[-1]])
            if len(pts) < 3:
                return pts
        elif (abs(a2) <= 0.5 and h3 > h2 + 0.5 and abs(_a3) <= d / 4.0 and len(pts) > 3       # knäcken längre ut och strax vid sidan:
                and abs(lage(pts[-4])[0] - h3) < 0.5 and abs(lage(pts[-4])[1]) > d / 4.0):      # gå rakt in därifrån, inte tillbaka snett
            pts = _utan_sporrar(pts[:-3] + [punkt(h3, 0.0), pts[-1]])
    if godkand(pts[-2]) and not any(genom(p, q) for p, q in zip(pts[-4:], pts[-4:][1:])):
        h, a = lage(pts[-2])
        if 0.5 < abs(a) <= (sned or d / 4.0) and len(pts) > 2 and abs(lage(pts[-3])[0] - h) < 0.5:     # knäcken strax vid sidan av anslutningen:
            pts[-2] = punkt(h, 0.0)                                                             # rakt in, inte en sned stump
            return _utan_sporrar(pts)
        return pts
    huvud = pts[:-1]
    while len(huvud) > 1:                    # punkter skrivna intill symbolen (på ryggstrecket, framför den) styr inte anslutningen
        h, a = lage(huvud[-1])
        if (abs(a) <= halv and h < 0.75 * d) or genom(huvud[-2], huvud[-1]):
            huvud.pop()
        else:
            break
    q = huvud[-1]
    h, a = lage(q)
    sida = 1.0 if a >= 0 else -1.0
    if h >= stubbe:                                                  # redan bakom: i sidled på samma djup och sedan rakt in
        vag = [punkt(h, 0.0)]
    elif 0.0 < h < stubbe and abs(a) <= h + 0.5:                     # bakom ryggen men grundare än stubben (en rad skriven 59 mm bakom): raden läggs
        j = len(huvud) - 1
        while j > 1 and abs(lage(huvud[j - 1])[0] - h) < 0.5:        # raden = knäckarna på samma djup; startpunkten (index 0) är objektets och rörs inte
            j -= 1
        for i in range(j, len(huvud)):
            huvud[i] = punkt(stubbe, lage(huvud[i])[1])
        vag = [punkt(stubbe, 0.0)]
    elif abs(a) >= halv - 1e-6 and h > -halv:                        # i höjd med ryggen: rakt bak och sedan längs bakom
        djup = stubbe if h > 1.0 else d                              # redan strax bakom: håll sig nära sitt eget stråk, inte 4 mm ut
        vag = [punkt(djup, a), punkt(djup, 0.0)]
    else:                                                            # framifrån: förbi symbolen på sidan
        vag = [[q[0] + t[0] * (sida * halv - a), q[1] + t[1] * (sida * halv - a)], punkt(d, sida * halv), punkt(d, 0.0)]
    return _utan_sporrar(huvud + vag + [pts[-1]])


LEDARTEXT_RAM_PAPPER_MM = 2.0


def _ledartext_vid_ram(a, genom, m, s, andra=()):
    """Var talet står för märket m (på biten mellan dosan a och första apparaten i en brytarram): på den sida av ledningen där ramens
    bokstäver INTE står (brytarbokstav_mitt) och där färre av dosans andra ledningar lämnar den, så att talet inte hamnar bland flaggor,
    bokstäver och snedben. andra = riktningarna (dx, dy) för dosans övriga ledningar."""
    f = genom[0]
    dx, dy = f["x"] - a["x"], f["y"] - a["y"]
    L = math.hypot(dx, dy) or 1.0
    nx, ny = -dy / L, dx / L
    sym = _symbolkarta().get(f.get("typ"))
    pris = {1.0: 0.0, -1.0: 0.0}
    if sym:
        bx, by = brytarbokstav_mitt(f, sym, s, genom)
        pris[1.0 if (bx - f["x"]) * nx + (by - f["y"]) * ny > 0 else -1.0] += 10.0      # bokstäverna: aldrig den sidan
    for ux, uy in andra:
        for sida in pris:
            pris[sida] += max(0.0, (ux * nx + uy * ny) * sida)      # en annan ledning som lämnar dosan åt det hållet
    sida = -1.0 if pris[-1.0] <= pris[1.0] else 1.0
    return (m[0] + sida * nx * LEDARTEXT_RAM_PAPPER_MM * s, m[1] + sida * ny * LEDARTEXT_RAM_PAPPER_MM * s)


def _strackans_marke(k, i, led, s, till_central):
    """Ledarmärket för sträckan i med det ritade benet led, eller None när antalet inte märks."""
    d, a = k["stracka"][i], k["fran"][i]
    if not d.get("ledare") or int(d["ledare"]) == LEDARE_STANDARD or (int(d["ledare"]) == LEDARE_CENTRALMATNING and i in till_central):
        return None
    bitar = list(zip(led, led[1:]))
    langst = max(bitar, key=lambda pq: math.dist(*pq))
    if a is k["central"]:      # matningen går i tjockis nära centralen: märket sätts där kabeln ligger för sig, vid apparaten
        langst = next((pq for pq in reversed(bitar) if math.dist(*pq) >= 3.0 * s), langst)
    vid = d.get("marke_vid")      # märket flyttat för hand: snedstrecket sätts på ledningen närmast den punkten
    genom = (k.get("genom") or [])[i] if k.get("egen") and i < len(k.get("genom") or []) else []
    if genom and not vid and a is not k["central"]:      # en ledning genom en brytarram: märket på biten närmast dosan, inte mitt i raden där
        f0 = genom[0]
        vid = [(a["x"] + f0["x"]) / 2.0, (a["y"] + f0["y"]) / 2.0]
        if not d.get("text_pos"):
            andra = []
            for j, dj in enumerate(k["stracka"]):      # dosans övriga ledningar: riktningen mot deras första knäck, annars mot andra änden
                if j == i or (k["fran"][j] is not a and k["noder"][j] is not a):
                    continue
                v0 = (dj.get("via") or [None])[0] if k["fran"][j] is a else ((dj.get("via") or [None])[-1])
                m2 = k["noder"][j] if k["fran"][j] is a else k["fran"][j]
                px, py = (float(v0[0]), float(v0[1])) if v0 else (float(m2["x"]), float(m2["y"]))
                lj = math.hypot(px - a["x"], py - a["y"])
                if lj > 1.0:
                    andra.append(((px - a["x"]) / lj, (py - a["y"]) / lj))
            d = {**d, "text_pos": list(_ledartext_vid_ram(a, genom, vid, s, andra))}
    if vid:
        def fot(pq):
            (ax, ay), (bx, by) = pq
            L2 = (bx - ax) ** 2 + (by - ay) ** 2
            u = max(0.0, min(1.0, ((vid[0] - ax) * (bx - ax) + (vid[1] - ay) * (by - ay)) / L2)) if L2 else 0.0
            return (ax + u * (bx - ax), ay + u * (by - ay))
        bit = min(bitar, key=lambda pq: math.dist(vid, fot(pq)))
        m, lodrat = fot(bit), abs(bit[1][1] - bit[0][1]) > abs(bit[1][0] - bit[0][0])
        marke = _ledarmarke(m, m, int(d["ledare"]), s, d.get("text_pos") or ((m[0] + 1.6 * s, m[1]) if lodrat else (m[0], m[1] + 1.6 * s)))
    else:
        marke = _ledarmarke(*langst, int(d["ledare"]), s, d.get("text_pos"))
    return {**marke, "andar": (d["fran"], d["till"]), **({"ram": True} if genom else {})}      # ram: märket i en brytarram sitter enligt ramens egen regel


def _former_in_i(ben, n, s):
    """Andra sätt för benet (ritat mot noden, som ligger i n) att gå in i noden: svänga av vid änden och gå rakt in, fortsätta till
    nodens nivå och svänga in, eller 45 grader snett. Bortre delen av benet rörs inte."""
    ut = []
    for kapa in (1, 2, 3):
        pre = ben[:len(ben) - kapa]
        if len(pre) < 2:
            break
        p0, p = pre[-2], pre[-1]
        ax = _bitens_axel(p0, p)
        if ax is None:
            continue
        langs = 1 - ax
        horn = list(p)
        horn[ax] = n[ax]
        ut.append(pre + [horn, list(n)])
        horn = list(p)
        horn[langs] = n[langs]
        ut.append(pre[:-1] + [horn, list(n)])
        avst = abs(p[ax] - n[ax])
        sned = list(p)
        sned[langs] = n[langs] + math.copysign(avst, p0[langs] - n[langs])
        ut.append(pre[:-1] + [sned, list(n)])
        for d in (3.0 * s, 5.0 * s, 8.0 * s):                      # egen nivå före noden: rakt eller 45 grader in ovanifrån/underifrån
            if abs(p0[langs] - n[langs]) <= d + s:
                continue
            h1 = list(p)
            h1[langs] = n[langs] + math.copysign(d, p0[langs] - n[langs])
            h2 = list(h1)
            h2[ax] = n[ax]
            ut.append(pre[:-1] + [h1, h2, list(n)])
            if abs(p[ax] - n[ax]) > d + s:
                sned = list(h1)
                sned[ax] = n[ax] + math.copysign(d, p[ax] - n[ax])
                ut.append(pre[:-1] + [h1, sned, list(n)])

    def riktning(a, b):
        L = math.dist(a, b) or 1.0
        return (b[0] - a[0]) / L, (b[1] - a[1]) / L
    bra, forsta = [], riktning(ben[0], ben[1])
    for f in ut:
        f = _enkel(f)
        if len(f) < 2 or sum(x * y for x, y in zip(riktning(f[0], f[1]), forsta)) < 0.99:     # bortre anslutningen oförändrad
            continue
        if any(abs(a[0] - b[0]) > 3 and abs(a[1] - b[1]) > 3 and math.dist(a, b) > DIAGONAL_MAX_PAPPER_MM * s for a, b in zip(f, f[1:])):
            continue
        v = [riktning(a, b) for a, b in zip(f, f[1:])]
        if any(a[0] * b[0] + a[1] * b[1] < -0.2 for a, b in zip(v, v[1:])):                 # ingen spets
            continue
        bra.append(f)
    return bra


def _bens_fel(ben, andar, ovriga, symboler_r, band, s, kortast=3.0):
    """Vad ett ben kostar: (korsningar, ovanpå andra, bitar i vägg, symboler det går igenom, sneda bitar, knäckar och längd)."""
    bitar = list(zip(ben, ben[1:]))
    kors = ovanpa = 0
    for o in ovriga:
        for c, e in zip(o, o[1:]):
            for a, b in bitar:
                if _korspunkt(a, b, c, e, 1.0):
                    kors += 1
                elif _ovanpa(a, b, c, e, 0.8 * s, kortast * s):
                    ovanpa += 1
    i_vagg = sned = 0
    for a, b in bitar:
        ax = _bitens_axel(a, b)
        if ax is None:
            dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
            sned += math.hypot(dx, dy) > 0.4 * s and abs(dx - dy) > 0.05 * max(dx, dy)
        else:
            i_vagg += _langd_i_vagg(band[1 - ax], a[ax], *sorted((a[1 - ax], b[1 - ax])))[0] >= I_VAGG_PAPPER_MM * s
    igenom = 0
    for oid, x, y, r in symboler_r:
        if oid in andar:
            continue
        for a, b in bitar:
            L2 = (b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2
            u = max(0.0, min(1.0, ((x - a[0]) * (b[0] - a[0]) + (y - a[1]) * (b[1] - a[1])) / L2)) if L2 else 0.0
            if math.hypot(a[0] + u * (b[0] - a[0]) - x, a[1] + u * (b[1] - a[1]) - y) < r:
                igenom += 1
                break
    return kors, ovanpa, i_vagg, igenom, 500 * sned + 10 * len(bitar) + 0.001 * sum(math.dist(a, b) for a, b in bitar)


def _raka_ut_noder(ut, kedjor, pl, karta, s):
    """Två ledningar till samma dosa som korsar varandra ritas om in i dosan. En omritning görs bara när den ger färre
    korsningar och inget blir sämre: inget nytt ovanpå, i vägg eller genom en symbol. Ändrar ut."""
    egna = {g: k for g, k in kedjor.items() if k.get("egen") and g in ut}
    if not egna:
        return
    symboler_r = [(o.get("id"), o["x"], o["y"], max(_halvbredd(karta.get(o["typ"]), s) - 0.5 * s, 0.8 * s))
                  for o in pl.get("objekt", []) if "x" in o and not o.get("dold") and not o.get("pts") and o.get("typ") in karta]
    band = _bakgrundens_vaggband()
    till = {g: _fram_till_central(k) for g, k in egna.items()}
    for g, k in egna.items():
        noder = {}
        for i, (a, b) in enumerate(zip(k["fran"], k["noder"])):
            for o, i_slutet in ((a, False), (b, True)):
                if o.get("typ") == "dosa":
                    noder.setdefault(o.get("id"), []).append((i, i_slutet))
        andrade = set()
        seg = ut[g]["seg"]
        for anslutna in noder.values():
            for x, (i, i_in) in enumerate(anslutna):
                for j, j_in in anslutna[x + 1:]:
                    if not _ben_korsar(seg[i], seg[j]):
                        continue
                    if k["stracka"][i].get("fast") or k["stracka"][j].get("fast"):
                        continue          # en sträcka med "fast": true ritas som den är skriven, automatiken skriver inte om den
                    a = [list(p) for p in (seg[i] if i_in else seg[i][::-1])]
                    b = [list(p) for p in (seg[j] if j_in else seg[j][::-1])]
                    if math.dist(a[-1], b[-1]) > 1.0:
                        continue
                    a_former, b_former = [a] + _former_in_i(a, a[-1], s), [b] + _former_in_i(b, a[-1], s)
                    xs, ys = ([p[n] for f in a_former + b_former for p in f] for n in (0, 1))
                    x0, y0, x1, y1 = min(xs) - 2 * s, min(ys) - 2 * s, max(xs) + 2 * s, max(ys) + 2 * s
                    ovriga = [[c, e] for h, r in ut.items() for m, o in enumerate(r["seg"] + r.get("grenar", []))
                              if not (h == g and m in (i, j)) for c, e in zip(o, o[1:])
                              if max(c[0], e[0]) >= x0 and min(c[0], e[0]) <= x1 and max(c[1], e[1]) >= y0 and min(c[1], e[1]) <= y1]
                    nara = [q for q in symboler_r if x0 - q[3] <= q[1] <= x1 + q[3] and y0 - q[3] <= q[2] <= y1 + q[3]]
                    andar_a = (k["stracka"][i]["fran"], k["stracka"][i]["till"])
                    andar_b = (k["stracka"][j]["fran"], k["stracka"][j]["till"])
                    fa = [(f, _bens_fel(f, andar_a, ovriga, nara, band, s)) for f in a_former]
                    fb = [(f, _bens_fel(f, andar_b, ovriga, nara, band, s)) for f in b_former]

                    def summa(pa, va, pb, vb):
                        sinsemellan = _bens_fel(pa, andar_a + andar_b, [pb], [], ([], []), s, 2.0)
                        return (va[0] + vb[0] + sinsemellan[0], va[1] + vb[1] + sinsemellan[1], va[2] + vb[2],
                                va[3] + vb[3], va[4] + vb[4])
                    nu = summa(a, fa[0][1], b, fb[0][1])
                    battre = []
                    for pa, va in fa:
                        for pb, vb in fb:
                            v = summa(pa, va, pb, vb)
                            if v[0] < nu[0] and v[1] <= nu[1] and v[2] <= nu[2] and v[3] <= nu[3]:
                                battre.append(((v[1] + v[2] + v[3], v[0], v[4]), len(battre), pa, pb))
                    if battre:
                        _, _, pa, pb = min(battre)
                        seg[i] = pa if i_in else pa[::-1]
                        seg[j] = pb if j_in else pb[::-1]
                        andrade |= {i, j}
        if andrade:
            ut[g]["ledare"] = [m for i in range(len(seg)) for m in [_strackans_marke(k, i, seg[i], s, till[g])] if m]


def _ben_korsar(a, b):
    """Sant när två polylinjer korsar varandra (inte bara möts i en ände)."""
    return any(_korspunkt(p, q, r, u, 1.0) for p, q in zip(a, a[1:]) for r, u in zip(b, b[1:]))


def _egna_linjer(k, karta, s):
    """Gruppens egna ledningar (`_egna_linjer_ett`)."""
    vid = {}
    for i, (a, b) in enumerate(zip(k["fran"], k["noder"])):
        for o in (a, b):
            if o is not k["central"] and (karta.get(o["typ"]) or {}).get("mot_vagg") and not o.get("pts"):
                vid.setdefault(o.get("id"), []).append(i)
    par = {oid: n for oid, n in vid.items() if len(n) == 2}

    def korsade(res):
        return {oid for oid, (i, j) in par.items() if _ben_korsar(res[0][i], res[0][j])}

    bast = _egna_linjer_ett(k, karta, s, frozenset())
    fel = korsade(bast)
    vanda = frozenset()
    for oid in sorted(fel, key=str):
        prov = _egna_linjer_ett(k, karta, s, vanda | {oid})
        if len(korsade(prov)) < len(korsade(bast)):
            bast, vanda = prov, vanda | {oid}
    return bast


def _egna_linjer_ett(k, karta, s, vanda):
    """(ben, grenar, ledarantal, längd i mm) för en grupp med egen dragning, ett ben per sträcka. Uttag med rygg ansluts som i
    _ritlinjer: bakom ryggstrecket, och har uttaget två ledningar går de in var för sig. Varje ände in i ett objekt med rygg prövas
    av _bakifran, så att den aldrig går in i sidan eller framifrån."""
    anslutna = {}
    for i, (a, b) in enumerate(zip(k["fran"], k["noder"])):
        anslutna.setdefault(id(a), []).append((i, "ut"))
        anslutna.setdefault(id(b), []).append((i, "in"))
    sk = ANSL_SKILJ_PAPPER * s

    def ande(o, i, roll, rak):
        """(punkt, riktning längs väggen, ryggens mitt att nå efter punkten, gren in i ryggen)"""
        if o is k["central"]:
            return list(k["anslutning"][0]) if k.get("anslutning") else [o["x"], o["y"]], None, None, None
        r = _ryggfast(o, karta, s)
        if not r:
            return [o["x"], o["y"]], None, None, None
        b, tp, w, t = r
        led, av = anslutna[id(o)], 0.0
        if len(led) == 2:
            forst = next((x for x in led if x[1] == "in"), led[0])
            q = (k["fran"] if forst[1] == "in" else k["noder"])[forst[0]]
            sida = 1 if (q["x"] - tp[0]) * t[0] + (q["y"] - tp[1]) * t[1] >= 0 else -1
            if k["stracka"][forst[0]].get("efter_via"):       # rumsdragningens stråk: sidan ledningen kommer från, inte var grannen sitter
                v = k["stracka"][forst[0]].get("via") or []
                for p in (v[::-1] if forst[1] == "in" else v):
                    langs = (p[0] - tp[0]) * t[0] + (p[1] - tp[1]) * t[1]
                    if abs(langs) > 20:
                        sida = 1 if langs > 0 else -1
                        break
            if k["stracka"][forst[0]].get("sida") in (1, -1):      # sidan satt för hand: när ledningen annars korsar gruppens egen gren
                sida = k["stracka"][forst[0]]["sida"]
            if o.get("id") in vanda:
                sida = -sida
            av = sida * sk if (i, roll) == forst else -sida * sk
        rygg = [b[0] + t[0] * av, b[1] + t[1] * av]
        bakom = [tp[0] + t[0] * av, tp[1] + t[1] * av]
        return (rygg if rak else bakom), (None if rak else t), (None if rak else rygg), None

    ben, grenar, antal, langd = [], [], [], 0.0
    till_central = _fram_till_central(k)
    for i, d in enumerate(k["stracka"]):
        a, b, rak = k["fran"][i], k["noder"][i], bool(d.get("rak"))
        fria = _fria_i_vagg(d)
        pa, ta, ra, ga = ande(a, i, "ut", rak)
        pb, tb, rb, gb = ande(b, i, "in", rak)
        via = [[float(v[0]), float(v[1])] for v in d.get("via") or []]
        led = [pa] + via + [pb] if via or rak else _dra(pa, pb, ta, tb)
        led = _enkel(([ra] if ra else []) + led + ([rb] if rb else []))
        for o, rikt, vand in ((b, False, False), (a, True, True)):
            rf = None if o is k["central"] else _ryggfast(o, karta, s)
            if not rf:
                continue
            B, _, w, tt = rf
            ande_p = led[0] if vand else led[-1]
            av = (ande_p[0] - B[0]) * tt[0] + (ande_p[1] - B[1]) * tt[1]
            vag = [list(p) for p in (led[::-1] if vand else led)]
            niva = math.dist(rf[0], rf[1])
            vag = _knackar_ur_vaggen(vag, B, w, niva, _bakgrundens_vaggband(), fria)
            for v, u in zip(vag[-2:-4:-1], vag[-3:-5:-1]) if av else []:      # knäcken är skriven för den andra sidan: flytta den
                sidled = (v[0] - B[0]) * tt[0] + (v[1] - B[1]) * tt[1]
                djup = [(p[0] - B[0]) * w[0] + (p[1] - B[1]) * w[1] for p in (v, u)]
                if 0.5 < abs(sidled - av) <= 2 * sk + 1 and abs(djup[0] - djup[1]) < 0.5:
                    v[0] += tt[0] * (av - sidled)
                    v[1] += tt[1] * (av - sidled)
            vag = _bakifran(vag, [B[0] + tt[0] * av, B[1] + tt[1] * av], w, tt, niva, _halvbredd(karta.get(o["typ"]), s),
                            min(ANSL_STUBBE_PAPPER * s, niva), ANSL_NIVA_PAPPER * s / 4.0)
            led = vag[::-1] if vand else vag
        hem = [[o["x"], o["y"]] for o in (b, a) if o is not k["central"] and (karta.get(o["typ"]) or {}).get("mot_vagg")]
        led = _ur_vaggen(led, hem or [[b["x"], b["y"]]], s, _bakgrundens_vaggband(), fria)
        led = _fasa_spetsar(led)
        ben.append(led)
        grenar += [g for g in (ga, gb) if g]
        langd += abs(a["x"] - b["x"]) + abs(a["y"] - b["y"])
        marke = _strackans_marke(k, i, led, s, till_central)
        if marke:
            antal.append(marke)
    return ben, grenar, antal, langd


LEDNING_PT = 0.7                      # egen dragning i PDF:en: heldragen, tunnare än symbolerna
LEDARSTRECK_PAPPER_MM = 1.2
LEDARTAL_PAPPER_MM = 1.8              # talets höjd


def _oppen_ram(o, sym, s):
    """Funktionen inne(punkt) för en symbol med öppen ram kring sin mitt (armaturens ring, termostatens ruta), annars None: en fylld
    symbol täcker själv linjens ände."""
    geom = (sym or {}).get("geom") or []
    if any(p[0] in ("cf", "pf", "h") for p in geom):
        return None
    k, x, y, vrid = planskala(sym, s), float(o["x"]), float(o["y"]), o.get("rot") or 0
    for p in geom:
        if p[0] == "c" and p[1] == 0 and p[2] == 0:
            R = p[3] * k
            return lambda q: math.hypot(q[0] - x, q[1] - y) < R - 1e-6
        if p[0] == "r" and p[1] < 0 < p[1] + p[3] and p[2] < 0 < p[2] + p[4]:
            def inne(q, p=p):
                u, v = _rot(q[0] - x, q[1] - y, -vrid)
                return p[1] * k + 1e-6 < u < (p[1] + p[3]) * k - 1e-6 and p[2] * k + 1e-6 < v < (p[2] + p[4]) * k - 1e-6
            return inne
    return None


def _klipp_borjan(pts, inne):
    """Polylinjen utan det som ligger innanför ramen i början."""
    pts = [list(p) for p in pts]
    while len(pts) > 2 and inne(pts[1]):
        pts.pop(0)
    if len(pts) >= 2 and inne(pts[0]) and not inne(pts[1]):
        a, b, lo, hi = pts[0], pts[1], 0.0, 1.0
        for _ in range(30):
            m = (lo + hi) / 2.0
            lo, hi = (m, hi) if inne((a[0] + (b[0] - a[0]) * m, a[1] + (b[1] - a[1]) * m)) else (lo, m)
        pts[0] = [a[0] + (b[0] - a[0]) * hi, a[1] + (b[1] - a[1]) * hi]
    return pts


def dragning_ritas(pl):
    """Falskt när meta.dragning_ritas är false: de egna dragningarna räknas (längder, kabellista, felbortkoppling) men ritas inte
    på bladen. För ett uppdrag vars blad inte visar gruppledningar, där en enda grupp annars fick linjer och resten inga."""
    return (pl.get("meta") or {}).get("dragning_ritas") is not False


def egen_dragning_ritning(pl, s, grupper=None, bladet=None):
    """Det som ritas i PDF och DXF för grupper med egen dragning (meta.dragning): {"delar": [{"pts", "grupper", "antal"}], "marken":
    [ledarmärke]}. Delarna är samma som i Elplans skärmbild (ledningsdelar: tjockis där flera matare går samma väg, 45° där en matning
    lämnar den, glapp vid korsning); i en symbol med öppen ram slutar linjen vid ramen. grupper = bara de grupperna (ett blad), bladet =
    bladets egna objekt: bara de kapar ledningar.
     Grupper utan egen dragning ritas inte här (det automatiska stråket är ingen dragningsväg)."""
    egna = (pl.get("meta") or {}).get("dragning") or {}
    if not egna or not dragning_ritas(pl):
        return {"delar": [], "marken": []}
    alla = gruppledningar(pl)
    led = {g: r for g, r in alla.items() if g in egna and (grupper is None or g in grupper)}
    karta = _symbolkarta()
    ramar = [f for f in (_oppen_ram(o, karta.get(o.get("typ")), s) for o in (bladet or pl).get("objekt", [])
                         if "x" in o and not o.get("dold") and (karta.get(o.get("typ")) or {}).get("lager") != "E-TELE") if f]
    delar = []
    for dl in ledningsdelar(pl, led) if led else []:
        pts = [list(q) for q in dl["pts"]]
        for vand in (False, True):
            pts = pts[::-1] if vand else pts
            inne = next((f for f in ramar if f(pts[0])), None)
            if inne:
                pts = _klipp_borjan(pts, inne)
            pts = pts[::-1] if vand else pts
        delar.append({"pts": pts, "grupper": dl["grupper"], "antal": dl["antal"], "kablar": dl.get("kablar", [])})
    return {"delar": delar, "marken": [m for r in led.values() for m in r.get("ledare") or [] if m.get("andar")]}


def _grupper_pa_bladet(pl):
    """Grupperna som har något annat än centralen på bladet pl."""
    return {o.get("grupp") for o in pl.get("objekt", []) if o.get("grupp") and not o.get("dold") and o.get("typ") not in ENLINJE_TYPER}


def dragning_varningar(pl):
    """Grupper med egen dragning: objekt som en sträcka pekar på men som inte finns, och objekt i gruppen som ingen sträcka når."""
    egna = (pl.get("meta") or {}).get("dragning") or {}
    if not egna:
        return []
    finns = {o.get("id") for o in pl.get("objekt", []) if o.get("id")}
    kedjor, v = _kedjor(pl), []
    for g, strackor in egna.items():
        saknas = sorted({str(d.get(x)) for d in strackor for x in ("fran", "till") if d.get(x) not in finns})
        if saknas:
            v.append(f"Dragning {g}: {', '.join(saknas)} finns inte i planen")
        k = kedjor.get(g) or {}
        med = {o.get("id") for o in k.get("noder", []) + [x for rad in k.get("genom", []) for x in rad]} if k.get("egen") else set()
        termostat = any(o.get("grupp") == g and o.get("typ") == "termostat" for o in pl.get("objekt", []))
        egna_ledningar = ("golvvarme", "golvgivare") if termostat else ()      # sitter på termostaten med sina egna ledningar
        utanfor = [str(o.get("id")) for o in pl.get("objekt", []) if o.get("grupp") == g and not o.get("bef") and o.get("id") not in med
                   and o["typ"] not in egna_ledningar
                   and o["typ"] not in ENLINJE_TYPER + ("kabelstege", "markror", "armranna", "text") + tuple(KABELLINJER)]
        if utanfor:
            v.append(f"Dragning {g}: inte inkopplade: {', '.join(utanfor)}")
        c = grupp_central(pl, g)
        ur = [str(d.get("till")) for d in strackor if c is not None and d.get("fran") == c.get("id")]
        if len(ur) > 1:
            v.append(f"Dragning {g}: {len(ur)} kablar ur centralen (till {', '.join(ur)}). En grupp går in i tjockisen med en kabel: förgrena i en dosa.")
    if not dragning_ritas(pl):      # inget ritas: varningarna om hur ledningarna ser ut gäller inte, de om ledare och utplacering gör det
        return v + fast_fas_varningar(pl) + ram_ledare_varningar(pl) + utplacering_varningar(pl)
    centraler = {o.get("id") for o in pl.get("objekt", []) if o.get("typ") in ENLINJE_TYPER}
    for g in sorted({str(o.get("grupp")) for o in pl.get("objekt", []) if o.get("grupp") and not o.get("dold") and not o.get("bef")
                     and o.get("id") not in centraler and o.get("typ") not in ENLINJE_TYPER + ("text", "kabelstege", "markror", "armranna")
                     + tuple(KABELLINJER)} - set(egna), key=_nat):
        v.append(f"Dragning {g}: gruppen har apparater på planen men ingen dragning, så den ritas utan ledning")
    return v + gren_i_tjockis_varningar(pl) + dosa_tjockis_varningar(pl) + matning_central_varningar(pl) + prick_tjockis_varningar(pl) + fast_fas_varningar(pl) + ram_ledare_varningar(pl) + ram_uttag_varningar(pl) + rad_linje_varningar(pl) + utplacering_varningar(pl)


def _korspunkt(a, b, c, e, marg):
    """Punkten där sträckorna a-b och c-e korsar varandra minst marg mm in från alla fyra ändar, annars None."""
    det = (b[0] - a[0]) * (e[1] - c[1]) - (b[1] - a[1]) * (e[0] - c[0])
    L, M = math.dist(a, b), math.dist(c, e)
    if L <= 2 * marg or M <= 2 * marg or abs(det) < 1e-4 * L * M:
        return None
    u = ((c[0] - a[0]) * (e[1] - c[1]) - (c[1] - a[1]) * (e[0] - c[0])) / det
    v = ((c[0] - a[0]) * (b[1] - a[1]) - (c[1] - a[1]) * (b[0] - a[0])) / det
    if not (marg / L < u < 1 - marg / L and marg / M < v < 1 - marg / M):
        return None
    return a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u


PARALLELL_LUFT_PAPPER_MM = 1.5
DOSA_UT_MIN_MM = 10.0
DIAGONAL_MAX_PAPPER_MM = 15.0
OVANPA_LANGD_PAPPER_MM = 2.0


def _ovanpa(a, b, c, e, avstand, langd):
    """Punkten där sträckorna a-b och c-e löper parallellt närmare än avstand mm och mer än langd mm i följd, annars None."""
    L, M = math.dist(a, b), math.dist(c, e)
    if L <= langd or M <= langd:
        return None
    ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
    if abs(ux * (e[1] - c[1]) - uy * (e[0] - c[0])) > 0.02 * M or abs(ux * (c[1] - a[1]) - uy * (c[0] - a[0])) >= avstand:
        return None
    t0, t1 = sorted(((c[0] - a[0]) * ux + (c[1] - a[1]) * uy, (e[0] - a[0]) * ux + (e[1] - a[1]) * uy))
    lo, hi = max(0.0, t0), min(L, t1)
    return (a[0] + ux * (lo + hi) / 2, a[1] + uy * (lo + hi) / 2) if hi - lo > langd else None


def _nara_par(bitar, luft):
    """Paren av bitar (a, b, ...) vars omslutande rektanglar möts, med luft mm extra: bara de kan korsa eller ligga ovanpå."""
    rutor = sorted(((min(b[0][0], b[1][0]) - luft, max(b[0][0], b[1][0]) + luft, min(b[0][1], b[1][1]) - luft,
                     max(b[0][1], b[1][1]) + luft, n) for n, b in enumerate(bitar)))
    for k, (x0, x1, y0, y1, n) in enumerate(rutor):
        for u0, u1, v0, v1, m in rutor[k + 1:]:
            if u0 > x1:
                break
            if v0 <= y1 and y0 <= v1:
                yield bitar[min(n, m)], bitar[max(n, m)]


def _krok(p, s):
    """En ledning som går fram och tillbaka på två rader nära varandra (en krok): två bitar åt motsatta håll med en kort bit emellan,
    där bitarna ligger över varandra."""
    for a, b, c, e in zip(p, p[1:], p[2:], p[3:]):
        u, v, w = (b[0] - a[0], b[1] - a[1]), (c[0] - b[0], c[1] - b[1]), (e[0] - c[0], e[1] - c[1])
        lu, lv, lw = math.hypot(*u), math.hypot(*v), math.hypot(*w)
        if not (lu and lv and lw) or lv >= 0.6 * s or (u[0] * w[0] + u[1] * w[1]) / (lu * lw) > -0.9:
            continue
        fu = (u[0] / lu, u[1] / lu)
        till_c, till_e = (c[0] - a[0]) * fu[0] + (c[1] - a[1]) * fu[1], (e[0] - a[0]) * fu[0] + (e[1] - a[1]) * fu[1]
        if min(lu, till_c) - max(0.0, till_e) >= 0.5 * min(lu, lw):
            return b
    return None


FLAGGA_LUFT_PAPPER_MM = 0.8
FLAGGA_EGEN_PAPPER_MM = 1.4      # en ledning som passerar så nära symbolens mitt är symbolens egen och prövas inte mot dess flagga


def _segment_avstand(a, b, c, e):
    """Kortaste avstånd i mm mellan sträckorna a-b och c-e (0 när de korsar varandra)."""
    if _korspunkt(a, b, c, e, 0.0):
        return 0.0
    return min(_avstand_till_linje(a, [c, e]), _avstand_till_linje(b, [c, e]), _avstand_till_linje(c, [a, b]), _avstand_till_linje(e, [a, b]))


def flagga_traffar(pl, delar, s):
    """[(grupp, objekt-id, punkt)] för varje ledning i `delar` som ligger närmare än FLAGGA_LUFT_PAPPER_MM från flaggan på en strömbrytare,
    trappbrytare eller dimmer (symbolens linjer och fyllda flagga, inte ringen). Ledningar som passerar symbolens mitt hör till symbolen
    och prövas inte; samma gäller en ledning som slutar i den."""
    karta = _symbolkarta()
    luft, egen = FLAGGA_LUFT_PAPPER_MM * s, FLAGGA_EGEN_PAPPER_MM * s
    bitar = [(a, b, d["grupper"][0]) for d in delar for a, b in zip(d["pts"], d["pts"][1:]) if math.dist(a, b) > 0]
    ut = []
    for o in pl.get("objekt", []):
        sym = karta.get(o.get("typ"))
        if o.get("typ") not in RAM_BRYTARE_TYPER or not sym or "x" not in o or o.get("dold"):
            continue
        mitt = (o["x"], o["y"])
        flaggor = []
        for p in symbol_prim(sym, o["x"], o["y"], o.get("rot") or 0, planskala(sym, s)):
            if p[0] == "l":
                flaggor.append(((p[1], p[2]), (p[3], p[4])))
            elif p[0] == "p":
                flaggor += [(p[1][i], p[1][(i + 1) % len(p[1])]) for i in range(len(p[1]))]
        if not flaggor:
            continue
        sagt = set()
        for a, b, g in bitar:
            if g in sagt or _avstand_till_linje(mitt, [a, b]) < egen:
                continue
            for c, e in flaggor:
                if max(min(a[0], b[0]), min(c[0], e[0])) - luft > min(max(a[0], b[0]), max(c[0], e[0])) or max(min(a[1], b[1]), min(c[1], e[1])) - luft > min(max(a[1], b[1]), max(c[1], e[1])):
                    continue
                if _segment_avstand(a, b, c, e) < luft:
                    sagt.add(g)
                    ut.append((g, o.get("id") or o.get("typ"), ((c[0] + e[0]) / 2, (c[1] + e[1]) / 2)))
                    break
    return ut


DOSA_KRAV_UNDANTAG = ("dosa", "tomdosa", "armatur_kok", "central", "ucentral", "matarskap", "stallverk")


def ledningskontroll_varningar(pl):
    """Även om vi
    flyttar och ändrar». Det som ritas för grupper med egen dragning kontrolleras: ingen spets (ledningen går ut och vänder), ingen
    ände in i ett uttags sida eller framsida, högst två ledningar in i ett uttag, ingen korsning utan glapp och inga ledningar ovanpå
    varandra. En varning per sort och grupp eller grupppar, med en punkt att titta på."""
    egna = (pl.get("meta") or {}).get("dragning") or {}
    if not egna or not dragning_ritas(pl):
        return []
    karta, s = _symbolkarta(), _rits(pl)
    objekt = {o.get("id"): o for o in pl.get("objekt", []) if o.get("id")}
    led = gruppledningar(pl)
    v, sagt = [], set()

    def larm(nyckel, text, p):
        if nyckel not in sagt:
            sagt.add(nyckel)
            v.append(f"Ledningsbilden: {text} vid {round(p[0])}, {round(p[1])}.")

    antal = {}
    stracka_bitar = []                       # (a, b, grupp, ur centralen)
    stralar = set()                          # bitar som går rakt ur en takdosa i en bostad (rumsdragning.py): får gå snett
    for g, strackor in egna.items():
        rad = led.get(g)
        if not rad:
            continue
        matare = set(rad.get("matare") or [0])
        for i, (d, ben) in enumerate(zip(strackor, rad["seg"])):
            p = [q for j, q in enumerate(ben) if j == 0 or math.dist(q, ben[j - 1]) > 1]
            stracka_bitar += [(a, b, g, i in matare) for a, b in zip(p, p[1:])]
            if d.get("strale"):
                stralar.update((tuple(a), tuple(b)) for a, b in zip(p, p[1:]))
            for a, b, c in zip(p, p[1:], p[2:]):
                ux, uy, wx, wy = b[0] - a[0], b[1] - a[1], c[0] - b[0], c[1] - b[1]
                if (ux * wx + uy * wy) / (math.hypot(ux, uy) * math.hypot(wx, wy)) < -0.2:
                    larm(("spets", g), f"grupp {g} går ut och vänder i en spets", b)
            k = _krok(p, s)
            if k:
                larm(("krok", g), f"grupp {g} går fram och tillbaka på två rader nära varandra (en krok)", k)
            for oid in (d.get("fran"), d.get("till")):
                o = objekt.get(oid)
                r = _ryggfast(o, karta, s) if o and len(p) > 1 else None
                if o and not r and o.get("typ") not in DOSA_KRAV_UNDANTAG and not (d.get("strale") and oid == d.get("fran")):      # en armatur eller apparat med tre ledningar: de möts utan dosa
                    antal[oid] = antal.get(oid, 0) + 1
                if not r:
                    continue
                antal[oid] = antal.get(oid, 0) + 1
                B, _, w, _ = r
                ande = p if math.dist(p[0], B) <= math.dist(p[-1], B) else p[::-1]
                dx, dy = ande[1][0] - ande[0][0], ande[1][1] - ande[0][1]
                if (dx * w[0] + dy * w[1]) / math.hypot(dx, dy) <= 0.69 or math.dist(ande[0], B) > 1.2 * s:
                    larm(("sida", oid), f"ledningen i grupp {g} går inte in bakifrån i {oid}", ande[0])
    for oid, n in antal.items():
        if n > 2:
            larm(("tre", oid), f"{n} ledningar går in i {oid}; förgrena i en dosa eller ändra ordningen", (objekt[oid]["x"], objekt[oid]["y"]))

    halv = tjockis_bredd_mm(TJOCKIS_MAX) * s / 2.0 if tjockis_pa(pl) else 0.0
    for (a, b, g, m), (c, e, h, mm) in _nara_par(stracka_bitar, max(0.6 * s, halv)):
            if m and mm:                     # två matare i samma sträckning är tjockisen
                continue
            p = _ovanpa(a, b, c, e, max(0.6 * s, halv if (m or mm) else 0.0), OVANPA_LANGD_PAPPER_MM * s)
            if p and (m or mm):               # en gren i tjockisen: en varning för grenen, inte en per grupp i tjockisen
                gren = h if m else g
                larm(("tjockis", gren), f"en gren i grupp {gren} ligger ovanpå en kabel ur centralen", p)
            elif p:
                larm(("ovanpa", g, h), f"grupp {g} och {h} ligger ovanpå varandra" if g != h else f"två ledningar i grupp {g} ligger ovanpå varandra", p)

    for a, b, g, m in stracka_bitar:      # en lång sned ledning rätt över: ledningar går längs väggarna och viker 45° bara in mot en dosa eller tjockis
        L = math.dist(a, b)
        if (tuple(a), tuple(b)) not in stralar and abs(a[0] - b[0]) > 3 and abs(a[1] - b[1]) > 3 and L > DIAGONAL_MAX_PAPPER_MM * s:
            larm(("diagonal", *sorted((tuple(round(v) for v in a), tuple(round(v) for v in b)))),
                 f"grupp {g} går sned {L:.0f} mm ({L / s:.0f} mm på papperet, gränsen är {DIAGONAL_MAX_PAPPER_MM:g}): ledningar ritas längs väggarna "
                 f"och viker 45° bara in mot en dosa eller tjockis; lägg den längs väggen, och sned bara när det inte finns plats",
                 ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0))

    for (a, b, g, m), (c, e, h, mm) in _nara_par(stracka_bitar, PARALLELL_LUFT_PAPPER_MM * s):
        if g == h or (m and mm) or ("ovanpa", g, h) in sagt or ("ovanpa", h, g) in sagt or ("tjockis", g) in sagt or ("tjockis", h) in sagt:
            continue      # samma grupp: en rad brytare och uttag ligger tätt med avsikt; två matare är tjockisen
        p = _ovanpa(a, b, c, e, PARALLELL_LUFT_PAPPER_MM * s, OVANPA_LANGD_PAPPER_MM * s)
        if p:
            larm(("parallell", *sorted((g, h))), f"grupp {g} och {h} löper parallellt närmare än {PARALLELL_LUFT_PAPPER_MM:g} mm på papperet "
                 f"({PARALLELL_LUFT_PAPPER_MM * s:.0f} mm): de läses som en linje; lägg dem minst {PARALLELL_LUFT_PAPPER_MM:g} mm isär", p)

    for o in pl.get("objekt", []):      # två ledningar som lämnar samma dosa åt samma håll och följs åt: de läses som en
        if o.get("typ") != "dosa" or not o.get("id"):
            continue
        c, ut = (o["x"], o["y"]), []
        for a, b, g, m in stracka_bitar:
            for p, q in ((a, b), (b, a)):
                L = math.dist(p, q)
                if math.dist(p, c) <= 1.0 and L > 1.0:
                    ut.append(((q[0] - p[0]) / L, (q[1] - p[1]) / L, L, g))
        for i, u in enumerate(ut):
            for w in ut[i + 1:]:
                if u[0] * w[0] + u[1] * w[1] > 0.9998 and min(u[2], w[2]) >= DOSA_UT_MIN_MM:
                    larm(("dosaut", o["id"]), f"två ledningar lämnar {o['id']} åt samma håll och ligger ovanpå varandra {min(u[2], w[2]):.0f} mm "
                         f"(grupp {u[3]}{'' if u[3] == w[3] else ' och ' + w[3]}); låt var och en lämna dosan åt sitt håll", c)

    stracka = [(g, d.get("fran"), d.get("till"), ben) for g, strackor in egna.items() if g in led
               for d, ben in zip(strackor, led[g]["seg"])]
    for i, (g, f1, t1, ben1) in enumerate(stracka):
        for h, f2, t2, ben2 in stracka[i + 1:]:
            gemensam = {f1, t1} & {f2, t2}
            if gemensam and _ben_korsar(ben1, ben2):
                oid = sorted(gemensam, key=str)[0]
                p = next(x for x in (_korspunkt(a, b, c, e, 1.0) for a, b in zip(ben1, ben1[1:]) for c, e in zip(ben2, ben2[1:])) if x)
                larm(("onodig", g, h, oid), f"två ledningar vid {oid} korsar varandra (grupp {g}{'' if g == h else ' och ' + h}); "
                     "byt ordning eller sida", p)

    delar = egen_dragning_ritning(pl, s)["delar"]
    ritat = [(a, b, d.get("antal", 1), d["grupper"][0]) for d in delar for a, b in zip(d["pts"], d["pts"][1:])]
    for (a, b, na, g), (c, e, nc, h) in _nara_par(ritat, 0.0):
            if na > 1 and nc > 1:
                continue
            p = _korspunkt(a, b, c, e, 0.06 * s)
            if p:
                larm(("kors", g, h), f"grupp {g} och {h} korsar varandra utan glapp" if g != h else f"grupp {g} korsar sig själv utan glapp", p)
    for g, oid, p in flagga_traffar(pl, delar, s):
        larm(("flagga", oid, g), f"ledningen i grupp {g} ligger för nära flaggan på {oid}", p)
    return v


def fast_fas_varningar(pl):
    """Uttag som matas vidare genom en styrd lampa: kabeln in till lampan måste bära minst 4 ledare (N, PE, tänd fas och fast fas),
    annars följer uttaget strömbrytaren."""
    objekt = {o.get("id"): o for o in pl.get("objekt", []) if o.get("id")}
    styrs = {}                                               # lampa -> brytarna som styr den
    for o in objekt.values():
        for i in str((o.get("egenskaper") or {}).get("styr") or "").split(","):
            if i.strip():
                styrs.setdefault(i.strip(), set()).add(o["id"])
    v = []
    for g, strackor in ((pl.get("meta") or {}).get("dragning") or {}).items():
        ur = {}
        for d in strackor:
            ur.setdefault(d.get("fran"), []).append(d)

        def uttag_efter(nod, sedda):
            ut = []
            for d in ur.get(nod, []):
                if d.get("till") in sedda:
                    continue
                sedda.add(d.get("till"))
                for i in [d.get("till")] + list(d.get("genom") or []):
                    if str((objekt.get(i) or {}).get("typ", "")).startswith("uttag"):
                        ut.append(str(i))
                ut += uttag_efter(d.get("till"), sedda)
            return ut

        for d in strackor:
            lampa = d.get("till")
            if lampa not in styrs or str((objekt.get(lampa) or {}).get("typ", "")) in ("", "dosa"):
                continue
            bortom, ko = set(), [lampa]                      # hänger alla brytare ut från lampans dosa bär matningen ingen tändtråd
            while ko:
                for x in ur.get(ko.pop(), []):
                    if x.get("till") not in bortom:
                        bortom.add(x.get("till"))
                        ko.append(x.get("till"))
            if styrs[lampa] <= bortom:
                continue
            efter = uttag_efter(lampa, {lampa})
            if efter and int(d.get("ledare") or LEDARE_STANDARD) < 4:
                v.append(f"Dragning {g}: {', '.join(efter)} matas genom {lampa}, som styrs av en strömbrytare, men kabeln {d.get('fran')} till {lampa} "
                         f"har {int(d.get('ledare') or LEDARE_STANDARD)} ledare. Uttaget behöver fast fas (minst 4 ledare).")
    return v


RAM_LEDARE_MAX = 5           # högst så många ledare mellan dosan och brytaren (rör 16)
RAM_UTTAG_TILLAGG = 1        # vad uttaget under brytaren lägger till i brytarbenet: fas och jord delas, nollan tillkommer
RAM_UTTAG_MAX_MM = 700       # så långt från dosan sitter ett uttag som hör till samma ram


STEGE_HAL_BREDD = 600
STEGE_HAL_MONSTER = re.compile(r"\b6\s*st\.?\s*(?:Ø\s*)?50\b")


def _fyrhorningar_overlappar(a, b, tol=1.0):
    """Två konvexa fyrhörningar i planen (separerande axel). Kant i kant inom tol mm räknas inte."""
    for poly in (a, b):
        for i in range(4):
            (x0, y0), (x1, y1) = poly[i], poly[(i + 1) % 4]
            L = math.hypot(x1 - x0, y1 - y0)
            if not L:
                continue
            nx, ny = -(y1 - y0) / L, (x1 - x0) / L
            pa, pb = [x * nx + y * ny for x, y in a], [x * nx + y * ny for x, y in b]
            if max(pa) <= min(pb) + tol or max(pb) <= min(pa) + tol:
                return False
    return True


def stege_hal_varningar(pl):
    """Kontrollen ser bara inritade ytor: en stege genom en vägg
    utan yta syns inte."""
    stegar = []
    for o in pl.get("objekt", []):
        p = o.get("pts") or []
        if o.get("typ") != "kabelstege" or o.get("bredd") != STEGE_HAL_BREDD or o.get("bef") or o.get("dold") or len(p) < 2:
            continue
        if o.get("lodrat"):
            delar = [lodrat_kontur(o)[:4]]
        else:
            delar = []
            for (x0, y0), (x1, y1) in zip(p, p[1:]):
                L = math.hypot(x1 - x0, y1 - y0)
                if L:
                    nx, ny = -(y1 - y0) / L * STEGE_HAL_BREDD / 2.0, (x1 - x0) / L * STEGE_HAL_BREDD / 2.0
                    delar.append([(x0 + nx, y0 + ny), (x1 + nx, y1 + ny), (x1 - nx, y1 - ny), (x0 - nx, y0 - ny)])
        stegar.append((o, delar))
    ut = []
    for g in genomforingar({**pl, "_blad": "kanalisation"}):
        if STEGE_HAL_MONSTER.search(g["text"] + " " + g.get("boll_text", "")):
            continue
        h = genomf_hornen(g)
        ids = [str(o.get("id") or "utan id") for o, delar in stegar if any(_fyrhorningar_overlappar(h, d) for d in delar)]
        if ids:
            mx, my = sum(q[0] for q in h) / 4.0, sum(q[1] for q in h) / 4.0
            ut.append(f"Håltagningen vid ({mx:.0f}; {my:.0f}) har en {STEGE_HAL_BREDD}-stege ({', '.join(ids)}) men anger inte "
                      f"«6 st 50 mm hål» i sin text.")
    return ut


VANING_TYPER = ("vaning_upp", "vaning_ned")


def _syskonplaceringar():
    """[(projektfilens namn, placering)] för uppdragets andra ritningar (samma trädmapp som det aktiva projektet)."""
    return [(f, p) for f, _, p in _syskonprojekt()]


def _syskonprojekt():
    """[(projektfilens namn, projektinställningar, placering)] för uppdragets andra ritningar."""
    mapp = UPPDRAG_ROT / str(CFG.get("_id") or "").split("/")[0]
    if not CFG.get("_id") or not mapp.is_dir():
        return []
    ut = []
    for f in sorted(mapp.glob("elplan_projekt*.json")):
        try:
            c = komplettera(las_projektfil(f))
            fil = Path(c["arbetsmapp"]) / c["placering_fil"]
            if fil.resolve() != PLACERING_FIL.resolve():
                ut.append((f.name, c, json.loads(fil.read_text(encoding="utf-8"))))
        except (OSError, ValueError, KeyError):
            continue
    return ut


def _kompletterande_placeringar():
    """Placeringarna för de ritningar i uppdraget vars grupper går ur centraler på den här planen: projektfilens
    `kompletterande_ritningar` (filnamn).   L4V och L6V på plan 1 fick en egen grupp, B6)."""
    namn = CFG.get("kompletterande_ritningar") or []
    return [p for f, p in _syskonplaceringar() if f in namn] if namn else []


def med_kompletterande(pl):
    """pl tillsammans med de kompletterande ritningarnas grupper och deras apparater, för enlinjeschemat (räknar apparater och symboler, inga
    längder). En grupp som finns på båda planen behåller den här planens uppgifter. Bara grupper vars central finns på pl. pl ändras inte."""
    andra = _kompletterande_placeringar()
    if not andra:
        return pl
    ids = {str(o.get("id") or "") for o in pl.get("objekt", [])}
    grupper, objekt = dict(pl.get("grupper", {})), list(pl.get("objekt", []))
    for p in andra:
        tas = {g for g, i in (p.get("grupper") or {}).items() if str(i.get("central") or "") in ids}
        for g in tas:
            grupper.setdefault(g, copy.deepcopy(p["grupper"][g]))
        objekt += [copy.deepcopy(o) for o in p.get("objekt", []) if o.get("grupp") in tas and not o.get("pts")]
    return {**pl, "grupper": grupper, "objekt": objekt}


VANING_NARA_MM = 150.0      # en central eller linjeände så nära pricken hör till pilen
VANING_LINJENAMN = {"datakabel": ("datakabel", "datakablar"), "busskabel": ("M-Bus-kabel", "M-Bus-kablar"), "fiberkabel": ("fiberkabel", "fiberkablar"),
                    "teleror": ("telerör", "telerör"), "nodsignalkabel": ("nödsignalledning", "nödsignalledningar"), "kraftkabel": ("kraftkabel", "kraftkablar"),
                    "tomror": ("tomrör", "tomrör"), "givarror": ("givarrör", "givarrör")}


def vaning_innehall(pl, pil):
    """Kraft: grupperna vars central står i pilens punkt (den dolda ställföreträdaren för centralen på andra
    planet) och kraftkablar som slutar där (fältet leder = gruppen de fortsätter). Tele: kabellinjerna som slutar i pricken."""
    x, y = float(pil["x"]), float(pil["y"])
    nara = lambda q: math.hypot(q[0] - x, q[1] - y) <= VANING_NARA_MM
    blad = pil.get("blad") or "kraft"
    grupper, linjer = set(), {}
    if blad == "kraft":
        vid = {o.get("id") for o in pl.get("objekt", []) if o.get("typ") in FORDELNINGSTYPER and nara((o["x"], o["y"]))}
        med = {o.get("grupp") for o in pl.get("objekt", []) if o.get("typ") not in FORDELNINGSTYPER and not o.get("bef")}
        grupper = {g for g, i in (pl.get("grupper") or {}).items() if i.get("central") in vid and g in med and not _styrgrupp(i)}
    for o in pl.get("objekt", []):
        t, pts = o.get("typ"), o.get("pts") or []
        if t not in BLAD[blad]["typer"] or t not in KABELLINJER or o.get("bef") or len(pts) < 2 or not (nara(pts[0]) or nara(pts[-1])):
            continue
        if t == "kraftkabel" and str(o.get("leder") or "").strip():
            grupper.add(str(o["leder"]).strip())
        else:
            linjer[t] = linjer.get(t, 0) + 1
    return {"grupper": grupper, "linjer": linjer}


def vaning_text(innehall):
    """"""
    delar = (["grupp " + ", ".join(sorted(innehall["grupper"], key=_nat))] if innehall["grupper"] else []) + [
        f"{n} {VANING_LINJENAMN.get(t, (t, t))[n != 1]}" for t, n in innehall["linjer"].items() if n > 0]
    return " och ".join(delar)


def vaning_varningar(pl, syskon=None):
    """Fältet koppling (samma namn) binder ihop dem. Varnar för en pil utan koppling, utan motpart åt andra hållet på en annan
    ritning i uppdraget, eller vriden (då byter den betydelse)."""
    pilar = [o for o in pl.get("objekt", []) if o.get("typ") in VANING_TYPER and not o.get("bef")]
    if not pilar:
        return []
    andra = {(o.get("typ"), str(o.get("koppling") or "").strip(), o.get("blad") or "kraft"): (p, o)
             for typ, ned_ in (("vaning_upp", True), ("vaning_ned", False))       # motparten söks bara på våningen närmast under resp. över
             for _, p in (_grannritningar(ned_) if syskon is None else syskon) for o in p.get("objekt", []) if o.get("typ") == typ}
    har_pilar = {(o.get("typ"), str(o.get("koppling") or "").strip(), o.get("blad") or "kraft") for o in pilar}
    ut = []
    for o in pilar:
        namn, ned = str(o.get("koppling") or "").strip(), o["typ"] == "vaning_ned"
        vem = f"Våningspilen {o.get('id') or ''} ({'nedåt' if ned else 'uppåt'}, {o.get('blad') or 'kraft'})"
        if o.get("rot"):
            ut.append(f"{vem} är vriden: riktningen på papperet bär betydelsen, sätt rotationen till 0.")
        if not namn:
            ut.append(f"{vem} saknar koppling: ge den samma namn som pilen på det andra planet.")
        elif ("vaning_upp" if ned else "vaning_ned", namn, o.get("blad") or "kraft") not in andra:
            ut.append(f"{vem} med kopplingen «{namn}» har ingen pil åt andra hållet på uppdragets andra ritningar.")
        else:
            dit, har = vaning_innehall(*andra[("vaning_upp" if ned else "vaning_ned", namn, o.get("blad") or "kraft")]), vaning_innehall(pl, o)
            saknas = {"grupper": dit["grupper"] - har["grupper"], "linjer": {t: n - har["linjer"].get(t, 0) for t, n in dit["linjer"].items()}}
            if vaning_text(saknas) and ("vaning_upp" if ned else "vaning_ned", namn, o.get("blad") or "kraft") not in har_pilar:
                ut.append(f"{vem} «{namn}»: från andra planet kommer {vaning_text(saknas)} som inte går vidare härifrån.")
        for l in pl.get("objekt", []):
            p = l.get("pts") or []
            if (l.get("typ") in BLAD.get(o.get("blad") or "kraft", {}).get("typer", ()) and str(l.get("hanvisning") or "").strip() and p
                    and min(math.dist(q, (o.get("x", 0), o.get("y", 0))) for q in (p[0], p[-1])) <= VANING_NARA_MM):
                ut.append(f"Hänvisningen på {l.get('id') or 'en linje'} står vid en våningspil: pilen säger redan vart ledningen går, stryk texten.")
    return ut


FORBEHALL_MONSTER = re.compile(r"(?:ej|inte)(?:\s+är)?\s+bekräfta[dt]|obekräfta[dt]|\(förslag\)|\bantag(?:en|et|na)\b(?!\s+detaljplan)|\bantagande|(?:ej|inte)(?:\s+är)?\s+känd", re.I)


def forbehall_varningar(pl):
    """Statusen Preliminär bär det; öppna punkter bor i
    projektets TODO."""
    texter = []
    for g in (pl.get("meta") or {}).get("genomforingar") or []:
        texter += [("genomföringsytans text", g.get("text")), ("genomföringsytans bolltext", g.get("boll_text"))]
    for o in pl.get("objekt", []):
        vem = str(o.get("id") or o.get("typ"))
        texter += [(f"{vem} bolltext", o.get("boll_text")), (f"{vem} hänvisning", o.get("hanvisning"))]
        if o.get("typ") == "text":
            texter.append((f"{vem} text", o.get("text")))
        texter += [(f"{vem} {k}", v) for k, v in (o.get("egenskaper") or {}).items() if not k.endswith("_kalla")]      # källnoteringar skrivs inte ut
    texter += [(f"grupp {g} matar", i.get("matar")) for g, i in (pl.get("grupper") or {}).items()]
    texter += [("föreskrift", _foreskrift_text(t)) for t in (CFG.get("foreskrifter") or [])]
    hit = [vem for vem, t in texter if isinstance(t, str) and FORBEHALL_MONSTER.search(t)]
    if not hit:
        return []
    return [f"Förbehåll i text som skrivs ut ({len(hit)} st, t.ex. {', '.join(hit[:3])}): skriv det vi tror på, statusen Preliminär bär resten."]


def _foreskrift_text(t):
    """En föreskrift är en text eller {"text": …, "blad": […]}."""
    return t.get("text") if isinstance(t, dict) else t


STANDARDHOJD_MONSTER = re.compile(r"(?<!\d)1\s?000\s*mm\b")
STANDARDHOJD_MM = 1000
STANDARDHOJD_TYPER = ("brytare", "vaxelbrytare", "trappbrytare", "dimmer", "tryckknapp", "tryckknapp4", "termostat")      # strömbrytarhöjden gäller även termostaten


def standardhojd_varningar(pl):
    """Andra höjder,
    och 1 000 mm för annat än brytare och termostat, skrivs som förut."""
    hit = [str(o.get("id") or o.get("typ")) for o in pl.get("objekt", [])
           if o.get("typ") in STANDARDHOJD_TYPER and STANDARDHOJD_MONSTER.search(str(o.get("boll_text") or ""))]
    for t in (CFG.get("foreskrifter") or []):
        text = str(_foreskrift_text(t) or "")
        if "brytare" in text.lower() and STANDARDHOJD_MONSTER.search(text):
            hit.append("föreskrift")
    if not hit:
        return []
    return [f"Strömbrytarhöjden 1 000 mm är standard och skrivs inte ({len(hit)} st, t.ex. {', '.join(hit[:3])}): stryk talet."]


RAM_UTTAG_LUFT_PAPPER_MM = 5.0
BRYTARE_UTTAG_LUFT_PAPPER_MM = 4.0    # en ensam brytare: 200 mm vid 1:50 (vid entrédörren)


def ram_uttag_varningar(pl):
    """Så man tror att det ska vara en kombination med 3 brytare och ett
    uttag»."""
    s = float(pl.get("ritningsskala", CFG["ritningsskala"]))
    uttag = [o for o in pl.get("objekt", []) if str(o.get("typ", "")).startswith("uttag") and "x" in o and not o.get("dold") and not o.get("bef")]
    v = []
    for ram in brytarramar(pl.get("objekt", []), s):
        krav = (RAM_UTTAG_LUFT_PAPPER_MM if len(ram) > 1 else BRYTARE_UTTAG_LUFT_PAPPER_MM) * s
        for u in uttag:
            for b in ram:
                dx, dy = abs(float(u["x"]) - float(b["x"])), abs(float(u["y"]) - float(b["y"]))
                if min(dx, dy) < 0.6 * s and math.hypot(dx, dy) < krav - 1 and hojd_av(pl, u) != hojd_av(pl, b):
                    v.append(f"Uttaget {u.get('id') or 'utan id'} ligger {math.hypot(dx, dy):.0f} mm från brytaren {b.get('id') or 'utan id'} och "
                             f"läses som en kombinationsram. Uttaget sitter på en annan höjd: minst {krav:.0f} mm mellan mittpunkterna.")
                    break
    return v


RAD_FANG_MM = 60
RAD_SPANN_MM = 700
RAD_TOL_MM = 0.5             # en avvikelse under detta räknas som exakt i linje
RAD_GIVARE_TYPER = ("tempgivare_imd",)                          # ankare vid sidan om brytartyperna (RAM_BRYTARE_TYPER): uppåt pekar in i väggen
RAD_FOLJARE_TYPER = ("dosa",)                                   # utan egen väggriktning: hör till brytarraden den matar och står på linjen med
_RIKT_UPP = ((0, 1), (-1, 0), (0, -1), (1, 0))                  # uppåt i symbolen vid rot 0, 90, 180, 270 (väggen mot norr, väster, söder, öster)


def rad_vagg(o, sk=None):
    """Riktningen från apparaten mot väggen (enhetsvektor) för en apparat som kan ingå i en rad, eller None."""
    sk = _symbolkarta() if sk is None else sk
    rot = float(o.get("rot") or 0) % 360
    if rot % 90:
        return None
    s = sk.get(o.get("typ")) or {}
    if s.get("kategori") == "uttag" and s.get("mot_vagg"):
        return _RIKT_VAGG[int(rot // 90)]
    return _RIKT_UPP[int(rot // 90)] if o.get("typ") in RAM_BRYTARE_TYPER + RAD_GIVARE_TYPER else None


def _rad_lage(o, w):
    """(längs väggen, avstånd ut från väggen) i mm för objektet o mot en vägg i riktningen w."""
    return (o["y"] if w[0] else o["x"]), -(o["x"] * w[0] + o["y"] * w[1])


def vagg_rader(pl):
    """Raderna på planen: [{"vagg": (wx, wy), "langs": "x" eller "y", "axel": mm, "medlemmar": [objekt]}], bara de med minst två apparater.
    Ankarna (brytare, givare, uttag) bildar raden, och en dosa hör till den brytarrad den matar (samma grupp) och står på linjen med. Axeln är det läge flest
    medlemmar delar; vid lika många den medlem som sitter närmast väggen (där dosan sitter, så att kraftraden rör sig minst)."""
    sk = _symbolkarta()
    ob = [o for o in pl.get("objekt", []) if "x" in o and "y" in o and not o.get("dold") and not o.get("bef") and not o.get("pts")]
    ank = [(o, w) for o in ob for w in [rad_vagg(o, sk)] if w]
    grupper = []        # [w, [(objekt)]]
    for o, w in ank:
        la, de = _rad_lage(o, w)
        for g in grupper:
            if g[0] == w and any(abs(_rad_lage(m, w)[0] - la) <= RAD_FANG_MM and abs(_rad_lage(m, w)[1] - de) <= RAD_SPANN_MM for m in g[1]):
                g[1].append(o)
                break
        else:
            grupper.append([w, [o]])
    # grupper som en medlem band ihop efter att de bildats: slå ihop de som delar en axel
    ihop = True
    while ihop:
        ihop = False
        for i, a in enumerate(grupper):
            for b in grupper[i + 1:]:
                if a[0] == b[0] and any(abs(_rad_lage(p, a[0])[0] - _rad_lage(q, a[0])[0]) <= RAD_FANG_MM
                                        and abs(_rad_lage(p, a[0])[1] - _rad_lage(q, a[0])[1]) <= RAD_SPANN_MM for p in a[1] for q in b[1]):
                    a[1].extend(b[1])
                    grupper.remove(b)
                    ihop = True
                    break
            if ihop:
                break
    foljare = [o for o in ob if o.get("typ") in RAD_FOLJARE_TYPER]
    for o in foljare:
        bast, bd = None, None
        for g in grupper:
            if not o.get("grupp") or not any(m.get("typ") in RAM_BRYTARE_TYPER and m.get("grupp") == o["grupp"] for m in g[1]):
                continue            # en dosa hör till brytarraden den matar (samma grupp): en golvvärmedosa bredvid ett uttag är ingen rad
            la, de = _rad_lage(o, g[0])
            for m in g[1]:
                ml, md = _rad_lage(m, g[0])
                if abs(ml - la) <= RAD_FANG_MM and abs(md - de) <= RAD_SPANN_MM and (bd is None or abs(md - de) < bd):
                    bast, bd = g, abs(md - de)
        if bast:
            bast[1].append(o)
    rader = []
    for w, m in grupper:
        if len(m) < 2:
            continue
        la = [round(_rad_lage(o, w)[0], 1) for o in m]
        flest = max(la.count(x) for x in la)
        kand = [o for o, x in zip(m, la) if la.count(x) == flest]
        axel = _rad_lage(min(kand, key=lambda o: _rad_lage(o, w)[1]), w)[0]
        rader.append({"vagg": w, "langs": "y" if w[0] else "x", "axel": axel, "medlemmar": m})
    return rader


RAD_AVSTAND_DAGMATT_MM = 120      # från dagmått (karmöppning) och ytterhörn
RAD_AVSTAND_INNERHORN_MM = 150    # från innerhörn mot massiv yttervägg


def rad_avstand(pl, linjer=None):
    """För varje rad: avståndet i mm längs väggen från radens linje till närmaste ände av väggytan bakom den, och hur långt raden skulle
    flyttas för att nå RAD_AVSTAND_DAGMATT_MM. [{"rad": [id…], "vagg": (wx, wy), "axel": mm, "avstand": mm eller None, "flytt": mm eller None}].
    linjer = (H, V) som `vagglinjer` ger; utan det läses underlagets väggytor. En ände kan vara en öppning eller ett hörn: ändens sort avgörs inte."""
    if linjer is None:
        lag = _vagglinjer_per_lager()
        linjer = ([l for h, v in lag.values() for l in h], [l for h, v in lag.values() for l in v])
    H, V = linjer
    ut = []
    for r in vagg_rader(pl):
        w, langs, c = r["vagg"], r["langs"], r["axel"]
        n = min(r["medlemmar"], key=lambda o: _rad_lage(o, w)[1])           # den som sitter närmast väggen
        best = None
        for lage, lo, hi in (H if w[1] else V):
            d = (lage - (n["y"] if w[1] else n["x"])) * (w[1] or w[0])
            if d > 0 and lo - 1 <= c <= hi + 1 and (best is None or d < best[0]):
                best = (d, lo, hi)
        avst = min(c - best[1], best[2] - c) if best else None
        ut.append({"rad": sorted(str(o.get("id") or o.get("typ")) for o in r["medlemmar"]), "vagg": w, "axel": c, "avstand": avst,
                   "flytt": None if avst is None else RAD_AVSTAND_DAGMATT_MM - avst})
    return ut


def rad_linje_varningar(pl):
    """En varning per apparat i en rad som står vid sidan om radens linje (mer än RAD_TOL_MM, högst RAD_FANG_MM)."""
    v = []
    for r in vagg_rader(pl):
        for o in r["medlemmar"]:
            d = o[r["langs"]] - r["axel"]
            if abs(d) > RAD_TOL_MM:
                v.append(f"Rad: {o.get('id') or o.get('typ')} står {abs(d):.0f} mm vid sidan om radens linje ({r['langs']} {r['axel']:.0f}). "
                         f"Flytta den till radens linje, så att apparaterna sitter på en rät linje från golv till tak.")
    return v


def utplacering_forslag(pl, figurer=None, lagernamn=None, hoppade=None):
    """Vad `utplacering.forslag` vill flytta i placeringen: rader, ensamma uttag och takarmaturer. Underlaget är
    projektets `bakgrund.json` när inga figurer ges."""
    import regler
    import utplacering
    if figurer is None:
        try:
            b = json.loads(BAKGRUND_FIL.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        figurer, lagernamn = b.get("figurer") or [], b.get("lagernamn") or []
    sk = _symbolkarta()
    streck = utplacering.ihop_streck(vagglinjer(figurer, lagernamn or []))
    return utplacering.forslag(pl.get("objekt") or [], vagg_rader(pl), lambda o: rad_vagg(o, sk), streck,
                               (pl.get("meta") or {}).get("rum") or [], TAK_ARMATUR_TYPER, hoppade,
                               regler.matt(pl.get("meta")))


def utplacering_varningar(pl):
    import regler
    return regler.avvikelser(pl.get("meta")) + produkt_varningar(pl) + [f"Utplacering: {f['id'] or f['typ']} ska stå vid ({f['x']}, {f['y']}), inte ({f['fran'][0]}, {f['fran'][1]}): {f['skal']}."
            for f in utplacering_forslag(pl)]


def ram_ledare_varningar(pl):
    """Blir det 6 får uttaget en egen
    ledning. 6 ledare mellan dosan och brytaren är inte önskvärt."""
    objekt = {o.get("id"): o for o in pl.get("objekt", []) if o.get("id")}
    typ = lambda i: str((objekt.get(i) or {}).get("typ", ""))

    def i_ramen(dosa, brytare, uttag):
        a, b, c = (objekt[i] for i in (dosa, brytare, uttag))
        for langs, tvars in (("x", "y"), ("y", "x")):
            if all(abs(o[tvars] - a[tvars]) < 3 for o in (b, c)) and min(a[langs], c[langs]) < b[langs] < max(a[langs], c[langs]):
                return abs(c[langs] - a[langs]) <= RAM_UTTAG_MAX_MM
        return False

    v = []
    for g, strackor in ((pl.get("meta") or {}).get("dragning") or {}).items():
        ur = {}
        for d in strackor:
            ur.setdefault(d.get("fran"), []).append(d)
        for dosa, ben in ur.items():
            if typ(dosa) != "dosa":
                continue
            for d in [d for d in ben if typ(d.get("till")) in RAM_BRYTARE_TYPER]:
                br, n = d["till"], int(d.get("ledare") or LEDARE_STANDARD)
                if n > RAM_LEDARE_MAX:
                    v.append(f"Dragning {g}: {n} ledare mellan dosan {dosa} och {br}. Lägg om så att det blir högst {RAM_LEDARE_MAX}.")
                    continue
                for u in [u.get("till") for u in ben if typ(u.get("till")).startswith("uttag")]:
                    if n + RAM_UTTAG_TILLAGG <= RAM_LEDARE_MAX and i_ramen(dosa, br, u):
                        v.append(f"Dragning {g}: {u} har egen ledning från dosan {dosa} fast allt ryms i ett rör "
                                 f"({n + RAM_UTTAG_TILLAGG} ledare): dra det genom {br}.")
    return v


GREN_PA_MATARE_MM = 100      # så långt får en gren sammanfalla med en kabel ur centralen (inne i en symbol) utan att det är samma linje


PRICK_PROV_MM = 1000         # så långt ut från pricken jämförs stråken
PRICK_SAMMA_MM = 200         # ligger två matare så här nära varandra där går de i samma stråk


def prick_tjockis_varningar(pl, led=None):
    """Alternativt så får ju det läggas ihop till en enda tjockis,
    vilket jag tänker att det är smartare». Varnar när två stråk med minst två grupper var går ur samma våningspil."""
    pilar = [o for o in pl.get("objekt", []) if o.get("typ") in VANING_TYPER and not o.get("bef")]
    if not pilar:
        return []
    led = gruppledningar(pl) if led is None else led
    ut = []
    for p in pilar:
        strak = []      # [(punkt PRICK_PROV_MM ut, {grupper})]
        for g, r in led.items():
            for lin in _matare(r)[0]:
                if len(lin) < 2 or math.dist(lin[0], (p["x"], p["y"])) > VANING_NARA_MM:
                    continue
                kvar, q = PRICK_PROV_MM, lin[-1]
                for a, b in zip(lin, lin[1:]):
                    L = math.dist(a, b)
                    if L >= kvar:
                        q = (a[0] + (b[0] - a[0]) * kvar / L, a[1] + (b[1] - a[1]) * kvar / L)
                        break
                    kvar -= L
                k = next((k for k in strak if math.dist(k[0], q) < PRICK_SAMMA_MM), None)
                if k is None:
                    strak.append((q, {g}))
                else:
                    k[1].add(g)
        tjocka = [gs for _, gs in strak if len(gs) > 1]
        if len(tjocka) > 1:
            ut.append(f"Två tjockisar går ur samma prick ({p.get('id') or 'våningspilen'}): "
                      + " respektive ".join("+".join(sorted(gs, key=_nat)) for gs in tjocka)
                      + ". En prick per tjockis: lägg ihop dem till ett stråk.")
    return ut


DOSA_TJOCKIS_LUFT_MM = 0.5      # så långt ska en dosas prick ligga utanför tjockisens kant (mm på papperet)


def dosa_tjockis_varningar(pl, led=None):
    """En kopplingsdosa får därför inte
    ligga på eller tätt intill en tjockis (minst två grupper). Dosan bredvid tjockisen matas med sin egen linje ur den."""
    if not (pl.get("meta") or {}).get("dragning") or not tjockis_pa(pl):
        return []
    sym = _symbolkarta().get("dosa") or {}
    r = (sym.get("geom") or [["cf", 0, 0, 0.8]])[0][3]
    skala = float(pl.get("ritningsskala", CFG.get("ritningsskala", 100)))
    delar = [d for d in tjockisar(pl, led) if d["antal"] > 1]
    ut = []
    for o in pl.get("objekt", []):
        if o.get("typ") != "dosa" or o.get("bef") or o.get("dold"):
            continue
        pa = max((d["antal"] for d in delar if _avstand_till_linje((o["x"], o["y"]), d["pts"])
                  < (r + tjockis_bredd_mm(d["antal"]) / 2.0 + DOSA_TJOCKIS_LUFT_MM) * skala), default=0)
        if pa:
            ut.append(f"Dosa på tjockisen: {o.get('id') or 'kopplingsdosa'} vid ({round(o['x'])}; {round(o['y'])}) ligger på en "
                      f"tjockis med {pa} ledningar. Tjockisen har bara matningar: flytta dosan bredvid den.")
    return ut


def gren_i_tjockis_varningar(pl, led=None):
    """En gren (sträcka som inte
    går ur centralen) i en egen dragning som ligger ovanpå en matare i samma sträckning läses som en del av tjockisen. En varning per grupp."""
    egna = (pl.get("meta") or {}).get("dragning") or {}
    if not egna:
        return []
    led = gruppledningar(pl) if led is None else led

    def raka(lin):
        for a, b in zip(lin, lin[1:]):
            for i in (0, 1):          # i = den koordinat som är gemensam: 0 lodrät, 1 vågrät
                if abs(a[i] - b[i]) < 0.5 and abs(a[1 - i] - b[1 - i]) >= 0.5:
                    yield i, round(a[i]), min(a[1 - i], b[1 - i]), max(a[1 - i], b[1 - i])

    matare = [r for g, rad in led.items() for lin in _matare(rad)[0] for r in raka(lin)]
    v = []
    for g in egna:
        for lin in _matare(led.get(g) or {"seg": []})[1] if led.get(g) else []:
            traff = next(((i, k, max(lo, mlo)) for i, k, lo, hi in raka(lin) for mi, mk, mlo, mhi in matare
                          if i == mi and abs(k - mk) <= 1 and min(hi, mhi) - max(lo, mlo) > GREN_PA_MATARE_MM), None)
            if traff:
                i, k, start = traff
                x, y = (k, start) if i == 0 else (start, k)
                v.append(f"Dragning {g}: en gren ligger ovanpå en kabel ur centralen vid {round(x)}, {round(y)} och ser ut att gå in i tjockisen. Flytta grenen.")
                break
    return v


def _kedjor(pl):
    """Gruppernas ordning: från gruppens central (grupp_central), närmaste granne bland gruppens apparater (mätt mitt till mitt).
    {grupp: {"start": (x, y), "anslutning": ((x, y), (dx, dy) eller None), "noder": [objekt i kedjans ordning]}}. start är
    centralens mitt (längdmåttet mitt till mitt); anslutning är centralens kabelanslutning (_centralstart), där ledningen ritas
    från när den dras längs väggar. Tom utan central."""
    if not _enlinje_centralobjekt(pl):       # en befintlig central matar nya grupper
        return {}
    karta, s = _symbolkarta(), _rits(pl)
    ansl = {}
    ut = {}
    for g in sorted({o.get("grupp") for o in pl["objekt"] if o.get("grupp") and not o.get("bef")}):
        rest = [o for o in pl["objekt"]
                if o.get("grupp") == g and not o.get("bef") and o["typ"] not in ENLINJE_TYPER + ("kabelstege", "markror", "armranna", "text") + tuple(KABELLINJER)]
        if not rest:
            continue
        c = grupp_central(pl, g)
        if id(c) not in ansl:
            ansl[id(c)] = _centralstart(c, karta, s)
        egen = _egen_kedja(pl, ((pl.get("meta") or {}).get("dragning") or {}).get(g), c)
        if egen:
            ut[g] = {**egen, "start": (c["x"], c["y"]), "anslutning": ansl[id(c)], "central": c}
            continue
        ordning = ((pl.get("meta") or {}).get("kabel_ordning") or {}).get(g) or []
        plats = {u: i for i, u in enumerate(ordning)}
        # bundna apparater ligger kvar i sin ordning, även flyttade: en flytt får inte byta namn på en kabel. Nya läggs sist.
        noder = sorted((o for o in rest if o.get("uid") in plats), key=lambda o: plats[o["uid"]])
        rest = [o for o in rest if o.get("uid") not in plats]
        cur = (noder[-1]["x"], noder[-1]["y"]) if noder else (c["x"], c["y"])
        while rest:
            i = min(range(len(rest)), key=lambda j: abs(rest[j]["x"] - cur[0]) + abs(rest[j]["y"] - cur[1]))
            n = rest.pop(i)
            noder.append(n)
            cur = (n["x"], n["y"])
        ut[g] = {"start": (c["x"], c["y"]), "anslutning": ansl[id(c)], "noder": noder, "central": c}
    return ut


ENLINJE_TYPER = ("central", "ucentral")


def _enlinje_centralobjekt(pl):
    """Centralsymbolerna i planen (central, undercentral) i planens ordning."""
    return [o for o in pl.get("objekt", []) if o.get("typ") in ENLINJE_TYPER]


def _standardcentral(pl):
    """Centralen som tar en grupp som inte har valt någon: den första centralen, annars den första undercentralen."""
    alla = _enlinje_centralobjekt(pl)
    return next((o for o in alla if o["typ"] == "central"), alla[0] if alla else None)


def grupp_central(pl, g):
    """Centralen gruppen hör till: den grupper[g].central (centralens id) anger; annars standardcentralen. Pekar valet på en central som
    inte finns (borttagen) gäller standardcentralen, och varningarna säger det. None när planen saknar centralsymbol."""
    id_ = str((pl.get("grupper", {}).get(g) or {}).get("central", "")).strip()
    if id_:
        for o in _enlinje_centralobjekt(pl):
            if o.get("id") == id_:
                return o
    return _standardcentral(pl)


def _ledning_via(o):
    """Punkterna [[x, y], ...] (mm) som ledningen in till objektet ska passera, i ordning från föregående apparat, ur objektets fält
    ledning_via. Tom lista när fältet saknas eller inte är en lista med punkter."""
    ut = []
    for v in (o.get("ledning_via") or []):
        try:
            if len(v) == 2:
                ut.append((float(v[0]), float(v[1])))
        except (TypeError, ValueError):
            return []
    return ut


def _dra_via(router, fore, via, p, axel, undan, matare, bel, rum_n):
    """Ledningen från fore (punkt, riktning) till p genom punkterna via, en sträcka per delmål. Riktningen ut ur varje punkt är
    den sträckan kom in med, så att ledningen går förbi i stället för att vända. Rummet gäller bara sista sträckan."""
    pts, cur, ta = [], list(fore[0]), fore[1]
    for mal, tb, rum in [(list(v), None, "") for v in via] + [(list(p), axel, rum_n)]:
        led = router.dra(cur, mal, ta, tb, undan, matare=matare, belysning=bel, rum=rum)
        pts = list(led) if not pts else pts + led[1:]
        cur = mal
        ta = (led[-1][0] - led[-2][0], led[-1][1] - led[-2][1]) if len(led) > 1 else None
    return _enkel(pts)


def _ritlinjer(k, karta, s, router=None):
    """Gruppens ledningar som ritas: (ben, grenar). Ett ben är en ledning mellan två apparater, en punktlista med vinkelräta
    sträckor.  Sista uttaget (en ledning) får ledningen rakt in i ryggens mitt. Uttag mitt i kedjan (två ledningar):
    ledningen går ut och in, inte förbi.  Sträckan förbi ryggen utelämnas.
    Är ledningen för kort eller inte längs väggen vid uttaget går den rakt in i ryggens mitt. Övrigt ansluts i mitten som tidigare."""
    punkter = []
    for o in k["noder"]:
        r = _ryggfast(o, karta, s)
        punkter.append((r[1], r[3], r) if r else ([o["x"], o["y"]], None, None))
    ben, fore = [], ((list(k["anslutning"][0]), k["anslutning"][1]) if router and k.get("anslutning") else (list(k["start"]), None))
    for n, (p, axel, r) in enumerate(punkter):
        if router:
            # centralen är ett hinder för ledningen som ritas från dess kant (den får inte gå rakt genom skåpet); utan kant fri
            undan = {id(k["noder"][n])} | ({id(k["noder"][n - 1])} if n else {id(k["central"])} if k.get("central") and not k.get("anslutning") else set())
            bel = all(o["typ"] in BELYSNING_NORMAL + BELYSNING_NOD + BELYSNING_LEDNING for o in k["noder"])
            rum_n = router.rum_av(k["noder"][n]["x"], k["noder"][n]["y"])
            leg = None
            if n == 0 and k.get("anslutning") and k["anslutning"][1] and router.nat:
                leg = router.dra_matare(fore[0], p, fore[1], axel, undan, belysning=bel, rum=rum_n,
                                        fri=_central_fri(k.get("central"), k["anslutning"][1], s))
                if leg is None:
                    _STEGE_FEL["grupper"].append(k["noder"][0].get("grupp") or "?")
            if leg is None:
                via = _ledning_via(k["noder"][n])
                if via:
                    leg = _dra_via(router, fore, via, p, axel, undan, n == 0, bel, rum_n)
                else:
                    leg = router.dra(fore[0], p, fore[1], axel, undan, matare=(n == 0), belysning=bel, rum=rum_n)
        else:
            leg = _dra(fore[0], p, fore[1], axel)
        ben.append(_runt(leg, r, s) if r else leg)
        fore = (p, axel)
        if router and r and len(leg) > 1:           # nästa ledning fortsätter åt det håll den här kom, förbi uttaget
            fore = (p, (leg[-1][0] - leg[-2][0], leg[-1][1] - leg[-2][1]))
    if punkter and punkter[-1][2]:
        ben[-1] = _enkel(ben[-1] + [punkter[-1][2][0]])
    grenar = []
    for i, (p, axel, r) in enumerate(punkter[:-1]):
        if not r:
            continue
        b, tp, w, t = r
        i_, u_ = ben[i], ben[i + 1]
        sk = ANSL_SKILJ_PAPPER * s

        def sida(a):
            """+1 eller -1: åt vilket håll längs väggen ledningen kommer från / går mot a, om den löper längs väggen och är längre än
            ANSL_SKILJ_PAPPER. Annars None."""
            if a is None:
                return None
            dx, dy = a[0] - tp[0], a[1] - tp[1]
            l = math.hypot(dx, dy)
            k = dx * t[0] + dy * t[1]
            if l >= sk + 1e-6 and abs(k) >= l - 1e-6:
                return 1 if k > 0 else -1
            return None

        sin, sut = sida(i_[-2] if len(i_) > 1 else None), sida(u_[1] if len(u_) > 1 else None)
        if sin and sut and sin != sut:
            # ut och in: ledningen viker av i rät vinkel från väggstråket in i ryggen, på sidan den kommer från, och lämnar
            # uttaget på motsatt sida; ingen rak sträcka förbi ryggen
            pin = [tp[0] + t[0] * sin * sk, tp[1] + t[1] * sin * sk]
            pout = [tp[0] + t[0] * sut * sk, tp[1] + t[1] * sut * sk]
            ben[i] = i_[:-1] + [pin]
            ben[i + 1] = [pout] + u_[1:]
            grenar.append([pin, [b[0] + t[0] * sin * sk, b[1] + t[1] * sin * sk]])
            grenar.append([pout, [b[0] + t[0] * sut * sk, b[1] + t[1] * sut * sk]])
        else:
            grenar.append([tp, b])
    return ben, grenar


def _meta_for_dragning(pl):
    """Metan som dragningen beror på: allt utom handlingarna. En bockning i panelen Handlingar ska inte räkna om ledningarna."""
    return {k: v for k, v in (pl.get("meta") or {}).items() if k != "handlingar"}


def _dragningsnyckel(pl, s):
    """Cachenyckeln för gruppledningar: det dragningen läser och inget annat.  Symbolfilens och apparatmontagets tidsstämpel (_symbolkarta) ingår: en ändrad
    symbol kan flytta ledningens anslutning. Allt annat på objekten och hela metan (utom handlingarna) ingår som förut."""
    def rent(lista):
        return None if lista is None else [{k: v for k, v in o.items() if k != "anm"} for o in lista if o.get("typ") != "text"]
    _symbolkarta()
    return json.dumps([rent(pl.get("objekt")), rent(pl.get("_objekt_alla")), _meta_for_dragning(pl), s, _SYMKARTA.get("m")], sort_keys=True)


def gruppledningar(pl):
    """Schematiska gruppledningar, efter MagiCADs 'circuit wiring' med ortogonal dragning.
    Per grupp: från första centralen, närmaste-granne-kedja genom gruppens apparater, vinkelrät dragning.
    Ingen dragningsväg: ritas bara för att visa vad som hör ihop. Anslutningen till uttagen följer ritreglerna i `_ritlinjer`.
    Returnerar {grupp: {"seg": [ben], "grenar": [gren], "ledare": [märke], "langd_mm": heltal}}. Längden är vinkelrät sträcka i plan mellan
    apparaternas mitt, utan höjd och utan hänsyn till kabelstegar, och påverkas inte av hur ledningen ansluts."""
    s, karta = _rits(pl), _symbolkarta()
    nyckel = None
    if strak_pa(pl):
        try:
            nyckel = (_dragningsnyckel(pl, s), BAKGRUND_FIL.stat().st_mtime)
        except Exception:
            nyckel = None
        if nyckel and _GL_CACHE.get("n") == nyckel:
            _ROUTER_FEL["fel"] = None      # bara ett resultat som byggts med fungerande rutnät läggs i cachen
            _STEGE_FEL["grupper"] = list(_GL_CACHE.get("s", []))
            return _ledare_per_grupp(pl, copy.deepcopy(_GL_CACHE["v"]), s)
    router = _router(pl, s)
    _STEGE_FEL["grupper"] = []
    ut = {}
    kedjor = _kedjor(pl)
    for g, k in kedjor.items():
        if k.get("egen"):
            ben, grenar, ledare, langd = _egna_linjer(k, karta, s)
            ut[g] = {"seg": ben, "grenar": grenar, "ledare": ledare, "langd_mm": round(langd),
                     "andar": [(d["fran"], d["till"]) for d in k["stracka"]],
                     "matare": [i for i, a in enumerate(k["fran"]) if a is k["central"]]}
            continue
        langd, cur = 0, k["start"]
        for o in k["noder"]:
            langd += abs(o["x"] - cur[0]) + abs(o["y"] - cur[1])
            cur = (o["x"], o["y"])
        ben, grenar = _ritlinjer(k, karta, s, router)
        ut[g] = {"seg": ben, "grenar": grenar, "langd_mm": round(langd)}
    _raka_ut_noder(ut, kedjor, pl, karta, s)
    if nyckel and router:
        _GL_CACHE["n"], _GL_CACHE["v"], _GL_CACHE["s"] = nyckel, copy.deepcopy(ut), list(_STEGE_FEL["grupper"])
    return _ledare_per_grupp(pl, ut, s)


_GL_CACHE = {}
_VAGG_CACHE = {}
_KS_VAGG_CACHE = {}


def strak_pa(pl):
    """Dras ledningarna längs väggar (förslag till installationsstråk)? Standard ja; meta.strak = false ger den gamla dragningen."""
    return pl.get("meta", {}).get("strak", True) is not False


def _fotavtryck():
    """Symboler med en rektangel som är större än routerns vanliga hindersruta: {typ: (halv x, halv y)} i papperets mm. Idag
    centralen: en ledning från dess kant får inte gå rakt genom skåpet."""
    rek = [g for g in (_symbolkarta().get("central") or {}).get("geom", []) if g[0] == "r"]
    return {"central": (abs(rek[0][3]) / 2.0, abs(rek[0][4]) / 2.0)} if rek else {}


def _router(pl, s):
    """Dragningsrutnät ur bakgrunden, eller None när det inte går att bygga (då dras ledningarna som tidigare, utan stråk).
    Varför det inte gick sparas i _ROUTER_FEL och nämns i varningar(): annars byter ritningen dragning utan att någon ser det."""
    _ROUTER_FEL["fel"] = None
    if not strak_pa(pl):
        return None
    try:
        bak = las_bakgrund()
        m = BAKGRUND_FIL.stat().st_mtime
        if _VAGG_CACHE.get("m") != m:
            _VAGG_CACHE["m"], _VAGG_CACHE["v"] = m, strak.vaggar(bak.get("figurer", []))
        H, V = _VAGG_CACHE["v"]
        return strak.Router(pl.get("objekt", []), H, V, bak["visa"], s, pl.get("_objekt_alla", pl.get("objekt", [])),
                            rum=(pl.get("meta") or {}).get("rum"), fotavtryck=_fotavtryck(),
                            matare_pa_stegar=(pl.get("meta") or {}).get("matare_pa_stegar", True) is not False,
                            grann=(pl.get("meta") or {}).get("grannvagg"))
    except Exception as e:
        _ROUTER_FEL["fel"] = f"{type(e).__name__}: {e}"
        return None


def _matarindex(r):
    return set(r.get("matare") or [0])


def _matare(r):
    """(matare, övriga sträckor) för en grupps ledningar."""
    ix = _matarindex(r)
    return [sg for i, sg in enumerate(r["seg"]) if i in ix], [sg for i, sg in enumerate(r["seg"]) if i not in ix]


def tjockisar(pl, led=None):
    """Gruppledningarna sammanslagna där de löper i samma sträckning ("tjockis"): en rät sträcka där flera grupper
    ligger över varandra blir EN linje med antal och gruppnamn. Returnerar [{"pts": [[x,y],[x,y]], "grupper": [...],
    "antal": n}] i plan, i verkliga mm. Bara geometri: kabelns elektriska parallellkoppling (n kablar per fas) är en annan sak
    och anges i kabelberäkningen. Längder i materialförteckningen räknas fortfarande per grupp. Grenarna in mot uttagen
    slås inte ihop (se ledningsdelar)."""
    led = gruppledningar(pl) if led is None else led
    rader = {}          # ("h", y) / ("v", x) -> [(lo, hi, grupp)]
    sneda = {}          # sneda bitar (egen dragning in i en dosa) slås bara ihop med exakt samma bit
    for g, r in led.items():
        for i, lin in ((i, sg) for i, sg in enumerate(r["seg"]) if i in _matarindex(r)):   # bara matare (från centralen); övrigt är lösa (ledningsdelar)
            for a, b in zip(lin, lin[1:]):
                if round(a[0], 1) == round(b[0], 1) and round(a[1], 1) == round(b[1], 1):
                    continue
                if round(a[1], 1) == round(b[1], 1):
                    rader.setdefault(("h", round(a[1], 1)), []).append((min(a[0], b[0]), max(a[0], b[0]), g, i))
                elif round(a[0], 1) == round(b[0], 1):
                    rader.setdefault(("v", round(a[0], 1)), []).append((min(a[1], b[1]), max(a[1], b[1]), g, i))
                else:
                    sneda.setdefault(tuple(sorted([(round(a[0], 1), round(a[1], 1)), (round(b[0], 1), round(b[1], 1))])), set()).add((g, i))
    ut = []
    for (a, b), ks in sorted(sneda.items()):
        gs = sorted({g for g, _ in ks}, key=_nat)
        ut.append({"pts": [list(a), list(b)], "grupper": gs, "antal": len(gs), "kablar": sorted(ks)})
    for (rikt, k), iv in sorted(rader.items()):
        brytpunkter = sorted({v for lo, hi, _, _ in iv for v in (lo, hi)})
        delar = []      # elementära intervall: (u, v, grupper)
        for u, v in zip(brytpunkter, brytpunkter[1:]):
            har = {(g, i) for lo, hi, g, i in iv if lo <= u + 1e-6 and hi >= v - 1e-6}
            gs = tuple(sorted({g for g, _ in har}, key=_nat))
            if gs:
                if delar and delar[-1][2] == gs and abs(delar[-1][1] - u) < 1e-6:
                    delar[-1] = (delar[-1][0], v, gs, delar[-1][3] | har)
                else:
                    delar.append((u, v, gs, har))
        for u, v, gs, har in delar:
            pts = [[u, k], [v, k]] if rikt == "h" else [[k, u], [k, v]]
            ut.append({"pts": pts, "grupper": list(gs), "antal": len(gs), "kablar": sorted(har)})
    return ut


def tjockis_pa(pl):
    """Slås sammanlagda ledningar på? Standard ja; meta.tjockis = false ger de enskilda gruppledningarna."""
    return pl.get("meta", {}).get("tjockis", True) is not False


KS_KALLAR_ANTAL = 5
KS_TACKT_MARGINAL_MM = 150     # luft utanför stegens kant där en kabel räknas som ligga på stegen
KS_MIN_LANGD_MM = 1000         # en otäckt sträcka kortare än så föreslås ingen stege för (en tjockis som bara korsar stegens kant)
KS_FORSLAG_REGEL = "KABLAR"    # regel-nyckeln på förslagsstegen; forslag_el.py byter bara ut objekt med sina egna regler
KS_AND_GLAPP_MM = 50
KS_AND_HAMTA_MM = 300          # en vägg längre bort än så framför änden dras ingen ände mot: den är inte stegens vägg
KS_AND_ATER_MM = 150
KS_UNDANTAG_RUMTYPER = ("KOK", "BOSTADSRUM", "MATPLATS", "BAD", "RWC", "TVATT", "BOSTAD")


def ks_kallar_antal(pl):
    """Antal kablar över varandra som kallar på en kabelstege: meta.ks_kallar_antal (minst 2) eller KS_KALLAR_ANTAL."""
    try:
        return max(2, int(float((pl.get("meta") or {}).get("ks_kallar_antal") or KS_KALLAR_ANTAL)))
    except (TypeError, ValueError):
        return KS_KALLAR_ANTAL


def _ks_rutor(pl):
    """Stegarnas täckta rutor [(x0, y0, x1, y1, halv bredd)] i mm: varje sträcka vidgad med halva bredden och KS_TACKT_MARGINAL_MM.
    Lodräta stegar (i snitt) och stegar utan två punkter täcker ingenting i planen."""
    rutor = []
    for o in pl.get("objekt", []):
        p = o.get("pts") or []
        if o.get("typ") != "kabelstege" or o.get("lodrat") or len(p) < 2:
            continue
        try:
            halv = float(o.get("bredd") or 0) / 2.0
        except (TypeError, ValueError):
            halv = 0.0
        for a, b in zip(p, p[1:]):
            m = halv + KS_TACKT_MARGINAL_MM
            rutor.append((min(a[0], b[0]) - m, min(a[1], b[1]) - m, max(a[0], b[0]) + m, max(a[1], b[1]) + m, halv))
    return rutor


def _ks_undantag_rutor(pl):
    """Flaggan "bostadsutrymme": true på rummet, eller en klasskod som rumschecklistor.json kopplar till en rumstyp
    i KS_UNDANTAG_RUMTYPER."""
    kod = _rumtyper()[1]
    rutor = []
    for r in (pl.get("meta") or {}).get("rum") or []:
        try:
            x0, y0, x1, y1 = (float(v) for v in r["kontur"])
        except (KeyError, TypeError, ValueError):
            continue
        if r.get("bostadsutrymme") is True or kod.get(str(r.get("klasskod") or "")) in KS_UNDANTAG_RUMTYPER:
            rutor.append((min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1), 0.0))
    return rutor


def _ks_otackt(d, rutor):
    """Delar av en tjockissträcka d (vågrät eller lodrät) som ingen stegruta täcker: [(lo, hi)] längs sträckans axel."""
    (x0, y0), (x1, y1) = d["pts"]
    vagrat = abs(y0 - y1) < 1e-6
    lo, hi = (min(x0, x1), max(x0, x1)) if vagrat else (min(y0, y1), max(y0, y1))
    k = y0 if vagrat else x0
    tackt = []
    for rx0, ry0, rx1, ry1, _ in rutor:
        if vagrat and ry0 <= k <= ry1:
            tackt.append((max(lo, rx0), min(hi, rx1)))
        elif not vagrat and rx0 <= k <= rx1:
            tackt.append((max(lo, ry0), min(hi, ry1)))
    ut, cur = [], lo
    for a, b in sorted(t for t in tackt if t[1] > t[0]):
        if a > cur + 1e-6:
            ut.append((cur, a))
        cur = max(cur, b)
    if hi > cur + 1e-6:
        ut.append((cur, hi))
    return [(a, b) for a, b in ut if b - a > 1e-6]


def _ks_avstand(p, rutor):
    """Avstånd i mm från punkten p till närmaste stegs kant (rutan minus KS_TACKT_MARGINAL_MM), 0 inne på stegen."""
    best = None
    for rx0, ry0, rx1, ry1, _halv in rutor:
        m = rx0 + KS_TACKT_MARGINAL_MM, ry0 + KS_TACKT_MARGINAL_MM, rx1 - KS_TACKT_MARGINAL_MM, ry1 - KS_TACKT_MARGINAL_MM      # stegens egen kant
        dx = max(m[0] - p[0], 0, p[0] - m[2])
        dy = max(m[1] - p[1], 0, p[1] - m[3])
        d = math.hypot(dx, dy)
        best = d if best is None or d < best else best
    return best


def _ks_stigar(kanter):
    """Kanter [(a, b, antal, grupper)] med lika ändpunkter till vägar: varje väg går mellan två ändpunkter eller grenpunkter (nod med
    en eller minst tre kanter). Returnerar [(punkter, antal högst, grupper)], kollinjära mellanpunkter borttagna."""
    nod = {}
    for i, (a, b, *_r) in enumerate(kanter):
        for p in (a, b):
            nod.setdefault(p, []).append(i)
    tagen, vagar = set(), []

    def gaa(start, i):
        pts, g, ant, nu, e = [start], set(), 0, start, i
        while True:
            tagen.add(e)
            a, b, antal, grupper = kanter[e]
            nxt = b if a == nu else a
            pts.append(nxt)
            g |= set(grupper)
            ant = max(ant, antal)
            nu = nxt
            kvar = [j for j in nod[nu] if j not in tagen]
            if len(nod[nu]) != 2 or not kvar:
                break
            e = kvar[0]
        ut = [pts[0]]
        for q in pts[1:]:
            if len(ut) >= 2 and ((ut[-1][0] == ut[-2][0] == q[0]) or (ut[-1][1] == ut[-2][1] == q[1])):
                ut[-1] = q
            else:
                ut.append(q)
        vagar.append((ut, ant, sorted(g, key=_nat)))

    for p, es in sorted(nod.items()):
        if len(es) != 2:
            for e in es:
                if e not in tagen:
                    gaa(p, e)
    for i, (a, *_r) in enumerate(kanter):             # en sluten slinga har inga ändpunkter
        if i not in tagen:
            gaa(a, i)
    return vagar


def kabelstege_kompis(pl, tj=None, vaggar=None):
    """Sträckor där matarkablarna kallar på en kabelstege men ingen finns: [{"pts", "antal", "grupper", "langd_mm", "narmaste_mm",
    "bredd", "forslag"}]. antal är högsta antalet kablar över varandra på sträckan (tjockis), langd_mm sträckans längd i plan,
    narmaste_mm avståndet till närmaste stegs kant (None utan stegar), bredd projektets standardbredd (fyllnadsgraden är inte
    räknad) och forslag stegobjektet som kan läggas in (forslag: True, regel KS_FORSLAG_REGEL). Ändarna dras till KS_AND_GLAPP_MM från en vägg i
    bakgrundens väggskikt (stege_andar_mot_vagg). Bara nya matarkablar: tjockisarna räknar
    gruppledningarna, inte befintliga. Sträckor inom bostadsutrymmen räknas inte (KS_UNDANTAG_RUMTYPER). Ändrar inte planen."""
    if not tjockis_pa(pl):
        return []
    tj = tjockisar(pl) if tj is None else tj
    n = ks_kallar_antal(pl)
    rutor = _ks_rutor(pl)
    undantag = _ks_undantag_rutor(pl)                  # bostadsutrymmen: täcker sträckan men är ingen stege (räknas inte i avståndet nedan)
    kanter = []
    for d in tj:
        if d["antal"] < n:
            continue
        (x0, y0), (x1, y1) = d["pts"]
        vagrat = abs(y0 - y1) < 1e-6
        for lo, hi in _ks_otackt(d, rutor + undantag):
            a, b = ((round(lo), round(y0)), (round(hi), round(y0))) if vagrat else ((round(x0), round(lo)), (round(x0), round(hi)))
            if a != b:
                kanter.append((a, b, d["antal"], d["grupper"]))
    try:
        bredd = int(float((pl.get("meta") or {}).get("ks_standard_bredd") or KS_STANDARD_BREDD))
    except (TypeError, ValueError):
        bredd = KS_STANDARD_BREDD
    ut = []
    H, V = _ks_vaggar(pl) if vaggar is None else vaggar
    for pts, antal, grupper in _ks_stigar(kanter):
        pts = stege_andar_mot_vagg(pts, H, V)
        langd = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in zip(pts, pts[1:]))
        if langd < KS_MIN_LANGD_MM:
            continue
        prov = [(a[0] + (b[0] - a[0]) * t / 4.0, a[1] + (b[1] - a[1]) * t / 4.0) for a, b in zip(pts, pts[1:]) for t in range(5)]
        avst = _ks_avstand_min(prov, rutor)
        ut.append({"pts": [list(p) for p in pts], "antal": antal, "grupper": grupper, "langd_mm": round(langd),
                   "narmaste_mm": None if avst is None else round(avst), "bredd": bredd,
                   "forslag": {"typ": "kabelstege", "pts": [list(p) for p in pts], "bredd": bredd, "text": "", "forslag": True,
                               "regel": KS_FORSLAG_REGEL}})
    return sorted(ut, key=lambda r: (-r["antal"], -r["langd_mm"], r["pts"][0]))


def stege_andar_mot_vagg(pts, H, V, glapp=KS_AND_GLAPP_MM, hamta=KS_AND_HAMTA_MM, ater=KS_AND_ATER_MM):
    """H och V som från strak.vaggar: [(y, x0, x1)] och [(x, y0, y1)]. Bara en vägg som ändens mittlinje träffar och som ligger högst hamta mm
    framför änden räknas; finns ingen framför flyttas änden tillbaka från en vägg som den gått högst ater mm förbi. Sneda ändsträckor och
    ändar utan vägg lämnas. Ändrar inte pts."""
    ut = [[p[0], p[1]] for p in pts]
    if len(ut) < 2:
        return ut
    for i, j in ((0, 1), (len(ut) - 1, len(ut) - 2)):
        p, q = ut[i], ut[j]
        dx, dy = p[0] - q[0], p[1] - q[1]
        if (abs(dx) > 0.5) == (abs(dy) > 0.5):         # snett eller ingen sträcka alls
            continue
        ax = 0 if abs(dx) > 0.5 else 1
        d = 1 if (dx if ax == 0 else dy) > 0 else -1
        tvar = p[1 - ax]
        t_vagg = [(lage - p[ax]) * d for lage, lo, hi in (V if ax == 0 else H) if lo - 1 <= tvar <= hi + 1]
        fram = [t for t in t_vagg if 0 <= t <= hamta]
        bak = [t for t in t_vagg if -ater <= t < 0]
        t = min(fram) if fram else max(bak) if bak else None
        if t is None:
            continue
        ny = p[ax] + d * (t - glapp)
        if (ny - q[ax]) * d <= 0:                         # änden skulle hamna bakom sträckans början
            continue
        ut[i][ax] = round(ny)
    return ut


def _ks_vaggar(pl):
    """Bakgrundens väggar (figurtypen vagg): ([(y, x0, x1)], [(x, y0, y1)]). Tunna linjer som möbler och kantstenar är inte väggar och
    drar ingen stegände till sig. ([], []) när dragningen längs väggar är avstängd eller bakgrunden inte går att läsa."""
    if not strak_pa(pl):
        return [], []
    try:
        if not BAKGRUND_FIL.is_file():
            return [], []
        m = BAKGRUND_FIL.stat().st_mtime
        if _KS_VAGG_CACHE.get("m") != m:
            figurer = json.loads(BAKGRUND_FIL.read_text(encoding="utf-8")).get("figurer", [])
            _KS_VAGG_CACHE["m"], _KS_VAGG_CACHE["v"] = m, strak.vaggar([f for f in figurer if f.get("k") == "vagg"])
        return _KS_VAGG_CACHE["v"]
    except (OSError, ValueError, AttributeError):
        return [], []


def _ks_avstand_min(prov, rutor):
    """Minsta avstånd i mm från någon av punkterna till närmaste stegs kant, eller None utan stegar."""
    v = [d for d in (_ks_avstand(p, rutor) for p in prov) if d is not None]
    return min(v) if v else None


def kabelstege_kompis_text(r, pl):
    """En mening om en sträcka som kallar på stege: tal och enhet, ingen värdering."""
    m = lambda mm: _sv(f"{mm / 1000.0:.1f}")
    nm = r["narmaste_mm"]
    narm = ("ingen stege finns i planen" if nm is None
            else f"närmaste kabelstege {nm} mm bort" if nm < 1000 else f"närmaste kabelstege {m(nm)} m bort")
    g = r["grupper"]
    grp = ", ".join(g) if len(g) <= 6 else f"{len(g)} grupper berörda"
    return (f"Kablar utan kabelstege: {r['antal']} kablar över varandra ({grp}) på {m(r['langd_mm'])} m; {narm} "
            f"(kallar vid {ks_kallar_antal(pl)} kablar)")


def _slingsegment(pl, s):
    """"""
    karta, ut = _symbolkarta(), []
    for o in pl.get("objekt", []):
        sym = karta.get(o.get("typ"))
        if not sym or not sym.get("yta_slinga") or not o.get("yta") or o.get("dold"):
            continue
        g = objektsymbol(sym, o, s)
        ut += [((p[1], p[2]), (p[3], p[4]), 0.0) for p in symbol_prim(g, float(o["x"]), float(o["y"]), o.get("rot", 0), planskala(g, s))
               if p[0] == "l"]
    return ut


RUTNAT_CELL_MM = 1500.0      # cellstorlek i rutnätsindexet, mm i planen: ungefär en lägenhets rum, så att en ledning rör få celler


def _rutnat(lador, cell=RUTNAT_CELL_MM):
    """Rutnätsindex över lådor [(x0, y0, x1, y1)]: {(cx, cy): [lådans index i stigande ordning]} för varje cell som en låda rör. Gränserna tas med
    min och max, så att en låda med omvända hörn inte faller ur. Ett förfilter: det ger alla lådor vars omskrivande rektangel
    kan beröra en annan, och beräkningen som följer prövar dem som förut, så att utdata blir densamma som när alla prövades."""
    idx = {}
    for i, (x0, y0, x1, y1) in enumerate(lador):
        for gx in range(int((min(x0, x1) - 1e-6) // cell), int((max(x0, x1) + 1e-6) // cell) + 1):
            for gy in range(int((min(y0, y1) - 1e-6) // cell), int((max(y0, y1) + 1e-6) // cell) + 1):
                idx.setdefault((gx, gy), []).append(i)
    return idx


def _rutnat_kand(idx, x0, y0, x1, y1, cell=RUTNAT_CELL_MM):
    """Index (sorterade, utan dubbletter) för lådorna i idx som delar en cell med rektangeln x0,y0 - x1,y1."""
    kand = set()
    for gx in range(int((min(x0, x1) - 1e-6) // cell), int((max(x0, x1) + 1e-6) // cell) + 1):
        for gy in range(int((min(y0, y1) - 1e-6) // cell), int((max(y0, y1) + 1e-6) // cell) + 1):
            kand.update(idx.get((gx, gy), ()))
    return sorted(kand)


def _glapp(delar, s, hinder=(), ryggar=()):
    """Glapp i en enkel ledning där den korsar något, så att man ser att den går förbi och inte ansluter.
    Två enkla ledningar: den lodräta får GLAPP_PAPPER mm på papperet (alltid den lodräta, så att man kan följa en ledning över
    korsningen).  En tjockis klipps aldrig. Ledningar som möts i en ände eller en
    knutpunkt, och sträckor som löper i samma linje, får inget glapp. Delar som delas får "hel" (den ursprungliga punktlistan) och
    "forst" (sant för första biten), så att texten sätts en gång."""
    g = GLAPP_PAPPER * s
    kant = 0.005 * s + 1e-6            # en ledning som slutar i korsningspunkten räknas inte som genomgående

    def union(iv):
        ut = []
        for lo, hi in sorted(iv):
            if ut and lo <= ut[-1][1] + 1e-6:
                ut[-1][1] = max(ut[-1][1], hi)
            else:
                ut.append([lo, hi])
        return ut

    H, V, TH, TV = {}, {}, [], []      # enkla ledningar per linje; tjocka hinder som (linje, lo, hi, glappets bredd)
    alla = [(a, b, tjockis_bredd_mm(d["antal"]) * s if d.get("antal", 1) > 1 else None) for d in delar for a, b in zip(d["pts"], d["pts"][1:])]
    for a, b, bredd in alla + [(a, b, w) for a, b, w in hinder]:
        vag = abs(a[1] - b[1]) < 1e-6 and abs(a[0] - b[0]) > 1e-6
        lod = abs(a[0] - b[0]) < 1e-6 and abs(a[1] - b[1]) > 1e-6
        if not (vag or lod):
            continue
        i = 0 if vag else 1
        linje, lo, hi = a[1 - i], min(a[i], b[i]), max(a[i], b[i])
        if bredd is None:
            (H if vag else V).setdefault(round(linje, 1), []).append((lo, hi))
        else:
            (TH if vag else TV).append((linje, lo, hi, max(g, bredd + 2 * GLAPP_FRITT_PAPPER * s) if bredd else g))
    H = {k: union(v) for k, v in H.items()}
    V = {k: union(v) for k, v in V.items()}

    def inne(iv, p):
        return any(lo + kant < p < hi - kant for lo, hi in iv)

    def snett(a, b):
        return abs(a[0] - b[0]) > 1e-6 and abs(a[1] - b[1]) > 1e-6

    sneda = [(i, j, a, b, bredd) for i, (a, b, bredd, j) in enumerate(
        (a, b, tjockis_bredd_mm(d["antal"]) * s if d.get("antal", 1) > 1 else None, j) for j, d in enumerate(delar) for a, b in zip(d["pts"], d["pts"][1:]))]
    alla_bitar = sneda + [(len(sneda) + n, None, a, b, w) for n, (a, b, w) in enumerate(hinder)]
    bit_rutnat = _rutnat([(c[0], c[1], e[0], e[1]) for _, _, c, e, _ in alla_bitar])

    def korsningar(nr, a, b, bara_tjocka=False):
        """[(läge 0..1 längs a-b, glappets bredd)] där biten a-b korsar en annan bit. En sned ledning viker för en rak; av två sneda
        får den senare glappet. Ändar som möts räknas inte."""
        L = math.dist(a, b)
        ut = []
        for n, _, c, e, bredd in (alla_bitar[i] for i in _rutnat_kand(bit_rutnat, a[0], a[1], b[0], b[1])):
            if n == nr or (bara_tjocka and not (bredd and snett(c, e))):
                continue
            if not bara_tjocka and not bredd and snett(c, e) and n > nr:
                continue
            M = math.dist(c, e)
            det = (b[0] - a[0]) * (e[1] - c[1]) - (b[1] - a[1]) * (e[0] - c[0])
            if L < 1e-6 or M < 1e-6 or abs(det) < 1e-6 * L * M:
                continue
            u = ((c[0] - a[0]) * (e[1] - c[1]) - (c[1] - a[1]) * (e[0] - c[0])) / det
            v = ((c[0] - a[0]) * (b[1] - a[1]) - (c[1] - a[1]) * (b[0] - a[0])) / det
            if kant / L < u < 1 - kant / L and kant / M < v < 1 - kant / M:
                sin = abs(det) / (L * M)
                ut.append((u, (max(g, bredd + 2 * GLAPP_FRITT_PAPPER * s) if bredd else g) / max(sin, 0.5)))
        return ut

    nara, flytt = GLAPP_NARA_ANDE_PAPPER * s, set()
    for d in delar:
        if d.get("antal", 1) != 1:
            continue
        andar = [q for q in (d["pts"][0], d["pts"][-1]) if any(math.dist(q, r) <= (ANSL_SKILJ_PAPPER + 0.2) * s for r in ryggar)]
        if not andar:
            continue
        for a, b in zip(d["pts"], d["pts"][1:]):
            if abs(a[0] - b[0]) > 1e-6 or abs(a[1] - b[1]) < 1e-6:
                continue
            for y, iv in H.items():
                if min(a[1], b[1]) + kant < y < max(a[1], b[1]) - kant and inne(iv, a[0]) \
                        and any(math.hypot(q[0] - a[0], q[1] - y) <= nara for q in andar):
                    flytt.add((round(a[0], 1), y))
    rata = {True: {}, False: {}}                          # enkla ledningars raka bitar: vågrätt? -> {linje: [(lo, hi)]}
    for a, b, bredd in alla:
        for vag in (True, False):
            i = 0 if vag else 1
            if bredd is None and abs(a[1 - i] - b[1 - i]) < 1e-6 and abs(a[i] - b[i]) > 1e-6:
                rata[vag].setdefault(round(a[1 - i], 1), []).append((min(a[i], b[i]), max(a[i], b[i])))

    def plats(vag, linje, q):
        return any(lo + g / 2 < q < hi - g / 2 for lo, hi in rata[vag].get(round(linje, 1), []))

    trangt = set()                                        # ingen av ledningarna har plats för ett helt glapp
    for x, iv_v in V.items():
        for y, iv_h in H.items():
            if not (inne(iv_v, y) and inne(iv_h, x)):
                continue
            lod_plats, vag_plats = plats(False, x, y), plats(True, y, x)
            if (x, y) in flytt:
                if not vag_plats:
                    flytt.discard((x, y))
            elif not lod_plats and vag_plats:
                flytt.add((x, y))
            if not lod_plats and not vag_plats:
                trangt.add((x, y))
    ut = []
    nr = -1
    for d in delar:
        pts, bitar, cur = d["pts"], [], [d["pts"][0]]
        for a, b in zip(pts, pts[1:]):
            nr += 1
            vag = abs(a[1] - b[1]) < 1e-6 and abs(a[0] - b[0]) > 1e-6
            lod = abs(a[0] - b[0]) < 1e-6 and abs(a[1] - b[1]) > 1e-6
            if d.get("antal", 1) == 1:
                L = math.dist(a, b)
                sk = korsningar(nr, a, b, bara_tjocka=vag or lod) if L > 1e-6 else []
                if sk and (snett(a, b)):
                    kluster = []
                    kvar = 0.5 * s                  # minst så mycket ledning kvar på var sida: en kort sned stump kapas aldrig bort
                    for u0, u1 in sorted((u * L - bw / 2, u * L + bw / 2) for u, bw in sk if bw / 2 + kvar < u * L < L - bw / 2 - kvar):
                        if kluster and u0 <= kluster[-1][1] + kant:
                            kluster[-1][1] = max(kluster[-1][1], u1)
                        else:
                            kluster.append([u0, u1])
                    for u0, u1 in kluster:
                        cur.append([a[0] + (b[0] - a[0]) * u0 / L, a[1] + (b[1] - a[1]) * u0 / L])
                        bitar.append(cur)
                        cur = [[a[0] + (b[0] - a[0]) * u1 / L, a[1] + (b[1] - a[1]) * u1 / L]]
            if (vag or lod) and d.get("antal", 1) == 1:
                i = 0 if vag else 1                          # axeln ledningen går längs
                linje, lo, hi = a[1 - i], min(a[i], b[i]), max(a[i], b[i])
                kors = [(q, bw) for q, tlo, thi, bw in (TV if vag else TH) if tlo + kant < linje < thi - kant]
                if lod:
                    kors += [(y, g) for y, iv in H.items() if inne(V.get(round(linje, 1), []), y) and inne(iv, linje)
                             and (round(linje, 1), y) not in flytt]
                else:
                    kors += [(x, g) for x, y in flytt if abs(y - round(linje, 1)) < 0.05 and lo + kant < x < hi - kant]
                kluster = []                    # korsningar tätare än ett glapp blir ett enda glapp (annars ritas biten mellan dem bakvänt)
                korta = [(max(q - bw / 2, lo + kant), min(q + bw / 2, hi - kant)) for q, bw in kors
                         if not lo + bw / 2 < q < hi - bw / 2 and lo + kant < q < hi - kant
                         and ((round(linje, 1), q) if lod else (q, round(linje, 1))) in trangt]
                for u0, u1 in sorted([(q - bw / 2, q + bw / 2) for q, bw in kors if lo + bw / 2 < q < hi - bw / 2] + korta):
                    if kluster and u0 <= kluster[-1][1] + kant:
                        kluster[-1][1] = max(kluster[-1][1], u1)
                    else:
                        kluster.append([u0, u1])
                rikt = 1 if b[i] > a[i] else -1
                for u0, u1 in (kluster if rikt > 0 else kluster[::-1]):
                    slut, borjan = (u0, u1) if rikt > 0 else (u1, u0)
                    cur.append([slut, linje] if vag else [linje, slut])
                    bitar.append(cur)
                    cur = [[borjan, linje] if vag else [linje, borjan]]
            cur.append(b)
        bitar.append(cur)
        if len(bitar) == 1:
            ut.append(d)
        else:
            ut.extend({**d, "pts": p, "hel": pts, "forst": i == 0} for i, p in enumerate(bitar))
    return ut


UTTAG_BREDD_PAPPER = 1.65        # uttagssymbolens halva bredd längs väggen, mm på papperet
UTTAG_DJUP_PAPPER = 1.65         # från mitten bort från väggen


def _dolj(delar, pl, s):
    """Gäller lodräta och vågräta sträckor; ledningen till uttaget självt slutar i ryggstrecket och berörs inte.
    Delar som klipps får "hel" och "forst" som i _glapp."""
    karta = _symbolkarta()
    rutor = []
    for o in pl.get("objekt", []):
        if not (karta.get(o["typ"]) or {}).get("mot_vagg") or o.get("pts"):
            continue
        r = round(float(o.get("rot") or 0) / 90.0) % 4
        w, t = _RIKT_VAGG[r], _RIKT_LANGS[r]
        hörn = [(o["x"] + t[0] * UTTAG_BREDD_PAPPER * s - w[0] * UTTAG_DJUP_PAPPER * s, o["y"] + t[1] * UTTAG_BREDD_PAPPER * s - w[1] * UTTAG_DJUP_PAPPER * s),
                (o["x"] - t[0] * UTTAG_BREDD_PAPPER * s + w[0] * UTTAG_RYGG_PAPPER * s, o["y"] - t[1] * UTTAG_BREDD_PAPPER * s + w[1] * UTTAG_RYGG_PAPPER * s)]
        m = 0.05 * s
        rutor.append((min(h[0] for h in hörn) + m, max(h[0] for h in hörn) - m, min(h[1] for h in hörn) + m, max(h[1] for h in hörn) - m))
    for o in pl.get("objekt", []):
        ring = (karta.get(o["typ"]) or {}).get("ring")       # ett tal = en rund ring med den radien; [halv bredd, halv höjd] = en rektangel
        if ring and not o.get("pts"):
            if not isinstance(ring, list):
                rutor.append(("c", o["x"], o["y"], (ring - 0.05) * planskala(karta.get(o["typ"]), s)))
                continue
            hx, hy = ring
            if int(o.get("rot") or 0) % 180 == 90:
                hx, hy = hy, hx
            rutor.append((o["x"] - (hx - 0.05) * s, o["x"] + (hx - 0.05) * s, o["y"] - (hy - 0.05) * s, o["y"] + (hy - 0.05) * s))
    if not rutor:
        return delar
    ruta_rutnat = _rutnat([(r[1] - r[3], r[2] - r[3], r[1] + r[3], r[2] + r[3]) if r[0] == "c" else (r[0], r[2], r[1], r[3]) for r in rutor])
    ut = []
    for d in delar:
        pts, bitar, cur = d["pts"], [], [d["pts"][0]]
        for a, b in zip(pts, pts[1:]):
            dx, dy = b[0] - a[0], b[1] - a[1]
            dolt = []                                    # delarna av sträckan inom en ruta, som andel 0-1; gäller även sneda sträckor
            for ruta in (rutor[i] for i in _rutnat_kand(ruta_rutnat, a[0], a[1], b[0], b[1])):
                if ruta[0] == "c":      # cirkel: delen av sträckan inom radien
                    _, cx, cy, rr = ruta
                    A_, B_, C_ = dx * dx + dy * dy, 2 * (dx * (a[0] - cx) + dy * (a[1] - cy)), (a[0] - cx) ** 2 + (a[1] - cy) ** 2 - rr * rr
                    disc = B_ * B_ - 4 * A_ * C_
                    if A_ > 0 and disc > 0:
                        u_, v_ = (-B_ - math.sqrt(disc)) / (2 * A_), (-B_ + math.sqrt(disc)) / (2 * A_)
                        if (min(1.0, v_) - max(0.0, u_)) * (abs(dx) + abs(dy)) > 1e-6:
                            dolt.append([max(0.0, u_), min(1.0, v_)])
                    continue
                x0, x1, y0, y1 = ruta
                t0, t1 = 0.0, 1.0
                for start, d_, lo, hi in ((a[0], dx, x0, x1), (a[1], dy, y0, y1)):
                    if abs(d_) < 1e-6:
                        if not lo < start < hi:
                            t0, t1 = 1.0, 0.0
                    else:
                        u, v = (lo - start) / d_, (hi - start) / d_
                        t0, t1 = max(t0, min(u, v)), min(t1, max(u, v))
                if (t1 - t0) * (abs(dx) + abs(dy)) > 1e-6:
                    dolt.append([t0, t1])
            ihop = []
            for t0, t1 in sorted(dolt):
                if ihop and t0 <= ihop[-1][1]:
                    ihop[-1][1] = max(ihop[-1][1], t1)
                else:
                    ihop.append([t0, t1])
            for t0, t1 in ihop:
                p1, p2 = ([round(a[0] + t * dx, 6), round(a[1] + t * dy, 6)] for t in (t0, t1))
                if abs(p1[0] - cur[-1][0]) > 1e-6 or abs(p1[1] - cur[-1][1]) > 1e-6:
                    cur.append(p1)
                bitar.append(cur)
                cur = [p2]
            cur.append(b)
        bitar.append(cur)
        bitar = [p for p in bitar if any(abs(q[0] - p[0][0]) > 1e-6 or abs(q[1] - p[0][1]) > 1e-6 for q in p)]
        if len(bitar) == 1 and bitar[0] == pts:
            ut.append(d)
        else:
            hel = d.get("hel", pts)
            ut.extend({**d, "pts": p, "hel": hel, "forst": (i == 0 and d.get("forst", True))} for i, p in enumerate(bitar))
    return ut


def _tjockis_45(delar, led, s):
    """Hörnet är en punkt V i mataren där den svänger 90° och där antalet ledningar på de två sidorna är olika: någon
    eller några grupper lämnar eller ansluter till ett knippe. Den ledning som har färre grupper får en diagonal mellan en punkt
    ANSL_VINKEL_PAPPER från V på den tjockare och en punkt lika långt från V på den egna. Den tjockare rörs inte. Svänger hela knippet
    (lika många grupper på båda sidor, t.ex. vid en stegs hörn) ritas hörnet rakt. Är en bit kortare än sträckan blir 45°-sträckan
    så kort som biten (högst hälften av den tunnare) och försvinner under ANSL_VINKEL_MIN_PAPPER."""
    c = ANSL_VINKEL_PAPPER * s
    tol = 1e-6

    def lika_p(a, b):
        return abs(a[0] - b[0]) < tol and abs(a[1] - b[1]) < tol

    def del_vid(g, p, d):
        """Delen som innehåller gruppen g och ligger längs riktningen d från punkten p (en bit in), eller None."""
        q = (p[0] + d[0] * 0.5, p[1] + d[1] * 0.5)
        for i, dl in enumerate(delar):
            if g not in dl["grupper"]:
                continue
            a, b = dl["pts"][0], dl["pts"][-1]
            if len(dl["pts"]) != 2:
                continue
            if abs(a[1] - b[1]) < tol and abs(q[1] - a[1]) < tol and min(a[0], b[0]) - tol <= q[0] <= max(a[0], b[0]) + tol:
                return i
            if abs(a[0] - b[0]) < tol and abs(q[0] - a[0]) < tol and min(a[1], b[1]) - tol <= q[1] <= max(a[1], b[1]) + tol:
                return i
        return None

    andring = {}            # delens index -> {"start": [punkter], "slut": [punkter]}
    delning = {}            # (den tjockares index, V) -> (V, riktningen längs den tjockare, {tunnare index: sträcka})
    for g, ben in [(g, ben) for g, r in led.items() for ben in _matare(r)[0]]:
        for k in range(1, len(ben) - 1):
            v, a, b = ben[k], ben[k - 1], ben[k + 1]
            la, lb = math.hypot(v[0] - a[0], v[1] - a[1]), math.hypot(b[0] - v[0], b[1] - v[1])
            if la < tol or lb < tol:
                continue
            u_in, u_ut = ((v[0] - a[0]) / la, (v[1] - a[1]) / la), ((b[0] - v[0]) / lb, (b[1] - v[1]) / lb)
            if abs(u_in[0] * u_ut[0] + u_in[1] * u_ut[1]) > 1e-6:      # inte en rät vinkel
                continue
            bakat, framat = (-u_in[0], -u_in[1]), u_ut           # från V längs ledningen bakåt (mot a) respektive framåt (mot b)
            i_bak, i_fram = del_vid(g, v, bakat), del_vid(g, v, framat)
            if i_bak is None or i_fram is None:
                continue
            n_bak, n_fram = delar[i_bak]["antal"], delar[i_fram]["antal"]
            if n_bak == n_fram:               # hela knippet svänger (stegens hörn): ingen avgrening, hörnet förblir rakt
                continue
            tjock, enkel = (i_bak, i_fram) if n_bak > n_fram else (i_fram, i_bak)
            d_t, d_e = (bakat, framat) if n_bak > n_fram else (framat, bakat)   # från V längs den tjockare resp. den tunnare ledningen
            lt = max(math.hypot(p[0] - v[0], p[1] - v[1]) for p in delar[tjock]["pts"])
            le = max(math.hypot(p[0] - v[0], p[1] - v[1]) for p in delar[enkel]["pts"])
            ce = min(c, lt, 0.5 * le)             # kortare sträcka om tjockisens eller ledningens bit är kort, men synlig
            if ce < ANSL_VINKEL_MIN_PAPPER * s - tol:
                continue
            T = [v[0] + d_t[0] * ce, v[1] + d_t[1] * ce]
            S = [v[0] + d_e[0] * ce, v[1] + d_e[1] * ce]
            delning.setdefault((tjock, round(v[0], 3), round(v[1], 3)), (v, d_t, {}))[2][enkel] = ce
            p0 = delar[enkel]["pts"][0]
            andring.setdefault(enkel, {})["start" if lika_p(p0, v) else "slut"] = [T, S] if lika_p(p0, v) else [S, T]
    # delar sig hela den tjockare åt två håll (inget fortsätter rakt fram) slutar den där 45°-sträckorna börjar, annars sticker den ut förbi dem
    korta = {}
    for (i, _x, _y), (v, d_t, grenar) in delning.items():
        fram = (v[0] - d_t[0] * 0.5, v[1] - d_t[1] * 0.5)      # strax förbi V, rakt fram
        rakt = any(min(a[0], b[0]) - tol <= fram[0] <= max(a[0], b[0]) + tol and min(a[1], b[1]) - tol <= fram[1] <= max(a[1], b[1]) + tol
                   for j, dl in enumerate(delar) if j != i and len(dl["pts"]) == 2 for a, b in [dl["pts"]]
                   if (abs(a[1] - b[1]) < tol) == (abs(d_t[1]) < tol))
        if len(grenar) >= 2 and not rakt and i not in andring:
            ce = min(grenar.values())
            korta.setdefault(i, []).append((v, [v[0] + d_t[0] * ce, v[1] + d_t[1] * ce]))
    ut = []
    for i, dl in enumerate(delar):
        for v, ny_v in korta.get(i, []):
            dl = {**dl, "pts": [ny_v if lika_p(p, v) else p for p in dl["pts"]]}
        if i in andring:
            p0, p1 = dl["pts"][0], dl["pts"][-1]
            pts = (andring[i].get("start") or [p0]) + (andring[i].get("slut") or [p1])
            dl = {**dl, "pts": [[x, y] for x, y in pts]}
        ut.append(dl)
    return ut


def _brytarring(o, sym, s):
    """(mitt, radie, riktning ut ur centralen) för ringen där centralens matning går in (symbolens "matning_ring": [x, y, r]), annars None."""
    ring = (sym or {}).get("matning_ring")
    if not ring or "x" not in o or o.get("dold"):
        return None
    k = planskala(sym, s)
    dx, dy = _rot(ring[0] * k, ring[1] * k, o.get("rot") or 0)
    avstand = math.hypot(dx, dy)
    return (o["x"] + dx, o["y"] + dy), ring[2] * k, (dx / avstand, dy / avstand)


def _matning_vid_ringen(delar, pl, s):
    """Centralens egna gruppledningar går ur lådan som förut."""
    karta = _symbolkarta()
    mal = []
    for o in pl.get("objekt", []):
        br = _brytarring(o, karta.get(o.get("typ")), s)
        if br:
            mal.append((o, br, _oppen_ram(o, karta.get(o.get("typ")), s)))
    if not mal:
        return delar
    central_av = {}

    def central_for(g):
        if g not in central_av:
            central_av[g] = grupp_central(pl, g)
        return central_av[g]
    ut = []
    for d in delar:
        pts = d["pts"]
        for o, (c, radie, _), lada in mal:
            if any(central_for(g) is o for g in d["grupper"]):
                continue
            inne = lambda q: bool(lada and lada(q)) or math.hypot(q[0] - c[0], q[1] - c[1]) < radie + 0.5
            for vand in (False, True):
                p = pts[::-1] if vand else pts
                if abs(p[0][0] - o["x"]) < 1 and abs(p[0][1] - o["y"]) < 1:
                    p = _klipp_borjan(p, inne)
                    pts = p[::-1] if vand else p
        ut.append({**d, "pts": pts})
    return ut


def matning_central_varningar(pl):
    """Gäller egen
    dragning: sista biten ligger på ringens axel och kommer utifrån."""
    karta, s = _symbolkarta(), _rits(pl)
    objekt = {o.get("id"): o for o in pl.get("objekt", []) if o.get("id")}
    v = []
    for g, strackor in ((pl.get("meta") or {}).get("dragning") or {}).items():
        egen = grupp_central(pl, g)
        for d in strackor:
            o, fran = objekt.get(d.get("till")), objekt.get(d.get("fran"))
            if not o or not fran or o is egen or o is fran:
                continue
            br = _brytarring(o, karta.get(o.get("typ")), s)
            if not br:
                continue
            c, radie, u = br
            a = (d.get("via") or [[fran["x"], fran["y"]]])[-1]
            dx, dy = a[0] - o["x"], a[1] - o["y"]
            if abs(dx * u[1] - dy * u[0]) > 1 or dx * u[0] + dy * u[1] <= math.hypot(c[0] - o["x"], c[1] - o["y"]) + radie:
                v.append(f"Dragning {g}: matningen till {o['id']} går inte rakt in underifrån i centralens brytare. "
                         f"Lägg sista knäckpunkten på ringens axel, utanför ringen.")
    return v


def ledningsdelar(pl, led=None):
    """Det som ritas för gruppledningar: [{"pts", "grupper", "antal"}]. Med tjockis: sammanslagna sträckor,
    annars varje grupps egna ledning (antal 1). Därtill grenarna in mot uttagen, och glapp där ledningar korsar.
    Där en matare går in i en tjockis ritas hörnet som 45° (`_tjockis_45`). led = ett urval av gruppledningar(pl)."""
    led = gruppledningar(pl) if led is None else led
    if tjockis_pa(pl):
        delar = _tjockis_45(tjockisar(pl, led), led, _rits(pl))
    else:
        delar = [{"pts": sg, "grupper": [g], "antal": 1, "kablar": [(g, i)]} for g, r in led.items() for i, sg in enumerate(r["seg"])]
    if tjockis_pa(pl):
        delar += [{"pts": r["seg"][i], "grupper": [g], "antal": 1, "kablar": [(g, i)]} for g, r in led.items()
                  for i in range(len(r["seg"])) if i not in _matarindex(r)]      # lösa ledningar
    delar += [{"pts": sg, "grupper": [g], "antal": 1} for g, r in led.items() for sg in r["grenar"]]
    s = _rits(pl)
    delar = _matning_vid_ringen(delar, pl, s)
    karta = _symbolkarta()
    ryggar = [r[0] for r in (_ryggfast(o, karta, s) for o in pl.get("objekt", []) if "x" in o and not o.get("dold")) if r]
    return _dolj(_glapp(delar, s, _slingsegment(pl, s), ryggar), pl, s)


TJOCKIS_MAX = 6                 # linjebredden växer inte efter så här många ledningar
TJOCKIS_BREDD_PAPPER_MM = 0.35  # en enkel ledning; varje ytterligare ledning lägger på TJOCKIS_TILLAGG
TJOCKIS_TILLAGG_PAPPER_MM = 0.30


def tjockis_bredd_mm(antal):
    """Linjebredd på papperet i mm för en sträcka med `antal` ledningar."""
    return TJOCKIS_BREDD_PAPPER_MM + TJOCKIS_TILLAGG_PAPPER_MM * (min(antal, TJOCKIS_MAX) - 1)


LINJE_SAMMANTAGNING = ("kraftkabel", "markror", "datakabel")      # linjetyper där en sträcka som flera objekt delar ritas en gång, som tjockis


def linje_sammantagning(pl, s=None):
    """Där två eller fler
    objekt av samma typ går längs samma sträcka ritas sträckan en gång, med tjockisens bredd för antalet objekt (tjockis_bredd_mm).
    Objektens egna pts ändras inte, så längder, slutstreck och bollar räknas som förut; varje objekt har sin 45°-anslutning i sina egna
    pts (in i tjockisen i riktning mot utgången, ut ur den mot målet). Returnerar (delade, delar): delade = id() för objekt som delar
    någon sträcka med ett annat; delar = [{"typ", "pts": [a, b], "antal", "obj"}] för alla sträckor i de objekten, obj = ägaren när
    antal är 1, annars None. Objekt som inte delar något finns inte i delar och ritas som förut."""
    tol = 0.5
    delade, delar = set(), []
    for typ in LINJE_SAMMANTAGNING:
        objs = [o for o in pl.get("objekt", []) if o.get("typ") == typ and not o.get("bef") and len(o.get("pts") or []) >= 2]
        linjer = {}           # (riktning, avstånd från origo) -> {"u", "c", "iv": [(t0, t1, objektets index)]}
        for i, o in enumerate(objs):
            for a, b in zip(o["pts"], o["pts"][1:]):
                L = math.hypot(b[0] - a[0], b[1] - a[1])
                if L < tol:
                    continue
                ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
                if ux < -1e-9 or (abs(ux) <= 1e-9 and uy < 0):      # samma riktning oavsett åt vilket håll sträckan är ritad
                    ux, uy = -ux, -uy
                c = ux * a[1] - uy * a[0]
                k = (round(math.degrees(math.atan2(uy, ux)), 2), round(c / tol))
                t0, t1 = sorted((ux * a[0] + uy * a[1], ux * b[0] + uy * b[1]))
                linjer.setdefault(k, {"u": (ux, uy), "c": c, "iv": []})["iv"].append((t0, t1, i))
        bitar = []            # [linje, [t0, t1, frozenset(index)]]
        for ln in linjer.values():
            ts = sorted({t for t0, t1, _ in ln["iv"] for t in (t0, t1)})
            forra = None
            for t0, t1 in zip(ts, ts[1:]):
                if t1 - t0 < tol:
                    continue
                m = (t0 + t1) / 2.0
                ag = frozenset(i for a, b, i in ln["iv"] if a <= m <= b)
                if not ag:
                    forra = None
                    continue
                if forra and forra[2] == ag and abs(forra[1] - t0) < tol:
                    forra[1] = t1
                else:
                    forra = [t0, t1, ag]
                    bitar.append((ln, forra))
        delade_i = {i for _, (t0, t1, ag) in bitar if len(ag) > 1 for i in ag}
        for ln, (t0, t1, ag) in bitar:
            if not ag & delade_i:
                continue
            (ux, uy), c = ln["u"], ln["c"]
            pts = [[t * ux - c * uy, t * uy + c * ux] for t in (t0, t1)]
            for p in (_klipp_under_symboler(pl, pts, s) if s else [pts]):
                delar.append({"typ": typ, "pts": p, "antal": len(ag), "obj": objs[next(iter(ag))] if len(ag) == 1 else None,
                              "agare": [objs[i] for i in sorted(ag)]})
        delade |= {id(objs[i]) for i in delade_i}
    return delade, _kedja_enkla(delar)


def _kedja_enkla(delar, tol=0.5):
    """delar (linje_sammantagning) där ägarens egna sträckor (antal 1) som hänger ihop slagits ihop till en linje med flera punkter.  Sträckor som delas (antal över 1) och sträckor som klippts av en
    symbol är orörda. Ordningen och riktningen på kedjorna är fria."""
    ut, per_obj = [], {}
    for d in delar:
        if d["antal"] == 1 and d["obj"] is not None:
            per_obj.setdefault(id(d["obj"]), []).append(d)
        else:
            ut.append(d)
    ar = lambda a, b: math.hypot(a[0] - b[0], a[1] - b[1]) <= tol
    for lista in per_obj.values():
        rest = [[list(q) for q in d["pts"]] for d in lista]
        while rest:
            kedja = rest.pop(0)
            vaxer = True
            while vaxer:
                vaxer = False
                for q in list(rest):
                    if ar(kedja[-1], q[0]):
                        kedja += q[1:]
                    elif ar(kedja[-1], q[-1]):
                        kedja += q[::-1][1:]
                    elif ar(kedja[0], q[-1]):
                        kedja = q[:-1] + kedja
                    elif ar(kedja[0], q[0]):
                        kedja = q[::-1][:-1] + kedja
                    else:
                        continue
                    rest.remove(q)
                    vaxer = True
            ut.append({**lista[0], "pts": kedja})
    return ut


def _klipp_under_symboler(pl, pts, s):
    """Sträckan pts = [a, b] utan de delar som ligger inne i en centralsymbols ram på bladet: [[p, q], ...]."""
    rutor = []
    for o in pl.get("objekt", []):
        if o.get("typ") not in ENLINJE_TYPER or o.get("bef"):
            continue
        sym = next((q for q in symboler() if q["id"] == o["typ"]), None)
        # lådan och brytardelen var för sig: en ledning in i lådans sida når då ända fram (2026-12-13, FC1 på plan 1)
        for geom in ([g for g in (sym or {}).get("geom", []) if g[0] == "r"], [g for g in (sym or {}).get("geom", []) if g[0] != "r"]):
            ram = _sym_ram({"geom": geom}) if geom else None
            if not ram:
                continue
            a_, b_, c_, d_ = ram
            hj = [(o["x"] + r[0] * s, o["y"] + r[1] * s) for r in (_rot(px, py, o.get("rot", 0) or 0) for px, py in ((a_, c_), (b_, c_), (b_, d_), (a_, d_)))]
            rutor.append((min(h[0] for h in hj), min(h[1] for h in hj), max(h[0] for h in hj), max(h[1] for h in hj)))
    a, b = pts
    bort = sorted(t for t in (_rektangel_traff(a, b, *r) for r in rutor) if t)
    if not bort:
        return [pts]
    ut, t = [], 0.0
    for lo, hi in bort + [(1.0, 1.0)]:
        if lo - t > 1e-9:
            ut.append([[a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t], [a[0] + (b[0] - a[0]) * lo, a[1] + (b[1] - a[1]) * lo]])
        t = max(t, hi)
    return ut


def tjockis_etikett(d, s):
    """(x, y, text) för en sammanslagen sträcka (antal 2 eller fler), annars None. Gruppnamn upp till fyra, därefter antal.
    Vågrät sträcka: text ovanför, lodrät: till höger. Sträckor kortare än 10 mm på papperet märks inte."""
    if d["antal"] < 2 or d.get("forst") is False:
        return None
    h = d.get("hel", d["pts"])
    a, b = h[0], h[-1]
    if math.hypot(b[0] - a[0], b[1] - a[1]) < 10.0 * s:
        return None
    mx, my = (a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0
    txt = "+".join(d["grupper"]) if d["antal"] <= 4 else f"{d['antal']} st"
    if abs(b[0] - a[0]) >= abs(b[1] - a[1]):
        return (mx, my + 1.0 * s, txt)
    return (mx + 1.2 * s, my, txt)


# ----------------------------------------------------------------- kabelberäkning (uppskattning)
KABELMOTOR_MAPP = HERE


def _kabelmotor():
    """Importerar kabelmotorn. Saknas den (annan checkout) ger anropet ett tydligt fel i stället för tystnad."""
    if str(KABELMOTOR_MAPP) not in sys.path:
        sys.path.insert(0, str(KABELMOTOR_MAPP))
    try:
        import kabelmotor
    except ImportError as e:
        raise RuntimeError(f"Kabelmotorn finns inte i {KABELMOTOR_MAPP}: {e}")
    return kabelmotor


def _tal(x, namn, standard=None, minst=None):
    if x in (None, ""):
        if standard is None:
            raise ValueError(f"{namn} saknas")
        return standard
    try:
        v = float(str(x).replace(",", "."))
    except ValueError:
        raise ValueError(f"{namn} måste vara ett tal")
    if minst is not None and v < minst:
        raise ValueError(f"{namn} måste vara minst {minst:g}")
    return v


def kabelberakning(k):
    """Kabelberäkning ur indata från gränssnittet. Returnerar {"valt": resultat, "forslag": [resultat per antal parallella
    kablar 1-4]} där 'valt' är beräkningen för det antal parallella som angetts (1 = en kabel). Svar bär källa per rad.
    Det är en uppskattning: slutkontroll i Febdok eller EL-VIS Kabel (anges i resultatet)."""
    km = _kabelmotor()
    kw = {}
    strom = _tal(k.get("strom"), "Ström", 0.0)
    effekt = _tal(k.get("effekt_kw"), "Effekt", 0.0)
    if strom <= 0 and effekt <= 0:
        raise ValueError("Ange ström (A) eller effekt (kW)")
    if strom > 0:
        kw["strom"] = strom
    else:
        kw["effekt_kw"] = effekt
    langd = _tal(k.get("langd_m"), "Längd", 0.0, 0.0) + _tal(k.get("tillagg_m"), "Tillägg", 0.0, 0.0)
    kw.update(langd=langd, forlaggning=str(k.get("forlaggning") or "E-stege"), isolering=str(k.get("isolering") or "PVC"),
              material=str(k.get("material") or "Cu"), fas=int(_tal(k.get("fas"), "Fas", 3.0)),
              cosfi=_tal(k.get("cosfi"), "cos φ", 1.0, 0.1), skydd=str(k.get("skydd") or "mcb"),
              spfall_max_pct=_tal(k.get("spfall_pct"), "Spänningsfall", 3.0, 0.1), markres=_tal(k.get("markres"), "Markresistivitet", 1.0))
    if k.get("skydd_in") not in (None, ""):
        kw["skydd_in"] = int(_tal(k["skydd_in"], "Skydd A"))
    if k.get("omgivning_c") not in (None, ""):
        kw["omgivning_c"] = _tal(k["omgivning_c"], "Omgivningstemperatur")
    if k.get("grupp_antal") not in (None, ""):
        kw["grupp_antal"] = int(_tal(k["grupp_antal"], "Antal i gruppen", 1.0, 1.0))
    if k.get("avstand"):
        kw["avstand"] = str(k["avstand"])
    if k.get("ik_a") not in (None, "") and k.get("t_s") not in (None, ""):
        kw["ik_a"] = _tal(k["ik_a"], "Ik")
        kw["t_s"] = _tal(k["t_s"], "Frånkopplingstid", 0.0, 0.001)
    if k.get("min_area") not in (None, ""):
        kw["min_area"] = _tal(k["min_area"], "Minsta area")
    n_valt = int(_tal(k.get("n_parallella"), "Parallella kablar", 1.0, 1.0))

    def rensa(r):
        r = dict(r)
        r.pop("andra_areor", None)
        if k.get("langd_ar_plan") and "flaggor" in r:
            r["flaggor"] = list(r["flaggor"]) + ["Längden är sträckan i plan: lodrät sträcka, reserv och slingor ingår inte" + (" (tillägg angivet)" if _tal(k.get("tillagg_m"), "Tillägg", 0.0) > 0 else "")]
        return r

    valt = rensa(km.dimensionera(n_parallella=n_valt, **kw))
    forslag = [rensa(km.dimensionera(n_parallella=n, **kw)) for n in range(1, km.MAX_PARALLELLA + 1)]
    return {"valt": valt, "forslag": forslag, "langd_m": langd}


def _finns_i_cp1252(c):
    try:
        c.encode("cp1252")
        return True
    except UnicodeEncodeError:
        return False


OVERLAPP_AVSTAND_PAPPER_MM = 0.5      # minsta mellanrum mellan två objekts konturer på papperet: en 0,35 mm linje går annars ihop med nästa
OVERLAPP_KANT_MM = 1.0
RAM_BRYTARE_TYPER = ("brytare", "vaxelbrytare", "trappbrytare", "dimmer", "tryckknapp", "tryckknapp4")
RAM_BRYTARE_RING_ENH = 0.9            # ringens radie i symbolens egna enheter (geom: ['cf', 0, 0, 0.9]), gånger skalan i verklig mm
BRYTARFLAGGA_ENH = ((0.6, 0.6), (2.2, 2.2), (2.2, 2.2), (3.05, 1.35))      # brytarens flagga i symbolens enheter (symboler.json: brytare)
BRYTARBOKSTAV_FRAN = 3
BRYTARBOKSTAV_PAPPER_MM = 2.3        # bokstavens teckenhöjd (ritas 1,1 gånger så stort, fet): versalhöjd 1,8 mm, så att den ryms över varje flagga


def brytarramar(objekt, s, med_bef=False):
    """Strömbrytarna (RAM_BRYTARE_TYPER) uppdelade i ramar: två vars mittpunkter ligger inom 2,5 ringradier hör till samma ram, och så vidare längs
    raden. Samma regel för trängselkontrollen och brytarbokstäverna. Dolda räknas inte, befintliga bara med med_bef."""
    br = sorted((o for o in objekt if o.get("typ") in RAM_BRYTARE_TYPER and "x" in o and not o.get("dold") and (med_bef or not o.get("bef"))),
                key=lambda o: (float(o["x"]), float(o["y"])))
    grans, ramar = 2.5 * RAM_BRYTARE_RING_ENH * s, []
    for o in br:
        q = (float(o["x"]), float(o["y"]))
        nara = [r for r in ramar if any(math.dist(q, (float(p["x"]), float(p["y"]))) <= grans for p in r)]
        ramar = [r for r in ramar if not any(r is n for n in nara)] + [[p for r in nara for p in r] + [o]]
    return ramar


def _ramordning(ram):
    """Brytarna i ramens ordning: längs en liggande rad från vänster, i en stående rad uppifrån. En ram som står ut från väggen (alla har samma
    vridning och raden går vinkelrätt mot väggen) läses åt samma håll i förhållande till vridningen, så att en vriden eller spegelvänd
    lägenhet får samma bokstav på samma brytare."""
    xs, ys = [float(o["x"]) for o in ram], [float(o["y"]) for o in ram]
    vridning = {round(float(o.get("rot") or 0)) % 360 for o in ram}
    mot_vagg = {0: (0, -1), 90: (1, 0), 180: (0, 1), 270: (-1, 0)}.get(next(iter(vridning))) if len(vridning) == 1 else None
    if mot_vagg:
        dx, dy = mot_vagg
        if (max(xs) - min(xs) > max(ys) - min(ys)) == bool(dx) and (max(xs) - min(xs)) != (max(ys) - min(ys)):
            return sorted(ram, key=lambda o: dx * float(o["x"]) + dy * float(o["y"]))
    if max(xs) - min(xs) >= max(ys) - min(ys):
        return sorted(ram, key=lambda o: (float(o["x"]), -float(o["y"])))
    return sorted(ram, key=lambda o: (-float(o["y"]), float(o["x"])))


def brytarbokstaver(pl, s=None):
    """ABC då, och så vid respektive
    belysningspunkt»).   Två brytare som styr samma sak får samma bokstav, även en ensam brytare på en annan plats
    (trappkoppling). En kronbrytare har två vippor och får ingen bokstav av regeln. Returnerar {"brytare": {id: bokstav}, "ljus": {id: "A" eller
    "A, B"}, "varningar": [text]}. Räknas på hela placeringen (pl["_hela"]) eller tas färdig (pl["_bokstaver"]) på ett delblad."""
    if pl.get("_bokstaver") is not None:
        return pl["_bokstaver"]
    hel = pl.get("_hela") or pl
    s = float(s or hel.get("ritningsskala") or CFG["ritningsskala"])
    per_id = {str(o["id"]): o for o in hel.get("objekt", []) if o.get("id")}
    rum = (hel.get("meta") or {}).get("rum") or []
    ramar = brytarramar(hel.get("objekt", []), s)
    varn = []

    def angivet(o):
        return [t for t in re.split(r"[,;\s]+", str((o.get("egenskaper") or {}).get("styr") or "")) if t]

    def namn(o):
        return str(o.get("id") or o.get("typ"))

    def lgh(r):
        return effekt_modul.lagenhet_av(r[0], rum) or ""

    for r in ramar:
        for o in r:
            varn += [f"Brytarbokstäver: {namn(o)} styr «{t}», men inget objekt har det id:t." for t in angivet(o) if t not in per_id]
    brytare, ljus, tabell, nasta = {}, {}, {}, {}
    stora = [_ramordning(r) for r in ramar if len(r) >= BRYTARBOKSTAV_FRAN]
    for r in sorted(stora, key=lambda r: (float(r[0]["x"]), -float(r[0]["y"]))):
        L = lgh(r)
        for o in r:
            if o.get("typ") == "vaxelbrytare":
                varn.append(f"Brytarbokstäver: {namn(o)} är en kronbrytare i en ram med bokstäver. Den har två vippor och får ingen bokstav av regeln.")
                continue
            if not angivet(o):
                varn.append(f"Brytarbokstäver: {namn(o)} sitter i en ram med {len(r)} brytare men det är inte angivet vad den styr (egenskapen Styr).")
            mal = tuple(sorted(t for t in angivet(o) if t in per_id))
            b = tabell.get((L, mal)) if mal else None
            if b is None:
                n = nasta.get(L, 0)
                b, nasta[L] = chr(ord("A") + n % 26) * (n // 26 + 1), n + 1
                if mal:
                    tabell[(L, mal)] = b
            if o.get("id"):
                brytare[str(o["id"])] = b
            for t in mal:
                if b not in ljus.setdefault(t, []):
                    ljus[t].append(b)
    for r in ramar:      # en brytare utanför ramarna som styr samma sak får samma bokstav
        if len(r) >= BRYTARBOKSTAV_FRAN:
            continue
        for o in r:
            b = tabell.get((lgh(r), tuple(sorted(t for t in angivet(o) if t in per_id))))
            if b and o.get("id") and o.get("typ") != "vaxelbrytare":
                brytare[str(o["id"])] = b
    return {"brytare": brytare, "ljus": {k: ", ".join(sorted(v)) for k, v in ljus.items()}, "varningar": varn}


def brytarbokstav_mitt(o, sym, s, ram):
    """Mitten av bokstaven vid brytaren: utanför flaggan. I en ram står den mitt för sin brytare, vinkelrätt ut från raden; vid en ensam brytare
    i flaggans riktning."""
    rot, k = o.get("rot", 0), planskala(sym, s)
    pts = []
    for g in sym.get("geom", []):
        if g[0] == "l":
            pts += [(g[1], g[2]), (g[3], g[4])]
        elif g[0] in ("p", "pf"):
            pts += [(g[i], g[i + 1]) for i in range(1, len(g) - 1, 2)]
    pts = [_rot(a, b, rot) for a, b in pts]
    if not pts:      # tryckknappen har ingen flagga: bokstaven står där den hade stått vid en brytare, så att ramens bokstäver ligger i rad
        pts = [_rot(a, b, rot) for a, b in BRYTARFLAGGA_ENH]
    mx, my = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
    if math.hypot(mx, my) < 1e-6:      # trappströmställaren har flagga åt båda håll: bokstaven på samma sida som vid en vanlig brytare, så att
        flagga = [_rot(a, b, rot) for a, b in BRYTARFLAGGA_ENH]
        mx, my = sum(p[0] for p in flagga) / len(flagga), sum(p[1] for p in flagga) / len(flagga)
    langd = math.hypot(mx, my) or 1.0
    u = (mx / langd, my / langd)
    if len(ram) > 1:
        xs, ys = [float(p["x"]) for p in ram], [float(p["y"]) for p in ram]
        if max(xs) - min(xs) >= max(ys) - min(ys):
            u = (0.0, 1.0 if my >= -1e-6 else -1.0)
        else:
            u = (1.0 if mx >= -1e-6 else -1.0, 0.0)
    v = (-u[1], u[0])
    topp = max(p[0] * u[0] + p[1] * u[1] for p in pts)
    if len(ram) > 1:
        langs = 0.0
    else:
        flagg = [p[0] * v[0] + p[1] * v[1] for p in pts if p[0] * u[0] + p[1] * u[1] >= topp - 1.0]
        langs = sum(flagg) / len(flagg)
    avst = topp + 0.35 + 0.718 * 1.1 * BRYTARBOKSTAV_PAPPER_MM / 2.0
    return float(o["x"]) + (u[0] * avst + v[0] * langs) * k, float(o["y"]) + (u[1] * avst + v[1] * langs) * k


def brytarbokstav_baslinje(o, sym, s, ram, text):
    """(x, y) för bokstavens baslinje, centrerad på brytarbokstav_mitt."""
    cx, cy = brytarbokstav_mitt(o, sym, s, ram)
    f = 1.1 * BRYTARBOKSTAV_PAPPER_MM * s
    return cx - tbredd(text, "hebo", f) / 2.0, cy - 0.359 * f


def brytarbokstav_rutor(pl, s):
    """Rektanglarna för bokstäverna vid brytarna, som har fast plats: det som kan flytta sig går runt dem."""
    bok = brytarbokstaver(pl, s)["brytare"]
    if not bok:
        return []
    karta = _symbolkarta()
    ramar_av = {id(o): r for r in brytarramar(pl.get("objekt", []), s) for o in r}
    ut = []
    for o in pl.get("objekt", []):
        t, sym = bok.get(str(o.get("id") or "")), karta.get(o.get("typ"))
        if t and sym and id(o) in ramar_av:
            x, y = brytarbokstav_baslinje(o, sym, s, ramar_av[id(o)], t)
            ut.append(_rad_rect(x, y, t, BRYTARBOKSTAV_PAPPER_MM, s))
    return ut


LEDARTAL_NARA_PAPPER_MM = 0.7      # ett ledartal vars mitt ligger närmare än så (0,7 mm på papperet) från en annan ledning läses som hörande till den
LEDARTAL_RUTNAT_MM = 1500.0        # rutnätets cell när talen prövas mot ledningarna


def _ledbitar_index(ut):
    """(bitar, nät) över alla ben och grenar i ut ({grupp: {seg, grenar, …}}): bitarna som (a, b) och ett rutnät {(i, j): [index]}."""
    bitar, nat = [], {}
    for r in ut.values():
        for ben in list(r.get("seg") or []) + list(r.get("grenar") or []):
            bitar += [((float(a[0]), float(a[1])), (float(b[0]), float(b[1]))) for a, b in zip(ben, ben[1:])]
    c = LEDARTAL_RUTNAT_MM
    for k, (a, b) in enumerate(bitar):
        for i in range(int(math.floor(min(a[0], b[0]) / c)), int(math.floor(max(a[0], b[0]) / c)) + 1):
            for j in range(int(math.floor(min(a[1], b[1]) / c)), int(math.floor(max(a[1], b[1]) / c)) + 1):
                nat.setdefault((i, j), []).append(k)
    return bitar, nat


def ledartal_kostnad(m, s, index, marken=()):
    """Antal andra ledningsbitar som ligger närmare ledartalets mitt (tx, ty) än LEDARTAL_NARA_PAPPER_MM, plus andra tal tätt intill:
    ledartalet m är en post ur gruppledningar()[grupp]["ledare"]. Bitar som löper förbi märkets egen punkt (inom 0,8 mm på papperet) är märkets
    egen ledning, eller en tjockis ovanpå den, och räknas inte. Ett tal som står närmare en annan ledning än sin egen läses som hörande till den."""
    bitar, nat = index
    c, rad = LEDARTAL_RUTNAT_MM, LEDARTAL_NARA_PAPPER_MM * s
    p, mp = (m["tx"], m["ty"]), (m["x"], m["y"])
    sedda, kost = set(), 0
    for i in range(int(math.floor((p[0] - rad) / c)), int(math.floor((p[0] + rad) / c)) + 1):
        for j in range(int(math.floor((p[1] - rad) / c)), int(math.floor((p[1] + rad) / c)) + 1):
            for k in nat.get((i, j), ()):
                if k in sedda:
                    continue
                sedda.add(k)
                q = _narmast_pa_linje(p, list(bitar[k]))
                if math.hypot(q[0] - p[0], q[1] - p[1]) < rad:
                    e = _narmast_pa_linje(mp, list(bitar[k]))
                    if math.hypot(e[0] - mp[0], e[1] - mp[1]) > 0.8 * s:
                        kost += 1
    return kost + sum(1 for o in marken if o is not m and math.hypot(o["tx"] - p[0], o["ty"] - p[1]) < 1.5 * rad)


def ledartal_basta_plats(m, s, index, marken=()):
    """(kostnad, tx, ty) för den bästa platsen för ledartalet m: där det står, på märkets andra sida om sin ledning, och förskjutet längs
    ledningen 0,8 och 1,6 mm på papperet åt båda håll på båda sidorna. Lägst kostnad (ledartal_kostnad) vinner; vid lika vinner den som står
    närmast där det står nu."""
    ox, oy = m["tx"] - m["x"], m["ty"] - m["y"]
    L = math.hypot(ox, oy)
    langs = (-oy / L, ox / L) if L > 1e-9 else (0.0, 1.0)
    kand = [(0, 1.0, 0.0), (1, -1.0, 0.0)] + [(2 + 2 * i + j, side, sh * f) for i, f in enumerate((0.8, 1.6)) for j, sh in enumerate((1.0, -1.0)) for side in (1.0, -1.0)]
    bast = None
    for ordn, side, sh in kand:
        tx, ty = m["x"] + side * ox + langs[0] * sh * s, m["y"] + side * oy + langs[1] * sh * s
        k = ledartal_kostnad({**m, "tx": tx, "ty": ty}, s, index, marken)
        if bast is None or k < bast[0]:
            bast = (k, tx, ty)
        if bast[0] == 0 and ordn == 0:
            break
    return bast


def marken_bort_fran_ledningar(ut, s):
    """Ett märke med egen textplats (text_pos) flyttas inte;
    ledartal_varningar anger dem."""
    marken = [m for r in ut.values() for m in r.get("ledare") or []]
    if not marken:
        return
    index = _ledbitar_index(ut)
    for m in marken:
        if m.get("fast"):
            continue
        k0 = ledartal_kostnad(m, s, index, marken)
        if not k0:
            continue
        k, tx, ty = ledartal_basta_plats(m, s, index, marken)
        if k < k0:
            m["tx"], m["ty"] = tx, ty


def ledartal_varningar(pl):
    """En rad med alla ledartal med egen textplats (text_pos) som står närmare en annan ledning eller ett annat tal än sin egen ledning, utom
    märken i en brytarram (de sitter enligt ramens regel). Anger platsen med lägst kostnad (ledartal_basta_plats) när den är friare."""
    egna = (pl.get("meta") or {}).get("dragning") or {}
    if not egna or not any(d.get("text_pos") for l in egna.values() for d in l):
        return []
    s = float(pl.get("ritningsskala", CFG["ritningsskala"]))
    led = gruppledningar(pl)
    index = _ledbitar_index(led)
    marken = [m for r in led.values() for m in r.get("ledare") or []]
    ut = []
    for g, r in led.items():
        for m in r.get("ledare") or []:
            if not m.get("fast") or m.get("ram"):
                continue
            k0 = ledartal_kostnad(m, s, index, marken)
            if not k0:
                continue
            k1, tx, ty = ledartal_basta_plats(m, s, index, marken)
            fran, till = m.get("andar") or ("", "")
            ut.append(f"{m['n']} på {fran} → {till} ({g}) vid ({m['tx']:.0f}, {m['ty']:.0f})"
                      + (f", friare vid ({tx:.0f}, {ty:.0f})" if k1 < k0 else ""))
    return ["Ledartal med egen plats (text_pos) som står närmare en annan ledning än sin egen, och läses som hörande till den: " + "; ".join(ut) + "."] if ut else []


def marken_runt_bokstaver(pl, s, marken):
    """Ett märke med egen textplats (text_pos) flyttas inte."""
    rutor = brytarbokstav_rutor(pl, s) if marken else []
    h = LEDARTAL_PAPPER_MM * s
    for m in marken:
        if m.get("fast"):
            continue
        b = 0.3 * h * len(str(m["n"]))
        traff = [q for q in rutor if q[0] < m["tx"] + b and m["tx"] - b < q[2] and q[1] < m["ty"] + h / 2.0 and m["ty"] - h / 2.0 < q[3]]
        if traff:
            rad = [q for q in rutor if q[1] < traff[0][3] and traff[0][1] < q[3]]
            m["tx"], m["ty"] = max(q[2] for q in rad) + b + 0.4 * s, max(q[3] for q in rad) + 0.75 * h


SLINGA_HALVBREDD_MM = 10.0              # golvvärmens delar prövas som konturer med denna halva bredd (verklig mm) i överlappskontrollen
KABEL_MIN_MM = 10.0                   # en sträcka kortare än så genom ett objekt räknas inte (en linje som tangerar kanten)


def _kontur_utan_slut(h):
    h = [(float(p[0]), float(p[1])) for p in h]
    return h[:-1] if len(h) > 1 and h[0] == h[-1] else h


def konvex_lage(a, b):
    """Läget mellan två konvexa polygoner a och b (hörnlistor): (inträngning, avstånd) i verklig mm. Inträngning är djupet längs den
    axel där de ligger minst i varandra, och är > 0 bara när de överlappar; avståndet är det kortaste mellan konturerna när de ligger isär
    (0 vid kantkontakt). Separerande axlar (SAT) räcker för konvexa former: rektanglar, fotavtryck, symbolramar och genomföringsytor."""
    a, b = _kontur_utan_slut(a), _kontur_utan_slut(b)
    minst = None
    for poly in (a, b):
        for i, (x0, y0) in enumerate(poly):
            x1, y1 = poly[(i + 1) % len(poly)]
            L = math.hypot(x1 - x0, y1 - y0)
            if L < 1e-9:
                continue
            nx, ny = -(y1 - y0) / L, (x1 - x0) / L
            pa = [nx * x + ny * y for x, y in a]
            pb = [nx * x + ny * y for x, y in b]
            ov = min(max(pa), max(pb)) - max(min(pa), min(pb))
            minst = ov if minst is None else min(minst, ov)
    if minst is not None and minst > OVERLAPP_KANT_MM:
        return minst, 0.0
    d = min(math.hypot(p[0] - q[0], p[1] - q[1])
            for x, y in ((a, b), (b, a))
            for p in x for q in [_narmast_pa_linje(p, y + [y[0]])])
    return 0.0, d


def objekt_ytor(pl, s):
    """[(typ, namn, kontur)] för det på bladet pl som har en yta i planen och ska hållas isär: se kommentaren ovanför OVERLAPP_AVSTAND_PAPPER_MM.
    Konturen är en sluten polygon i verklig mm. Genomföringsytorna kommer med när bladet visar dem (genomforingar). Ett befintligt objekt
    räknas som alla andra."""
    fa = stallverk_fotavtryck(pl)
    sn = {x["id"]: x["namn"] for x in symboler()}
    sym_per_id = {x["id"]: x for x in symboler()}
    ut = []
    for o in pl.get("objekt", []):
        if o.get("dold") or o.get("typ") in ("text", "armranna", "markror", "kraftkabel", "fiberkabel") or o.get("typ") in KABELLINJER:
            continue
        if o.get("typ") == "kabelstege" and not o.get("lodrat"):
            continue
        sym_o = sym_per_id.get(o.get("typ"))
        if sym_o and sym_o.get("yta_slinga") and o.get("yta"):
            namn = (sn.get(o.get("typ"), str(o.get("typ"))) + " " + str(o.get("id") or "")).strip()
            sg = objektsymbol(sym_o, o, s)
            for pr in symbol_prim(sg, float(o["x"]), float(o["y"]), o.get("rot") or 0, planskala(sg, s)):
                if pr[0] != "l":
                    continue
                dx, dy = pr[3] - pr[1], pr[4] - pr[2]
                L = math.hypot(dx, dy)
                if L < 1e-9:
                    continue
                nx, ny = -dy / L * SLINGA_HALVBREDD_MM, dx / L * SLINGA_HALVBREDD_MM
                ut.append((o.get("typ"), namn, [(pr[1] + nx, pr[2] + ny), (pr[3] + nx, pr[4] + ny), (pr[3] - nx, pr[4] - ny), (pr[1] - nx, pr[2] - ny), (pr[1] + nx, pr[2] + ny)]))
            continue
        for l in boll_fastyta(o, s, fa)["linjer"]:
            if _sluten(l):
                namn = "Lodrät kabelstege" if o.get("typ") == "kabelstege" else sn.get(o.get("typ"), str(o.get("typ")))
                ut.append((o.get("typ"), (namn + " " + str(o.get("id") or "")).strip(), [tuple(p) for p in l]))
    gf = genomforingar(pl)
    for j, g in enumerate(gf):
        h = [tuple(p) for p in genomf_hornen(g)]
        ut.append(("genomforing", "Genomföringsytan" + (f" {j + 1}" if len(gf) > 1 else ""), h + [h[0]]))
    return ut


LINJE_DOSOR = ("dosa", "tomdosa")       # dosor och uttag över varandra på väggen ritas kant i kant på en linje
LINJE_AXEL_MM = 5.0                    # så långt får mittlinjerna skilja i verklig mm och ändå räknas som en linje


def _pa_linje(ta, a, tb, b):
    """"""
    if not ((ta in LINJE_DOSOR and (tb in LINJE_DOSOR or tb.startswith("uttag"))) or (tb in LINJE_DOSOR and ta.startswith("uttag"))):
        return False
    return abs(a[0] + a[2] - b[0] - b[2]) <= 2 * LINJE_AXEL_MM or abs(a[1] + a[3] - b[1] - b[3]) <= 2 * LINJE_AXEL_MM


def objekt_krockar(pl, s):
    """[(namn_a, namn_b, inträngning, mellanrum)] för varje par på bladet pl som ligger i varandra (inträngning > 0 mm) eller närmare än
    OVERLAPP_AVSTAND_PAPPER_MM på papperet vid ritningsskalan 1:s (mellanrum < kravet, men inte kantkontakt mellan två objekt av samma slag)."""
    krav = OVERLAPP_AVSTAND_PAPPER_MM * s
    ytor = objekt_ytor(pl, s)
    bb = [(min(p[0] for p in k), min(p[1] for p in k), max(p[0] for p in k), max(p[1] for p in k)) for _, _, k in ytor]
    sn = {x["id"]: x["namn"] for x in symboler()}
    ram = {}      # namn -> mitt för strömbrytarna: de får ligga i samma ram (RAM_BRYTARE_TYPER)
    for o in pl.get("objekt", []):
        if o.get("typ") in RAM_BRYTARE_TYPER and not o.get("dold") and not o.get("bef"):
            ram[(sn.get(o["typ"], str(o["typ"])) + " " + str(o.get("id") or "")).strip()] = (float(o["x"]), float(o["y"]))
    ring2 = 2 * RAM_BRYTARE_RING_ENH * s - OVERLAPP_KANT_MM
    ut = []
    for i in range(len(ytor)):
        for j in range(i + 1, len(ytor)):
            a, b = bb[i], bb[j]
            if a[0] > b[2] + krav or b[0] > a[2] + krav or a[1] > b[3] + krav or b[1] > a[3] + krav:
                continue
            if ytor[i][0] == "golvvarme" and ytor[i][1] == ytor[j][1]:      # två delar av samma slinga
                continue
            if "genomforing" in (ytor[i][0], ytor[j][0]) and (ytor[i][0] in VANING_TYPER or ytor[j][0] in VANING_TYPER):      # pricken sitter där hålet är
                continue
            if "genomforing" in (ytor[i][0], ytor[j][0]) and any(n.startswith("Lodrät kabelstege") for n in (ytor[i][1], ytor[j][1])):
                continue
            pa, pb = ram.get(ytor[i][1]), ram.get(ytor[j][1])
            if pa and pb and math.hypot(pa[0] - pb[0], pa[1] - pb[1]) >= ring2:
                continue
            ind, avst = konvex_lage(ytor[i][2], ytor[j][2])
            if ind <= OVERLAPP_KANT_MM and avst < OVERLAPP_KANT_MM and _pa_linje(ytor[i][0], a, ytor[j][0], b):
                continue
            if ind > 0:
                ut.append((ytor[i][1], ytor[j][1], ind, 0.0))
            elif avst < krav and not (avst < OVERLAPP_KANT_MM and ytor[i][0] == ytor[j][0]):
                ut.append((ytor[i][1], ytor[j][1], 0.0, avst))
    return ut


def _klipp_stracka(a, b, k):
    """(t0, t1) för den del av sträckan a–b som ligger inuti den konvexa konturen k (0 = a, 1 = b), eller None. Cyrus–Beck."""
    k = _kontur_utan_slut(k)
    yta = sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(k, k[1:] + k[:1]))
    if abs(yta) < 1e-9:
        return None
    if yta < 0:
        k = k[::-1]
    dx, dy = b[0] - a[0], b[1] - a[1]
    t0, t1 = 0.0, 1.0
    for i, (x1, y1) in enumerate(k):
        x2, y2 = k[(i + 1) % len(k)]
        nx, ny = y2 - y1, -(x2 - x1)                       # utåt, konturen går moturs
        f0 = nx * (a[0] - x1) + ny * (a[1] - y1)
        r = nx * dx + ny * dy
        if abs(r) < 1e-12:
            if f0 > 0:
                return None
            continue
        t = -f0 / r
        if r > 0:
            t1 = min(t1, t)
        else:
            t0 = max(t0, t)
        if t0 >= t1:
            return None
    return t0, t1


def kabel_krockar(pl, s):
    """[(linjens namn, objektets namn, längd mm)] för varje kabel- eller rörlinje på bladet pl som går genom ett objekts yta utan att sluta
    där. En sträcka i en yta som börjar eller slutar vid linjens egen ände (kabeln som går in i sin central eller sitt telestativ) är tillåten.
    Genomföringsytan ingår inte: kablar och rör går genom den. Längden är summan av sträckorna linjen går genom samma objekt. Ytorna är
    konvexa, som i `objekt_krockar`."""
    ytor = [y for y in objekt_ytor(pl, s) if y[0] != "genomforing"]
    typnamn = {"kraftkabel": "Kraftkabel", "fiberkabel": "Fiberkabel", "nodsignalkabel": "Nödsignalledning", "givarror": "Rör för golvgivare", "teleror": "Rör för tele och data", "tomror": "Tomrör", "busskabel": "M-Bus-kabel", "ledlist": "LED-list", "datakabel": "Datakabel", "markror": "Markrör"}
    ut = []
    for o in pl.get("objekt", []):
        pts = o.get("pts")
        if o.get("dold") or not pts or len(pts) < 2 or (o.get("typ") not in KABELLINJER and o.get("typ") != "markror"):
            continue
        namn = (typnamn.get(o.get("typ"), str(o.get("typ"))) + " " + str(o.get("id") or "")).strip()
        langd = [math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:])]
        tot = sum(langd)
        for typ_, onamn, k in ytor:
            if o.get("typ") == "ledlist" and typ_ == "dosa":
                continue                              # LED-listens matningsdosa sitter på listen
            iv, fran = [], 0.0
            for (a, b), L in zip(zip(pts, pts[1:]), langd):
                t = _klipp_stracka(a, b, k) if L > 0 else None
                if t:
                    iv.append([fran + t[0] * L, fran + t[1] * L])
                fran += L
            sam = []
            for v in iv:                                    # en sträcka som fortsätter i nästa (linjen böjer i ytan) är en sträcka
                if sam and v[0] - sam[-1][1] < 0.01:
                    sam[-1][1] = v[1]
                else:
                    sam.append(v)
            summa = sum(v[1] - v[0] for v in sam if v[0] > 0.01 and v[1] < tot - 0.01 and v[1] - v[0] > KABEL_MIN_MM)
            if summa > 0:
                ut.append((namn, onamn, summa))
    return ut


ANSLUTNING_TOLERANS_MM = 1.0      # verklig mm; en rör- eller kabelände närmare än så sitter i punkten
ANSLUTNING_SOK_PAPPER_MM = 4.0    # en ände längre från apparaten än så (200 mm vid 1:50) menar den inte


def anslutningspunkt(o, sym, s):
    """Punkten i verklig mm där en kabel eller ett rör går in i apparaten: symbolens `anslutning` (mm på papperet, vriden som symbolen), eller
    None när symbolen inte har någon (en central, ett datastativ: där slutar kabeln vid kanten)."""
    p = sym.get("anslutning")
    if not p:
        return None
    dx, dy = _rot(p[0], p[1], o.get("rot", 0))
    return o.get("x", 0) + dx * s, o.get("y", 0) + dy * s


NODSIGNAL_HALV_MM = 75          # fyrkanten är 3 mm på papperet, 150 mm vid 1:50
NODSIGNAL_LUFT_MM = 100         # samma luft mot väggytan som andra väggsymboler


def nodsignal_varningar(pl, bak=None):
    """"""
    import underlagsbevakning as u
    app = [o for o in pl.get("objekt", []) if str(o.get("typ")).startswith("nodsignal_") and "x" in o and not o.get("bef") and not o.get("dold")]
    if not app:
        return []
    bak = bak if bak is not None else las_bakgrund() or {}
    texter = [(t["x"], t["y"]) for t in bak.get("texter") or []]

    def textram(sort, pos, lo, hi):          # den korta ramen runt en beteckning är ingen vägg
        mitt = ((lo + hi) / 2, pos) if sort == "H" else (pos, (lo + hi) / 2)
        return hi - lo < 700 and any(math.dist(mitt, t) < 350 for t in texter)

    vaggar = [x for x in u.lage(bak, {})["vaggar"] if not textram(*x)]
    v, sida = [], {}
    for o in app:
        k = []
        for sort, pos, lo, hi in vaggar:
            langs, tvars = (o["x"], o["y"]) if sort == "H" else (o["y"], o["x"])
            if lo - 30 <= langs <= hi + 30 and 0 < abs(pos - tvars) <= 450:
                k.append((abs(pos - tvars), (0, 1 if pos > tvars else -1) if sort == "H" else (1 if pos > tvars else -1, 0)))
        if k:
            d, w = min(k)
            sida[id(o)] = w
            if d < NODSIGNAL_HALV_MM + NODSIGNAL_LUFT_MM - 10:
                v.append(f"Nödsignal {o.get('id')}: {max(0, round(d - NODSIGNAL_HALV_MM))} mm luft till väggen, ska vara {NODSIGNAL_LUFT_MM}.")
    for l in pl.get("objekt", []):
        if l.get("typ") != "nodsignalkabel" or len(l.get("pts") or []) < 2 or l.get("dold"):
            continue
        for ande, fore in ((l["pts"][0], l["pts"][1]), (l["pts"][-1], l["pts"][-2])):
            o = min(app, key=lambda a: math.dist((a["x"], a["y"]), ande))
            if math.dist((o["x"], o["y"]), ande) > 2 * NODSIGNAL_HALV_MM or id(o) not in sida:
                continue
            w = sida[id(o)]
            djup = lambda p: (p[0] - o["x"]) * w[0] + (p[1] - o["y"]) * w[1]
            sidled = abs((ande[0] - o["x"]) * w[1] + (ande[1] - o["y"]) * w[0])
            if not (djup(ande) >= NODSIGNAL_HALV_MM - 5 and djup(fore) > djup(ande) and sidled <= 30):
                v.append(f"Nödsignalledning {l.get('id')} går inte in bakifrån i {o.get('id')}.")
    return v


def anslutning_varningar(pl):
    """En varning per rör- eller kabelände som slutar vid en apparat med anslutningspunkt (M-Bus-dosan, datauttaget) utan att sitta i den.
     Apparaten är den närmaste vid änden, som i `kabellinje_apparat`."""
    s = float(pl.get("ritningsskala", CFG["ritningsskala"]))
    syms = {x["id"]: x for x in symboler()}
    v = []
    for o in pl.get("objekt", []):
        if o.get("typ") not in KABELLINJER or o.get("dold") or o.get("bef") or len(o.get("pts") or []) < 2:
            continue
        for slut in (False, True):
            a = kabellinje_apparat(pl, o, slut, radie=ANSLUTNING_SOK_PAPPER_MM * s)
            p = anslutningspunkt(a, syms[a["typ"]], s) if a else None
            if not p:
                continue
            x, y = o["pts"][-1 if slut else 0]
            d = math.hypot(x - p[0], y - p[1])
            ring = syms[a["typ"]].get("ring")
            if ring and not isinstance(ring, list) and abs(math.hypot(x - a["x"], y - a["y"]) - ring * planskala(syms[a["typ"]], s)) <= ANSLUTNING_TOLERANS_MM:
                continue
            if d > ANSLUTNING_TOLERANS_MM:
                v.append(f"Lös ände: {o.get('id') or o['typ']} slutar {d:.0f} mm från anslutningen på {a.get('id') or a['typ']} "
                         f"({syms[a['typ']]['namn']}). Ändpunkten ska vara ({p[0]:.0f}, {p[1]:.0f}).")
    return v


LEDNINGSMOTE_TYPER = ("teleror", "busskabel")   # rör och IMD-kabel; datastråket (datakabel) är en tjockis och får samla ledningar
LEDNINGSMOTE_TOLERANS_PAPPER_MM = 0.5           # så nära räknas två ledningar som samma linje
LEDNINGSMOTE_LANGD_PAPPER_MM = 1.0              # en kortare gemensam bit syns inte


def ledningsmote_varningar(pl):
    """En varning när två rör eller IMD-kablar går ihop utanför en dosa: en bit ovanpå varandra, eller en ände mitt på den andra."""
    s = float(pl.get("ritningsskala", CFG["ritningsskala"]))
    tol, minst = LEDNINGSMOTE_TOLERANS_PAPPER_MM * s, LEDNINGSMOTE_LANGD_PAPPER_MM * s
    obj = pl.get("objekt", [])
    linjer = [o for o in obj if o.get("typ") in LEDNINGSMOTE_TYPER and not o.get("dold") and not o.get("bef") and len(o.get("pts") or []) >= 2]
    apparater = [o for o in obj if "x" in o and "y" in o and o.get("typ") not in KABELLINJER]

    def pa_stracka(p, a, b):
        """(avstånd, fotpunkt) från p till sträckan a–b."""
        ux, uy = b[0] - a[0], b[1] - a[1]
        t = max(0.0, min(1.0, ((p[0] - a[0]) * ux + (p[1] - a[1]) * uy) / (ux * ux + uy * uy or 1.0)))
        f = (a[0] + t * ux, a[1] + t * uy)
        return math.hypot(p[0] - f[0], p[1] - f[1]), f

    def gemensam(a, b, c, d):
        """(längd, mittpunkt) för den bit där c–d ligger ovanpå a–b."""
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        if L < 1e-6:
            return 0.0, None
        ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
        if any(abs((p[0] - a[0]) * uy - (p[1] - a[1]) * ux) > tol for p in (c, d)):
            return 0.0, None
        t = sorted((p[0] - a[0]) * ux + (p[1] - a[1]) * uy for p in (c, d))
        lo, hi = max(0.0, t[0]), min(L, t[1])
        m = (lo + hi) / 2
        return max(0.0, hi - lo), (a[0] + ux * m, a[1] + uy * m)

    v = []
    for i, x in enumerate(linjer):
        for y in linjer[i + 1:]:
            xs, ys = list(zip(x["pts"], x["pts"][1:])), list(zip(y["pts"], y["pts"][1:]))
            delar = [g for a, b in xs for c, d in ys for g in [gemensam(a, b, c, d)] if g[0] > 0]
            namn = f"{x.get('id') or x['typ']} och {y.get('id') or y['typ']}"
            if sum(g[0] for g in delar) >= minst:
                lang, (mx, my) = max(delar, key=lambda g: g[0])
                v.append(f"Ledningar går ihop: {namn} ligger ovanpå varandra {sum(g[0] for g in delar):.0f} mm vid ({mx:.0f}, {my:.0f}). "
                         "Varje ledning går in i dosan för sig.")
                continue
            for ande, annan in ((x, y), (y, x)):
                for p in (ande["pts"][0], ande["pts"][-1]):
                    if any(pa_stracka(p, c, d)[0] <= tol for c, d in zip(annan["pts"], annan["pts"][1:])) and not any(
                            math.hypot(p[0] - a["x"], p[1] - a["y"]) <= ANSLUTNING_SOK_PAPPER_MM * s for a in apparater):
                        v.append(f"Ledningar går ihop: {ande.get('id') or ande['typ']} slutar på {annan.get('id') or annan['typ']} vid "
                                 f"({p[0]:.0f}, {p[1]:.0f}) utan dosa. Förgrena i en dosa.")
    return list(dict.fromkeys(v))


def overlapp_varningar(pl):
    """En varning per par objekt som ligger i varandra eller för nära varandra på något blad, med bladen de syns på, och en per kabel eller rör
    som går genom ett objekt det inte slutar i. Parets mått tas från första bladet det syns på (centralen och genomföringen syns på tre blad
    med samma läge)."""
    pl = dict(pl, objekt=[o for o in pl["objekt"] if o.get("typ") != "moln"])      # molnet ritas runt det olösta och ska få ligga över det
    s = float(pl.get("ritningsskala", CFG["ritningsskala"]))
    krav = OVERLAPP_AVSTAND_PAPPER_MM * s
    pap = f"{OVERLAPP_AVSTAND_PAPPER_MM:g}".replace(".", ",")
    traffar = {}
    for b in BLAD:
        for na, nb, ind, avst in objekt_krockar(blad_urval(pl, b), s):
            traffar.setdefault((na, nb), [ind, avst, []])[2].append(b)
    kabeltraffar = {}
    for b in BLAD:
        for kn, on, lang in kabel_krockar(blad_urval(pl, b), s):
            kabeltraffar.setdefault((kn, on), [lang, []])[1].append(b)
    ut = []
    for (kn, on), (lang, blad) in kabeltraffar.items():
        var = "bladen " + ", ".join(blad) if len(blad) > 1 else "bladet " + blad[0]
        ut.append(f"Kabel genom ett objekt på {var}: {kn} går {lang:.0f} mm genom {on}. En kabel eller ett rör dras runt objekt den inte slutar i.")
    for (na, nb), (ind, avst, blad) in traffar.items():
        var = "bladen " + ", ".join(blad) if len(blad) > 1 else "bladet " + blad[0]
        if ind > 0:
            ut.append(f"Objekt som ligger i varandra på {var}: {na} och {nb} går {ind:.0f} mm in i varandra. Olika objekt hålls isär, "
                      f"minst {krav:.0f} mm mellanrum ({pap} mm på papperet vid 1:{s:g}).")
        else:
            ut.append(f"Objekt för nära varandra på {var}: {na} och {nb} har {avst:.0f} mm mellanrum. Olika objekt hålls isär, "
                      f"minst {krav:.0f} mm ({pap} mm på papperet vid 1:{s:g}).")
    return ut


def littera_varningar():
    """Armaturlittera som en serie 1–N utan luckor över uppdragets alla ritningar (littera.py, ELPLAN_REGLER.md → Armaturlittera). 
    Den läser de SPARADE placeringsfilerna, inte det som ligger osparat på skärmen."""
    if not CFG.get("littera_ordning") or not CFG.get("uppdrag_md"):
        return []
    try:
        import littera
        return ["Littera: " + p for p in littera.berakna(Path(CFG["uppdrag_md"]).parent)[1]]
    except (OSError, ValueError, KeyError) as e:
        return [f"Littera: kontrollen av numreringen gick inte att köra ({e})"]


TRANGSEL_RUTA_PAPPER_MM = 20.0      # rutan som trängseln räknas i, i mm på papperet (1 × 1 m vid 1:50, 2 × 2 m vid 1:100)
TRANGSEL_MINSTA_BIT_PAPPER_MM = 1.0      # en kortare bit än så räknas inte som en egen linje
TRANGSEL_MAX = 12


def _synliga_linjer(linjer, ruta, minst):
    """Antal linjer man ser i rutan: ledningar som ligger på varandra (tjockisen) är en, och varje gren därur en till. En linje räknas när
    den har en bit längre än minst (mm i plan) som ingen redan räknad täcker."""
    x0, y0, x1, y1 = ruta

    def klipp(a, b):
        t0, t1, dx, dy = 0.0, 1.0, b[0] - a[0], b[1] - a[1]
        for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dy, a[1] - y0), (dy, y1 - a[1])):
            if abs(p) < 1e-9:
                if q < 0:
                    return None
            elif p < 0:
                t0 = max(t0, q / p)
            else:
                t1 = min(t1, q / p)
        return ((a[0] + dx * t0, a[1] + dy * t0), (a[0] + dx * t1, a[1] + dy * t1)) if t0 < t1 else None

    bitar = [[c for c in (klipp(a, b) for a, b in zip(l, l[1:])) if c] for l in linjer]
    tackt, n = {}, 0
    for lin in sorted(bitar, key=lambda l: -sum(math.dist(*c) for c in l)):
        nytt = False
        for a, b in lin:
            if abs(a[1] - b[1]) < 1e-6:
                nyckel, lo, hi = ("h", round(a[1])), min(a[0], b[0]), max(a[0], b[0])
            elif abs(a[0] - b[0]) < 1e-6:
                nyckel, lo, hi = ("v", round(a[0])), min(a[1], b[1]), max(a[1], b[1])
            else:
                nyckel, lo, hi = ("s", tuple(sorted([(round(a[0]), round(a[1])), (round(b[0]), round(b[1]))]))), 0.0, math.dist(a, b)
            kvar, fran = 0.0, lo
            for u, v in sorted(tackt.get(nyckel, [])):
                if v <= fran or u >= hi:
                    continue
                kvar = max(kvar, u - fran)
                fran = max(fran, v)
            kvar = max(kvar, hi - fran)
            nytt = nytt or kvar > minst
            tackt.setdefault(nyckel, []).append((lo, hi))
        n += nytt
    return n


def trangsel(pl, s):
    """[(antal, [blad], (x, y), {slag: antal})] för varje plats där fler än TRANGSEL_MAX saker ligger inom en ruta med sidan
    TRANGSEL_RUTA_PAPPER_MM på papperet, tätast först; samma plats på flera blad är en rad med bladen, och talen är det tätaste bladets.  Inte räknat: etiketter, hänvisningar, underlaget och
    en golvvärmeslinga utlagd över en yta."""
    halv = TRANGSEL_RUTA_PAPPER_MM * s / 2.0
    karta = _symbolkarta()
    egna = set((pl.get("meta") or {}).get("dragning") or {})
    led = gruppledningar(pl) if egna else {}
    ut = []
    for blad in BLAD:
        bp = {**blad_urval(pl, blad), "_hela": pl}      # som exporten och boll_krockar: ledningarna dras för hela planen, inte för bladets urval
        punkter = []
        raknade = {id(o) for r in brytarramar(bp.get("objekt", []), s, med_bef=True) for o in _ramordning(r)[1:]}      # en ram är en sak
        for o in bp.get("objekt", []):
            if o.get("typ") in karta and not o.get("pts") and not o.get("dold") and not o.get("yta") and id(o) not in raknade:
                punkter.append(("symboler", (float(o["x"]), float(o["y"]))))
        punkter += [("bollar", r) for r in {(round(q["ring"][0], 1), round(q["ring"][1], 1)) for q in bollar(bp, s)}]
        linjer = [[(float(p[0]), float(p[1])) for p in o["pts"]] for o in bp.get("objekt", [])
                  if o.get("typ") in KABELLINJER and len(o.get("pts") or []) >= 2 and not o.get("dold")]
        if blad == "kraft":
            punkter += [("ledarmärken", (float(m["x"]), float(m["y"]))) for g in egna for m in led.get(g, {}).get("ledare", [])]
            linjer += [[(float(p[0]), float(p[1])) for p in l] for g in egna for l in led.get(g, {}).get("seg", [])]
        traffar = []
        cell = 2 * halv      # rutnät med rutor lika breda som trängselrutan: varje ruta läser bara punkter och linjer i rutorna intill (i ursprunglig ordning)
        nat_p = _boll_rutnat([([q], 0.0) for _, q in punkter], cell)
        nat_l = _boll_rutnat([(l, 0.0) for l in linjer], cell)
        for _, c in punkter:
            ruta = (c[0] - halv, c[1] - halv, c[0] + halv, c[1] + halv)
            slag = {}
            for k in _boll_i_rutor(nat_p, c, halv + 1e-6, cell):
                namn, q = punkter[k]
                if ruta[0] <= q[0] <= ruta[2] and ruta[1] <= q[1] <= ruta[3]:
                    slag[namn] = slag.get(namn, 0) + 1
            n = _synliga_linjer([linjer[k] for k in _boll_i_rutor(nat_l, c, halv + 1e-6, cell)], ruta, TRANGSEL_MINSTA_BIT_PAPPER_MM * s)
            if n:
                slag["ledningar och rör"] = n
            if sum(slag.values()) > TRANGSEL_MAX:
                traffar.append((sum(slag.values()), blad, c, slag))
        ut += traffar
    valda = []
    for n, blad, c, slag in sorted(ut, key=lambda x: (-x[0], x[1] != "kraft", x[2])):
        nara = next((v for v in valda if max(abs(c[0] - v[2][0]), abs(c[1] - v[2][1])) <= 2 * halv), None)
        if nara is None:
            valda.append((n, [blad], c, slag))
        elif blad not in nara[1]:
            nara[1].append(blad)
    return valda


VAGG_MANGA = 6


def installationstat_varningar(pl):
    """Räknas per rum och väggriktning; befintligt räknas inte."""
    antal = {}
    for o in pl.get("objekt", []):
        if o.get("bef") or o.get("pts") or o.get("x") is None:
            continue
        v = vagg_bakom(o)
        if v and v["massiv"]:
            nyckel = (rum_for(pl, o["x"], o["y"]) or "rum ej namngivet", float(o.get("rot") or 0) % 360)
            antal[nyckel] = antal.get(nyckel, 0) + 1
    return [f"Installationstät massiv vägg i {rum}: {n} apparater mot samma vägg. Fråga om väggen ska få ett installationsutrymme "
            "(t.ex. regel 45 mm, skiva och gips) och förberedas för alla installationer, innan uttagen ritas utanpåliggande."
            for (rum, _), n in sorted(antal.items()) if n >= VAGG_MANGA]


JFB_MAX_GRUPPER = 10


def jfb_antal_varningar(pl):
    """En jordfelsbrytare ska inte ha för många grupper under sig. JFB1 i en central är en annan brytare än JFB1 i nästa."""
    antal = {}
    for g, i in (pl.get("grupper") or {}).items():
        if i.get("jfb"):
            nyckel = (((grupp_central(pl, g) or {}).get("id") or ""), i["jfb"])
            antal[nyckel] = antal.get(nyckel, 0) + 1
    return [f"Jordfelsbrytare {n}{f' i {c}' if c else ''}: {a} grupper under sig, högst {JFB_MAX_GRUPPER}. Dela på fler jordfelsbrytare."
            for (c, n), a in sorted(antal.items()) if a > JFB_MAX_GRUPPER]


def trangsel_varningar(pl):
    """En varning per trång plats (trangsel)."""
    s = float(pl.get("ritningsskala", CFG["ritningsskala"]))
    mm = f"{TRANGSEL_RUTA_PAPPER_MM:g}"
    return [f"Trångt på {'bladen' if len(blad) > 1 else 'bladet'} {', '.join(blad)}: {n} saker inom {mm} × {mm} mm på papperet vid ({c[0]:.0f}, {c[1]:.0f}): "
            + ", ".join(f"{v} {k}" for k, v in slag.items())
            + f". Gränsen är {TRANGSEL_MAX}. Sök en annan lösning för platsen, och fråga beställaren om det inte går. "
              "Etiketter, hänvisningar och underlaget räknas inte."
            for n, blad, c, slag in trangsel(pl, s)]


@med_berakningsminne
def varningar(pl):
    """Varningarna för placeringen, det som sidan visar: okända typer, grupper, höjder, kopplingar, träd och utplacering."""
    v = []
    kand = {x["id"] for x in symboler()} | {"kabelstege", "armranna", "markror", "text"} | set(KABELLINJER)
    okanda = {}
    for o in pl.get("objekt", []):
        if o.get("typ") not in kand:
            okanda[str(o.get("typ"))] = okanda.get(str(o.get("typ")), 0) + 1
    if okanda:
        v.append("Objekt vars typ inte finns i symbolbiblioteket: " + ", ".join(f"{t} {n} st" for t, n in okanda.items())
                 + ". De tas inte med i objektlistan.")
    se_boll = [o for o in pl.get("objekt", []) if re.match(r"\s*Se\s+[A-Z]{1,3}-?\d", str(o.get("boll_text") or ""))]
    if se_boll:
        v.append(f"Hänvisning till annan ritning står som bolltext på {len(se_boll)} objekt: skriv den som hänvisning vid slutstrecket "
                 f"(hanvisning, med slutstreck) så syns det på ritningen att ledningen fortsätter någon annanstans. Bollen är till för längre text, som en rörlista.")
    meta_g = pl.get("meta") or {}
    grans = {k: _belysning_grans(meta_g, k) for k in ("tak", "ute", "nod")}
    if any(grans.values()) and not meta_g.get("armaturer_per_grupp_bekraftad"):
        v.append("Högst antal armaturer per grupp är inte bekräftat mot armaturdata (antal per automatsäkring): "
                 + ", ".join(f"{n} {grans[k]}" for k, n in (("tak", "tak"), ("ute", "utomhus"), ("nod", "nöd")) if grans[k])
                 + ". Antalet är ett antagande tills armaturen är vald.")
    for g in genomforingar(pl):      # tecken som varken DXF-filens teckentabell (cp1252) eller PDF:ens teckensnitt har försvinner i utskriften
        saknas = sorted({c for c in g["text"] if not _finns_i_cp1252(c)})
        if saknas:
            v.append("Genomföringsytans text har tecken som inte kommer med i DXF och PDF: " + " ".join(saknas) + ". Skriv om dem med andra tecken.")
    _sn = {s["id"]: s["namn"] for s in symboler()}
    per_grupp, _ = raknare(pl)
    cs = enlinje_pa(pl)
    utan_grupp = {"Kabelstege", *(_sn.get(t, t) for t in ("stallverk", "markfordelare", "vaxelriktare", "batterilager", "datauttag", "modbus_imd", "tempgivare_imd", "matare_vv_imd", "matare_el_imd", "tomdosa", "telestativ", "gateway", "insamlingsenhet_imd", "moln", *VANING_TYPER))}
    for g, ant in per_grupp.items():
        if g == "" and any(n not in utan_grupp for n in ant):
            v.append("Symboler utan grupp: " + ", ".join(f"{n} {a} st" for n, a in ant.items() if n not in utan_grupp))
    for sym_ in symboler():
        mx = sym_.get("max_per_grupp")
        if not mx:
            continue
        antal = {}
        for o in pl.get("objekt", []):
            if o.get("typ") == sym_["id"] and o.get("grupp") and not o.get("bef"):
                antal[o["grupp"]] = antal.get(o["grupp"], 0) + 1
        for g, n in sorted(antal.items(), key=lambda kv: _nat(kv[0])):
            if n > mx:
                v.append(f"Grupp {g} har {n} st {sym_['namn'].lower()}, högst {mx} per grupp")
    # säkringskontrollen går över de grupper som skrivs ut: gruppförteckningen har grupper med symboler,
    # enlinjeschemat alla grupper
    kolla = {g for g in per_grupp if g} | (set(_gruppnamn(pl)) if cs else set())
    for g in sorted(kolla, key=_nat):
        if not _styrgrupp(pl.get("grupper", {}).get(g)) and not str(pl.get("grupper", {}).get(g, {}).get("sakring", "")).strip():
            v.append(f"Grupp {g} saknar säkring")
    pap = CFG.get("papper", "auto")
    sk = float(pl.get("ritningsskala", CFG["ritningsskala"]))
    if CFG.get("ram") == "ruta" and sk not in (50, 100):
        v.append(f"Skalan 1:{sk:g}: planer ritas i 1:50 eller 1:100 när det går. Byt skala eller ange skälet")
    if CFG.get("ram") == "ruta":
        if pap in PAPPER and _ruta_kolumn_behov(pl) > PAPPER[pap][1] and CFG.get("forklaringar") != "under":
            v.append(f"Förklaringar, gruppförteckning och föreskrifter ryms inte på {pap} (behöver ca "
                     f"{_ruta_kolumn_behov(pl) / 72 * 25.4:.0f} mm höjd, papperet är {PAPPER[pap][1] / 72 * 25.4:.0f} mm): "
                     f"PDF:en ritas på nästa storlek")
    elif pap in PAPPER and hogerkolumn_hojd(pl) > PAPPER[pap][1]:
        v.append(f"Teckenförklaring och gruppförteckning ryms troligen inte på {pap} (kolumnen behöver ca "
                 f"{hogerkolumn_hojd(pl) / 72 * 25.4:.0f} mm, papperet är {PAPPER[pap][1] / 72 * 25.4:.0f} mm högt)")
    if CFG.get("ritningsblock"):
        m = pl.get("meta", {})
        if CFG.get("ram") == "ruta":
            saknas_ = [b for b in BLAD if blad_har_innehall(pl, b) and not ritningsnr_for(pl, b)]
            if huvudledning_pa(pl) and not ritningsnr_for(pl, HUVUDLEDNING):
                saknas_.append(HUVUDLEDNING)
            if saknas_:
                v.append("Ritningsnummer ej angivet för blad " + ", ".join(saknas_) + " (namnrutan lämnar fältet tomt)")
        elif not str(m.get("ritningsnr", "")).strip():
            v.append("Ritningsnummer ej angivet (namnrutan lämnar fältet tomt)")
        if not str(m.get("revision", "")).strip():
            v.append("Revision ej angiven (namnrutan lämnar fältet tomt)")
        st = str(m.get("status") or "").strip()
        if st and st.lower() not in {x.lower() for x in STATUS_SS32209}:
            v.append(f"Status «{st}» finns inte i SS 32209:2024 tabell 2 eller 3 (meta.status). Under granskning: För granskning")
        hk = str(m.get("handling") or "").strip().upper()
        if hk and hk not in HANDLING_BENAMNING:
            v.append(f"Handling «{hk}» finns inte i SS 32209:2024 tabell 1 (meta.handling): namnrutan skriver koden som den står")
        sd = stampeldatum(pl)
        if not sd:
            v.append("Stämpeldatum ej satt (meta.stampeldatum): namnrutan får dagens datum. Sätt det när ritningen går ut första gången")
        elif sd < datetime.date.today().isoformat():
            v.append(f"Ritningen stämplades {sd}: namnrutan behåller det datumet. Är ritningen inte levererad kan datumet flyttas till utskicksdagen; en levererad ritning som ändras är en revision")
        namn = {s["id"]: s["namn"] for s in symboler()}
        namn.update({"kabelstege": "Kabelstege", "armranna": "Armaturskena", "markror": "Markrör", "kraftkabel": "Kraftkabel", "fiberkabel": "Fiberkabel", "nodsignalkabel": "Nödsignalledning", "givarror": "Rör för golvgivare", "teleror": "Rör för tele och data", "tomror": "Tomrör", "busskabel": "M-Bus-kabel", "ledlist": "LED-list", "datakabel": "Datakabel"})
        utan = {}
        for o in pl["objekt"]:
            if o.get("bef") or o.get("typ") in ("text", "moln", "markror", "markfordelare", "stallverk", "matare_el_imd") + VANING_TYPER + tuple(KABELLINJER):      # befintligt är inget nytt; fri text har ingen höjd; markrör och nedgrävd fördelare ligger i mark (djup, inte höjd); ställverket står på golvet; elmätaren sitter i centralen
                continue
            if hojd_av(pl, o) is None:
                utan[o.get("typ")] = utan.get(o.get("typ"), 0) + 1
        if utan:
            v.append("Höjd över golv saknas för: " + ", ".join(f"{namn.get(t, t)} {n} st" for t, n in utan.items()))
    if cs:
        v += enlinje_varningar(pl)
        v += enlinje_kontroll(pl)
        saknar = [g for g in _gruppnamn(pl) if not pl.get("grupper", {}).get(g, {}).get("i_centralen") and not str(pl.get("grupper", {}).get(g, {}).get("kabel", "")).strip()]
        if saknar:
            v.append("Enlinjeschema: kabel ej angiven för grupp " + ", ".join(saknar))
    v += kabel_fran_varningar(pl)
    v += kabel_langd_varningar(pl)
    v += psa_varningar(pl)
    v += belastning_varningar(pl)
    v += ljus_rum_varningar(pl)
    v += nodljus_varningar(pl)
    v += effekt_modul.varningar(pl, CFG.get("effektsammanstallning") or {})
    try:
        v += [kabelstege_kompis_text(r, pl) + f". Förslag: kabelstege {r['bredd']} mm längs sträckan (Lösa trådar → Kabelstege saknas)." for r in kabelstege_kompis(pl)]
    except Exception as e:           # ett fel i kontrollen ska synas, inte tystas (som _ROUTER_FEL): export och övriga varningar fortsätter
        v.append(f"Kontrollen av kabelstegar gick inte att räkna ({type(e).__name__}: {e}).")
    v += dragning_varningar(pl)
    v += ledningskontroll_varningar(pl)
    v += vagg_ledning_varningar(pl)
    if _STEGE_FEL["grupper"]:
        v.append("Matarna för grupp " + ", ".join(sorted(set(_STEGE_FEL["grupper"]), key=_nat))
                 + " följer inte kabelstegarna: stegarna ligger för långt från centralens anslutning eller hänger inte ihop med apparaten. De dras som förut.")
    if _ROUTER_FEL["fel"]:
        v.append("Ledningarna ritades utan väggstråk, eftersom dragningsrutnätet inte gick att bygga ("
                 + _ROUTER_FEL["fel"] + "). Kontrollera bakgrunden.")
    return v + brytarbokstaver(pl)["varningar"] + littera_varningar() + anslutning_varningar(pl) + nodsignal_varningar(pl) + ledningsmote_varningar(pl) + overlapp_varningar(pl) +trangsel_varningar(pl) + installationstat_varningar(pl) + jfb_antal_varningar(pl) + boll_varningar(pl) + stallverk_varningar(pl) + huvudledning_varningar(pl) + koppling_varningar(pl) + stege_hal_varningar(pl) + vaning_varningar(pl) + forbehall_varningar(pl) + standardhojd_varningar(pl) + list(dict.fromkeys(vaggvy_varningar(pl))) + kabelmarke_varningar(pl) + kabelkorsning_varningar(pl) + dold_ledning_varningar(pl) + vagg_intrang_varningar(pl) + vagg_luft_varningar(pl) + rund_vagg_varningar(pl) + vagg_montage_varningar(pl) + ledartal_varningar(pl) + nodljuskedja_varningar(pl) + teletrad_varningar(pl)


# Nexans N-LINE FQ Easy, färdigdragen FQ i rör (datablad 2026-12-10, el-bibliotek/yrkeskunskap.md): (ledare, area) -> (rör mm, E-nummer)
FARDIG_SLANG = {(3, "1,5"): (16, "1415123"), (4, "1,5"): (16, "1415125"), (5, "1,5"): (16, "1415129"),      # 6G1,5 (14 151 31) är avaktiverad på e-nummersok.se, kontrollerat 2026-12-27
                (3, "2,5"): (16, "1415135"), (5, "2,5"): (20, "1415137")}


BRYTARE_I_DOSA = ("brytare", "vaxelbrytare", "trappbrytare", "tryckknapp", "tryckknapp4", "dimmer")


def ram_material(pl):
    """Ramar till apparater som den valda serien säljer utan ram.  Apparater med eget
    produktval, befintliga och utanpåliggande räknas inte."""
    serie = kodkopplingar.vald_serie(pl)
    if not serie:
        return []

    def utan_ram(o):
        roll = kodkopplingar.serieroll(o.get("typ"))
        return (not o.get("bef") and not any(o.get(f) for f in kodkopplingar.PRODUKTFALT) and not monteras_utanpa(o, pl)
                and any(x.get("ram") == "separat" for x in serie["roller"].get(roll or "", [])))
    objekt = [o for o in pl.get("objekt", []) if o.get("typ") and not o.get("pts")]
    s = float(pl.get("ritningsskala", CFG["ritningsskala"]))
    fack = [sum(map(utan_ram, ram)) for ram in brytarramar(objekt, s)]
    fack += [(serie.get("dosor") or {}).get(kodkopplingar.serieroll(o["typ"]), 1) for o in objekt if o["typ"] not in RAM_BRYTARE_TYPER and utan_ram(o)]
    rader = []
    for n in sorted({f for f in fack if f}):
        delar = serie["roller"].get(f"ram{n}") or []
        r = {"kategori": "Infälld installation", "post": f"Ram {n}-fack", "antal": fack.count(n), "enhet": "st",
             "anm": "till apparater som säljs utan ram" if delar else f"saknas i serien {serie['namn']} (!)", "tillverkare": "", "artikelnr": "", "e_nr": ""}
        if delar:
            r.update(tillverkare=serie["tillverkare"], artikelnr=delar[0].get("artikelnr", ""), e_nr=delar[0].get("e_nr", ""))
        rader.append(r)
    return rader


def infallt_material(kabelrader, apparatdosor, takdosor):
    """Materialrader för infälld installation i bostad: slang eller rör med ledare ur kabellistans infällda sträckor, och dosor.  Röret räknas utan reserv, ledaren med. Sträckor som saknar längd
    eller vars ledare inte går att läsa räknas inte utan anges i anmärkningen."""
    slang, utan = {}, []
    for r in kabelrader:
        if not r.get("infalld"):
            continue
        m = re.search(r"(\d+)\s*[Gg×xX]\s*(1[,.]5|2[,.]5)(?![\d,.])", str(r.get("kabel") or ""))
        if not m or r.get("langd_m") is None:
            utan.append(r.get("id") or "?")
            continue
        e = slang.setdefault((m.group(2).replace(".", ","), int(m.group(1))), [0.0, 0.0, 0])
        e[0] += (r.get("langd_plan_m") or 0) + (r.get("lodratt_m") or 0)
        e[1] += r["langd_m"]
        e[2] += 1

    def rad(post, antal, enhet, anm):
        return {"kategori": "Infälld installation", "post": post, "antal": antal, "enhet": enhet, "anm": anm}

    rader = []
    for (area, n), (ror, kabel, strackor) in sorted(slang.items()):
        ledare = f"lösa FQ {area} mm²: {round(kabel * n, 1)} m".replace(".", ",")
        vad = f"{strackor} {'sträcka' if strackor == 1 else 'sträckor'}"
        fardig = FARDIG_SLANG.get((n, area))
        if fardig:
            rader.append(rad(f"Färdigdragen slang FQ {n}G{area}, rör {fardig[0]}", round(ror, 1), "m",
                             f"E {fardig[1]}; {vad}; alternativt rör och {ledare}"))
        elif n >= 6:
            rader.append(rad(f"Rör 20 med {n} ledare {area} mm²", round(ror, 1), "m",
                             f"{vad}; {ledare}; dosorna ska ha stutsar för 20-rör"))
        else:
            rader.append(rad(f"Rör med {n} ledare {area} mm²", round(ror, 1), "m",
                             f"ingen färdigdragen variant; {vad}; {ledare}; rördimension inte bestämd"))
    if apparatdosor:
        rader.append(rad("Apparatdosa 70 mm", apparatdosor, "st", "en per infällt uttag, datauttag, lamputtag på vägg, strömbrytare, tryckknapp eller dimmer i bostadsutrymme; termostater ingår inte"))
    if takdosor:
        rader.append(rad("Takdosa 80 mm", takdosor, "st", "en per lamputtag i tak i bostadsutrymme"))
    if utan:
        rader.append(rad("Sträckor som inte är med i mängden", len(utan), "st",
                         "längd eller ledarantal saknas (!): " + ", ".join(utan[:12]) + (" …" if len(utan) > 12 else "")))
    return rader


def kabel_material(kabelrader):
    """Materialrader för kabeln, en per typ, ur kabellistan: det som varken är infällt rör eller klammat utanpå, för de står under sina egna rubriker."""
    typer = {}
    for r in kabelrader:
        if r.get("infalld") or r.get("utanpa"):
            continue
        e = typer.setdefault(str(r.get("kabel") or "ej angiven"), {"m": 0.0, "n": 0, "utan": []})
        e["n"] += 1
        if r.get("langd_m") is None:
            e["utan"].append(r.get("id") or "?")
        else:
            e["m"] += r["langd_m"]
    ut = []
    for typ, e in sorted(typer.items()):
        saknas = len(e["utan"])
        anm = f"{e['n']} {'längd' if e['n'] == 1 else 'längder'} ur kabellistan, med dess reserv och påslag"
        if saknas:
            anm += f"; {saknas} saknar längd och är inte med i metrarna: " + ", ".join(e["utan"][:8]) + (" …" if saknas > 8 else "")
        post = "Kabel, typ ej angiven" if typ == "ej angiven" else f"Kabel {typ}"
        ut.append({"kategori": "Kabel", "post": post, "antal": round(e["m"], 1) if saknas < e["n"] else saknas,
                   "enhet": "m" if saknas < e["n"] else "längder utan mått", "anm": anm})
    return ut


def sakring_material(pl):
    """Centralernas innehåll, ur samma rader som enlinjeschemat ritas från (enlinje_data), så att schema och lista inte går isär:
    gruppsäkringar per storlek och poltal (även grupper vars apparat sitter i centralen, som mediacentralens), jordfelsbrytare,
    överspänningsskydd och PUS-plint. Huvudsäkringen räknas inte: var den sitter framgår inte."""
    antal = {}
    for c in enlinje_centraler(pl):
        for r in enlinje_data(pl, c)["rader"]:
            typ, kod = r.get("typ"), r.get("kod")
            pol = f", {r['pol']}-pol" if str(r.get("pol", "")) not in ("", "1") else ""
            if typ == "grupp":
                vad = {"PSB": "Personskyddsbrytare", "DZ": "Gruppsäkring (diazed)"}.get(kod, "Gruppsäkring")
                sak = r.get("sakring") or ", storlek ej angiven"
                post = f"{vad} {sak}{pol}" if r.get("sakring") else f"{vad}{sak}{pol}"
            elif typ == "jfb":
                post = f"Jordfelsbrytare {r.get('sakring') or ', märkström ej angiven'}{pol}".replace(" ,", ",")
            elif typ == "kedja" and kod in ("LB", "OSP", "PUS"):
                post = {"LB": "Huvudbrytare", "OSP": "Överspänningsskydd", "PUS": "PUS-plint"}[kod]
            else:
                continue
            antal[post] = antal.get(post, 0) + 1
    return [{"kategori": "Central och dosor", "post": post, "antal": n, "enhet": "st",
             "anm": "ur enlinjeschemat; fabrikat och brytarförmåga väljs med centralen"} for post, n in sorted(antal.items(), key=lambda x: _nat(x[0]))]


def utanpa_material(pl, kablar=None):
    """Materialrader för det utanpåliggande: apparater, och kabel som klammas synligt fram till dem."""
    karta = _symbolkarta()
    app = [o for o in _nya(pl)["objekt"] if "x" in o and not o.get("dold") and monteras_utanpa(o, pl)
           and (o.get("typ") in BRYTARE_I_DOSA or (karta.get(o.get("typ")) or {}).get("kategori") == "uttag")]
    if not app and not any(r.get("utanpa") and not r.get("infalld") for r in kablar or []):
        return []
    ut = [{"kategori": "Utanpåliggande installation", "post": "Kapslingar för utanpåliggande montage", "antal": len(app),
           "enhet": "st", "anm": "en kapsling per utanpåliggande uttag och strömbrytare, i stället för apparatdosa; apparaterna står under Uttag"}] if app else []
    if not kablar:
        pid = copy.deepcopy(pl)
        tilldela_id(pid)
        kablar = _kabellista_egen(pid)
    typer = {}
    for r in kablar:
        if r.get("utanpa") and not r.get("infalld") and r.get("langd_m"):
            typer.setdefault(str(r.get("kabel") or "ej angiven"), []).append(r["langd_m"])
    for typ, l in sorted(typer.items()):
        ut.append({"kategori": "Utanpåliggande installation", "post": f"Kabel till utanpåliggande apparater, {'typ ej angiven' if typ == 'ej angiven' else typ}",
                   "antal": round(sum(l), 1), "enhet": "m", "anm": f"{len(l)} {'sträcka' if len(l) == 1 else 'sträckor'}, hela längden: även delen på kabelstege"})
    return ut


@med_berakningsminne
def material(pl):
    """Materialförteckning ur placeringen: [{kategori, post, antal, enhet, anm}].
    Antal räknas ur ritningen. Längder är mått i plan, utan höjd. Inga priser och inga artikelnummer."""
    kodkopplingar.rensa()
    syms = symboler()
    ids = {x["id"] for x in syms}
    kat = {k["id"]: k["namn"] for k in symbolbibliotek()["kategorier"]}
    antal = {}
    _n = _nya(pl)["objekt"]
    for o in _n:
        if o["typ"] in ids and o["typ"] != "moln":      # reservationsmolnet är ingen apparat
            # montaget skiljer raderna bara där ATL-raden beror på det
            nyckel = (o["typ"], "utanpåliggande" if kodkopplingar.har_montagevarianter(o["typ"]) and monteras_utanpa(o, pl) else "infälld")
            prefix = id_prefix(o["typ"], {x["id"]: x for x in syms}) or ""
            nyckel += tuple(kodkopplingar.produkt(pl, o, prefix, monteras_utanpa(o, pl)).values())      # olika produkt ger egen rad: det är den som köps
            antal[nyckel] = antal.get(nyckel, 0) + 1
    rader = [{"kategori": kat.get(x.get("kategori"), "Övrigt"), "post": x["namn"], "typ": x["id"], "montage": k[1], "antal": antal[k],
              "enhet": "st", "anm": "utanpåliggande" if k[1] == "utanpåliggande" else "",      # symbolens anm är interna noter
              **dict(zip(kodkopplingar.PRODUKTFALT, k[2:]))}
             for x in syms for k in sorted(antal) if k[0] == x["id"]]
    def prod(o):      # produkten hör till nyckeln: olika produkt, egen rad
        return tuple(kodkopplingar.produkt(pl, o, id_prefix(o["typ"], {x["id"]: x for x in syms}) or "").values())

    stege = {}
    for o in _n:
        if o["typ"] == "kabelstege" and not o.get("lodrat"):
            langd = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(o["pts"], o["pts"][1:]))
            nyckel = f"{int(o['bredd'])} mm" if o.get("bredd") else (o.get("text") or "").strip()
            e = stege.setdefault((nyckel, prod(o)), [0.0, 0])
            e[0] += langd
            e[1] += 1
    for (t, p), (langd, n) in sorted(stege.items()):
        rader.append({**dict(zip(kodkopplingar.PRODUKTFALT, p)), "kategori": "Kanalisation", "post": "Kabelstege" + (f" {t}" if t else ""),
                      "antal": round(langd / 1000, 1), "enhet": "m",
                      "anm": f"{n} {'sträcka' if n == 1 else 'sträckor'}, längd i plan utan höjd"})
    lod = {}      # lodräta stegar: längden är överkant minus underkant (h_ovre och h), inte längden i plan
    for o in _n:
        if o["typ"] == "kabelstege" and o.get("lodrat"):
            try:
                langd = float(o["h_ovre"]) - float(o.get("h") or 0)
            except (KeyError, TypeError, ValueError):
                langd = None
            e = lod.setdefault((f"{int(o['bredd'])} mm" if o.get("bredd") else "", prod(o)), [0.0, 0, 0])
            e[0] += langd or 0.0
            e[1] += 1
            e[2] += 0 if langd is not None else 1
    for (t, p), (langd, n, saknas) in sorted(lod.items()):
        rader.append({**dict(zip(kodkopplingar.PRODUKTFALT, p)), "kategori": "Kanalisation", "post": "Kabelstege" + (f" {t}" if t else "") + ", lodrät",
                      "antal": round(langd / 1000, 1), "enhet": "m",
                      "anm": f"{n} st, överkant minus underkant" + (f"; {saknas} saknar övre höjd (h_ovre) och räknas som 0 m (!)" if saknas else "")})
    rann = {}
    for o in _n:
        if o["typ"] == "armranna":
            langd = _langd_pts(o["pts"])
            e = rann.setdefault((armranna_bredd(o), prod(o)), [0.0, 0, 0])
            e[0] += langd
            e[1] += 1
            e[2] += max(1, math.ceil(langd / ARMRANNA_LANGD_MM - 1e-9))      # avrundat uppåt per sträcka
    for (b, p), (langd, n, langder) in sorted(rann.items()):
        rader.append({**dict(zip(kodkopplingar.PRODUKTFALT, p)), "kategori": "Kanalisation", "post": f"Armaturskena W70-{b}, Fzv",
                      "antal": round(langd / 1000, 1), "enhet": "m",
                      "anm": f"{n} {'sträcka' if n == 1 else 'sträckor'}, längd i plan utan höjd. "
                             f"{langder} längder à {ARMRANNA_LANGD_MM // 1000} m, avrundat uppåt per sträcka. "
                             "Skarvar, hörn och upphäng ingår inte"})
    ror = {}      # installationsrören på ritningen; en linje som slutar med hänvisning räknas här till den punkt där den är ritad
    for o in _n:
        if o["typ"] in ("tomror", "teleror", "givarror") and not o.get("bef") and len(o.get("pts") or []) >= 2:
            e = ror.setdefault((o["typ"], str(o.get("dim") or "").strip()), [0.0, 0])
            e[0] += _langd_pts(o["pts"])
            e[1] += 1
    for (typ, dim), (langd, n) in sorted(ror.items()):
        namn = {"tomror": "Tomrör", "teleror": "Rör för tele och data", "givarror": "Rör för golvgivare"}[typ]
        rader.append({"kategori": "Kanalisation", "post": f"{namn} {dim} mm" if dim else f"{namn}, diameter ej angiven",
                      "antal": round(langd / 1000, 1), "enhet": "m",
                      "anm": f"{n} {'sträcka' if n == 1 else 'sträckor'}, längd i plan utan upp- och nedgångar"})
    mark = {}
    for o in _n:
        if o["typ"] == "markror" and (o.get("i_mangd") or not slut_hanvisning(o, 1.0)):      # röret fortsätter på en annan ritning och räknas där; `i_mangd` = räknas här ändå (hänvisningen pekar på något som inte ritas, t.ex. bef. elrum)
            langd = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(o["pts"], o["pts"][1:]))
            e = mark.setdefault(int(o["dim"]) if o.get("dim") else 0, [0.0, 0, 0])
            e[0] += langd * markror_antal(o)          # rörlängden: sträckan gånger antalet rör
            e[1] += 1
            e[2] += markror_antal(o)
    for dim, (langd, n, n_ror) in sorted(mark.items()):
        rader.append({"kategori": "Kanalisation", "post": f"Markrör {dim} mm" if dim else "Markrör, diameter ej angiven",
                      "antal": round(langd / 1000, 1), "enhet": "m",
                      "anm": f"{n} {'sträcka' if n == 1 else 'sträckor'}, rör i mark, längd i plan utan nivåskillnader"
                             + (f". {n_ror} rör totalt, längd = sträcka × antal rör" if n_ror != n else "")})
    pid = copy.deepcopy(pl)
    tilldela_id(pid)
    kablar = _kabellista_egen(pid) if pl.get("grupper") or any(o.get("matas_fran") or o.get("typ") in KABELLINJER for o in pl.get("objekt", [])) else []
    rader += kabel_material(kablar) + sakring_material(med_kompletterande(pl))
    med_kabel = {r["grupp"] for r in kablar if r.get("langd_m") is not None}
    for g, r in gruppledningar(pl).items():
        if g in med_kabel:      # gruppens kabel står redan i metrar: den schematiska längden skulle räkna samma sak en gång till
            continue
        rader.append({"kategori": "Gruppledningar", "post": f"Gruppledning {g}", "antal": round(r["langd_mm"] / 1000, 1),
                      "enhet": "m", "anm": "schematisk, vinkelrät sträcka i plan, utan höjd och utan hänsyn till kabelstege"})
    if kabelhojd_bostad(pl) is not None:      # utan bostadshöjd finns inga bostadsutrymmen att räkna infällt i
        bost, karta = _ks_undantag_rutor(pl), _symbolkarta()
        inne = [o for o in _n if "x" in o and not o.get("dold") and any(x0 <= o["x"] <= x1 and y0 <= o["y"] <= y1 for x0, y0, x1, y1, _ in bost)]
        apparater = [o for o in inne if not monteras_utanpa(o, pl) and (o["typ"] in BRYTARE_I_DOSA or all(
            (karta.get(o["typ"]) or {}).get(k) for k in ("fylld_infalld", "mot_vagg")) and karta[o["typ"]].get("kategori") == "uttag"
            or o["typ"] in ("datauttag", "lamputtag_vagg"))]
        rader += infallt_material(kablar or _kabellista_egen(pid), sum(kodkopplingar.dosor(pl, o) for o in apparater), sum(o["typ"] == "lamputtag" for o in inne))
    rader += utanpa_material(pl, kablar)
    rader += ram_material(pl)
    for r in rader:
        if r.get("typ"):      # valda brytarserien: luckor och avvikelser syns i listan och i CSV:n
            nt = kodkopplingar.serienot(pl, r["typ"], r.get("montage", "infälld"), {f: r.get(f, "") for f in kodkopplingar.PRODUKTFALT})
            r["anm"] = "; ".join(x for x in (r["anm"], nt) if x)
        r.update(kodkopplingar.for_rad(r["post"], r.pop("typ", ""), r.pop("montage", "infälld")))
    return kodkopplingar.radprodukter(pl, rader)


def _sv(a):
    return str(a).replace(".", ",")


def exportera_material_csv(pl, mal=None):
    """Skriver CSV."""
    mal = mal or PDF_FIL.with_name(PDF_FIL.stem + "_material.csv")
    mal.parent.mkdir(parents=True, exist_ok=True)
    with open(mal, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Kategori", "Post", "Antal", "Enhet", "Anmärkning"] + kodkopplingar.CSV_RUBRIK + kodkopplingar.PRODUKT_RUBRIK + ["E-nummer"])
        for r in material(pl):
            w.writerow([r["kategori"], r["post"], _sv(r["antal"]), r["enhet"], r["anm"]] + kodkopplingar.csv_varden(r) + [r.get(f, "") for f in kodkopplingar.PRODUKTFALT])
    return mal


# ----------------------------------------------------------------- kabellista: en kabel och en säkring per grupp
UTTAG_PER_KABEL = 5
GRUPPERA_UTTAGSTYPER = ("uttag1", "uttag_dubbel", "uttag_horn", "uttag_tak", "armatur_bank")


def _gruppnamn_nasta(pl, prefix="G"):
    """Nästa lediga namn G<n> (belysning B<n>): fortsätter efter det högsta numret som redan finns (i gruppförteckningen eller på objekt)."""
    finns = set(pl.get("grupper", {})) | {o.get("grupp") for o in pl["objekt"] if o.get("grupp")}
    finns |= set((pl.get("meta") or {}).get("kabel_las") or {})      # ett utlämnat gruppnamn får inte betyda något annat sedan
    n = max([int(m.group(1)) for g in finns for m in [re.fullmatch(prefix + r"(\d+)", str(g))] if m] or [0])
    while True:
        n += 1
        if f"{prefix}{n}" not in finns:
            return f"{prefix}{n}"


def _ljus_indata(pl):
    """Det båda ljusberäkningarna behöver: (modul lj, lampor, rumsmodellens fil, fotometri, regelfilen, fotometrins fil eller None).
    Höjer ValueError med en text för panelen när något saknas."""
    mapp = str(Path(__file__).resolve().parent)
    if mapp not in sys.path:                          # python -I lägger inte skriptmappen i sökvägen
        sys.path.insert(0, mapp)
    import ljusberakning as lj
    modell = Path(CFG.get("rumsmodell") or Path(__file__).resolve().parent / "rumsmodell.json")
    if CFG.get("origo") != "listen_vaggar" and not CFG.get("rumsmodell"):
        raise ValueError("Ljusberäkningen finns bara för projekt med en rumsmodell.")
    if not modell.exists():
        raise ValueError(f"Rumsmodellen saknas: {modell}")
    lampor = lj.lampor_ur_placering(pl)
    if not lampor:
        raise ValueError("Inga allmänarmaturer (linjära) placerade.")
    ldt = MODELL / "armatur.ldt"
    foto = lj.las_ldt(ldt) if ldt.exists() else lj.plats_fotometri(lj.PARAMETRAR["plats_lumen"])
    return lj, lampor, modell, foto, Path(__file__).resolve().parent / "rumsregler.json", (ldt if ldt.exists() else None)


def ljus(pl):
    """Ljusberäkning (ljusberakning.py) för allmänarmaturerna (armlin, armlin_elrum, armlin_nod) i placeringen. Rör ingen fil.
    Armaturens fotometri: filen armatur.ldt i arbetsmappen (Modell) om den finns, annars platshållararmatur."""
    try:
        lj, lampor, modell, foto, regler, _ = _ljus_indata(pl)
        return lj.berakna(lampor, modell, regler, foto, pl.get("ljusparametrar"))
    except ValueError as e:
        return {"fel": str(e)}
    except Exception as e:  # panelen visar felet i stället för att tappa kontakten
        return {"fel": saknat_paket(e) or f"{type(e).__name__}: {e}"}


def _ljusfil(sokvag):
    """Ljusfilen (Eulumdat .ldt eller IES .ies) ur ett `ldt`-fält i `ljusrum`: relativt Modell-mappen, eller relativt `mallar/elplan/` (ljusdata/<tillverkare>/fil,
    så att projektfilen fungerar på varje dator), eller absolut. None om fältet är tomt eller filen saknas."""
    if not sokvag:
        return None
    import bibliotek                  # användarens egna kataloger går före det som ligger med programmet
    egen = bibliotek.sok(sokvag)
    if egen:
        return egen
    for bas in (MODELL, Path(__file__).resolve().parent):
        k = Path(bas) / sokvag
        if k.exists():
            return k
    return None


def ljus_rum(pl, over=None, reflexer=False, framsteg=None):
    """Ljusberäkning per rum för projekt med `ljusrum` i projektfilen: en post per rum {rum (namn i meta.rum), typer (armaturtyper), uteslut (slutna utrymmen i
    rummet), ytor ([{namn, rekt, mal_lx}]: funktioner som utvärderas för sig, t.ex. köksbänk), takhojd_mm (lista med alla kandidater tills höjden är avgjord),
    takhojd_kalla, mal_lx (None tills luxmålet är valt), mal_kalla, ldt (valfri ljusfil, .ldt eller .ies: relativt Modell-mappen eller `mallar/elplan/`)}. Armaturerna är objekten av typerna inom
    rummets kontur. Direktljus utan reflexer; med reflexer=True även Radiance (minuter; slutet rum, reflexfaktorerna är antaganden). Armaturen är platshållare
    (1 000 lm) utan ldt, så resultatet är medelluxen per 1 000 lm och flödet per armatur som ger luxmålet.  (x, y)}, mal {namn: lux}}.
    Ger [] utan `ljusrum`. Fel i en post blir en post med `fel`."""
    cfg = CFG.get("ljusrum") or []
    if not cfg:
        return []
    over = over or {}
    mapp = str(Path(__file__).resolve().parent)
    if mapp not in sys.path:
        sys.path.insert(0, mapp)
    import ljusberakning as lj
    rum = {str(r.get("namn")): r for r in (pl.get("meta") or {}).get("rum") or []}
    mal = over.get("mal") or {}
    ut = []

    def kontur_av(namn):
        z = rum.get(str(namn))
        if not z or not z.get("kontur"):
            raise ValueError(f"«{namn}» finns inte i meta.rum")
        x0, y0, x1, y1 = z["kontur"]
        return [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]

    for e in cfg:
        hojder = [over["takhojd_mm"]] if over.get("takhojd_mm") else list(e.get("takhojd_mm") or [])
        post = {"rum": e.get("rum"), "typer": list(e.get("typer") or []), "takhojd_mm": hojder, "takhojd_kalla": e.get("takhojd_kalla", ""),
                "mal_lx": mal.get(str(e.get("rum")), e.get("mal_lx")), "mal_kalla": e.get("mal_kalla", ""), "resultat": [], "lampor": [], "over": dict(over)}
        try:
            kontur = kontur_av(e.get("rum"))
            post["kontur"] = kontur
            ob = [o for o in pl.get("objekt", []) if o.get("typ") in post["typer"] and not o.get("dold") and not o.get("bef")
                  and kontur[0] <= float(o.get("x", 0)) <= kontur[2] and kontur[1] <= float(o.get("y", 0)) <= kontur[3]]
            flytta = over.get("flytta") or {}
            okanda = [i for i in flytta if i not in {o.get("id") for o in pl.get("objekt", [])}]
            if okanda:
                raise ValueError("flytta: okänt id " + ", ".join(okanda))
            post["lampor"] = [{"id": o.get("id"), "typ": o["typ"], "littera": littera_for(pl, littera_nyckel(o)),
                               "x": flytta.get(o.get("id"), (o["x"], o["y"]))[0], "y": flytta.get(o.get("id"), (o["x"], o["y"]))[1], "rot": o.get("rot", 0)} for o in ob]
            if not ob:
                raise ValueError("inga armaturer av typerna inom rummets kontur")
            if not hojder:
                raise ValueError("takhojd_mm saknas")
            ldt = _ljusfil(e.get("ldt"))
            if ldt:
                foto = lj.las_ies(ldt) if ldt.suffix.lower() == ".ies" else lj.las_ldt(ldt)
            else:
                foto = lj.plats_fotometri(over.get("lumen") or 1000)
            zoner = [kontur_av(n) for n in e.get("uteslut") or []]
            post["uteslut"] = list(e.get("uteslut") or [])
            ytor = []
            for y in e.get("ytor") or []:
                r = y["rekt"]
                ytor.append({"namn": y["namn"], "rekt": [min(r[0], r[2]), min(r[1], r[3]), max(r[0], r[2]), max(r[1], r[3])], "mal_lx": mal.get(y["namn"], y.get("mal_lx"))})
            post["ytor"] = ytor
            lampor = [(l["x"], l["y"], l["rot"]) for l in post["lampor"]]
            for h in hojder:
                plan = {} if e.get("arbetsplan_mm") is None else {"arbetsplan_mm": e["arbetsplan_mm"]}      # posten kan ange beräkningsplanet (korridor: golvet, 0)
                res = lj.berakna_rum(lampor, kontur, foto, {"montagehojd_mm": h, **plan}, post["mal_lx"], zoner, ytor)
                res = {"takhojd_mm": h, **res}
                if reflexer:
                    lr = _reflexer()
                    res["refl"] = lr.berakna_rum(lampor, kontur, zoner, foto, {"takhojd_mm": h, "montagehojd_mm": h, **plan}, post["mal_lx"], ytor, framsteg)
                post["resultat"].append(res)
        except (ValueError, KeyError, TypeError) as ex:
            post["fel"] = f"{type(ex).__name__}: {ex}" if not isinstance(ex, ValueError) else str(ex)
        ut.append(post)
    return ut


def _ljus_stat_rad(namn, st, lm_per_lx=None, mal=None, lm_mal=None):
    s = f"{namn}: Em {st['em']:.0f} lx, Emin {st['emin']:.0f} lx, Uo {st['uo']:.2f}"
    if lm_per_lx:
        s += f"; {lm_per_lx:.1f} lm per armatur ger 1 lx i medelvärde"
    if lm_mal:
        s += f"; mål {mal} lx kräver {lm_mal:.0f} lm per armatur"
    return s.replace(".", ",")


def nodljus_beraknad(pl, over=None, med_behov=True):
    """Nödljusberäkningen (nodljus.py) för projektets `nodljus`-post, eller None när projektet inte har någon. `over` = vad-händer-om."""
    cfg = CFG.get("nodljus")
    if not cfg:
        return None
    mapp = str(Path(__file__).resolve().parent)
    if mapp not in sys.path:
        sys.path.insert(0, mapp)
    import nodljus
    return nodljus.berakna(pl, cfg, over=over, med_behov=med_behov, extra=(MODELL,), littera=littera_alla(pl))


def nodljus_varningar(pl):
    """Fynd ur nödljusberäkningen (SS-EN 1838:2025): lux på utrymningsvägen, bortfall av en armatur, platser som ska belysas, skyltarnas sikt, ljusfil som saknas."""
    try:
        res = nodljus_beraknad(pl, med_behov=False)
    except (ValueError, KeyError, OSError) as e:
        return [f"Nödljus: kan inte räknas ({e})"]
    return res["varningar"] if res else []


def ljus_rum_text(poster):
    """Ljus per rum som text: tal med enhet, vad som inte ingår och vad som är öppet."""
    if not poster:
        return "Projektfilen har ingen ljusrum: ljusberäkningen för bostadsrum är inte påslagen."
    r0 = next((r for p in poster for r in p["resultat"]), None)
    par = r0["parametrar"] if r0 else {}
    med_refl = any(r.get("refl") for p in poster for r in p["resultat"])
    planer = sorted({r["parametrar"].get("arbetsplan_mm", 850) for p in poster for r in p["resultat"]}) or [850]
    rad = [f"Ljusberäkning, direktljus" + (" och med reflexer" if med_refl else " utan reflexer") + f": beräkningsplan {planer[0] if len(planer) == 1 else 'per rum'}{' mm' if len(planer) == 1 else ''}, underhållsfaktor {str(par.get('underhallsfaktor', 0.8)).replace('.', ',')}, "
           f"randzon {par.get('randzon_mm', 500)} mm för rummet som helhet. Utvärderingsytorna (funktionerna) har inget randavstånd. "
           f"Belysning som inte är beräknad (lamputtag, spegelskåp) ingår inte. Skuggning av möbler och inredning ingår inte."]
    ov = next((p["over"] for p in poster if p.get("over")), None)
    if ov:
        rad.append("VAD HÖNDER OM (ändrar varken placeringen eller projektfilen): " + "; ".join(
            [f"{k} {v}" for k, v in ov.items() if v and k != "flytta" and k != "mal"]
            + [f"{i} flyttad till {x:g}, {y:g}" for i, (x, y) in (ov.get("flytta") or {}).items()]
            + [f"mål {n} {lx:g} lx" for n, lx in (ov.get("mal") or {}).items()]))
    for p in poster:
        if p.get("fel"):
            rad += ["", f"{p['rum']}: kan inte räknas ({p['fel']})"]
            continue
        k = p["kontur"]
        rad += ["", f"{p['rum']} ({(k[2] - k[0]) / 1000:.2f} × {(k[3] - k[1]) / 1000:.2f} m".replace(".", ",") + (", utom " + ", ".join(p["uteslut"]) if p.get("uteslut") else "") + ")",
                "  Armaturer: " + ", ".join(f"{l['id']} ({l['littera']}, {l['x']:g}, {l['y']:g})" for l in p["lampor"])]
        for r in p["resultat"]:
            rad.append(f"  Takhöjd {r['takhojd_mm']:g} mm, direktljus, {r['fotometri']['lumen_lampor']:.0f} lm per armatur" + (" (platshållare)" if r["fotometri"]["platshallare"] else "")
                       + (f", beräkningsplan {r['parametrar'].get('arbetsplan_mm', 850):g} mm" if len(planer) > 1 else ""))
            rad.append("    " + _ljus_stat_rad("Hela rummet", r["totalt"], r["lm_per_lx"], p["mal_lx"], r["lm_for_mal"]))
            for y in r["ytor"]:
                rad.append("    " + _ljus_stat_rad(f"{y['namn']} ({(y['rekt'][2] - y['rekt'][0]) / 1000:.1f} × {(y['rekt'][3] - y['rekt'][1]) / 1000:.1f} m)".replace(".", ","),
                                                    y, y["lm_per_lx"], y["mal_lx"], y["lm_for_mal"]))
            if r.get("refl"):
                q = r["refl"]
                rf = q["reflexer"]
                rad.append(f"  Samma med reflexer ({rf['program']}, reflexfaktorer antagna: tak {str(rf['tak']).replace('.', ',')}, vägg {str(rf['vagg']).replace('.', ',')}, "
                           f"golv {str(rf['golv']).replace('.', ',')}, {rf['studsar']} studsar; slutet rum utan dörrar, fönster och inredning; armatur {rf['armaturhojd_mm']} mm över golv; {q['tid_s']:.0f} s)")
                rad.append("    " + _ljus_stat_rad("Hela rummet", q["totalt"], q["lm_per_lx"], p["mal_lx"], q["lm_for_mal"]) + f" (direkt, samma armaturhöjd: {q['direkt']['totalt']['em']:.0f} lx)")
                for y, yd in zip(q["ytor"], q["direkt"]["ytor"]):
                    rad.append("    " + _ljus_stat_rad(y["namn"], y, y["lm_per_lx"], y["mal_lx"], y["lm_for_mal"]) + f" (direkt, samma armaturhöjd: {yd['em']:.0f} lx)")
        rad.append("  Takhöjd: " + (p["takhojd_kalla"] or "källa ej angiven") + "; Luxmål: " + (f"{p['mal_lx']} lx ({p['mal_kalla'] or 'källa ej angiven'})" if p["mal_lx"] else "ej valt"))
    rad += ["", "Luxmålet är inget standardkrav: SS-EN 12464-1:2021 tabell 37 (Restauranger och hotell) har ingen rad för gästrum eller bostad, bara bland annat kök (37.2, 500/1 000 lx, under Restauranger och hotell) och korridor (37.7, 100/150 lx)."]
    return "\n".join(rad)


def ljus_rum_varningar(pl):
    """Varningar för bostadsrummens ljusberäkning och kopplingen mellan littera och beräkning: en armaturtyp med littera som ingen ljusberäkning täcker."""
    poster = ljus_rum(pl)
    if not poster:
        return []
    v = []
    for p in poster:
        if p.get("fel"):
            v.append(f"Ljus {p['rum']}: kan inte räknas ({p['fel']})")
            continue
        brist = []
        if not p["mal_lx"]:
            brist.append("luxmål ej valt")
        if len(p["takhojd_mm"]) > 1:
            brist.append("takhöjd ej avgjord (" + " eller ".join(str(h) for h in p["takhojd_mm"]) + " mm)")
        if any(r["fotometri"]["platshallare"] for r in p["resultat"]):
            brist.append("armaturens fotometri är platshållare (fabrikat ej valt)")
        if brist:
            v.append(f"Ljus {p['rum']}: " + ", ".join(brist))
    tackta = {t for p in poster for t in p["typer"]}
    for typ, lit in littera_alla(pl).items():
        if typ not in tackta and typ not in BELYSNING_LEDNING and lit and any(o.get("typ") == typ and not o.get("dold") for o in pl.get("objekt", [])):
            v.append(f"Littera {lit}: ingen ljusberäkning täcker armaturtypen")
    return v


# ---------- Ljus med reflexer (Radiance): tar minuter, körs i bakgrunden på knapptryck ----------
RAD = {"status": "ingen", "text": "", "start": 0.0, "fel": "", "tid": None, "avbryt": threading.Event(),
       "resultat": None, "resultat_sig": None}
RAD_LAS = threading.Lock()
RAD_SIDOR = ("punkter", "lampor_xy", "lackboxar", "kontur")      # tunga delar som inte skickas till panelen


def _reflexer():
    mapp = str(Path(__file__).resolve().parent)
    if mapp not in sys.path:
        sys.path.insert(0, mapp)
    import ljus_reflexer
    return ljus_reflexer


def _fil_spar(p):
    try:
        s = Path(p).stat()
        return [s.st_mtime_ns, s.st_size]
    except OSError:
        return None


def rad_signatur(pl):
    """Fingeravtryck av allt som reflexberäkningen beror på: armaturernas lägen, parametrarna, fotometrins fil, rumsmodellen
    och regelfilen. Ett resultat med annat fingeravtryck än placeringen just nu är inaktuellt."""
    import hashlib
    lj, lampor, modell, foto, regler, ldt = _ljus_indata(pl)
    lr = _reflexer()
    par = {**lj.PARAMETRAR, **lr.REFL_STD, **(pl.get("ljusparametrar") or {})}
    rå = json.dumps([[[round(x), round(y), round(r, 3)] for x, y, r in lampor], par, [foto.namn, foto.lumen_lampor],
                     _fil_spar(ldt) if ldt else None, _fil_spar(modell), _fil_spar(regler)], sort_keys=True, default=str)
    return hashlib.sha1(rå.encode("utf-8")).hexdigest()


def rad_start(pl):
    """Startar reflexberäkningen i en tråd. ValueError om en redan pågår, om Radiance saknas eller om underlag saknas."""
    lj, lampor, modell, foto, regler, _ = _ljus_indata(pl)
    lr = _reflexer()
    if lr.radiance_mapp() is None:
        raise ValueError("Radiance saknas på datorn. Installera med: python -m pip install pyradiance")
    sig = rad_signatur(pl)
    par = copy.deepcopy(pl.get("ljusparametrar"))
    with RAD_LAS:
        if RAD["status"] == "kor":
            raise ValueError("En reflexberäkning pågår redan.")
        RAD.update(status="kor", text="Startar", start=time.time(), fel="", tid=None, avbryt=threading.Event())
        avbryt = RAD["avbryt"]

    def arbeta():
        try:
            res = lr.berakna(lampor, modell, regler, foto, par, framsteg=lambda t: RAD.update(text=t), avbryt=avbryt)
            with RAD_LAS:
                RAD.update(status="klar", text="Klar", resultat=res, resultat_sig=sig, tid=res["tid_s"])
        except lr.Avbruten:
            with RAD_LAS:
                RAD.update(status="avbruten", text="Avbruten")
        except Exception as e:  # noqa: BLE001
            with RAD_LAS:
                RAD.update(status="fel", text="Fel", fel=saknat_paket(e) or f"{type(e).__name__}: {e}")

    threading.Thread(target=arbeta, daemon=True, name="reflexberakning").start()
    return rad_status(pl)


def rad_avbryt():
    with RAD_LAS:
        if RAD["status"] == "kor":
            RAD["avbryt"].set()
            RAD["text"] = "Avbryter"
    return {"ok": True}


def rad_status(pl):
    """Status för panelen. resultat saknar de tunga delarna; aktuell är sann när resultatet gäller placeringen just nu."""
    try:
        sig = rad_signatur(pl)
    except Exception:  # noqa: BLE001  (placeringen saknar armaturer eller underlag: inget att jämföra med)
        sig = None
    with RAD_LAS:
        s = {"status": RAD["status"], "text": RAD["text"], "fel": RAD["fel"], "tid": RAD["tid"],
             "forlopp_s": round(time.time() - RAD["start"]) if RAD["status"] == "kor" else None, "resultat": None, "aktuell": False}
        r = RAD["resultat"]
        if r:
            s["resultat"] = {k: v for k, v in r.items() if k not in RAD_SIDOR}
            s["aktuell"] = sig is not None and sig == RAD["resultat_sig"]
        return s


def rad_pdf(pl, mal=None):
    """Skriver rapporten för det resultat som finns (även ett inaktuellt: rapporten beskriver vad som räknades, med datum).
    UTAN mal= hamnar filen i projektets standardmapp bredvid de andra utskrifterna; prov anger ALLTID mal=."""
    with RAD_LAS:
        res = copy.deepcopy(RAD["resultat"])
    if not res:
        raise ValueError("Det finns ingen reflexberäkning att skriva ut. Kör den först.")
    m = pl.get("meta", {})
    info = {"projekt": CFG.get("projekt_rad") or CFG["namn"], "status": m.get("status", "Preliminär"), "ritad_av": m.get("ritad_av", "")}
    mal = mal or PDF_FIL.with_name(PDF_FIL.stem + "_ljusberakning.pdf")
    _reflexer().rapport_pdf(res, info, mal)
    return mal


def gruppera_uttag(pl):
    """Delar in uttag som SAKNAR grupp i nya grupper om högst UTTAG_PER_KABEL. Ändrar pl på plats (grupp på objekten och
    nya poster i pl['grupper']); befintliga grupper och objekt som redan har grupp rörs aldrig. Ordning: närmaste granne,
    med start i första centralen (finns ingen: det uttag som ligger längst upp till vänster i planen, x och sedan y).
    Säkringsfältet lämnas tomt. Returnerar {"nya_grupper": [...], "uttag": n, "central": bool, "utan_grupp_kvar": {...}}."""
    alla = [o for o in pl["objekt"] if o["typ"] in GRUPPERA_UTTAGSTYPER and not o.get("grupp") and not o.get("bef")]
    cen = [o for o in pl["objekt"] if o["typ"] == "central"]
    pl.setdefault("grupper", {})
    nya = []
    for rest in ([o for o in alla if o["typ"] != "uttag_tak"], [o for o in alla if o["typ"] == "uttag_tak"]):      # vägguttag för sig, takuttag för sig
        if not rest:
            continue
        if cen:
            cur = (cen[0]["x"], cen[0]["y"])
        else:
            forsta = min(rest, key=lambda o: (o["x"], o["y"]))
            cur = (forsta["x"], forsta["y"])
        kedja = []
        while rest:
            n = min(rest, key=lambda o: (abs(o["x"] - cur[0]) + abs(o["y"] - cur[1]), o["x"], o["y"]))
            rest.remove(n)
            kedja.append(n)
            cur = (n["x"], n["y"])
        for i in range(0, len(kedja), UTTAG_PER_KABEL):
            g = _gruppnamn_nasta(pl)
            pl["grupper"][g] = {"sakring": "", "matar": ""}
            for o in kedja[i:i + UTTAG_PER_KABEL]:
                o["grupp"] = g
            nya.append(g)
    kvar = {}
    for o in pl["objekt"]:
        if o["typ"] in ("uttag3",) and not o.get("grupp") and not o.get("bef"):
            kvar["uttag3"] = kvar.get("uttag3", 0) + 1
    return {"nya_grupper": nya, "uttag": sum(1 for o in pl["objekt"] if o.get("grupp") in nya), "central": bool(cen),
            "utan_grupp_kvar": kvar}


BELYSNING_NORMAL = ("armlin", "armlin_elrum", "armlin_nod", "armatur", "armatur_kok", "armatur_hall", "armatur_wcd", "armatur_pir", "armatur_spegel", "armatur_vagg", "armatur_vagg_dorr",
                    "armpanel", "armpanel_ip65", "armpanel_ip65_dali", "armpanel_pir")
BELYSNING_NOD = ("nodbel", "nodbel_vagg", "skylt")             # fristående nödbelysning (i tak eller på vägg) och utrymningsskyltar
BELYSNING_LEDNING = ("ljussignal", "lamputtag", "lamputtag_vagg", "rorutlopp_vagg", "armatur_spegel_enkel")


def _armatur_klass(o):
    """'nod' (fristående nödbelysning och utrymningsskyltar), 'ute' (armatur som är markerad Utomhus: fasad, dörrlampor) eller 'tak'
    (all övrig belysning, inomhus)."""
    if o["typ"] in BELYSNING_NOD:
        return "nod"
    return "ute" if o.get("ute") else "tak"


def _belysning_grans(meta, klass):
    """Högst antal armaturer i en grupp av slaget 'tak', 'ute' eller 'nod', ur placeringens meta, eller None (ingen gräns).
    meta.armaturer_per_grupp gäller taket och är grundvärdet; meta.armaturer_per_grupp_ute och _nod gäller bara om de är angivna."""
    for nyckel in ((f"armaturer_per_grupp_{klass}",) if klass != "tak" else ()) + ("armaturer_per_grupp",):
        try:
            v = int((meta or {}).get(nyckel) or 0)
        except (TypeError, ValueError):
            v = 0
        if v > 0:
            return v
    return None


def _jamna_delar(n, gräns):
    """Storlekar för n armaturer i så få grupper som gränsen tillåter, så lika stora som möjligt (de större först): 25 med gräns 10
    ger [9, 8, 8], inte [10, 10, 5]. Utan gräns en grupp."""
    k = max(1, -(-n // gräns)) if gräns else 1
    return [n // k + (1 if i < n % k else 0) for i in range(k)]


def gruppera_belysning(pl):
    """Tre slag delas var för sig (_armatur_klass): taket (linjära armaturer, med eller utan nödljus, och övriga
    armaturer inomhus), utomhus (armaturer markerade Utomhus) och nöd (fristående nödbelysning och utrymningsskyltar).
    Inom varje slag ordnas armaturerna som en kedja, närmaste granne från första centralen (armaturer på samma ränna ligger i följd), och
    kedjan delas i så få grupper som gränsen tillåter och så lika stora som möjligt (_jamna_delar), så att grannar hamnar i samma grupp.
    Gränsen sätts i placeringens meta (_belysning_grans): armaturer_per_grupp för taket, och _ute och _nod om de ska vara andra tal.
    Den beror på armaturdata (antal per automatsäkring) och kabeldimensionen (1,5 eller 2,5 mm² efter sträckan). Utan gräns läggs ett slag
    i en grupp. Taket är en 5-ledare från armatur till armatur där de två sista ledarna är DALI, så kabeln är både matning och DALI-slinga;
    en ränna med fler armaturer än gränsen delas därför, med en kabel i rännan per grupp. Brytare grupperas inte.
    Ändrar pl på plats; befintliga grupper och objekt med grupp rörs inte. Säkringsfältet lämnas tomt.
    Returnerar {"nya_grupper": [...], "armaturer": n, "central": bool, "per_grupp": gränsen för taket eller None,
    "per_klass": {"tak": [storlekar], "ute": [...], "nod": [...]} (bara slag som fick grupper), "utanfor_ranna": antal armaturer som
    inte ligger på en ränna och inte är markerade Utomhus i ett projekt som har rännor (de räknas som tak)}."""
    alla = pl.get("_objekt_alla", pl["objekt"])
    rannor = [o["pts"] for o in alla if o.get("typ") == "armranna" and len(o.get("pts", [])) >= 2]
    cen = [o for o in pl["objekt"] if o["typ"] == "central"]
    meta = pl.get("meta", {})
    pl.setdefault("grupper", {})
    nya, per_klass = [], {}
    utanfor = 0
    for klass in ("tak", "ute", "nod"):
        rest = [o for o in pl["objekt"] if o["typ"] in BELYSNING_NORMAL + BELYSNING_NOD and not o.get("grupp") and not o.get("bef")
                and _armatur_klass(o) == klass]
        if not rest:
            continue
        if klass == "tak" and rannor:
            utanfor = sum(1 for o in rest if o["typ"] == "armatur"
                          and not any(_avstand_till_linje((o["x"], o["y"]), p) <= ARM_PA_RANNA_TOLERANS_MM for p in rannor))
        enheter = {}
        for o in rest:
            r = next((i for i, p in enumerate(rannor) if _avstand_till_linje((o["x"], o["y"]), p) <= ARM_PA_RANNA_TOLERANS_MM), None)
            enheter.setdefault(("r", r) if r is not None else ("o", id(o)), []).append(o)
        enh = list(enheter.values())
        if cen:
            cur = (cen[0]["x"], cen[0]["y"])
        else:
            f = min(rest, key=lambda o: (o["x"], o["y"]))
            cur = (f["x"], f["y"])
        kedja = []
        while enh:
            e = min(enh, key=lambda u: (min(abs(o["x"] - cur[0]) + abs(o["y"] - cur[1]) for o in u), u[0]["x"], u[0]["y"]))
            enh.remove(e)
            while e:
                n = min(e, key=lambda o: (abs(o["x"] - cur[0]) + abs(o["y"] - cur[1]), o["x"], o["y"]))
                e.remove(n)
                kedja.append(n)
                cur = (n["x"], n["y"])
        storlekar = _jamna_delar(len(kedja), _belysning_grans(meta, klass))
        per_klass[klass] = storlekar
        i = 0
        for st in storlekar:
            g = _gruppnamn_nasta(pl, "B")
            pl["grupper"][g] = {"sakring": "", "matar": ""}
            for o in kedja[i:i + st]:
                o["grupp"] = g
            i += st
            nya.append(g)
    return {"nya_grupper": nya, "armaturer": sum(1 for o in pl["objekt"] if o.get("grupp") in nya), "central": bool(cen),
            "per_grupp": _belysning_grans(meta, "tak"), "per_klass": per_klass, "utanfor_ranna": utanfor}


STYR_TYPER = ("brytare", "vaxelbrytare", "trappbrytare", "tryckknapp")
STYR_KABEL = "EQLQ 3G1,5"
STYR_SAKRING = "-"


def _styrgrupp(info):
    """Gruppen är en styrgrupp (en slinga av tryckknappar, inte en matning). Märket sätts av gruppera_styrning och ligger i gruppens info."""
    return bool((info or {}).get("styr"))


def gruppera_styrning(pl):
    """Ett utrymme är ett ritat rum (meta.rum,
    rum_for); allt som ligger utanför ritade rum räknas som ett enda utrymme, så i ett projekt utan ritade rum blir alla brytare en slinga.
    Gäller brytare och växelbrytare; dimmer och närvarogivare grupperas inte. Brytarna ordnas som en kedja, närmaste granne från första
    centralen: kabeln ritas och räknas som en kedja från centralen genom brytarna, en rad per sträcka, utan returen tillbaka till centralen.
    
    Vilka belysningsgrupper gruppen styr (styr_grupper) och vilka Plejd-enheter som ligger i kedjan (styr_via) sätts inte här, för det går inte att
    räkna fram ur rum och typ (hallens utrymme innehåller också utomhusbelysning och nödljus): de anges för gruppen, se enlinje_data.
    Ändrar pl på plats; befintliga grupper och objekt med grupp rörs inte.
    Returnerar {"nya_grupper": [...], "brytare": n, "central": bool, "per_rum": [{"rum", "grupp", "antal"}], "utanfor_rum": antal brytare
    utanför ritade rum, "har_rum": bool}."""
    cen = [o for o in pl["objekt"] if o["typ"] == "central"]
    pl.setdefault("grupper", {})
    rest = [o for o in pl["objekt"] if o["typ"] in STYR_TYPER and not o.get("grupp") and not o.get("bef")]
    per_rum = {}
    for o in rest:
        per_rum.setdefault(rum_for(pl, o["x"], o["y"]), []).append(o)
    rum_ritade = [str(r.get("namn", "")) for r in (pl.get("meta") or {}).get("rum") or []]
    ordning = [n for n in dict.fromkeys(rum_ritade) if n in per_rum] + ([""] if "" in per_rum else [])
    nya, rader = [], []
    for rum in ordning:
        kvar = list(per_rum[rum])
        cur = (cen[0]["x"], cen[0]["y"]) if cen else min(((o["x"], o["y"]) for o in kvar))
        kedja = []
        while kvar:
            n = min(kvar, key=lambda o: (abs(o["x"] - cur[0]) + abs(o["y"] - cur[1]), o["x"], o["y"]))
            kvar.remove(n)
            kedja.append(n)
            cur = (n["x"], n["y"])
        g = _gruppnamn_nasta(pl, "S")
        pl["grupper"][g] = {"sakring": "", "matar": ("Tryckknappar " + rum).strip(), "kabel": STYR_KABEL, "styr": True}
        for o in kedja:
            o["grupp"] = g
        nya.append(g)
        rader.append({"rum": rum, "grupp": g, "antal": len(kedja)})
    return {"nya_grupper": nya, "brytare": len(rest), "central": bool(cen), "per_rum": rader,
            "utanfor_rum": len(per_rum.get("", [])), "har_rum": bool(rum_ritade)}


def kabelhojd(pl):
    """(höjd i mm över golv, källa) där lösa kablar löper: meta.kabelhojd om den är angiven (ett värde någon satt för projektet väljs
    aldrig bort tyst), annars kabelstegens underkant (hojd_av) när alla stegar ligger på samma höjd. (None, "") när ingen är satt.
     
     Koden antar inget värde."""
    try:
        h = float((pl.get("meta") or {}).get("kabelhojd"))
        return (int(h) if h == int(h) else h), "angiven för projektet"
    except (TypeError, ValueError):
        pass
    alla = pl.get("_objekt_alla", pl["objekt"])
    steg = [h for h in (hojd_av(pl, o) for o in alla if o.get("typ") == "kabelstege" and not o.get("bef") and not o.get("lodrat")) if h is not None]
    if len(set(steg)) > 1:
        hojder = sorted(set(steg))
        return None, "kabelstegarna ligger på olika höjd: " + " och ".join(tusental(h) for h in hojder) + " mm"
    return (steg[0], "kabelstegens underkant") if steg else (None, "")


def kabelreserv(pl):
    """Reserv i mm per kabeländ ur meta.kabelreserv; 0 när den inte är angiven (fotnoten säger då att reserv inte ingår)."""
    try:
        r = float((pl.get("meta") or {}).get("kabelreserv"))
    except (TypeError, ValueError):
        return 0
    return max(0, int(r) if r == int(r) else r)


def kabelreserv_central(pl):
    """Reserv i mm för kabeländen vid centralen ur meta.kabelreserv_central; samma som i andra änden (kabelreserv) när den inte är angiven."""
    try:
        r = float((pl.get("meta") or {}).get("kabelreserv_central"))
    except (TypeError, ValueError):
        return kabelreserv(pl)
    return r if 0 <= r <= 100000 else kabelreserv(pl)


def kabelpaslag(pl):
    """Påslag i procent på hela den räknade längden (ledning, lodrätt och reserv) ur meta.kabelpaslag; 0 när det inte är angivet."""
    try:
        p = float(str((pl.get("meta") or {}).get("kabelpaslag")).replace(",", "."))
    except ValueError:
        return 0.0
    return p if 0 < p <= 100 else 0.0


def utan_paslag(pl):
    """pl utan meta.kabelpaslag."""
    return {**pl, "meta": {k: v for k, v in (pl.get("meta") or {}).items() if k != "kabelpaslag"}} if kabelpaslag(pl) else pl


def kabelhojd_bostad(pl):
    """Höjd i mm över golv dit en kabel går upp inne i ett bostadsutrymme (meta.kabelhojd_bostad), eller None när den inte är angiven. 
    Bostadsutrymmena är rummen i meta.rum som _ks_undantag_rutor känner igen. Ett projekt utan värdet räknar som förut: kabelstegens höjd (kabelhojd)
    gäller alla kablar, och regeln om kablar i samma väggrad (_kabellista_egen) är avstängd."""
    try:
        h = float((pl.get("meta") or {}).get("kabelhojd_bostad"))
    except (TypeError, ValueError):
        return None
    return int(h) if h == int(h) else h


def _pa_ranna(pl, o):
    """Ligger objektets mitt högst ARM_PA_RANNA_TOLERANS_MM från en armaturrännas linje? (Samma test som armatur_pa_ranna.)"""
    alla = pl.get("_objekt_alla", pl["objekt"])
    return any(_avstand_till_linje((o["x"], o["y"]), r["pts"]) <= ARM_PA_RANNA_TOLERANS_MM
               for r in alla if r.get("typ") == "armranna" and len(r.get("pts", [])) >= 2)


def _forlang(ben, o, start):
    """Hur långt längs ledningens ände-sträcka komponentens mitt ligger bortom ledningens ände, i mm (0 om inte bortom). Ledningen ritas
    ANSL_SKILJ_PAPPER före uttagets mitt när den går ut och in i rät vinkel; kabeln går till mitten, så den biten räknas med."""
    if len(ben) < 2:
        return 0
    e, q = (ben[0], ben[1]) if start else (ben[-1], ben[-2])
    dx, dy = e[0] - q[0], e[1] - q[1]
    L = math.hypot(dx, dy)
    if L < 1e-9 or "x" not in o:
        return 0
    return max(0.0, ((o["x"] - e[0]) * dx + (o["y"] - e[1]) * dy) / L)


SAKNAD_LANGD = "!"


def _m_text(mm):
    return str(round(mm / 1000.0, 1)).replace(".", ",")


_KABEL_ANTAL_AREA = re.compile(r"(?<![\d,])(\d+) × (\d+(?:,\d+)?) mm²( Cu(?: PVC| PEX)?)?")
KABEL_CU_FRAN_MM2 = 16


def _k3_ersatt(m):
    area = float(m.group(2).replace(",", "."))
    return f"{m.group(1)}G{m.group(2)}" + ((m.group(3) or "") if area >= KABEL_CU_FRAN_MM2 else "")


def kabel_k3(kabel):
    """Materialet (Cu, och isoleringen som kabelberäkningen skriver efter det) anges bara från
    16 mm²: tunnare kablar finns bara i koppar."""
    return _KABEL_ANTAL_AREA.sub(_k3_ersatt, str(kabel or ""))


_TYPKOD = re.compile(r"\b(?!PVC\b|PEX\b|EMC\b)[A-Z][A-Z0-9]{2,}\b")          # typbeteckningen i en kabeltext: FXQJ, AXQJ, EQLQ, MXQ, N1XE


def kabel_utan_material(text):
    """Så att det är överflödig info. Och en
    felkälla ifall vi skriver fel.» Text utan typbeteckning lämnas, för där är materialet den enda uppgiften."""
    s = str(text or "").strip()
    return re.sub(r"\s+(?:Cu|Al)\b", "", s) if _TYPKOD.search(s) else s


def kabel_utan_typ(text):
    """Typen bar materialet (kabel_utan_material): vid area från KABEL_CU_FRAN_MM2 skrivs det i stället, Al för en typ som börjar på A,
    annars Cu. Text utan typbeteckning före ledare och area lämnas som den är."""
    s = str(text or "").strip()
    m = _KABEL_DIM.search(s)
    if not m or not _TYPKOD.search(s[:m.start()]):
        return s
    typ, rest = s[:m.start()].strip(), s[m.start():]
    if float(m.group(2).replace(",", ".")) >= KABEL_CU_FRAN_MM2 and not re.search(r"\b(?:Cu|Al)\b", rest):
        rest += " Al" if typ.upper().startswith("A") else " Cu"
    return rest


def grupp_kabeltext(info):
    """Gruppens kabel som den står i alla underlag: kabeltypen (modellen, t.ex. MXQ Easy) och kabeln (ledare och area, t.ex.
    5G6), i den ordningen. Båda bor i grupptabellen; kabelberäkningen skriver bara kabeln, så modellen står kvar när arean
    räknas om. Ledare och area skrivs i K3-formen (kabel_k3) i alla underlag, så formen styrs här och inte per handling.
    Standardtypen (projektfilens `kabeltyp_standard`, t.ex. EQLQ) skrivs inte per grupp: den står en gång på kabellistan
    (`kabeltyp_not`), och bara en avvikande typ skrivs på sin rad. Planen skriver dimensionen och hänvisar till kabellistan."""
    info = info or {}
    typ = str(info.get("kabeltyp") or "").strip()
    standard = str(CFG.get("kabeltyp_standard") or "").strip()
    if typ and typ.casefold() == standard.casefold():
        typ = ""
    kabel = kabel_k3(str(info.get("kabel") or "").strip())
    if typ:
        return kabel_utan_material(f"{typ} {kabel}".strip())
    if standard:
        kabel = re.sub(r"\s+Cu\b", "", kabel)
    return kabel


def strackans_kabeltext(info, ledare):
    """"""
    info = info or {}
    kabel = str(info.get("kabel") or "").strip()
    m = _KABEL_DIM.search(kabel)
    try:
        n = int(ledare or 0)
    except (TypeError, ValueError):
        return ""
    if not m or n <= int(m.group(1)):
        return ""
    return grupp_kabeltext({**info, "kabel": kabel[:m.start(1)] + str(n) + kabel[m.end(1):]})


def strackans_egen_kabel(info, avvik):
    """Står typen i texten lyfts den ut och prövas som gruppens: en
    typ lika med standardtypen skrivs inte på raden, en annan gör det. Utan typ i texten gäller gruppens typ."""
    m = _KABEL_DIM.search(avvik)
    typ = avvik[:m.start()].strip() if m else ""
    if typ and _TYPKOD.search(typ):
        return kabel_utan_material(grupp_kabeltext({**(info or {}), "kabeltyp": typ, "kabel": avvik[m.start():]}))
    typad = {"kabeltyp": ""} if _TYPKOD.search(avvik) else {}
    return kabel_utan_material(grupp_kabeltext({**(info or {}), **typad, "kabel": avvik}))


KABEL_AREOR = (1.5, 2.5, 6, 10, 16)
KABEL_MAX_I_N = 32          # frånkopplingstiden 0,4 s gäller gruppledning högst 32 A (SEK Handbok 421 utg 5, s. 69)
KABEL_KNIPPE = 3            # antagen anhopning vid strömtåligheten: tre kablar tillsammans på stegen (faktor 0,82)
_KABEL_DIM = re.compile(r"(\d+)\s*(?:×|x|G)\s*(\d+(?:[.,]\d+)?)", re.I)


KOPPAR_RHO = 0.0225      # ohm·mm²/m, räknevärde för kopparledare i drift; används bara när R-tabellen inte är ifylld


def kabel_r_mohm(area):
    """Resistans i mOhm/m för en kopparledare: ur kabeltabellen, annars räknad ur resistiviteten."""
    _kabelmotor()
    import kabeltabeller
    return (kabeltabeller.R_CU.get(area) or (None,))[0] or 1000.0 * KOPPAR_RHO / area


def spanningsfall_pct(area, strom, langd_m, fas):
    """Spänningsfall i procent i koppar (resistivt, cos phi 1): 230 V enfas eller 400 V trefas."""
    k, u = (math.sqrt(3), 400.0) if fas == 3 else (2.0, 230.0)
    return 100.0 * k * strom * langd_m * kabel_r_mohm(area) / 1000.0 / u


def kabel_grans_m(i_n, area):
    """Längsta längd i meter för en gruppledning med dvärgbrytare C och i_n A i koppar med area mm² (fasledare och PE lika stora)
    så att felbortkopplingen håller: Zef <= 0,95 · U0 / Ia (SEK Handbok 421 utg 5, formel D.5), U0 230 V, Ia = 10 · In (C-kurva, tabell
    D.8), zphPE = 2 · R1 vid 70 °C (tabell 10.8 i kabeltabeller.py; stämmer med tabell D.6: 29,6 och 17,8 mΩ/m för 1,5 och 2,5 mm²).
    ZefM (nätet och kabeln uppströms centralen) är okänd och ingår inte, så gränsen är något för gynnsam."""
    _kabelmotor()
    import kabeltabeller
    zph = 2 * kabel_r_mohm(area) / 1000.0
    return 0.95 * 230.0 / (10.0 * i_n) / zph


def _kabel_min_area(i_n, fas):
    """Minsta area ur strömtåligheten (kabelmotorn, E-stege, Cu PVC, KABEL_KNIPPE kablar tillsammans) för dvärgbrytare i_n A."""
    km = _kabelmotor()
    r = km.dimensionera(strom=i_n, langd=0, fas=fas, skydd_in=int(i_n), grupp_antal=KABEL_KNIPPE)
    return r.get("area") if r.get("ok") else None


def grupp_langd_m(pl):
    """{grupp: längd i meter} ur kabellistan: summan av gruppens sträckor, lodrät sträcka och reserv med när de är angivna
    (langd_m), annars sträckan i plan. En grupp med egen, förgrenad dragning räknar vägen från centralen till den bortersta punkten
    (vag_m). Ingår en sträcka utan längd (central saknas) ingår gruppen inte."""
    sum_, ofullst = {}, set()
    pl = utan_paslag(pl)
    for r in kabellista(pl, data=False):
        g = r.get("grupp")
        v = r.get("langd_m") if r.get("langd_m") is not None else r.get("langd_plan_m")
        if v is None:
            ofullst.add(g)
        elif "vag_m" in r:
            sum_[g] = max(sum_.get(g, 0.0), r["vag_m"])
        else:
            sum_[g] = sum_.get(g, 0.0) + float(v)
    return {g: v for g, v in sum_.items() if g not in ofullst}


def grupp_kabelkrav(pl, utan_tabell=False):
    """{grupp: {i_n, fas (1, 3 eller None), langd_m, area, grans_m, marginal_pct}} för projektets grupper med säkring högst 32 A och känd
    längd. area är den minsta av KABEL_AREOR som klarar både strömtåligheten (_kabel_min_area) och felbortkopplingen på gruppens längd
    (kabel_grans_m); None när ingen av dem gör det. Spänningsfallet ingår inte: det kräver gruppens verkliga last, som inte är angiven."""
    _kabelmotor()
    import kabeltabeller
    har_tabell = any(v[0] for v in kabeltabeller.R_CU.values())
    if not har_tabell and not utan_tabell:      # inga tabellvärden ifyllda (OpenElplan från start): inga kablar föreslås eller skrivs
        return {}
    langd = grupp_langd_m(pl)
    ut = {}
    for g in _gruppnamn(pl):
        info = pl.get("grupper", {}).get(g, {})
        i_n = _sak_ampere(info.get("sakring"))
        if not i_n or i_n > KABEL_MAX_I_N or g not in langd:
            continue
        fas = int(_grupp_fas(info) or 0) or None
        lag = _kabel_min_area(i_n, fas or 1) if har_tabell else None
        val = next((a for a in KABEL_AREOR if a >= (lag or 0) and langd[g] <= kabel_grans_m(i_n, a)), None)
        gr = kabel_grans_m(i_n, val) if val else None
        ut[g] = {"i_n": i_n, "fas": fas, "langd_m": round(langd[g], 1), "area": val, "grans_m": round(gr, 1) if gr else None,
                 "marginal_pct": round(100 * (gr - langd[g]) / gr) if gr else None}
    return ut


def _kabel_area_text(a):
    return f"{a:g}".replace(".", ",")


def grupp_kabel_skriv(pl):
    """Rör aldrig en kabel som redan har en dimension. Fas saknas den för antas enfas (armaturer, skyltar
    och dubbla uttag) och skrivs som kfas, så att antalet ledare och Pol-kolumnen visar samma sak. Ger [(grupp, kabel, fas_antagen)]."""
    ut = []
    for g, k in grupp_kabelkrav(pl).items():
        info = pl.setdefault("grupper", {}).setdefault(g, {})
        if not k["area"] or re.search(r"\d", str(info.get("kabel") or "")):
            continue
        antagen = k["fas"] is None
        fas = k["fas"] or 1
        info["kabel"] = f"{3 if fas == 1 else 5} × {_kabel_area_text(k['area'])} mm² Cu"
        if antagen:
            info.setdefault("kabelindata", {})["kfas"] = "1"
        ut.append((g, info["kabel"], antagen))
    return ut


def _dec1(x):
    return f"{x:.1f}".replace(".", ",")


def psa_varningar(pl):
    """En PSA har eget jordfelsskydd och ligger
    inte under en jordfelsbrytare, så psa och jfb på samma grupp varnas; en PSA utan säkring saknar märkström."""
    v = []
    for g in _gruppnamn(pl):
        info = pl.get("grupper", {}).get(g, {})
        if not info.get("psa"):
            continue
        if str(info.get("jfb", "")).strip():
            v.append(f"Grupp {g}: personskyddsautomat (psa) och jordfelsbrytare ({info['jfb']}) på samma grupp; en PSA har eget jordfelsskydd, ta bort ena")
        if not str(info.get("sakring", "")).strip():
            v.append(f"Grupp {g}: personskyddsautomat utan märkström (säkring saknas)")
    return v


def kabel_langd_varningar(pl):
    """"""
    v = []
    krav = grupp_kabelkrav(pl)
    for g in _gruppnamn(pl):
        kab = str(pl.get("grupper", {}).get(g, {}).get("kabel") or "").strip()
        if kab and not re.search(r"\d", kab):
            v.append(f"Kabel för grupp {g}: «{kab}» anger ingen ledare och area (skriv t.ex. 3G1,5)")
            continue
        m = _KABEL_DIM.search(kab)
        k = krav.get(g)
        if not (m and k):
            continue
        area = float(m.group(2).replace(",", "."))
        try:
            gr = kabel_grans_m(k["i_n"], area)
        except KeyError:
            continue
        if k["langd_m"] > gr:
            v.append(f"Kabel för grupp {g}: {kabel_k3(kab)} klarar inte felbortkopplingen på {_dec1(k['langd_m'])} m med {k['i_n']:g} A (längst {_dec1(gr)} m)"
                     + (f"; minst {_kabel_area_text(k['area'])} mm²" if k["area"] else ""))
        elif (gr - k["langd_m"]) / gr < 0.15:
            v.append(f"Kabel för grupp {g}: {kabel_k3(kab)} har {_dec1(gr - k['langd_m'])} m kvar till felbortkopplingsgränsen ({_dec1(k['langd_m'])} av {_dec1(gr)} m, "
                     f"{k['i_n']:g} A); lodrät sträcka och reserv ingår bara när de är angivna")
    return v


_HUVUD = {"nyckel": None, "pl": None}


def _huvudritningens_placering():
    """Där bor grupperna och centralerna som kablarna på den andra ritningen kommer från.
    None för huvudritningen själv och när filen inte går att läsa."""
    id_ = str(CFG.get("_id") or "")
    if "/" not in id_:
        return None
    fil = UPPDRAG_ROT / id_.split("/")[0] / CFG_NAMN
    try:
        c = komplettera(las_projektfil(fil))
        pf = Path(c["arbetsmapp"]) / c["placering_fil"]
        nyckel = (str(pf), pf.stat().st_mtime_ns)
        if _HUVUD["nyckel"] != nyckel:
            _HUVUD.update(nyckel=nyckel, pl=json.loads(pf.read_text(encoding="utf-8")))
        return _HUVUD["pl"]
    except (OSError, ValueError, KeyError):
        return None


def kabel_fran(pl, nyckel):
    """(text, var) för kabeln som en kraftkabel pekar på med fältet kabel_fran: en grupp (grupptabellens kabeltyp och kabel) eller
    ett objekt som matas (central, undercentral, matarskåp, ställverk: egenskapen matning; växelriktare: ac_kabel), eller en kabellinje
    som bär sin kabel själv i fältet kabel (fiberkabeln i plan 1, som tele mark pekar på; 2026-12-05). Söks i planen och
    sedan i uppdragets huvudritning. var är "planen" eller "huvudritningen", None när nyckeln inte finns; text "" när den finns men
    ingen kabel är angiven."""
    nyckel = str(nyckel or "").strip()
    for p, var in ((pl, "planen"), (_huvudritningens_placering(), "huvudritningen")):
        if not nyckel or not p:
            continue
        g = (p.get("grupper") or {}).get(nyckel)
        if isinstance(g, dict):
            return grupp_kabeltext(g), var
        for o in p.get("_objekt_alla", p.get("objekt", [])):
            if o.get("id") == nyckel and o.get("typ") in KOPPLINGSTYPER:
                eg = o.get("egenskaper") or {}
                return kabel_utan_material(eg.get("ac_kabel" if o["typ"] == "vaxelriktare" else "matning")), var
            if o.get("id") == nyckel and o.get("typ") in KABELLINJER and not str(o.get("kabel_fran") or "").strip():
                return str(o.get("kabel") or "").strip(), var      # kabellinjen som bär kabeln själv (fältet kabel); den som pekar hit hoppas över
    return "", None


_BELASTNING = {"nyckel": None, "rader": None}


def belastning_fil():
    """Belastningsuppskattningen (effektsammanställningen) för projektet: projektfilens belastning_fil, annars den enda
    Belastningsuppskattning*.xlsx i uppdragets 4 Genomförande/42 Beräkningar. None när ingen eller flera finns."""
    if CFG.get("belastning_fil"):
        f = Path(CFG["belastning_fil"])
        return f if f.is_absolute() else Path(CFG.get("_od") or MODELL) / f
    if not CFG.get("_od"):
        return None
    hitta = sorted((Path(CFG["_od"]) / "4 Genomförande" / "42 Beräkningar").glob("Belastningsuppskattning*.xlsx"))
    return hitta[0] if len(hitta) == 1 else None


def _belastning_rader(fil):
    """{förbrukare: [(flik, rad, ström A efter sammanlagring)]} ur belastningsuppskattningens flikar (de som heter 1, 2, 3 ...).   Läses om när filen ändrats."""
    nyckel = (str(fil), fil.stat().st_mtime_ns)
    if _BELASTNING["nyckel"] == nyckel:
        return _BELASTNING["rader"]
    import openpyxl
    wb = openpyxl.load_workbook(fil, data_only=True, read_only=True)
    ut = {}
    try:
        for ws in wb.worksheets:
            if not ws.title.strip().isdigit():
                continue
            rader = [list(r) for r in ws.iter_rows(values_only=True)]
            for i, r in enumerate(rader[:-1]):
                txt = [str(x).strip() if x is not None else "" for x in r]
                if "Förbrukare" not in txt:
                    continue
                under = [str(x).strip() if x is not None else "" for x in rader[i + 1]]
                kf = txt.index("Förbrukare")
                ks = next((k for k, x in enumerate(txt) if x.startswith("Ström efter") and k < len(under) and "[A]" in under[k]), None)
                if ks is None:
                    continue
                for j, rr in enumerate(rader[i + 2:], start=i + 3):
                    namn = str(rr[kf]).strip() if kf < len(rr) and rr[kf] is not None else ""
                    if namn and ks < len(rr) and isinstance(rr[ks], (int, float)):
                        ut.setdefault(namn, []).append((ws.title.strip(), j, float(rr[ks])))
                break
    finally:
        wb.close()
    _BELASTNING.update(nyckel=nyckel, rader=ut)
    return ut


def belastning_strom(namn):
    """(ström A, källa) för förbrukaren med exakt det namnet i belastningsuppskattningen, eller (None, varför inte). Finns namnet på flera
    rader gissas ingen av dem."""
    fil = belastning_fil()
    if not fil or not fil.exists():
        return None, "belastningsuppskattningen hittas inte (42 Beräkningar, eller belastning_fil i projektfilen)"
    try:
        rader = _belastning_rader(fil).get(str(namn).strip(), [])
    except Exception as e:      # en fil som inte går att läsa ska ge en varning, aldrig stoppa exporten
        return None, f"{fil.name} gick inte att läsa ({type(e).__name__})"
    if len(rader) != 1:
        return None, f"«{namn}» finns {'inte' if not rader else f'på {len(rader)} rader'} i {fil.name}"
    flik, rad, a = rader[0]
    return a, f"{fil.name}, flik {flik} rad {rad}"


def belastning_varningar(pl):
    """Matade objekt med egenskapen belastning (förbrukarens namn i belastningsuppskattningen): raden saknas, matande kabel saknas, eller
    strömmen har ändrats sedan kabeln valdes (egenskapen belastning_a). Kabeln väljs i OpenElplan; strömmen kommer ur belastningsuppskattningen."""
    v = []
    for o in pl.get("_objekt_alla", pl.get("objekt", [])):
        eg = o.get("egenskaper") or {}
        namn = str(eg.get("belastning") or "").strip()
        if o.get("typ") not in FORDELNINGSTYPER or not namn:
            continue
        vem = f"{_koppling_namn(o)}"
        a, kalla = belastning_strom(namn)
        if a is None:
            v.append(f"{vem}: {kalla}")
            continue
        a_txt = f"{tusental(a)} A" if a == int(a) else f"{str(round(a, 1)).replace('.', ',')} A"
        if not str(eg.get("matning") or "").strip():
            v.append(f"{vem}: {a_txt} enligt belastningsuppskattningen ({kalla}), matande kabel ej angiven")
            continue
        try:
            vald = float(str(eg.get("belastning_a")).replace(",", "."))
        except (TypeError, ValueError):
            vald = None
        if vald is None:
            v.append(f"{vem}: ström som kabeln valdes för (belastning_a) saknas; belastningsuppskattningen säger {a_txt} ({kalla})")
        elif abs(vald - a) > 0.5:
            v.append(f"{vem}: belastningsuppskattningen säger nu {a_txt} ({kalla}), kabeln {eg['matning']} valdes för "
                     f"{tusental(vald) if vald == int(vald) else vald} A. Räkna om kabeln")
    return v


def kabel_fran_varningar(pl):
    """Kabeln står i gruppförteckningen, kabellistan, enlinjeschemat och huvudledningsschemat."""
    v = []
    for o in pl.get("_objekt_alla", pl.get("objekt", [])):
        k = str(o.get("kabel_fran") or "").strip()
        if o.get("typ") not in KABELLINJER or not k:
            continue
        text, var = kabel_fran(pl, k)
        namn = f"{_namn_av(o, {})} {o.get('id') or ''}".strip()
        if var is None:
            v.append(f"{namn}: kabel_fran «{k}» finns varken som grupp, matad central, växelriktare eller kabel med egen kabeltyp")
        elif not text:
            v.append(f"{namn}: {k} har ingen kabel angiven ({var})")
    return v


def vaningsniva(cfg):
    """Våningens nummer ur `arbetsmodell.niva`, annars ur texten `arbetsmodell.vaning` (Källare 0, Plan n, Vind 99). None för en ritning
    som inte är ett våningsplan."""
    am = cfg.get("arbetsmodell") or {}
    text = str(am.get("vaning") or "").lower()
    siffra = re.search(r"plan\s*(-?\d+)", text)
    return am.get("niva", 0 if "källar" in text else 99 if "vind" in text else int(siffra.group(1)) if siffra else None)


def schaktnamn(varde):
    """Schakten en kabel är satt att gå i: fältet `schakt`, flera namn med komma vid byte av schakt på vägen."""
    return {s.strip() for s in str(varde or "").split(",") if s.strip()}


def _grannritningar(ned):
    """Ritningarna på närmaste våningen under (ned) eller över den aktiva. Utan våningsuppgift: alla andra ritningar."""
    syskon, har = _syskonprojekt(), vaningsniva(CFG)
    nivaer = [(vaningsniva(c), f, p) for f, c, p in syskon]
    andra = [n for n, _, _ in nivaer if har is not None and n is not None and (n < har if ned else n > har)]
    if not andra:
        return [(f, p) for _, f, p in nivaer] if har is None or all(n is None for n, _, _ in nivaer) else []
    narmast = max(andra) if ned else min(andra)
    return [(f, p) for n, f, p in nivaer if n == narmast]


def _golv_mm(cfg):
    try:
        return float((cfg.get("arbetsmodell") or {}).get("golv_mm"))
    except (TypeError, ValueError):
        return None


def _fran_annat_plan(pl, cen, system, grupp, syskon, uttagets=None):
    """Vägen fram till våningspilen för en kabel vars central (eller stativ) `cen` är en dold ställföreträdare här och står på ett annat
    plan i uppdraget. None när `cen` inte är en sådan. Annars {"plan": mm ritad väg på källans plan, "lodratt": mm vid källan plus
    höjden mellan planens kabelhöjder, "stand_in":"""
    if not (cen.get("dold") and cen.get("id")):
        return None
    for _, cfg, p in syskon:
        kalla = next((o for o in p.get("objekt", []) if o.get("id") == cen["id"] and o.get("typ") == cen.get("typ")
                      and not (o.get("dold") or o.get("bef"))), None)
        if not kalla:
            continue
        saknas = {"plan": None, "lodratt": None}
        schakt = {str(o.get("koppling") or "") for o in pl.get("objekt", []) if o.get("typ") in VANING_TYPER and not o.get("bef")}
        typ = "datakabel" if system == "tele" else "kraftkabel"
        linjer = [o for o in p.get("objekt", []) if o.get("typ") == typ and not o.get("bef") and len(o.get("pts") or []) >= 2
                  and str(o.get("koppling") or "") in schakt and (system == "tele" or str(o.get("leder") or "").strip() == grupp)]
        angivet = schaktnamn(uttagets if system == "tele" else (pl.get("grupper", {}).get(grupp) or {}).get("schakt"))      # tele: uttagets
        if angivet:      # det angivna schaktet väljer linjen, så att längden och våningsregistret säger samma sak
            har = [(o["x"], o["y"]) for o in pl.get("objekt", []) if o.get("typ") in VANING_TYPER and str(o.get("koppling") or "").strip() in angivet]
            if not any(math.dist((cen["x"], cen["y"]), q) <= 500 for q in har):      # sträckan här börjar i ställföreträdaren, inte vid det schaktet
                return saknas
            pilar = [(o["x"], o["y"]) for o in p.get("objekt", []) if o.get("typ") in VANING_TYPER and str(o.get("koppling") or "").strip() in angivet]
            linjer = [o for o in linjer if any(math.dist(q, pil) <= VANING_NARA_MM for q in (o["pts"][0], o["pts"][-1]) for pil in pilar)]
        if system == "tele":      # flera stativ på källans plan: bara linjerna som slutar vid det här
            linjer = [o for o in linjer if min(math.dist(o["pts"][0], (kalla["x"], kalla["y"])),
                                               math.dist(o["pts"][-1], (kalla["x"], kalla["y"]))) <= 500]
        g0, g1, h0, h1 = _golv_mm(cfg), _golv_mm(CFG), kabelhojd(p)[0], kabelhojd(pl)[0]
        h = hojd_av(p, kalla)
        if not linjer or None in (g0, g1, h0, h1, h):
            return saknas

        def vag(o):
            start = math.dist(o["pts"][0], (kalla["x"], kalla["y"])) <= math.dist(o["pts"][-1], (kalla["x"], kalla["y"]))
            return _langd_pts(o["pts"]) + _forlang(o["pts"], kalla, start)

        return {"plan": max(map(vag, linjer)), "lodratt": abs(h0 - h) + abs((g1 + h1) - (g0 + h0))}
    if cen.get("typ") in FORDELNINGSTYPER + ("telestativ",):
        return {"plan": None, "lodratt": None}
    return None


def _nummervard():
    """(projektinställningar, placering) för den ritning som har den aktiva i sina `kompletterande_ritningar`, annars None."""
    egen = Path(CFG.get("_fil") or "").name
    return next(((c, p) for _, c, p in _syskonprojekt() if egen in (c.get("kompletterande_ritningar") or [])), None) if egen else None


def las_kabelordningen(pl):
    """Binder varje grupps kedja i den ordning den har nu (meta.kabel_ordning, per apparatens fasta nyckel). Listan bara växer.
    Körs vid utlämning. Grupper med egen dragning har redan sin ordning."""
    tilldela_id(pl)
    alla = pl.setdefault("meta", {}).setdefault("kabel_ordning", {})
    for g, k in _kedjor(pl).items():
        if k.get("egen"):
            continue
        d = alla.setdefault(g, [])
        d.extend(o["uid"] for o in k["noder"] if o["uid"] not in d)


def _parnyckel(a, b):
    """Kabeln mellan två apparater, oavsett riktning: deras fasta nyckel (uid), som är densamma även om namnet byts."""
    return "|".join(sorted(str(o.get("uid") or o.get("id") or f"{round(o.get('x', 0))},{round(o.get('y', 0))}") for o in (a, b)))


def _unika(nycklar):
    """Två kablar mellan samma par får #2, #3 ..., i listans ordning."""
    sett, ut = {}, []
    for n in nycklar:
        sett[n] = sett.get(n, 0) + 1
        ut.append(n if n is None or sett[n] == 1 else f"{n}#{sett[n]}")
    return ut


def kabellas(pl):
    """Skrivs vid leverans."""
    ut = {}
    for p in [p for _, _, p in _syskonprojekt()] + [pl]:
        for g, d in ((p.get("meta") or {}).get("kabel_las") or {}).items():
            ut.setdefault(g, {}).update(d)
    return ut


def _lasta_nummer(rader, pl, fil):
    """Efter en leverans behåller en kabel sitt nummer, och en ny sträcka får nästa nummer som aldrig använts. Utan lås rörs
    ingenting. rader bär _par (kabeln) och vid behov _fil (ritningen den ligger på)."""
    las = kabellas(pl)
    if not las:
        return rader
    nasta = {g: max(d.values(), default=0) for g, d in las.items()}
    for g, n in _nya_pa_tidigare(las, fil).items():
        nasta[g] += n
    nycklar = _unika([f"{r.get('_fil') or fil}|{r['_par']}" if r.get("_par") else None for r in rader])
    for r, n in zip(rader, nycklar):
        g = r["grupp"]
        if not n or g not in las:
            continue
        nr = las[g].get(n)
        if nr is None:
            nr = nasta[g] = nasta[g] + 1
        r["id"] = f"{g}-{nr}"
    return rader


def _nya_pa_tidigare(las, fil):
    """För en kompletterande ritning: antal ännu inte låsta kablar på värdritningen och dem före den, så att nya nummer inte krockar."""
    vard = _nummervard()
    if not vard:
        return {}
    cfg, p = vard
    namn = cfg.get("kompletterande_ritningar") or []
    egen = Path(CFG["_fil"]).name
    fore = [(f, pl) for f, c, pl in _syskonprojekt() if egen in (c.get("kompletterande_ritningar") or [])]
    fore += [(f, pl) for f, _, pl in _syskonprojekt() if f in namn and egen in namn and namn.index(f) < namn.index(egen)]
    ut = {}
    for f, pl in fore:
        for g, k in _gruppkablar(pl).items():
            if g in las:
                ut[g] = ut.get(g, 0) + sum(1 for n in k[3] if f"{f}|{n}" not in las[g])
    return ut


def las_kabelnumren(pl):
    """Skriver kabellistans nummer i meta.kabel_las. Körs vid leverans. Gamla poster ligger kvar, så att ett nummer inte delas ut igen."""
    las_kabelordningen(pl)
    rader = _kabellista_rakna(copy.deepcopy(pl), data=False)
    fil = Path(CFG.get("_fil") or "").name
    nycklar = _unika([f"{r.get('_fil') or fil}|{r['_par']}" if r.get("_par") else None for r in rader])
    las = pl.setdefault("meta", {}).setdefault("kabel_las", {})
    for r, n in zip(rader, nycklar):
        if n:
            las.setdefault(r["grupp"], {})[n] = int(r["id"].rsplit("-", 1)[1])


def _gruppkablar(pl):
    """{grupp: antal gruppkablar i kabellistans ordning, med central-id för dem som börjar i centralen} utan att ledningarna dras:
    {grupp: (antal, [löpnummer från centralen], central-id)}."""
    pid = copy.deepcopy(pl)
    tilldela_id(pid)
    ut = {}
    for g, k in _kedjor(pid).items():
        noder, cen = k["noder"], k["central"]
        if not k.get("egen") and all(o["typ"] in BELYSNING_NORMAL and _pa_ranna(pl, o) for o in noder):
            ut[g] = (1, [1], cen.get("id"), ["ranna"])
        else:
            fran = k["fran"] if k.get("egen") else [cen] + noder[:-1]
            ut[g] = (len(noder), [i + 1 for i, f in enumerate(fran) if f.get("id") == cen.get("id")], cen.get("id"),
                     _unika([_parnyckel(f, n) for f, n in zip(fran, noder)]))
    return ut


def _nummerforskjutning():
    """{grupp: antal rader som värdritningen redan numrerat}: den kompletterande ritningens kablar fortsätter efter dem, så att samma id
    betyder samma kabel i båda ritningarnas underlag."""
    vard = _nummervard()
    if not vard:
        return {}
    cfg, p = vard
    ut = {g: k[0] for g, k in _gruppkablar(p).items()}
    egen = Path(CFG["_fil"]).name
    for f, _, andra in _syskonprojekt():        # tidigare kompletterande ritningar i värdens ordning
        namn = cfg.get("kompletterande_ritningar") or []
        if f in namn and namn.index(f) < namn.index(egen):
            for g, (n, *_) in _gruppkablar(andra).items():
                ut[g] = ut.get(g, 0) + n
    return ut


def _numrera_efter(rader, forskjutning):
    for r in rader:
        if r["grupp"] and forskjutning.get(r["grupp"]):
            nr = int(r["id"].rsplit("-", 1)[1]) + forskjutning[r["grupp"]]
            r["id"] = f"{r['grupp']}-{nr}"
    return rader


def kabellista(pl, data=True):
    """Se _kabellista_rakna."""
    rader = _minnes("kabellista", pl, lambda: _kabellista_rakna(pl, data), extra=data)
    return [{k: v for k, v in r.items() if k not in ("_par", "_fil")} for r in rader]


def _kabellista_rakna(pl, data=True):
    """_kabellista_egen för planen, och för projekt med `kompletterande_ritningar` även de andra planens kablar: gruppraderna läggs in vid sin
    grupp och numreras efter den egna planens, övriga kabellinjer sist. Rader utan sträcka (grupp utan apparater på planen) tas inte med."""
    rader = _kabellista_egen(pl, data)
    andra = _kompletterande_placeringar()
    egen = Path(CFG.get("_fil") or "").name
    if not andra:
        return _lasta_nummer(_numrera_efter(rader, _nummerforskjutning()), pl, egen)
    forsta = next((i for i, r in enumerate(rader) if r["grupp"]), 0)
    fore, grupprader = rader[:forsta], [r for r in rader if r["grupp"]]
    ovriga = [r for r in rader[forsta:] if not r["grupp"]]
    namn = CFG.get("kompletterande_ritningar") or []
    filer = [f for f, _ in _syskonplaceringar() if f in namn]      # samma ordning som andra
    for i, p in enumerate(andra):
        fil = filer[i] if i < len(filer) else f"ritning{i + 2}"
        for r in _kabellista_egen(p, data):
            if not (r["fran"] or r["till"]):
                continue
            if not r["grupp"]:
                ovriga.append(r)
                continue
            nr = sum(1 for x in grupprader if x["grupp"] == r["grupp"]) + 1
            grupprader.append({**r, "id": f"{r['grupp']}-{nr}", "_fil": fil})
    ordning = _gruppnamn(med_kompletterande(pl))
    return _lasta_nummer(fore + sorted(grupprader, key=lambda r: ordning.index(r["grupp"])) + ovriga, pl, egen)


def _kabellista_egen(pl, data=True):
    """Kabellistan: en rad per fysisk kabel, med eget id (grupp och löpnummer från centralen: G1-1, G1-2 ...). I en grupp är kabeln
    mellan centralen och första apparaten en rad (matarkabeln, den som går i tjockisen), och därefter en rad per sträcka mellan två
    apparater. 
    Längd = ritad ledning i plan (längs väggstråket, inte raka vägen; ledningen räknas till komponentens mitt) + lodrät sträcka vid varje ände mellan kabelhöjden (kabelhojd)
    och komponentens höjd (hojd_av; en armatur på ränna har ingen, kabeln ligger i rännan) + reserv per ände (kabelreserv). Saknas
    kabelhöjd eller en komponents höjd står längden som ! (SAKNAD_LANGD); inget hittas på. Säkring, kabel och matar är det som angetts för
    gruppen. E-nummer fylls i för hand.
     Två komponenter på samma vägg längre isär längs den ligger också i väggen: ritat avstånd
    plus höjdskillnaden plus reserven, aldrig via taket."""
    per_grupp, _ = raknare(pl)
    led = gruppledningar(pl)
    pid = copy.deepcopy(pl)
    tilldela_id(pid)                                  # samma id som objektlistan
    kedjor = _kedjor(pid)
    syms = {s["id"]: s["namn"] for s in symboler()}
    H, _kalla = kabelhojd(pl)
    res, res_c, paslag = kabelreserv(pl), kabelreserv_central(pl), kabelpaslag(pl)
    Hb = kabelhojd_bostad(pl)
    bost = _ks_undantag_rutor(pl) if Hb is not None else []
    rad_av = {m.get("id"): ri for ri, rad in enumerate(vagg_rader(pid) if bost else []) for m in rad["medlemmar"]}
    sk_bost = _symbolkarta() if bost else None

    def i_bost(o):
        return "x" in o and any(x0 <= o["x"] <= x1 and y0 <= o["y"] <= y1 for x0, y0, x1, y1, _ in bost)

    def vagg_relation(a, b):
        """"""
        ra, rb = rad_av.get(a.get("id")), rad_av.get(b.get("id"))
        if ra is not None and ra == rb:
            return "rad"
        wa, wb = rad_vagg(a, sk_bost), rad_vagg(b, sk_bost)
        if wa is None or wb is None or tuple(wa) not in (tuple(wb), (-wb[0], -wb[1])):
            return None
        (la, da), (lb, db) = _rad_lage(a, wa), _rad_lage(b, wa)
        if abs(da - db) > RAD_SPANN_MM:
            return None
        return "rad" if abs(la - lb) <= RAD_FANG_MM else "vagg"

    def namn(o):
        return syms.get(o["typ"], o["typ"])

    anslutningar = {s["id"] for s in symboler() if s.get("bip") == "ANSL"}

    def etikett(o):
        n = (str(o.get("text") or "").strip() if o["typ"] in anslutningar else "") or namn(o)
        return f"{o['id']} {n}" if o.get("id") else n

    def vertikalt(o, hojd=None):
        """Lodrät sträcka i mm vid kabeländen på komponenten, eller None när höjden saknas. hojd = den höjd kabeln går upp till (annars kabelhojd)."""
        hojd = H if hojd is None else hojd
        if hojd is None:
            return None
        if o["typ"] in BELYSNING_NORMAL and _pa_ranna(pl, o):
            return 0
        h = hojd_av(pl, o)
        return None if h is None else abs(hojd - h)

    def innehall(lista):
        n = {}
        for o in lista:
            n[namn(o)] = n.get(namn(o), 0) + 1
        return ", ".join(f"{a} {b}" for b, a in n.items())

    syskon = _syskonprojekt() if any(o.get("dold") for o in pid.get("objekt", [])) else []
    rader = _matarkablar(pid)                         # matarkablarna först: de ligger före grupperna i anläggningen
    for g in _gruppnamn(pl):
        info = pl.get("grupper", {}).get(g, {})
        sak = str(info.get("sakring", "")).strip()
        grund = {"grupp": g, "sakring": _med_enhet(sak) if sak else (STYR_SAKRING if _styrgrupp(info) else "ej angiven"),
                 "kabel": grupp_kabeltext(info) or "ej angiven",
                 "matar": str(info.get("matar", "")).strip(), "e_nr": str(info.get("e_nr", "")).strip()}
        k, ben = kedjor.get(g), (led.get(g) or {}).get("seg") or []
        if not k or len(ben) != len(k["noder"]):
            antal = sum(per_grupp.get(g, {}).values())
            if not antal and info.get("i_centralen"):                                    # trafo o.d. inne i centralen: ingen kabel
                continue
            rader.append({**grund, "id": f"{g}-1", "fran": "", "till": "",
                          "innehall": ", ".join(f"{a} {n}" for n, a in per_grupp.get(g, {}).items()), "antal": antal,
                          "langd_m": None, "langd_text": "central saknas" if antal else "inga apparater",
                          "langd_plan_m": None, "lodratt_m": None, "reserv_m": None})
            continue
        noder, cen = k["noder"], k["central"]
        pa_ranna = False
        if not k.get("egen") and all(o["typ"] in BELYSNING_NORMAL and _pa_ranna(pl, o) for o in noder):
            fore, plan = cen, 0                                                           # en kabel genom hela rännan
            for n, b in zip(noder, ben):
                plan += _langd_pts(b) + _forlang(b, fore, True) + _forlang(b, n, False)
                fore = n
            strackor = [(cen, noder, noder[-1], plan)]
            pa_ranna = True
        else:
            strackor, fore = [], cen
            for i, (n, b) in enumerate(zip(noder, ben)):
                if k.get("egen"):                        # förgrenad dragning: varje sträcka börjar där den börjar, inte vid förra sträckans slut
                    fore = k["fran"][i]
                strackor.append((fore, (k["genom"][i] if k.get("egen") else []) + [n], n, _langd_pts(b) + _forlang(b, fore, True) + _forlang(b, n, False)))
                fore = n
        vag = {}                                         # egen dragning: längden från centralen till varje punkt
        for nr, (fran, mellan, till, plan) in enumerate(strackor, 1):
            bo = bool(bost) and all(i_bost(o) for o in [fran, till, *mellan])      # hela sträckan inne i bostadsutrymmen
            rel = [vagg_relation(fran, m) for m in mellan] if bo else []
            if rel and None not in rel:
                hs = [hojd_av(pl, o) for o in [fran, *mellan]]         # samma vägg: kabeln ligger i väggen, höjdskillnaderna längs kabeln, inte via taket
                v = [None] if None in hs else [sum(abs(hs[i] - hs[i + 1]) for i in range(len(hs) - 1))]
                if set(rel) == {"rad"}:
                    plan = 0                                           # samma rad: avståndet i plan är avståndet ut från väggen, ingen kabelväg
            else:
                v = [vertikalt(fran, Hb if bo else None), vertikalt(till, Hb if bo else None)]
            annat = _fran_annat_plan(pl, fran, "kraft", g, syskon)     # centralen på ett annat plan: vägen dit och höjden
            if annat:
                if annat["plan"] is None:
                    v = [None]
                else:
                    plan, v = plan + annat["plan"], [v[-1], annat["lodratt"]]
            ok = None not in v
            lodratt = sum(v) if ok else None
            marg = (res_c if fran is cen else res) + res            # reserven i de två ändarna
            tot, marg = _med_paslag(plan, lodratt, marg, paslag) if ok else (None, marg)
            avvik = k["kabel"][nr - 1] if k.get("egen") else ""
            egen = {}
            if avvik:
                egen = {"kabel": strackans_egen_kabel(info, avvik)}
            elif k.get("egen") and (fler := strackans_kabeltext(info, k["stracka"][nr - 1].get("ledare"))):
                egen = {"kabel": fler}
            infalld = bo and not any(monteras_utanpa(o, pl) for o in [fran, *mellan])      # rör i väggen; styr materialraderna
            rader.append({**grund, **egen, "id": f"{g}-{nr}", "_par": "ranna" if pa_ranna else _parnyckel(fran, till), "rum": rum_for(pl, till["x"], till["y"]) if "x" in till else "", "infalld": infalld, "utanpa": any(monteras_utanpa(o, pl) for o in [fran, *mellan]), "fran": etikett(fran),
                          "till": etikett(till) + (f" (sista av {len(mellan)} på kabeln)" if len(mellan) > 1 else ""),
                          "innehall": innehall(mellan), "antal": len(mellan),
                          "langd_m": round(tot / 1000.0, 1) if ok else None,
                          "langd_text": _m_text(tot) if ok else SAKNAD_LANGD,
                          "langd_plan_m": None if annat and annat["plan"] is None else round(plan / 1000.0, 1),
                          "lodratt_m": round(lodratt / 1000.0, 1) if ok else None,
                          "reserv_m": round(marg / 1000.0, 1) if marg else None,
                          "strackor": list(range(len(ben))) if pa_ranna else [nr - 1]})      # index i gruppledningar()[g]["seg"]
            if k.get("egen"):
                egen_m = rader[-1]["langd_m"] if ok else rader[-1]["langd_plan_m"]
                vag[till.get("id")] = rader[-1]["vag_m"] = vag.get(fran.get("id"), 0.0) + (egen_m or 0.0)
    for o in pid.get("objekt", []):      # kabellinje som bär sin kabel själv (fiberkabeln, nödsignalkabeln): en rad
        if o.get("typ") not in KABELLINJER or o.get("bef") or str(o.get("kabel_fran") or "").strip():
            continue
        kabel = str(o.get("kabel") or "").strip() or (nodsignalkabel_typ() if o["typ"] == "nodsignalkabel" else "")
        if not kabel:
            continue
        try:
            lm = float(str(o.get("langd_m")).replace(",", ".")) if o.get("langd_m") not in (None, "") else None
        except ValueError:
            lm = None
        a_fran = a_till = None
        if lm is None and len(o.get("pts") or []) >= 2:
            a_fran, a_till = kabellinje_apparat(pid, o, False), kabellinje_apparat(pid, o, True)
        # linjen är kabelns dragning mellan apparaterna när båda ändar står vid en apparat (nödsignalkabeln räknas alltid så, med ! vid en lös ände):
        # längd som för en gruppkabel (ritad sträcka + lodrätt + reserv). En linje med lös ände kan fortsätta på en annan ritning och räknas inte.
        if lm is None and len(o.get("pts") or []) >= 2 and (o["typ"] == "nodsignalkabel" or (a_fran and a_till)):
            plan = _langd_pts(o["pts"]) + (_forlang(o["pts"], a_fran, True) if a_fran else 0) + (_forlang(o["pts"], a_till, False) if a_till else 0)
            v = [vertikalt(a_fran) if a_fran else None, vertikalt(a_till) if a_till else None]
            ok = None not in v
            tot, marg = _med_paslag(plan, sum(v), 2 * res, paslag) if ok else (None, 2 * res)
            rader.append({"id": o.get("id", ""), "grupp": "", "sakring": "", "kabel": kabel, "matar": "", "e_nr": str(o.get("e_nr", "")).strip(),
                          "fran": etikett(a_fran) if a_fran else "", "till": str(o.get("till") or "").strip() or (etikett(a_till) if a_till else ""),
                          "innehall": "", "antal": 0, "langd_m": round(tot / 1000.0, 1) if ok else None,
                          "rum": rum_for(pl, a_till["x"], a_till["y"]) if a_till else "",
                          "langd_text": _m_text(tot) if ok else SAKNAD_LANGD, "langd_plan_m": round(plan / 1000.0, 1),
                          "lodratt_m": round(sum(v) / 1000.0, 1) if ok else None, "reserv_m": round(marg / 1000.0, 1) if marg else None})
            continue
        rader.append({"id": o.get("id", ""), "grupp": "", "sakring": "", "kabel": kabel, "matar": "",
                      "e_nr": str(o.get("e_nr", "")).strip(), "fran": kabellinje_fran(pid, o), "till": str(o.get("till") or "").strip(),
                      "innehall": "", "antal": 0, "langd_m": lm, "langd_text": _m_text(lm * 1000.0) if lm is not None else "ej angiven",
                      "langd_plan_m": None, "lodratt_m": None, "reserv_m": None, "angiven_langd": lm is not None})
    if data:
        rader += _datakablar(pid, vertikalt, etikett, res, res_c, paslag, lambda a, b: Hb if bost and i_bost(a) and i_bost(b) else None,
                             lambda s, schakt: _fran_annat_plan(pl, s, "tele", "", syskon, schakt))
    return rader


DATAKABEL_TYPER = ("datauttag", "datauttag_tak")      # symboler som har datakablar till datastativet
DATAKABEL_PER_UTTAG = 2


def datakabel_typ():
    """Datakabelns typ ur projektfilens `datakabel_typ`."""
    return str(CFG.get("datakabel_typ") or "").strip() or "Cat 6 U/UTP"


def nodsignalkabel_typ():
    """Tom när den inte är angiven."""
    return str(CFG.get("nodsignalkabel_typ") or "").strip()


def _med_paslag(plan, lodratt, reserv, paslag):
    """(hela längden, marginalen) i mm: reserven plus påslaget i procent på allt. Marginalen är det kolumnen Reserv visar."""
    tot = (plan + lodratt + reserv) * (1 + paslag / 100.0)
    return tot, round(tot - plan - lodratt, 3)


TELE_STATIV = ("telestativ",)      # teleträdets noder; inte i FORDELNINGSTYPER (huvudledningsschemat och selektiviteten är elens)


def stativ_for(pl, o):
    """(stativet datauttaget o hör till, "") eller (None, varför). Uttagets `matas_fran` gäller; utan det väljs bara när planen har ett
    enda stativ."""
    stativ = [s for s in pl.get("objekt", []) if s.get("typ") in TELE_STATIV and not s.get("bef")]
    val = str(o.get("matas_fran") or "").strip()
    if val:
        s = next((s for s in stativ if str(s.get("id") or "") == val), None)
        return (s, "") if s else (None, f"stativ {val} finns inte")
    if len(stativ) == 1:
        return stativ[0], ""
    return None, "stativ ej angivet" if stativ else "stativ saknas"


def teletrad_varningar(pl):
    """Det som bryter teleträdet: datauttag utan givet stativ, matning från ett stativ som inte finns och slingor."""
    objekt = [o for o in pl.get("objekt", []) if not o.get("bef")]
    stativ = {str(o.get("id") or ""): o for o in objekt if o.get("typ") in TELE_STATIV}
    v, per_skal = [], {}
    for o in objekt:
        if o.get("typ") in DATAKABEL_TYPER and (str(o.get("matas_fran") or "").strip() or len(stativ) > 1):
            s, skal = stativ_for(pl, o)
            if not s:
                per_skal.setdefault(skal, []).append(str(o.get("id") or "utan id"))
    v += [f"Datauttag, {skal}: " + ", ".join(ids) for skal, ids in per_skal.items()]
    slingor = set()
    for i, o in stativ.items():
        fran, sett = str(o.get("matas_fran") or "").strip(), [i]
        if fran and fran not in stativ:
            v.append(f"Datastativ {i}: matas från {fran}, som inte finns bland stativen på planen")
        while fran in stativ and fran not in sett:
            sett.append(fran)
            fran = str(stativ[fran].get("matas_fran") or "").strip()
        if fran in sett:
            slingor.add(tuple(sorted(sett[sett.index(fran):])))
    return v + ["Datastativen matar varandra i en slinga: " + ", ".join(s) for s in sorted(slingor)]


def _datakablar(pl, vertikalt, etikett, res, res_c, paslag, mellan_tva=lambda a, b: None, annat_plan=lambda s, schakt: None):
    """Kabellistans rader för datakablarna: DATAKABEL_PER_UTTAG kablar från datastativet till varje datauttag, en rad per fysisk kabel
    (id = uttagets id och löpnummer). Kablarna går i stjärna, inte i kedja som kraftgrupperna: varje kabel dras längs väggstråket från
    stativets mitt till uttagets mitt (samma dragning som gruppkablarna) och får lodrät sträcka och reserv som dem.   Raderna räknas ur uttagen; stråket på planen ritas för sig med linjetypen datakabel och ger inga rader. pl ska ha id utdelade."""
    uttag = sorted((o for o in pl.get("objekt", []) if o.get("typ") in DATAKABEL_TYPER and not o.get("bef")), key=lambda o: _nat(str(o.get("id") or "")))
    if not uttag:
        return []
    central = None
    if not any(o.get("typ") in TELE_STATIV and not o.get("bef") for o in pl.get("objekt", [])):
        g = next((g for g, i in pl.get("grupper", {}).items() if i.get("i_centralen") and "mediacentral" in str(i.get("matar", "")).lower()), None)
        central = grupp_central(pl, g) if g else None
    kabel = datakabel_typ()
    karta, s = _symbolkarta(), _rits(pl)
    router = None
    rader, annat_per = [], {}
    for o in uttag:
        stativ, skal = (central, "") if central and not str(o.get("matas_fran") or "").strip() else stativ_for(pl, o)
        schakt = str(o.get("schakt") or "")
        plan = tot = lodratt = None
        marg = res_c + res
        if stativ:
            router = router or _router(pl, s)
            if (id(stativ), schakt) not in annat_per:
                annat_per[(id(stativ), schakt)] = annat_plan(stativ, schakt)
            annat = annat_per[(id(stativ), schakt)]
            ben = _ritlinjer({"start": (stativ["x"], stativ["y"]), "anslutning": None, "noder": [o], "central": stativ}, karta, s, router)[0]
            b = ben[0] if ben else [[stativ["x"], stativ["y"]], [o["x"], o["y"]]]
            plan = _langd_pts(b) + _forlang(b, stativ, True) + _forlang(b, o, False)
            v = [vertikalt(stativ, mellan_tva(stativ, o)), vertikalt(o, mellan_tva(stativ, o))]
            if annat:
                if annat["plan"] is None:
                    plan, v = None, [None]
                else:
                    plan, v = plan + annat["plan"], [v[1], annat["lodratt"]]
            if None not in v:
                lodratt = sum(v)
                tot, marg = _med_paslag(plan, lodratt, marg, paslag)
        for k in range(1, DATAKABEL_PER_UTTAG + 1):
            rader.append({"id": f"{o.get('id') or 'datauttag'}-{k}", "grupp": "", "sakring": "", "kabel": kabel, "matar": "", "e_nr": str(CFG.get("datakabel_e_nr") or "").strip(),
                          "fran": etikett(stativ) if stativ else "", "till": etikett(o), "rum": rum_for(pl, o["x"], o["y"]), "innehall": "", "antal": 0,
                          "langd_m": round(tot / 1000.0, 1) if tot is not None else None,
                          "langd_text": _m_text(tot) if tot is not None else (SAKNAD_LANGD if stativ else skal),
                          "langd_plan_m": round(plan / 1000.0, 1) if plan is not None else None,
                          "lodratt_m": round(lodratt / 1000.0, 1) if lodratt is not None else None,
                          "reserv_m": round(marg / 1000.0, 1) if marg and tot is not None else None})
    return rader


def _matarkablar(pl):
    """Kabellistans rader för matarkablarna: en per objekt som matas (matas_fran), växelriktarna först och sedan fördelningsobjekten, som
    i ställverkets enlinjeschema. Kabel och säkring är de som angetts på det matade objektet. 
     Ja, de måste ju få egna rader i kabellistan.»"""
    syms = {s["id"]: s["namn"] for s in symboler()}
    per_id = {str(o.get("id") or "").strip(): o for o in pl.get("objekt", []) if str(o.get("id") or "").strip()}

    def etikett(o):
        return f"{o.get('id') or ''} {syms.get(o['typ'], o['typ'])}".strip()

    matade = [o for o in pl.get("objekt", []) if o.get("typ") in KOPPLINGSTYPER and str(o.get("matas_fran") or "").strip() in per_id]
    rader = []
    for o in sorted(matade, key=lambda o: o["typ"] != "vaxelriktare"):
        vr = o["typ"] == "vaxelriktare"
        kabel = kabel_utan_material(_central_egenskap(o, "ac_kabel" if vr else "matning"))
        sak = _central_egenskap(o, "ac_sakring" if vr else "matning_sakring")
        if o.get("bef") and not kabel:                    # befintligt objekt utan angiven kabel: ingen ny kabel att lista
            continue
        try:
            lm = float(_central_egenskap(o, "ac_langd_m" if vr else "matning_langd_m").replace(",", "."))
        except ValueError:
            lm = None
        rader.append({"id": o.get("id", ""), "grupp": "", "sakring": _med_enhet(sak) if sak else "ej angiven",
                      "kabel": kabel or "ej angiven", "matar": "", "e_nr": "",
                      "fran": etikett(per_id[str(o["matas_fran"]).strip()]), "till": etikett(o), "innehall": "", "antal": 0,
                      "langd_m": lm, "langd_text": _m_text(lm * 1000.0) if lm is not None else "ej angiven",
                      "langd_plan_m": None, "lodratt_m": None, "reserv_m": None, "angiven_langd": lm is not None})
    return rader


def kabellinje_apparat(pl, o, slut=False, radie=500.0):
    """Apparaten som ligger närmast kabellinjens första punkt (slut=True: sista punkten), inom radie mm, eller None."""
    syms = {s["id"]: s["namn"] for s in symboler()}
    x0, y0 = o["pts"][-1 if slut else 0]
    bast = None
    for a in pl.get("objekt", []):
        if a is o or a.get("pts") or a.get("typ") not in syms or a.get("bef"):
            continue
        d = math.hypot(a.get("x", 0) - x0, a.get("y", 0) - y0)
        if d <= radie and (bast is None or d < bast[0]):
            bast = (d, a)
    return bast[1] if bast else None


def kabellinje_fran(pl, o, radie=500.0):
    """Beteckning och namn för apparaten där kabellinjen börjar (första punkten, inom radie mm): telestativets text (KK01), annars id.
    \"\" när ingen apparat ligger där."""
    syms = {s["id"]: s["namn"] for s in symboler()}
    a = kabellinje_apparat(pl, o, False, radie)
    if not a:
        return ""
    bet = str(a.get("text") or "").strip() if a["typ"] == "telestativ" else ""
    return f"{bet or a.get('id', '')} {syms[a['typ']]}".strip()


def kabeltyp_not():
    """Meningen på kabellistan om standardkabeln, ur projektfilens `kabeltyp_standard`.  Tom när projektet inte har någon standardtyp. Projektfilens
    `kabeltyp_standard_ror` (t.ex.  Så har vi täckt in egentligen allting»)."""
    typ = str(CFG.get("kabeltyp_standard") or "").strip()
    ror = str(CFG.get("kabeltyp_standard_ror") or "").strip()
    if not typ:
        return ""
    return f"Kabeltyp {typ} eller {ror} i rör där annat inte anges." if ror else f"Kabeltyp {typ} där annat inte anges."


def langsta_vagar(rader):
    """{grupp: {"plan", "tillagg", "till", "komplett"}}: den längsta vägen från centralen ut i varje grupp ur kabellistans rader, det
    kabelberäkningen ska räkna på. plan = sträckan i plan, tillagg = höjd och reserv. komplett False när någon delsträcka på någon väg
    saknar längd: då går det inte att veta vilken väg som är längst."""
    ut = {}
    for g in {r["grupp"] for r in rader if r.get("grupp")}:
        egna = [r for r in rader if r.get("grupp") == g]
        fore = {r["till"]: r for r in egna if r.get("till")}
        basta = {"plan": 0.0, "tillagg": 0.0, "till": "", "komplett": True, "kablar": []}
        for r in egna:
            total, plan, x, sett, kablar = 0.0, 0.0, r, set(), []
            while x and x["id"] not in sett:
                sett.add(x["id"])
                if x.get("langd_m") is None:
                    basta["komplett"] = False
                k = " ".join(s for s in (str(x.get("kabeltyp") or ""), str(x.get("kabel") or "")) if s)
                if k and k not in kablar:
                    kablar.append(k)
                total += x.get("langd_m") or 0
                plan += x.get("langd_plan_m") or 0
                x = fore.get(x.get("fran"))
            if total > basta["plan"] + basta["tillagg"]:
                basta.update(plan=round(plan, 1), tillagg=round(total - plan, 1), till=r.get("till") or r.get("innehall") or r["id"], kablar=kablar[::-1])
        ut[g] = basta
    return ut


def kabellista_fotnot(pl):
    """Fotnoten under kabellistan: grunden för gruppernas längder, och för kablar utan grupp att längden är angiven."""
    utan = "" if kabelpaslag(pl) else " Kabellängderna är utan procentpåslag."
    return _kabellista_fotnot_grupper(pl) + _kabellista_fotnot_angiven(pl) + utan


def _kabellista_fotnot_grupper(pl):
    """Grunden för längderna i kabellistan, en mening som står under listan (PDF, CSV) och visar vilka tal som ingår."""
    H, kalla = kabelhojd(pl)
    res, res_c, paslag = kabelreserv(pl), kabelreserv_central(pl), kabelpaslag(pl)
    Hb = kabelhojd_bostad(pl)
    annat = (" För en kabel från en central eller ett stativ på ett annat plan ingår den ritade vägen dit och höjden mellan planen."
             if any(o.get("dold") and o.get("typ") in FORDELNINGSTYPER + ("telestativ",) for o in pl.get("objekt", [])) else "")
    bostad = (f" Inne i bostadsutrymmen går kabeln upp till {tusental(Hb)} mm över golv, och mellan två komponenter i samma väggrad lodrätt i väggen: höjdskillnaden"
              if Hb is not None else "")
    delar = []
    if res or res_c:
        delar.append(f"reserv {tusental(res)} mm per ände" if res_c == res else f"reserv {tusental(res_c)} mm vid centralen och {tusental(res)} mm i andra änden")
    if paslag:
        delar.append(f"påslag {paslag:g} % på hela längden".replace(".", ",") + " (räknat in i kolumnen Reserv)")
    reserv_slut = (" + " + " + ".join(delar) + ".") if delar else ". Reserv ingår inte."
    if H is None and kalla.startswith("kabelstegarna ligger på olika höjd"):
        return (f"Längd saknas (!): {kalla}, så kabelhöjden är inte avgjord. Ange kabelhöjden för projektet (meta.kabelhojd), "
                "och komponenternas höjd över golv måste vara angiven." + (bostad + reserv_slut if bostad else ""))
    if H is None:
        return ("Längd saknas (!): kabelhöjd är inte angiven (kabelstegens underkant eller höjd för projektet), och komponenternas "
                "höjd över golv måste vara angiven." + (bostad + reserv_slut if bostad else ""))
    ut = (f"Längd = ritad ledning i plan + lodrät sträcka upp till och ner från kabelhöjden {tusental(H)} mm över golv ({kalla}) vid "
          f"vardera änden" + reserv_slut +
          " Armatur på armaturskena: ingen lodrät sträcka, kabeln ligger i skenan.")
    ut += bostad + "." if bostad else ""
    ut += annat
    if any(r["langd_text"] == SAKNAD_LANGD for r in kabellista(pl)):
        ut += (" ! = längd saknas: en komponents höjd över golv" + (", golvhöjden eller den ritade vägen till ett annat plan" if annat else "")
               + " är inte angiven.")
    return ut


def _kabellista_fotnot_angiven(pl):
    """Meningen om kablar utan grupp (fiberkabeln), vars längd är angiven för hela kabeln och inte räknad ur planen."""
    ids = [r["id"] for r in kabellista(pl) if r.get("angiven_langd")]
    if not ids:
        return ""
    return (f" {', '.join(ids)}: längden är angiven för hela kabeln, över flera ritningar, och inte uträknad ur planen; "
            "kabelhöjd och reserv ovan gäller inte.")


def exportera_kabellista_csv(pl, mal=None):
    """Skriver kabellistan som CSV (semikolon, UTF-8). Returnerar None när det inte finns några grupper."""
    rader = kabellista(pl)
    if not rader:
        return None
    mal = mal or PDF_FIL.with_name(PDF_FIL.stem + "_kabellista.csv")
    mal.parent.mkdir(parents=True, exist_ok=True)

    def m(x):
        return "" if x is None else str(x).replace(".", ",")

    with open(mal, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Kabel-ID", "Grupp", "Säkring", "Kabel", "Från", "Till", "Matar", "Längd i plan m", "Lodrätt m", "Reserv m",
                    "Längd m", "E-nummer", "Rum", "Klar"])
        for r in rader:
            w.writerow([r["id"], r["grupp"], r["sakring"], r["kabel"], r["fran"], r["till"], r["matar"], m(r["langd_plan_m"]),
                        m(r["lodratt_m"]), m(r["reserv_m"]), r["langd_text"], r["e_nr"], r.get("rum", ""), ""])
        w.writerow([])
        if kabeltyp_not():
            w.writerow([kabeltyp_not()])
        w.writerow([kabellista_fotnot(pl)])
    return mal


@med_berakningsminne
def exportera_kabellista_pdf(pl, mal=None):
    """Kabellistan som A4-PDF bredvid CSV:n (samma innehåll). None när det inte finns grupper. UTAN mal= hamnar filen i
    projektets standardmapp; prov anger ALLTID mal=."""
    rader = kabellista(pl)
    if not rader:
        return None
    import enlinje
    m = pl.get("meta", {})
    ritblock = CFG.get("ritningsblock")
    return enlinje.rita_kabellista({"projekt": CFG.get("projekt_rad") or CFG["namn"],
                                    "datum": ritningsdatum(pl) if ritblock else m.get("datum", ""),
                                    "status": m.get("status", "Preliminär"), "ritad_av": m.get("ritad_av", ""), "rader": rader, "fotnot": kabellista_fotnot(pl),
                                    "kabeltyp_not": kabeltyp_not(), **firma_dokument()},
                                   mal or PDF_FIL.with_name(PDF_FIL.stem + "_kabellista.pdf"))


def objektlista(pl):
    """En rad per objekt som har id (nya objekt med symbol, samt kabelstegar, armaturrännor och kraftkablar), sorterad på typbeteckning och löpnummer.
    Säkring, kabel och matar hämtas från objektets grupp; E-nummer från typen (meta.typer[typbeteckning].e_nr), eftersom
    samma typ har samma produkt. Rum ur meta.rum; saknas rum står 'ej angivet'.
    [{id, post, rum, grupp, sakring, kabel, matar, e_nr, x, y, anm}]"""
    kodkopplingar.rensa()
    pl = copy.deepcopy(pl)
    tilldela_id(pl)
    syms = {s["id"]: s for s in symboler()}
    rader = []
    for o in pl.get("objekt", []):
        if not o.get("id") or o.get("bef") or o["typ"] in VANING_TYPER or o["typ"] == "moln" or o.get("koppling"):      # pilen och fortsättningen är inget eget material
            continue
        p = id_prefix(o["typ"], syms)
        if p is None:      # typen finns inte (längre) i symbolbiblioteket; se varningen i varningar()
            continue
        x, y = (o["pts"][0] if o.get("pts") else (o.get("x", 0), o.get("y", 0)))
        g = o.get("grupp") or ""
        info = pl.get("grupper", {}).get(g, {}) if g else {}
        sak = str(info.get("sakring", "")).strip()
        rader.append({**kodkopplingar.koder(o["typ"], montage="utanpåliggande" if monteras_utanpa(o, pl) else "infälld"), "id": o["id"], "post": _namn_av(o, syms),
                      "rum": rum_for(pl, x, y) or "ej angivet", "grupp": g or "ingen grupp",
                      "sakring": (_med_enhet(sak) if sak else (STYR_SAKRING if _styrgrupp(info) else "ej angiven")) if g else "",
                      "kabel": (grupp_kabeltext(info) or "ej angiven") if g else "",
                      "matar": str(info.get("matar", "")).strip(),
                      **kodkopplingar.produkt(pl, o, p, monteras_utanpa(o, pl)),
                      "x": round(x), "y": round(y), "anm": str(o.get("anm", "")).strip(),
                      "_n": (p, int(re.search(r"(\d+)$", o["id"]).group(1)))})
    rader.sort(key=lambda r: r.pop("_n"))
    return rader


def exportera_objektlista_csv(pl, mal=None):
    """Skriver objektlistan som CSV (semikolon, UTF-8). Returnerar None när det inte finns några objekt med id."""
    rader = objektlista(pl)
    if not rader:
        return None
    mal = mal or PDF_FIL.with_name(PDF_FIL.stem + "_objektlista.csv")
    mal.parent.mkdir(parents=True, exist_ok=True)
    with open(mal, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Id", "Post", "Rum", "Grupp", "Säkring", "Kabel", "Matar", "E-nummer", "X mm", "Y mm", "Anmärkning"] + kodkopplingar.CSV_RUBRIK + kodkopplingar.PRODUKT_RUBRIK)
        for r in rader:
            w.writerow([r["id"], r["post"], r["rum"], r["grupp"], r["sakring"], r["kabel"], r["matar"], r["e_nr"],
                        r["x"], r["y"], r["anm"]] + kodkopplingar.csv_varden(r) + [r["tillverkare"], r["artikelnr"]])
    return mal


def tjockis_finns(pl):
    return tjockis_pa(pl) and any(d["antal"] > 1 for d in tjockisar(pl))


FORESKRIFT_PT = 8.5          # pt: texten i föreskriftsrutan
FORESKRIFT_RADH = 11.0       # pt: radavstånd
FORESKRIFT_INDRAG = 14.0     # pt: numret i vänsterkanten, texten indragen
NORR_BLOCK_H = 90.0          # pt: höjden på blocket med norrpil och skalstock ovanför namnrutan


def _radbryt(txt, bredd, pt):
    """Delar txt på blanksteg i rader som ryms på bredd pt (typsnittet Helvetica, som PDF:en använder)."""
    import pymupdf as fitz
    ut, rad = [], ""
    for ord_ in txt.replace("–", "-").replace("—", "-").split():
        prov = (rad + " " + ord_).strip()
        if rad and tbredd(prov, "helv", pt) > bredd:
            ut.append(rad)
            rad = ord_
        else:
            rad = prov
    if rad:
        ut.append(rad)
    return ut


def foreskrift_rader(pl, bredd):
    """Föreskriftsrutans punkter som en lista med radlistor: [[rad, rad], [rad], ...]. Tom när projektet inte har
    ritningsblock eller inga föreskrifter."""
    if not CFG.get("ritningsblock"):
        return []
    ut = []
    for t in (CFG.get("foreskrifter") or []):
        if isinstance(t, dict):
            if t.get("blad") and pl.get("_blad") and pl["_blad"] not in t["blad"] and not (
                    pl["_blad"] == "kraft" and any(pa_kraft(x) and x in t["blad"] for x in ("belysning", "tele"))):
                continue
            if t.get("bara_text_pa_ritning") and not (pl.get("_del") and delar_text_pa_ritning()):
                continue                   # raden ersätter en förklaringsrad och visas bara där förklaringen saknas (delplaner med text_pa_ritning)
            t = t["text"]
        ut.append(_radbryt(t, bredd, FORESKRIFT_PT))
    return ut


def namnruta_rader(pl, s, pap_namn):
    """Raderna i namnrutan som (etikett, värde). Utan ritningsblock de sex gamla raderna; med: ritningsnummer, revision
    och beställare tillkommer och datum är dagens (ritningsdatum). Ritningsnummer och revision anges i placeringen
    (meta.ritningsnr, meta.revision) och lämnas tomma tills de är angivna."""
    m = pl.get("meta", {})
    rader = [("Projekt", CFG.get("projekt_rad") or CFG["namn"]), ("Ritning", CFG["ritning_rad"])]
    if CFG.get("ritningsblock"):
        rader += [("Ritningsnr", m.get("ritningsnr", "")), ("Revision", m.get("revision", ""))]
        if CFG.get("bestallare"):
            rader.append(("Beställare", CFG["bestallare"]))
        datum = ritningsdatum(pl)
    else:
        datum = m.get("datum", "")
    rader += [("Status", m.get("status", "Preliminär")), ("Datum", datum),
              ("Ritad av", m.get("ritad_av", "")), ("Skala", f"1:{int(s)} ({pap_namn})")]
    return rader


def namnruta_hojd(pl):
    """Namnrutans höjd i pt: 150 för de sex gamla raderna, 16 mer per extra rad."""
    return 150.0 + 16.0 * (len(namnruta_rader(pl, 100, "")) - 6)


def _norrpil(sida, cx, cy, grader_moturs):
    """Norrpil: ring, skaft och fylld spets. grader_moturs = riktningen mot norr, grader moturs från rakt upp på
    sidan. 'N' vid spetsen."""
    import pymupdf as fitz
    a = math.radians(grader_moturs)
    dx, dy = -math.sin(a), -math.cos(a)           # PDF-koordinater: y växer nedåt
    nx_, ny_ = -dy, dx                              # vinkelrätt mot riktningen

    def pt(l, b=0.0):
        return fitz.Point(cx + dx * l + nx_ * b, cy + dy * l + ny_ * b)

    sida.draw_circle(fitz.Point(cx, cy), 26, color=(0, 0, 0), width=0.6)
    sida.draw_line(pt(-20), pt(8), color=(0, 0, 0), width=0.8)
    sida.draw_polyline([pt(24), pt(6, 7), pt(6, -7)], color=(0, 0, 0), fill=(0, 0, 0), width=0.4, closePath=True)
    sida.insert_text(fitz.Point(cx + dx * 37 - 3.5, cy + dy * 37 + 3.5), "N", fontsize=10, fontname="hebo")


def _skalstock(sida, x, y, s, max_pt):
    """Skalstock i verkligt mått vid ritningsskalan 1:s. Längd och antal fält väljs så att stocken ryms på max_pt."""
    import pymupdf as fitz
    kk = 72 / 25.4 / s                              # pt per verklig mm
    langd_m, nfalt = 5, 5
    for l, n in ((50, 5), (20, 5), (10, 5), (5, 5), (2, 2), (1, 2)):
        if l * 1000 * kk <= max_pt:
            langd_m, nfalt = l, n
            break
    steg_m = langd_m / nfalt
    bredd = steg_m * 1000 * kk
    for i in range(nfalt):
        r = fitz.Rect(x + i * bredd, y, x + (i + 1) * bredd, y + 5)
        sida.draw_rect(r, color=(0, 0, 0), fill=(0, 0, 0) if i % 2 == 0 else (1, 1, 1), width=0.5)
    for i in range(nfalt + 1):
        v = i * steg_m
        txt = (str(int(v)) if v == int(v) else str(v).replace(".", ",")) + (" m" if i == nfalt else "")
        sida.insert_text(fitz.Point(x + i * bredd - 2, y + 16), txt, fontsize=7.5, fontname="helv")


def _bef_i_pdf(pl):
    """Sant när PDF:en ritar befintliga objekt (och därför behöver en rad för dem i teckenförklaringen)."""
    return bool(any(o.get("bef") for o in pl["objekt"]) and not (pl.get("meta") or {}).get("export_utan_befintligt"))


def hogerkolumn_hojd(pl):
    """Ungefärlig höjd i pt som högerkolumnen (rubrik, teckenförklaring, gruppförteckning, namnruta) behöver."""
    per_grupp, totalt = raknare(pl)
    pn = _nya(pl)
    rader = len(totalt) - sum(1 for sym in symboler_med_montage(pl) if totalt.get(sym["namn"]) and not i_teckenforklaring(pl, sym)) + (1 if pl.get("meta", {}).get("ledningar_i_export") and gruppledningar(pl) else 0) + (1 if _bef_i_pdf(pl) else 0)
    if pl.get("meta", {}).get("ledningar_i_export") and tjockis_finns(pl):
        rader += 1
    if any(o["typ"] == "kabelstege" and o.get("bredd") for o in pn["objekt"]):
        rader += 1        # stegens förklaring tar två rader
    rader += len(markror_forklaring(pn["objekt"]))        # en rad per diameter och färg
    if any(o["typ"] == "armranna" for o in pn["objekt"]):
        rader += 1
    rader += sum(boll_forklaring_hojd(t) for _, t, _ in boll_forklaring(pl, float(pl.get("ritningsskala", CFG["ritningsskala"])))) / 26.0
    # en rad à 26 pt per boll, BOLL_FORKL_RADH mer per brytning
    grupper = sum(_grupprad_hojd(len(_grupp_innehall_rader(per_grupp[g], 186.0))) / 22.0 for g in per_grupp if g)
    extra = 0.0
    if CFG.get("ritningsblock"):
        extra += EXTRA_RAD * sum(1 for sym in symboler_med_montage(pl) if totalt.get(sym["namn"]) and i_teckenforklaring(pl, sym) and teckenforklaring_extra(pl, sym))
        extra += EXTRA_RAD * sum(1 for typ in ("kabelstege", "armranna")
                                 if any(o["typ"] == typ for o in pn["objekt"]) and ks_ar_hojdtext(pl, typ))
        fs = foreskrift_rader(pl, HOGERKOL_MIN - FORESKRIFT_INDRAG)       # kolumnens verkliga bredd är större: överskattar
        if fs:
            extra += 16 + 22 + sum(len(r) * FORESKRIFT_RADH + 3 for r in fs)
        if CFG.get("norr_grader") is not None or CFG.get("skalstock"):
            extra += NORR_BLOCK_H + 10
    return MARG + 72 + 24 + 26 * rader + 14 + 22 + 16 + 22 * grupper + 20 + namnruta_hojd(pl) + extra + MARG


def valj_papper(plan_b, plan_h, onskat="auto", hog_h=0):
    """(namn, bredd, höjd) i pt, liggande. 'auto' = minsta papper som rymmer planen med ram och
    högerkolumn (hog_h = högerkolumnens höjd); annars det önskade (och ett fel om planen inte ryms)."""
    behov_b = plan_b + 2 * MARG + 60 + HOGERKOL_MIN
    behov_h = plan_h + 2 * MARG
    if onskat == "auto":
        behov_h = max(behov_h, hog_h)
    namn_ordning = ["A4", "A3", "A2", "A1"]
    if onskat in PAPPER:
        namn_ordning = [onskat]
    for n in namn_ordning:
        w, h = PAPPER[n]
        if behov_b <= w and behov_h <= h:
            return n, w, h
    raise ValueError(f"Planen ryms inte på {'/'.join(namn_ordning)} i ritningsskala: behöver "
                     f"{behov_b / 72 * 25.4:.0f} x {behov_h / 72 * 25.4:.0f} mm papper. Välj större skala-nämnare.")


def papper_for(pl, bak, onskat=None):
    """(namn, bredd, höjd) som exporten använder: planens storlek plus högerkolumnens höjd. onskat ersätter CFG['papper'] (används av
    maxa_skala för att pröva ett visst papper)."""
    kk = 72 / 25.4 / float(pl.get("ritningsskala", CFG["ritningsskala"]))
    x0v, y0v, x1v, y1v = bak["visa"]
    onskat = CFG.get("papper", "auto") if onskat is None else onskat
    if CFG.get("ram") == "ruta":
        return valj_papper_ruta((x1v - x0v) * kk, (y1v - y0v) * kk, onskat, _ruta_kolumn_behov(pl),
                               forklaringar_under_h(pl, (x1v - x0v) * kk))
    return valj_papper((x1v - x0v) * kk, (y1v - y0v) * kk, onskat, hogerkolumn_hojd(pl))


BAKGRUND_OMGANG = 200        # figurer per finish() i PDF:ens bakgrund (se _rita_bakgrund)


def _rita_bakgrund(sh, figurer, P):
    """Underlagets figurer i PDF:en: grå linjer, lackbox och fyllda ytor, i ursprunglig ordning.  Sammanhängande figurer med samma stil ritas därför
    BAKGRUND_OMGANG åt gången med ett finish(); strängen hålls kort och ritordningen är densamma."""
    stil = {"fyll": dict(color=(0.6, 0.6, 0.6), fill=(0.86, 0.86, 0.86), width=0.3, closePath=True),
            "lack": dict(color=pdf_rgb("A-LACKBOX"), width=0.25, closePath=False),
            "linje": dict(color=UNDERLAG_RGB, width=0.25, closePath=False)}
    nu, i_omgang = None, 0
    for fig in figurer:
        k = "fyll" if fig["f"] else ("lack" if fig["k"] == "lack" else "linje")
        if k != nu or i_omgang >= BAKGRUND_OMGANG:
            if nu:
                sh.finish(**stil[nu])
            nu, i_omgang = k, 0
        pts = [P(x, y) for x, y in fig["p"]]
        sh.draw_polyline(pts + [pts[0]] if (k == "fyll" or fig["c"]) else pts)
        i_omgang += 1
    if nu:
        sh.finish(**stil[nu])


def _ant(n):
    """"""
    return f"   {n} st" if CFG.get("forklaring_antal", True) else ""


def forklaring_bara_bollar(pl):
    """Bladet har inga symbolrader i förklaringen, bara bollarnas (CFG['forklaring_bara_bollar'] = lista med blad).   Elcentral, standard, ta bort.
    Ställverk, standard, ta bort»."""
    return pl.get("_blad") in (CFG.get("forklaring_bara_bollar") or [])


FORKLARING_STANDARD = ("brytare", "vaxelbrytare", "trappbrytare", "dimmer", "dosa", "central", "stallverk", "vaning_upp", "vaning_ned")
FORKLARING_SPALT = 230          # pt: spaltbredd för förklaringarna under planen
FORKLARING_RAD, FORKLARING_RAD_TAT = 26, 23


def i_teckenforklaring(pl, sym):
    """Symbolen får en rad i förklaringen.   Littran står kvar vid armaturen på ritningen. Standardsymbolerna i FORKLARING_STANDARD står
    inte heller i förklaringen."""
    if sym.get("boll_ersatter_forklaring"):
        lagda = [o for o in pl.get("objekt", []) if o.get("typ") == sym["id"] and not o.get("dold") and not o.get("bef")]
        if lagda and all(o.get("boll_text") for o in lagda):
            return False
    return not littera_for(pl, sym["id"]) and sym["id"] not in FORKLARING_STANDARD and sym["id"] not in (CFG.get("forklaring_utan") or ())      # forklaring_utan: projektets egna undantag


def _forklaringssymbol(sida, sh, sym, cx, cy):
    """Symbolen som i teckenförklaringen (2,83 pt per mm, som symbolen i verklig storlek) med mitten i (cx, cy); linjer och ytor på formen sh, text direkt på sidan."""
    import pymupdf as fitz
    rgb = pdf_rgb(sym["lager"])
    for pr in symbol_prim(sym, 0, 0, 0, 1.0):
        if pr[0] == "l":
            sh.draw_line(fitz.Point(cx + pr[1] * 2.83, cy - pr[2] * 2.83), fitz.Point(cx + pr[3] * 2.83, cy - pr[4] * 2.83))
            sh.finish(color=rgb, width=0.7)
        elif pr[0] == "c":
            sh.draw_circle(fitz.Point(cx + pr[1] * 2.83, cy - pr[2] * 2.83), pr[3] * 2.83)
            sh.finish(color=rgb, width=0.7, fill=rgb if pr[4] else None)
        elif pr[0] == "p":
            sh.draw_polyline([fitz.Point(cx + px * 2.83, cy - py * 2.83) for px, py in pr[1]])
            sh.finish(color=rgb, width=0.7, fill=rgb if pr[2] else None, closePath=True)
        elif pr[0] == "t":
            sida.insert_text(fitz.Point(cx + pr[1] * 2.83, cy - pr[2] * 2.83), pr[4], fontsize=pr[3] * 2.83 * 1.1, fontname="helv", color=rgb)
    if sym.get("over_text"):      # över-texten (PIR) står i planen i etikettblocket; i förklaringen under symbolen, som förut
        sida.insert_text(fitz.Point(cx - 1.5 * 2.83, cy + 4.9 * 2.83), sym["over_text"], fontsize=1.1 * 2.83 * 1.1, fontname="helv", color=rgb)


def delplan_forklaring_rader(pl):
    """[(symbol, text)] för förklaringsraderna på en delplan: symbolerna i CFG['delplaner']['forklaring_symboler'] ({symbol-id: text}) som finns på
    bladet, i symbolbibliotekets ordning.  Namnet står alltså i förklaringen och inte vid symbolen (namn_vid_symbol)."""
    onskade = (delplaner_cfg() or {}).get("forklaring_symboler") or {}
    finns = {o.get("typ") for o in pl.get("objekt") or []}
    return [(sym, str(onskade[sym["id"]])) for sym in symboler() if sym["id"] in onskade and sym["id"] in finns]


def _delplan_forklaring(sida, pl, rx, y):
    """Förklaringsrutan på en delplan, med symbolen och texten per rad (bara det som delplan_forklaring_rader ger). Returnerar y under den."""
    rader = delplan_forklaring_rader(pl)
    if not rader:
        return y
    import pymupdf as fitz
    rubrik = "FÖRKLARING"
    sida.insert_text(fitz.Point(rx, y + 11), rubrik, fontsize=12, fontname="hebo")
    sida.draw_line(fitz.Point(rx, y + 14), fitz.Point(rx + tbredd(rubrik, "hebo", 12), y + 14), color=(0, 0, 0), width=0.6)
    y += 24
    sh = sida.new_shape()
    for sym, txt in rader:
        _forklaringssymbol(sida, sh, sym, rx + 24, y + 8)
        sida.insert_text(fitz.Point(rx + 70, y + 12), txt, fontsize=10, fontname="helv")
        y += 26
    sh.commit()
    return y + 14


def _teckenforklaring(sida, pl, rx, y, rubrik="Teckenförklaring", understruken=False):
    """Teckenförklaringen (bara använda symboler) från (rx, y). Returnerar y under den."""
    import pymupdf as fitz
    per_grupp, totalt = raknare(pl)
    pln = _nya(pl)                  # teckenförklaringen gäller nytt material; befintligt har en egen rad
    if forklaring_bara_bollar(pl):  # bara bollarnas rader; utan bollar ingen förklaring alls
        if not boll_forklaring(pl, float(pl.get("ritningsskala", CFG["ritningsskala"]))):
            return y
        totalt, pln = {}, {**pln, "objekt": []}
    sida.insert_text(fitz.Point(rx, y + 11), rubrik, fontsize=12, fontname="hebo")
    if understruken:
        sida.draw_line(fitz.Point(rx, y + 14), fitz.Point(rx + tbredd(rubrik, "hebo", 12), y + 14),
                       color=(0, 0, 0), width=0.6)
    y += 24
    rad = FORKLARING_RAD_TAT if pl.get("_tat") else FORKLARING_RAD
    sh2 = sida.new_shape()
    for nr, text in kabelmarke_forklaring(pln):
        rgbt = pdf_rgb("E-TELE")
        br = tbredd(nr, "helv", 8)
        for xa, xb in ((rx + 4, rx + 29 - br / 2 - 2), (rx + 29 + br / 2 + 2, rx + 54)):
            sh2.draw_line(fitz.Point(xa, y + 8), fitz.Point(xb, y + 8))
            sh2.finish(color=rgbt, width=1.2)
        sida.insert_text(fitz.Point(rx + 29 - br / 2, y + 11), nr, fontsize=8, fontname="helv", color=rgbt)
        sida.insert_text(fitz.Point(rx + 70, y + 12), text, fontsize=10, fontname="helv")
        y += 26
    skrivna = set()          # två typer med samma namn (rörutloppet för belysning och för kraft) får en rad
    spalt = pl.get("_spalt")     # (nedersta y, spaltbredd): förklaringarna under planen, i spalter åt höger
    topp, lagsta = y, y
    for sym in symboler_med_montage(pl):
        n = totalt.get(sym["namn"], 0)
        if not n or sym["namn"] in skrivna or not i_teckenforklaring(pl, sym):
            continue
        skrivna.add(sym["namn"])
        if spalt and y + rad + EXTRA_RAD > spalt[0] and y > topp:
            rx, y = rx + spalt[1], topp
        _forklaringssymbol(sida, sh2, sym, rx + 24, y + 8)
        namn = (CFG.get("forklaring_namn") or {}).get(sym["id"]) or sym["namn"]    # projektets eget namn på raden
        namn += sym.get("forklaring_tillagg") or ""
        if CFG.get("ritningsblock"):
            # littera i egen kolumn, så att namnen står i linje även för symboler utan littera
            sida.insert_text(fitz.Point(rx + 70, y + 12), littera_for(pl, sym["id"]), fontsize=10, fontname="hebo")
            sida.insert_text(fitz.Point(rx + 70 + LITTERA_KOL, y + 12), f"{namn}{_ant(n)}", fontsize=10, fontname="helv")
            extra = teckenforklaring_extra(pl, sym)
            if extra:
                sida.insert_text(fitz.Point(rx + 70 + LITTERA_KOL, y + 22), extra, fontsize=7.5, fontname="helv", color=RITNING_SVART)
            y += rad + (EXTRA_RAD if extra else 0)
            continue
        sida.insert_text(fitz.Point(rx + 70, y + 12), f"{namn}{_ant(n)}", fontsize=10, fontname="helv")
        y += rad
    if any(o["typ"] == "kabelstege" and o.get("bredd") for o in pln["objekt"]):
        rgbk = pdf_rgb("E-KANAL")
        for xx in (rx + 8, rx + 44):
            sh2.draw_line(fitz.Point(xx, y + 2), fitz.Point(xx, y + 16))
            sh2.finish(color=rgbk, width=0.9)
        for yy in (y + 2, y + 16):
            sh2.draw_line(fitz.Point(rx + 8, yy), fitz.Point(rx + 44, yy))
            sh2.finish(color=rgbk, width=0.9)
        for xx in (rx + 20, rx + 32):
            sh2.draw_line(fitz.Point(xx, y + 2), fitz.Point(xx, y + 16))
            sh2.finish(color=rgbk, width=0.45)
        std = ks_standard(pl)
        utan_boll = [o for o in pln["objekt"] if o["typ"] == "kabelstege" and o.get("bredd") and not o.get("lodrat") and not har_boll(o)]
        if not utan_boll:
            sida.insert_text(fitz.Point(rx + 70, y + 12), "KS = KABELSTEGE", fontsize=10, fontname="helv")
            y += 26
        elif std:
            sida.insert_text(fitz.Point(rx + 70, y + 8), "KS = KABELSTEGE,", fontsize=10, fontname="helv")
            sida.insert_text(fitz.Point(rx + 70, y + 20), "DÄR INGET ANNAT ANGES:", fontsize=10, fontname="helv")
            sida.insert_text(fitz.Point(rx + 70, y + 32), f"BREDD {std[0]}, UK {tusental(std[1])} {HOJD_REF}", fontsize=10, fontname="helv")
            y += 46
        else:
            sida.insert_text(fitz.Point(rx + 70, y + 8), "KS = KABELSTEGE,", fontsize=10, fontname="helv")
            sida.insert_text(fitz.Point(rx + 70, y + 20), "BREDD ENLIGT PLANRITNING", fontsize=10, fontname="helv")
            ks_h = ks_ar_hojdtext(pl, "kabelstege")
            if ks_h:
                sida.insert_text(fitz.Point(rx + 70, y + 30), ks_h, fontsize=7.5, fontname="helv", color=RITNING_SVART)
            y += 36 + (EXTRA_RAD if ks_h else 0)
    elif totalt.get("Kabelstege"):
        sh2.draw_line(fitz.Point(rx + 8, y + 8), fitz.Point(rx + 44, y + 8))
        sh2.finish(color=pdf_rgb("E-KANAL"), width=1.6)
        sida.insert_text(fitz.Point(rx + 70, y + 12), f"Kabelstege{_ant(totalt['Kabelstege'])}", fontsize=10, fontname="helv")
        y += 26
    for dim, mtxt in markror_forklaring(pln["objekt"]):
        rgbm = pdf_rgb("E-MARK")
        sh2.draw_line(fitz.Point(rx + 4, y + 8), fitz.Point(rx + 15, y + 8))
        sh2.finish(color=rgbm, width=1.2)
        sh2.draw_line(fitz.Point(rx + 40, y + 8), fitz.Point(rx + 54, y + 8))
        sh2.finish(color=rgbm, width=1.2)
        if dim:
            sida.insert_text(fitz.Point(rx + 17, y + 11), str(dim), fontsize=8, fontname="helv", color=rgbm)
        sida.insert_text(fitz.Point(rx + 70, y + 12), mtxt, fontsize=10, fontname="helv")
        y += 26
    if any(o["typ"] == "armranna" for o in pln["objekt"]):
        # armaturrännan: heldragen tjock linje; beteckningen (AR + bredden i mm) och höjden står bara här, inte på rännan i planen
        rgba = pdf_rgb("E-ARMRANNA")
        sh2.draw_line(fitz.Point(rx + 4, y + 8), fitz.Point(rx + 54, y + 8))
        sh2.finish(color=rgba, width=2.0)
        sida.insert_text(fitz.Point(rx + 70, y + 12), armranna_forklaring(pln["objekt"]), fontsize=10, fontname="helv")
        ar_h = ks_ar_hojdtext(pl, "armranna")
        if ar_h:
            sida.insert_text(fitz.Point(rx + 70, y + 22), ar_h, fontsize=7.5, fontname="helv", color=RITNING_SVART)
        y += 26 + (EXTRA_RAD if ar_h else 0)
    boll_rader = boll_forklaring(pl, float(pl.get("ritningsskala", CFG["ritningsskala"])))
    if boll_rader:      # bollarna: samma ring och siffra som på planen, texten bredvid, bruten när den inte ryms i kolumnen
        lagen = []
        for nr, txt, lager in boll_rader:
            _boll_ring(sh2, fitz.Point(rx + 29, y + 8), pdf_rgb(lager))
            for j, rad in enumerate(boll_forklaring_rader(txt)):
                sida.insert_text(fitz.Point(rx + BOLL_FORKL_TEXT_X, y + 12 + BOLL_FORKL_RADH * j), rad, fontsize=10, fontname="helv")
            lagen.append((nr, lager, y))
            y += boll_forklaring_hojd(txt)
        sh2.commit()             # ringarna före siffrorna, annars täcker den vita ringen siffran
        sh2 = sida.new_shape()
        for nr, lager, yb in lagen:
            _boll_siffra(sida, fitz.Point(rx + 29, yb + 8), nr, pdf_rgb(lager))
    if pl.get("meta", {}).get("ledningar_i_export") and gruppledningar(pl):
        sh2.draw_line(fitz.Point(rx + 8, y + 8), fitz.Point(rx + 44, y + 8))
        sh2.finish(color=pdf_rgb("E-LEDNING"), width=0.8, dashes="[4 3] 0")
        sida.insert_text(fitz.Point(rx + 70, y + 12), "Gruppledning, schematisk (ej dragningsväg)", fontsize=10, fontname="helv")
        y += 26
        if tjockis_finns(pl):
            sh2.draw_line(fitz.Point(rx + 8, y + 8), fitz.Point(rx + 44, y + 8))
            sh2.finish(color=pdf_rgb("E-LEDNING"), width=2.4)
            sida.insert_text(fitz.Point(rx + 70, y + 12), "Flera gruppledningar i samma sträckning, text = grupper", fontsize=10, fontname="helv")
            y += 26
    if _bef_i_pdf(pl):
        sh2.draw_line(fitz.Point(rx + 8, y + 8), fitz.Point(rx + 44, y + 8))
        sh2.finish(color=BEF_RGB, width=1.0, dashes=BEF_STRECK_PT)
        sida.insert_text(fitz.Point(rx + 70, y + 12), "Befintlig installation (grå, streckad)", fontsize=10, fontname="helv",
                         color=RITNING_SVART)
        y += 26
    sh2.commit()
    y += 14
    return y


def _grupp_innehall_rader(innehall, bredd):
    """Innehållet i en grupprad ('3 Armatur, 1 Nödbelysning') radbrutet på bredd pt vid 8 pt."""
    return _radbryt(", ".join(f"{a} {n}" for n, a in innehall.items()), bredd, 8.0) or [""]


def _grupprad_hojd(antal_rader):
    """Höjden i pt på en rad i gruppförteckningen: 22, och 9 mer per rad därutöver."""
    return 22.0 + 9.0 * max(0, antal_rader - 2) if antal_rader > 1 else 22.0


def _gruppforteckning(sida, pl, rx, rb, y, rubrik="Gruppförteckning"):
    """Gruppförteckningen från (rx, y) över bredden rb. Returnerar y under den."""
    import pymupdf as fitz
    per_grupp, _ = raknare(pl)
    sida.insert_text(fitz.Point(rx, y + 11), rubrik, fontsize=12, fontname="hebo")
    y += 22
    kol = [0, 60, 150, rb - 190]
    for i, t in enumerate(("Grupp", "Säkring", "Matar", "Innehåll")):
        sida.insert_text(fitz.Point(rx + kol[i], y + 10), t, fontsize=9, fontname="hebo")
    y += 16
    sida.draw_line(fitz.Point(rx, y), fitz.Point(rx + rb, y), width=0.6)
    for g in sorted((k for k in per_grupp if k), key=_nat):
        info = pl.get("grupper", {}).get(g, {})
        sak = str(info.get("sakring", "")).strip()
        inn_rader = _grupp_innehall_rader(per_grupp[g], rb - kol[3] - 4)
        sida.insert_text(fitz.Point(rx + kol[0], y + 13), g, fontsize=10, fontname="hebo")
        sida.insert_text(fitz.Point(rx + kol[1], y + 13), (sak + " A") if sak else "", fontsize=10, fontname="helv")
        sida.insert_text(fitz.Point(rx + kol[2], y + 13), str(info.get("matar", "")), fontsize=10, fontname="helv")
        for k, rad_ in enumerate(inn_rader):          # innehållet radbryts i sin kolumn i stället för att löpa förbi kanten
            sida.insert_text(fitz.Point(rx + kol[3], y + (13 if len(inn_rader) == 1 else 9.5 + 9 * k)), rad_, fontsize=8, fontname="helv")
        y += _grupprad_hojd(len(inn_rader))
        sida.draw_line(fitz.Point(rx, y), fitz.Point(rx + rb, y), width=0.3, color=(0.6, 0.6, 0.6))
    return y


def foreskrift_markor(i):
    """Markören framför en föreskrift: tankstreck, eller projektets `foreskrift_markor`."""
    return str(CFG.get("foreskrift_markor") or "").strip() or "–"


def _foreskrifter(sida, pl, rx, rb, y, rubrik="Föreskrifter och hänvisningar", lucka=16):
    """Föreskrifts- och hänvisningsrutan (bara för projekt med ritningsblock). `lucka` är luften ovanför rubriken i pt.
    Returnerar y under den."""
    import pymupdf as fitz
    punkter = foreskrift_rader(pl, min(500.0, rb) - FORESKRIFT_INDRAG)      # samma bredd som namnrutan (högst 500 pt)
    if punkter:
        y += lucka
        sida.insert_text(fitz.Point(rx, y + 11), rubrik, fontsize=12, fontname="hebo")
        y += 22
        for i, rader_i in enumerate(punkter, 1):
            sida.insert_text(fitz.Point(rx, y + 9), foreskrift_markor(i), fontsize=FORESKRIFT_PT, fontname="helv")
            for rad in rader_i:
                sida.insert_text(fitz.Point(rx + FORESKRIFT_INDRAG, y + 9), rad, fontsize=FORESKRIFT_PT, fontname="helv")
                y += FORESKRIFT_RADH
            y += 3
    return y


def _hogerkolumn_klassisk(sida, pl, PW, PH, marg, plan_b, pap_namn, s):
    """Höger kolumn som förut: rubrik, teckenförklaring, gruppförteckning, föreskrifter, norrpil, skalstock och namnruta."""
    import pymupdf as fitz
    # ---- höger kolumn
    rx = marg + plan_b + 60
    rb = PW - marg - rx
    y = marg
    sida.insert_text(fitz.Point(rx, y + 16), CFG["titel"], fontsize=min(18, rb / max(8, len(CFG["titel"])) * 1.9),
                     fontname="hebo")
    y += 34
    if CFG.get("underrubrik"):
        sida.insert_text(fitz.Point(rx, y + 10), CFG["underrubrik"], fontsize=10, fontname="helv")
    y += 38
    y = _teckenforklaring(sida, pl, rx, y)
    y = _gruppforteckning(sida, pl, rx, rb, y)
    y = _foreskrifter(sida, pl, rx, rb, y)
    # norrpil och skalstock ovanför namnrutan
    namn_rader = namnruta_rader(pl, s, pap_namn)
    nb, nh = min(500.0, rb), namnruta_hojd(pl)
    nx, ny = PW - marg - nb, PH - marg - nh
    if CFG.get("ritningsblock") and (CFG.get("norr_grader") is not None or CFG.get("skalstock")):
        by = ny - NORR_BLOCK_H - 10
        if CFG.get("norr_grader") is not None:
            _norrpil(sida, rx + 50, by + NORR_BLOCK_H / 2, float(CFG["norr_grader"]))
        if CFG.get("skalstock"):
            _skalstock(sida, rx + 130, by + NORR_BLOCK_H / 2 + 10, s, min(rb - 140, 220.0))
    sida.draw_rect(fitz.Rect(nx, ny, nx + nb, ny + nh), color=(0, 0, 0), width=0.8)
    sida.insert_text(fitz.Point(nx + 12, ny + 26), firma_text().replace(" - ", " – "), fontsize=13, fontname="hebo")
    rader = namn_rader
    yy = ny + 48
    for a, b in rader:
        sida.insert_text(fitz.Point(nx + 12, yy), a, fontsize=8, fontname="helv", color=RITNING_SVART)
        sida.insert_text(fitz.Point(nx + 90, yy), b, fontsize=10, fontname="helv")
        yy += 16
    sida.insert_text(fitz.Point(nx + 12, ny + nh - 8), CFG["underlag_text"], fontsize=7, fontname="helv",
                     color=RITNING_SVART)



RUTA_FL = 113.4
RUTA_F = 56.7
RUTA_PLAN_LUCKA = 14.0    # pt: luft mellan ramen och planen
RUTA_HOGERKOL_MIN = 283.5
RUTA_UNDER_PLAN = 76.0    # pt: utrymme under planen för norrpil och skalstock
RUTA_NB = 283.5
RUTA_NH = 504.0
HANDLING_BENAMNING = {"PH": "Programhandling", "FH": "Förslagshandling", "SH": "Systemhandling", "BH": "Bygghandling",
                      "TH": "Tillverkningshandling", "RH": "Relationshandling", "FM": "Förvaltningshandling"}
STATUS_SS32209 = ("För information", "Preliminär", "För granskning", "Förfrågningsunderlag", "Godkänd",
                  "Under arbete", "För egenkontroll", "Egenkontrollerad", "Egenkontrollerad med kommentar", "För kommentarer", "Kommenterad",
                  "Granskad", "Granskad med kommentarer", "Oberoende granskad", "Oberoende granskad med kommentar", "För godkännande",
                  "Godkänd med kommentarer", "Ej godkänd", "Beräkning/konstruktion", "Kalkyl", "Kontrakt", "För fastställelse", "Fastställd")


def handling_benamning(m):
    """Namnrutans HANDLING-rad: benämningen för meta.handling (BH → Bygghandling); en okänd kod skrivs som den står."""
    k = str((m or {}).get("handling") or "").strip().upper()
    return HANDLING_BENAMNING.get(k, k)


def handling_gallande(m):
    """Handlingen är gällande först när statusen är Godkänd (SS 32209:2024 tabell 2, G1)."""
    return str((m or {}).get("status") or "").strip().lower() == "godkänd"
FIRMA_TEL = firma.TEL
FIRMA_MEJL = firma.MEJL
FIRMA_LOGO = firma.LOGO
BEST_LOGO_H = 44.0


def bestallare_logo():
    """None när projektet
    inte anger någon. Anges en logotyp som inte går att hitta är det ett fel: handlingarna ska inte lämna huset utan den."""
    n = CFG.get("bestallare_logo")
    if not n:
        return None
    p = Path(n)
    if not p.is_absolute():
        p = FIRMA_LOGO.parent / n
    if not p.exists():
        raise FileNotFoundError(f"Beställarens logotyp finns inte: {p}")
    return p


def firma_dokument():
    """"""
    return {"logo": str(FIRMA_LOGO) if FIRMA_LOGO.exists() else "", "uppdragsnr": CFG.get("projektnr", ""), "projektnamn": CFG["namn"]}


def firma_ar_bestallare():
    """True när handlingarna går ut i beställarens namn: CFG['firmaprofil'] = 'bestallare' och en beställarlogotyp finns."""
    return CFG.get("firmaprofil") == "bestallare" and bestallare_logo() is not None


def firma_text():
    """Firmanamnet i sidfötter och rubriker:"""
    return firma.NAMN if firma_ar_bestallare() else f"{firma.KORT} - {firma.BYRA}"


def ruta_nh():
    """Namnrutans höjd:  I beställarens profil ligger logotypen i
    firmarutan, så ingen separat beställarruta läggs till."""
    return RUTA_NH + (BEST_LOGO_H if bestallare_logo() and not firma_ar_bestallare() else 0)


def _logo_i_ruta(sida, logo, ruta):
    """Lägger logotypen i ruta (fitz.Rect), centrerad, med bildformatet bevarat. Returnerar den ritade rektangeln."""
    import pymupdf as fitz
    pm = fitz.Pixmap(str(logo))
    k = min(ruta.width / pm.width, ruta.height / pm.height)
    w, h = pm.width * k, pm.height * k
    r = fitz.Rect(ruta.x0 + (ruta.width - w) / 2, ruta.y0 + (ruta.height - h) / 2,
                  ruta.x0 + (ruta.width + w) / 2, ruta.y0 + (ruta.height + h) / 2)
    sida.insert_image(r, filename=str(logo))
    return r

BLAD = {
    "kanalisation": {"namn": "KANALISATION", "kod": "E-61", "kategorier": ("fordelning", "kanalisation"), "typer": ("kabelstege", "markror", "armranna"),
                    "utom": ("dosa",)},
    "kraft": {"namn": "KRAFT", "kod": "E-63", "kategorier": ("uttag", "kraft", "fordelning"), "typer": ("kraftkabel", "givarror", "tomror")},
    "belysning": {"namn": "BELYSNING", "kod": "E-63F", "kategorier": ("belysning", "fordelning"), "typer": ("ledlist",)},
    "tele": {"namn": "TELE", "kod": "E-64", "kategorier": ("tele",), "typer": ("fiberkabel", "nodsignalkabel", "teleror", "busskabel", "datakabel")},
}


def pa_kraft(blad):
    """"""
    return blad in ("belysning", "tele") and bool(CFG.get(f"{blad}_pa_kraft"))


def blad_def(blad):
    """"""
    b = BLAD[blad]
    if blad == "kraft":
        for annat in ("belysning", "tele"):
            if pa_kraft(annat):
                bl = BLAD[annat]
                b = {**b, "kategorier": tuple(dict.fromkeys(b["kategorier"] + bl["kategorier"])),
                     "typer": tuple(dict.fromkeys(b["typer"] + bl["typer"]))}
        return b
    if pa_kraft(blad):
        return {**b, "kategorier": (), "typer": (), "tom": True}
    return b


def blad_urval(pl, blad):
    """Planen med bara det som hör till bladet. Fri text följer med på alla blad; centralen (kategori fordelning) står på
    kanalisation, kraft och belysning som referens. Kabelstege, markrör och armaturränna hör till kanalisation (E-61)."""
    b = blad_def(blad)
    kat = {x["id"]: x.get("kategori") for x in symboler()}

    till_central = blad == "tele" and any(o.get("typ") == "nodsignalkabel" for o in pl["objekt"])

    def hor(o):
        t = o.get("typ")
        if t in b.get("utom", ()):
            return False
        if o.get("blad") and (t in KABELLINJER or t == "tomdosa" or t in VANING_TYPER):
            eget = "kraft" if pa_kraft(o["blad"]) else o["blad"]
            return not b.get("tom") and eget == blad
        return not b.get("tom") and (t == "text" or t in b["typer"] or kat.get(t) in b["kategorier"] or (till_central and t == "central"))

    urval = [o for o in pl["objekt"] if hor(o) and not o.get("dold")]
    eget = {o.get("grupp") for o in urval if o.get("grupp") and o.get("typ") not in ("dosa", "text") and kat.get(o.get("typ")) != "fordelning"}
    if any(o.get("typ") == "dosa" and o.get("grupp") and o["grupp"] not in eget for o in urval):
        bor_annat = {o.get("grupp") for o in pl["objekt"] if o.get("grupp") and o.get("typ") not in ("dosa", "text") and kat.get(o.get("typ")) != "fordelning" and not o.get("dold")}
        urval = [o for o in urval if not (o.get("typ") == "dosa" and o.get("grupp") and o["grupp"] not in eget and o["grupp"] in bor_annat)]
    return {**pl, "_blad": blad, "_objekt_alla": pl["objekt"], "objekt": urval}


def _har_eget_innehall(objekt):
    """Något av objekten är bladets eget: centralen (kategori fordelning) och fri text är referens och räcker inte."""
    kat = {x["id"]: x.get("kategori") for x in symboler()}
    return any(o.get("typ") != "text" and kat.get(o.get("typ")) != "fordelning" for o in objekt)


def blad_har_innehall(pl, blad):
    """Bladet ritas bara när det har något eget: centralen och fri text är referens och räcker inte."""
    return _har_eget_innehall(blad_urval(pl, blad)["objekt"])


def ritningsnr_for(pl, blad):
    """Tom sträng om inget finns."""
    nr = (pl.get("meta") or {}).get("ritningsnr", "")
    if isinstance(nr, dict):
        v = str(nr.get(blad, "")).strip()
    else:
        v = str(nr).strip() if blad is None or (not CFG.get("ritningsnr_blad") and blad != HUVUDLEDNING) else ""
    return v or str((CFG.get("ritningsnr_blad") or {}).get(blad, "")).strip()


def _har_grupper(pl):
    """Bladet har symboler med grupp, alltså en gruppförteckning att visa. Kanalisation har inga."""
    return pl.get("_blad") != "kanalisation" and any(k for k in raknare(pl)[0])


FORKLARINGAR = "forklaringar"


def forklaringar_separat():
    """Förklaringarna (teckenförklaringen) ligger på en egen ritning, med en sektion per blad, och de andra ritningarna har bara
    en hänvisning (CFG['forklaringar'] = 'separat').  Av som standard: förklaringarna står i högerkolumnen."""
    return CFG.get("ram") == "ruta" and CFG.get("forklaringar") == "separat"


def _hanvisning_forklaringar(sida, pl, rx, rb, y):
    """Hänvisningen som ersätter teckenförklaringen i högerkolumnen när förklaringarna är på egen ritning. Returnerar y under den."""
    import pymupdf as fitz
    rubrik = "FÖRKLARINGAR"
    sida.insert_text(fitz.Point(rx, y + 11), rubrik, fontsize=12, fontname="hebo")
    sida.draw_line(fitz.Point(rx, y + 14), fitz.Point(rx + tbredd(rubrik, "hebo", 12), y + 14),
                   color=(0, 0, 0), width=0.6)
    y += 24
    nr = ritningsnr_for(pl, FORKLARINGAR)
    for rad in _radbryt(f"Förklaringar: se ritning {nr} Förklaringar." if nr else "Förklaringar: se ritningen Förklaringar.", rb, 10.0):
        sida.insert_text(fitz.Point(rx, y + 10), rad, fontsize=10, fontname="helv")
        y += 13
    return y + 14


def _forklaringar_i_kolumn(sida, pl, rx, rb, y):
    """Högerkolumnens innehåll ovanför namnrutan: föreskrifter och hänvisningar överst, sedan förklaringar (eller en hänvisning
    till förklaringsritningen) och, när projektet slagit på den, gruppförteckningen.  Returnerar y under det sista."""
    if "_tat" not in pl:
        pl = {**pl, "_tat": _kolumn_for_hog(pl)}
    y0 = y
    i_text = bool(pl.get("_del") and delar_text_pa_ritning())      # delplaner med text_pa_ritning har ingen hänvisning till förklaringsritningen
    y = _foreskrifter(sida, pl, rx, rb - 10, y, "FÖRESKRIFTER" if i_text else "FÖRESKRIFTER OCH HÄNVISNINGAR", lucka=0)     # 10 pt innermarginal mot ramen
    if y > y0:                                   # luft mellan rutorna bara när föreskrifter ritades (3 pt ligger redan under dem)
        y += 27
    if i_text:
        y = _delplan_forklaring(sida, pl, rx, y)      # delplaner med text_pa_ritning: allt står på ritningen; bara de symboler projektet lyft till förklaringen får en rad, och ingen hänvisning
    elif forklaringar_separat():
        y = _hanvisning_forklaringar(sida, pl, rx, rb, y)
    else:
        y = _teckenforklaring(sida, pl, rx, y, "FÖRKLARINGAR", True)
    if _gruppforteckning_pa(pl):
        y = _gruppforteckning(sida, pl, rx, rb, y, "GRUPPFÖRTECKNING")
    return y


def _gruppforteckning_pa(pl):
    """Koden är kvar som reservation."""
    return bool(CFG.get("gruppforteckning")) and _har_grupper(pl)


def _ruta_kolumnhojd(pl):
    """Provritas på en tillfällig sida."""
    import pymupdf as fitz
    d = fitz.open()
    sida = d.new_page(width=PAPPER["A1"][0], height=PAPPER["A1"][1])
    y = _forklaringar_i_kolumn(sida, pl, 0, RUTA_NB, 0)
    d.close()
    return y


def _ruta_hojd_behov(kolumn):
    """Papperets höjd (pt) för en högerkolumn med innehållet kolumn pt högt: ramen, anteckningen om underlaget och namnrutan under."""
    return RUTA_F + 16 + kolumn + 12 + 30 + ruta_nh() + RUTA_F


def _kolumn_for_hog(pl):
    """"""
    return _ruta_hojd_behov(_ruta_kolumnhojd({**pl, "_tat": False})) > PAPPER["A1"][1]


def _ruta_kolumn_behov(pl):
    """"""
    sidor = [p for p in (blad_urval(pl, b) for b in BLAD if blad_har_innehall(pl, b)) if p["objekt"]] or [pl]
    return _ruta_hojd_behov(max(_ruta_kolumnhojd(p) for p in sidor))


def forklaringar_under_h(pl, plan_b):
    """None när projektet inte valt det."""
    if CFG.get("forklaringar") != "under":
        return None
    sidor = [p for p in (blad_urval(pl, b) for b in BLAD if blad_har_innehall(pl, b)) if p["objekt"]] or [pl]
    antal = max(1, int((plan_b - 14) // FORKLARING_SPALT))
    hogst = max(_ruta_kolumnhojd(p) for p in sidor)
    return 24 + math.ceil(max(hogst - 24, 0) / antal / FORKLARING_RAD) * FORKLARING_RAD + EXTRA_RAD + 12


def slips_skala(pap_namn):
    """Hur mycket ritningsslipsen förminskas på papperet.  Utan värdet ritas den i full storlek, som förut."""
    return float(CFG.get("slips_a3") or 1.0) if pap_namn == "A3" else 1.0


def valj_papper_ruta(plan_b, plan_h, onskat="auto", kol_h=0.0, under_h=None):
    """(namn, bredd, höjd) i pt: minsta papper, från det önskade och uppåt, som rymmer ram, plan, högerkolumn (kol_h = dess
    behov av papperets höjd) och utrymmet under planen. Ryms högerkolumnen inte på det önskade papperet väljs nästa storlek."""
    behov_b = RUTA_FL + 2 * RUTA_PLAN_LUCKA + plan_b + RUTA_HOGERKOL_MIN + RUTA_F
    behov_h = max(2 * RUTA_F + 2 * RUTA_PLAN_LUCKA + plan_h + RUTA_UNDER_PLAN, kol_h)
    alla = ["A4", "A3", "A2", "A1"]
    ordning = alla[alla.index(onskat):] if onskat in alla else ["A3", "A2", "A1"]
    for n in ordning:
        w, h = PAPPER[n]
        k = slips_skala(n)
        if k < 1:       # förminskad slips: både bredden och kolumnens höjd krymper
            fri = 2 * RUTA_F + 2 * RUTA_PLAN_LUCKA + plan_h + RUTA_UNDER_PLAN
            if behov_b - RUTA_HOGERKOL_MIN * (1 - k) <= w and max(fri, 2 * RUTA_F + (kol_h - 2 * RUTA_F) * k) <= h:
                return n, w, h
        if behov_b <= w and behov_h <= h:
            return n, w, h
        if under_h is not None and behov_b <= w and max(2 * RUTA_F + RUTA_PLAN_LUCKA + plan_h + under_h, _ruta_hojd_behov(0)) <= h:
            return n, w, h
    raise ValueError(f"Planen och högerkolumnen ryms inte på {'/'.join(ordning)} i ritningsskala: behöver "
                     f"{behov_b / 72 * 25.4:.0f} x {behov_h / 72 * 25.4:.0f} mm papper. Välj större skala-nämnare.")


SKALSERIE = (20, 50, 100, 200, 500, 1000)
MELLANSKALOR = (25, 40, 75, 150, 300, 400)
PAPPER_ORDNING = ("A3", "A2", "A1")


def skalserie(mellan=False):
    """Skalnämnarna rutinen prövar, störst skala (minst nämnare) först."""
    return sorted(set(SKALSERIE) | (set(MELLANSKALOR) if mellan else set()))


def _fri_yta_pt(papper_namn):
    """Högerkolumnens höjdbehov är inte med."""
    w, h = PAPPER[papper_namn]
    if CFG.get("ram") == "ruta":
        return w - (RUTA_FL + 2 * RUTA_PLAN_LUCKA + RUTA_HOGERKOL_MIN + RUTA_F), h - (2 * RUTA_F + 2 * RUTA_PLAN_LUCKA + RUTA_UNDER_PLAN)
    return w - (2 * MARG + 60 + HOGERKOL_MIN), h - 2 * MARG


def blad_fyllning(bak, skala, papper_namn):
    """(andel av ytans bredd, andel av ytans höjd) som planen tar vid skalan 1:skala på papperet. 1,0 = planen fyller hela ytan i det ledet."""
    x0v, y0v, x1v, y1v = bak["visa"]
    kk = 72 / 25.4 / float(skala)
    fb, fh = _fri_yta_pt(papper_namn)
    return round((x1v - x0v) * kk / fb, 3), round((y1v - y0v) * kk / fh, 3)


def maxa_skala(pl, bak, papper_namn, mellan=False):
    """Största skala i serien där planen, högerkolumnen och namnrutan ryms på exakt det här papperet; None om ingen ryms.
    Högerkolumnens höjd räknas om för varje skala (bollförklaringens mått beror på skalan)."""
    for sk in skalserie(mellan):
        fb, fh = _fri_yta_pt(papper_namn)
        x0v, y0v, x1v, y1v = bak["visa"]
        kk = 72 / 25.4 / sk
        if (x1v - x0v) * kk > fb or (y1v - y0v) * kk > fh:
            continue                                        # planen ryms inte: kolumnen behöver inte räknas
        try:
            if papper_for({**pl, "ritningsskala": sk}, bak, onskat=papper_namn)[0] == papper_namn:
                return sk
        except ValueError:
            continue
    return None


def maxa_blad(pl, bak, mellan=False):
    """Rutinen: behåll papperet (det angivna, annars det OpenElplan väljer vid den nuvarande skalan) och ta den största skala som ryms.
    Returnerar {papper, skala, fyllning, nu: {skala, fyllning}, tabell}; tabell = största skala på A3, A2 och A1 med fyllning, för valet
    att byta papper i stället. Planen fyller hela bladet först när båda andelarna i fyllning ligger nära 1."""
    skala_nu = float(pl.get("ritningsskala", CFG["ritningsskala"]))
    try:
        pap = papper_for(pl, bak)[0]
    except ValueError:
        pap = None
    tabell = []
    for pn in PAPPER_ORDNING:
        sk, sk_m = maxa_skala(pl, bak, pn), maxa_skala(pl, bak, pn, mellan=True)
        tabell.append({"papper": pn, "skala": sk, "fyllning": blad_fyllning(bak, sk, pn) if sk else None,
                       "skala_mellan": sk_m if sk_m != sk else None,
                       "fyllning_mellan": blad_fyllning(bak, sk_m, pn) if sk_m and sk_m != sk else None})
    sk = maxa_skala(pl, bak, pap, mellan) if pap else None
    return {"papper": pap, "skala": sk, "fyllning": blad_fyllning(bak, sk, pap) if sk else None,
            "nu": {"skala": skala_nu, "fyllning": blad_fyllning(bak, skala_nu, pap) if pap else None}, "tabell": tabell}


def maxa_text(pl, bak):
    """Rutinens svar som läsbar text (kommandoraden och API:et)."""
    r = maxa_blad(pl, bak)
    pr = lambda f: f"{f[0] * 100:.0f} % av bredden, {f[1] * 100:.0f} % av höjden" if f else "ryms inte"
    rader = [f"Nu: {r['papper']} 1:{r['nu']['skala']:g}, planen fyller {pr(r['nu']['fyllning'])}.",
             f"Största skala på {r['papper']}: 1:{r['skala']:g}, planen fyller {pr(r['fyllning'])}." if r["skala"] else
             f"Ingen skala i serien ryms på {r['papper']}.", "Största skala per papper:"]
    for t in r["tabell"]:
        rader.append(f"  {t['papper']}: " + (f"1:{t['skala']:g}, {pr(t['fyllning'])}" if t["skala"] else "ryms inte")
                     + (f"; med mellanskala 1:{t['skala_mellan']:g}, {pr(t['fyllning_mellan'])}" if t["skala_mellan"] else ""))
    return "\n".join(rader)


def signum(namn):
    """Ett värde på ett ord eller högst fyra tecken är redan en signum och lämnas som det är."""
    ord_ = str(namn or "").split()
    if len(ord_) < 2 or len(str(namn)) <= 4:
        return str(namn or "")
    return ord_[0][:2].capitalize() + ord_[-1][:1].upper()


def _ruta_namnruta(sida, pl, x, y, b, blad, pap_namn, s):
    import namnruta
    namnruta.rita(sys.modules[__name__], sida, pl, x, y, b, blad, pap_namn, s, ruta_nh())


def _ruta_ramlinjer(sida, pl, PW, PH, filnamn):
    """Ramen med centreringsmärken och plot-raden längs högerkanten, gemensamt för ritningarna och förklaringsritningen.
    Returnerar (L_, T_, R_, B_), ramens kanter."""
    import pymupdf as fitz
    L_, T_, R_, B_ = RUTA_FL, RUTA_F, PW - RUTA_F, PH - RUTA_F
    m = pl.get("meta") or {}
    sida.draw_rect(fitz.Rect(L_, T_, R_, B_), color=(0, 0, 0), width=0.72)
    for (x1, y1, x2, y2) in ((PW / 2, 8, PW / 2, T_ + 8), (PW / 2, B_ - 8, PW / 2, PH - 8),
                             (8, PH / 2, L_ + 8, PH / 2), (R_ - 8, PH / 2, PW - 8, PH / 2)):
        sida.draw_line(fitz.Point(x1, y1), fitz.Point(x2, y2), color=(0, 0, 0), width=0.5)
    # sidoinfo längs högerkanten (läses nedifrån och upp): utskriftsdatum, filnamn, ritad av
    tid = "" if m.get("datum_fast") else " " + datetime.datetime.now().strftime("%H:%M")      # utskriftens dag och tid, inte stämpeldatumet
    plo = f"PLO: {m.get('datum_fast') or datetime.date.today().isoformat()}{tid}   {filnamn}   {(m.get('ritad_av') or '').upper()}"
    sida.insert_text(fitz.Point(R_ + 11, B_), plo, fontsize=6, fontname="helv", rotate=90)
    return L_, T_, R_, B_


def _ruta_ram(sida, pl, blad, PW, PH, pap_namn, s, ox, oy, plan_b, plan_h, filnamn):
    """"""
    import pymupdf as fitz
    L_, T_, R_, B_ = _ruta_ramlinjer(sida, pl, PW, PH, filnamn)
    sida.draw_rect(fitz.Rect(ox, oy, ox + plan_b, oy + plan_h), color=(0, 0, 0), width=0.2)
    k = slips_skala(pap_namn)
    if k < 1:           # slipsen ritas i full storlek på ett eget blad och läggs in förminskad
        slips = fitz.open()
        hojd = (B_ - T_) / k
        blad_ = slips.new_page(width=RUTA_NB + 2, height=hojd)
        _forklaringar_i_kolumn(blad_, pl, 1, RUTA_NB, 16)
        for i, t in enumerate(reversed(_radbryt(CFG.get("underlag_text") or "", RUTA_NB, 7.0))):
            blad_.insert_text(fitz.Point(1, hojd - ruta_nh() - 6 - 9 * i), t, fontsize=7, fontname="helv", color=RITNING_SVART)
        _ruta_namnruta(blad_, pl, 1, hojd - ruta_nh() - 0.5, RUTA_NB, blad, pap_namn, s)
        sida.show_pdf_page(fitz.Rect(R_ - (RUTA_NB + 1) * k, T_, R_ + k, B_), slips, 0)
        _ruta_under_planen(sida, ox, oy, plan_h, s)
        return
    rx = R_ - RUTA_NB
    rb = RUTA_NB
    ny = B_ - ruta_nh()
    y = T_ + 16
    if CFG.get("forklaringar") == "under" and _ruta_hojd_behov(_ruta_kolumnhojd(pl)) > PH:
        topp = oy + plan_h + 8                  # ryms inte ovanför namnrutan: i spalter under planen
        _forklaringar_i_kolumn(sida, {**pl, "_spalt": (B_ - 6, FORKLARING_SPALT)}, ox, rb, topp)
    else:
        y = _forklaringar_i_kolumn(sida, pl, rx, rb, y)
    not_rader = _radbryt(CFG.get("underlag_text") or "", RUTA_NB, 7.0)
    if y > ny - 12 - 9 * len(not_rader):
        raise ValueError(f"Högerkolumnen ryms inte på {pap_namn}: förklaringar och föreskrifter slutar vid "
                         f"{y / 72 * 25.4:.0f} mm, namnrutan börjar vid {ny / 72 * 25.4:.0f} mm. Välj större papper, eller lägg "
                         f"förklaringarna på en egen ritning (CFG['forklaringar'] = 'separat').")
    for i, t in enumerate(not_rader):
        sida.insert_text(fitz.Point(R_ - RUTA_NB, ny - 6 - 9 * (len(not_rader) - 1 - i)), t, fontsize=7, fontname="helv",
                         color=RITNING_SVART)
    _ruta_under_planen(sida, ox, oy, plan_h, s)
    _ruta_namnruta(sida, pl, R_ - RUTA_NB, ny, RUTA_NB, blad, pap_namn, s)


def _ruta_under_planen(sida, ox, oy, plan_h, s):
    """Norrpil och skalstock under planen."""
    pb = oy + plan_h
    if CFG.get("norr_grader") is not None:
        _norrpil(sida, ox + 50, pb + 48, float(CFG["norr_grader"]))
    if CFG.get("skalstock"):
        _skalstock(sida, ox + 130, pb + 40, s, 220.0)



def _forklaringssektioner(pl):
    """[(rubrik, bladets plan)] för förklaringsritningen: en sektion per blad som har något eget (kanalisation, kraft, belysning, tele),
    i bladens vanliga ordning. Rubriken bär bladets namn och ritningsnummer."""
    ut = []
    for b in BLAD:
        if blad_har_innehall(pl, b):
            nr = ritningsnr_for(pl, b)
            ut.append((f"FÖRKLARINGAR {BLAD[b]['namn']}" + (f"  {nr}" if nr else ""), blad_urval(pl, b)))
    return ut


def _sektionshojd(pl_blad, rubrik):
    """Höjden i pt som en sektion i förklaringsritningen tar. Provritas på en tillfällig sida."""
    import pymupdf as fitz
    d = fitz.open()
    sida = d.new_page(width=PAPPER["A1"][0], height=PAPPER["A1"][1])
    y = _teckenforklaring(sida, pl_blad, 0, 0, rubrik, True)
    d.close()
    return y


def _rita_forklaringar(doc, pl, papper, filnamn=""):
    """Är sektionerna fler än kolumnerna flödar de nedåt och byter kolumn när nästa inte ryms.
    Kolumnen över namnrutan slutar ovanför den. Ryms de inte alls ger funktionen ValueError. Returnerar sidan."""
    import pymupdf as fitz
    pap_namn, PW, PH = papper
    sida = doc.new_page(width=PW, height=PH)
    L_, T_, R_, B_ = _ruta_ramlinjer(sida, pl, PW, PH, filnamn)
    ny = B_ - ruta_nh()
    kolumner = []                                      # (x, nedre gräns)
    x = L_ + 24
    while x + RUTA_NB <= R_ - RUTA_NB - 20:
        kolumner.append((x, B_ - 12))
        x += RUTA_NB + 40
    kolumner.append((R_ - RUTA_NB, ny - 12))            # över namnrutan
    sektioner = _forklaringssektioner(pl)
    en_per_kolumn = 1 < len(sektioner) <= len(kolumner)
    if en_per_kolumn:                                  # jämnt över bredden: första vid marginalen, sista över namnrutan
        x0, x1 = kolumner[0][0], kolumner[-1][0]
        kolumner = [(x0 + (x1 - x0) * i / (len(sektioner) - 1), B_ - 12) for i in range(len(sektioner) - 1)] + [kolumner[-1]]
    ki, y = 0, T_ + 16
    for rubrik, pb in sektioner:
        h = _sektionshojd(pb, rubrik)
        if en_per_kolumn and y > T_ + 16:
            ki += 1                                    # nästa sektion överst i nästa kolumn
            y = T_ + 16
        while ki < len(kolumner) and y > T_ + 16 and y + h > kolumner[ki][1]:
            ki += 1
            y = T_ + 16
        if ki >= len(kolumner) or y + h > kolumner[ki][1]:
            raise ValueError(f"Förklaringarna ryms inte på {pap_namn}: sektionen «{rubrik}» behöver {h / 72 * 25.4:.0f} mm och ryms "
                             f"inte i någon kolumn. Välj större papper.")
        y = _teckenforklaring(sida, pb, kolumner[ki][0], y, rubrik, True)
    _ruta_namnruta(sida, pl, R_ - RUTA_NB, ny, RUTA_NB, FORKLARINGAR, pap_namn, None)
    return sida


DEL_BAND_MM = 12.0                     # skrafferingens bredd på papperet
DEL_SKRAF_MM = 2.5                     # avstånd mellan skrafferingens linjer på papperet
DEL_SKRAF_RGB = (0.55, 0.55, 0.55)
DEL_SKARV_RGB = (0.35, 0.35, 0.35)     # skarvlinjen: kärnans kant mot grannen
DEL_MINI_MM = 20.0                     # minimodellens största mått på papperet
DEL_MINI_X_PT = 310.0                  # minimodellens vänsterkant från planens vänsterkant (efter skalstocken)
DEL_MINI_SKRAF_PT = 1.6                # skrafferingens avstånd i minimodellen på papperet, längs x
DEL_SIDOR = ("vanster", "hoger", "ovan", "under")


def delplaner_cfg():
    """CFG['delplaner'] när projektet har delplaner på ({'papper': 'A3', 'skala': 100, 'band_mm': 12, 'nr': [...]}), annars None."""
    d = CFG.get("delplaner")
    return d if isinstance(d, dict) and d.get("papper") and d.get("skala") else None


def _delplan_bak(bak):
    """Underlaget med `visa` ersatt av delplanernas egen yta (CFG['delplaner']['visa']) när projektet anger en; annars oförändrat."""
    v = (delplaner_cfg() or {}).get("visa")
    return {**bak, "visa": [float(q) for q in v]} if bak and v and len(v) == 4 else bak


def _skar(a, b, f):
    """Sträckan a-b klippt mot fönstret f = (x0, y0, x1, y1) som (a2, b2), eller None när inget finns kvar (Liang-Barsky). Punktformiga
    rester (sträckan rör bara ett hörn) ger None."""
    x0, y0, x1, y1 = f
    dx, dy = b[0] - a[0], b[1] - a[1]
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dy, a[1] - y0), (dy, y1 - a[1])):
        if p == 0:
            if q < 0:
                return None
        else:
            t = q / p
            if p < 0:
                t0 = max(t0, t)
            else:
                t1 = min(t1, t)
            if t0 > t1:
                return None
    if t1 - t0 < 1e-12 and (dx or dy):
        return None
    return (a[0] + t0 * dx, a[1] + t0 * dy), (a[0] + t1 * dx, a[1] + t1 * dy)


def _klipp_linje(pts, f):
    """Polylinjen pts klippt mot f: en lista av polylinjer (tom när inget ligger inne)."""
    ut, nu = [], []
    for a, b in zip(pts, pts[1:]):
        c = _skar(a, b, f)
        if not c:
            if nu:
                ut.append(nu)
                nu = []
            continue
        if nu and list(nu[-1]) == list(c[0]):
            nu.append(list(c[1]))
        else:
            if nu:
                ut.append(nu)
            nu = [list(c[0]), list(c[1])]
    if nu:
        ut.append(nu)
    return ut


def _klipp_poly(pts, f):
    """Den slutna polygonen pts klippt mot f (Sutherland-Hodgman); tom lista när inget ligger inne."""
    x0, y0, x1, y1 = f

    def steg(p, inn, kant):
        ut = []
        for i, c in enumerate(p):
            d = p[i - 1]
            if inn(c):
                if not inn(d):
                    ut.append(kant(d, c))
                ut.append(c)
            elif inn(d):
                ut.append(kant(d, c))
        return ut

    xs = lambda X: (lambda a, b: [X, a[1] + (b[1] - a[1]) * (X - a[0]) / (b[0] - a[0])])
    ys = lambda Y: (lambda a, b: [a[0] + (b[0] - a[0]) * (Y - a[1]) / (b[1] - a[1]), Y])
    p = [list(q) for q in pts]
    for inn, kant in ((lambda c: c[0] >= x0, xs(x0)), (lambda c: c[0] <= x1, xs(x1)), (lambda c: c[1] >= y0, ys(y0)), (lambda c: c[1] <= y1, ys(y1))):
        if not p:
            break
        p = steg(p, inn, kant)
    return p


def _i_fonster(p, f, tol=1e-6):
    return f[0] - tol <= p[0] <= f[2] + tol and f[1] - tol <= p[1] <= f[3] + tol


def _del_namn(r, c, nr, nk):
    """"""
    if nr == 1 and nk == 1:
        return "Hela planen"
    rad = {1: [""], 2: ["Övre", "Nedre"], 3: ["Övre", "Mellersta", "Nedre"]}.get(nr)
    kol = {1: [""], 2: ["vänstra", "högra"], 3: ["vänstra", "mellersta", "högra"]}.get(nk)
    if not rad or not kol:
        return f"Rad {r + 1}, kolumn {c + 1}"
    t = f"{rad[r]} {kol[c]}".strip()
    return t[0].upper() + t[1:]


def delplaner_for(bak, skala, papper_namn, band_mm=DEL_BAND_MM, marg_mm=0.0):
    """Så få rutor som får fönstret att rymmas i planytan (_fri_yta_pt). ValueError när 20 rutor i ett led inte räcker."""
    x0v, y0v, x1v, y1v = bak["visa"]
    fb, fh = _fri_yta_pt(papper_namn)
    mm = 25.4 / 72 * float(skala)             # verklig mm per pt på papperet
    band = band_mm * float(skala)

    def antal(langd, ryms, marg=0.0):
        for n in range(1, 21):
            sidor = 0 if n == 1 else (1 if n == 2 else 2)
            if langd / n + sidor * band + (2 if n == 1 else 1) * marg <= ryms + 1e-6:
                return n
        raise ValueError(f"Planen ({langd:.0f} mm) ryms inte på 20 blad i 1:{skala:g} på {papper_namn}.")

    marg = float(marg_mm or 0.0) * float(skala)
    nk, nr = antal(x1v - x0v, fb * mm, marg), antal(y1v - y0v, fh * mm)
    ut = []
    for r in range(nr):
        for c in range(nk):
            kx0, kx1 = x0v + (x1v - x0v) * c / nk, x0v + (x1v - x0v) * (c + 1) / nk
            ky1, ky0 = y1v - (y1v - y0v) * r / nr, y1v - (y1v - y0v) * (r + 1) / nr
            band_pa = {"vanster": c > 0, "hoger": c < nk - 1, "ovan": r > 0, "under": r < nr - 1}
            idx = lambda rr, cc: rr * nk + cc + 1
            grannar = {"vanster": idx(r, c - 1), "hoger": idx(r, c + 1), "ovan": idx(r - 1, c), "under": idx(r + 1, c)}
            ut.append({"i": idx(r, c), "n": nr * nk, "rad": r, "kol": c, "namn": _del_namn(r, c, nr, nk),
                       "karna": (kx0, ky0, kx1, ky1),
                       "fonster": (kx0 - (band if band_pa["vanster"] else marg), ky0 - (band if band_pa["under"] else 0),
                                   kx1 + (band if band_pa["hoger"] else marg), ky1 + (band if band_pa["ovan"] else 0)),
                       "band": [k for k in DEL_SIDOR if band_pa[k]], "grannar": {k: grannar[k] for k in DEL_SIDOR if band_pa[k]}})
    return ut


def del_titel(d):
    """"""
    return "ÖVERSIKT DELPLANER" if d.get("oversikt") else f"DEL {d['i']}"


def objekt_i_fonster(objekt, f):
    """Objekten klippta till fönstret f: en linje (pts) klipps i data, och förlorar sin slutstreck- och hänvisningsmarkering när änden är klippt; ett
    punktobjekt tas med när det ligger inne. Originalen ändras inte."""
    ob = []
    for o in objekt:
        pts = o.get("pts")
        if isinstance(pts, list) and pts:
            for lin in _klipp_linje([list(q) for q in pts], f):
                o2 = {**o, "pts": lin}
                if list(lin[-1]) != list(pts[-1]):
                    o2.pop("slutstreck", None)
                    o2.pop("hanvisning", None)
                    o2.pop("hanvisning_pos", None)
                ob.append(o2)
        elif "x" in o and _i_fonster((o["x"], o["y"]), f):
            ob.append(o)
    return ob


def klipp_till_fonster(pl, bak, f):
    """(pl2, bak2): planen och underlaget klippta till fönstret f, för ett delplansblad. Linjer och ytor klipps i data, underlagets text och
    punktobjekt tas med när de ligger helt inne, och bladets bollar byts mot de som syns i fönstret (se bollar_i_fonster). Originalen ändras
    inte. En linje som klipps förlorar sin slutstreck- och hänvisningsmarkering när änden är klippt (linjen slutar inte där)."""
    fig = []
    for g in bak["figurer"]:
        if g["f"]:
            p = _klipp_poly(g["p"], f)
            if len(p) >= 3:
                fig.append({**g, "p": p})
        else:
            for lin in _klipp_linje(list(g["p"]) + ([g["p"][0]] if g["c"] else []), f):
                fig.append({**g, "p": lin, "c": False})
    s = float(pl.get("ritningsskala", CFG["ritningsskala"]))
    texter = []
    for t in bak.get("texter", []):
        L = tbredd(str(t["t"]), "helv", t["h"] * 0.97)            # textens längd i verklig mm
        v = math.radians(int(round(t.get("r", 0) / 90.0)) * 90)
        slut = (t["x"] + L * math.cos(v), t["y"] + L * math.sin(v))
        if _i_fonster((t["x"], t["y"]), f) and _i_fonster(slut, f):
            texter.append(t)
    bak2 = {**bak, "figurer": fig, "texter": texter, "visa": list(f)}
    ob = objekt_i_fonster(pl["objekt"], f)
    m = dict(pl.get("meta") or {})
    rum = []
    for r in m.get("rum", []):
        a, b, c, d = r["kontur"]
        k = [max(a, f[0]), max(b, f[1]), min(c, f[2]), min(d, f[3])]
        if k[0] < k[2] and k[1] < k[3]:
            gy = golvytor({"meta": {"rum": [r]}})
            if not gy:
                rum.append({**r, "kontur": k})
                continue
            g = gy[0]
            tx, ty, trot = golv_text_pos(g, 2.0 * s)
            L = tbredd(golv_etikett(g), "helv", 2.0 * s)
            v = math.radians(trot)
            ok = _i_fonster((tx, ty), f) and _i_fonster((tx + L * math.cos(v), ty + L * math.sin(v)), f)
            rum.append({**r, "kontur": k, "text_pos": [tx, ty], **({} if ok else {"text": "", "namn": ""})})
    m["rum"] = rum
    gf = []
    for g in m.get("genomforingar", []):
        a, b, c, d = g["kontur"]
        k = [max(a, f[0]), max(b, f[1]), min(c, f[2]), min(d, f[3])]
        if g.get("vinkel"):
            if not all(_i_fonster(q, f) for q in genomf_hornen(g)):
                continue
            k = g["kontur"]
        elif not (k[0] < k[2] and k[1] < k[3]):
            continue
        tp = g.get("text_pos")
        gf.append({**g, "kontur": k, **({} if (tp and _i_fonster(tp, f)) else {"text": ""})})
    m["genomforingar"] = gf
    return {**pl, "objekt": ob, "meta": m}, bak2


def bollar_i_fonster(hela, f):
    """De av bladets bollar (ur bollar() på hela bladets plan, så siffrorna är desamma på alla delplaner) som syns i fönstret f: ringen eller
    fästpunkten ligger inne. En boll vars ring ligger utanför men fästpunkten inne ritas med linjen klippt vid kanten."""
    return [b for b in hela if _i_fonster(b["ring"], f) or _i_fonster(b["fast"], f)
            or (b.get("ruta") and b["ruta"][0] < f[2] and f[0] < b["ruta"][2] and b["ruta"][1] < f[3] and f[1] < b["ruta"][3])]


def _pt_pa(a, b, t):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def _skraf_spegel(f, avstand):
    """Skrafflinjerna inom f i -45°, motsatt golvytornas 45° så att remsan inte läses som en golvyta."""
    x0, y0, x1, y1 = f
    return [((-a[0], a[1]), (-b[0], b[1])) for a, b in golv_skraf((-x1, y0, -x0, y1), avstand)]


def _del_skraffering(sh, P, dl, s):
    """Skrafferingen i fönstret utanför kärnan (remsan mot grannen) och skarvlinjen längs kärnans kant, under objekten."""
    f, k = dl["fonster"], dl["karna"]
    if not dl["band"]:
        return
    hf = (f[0] if "vanster" in dl["band"] else k[0], f[1] if "under" in dl["band"] else k[1],
          f[2] if "hoger" in dl["band"] else k[2], f[3] if "ovan" in dl["band"] else k[3])      # remsorna mot grannarna, inte den extra marginalen (marg_mm)
    for a, b in _skraf_spegel(hf, DEL_SKRAF_MM * s):
        tr = _rektangel_traff(a, b, *k)
        bitar = [(a, b)] if not tr else [(a, _pt_pa(a, b, tr[0])), (_pt_pa(a, b, tr[1]), b)]
        for p, q in bitar:
            if math.hypot(q[0] - p[0], q[1] - p[1]) > 1e-6:
                sh.draw_line(P(*p), P(*q))
                sh.finish(color=DEL_SKRAF_RGB, width=0.25)
    kant = {"vanster": ((k[0], f[1]), (k[0], f[3])), "hoger": ((k[2], f[1]), (k[2], f[3])),
            "ovan": ((hf[0], k[3]), (hf[2], k[3])), "under": ((hf[0], k[1]), (hf[2], k[1]))}
    for sida_ in dl["band"]:
        a, b = kant[sida_]
        sh.draw_line(P(*a), P(*b))
        sh.finish(color=DEL_SKARV_RGB, width=0.5)


def _del_minimodell(sida, dl, x, y):
    """Minimodellen under planen: hela planens underlag i liten skala med delarnas kärnor och delens nummer i varje. Den aktuella delen är
    oskrafferad, övriga delar skrafferade i samma -45° som remsorna på planen. (x, y) är övre vänstra hörnet."""
    import pymupdf as fitz
    x0v, y0v, x1v, y1v = dl["visa_hela"]
    m = (DEL_MINI_MM / 25.4 * 72) / max(x1v - x0v, y1v - y0v)
    Q = lambda X, Y: fitz.Point(x + (X - x0v) * m, y + (y1v - Y) * m)
    sh = sida.new_shape()
    figurer = dl["bak_hela"]["figurer"]
    if len(figurer) <= 5000:
        for i in range(0, len(figurer), BAKGRUND_OMGANG):
            for g in figurer[i:i + BAKGRUND_OMGANG]:
                pts = [Q(*p) for p in g["p"]]
                sh.draw_polyline(pts + [pts[0]] if (g["f"] or g["c"]) else pts)
            sh.finish(color=(0.6, 0.6, 0.6), width=0.1, closePath=False)
    for a, b in _skraf_spegel(dl["visa_hela"], DEL_MINI_SKRAF_PT / m):
        for d in dl["alla"]:
            tr = d["i"] != dl["i"] and _rektangel_traff(a, b, *d["karna"])
            if tr:
                sh.draw_line(Q(*_pt_pa(a, b, tr[0])), Q(*_pt_pa(a, b, tr[1])))
        sh.finish(color=DEL_SKRAF_RGB, width=0.25)
    for d in dl["alla"]:
        a, b, c, e = d["karna"]
        sh.draw_rect(fitz.Rect(Q(a, e), Q(c, b)))
        sh.finish(color=(0.15, 0.15, 0.15), width=0.4)
    sh.commit()
    for d in dl["alla"]:
        a, b, c, e = d["karna"]
        mid, pt = Q((a + c) / 2, (b + e) / 2), 7.0 if d["i"] == dl["i"] else 5.5
        w = tbredd(str(d["i"]), "hebo", pt)
        if d["i"] != dl["i"]:
            sida.draw_rect(fitz.Rect(mid.x - w / 2 - 1.2, mid.y - pt * 0.62, mid.x + w / 2 + 1.2, mid.y + pt * 0.45), color=None, fill=(1, 1, 1))
        sida.insert_text(fitz.Point(mid.x - w / 2, mid.y + pt * 0.35), str(d["i"]), fontsize=pt, fontname="hebo", color=(0, 0, 0))


def _del_oversikt(sida, dl, ox, oy):
    """Översiktsbladet: delarnas kärnor som streckade rutor över hela planen, med delens nummer och namn i rutans övre vänstra hörn."""
    import pymupdf as fitz
    x0v, y0v, x1v, y1v = dl["visa_hela"]
    kk = 72 / 25.4 / dl["skala"]
    Q = lambda X, Y: fitz.Point(ox + (X - x0v) * kk, oy + (y1v - Y) * kk)
    sh = sida.new_shape()
    for d in dl["alla"]:
        a, b, c, e = d["karna"]
        sh.draw_rect(fitz.Rect(Q(a, e), Q(c, b)))
        sh.finish(color=(0.15, 0.15, 0.15), width=0.9, dashes="[6 3] 0")
    sh.commit()
    for d in dl["alla"]:
        a, b, c, e = d["karna"]
        p = Q(a, e)
        for rad, pt, font, dy in ((f"DEL {d['i']}", 16.0, "hebo", 20.0), (d["namn"].upper(), 8.0, "helv", 31.0)):
            w = tbredd(rad, font, pt)
            sida.draw_rect(fitz.Rect(p.x + 4, p.y + dy - pt - 1, p.x + 4 + w + 6, p.y + dy + 3), color=None, fill=(1, 1, 1), fill_opacity=0.85)
            sida.insert_text(fitz.Point(p.x + 7, p.y + dy), rad, fontsize=pt, fontname=font, color=(0, 0, 0))


def _del_markeringar(sida, dl, ox, oy, plan_b, plan_h):
    """Översiktsbladet ritar delarnas rutor över hela planen; delbladen får minimodellen under planen. Inga hänvisningar vid remsorna."""
    if dl.get("oversikt"):
        return _del_oversikt(sida, dl, ox, oy)
    _del_minimodell(sida, dl, ox + DEL_MINI_X_PT, oy + plan_h + 14)


def delritningsnr(bas, i, n):
    """Utan nummer ger den tomt."""
    if not bas:
        return ""
    if bas[-1].isdigit() and 1 <= i <= n <= 9:
        return bas[:-1] + str(i)
    return f"{bas} DEL {i}"


def delplan_nr(cfg, bas, d):
    """Delplanens ritningsnummer: ett uttryckligt i CFG['delplaner']['nr'] (en lista, plats i-1) går före, annars delritningsnr."""
    nr_lista = list(cfg.get("nr") or [])
    if d["i"] > len(nr_lista) and cfg.get("nr_efter_helblad") and bas and "-" in bas and bas.rsplit("-", 1)[1].isdigit():
        pre, lop = bas.rsplit("-", 1)
        return f"{pre}-{int(lop) + d['i']:0{len(lop)}d}"
    return str(nr_lista[d["i"] - 1]) if d["i"] <= len(nr_lista) else delritningsnr(bas, d["i"], d["n"])


def delplan_har_innehall(pb, d):
    """Delplanens egen del (kärnan, inte remsan in på grannen) har något av bladets innehåll.  Samma regel som för ett
    helt blad (blad_har_innehall): en delplan som bara visar underlaget skrivs inte och står inte i förteckningen."""
    return _har_eget_innehall(objekt_i_fonster(pb["objekt"], d["karna"]))


def _delplan_bakgrund():
    """Underlaget som delplanerna delas ur (bara `visa` behövs), eller None när projektet inte har något byggt underlag än."""
    return las_bakgrund() if BAKGRUND_FIL.exists() else None


def delplaner_i_leverans(pl, bak, blad):
    """[(del, ritningsnr)] för bladets delplaner som har eget innehåll, i delarnas ordning; [] utan delplaner (CFG['delplaner']). Delens nummer
    är det den har bland alla delar (del 3 av 4 är …0113 även när del 1, 2 och 4 inte skrivs). Både exporten och handlingsregistret
    går på den här listan, så att en del som inte skrivs inte heller står i förteckningen."""
    cfg = delplaner_cfg()
    if not cfg or CFG.get("ram") != "ruta":
        return []
    bak = _delplan_bak(bak)
    skala = float(cfg["skala"])
    pb = blad_urval(pl, blad)
    bas = ritningsnr_for(pb, blad)
    delar = delplaner_for(bak, skala, cfg["papper"], float(cfg.get("band_mm", DEL_BAND_MM)), float(cfg.get("marginal_mm", 0.0)))
    return [(d, delplan_nr(cfg, bas, d)) for d in delar if delplan_har_innehall(pb, d)]


@med_berakningsminne
def exportera_delplaner(pl, bak, mal, blad="kanalisation", filnamn=None):
    """Skriver bladets delplaner som en PDF med en sida per del (CFG['delplaner'] anger papper och skala). mal anges alltid (en Path). Bollarnas
    siffror räknas på hela bladet; förklaringarna ska ligga på en egen ritning (CFG['forklaringar'] = 'separat') om de inte ryms.  Utan den visar varje sida mal:s namn."""
    import pymupdf as fitz
    cfg = delplaner_cfg()
    if not cfg:
        raise ValueError("Projektet har inga delplaner: CFG['delplaner'] saknas.")
    if CFG.get("ram") != "ruta":
        raise ValueError("Delplaner finns bara för ram = 'ruta'.")
    if cfg.get("forklaringar_separat") and CFG.get("forklaringar") != "separat":
        fore = CFG.get("forklaringar", "")
        CFG["forklaringar"] = "separat"      # högerkolumnen med förklaringar ryms inte på A3; de hela bladen behåller den
        try:
            return exportera_delplaner(pl, bak, mal, blad, filnamn)
        finally:
            if fore:
                CFG["forklaringar"] = fore
            else:
                CFG.pop("forklaringar", None)
    bak = _delplan_bak(bak)
    skala, pap = float(cfg["skala"]), cfg["papper"]
    marg_mm = float(cfg.get("marginal_mm", 0.0))      # extra papper i sidled utanför planen på de yttersta delplanerna (delplaner_for)
    pb = {**blad_urval(pl, blad), "ritningsskala": skala}
    if cfg.get("text_pa_ritning"):      # bollarna som text vid objektet, inom planens yta (boll_text_fri)
        pb["_boll_som_text"], pb["_boll_visa"] = True, (bak["visa"][0] - marg_mm * skala, bak["visa"][1], bak["visa"][2] + marg_mm * skala, bak["visa"][3])
        pb["_boll_underlag"] = boll_underlag(pb, bak)
        pb["_namn_vid_symbol"] = list(cfg.get("namn_vid_symbol") or [])
    delar = delplaner_for(bak, skala, pap, float(cfg.get("band_mm", DEL_BAND_MM)), marg_mm)
    hela = bollar(pb, skala)
    littera_hela = littera_alla(pb)         # armaturernas littera (montagebokstaven S/T) räknas på hela bladet, inte per del
    bas = ritningsnr_for(pb, blad)
    i_lev = {d["i"]: nr for d, nr in delplaner_i_leverans(pl, bak, blad)}      # bara delplaner med eget innehåll skrivs (delplan_har_innehall)
    if not i_lev:
        raise ValueError(f"Bladet {blad} har inget eget innehåll i någon delplan.")
    doc = fitz.open()
    if cfg.get("oversikt", False) and len(delar) > 1:
        os_ = maxa_skala({**pb, "ritningsskala": skala}, bak, pap)
        if os_:
            plo = {**pb, "ritningsskala": float(os_)}
            plo["_del"] = {"oversikt": True, "i": 0, "n": len(delar), "namn": "Översikt", "nr": f"{bas} ÖVERSIKT" if bas else "", "alla": delar,
                           "bak_hela": bak, "visa_hela": list(bak["visa"]), "skala": float(os_), "band": [], "grannar": {},
                           "karna": tuple(bak["visa"]), "fonster": tuple(bak["visa"])}
            _rita_sida(doc, plo, bak, blad, filnamn(plo["_del"]["nr"]) if filnamn else Path(mal).name, (pap, *PAPPER[pap]))
    for d in delar:
        if d["i"] not in i_lev:
            continue
        pl2, bak2 = klipp_till_fonster(pb, bak, d["fonster"])
        if cfg.get("utan_detaljer"):
            pl2["meta"] = {**pl2["meta"], "detaljer": []}
        pl2["_bollar_del"] = bollar_i_fonster(hela, d["fonster"])
        pl2["_littera"] = littera_hela
        pl2["_bokstaver"] = brytarbokstaver(pl)
        nr = i_lev[d["i"]]
        pl2["_del"] = {**d, "nr": nr, "alla": delar, "bak_hela": bak, "visa_hela": list(bak["visa"])}
        _rita_sida(doc, pl2, bak2, blad, filnamn(nr) if filnamn else Path(mal).name, (pap, *PAPPER[pap]))
    Path(mal).parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(mal))
    return Path(mal)


def blad_etiketter(pl, bak):
    """Texterna vid symbolerna på ett blad, med allt förarbete till placera_etiketter. pl är bladets urval (med _hela). Ensam plats för förarbetet:
    PDF-exporten (_rita_sida) och Elplans skärmbild (etikettlagen) går båda genom den, så att de inte kan placera olika."""
    s = float(pl.get("ritningsskala", CFG["ritningsskala"]))
    syms = {x["id"]: x for x in symboler()}
    littera = littera_alla(pl)             # armaturernas littera, räknad en gång per blad (montage på ränna)
    fa_stv = stallverk_fotavtryck(pl)      # ställverkets verkliga fotavtryck (None när mått saknas: då ritas den lilla symbolen)
    samm_delade, samm_delar = linje_sammantagning(pl, s)
    hanv = hanvisningar(pl.get("objekt", []), s)      # slutstreck och hänvisning, en gemensam text där flera ledningar med samma text slutar nära varandra
    egen = egen_dragning_ritning(pl.get("_hela") or pl, s, _grupper_pa_bladet(pl), pl)
    kors = kabel_korsningar(pl, s, samm_delade, samm_delar)[0]      # glapp där ledningar korsar varandra på telebladet; siffrorna går runt dem
    kmarken = kabelmarken(pl, s, bak, syms, fa_stv, hanv, samm_delade, samm_delar, fasta=kors) + kors
    etik, rest = placera_etiketter(pl, s, bak, syms, fa_stv, hanv, list(samm_delar) + egen["delar"],
                                   lambda o_, sym_: symboltext(o_, littera.get(littera_nyckel(o_))) if sym_.get("grupptext") else "",
                                   bool((pl.get("meta") or {}).get("id_pa_ritning")), namn_vid=set(pl.get("_namn_vid_symbol") or []), littera=littera,
                                   bokstaver=brytarbokstaver(pl), marken=egen["marken"],
                                   kmarken=kmarken)
    return {"s": s, "syms": syms, "littera": littera, "fa_stv": fa_stv, "samm_delade": samm_delade, "samm_delar": samm_delar, "hanv": hanv,
            "egen": egen, "etik": etik, "rest": rest, "kmarken": kmarken}


def skarmens_blad(pl, blad=None):
    """[(blad, urval)] i den ordning skärmbilden tar sina platser: bladen som exportera_pdf skriver, kraftbladet först. Med blad bara det,
    när det finns."""
    sidor = []
    if CFG.get("ram") == "ruta":
        sidor = [(b, blad_urval(pl, b)) for b in BLAD if blad_har_innehall(pl, b)]
        sidor = [q for q in sidor if q[0] == blad] or sidor
    return sorted(sidor, key=lambda q: 0 if q[0] == "kraft" else 1) or [(None, pl)]


def skarmens_vy(pl, blad=None):
    """Bladvalet på skärmen. blad: de blad som går att välja, [id, namn], bara i projekt med ett blad per system. visar: det valda, eller "".
    För det valda bladet, ur blad_urval som i PDF:en: utanfor (index för objekten som inte står på bladet), typer (symbol- och linjetyperna som
    hör dit), grupper (grupperna vars ledningar ritas där) och genomf (om genomföringsytorna ritas där)."""
    val = {b for b, _ in skarmens_blad(pl) if b}
    ut = {"blad": [[b, BLAD[b]["namn"].capitalize()] for b in BLAD if b in val], "visar": blad if blad in val else ""}
    if not ut["visar"]:
        return ut
    d, pb = blad_def(blad), blad_urval(pl, blad)
    pa = {id(o) for o in pb["objekt"]}
    ut["utanfor"] = [i for i, o in enumerate(pl.get("objekt", [])) if id(o) not in pa]
    ut["typer"] = sorted({x["id"] for x in symboler() if x.get("kategori") in d["kategorier"]} - set(d.get("utom", ())) | set(d["typer"]) | {"text"})
    ut["grupper"] = sorted(g for g in _grupper_pa_bladet(pb) if g)
    ut["genomf"] = blad in GENOMF_BLAD
    return ut


def bladens_texter(pl, bak):
    """(etiketter, hänvisningar, littera) för DXF:en, räknade per blad som i PDF:en och sammanslagna med kraftbladet först. DXF:en har alla
    blad i samma ritning, och varje text ska stå där den står på sitt blad. Nycklarna är id() för objekten i pl, littera per symboltyp."""
    etik, hanv, littera, km = {}, {}, {}, {}
    for _, pb in skarmens_blad(pl):
        bt = blad_etiketter({**pb, "_hela": pl}, bak)
        for m in bt["kmarken"]:      # kabelmärkena per ledning (None = tjockisen)
            km.setdefault(m["obj"], []).append(m)
        for ut_, ny_ in ((etik, bt["etik"]), (hanv, bt["hanv"])):
            for k, v in ny_.items():
                ut_.setdefault(k, v)
        littera.update(bt["littera"])
    return etik, hanv, littera, km


def skarm_fasta_texter(pl, o, sym, s, fa_stv):
    """Kabelstegens text och beteckningen i centralens ruta som rader för skärmbilden, [sort, x, y, text, teckenhöjd mm på papperet, vinkel].
    De har en fast plats och går inte genom placera_etiketter; villkoren är PDF-exportens. Sidan räknade dem tidigare själv."""
    if o.get("typ") == "kabelstege":
        e = stege_etikett_i_plan(pl, o, s)
        return [["stege", e[0], e[1], e[2], 2.0, 0]] if e else []
    if not sym or not CFG.get("ritningsblock") or o.get("typ") not in ENLINJE_TYPER or fotavtryck_prim(o, s, objekt_fotavtryck(o, sym, fa_stv)):
        return []
    t = central_text_prim(sym, o, s, central_beteckning(o))
    return [["central", t[1], t[2], t[4], t[3] / s, t[5] if len(t) > 5 else 0]] if t else []


def etikettlagen(pl, bak=None, blad=None, marken=None):
    """Texterna vid symbolerna för Elplans skärmbild, med ritningens platser: [{i, x, y, rader: [[sort, x, y, text, teckenhöjd mm på papperet,
    vinkel (bara stege och central)]], linje: [x, y, text, vinkel]}]. i är objektets plats i pl["objekt"] och x, y dess fästpunkt när platserna
    räknades (symbolens punkt eller linjens första), så att texterna kan följa med medan objektet dras. sort är over, litt, id, bokstav, stege
    eller central. Platserna räknas per blad, som i
    PDF:en; ett objekt som står på flera blad (centralen) får kraftbladets. Centralen vars id står inne i rutan får en post utan rader, så att
    sidan inte skriver id:t en gång till under den. Objekt utan post ritar sidan med sin reservplats."""
    bak = las_bakgrund() if bak is None else bak
    index = {id(o): i for i, o in enumerate(pl.get("objekt", []))}
    id_pa = bool((pl.get("meta") or {}).get("id_pa_ritning"))
    ut = {}
    for _, pb in skarmens_blad(pl, blad):
        bt = blad_etiketter({**pb, "_hela": pl}, bak)
        if marken is not None:      # kabelmärkena till skärmbilden: samma platser som i PDF:en
            for m in bt["kmarken"]:
                x_, y_, v_ = kabelmarke_text(m, bt["s"])
                marken.append({**{k: m[k] for k in ("nr", "x", "y", "halv", "lodrat")}, **({"kors": True, **({"i": index[m["obj"]]} if m.get("obj") in index else {})} if m.get("kors") else {}), "tx": x_, "ty": y_, "v": v_,
                                "h": KABELMARKE_PAPPER_MM})
        for o in pb.get("objekt", []):
            e, i = bt["etik"].get(id(o)), index.get(id(o))
            linje = (e or {}).get("linje") or (linje_id_etikett(o, bt["s"]) if id_pa and o.get("typ") in LINJE_ID_TYPER and not o.get("bef") else None)
            rader = [[n, *e[n]] for n in ("over", "litt", "id", "bokstav") if e and n in e]
            rader += skarm_fasta_texter(pl, o, bt["syms"].get(o.get("typ")), bt["s"], bt["fa_stv"])
            i_rutan = bool(CFG.get("ritningsblock")) and id_i_symbolen(bt["syms"].get(o.get("typ")) or {}, o, bt["s"])
            if i is None or i in ut or o.get("bef") or o.get("dold") or not (rader or linje or i_rutan):
                continue
            p = (o.get("pts") or [[o.get("x", 0), o.get("y", 0)]])[0]
            ut[i] = {"i": i, "x": p[0], "y": p[1], "rader": rader, **({"linje": list(linje)} if linje else {})}
    return list(ut.values())


def skarmbollar(pl, blad=None, lista=None):
    """Bollarna för Elplans skärmbild, räknade per blad som i PDF:en, så att siffran på skärmen är siffran på ritningen: [{nr, ring, fast, streck,
    lager}]. En boll som står likadan på två blad (centralens) kommer med en gång, ur kraftbladet."""
    ut, sedda = [], set()
    for blad_id, pb in skarmens_blad(pl, blad):
        poster = bollar({**pb, "_hela": pl}, float(pl.get("ritningsskala", CFG["ritningsskala"])))
        if lista is not None and poster:
            lista.append({"blad": blad_id, "namn": BLAD[blad_id]["namn"].capitalize() if blad_id else "",
                          "nr": ritningsnr_for(pl, blad_id), "rader": [[nr, text] for nr, text, _ in sorted(_en_rad_per_siffra(poster))]})
        for b in poster:
            nyckel = (round(b["ring"][0]), round(b["ring"][1]), round(b["fast"][0]), round(b["fast"][1]))
            if nyckel not in sedda:
                sedda.add(nyckel)
                ut.append({k: b[k] for k in ("nr", "ring", "fast", "streck", "lager", "luft", "glapp") if k in b})
    return ut


def skarmhanvisningar(pl, blad=None):
    """Slutstreck och hänvisning för Elplans skärmbild, räknade per blad som i PDF:en: [{i, streck, rader, linje}]. Har flera ledningar en gemensam
    text har varje post också medl (gruppens objekt) och gemensam (raderna), så att sidan skriver texten en gång, vid den första tända ledningen."""
    index = {id(o): i for i, o in enumerate(pl.get("objekt", []))}
    s = float(pl.get("ritningsskala", CFG["ritningsskala"]))
    ut = {}
    for _, pb in skarmens_blad(pl, blad):
        for k, sh in hanvisningar(pb.get("objekt", []), s).items():
            i = index.get(k)
            if i is None or i in ut:
                continue
            ut[i] = {"i": i, "streck": sh["streck"], "rader": sh["rader"], "linje": sh["linje"]}
            if "medl" in sh:
                ut[i].update(medl=[index[q] for q in sh["medl"] if q in index], gemensam=sh["gemensam"])
    return list(ut.values())


VAGGVY_BRYTARE = {"brytare": "Strömbrytare", "trappbrytare": "Trappströmställare", "tryckknapp": "Återfjädrande strömbrytare",
                  "dimmer": "Dimmer", "vaxelbrytare": "Kronströmbrytare"}
VAGGVY_B, VAGGVY_H, VAGGVY_DOSA = 1650.0, 2150.0, 1950.0


def _vaggvy_hojd(hel, o):
    """Apparatens höjd i väggvyn: som på ritningen, annars 1 000 mm för en strömbrytare (svensk standard)."""
    h = hojd_av(hel, o)
    return 1000.0 if h is None and o.get("typ") in VAGGVY_BRYTARE else h


def vaggvy_varningar(pl):
    """Vyn får inte tyst tappa något: en apparat i listan som saknas, saknar höjd eller är av en typ vyn inte kan rita ger en rad."""
    per_id = {str(o.get("id")): o for o in pl.get("objekt", []) if o.get("id")}
    kan = set(VAGGVY_BRYTARE) | {"dosa", "uttag_dubbel", "uttag1", "uttag3", "tempgivare_imd"}
    ut = []
    for d in (pl.get("meta") or {}).get("detaljer") or []:
        if d.get("typ") != "vaggvy":
            continue
        for i in d.get("objekt") or []:
            o = per_id.get(i)
            if o is None:
                ut.append(f"Väggvyn «{d.get('rubrik', '')}»: {i} finns inte i placeringen.")
            elif o.get("typ") not in kan:
                ut.append(f"Väggvyn «{d.get('rubrik', '')}»: {i} är av en typ vyn inte ritar.")
            elif o.get("typ") != "dosa" and _vaggvy_hojd(pl, o) is None:
                ut.append(f"Väggvyn «{d.get('rubrik', '')}»: {i} saknar höjd och ritas inte.")
    return ut


def _rita_vaggvy(sida, pl, d, nr, P, s):
    """En väggvy ur meta.detaljer: {typ: "vaggvy", blad, rubrik, plats [x, y], skala, objekt [id, uppifrån och ned för brytarna], ruta}.
    Apparaterna, deras höjder och brytarbokstäverna hämtas ur hela placeringen, så att vyn är densamma på alla blad. Bara i PDF."""
    import pymupdf as fitz
    hel = pl.get("_hela") or pl
    per_id = {str(o.get("id")): o for o in hel.get("objekt", []) if o.get("id")}
    obj = [per_id[i] for i in d.get("objekt") or [] if i in per_id]
    skala = float(d.get("skala") or 20)
    u = 72 / 25.4 / skala                                      # pt per verklig mm i vyn
    nedre = P(*d["plats"])
    x0, y0 = nedre.x + 30 * u, nedre.y - 90 * u                # golvlinjens vänstra ände

    def Q(x, y):
        return fitz.Point(x0 + x * u, y0 - y * u)

    def linje(x1, y1, x2, y2, br=0.6):
        sida.draw_line(Q(x1, y1), Q(x2, y2), color=RITNING_SVART, width=br)

    def ruta(x, y, b, h, br=0.72):
        sida.draw_rect(fitz.Rect(Q(x - b / 2, y + h / 2), Q(x + b / 2, y - h / 2)), color=RITNING_SVART, width=br)

    def ring(x, y, r, br=0.6, fyll=False):
        sida.draw_circle(Q(x, y), r * u, color=RITNING_SVART, width=br, fill=RITNING_SVART if fyll else None)

    def text(x, y, txt, stor=7.0, fet=False):
        sida.insert_text(Q(x, y) + (0, stor * 0.36), txt, fontsize=stor, fontname="hebo" if fet else "helv", color=RITNING_SVART)

    def etikett(y, kant, txt, bokstav=""):
        linje(kant + 15, y, 400, y, 0.4)
        if bokstav:
            text(420, y, bokstav, 7.5, True)
        text(500 if bokstav else 420, y, txt)

    mitt = 230.0
    bokstav = brytarbokstaver(pl, s)["brytare"]
    grupper, dosor = {}, []
    for o in obj:
        if o.get("typ") == "dosa":
            dosor.append(o)
            continue
        h = _vaggvy_hojd(hel, o)
        if h is None:
            continue
        slag = "brytare" if o.get("typ") in VAGGVY_BRYTARE else str(o.get("typ"))
        grupper.setdefault((slag, float(h)), []).append(o)
    for (slag, h), rad in sorted(grupper.items(), key=lambda kv: kv[0][1]):
        htext = f"{int(round(h)):,}".replace(",", " ") + f" mm {HOJD_REF}"
        if slag == "brytare":                                  # en ram, ett fack per brytare uppifrån och ned
            n = len(rad)
            ruta(mitt, h, 80, 71 * n + 9)
            for i, o in enumerate(rad):
                yk = h + ((n - 1) / 2 - i) * 71
                ruta(mitt, yk, 55, 55, 0.5)
                if o.get("typ") == "tryckknapp":
                    ring(mitt, yk, 11)
                etikett(yk, mitt + 40, VAGGVY_BRYTARE[o["typ"]], bokstav.get(str(o.get("id")), ""))
        elif slag in ("uttag_dubbel", "uttag1", "uttag3"):
            lagen = [-37.5, 37.5] if slag == "uttag_dubbel" else [0.0]
            staende = any(o.get("typ") in VAGGVY_BRYTARE for o in obj)
            langd = 151 if len(lagen) == 2 else 80
            bredd, rh = (80, langd) if staende else (langd, 80)
            ruta(mitt, h, bredd, rh)
            for lage in lagen:
                ux, uy = (mitt, h + lage) if staende else (mitt + lage, h)
                ring(ux, uy, 30)
                for stift in (-9.5, 9.5):
                    ring(ux + stift, uy, 3, 0.3, True)
            etikett(h, mitt + bredd / 2, ("Vägguttag 2-vägs, " if len(lagen) == 2 else "Vägguttag, ") + htext)
        elif slag == "tempgivare_imd":
            ruta(mitt, h, 80, 80)
            for dy in (-18, 0, 18):
                linje(mitt - 24, h + dy, mitt + 24, h + dy, 0.4)
            etikett(h, mitt + 40, "Temperaturgivare IMD, " + htext)
    for o in dosor:
        ring(mitt, VAGGVY_DOSA, 38, 0.72)
        etikett(VAGGVY_DOSA, mitt + 38, "Kopplingsdosa")

    mal = fitz.Rect(nedre.x, nedre.y - (VAGGVY_H + 180) * u, nedre.x + VAGGVY_B * u, nedre.y)
    sida.draw_rect(mal, color=RITNING_SVART, width=0.72)
    sida.insert_text(fitz.Point(mal.x0, mal.y0 - 5), f"DETALJ {nr}   1:{skala:g}   {d.get('rubrik', '')}", fontsize=8.5, fontname="hebo", color=RITNING_SVART)


def _rita_detaljer(doc, sida, pl, blad, P, s):
    """Förstorade utsnitt ur bladet (meta.detaljer: [{blad, rubrik, ruta [x0, y0, x1, y1], plats [x, y], forstoring}], mm i planen, plats
    = detaljens nedre vänstra hörn).  Bara i PDF."""
    import pymupdf as fitz
    detaljer = [d for d in (pl.get("meta") or {}).get("detaljer") or [] if d.get("blad") == blad]
    if not detaljer:
        return
    kalla = fitz.open()
    kalla.insert_pdf(doc, from_page=sida.number, to_page=sida.number)
    for nr, d in enumerate(detaljer, 1):
        if d.get("typ") == "vaggvy":
            _rita_vaggvy(sida, pl, d, nr, P, s)
            if d.get("ruta"):
                x0, y0, x1, y1 = d["ruta"]
                r = fitz.Rect(P(x0, y1), P(x1, y0))
                sida.draw_rect(r, color=RITNING_SVART, width=0.5, dashes="[3 2] 0")
                sida.insert_text(fitz.Point(r.x0, r.y1 + 7), f"DETALJ {nr}", fontsize=6.0, fontname="hebo", color=RITNING_SVART)
            continue
        (x0, y0, x1, y1), f = d["ruta"], float(d.get("forstoring") or 2.5)
        klipp = fitz.Rect(P(x0, y1), P(x1, y0))
        nedre = P(*d["plats"])
        mal = fitz.Rect(nedre.x, nedre.y - klipp.height * f, nedre.x + klipp.width * f, nedre.y)
        sida.show_pdf_page(mal, kalla, 0, clip=klipp)
        sida.draw_rect(mal, color=RITNING_SVART, width=0.72)
        sida.insert_text(fitz.Point(mal.x0, mal.y0 - 5), f"DETALJ {nr}   1:{s / f:g}   {d.get('rubrik', '')}", fontsize=8.5, fontname="hebo", color=RITNING_SVART)
        sida.draw_rect(klipp, color=RITNING_SVART, width=0.5, dashes="[3 2] 0")
        sida.insert_text(fitz.Point(klipp.x0, klipp.y1 + 7), f"DETALJ {nr}", fontsize=6.0, fontname="hebo", color=RITNING_SVART)


def _rita_sida(doc, pl, bak, blad=None, filnamn="", papper=None):
    """Ritar en ritning som en sida i doc. pl är redan urvalet för bladet. Returnerar (pap_namn, PW, PH, marg, s)."""
    import pymupdf as fitz
    har_ruta = CFG.get("ram") == "ruta"
    s = float(pl.get("ritningsskala", CFG["ritningsskala"]))
    kk = 72 / 25.4 / s                     # pt per verklig mm
    id_pa = bool((pl.get("meta") or {}).get("id_pa_ritning"))
    x0v, y0v, x1v, y1v = bak["visa"]
    marg = MARG
    ox, oy = (RUTA_FL + RUTA_PLAN_LUCKA, RUTA_F + RUTA_PLAN_LUCKA) if har_ruta else (marg, marg)
    pap_namn, PW, PH = papper or papper_for(pl, bak)
    k_slips = slips_skala(pap_namn) if har_ruta else 1.0
    if k_slips < 1:
        ox = max(ox, (RUTA_FL + PW - RUTA_F - RUTA_NB * k_slips - (x1v - x0v) * kk) / 2)
        oy = max(oy, (PH - (y1v - y0v) * kk) / 2)
    sida = doc.new_page(width=PW, height=PH)
    _ins = sida.insert_text

    def _insert_text(punkt, txt, **kw):
        # PDF:ens inbyggda typsnitt saknar tankstreck och visar det som mittpunkt (·)
        return _ins(punkt, str(txt).replace("–", "-").replace("—", "-"), **kw)

    sida.insert_text = _insert_text
    sida.wrap_contents()
    sida.wrap_contents = lambda: None
    sh = sida.new_shape()

    def P(x, y):
        return fitz.Point(ox + (x - x0v) * kk, oy + (y1v - y) * kk)

    # ram runt planen
    plan_b, plan_h = (x1v - x0v) * kk, (y1v - y0v) * kk
    if not har_ruta:
        sida.draw_rect(fitz.Rect(marg - 8, marg - 8, marg + plan_b + 8, marg + plan_h + 8), color=(0, 0, 0), width=0.6)
    _rita_bakgrund(sh, bak["figurer"], P)
    bak_sh = sh
    for tx in bak.get("texter", []):     # underlagets text, grå och i underlagets storlek
        sida.insert_text(P(tx["x"], tx["y"]), tx["t"], fontsize=tx["h"] * kk * 0.97, fontname="helv",
                         color=UNDERLAG_RGB, rotate=int(round(tx.get("r", 0) / 90.0)) * 90 % 360)
    sh = sida.new_shape()
    for g in golvytor(pl):      # skuggad golvyta ur meta.rum: ram, skraff och text, under objekten
        gx0, gy0, gx1, gy1 = g["kontur"]
        sh.draw_rect(fitz.Rect(P(gx0, gy1), P(gx1, gy0)))
        sh.finish(color=RITNING_SVART, width=0.5, closePath=True)
        for a, b in golv_skraf(g["kontur"], GOLV_SKRAF_PAPPER_MM * s):
            sh.draw_line(P(*a), P(*b))
            sh.finish(color=SKRAF_RGB, width=0.25)
        tx, ty, trot = golv_text_pos(g, 2.0 * s)
        sida.insert_text(P(tx, ty), golv_etikett(g), fontsize=2.0 * s * kk * 1.1, fontname="helv", color=RITNING_SVART, rotate=int(trot))
    for g in genomforingar(pl):      # genomföringsyta ur meta.genomforingar: ram, korsskraff och text, under objekten
        gx0, gy0, gx1, gy1 = g["kontur"]
        if g.get("vinkel"):
            sh.draw_polyline([P(*q) for q in genomf_hornen(g)])
        else:
            sh.draw_rect(fitz.Rect(P(gx0, gy1), P(gx1, gy0)))
        sh.finish(color=RITNING_SVART, width=0.7, closePath=True)
        for a, b in genomf_skraf_g(g, GENOMF_SKRAF_PAPPER_MM * s):
            sh.draw_line(P(*a), P(*b))
            sh.finish(color=SKRAF_RGB, width=0.25)
        for tx, ty, rad in genomf_text(g, 2.0 * s):
            if rad.strip():
                sida.insert_text(P(tx, ty), rad, fontsize=2.0 * s * kk * 1.1, fontname="helv", color=RITNING_SVART,
                                 rotate=int(round(g.get("text_vinkel") or 0)) if int(round(g.get("text_vinkel") or 0)) in (0, 90, 180, 270) else 0)
    dpl = pl.get("_del")                   # delplansblad: skrafferingen mot grannen ritas under objekten (inte dl: slingorna nedan)
    dfz = dpl["fonster"] if dpl and not dpl.get("oversikt") else None      # delplansbladets fönster; översikten ritas utan klippning
    if dfz:
        _del_skraffering(sh, P, dpl, s)
    namn_rutor = []                        # symbolnamnen som redan står (verklig mm), så att nästa inte skrivs över dem (text_pa_ritning)
    bak_seg = [(a, b) for g in bak.get("figurer", []) for a, b in zip(list(g["p"]), list(g["p"])[1:] + ([g["p"][0]] if g.get("c") else []))]         if pl.get("_namn_vid_symbol") else []
    bt = blad_etiketter(pl, bak)      # samma förarbete och samma platser som Elplans skärmbild (etikettlagen)
    syms, littera_pdf, fa_stv, hanv, egen = bt["syms"], bt["littera"], bt["fa_stv"], bt["hanv"], bt["egen"]
    samm_delade, samm_delar, etik = bt["samm_delade"], bt["samm_delar"], bt["etik"]
    ETIKETT_RAPPORT[str(pl.get("_blad") or "")] = bt["rest"]
    km_av = {}      # kabelmärkena per ledning (None = tjockisen)
    for m in bt["kmarken"]:
        km_av.setdefault(m["obj"], []).append(m)

    def rita_sym(sym, x, y, rot, rgb, dash=None, prims=None):
        for pr in prims or symbol_prim(sym, x, y, rot, planskala(sym, s)):
            if pr[0] == "l":
                sh.draw_line(P(pr[1], pr[2]), P(pr[3], pr[4]))
                sh.finish(color=rgb, width=0.7, dashes=dash)
            elif pr[0] == "c":
                sh.draw_circle(P(pr[1], pr[2]), pr[3] * kk)
                sh.finish(color=rgb, width=0.7, fill=rgb if pr[4] else None, dashes=dash)
            elif pr[0] == "p":
                sh.draw_polyline([P(px, py) for px, py in pr[1]])
                sh.finish(color=rgb, width=0.7, fill=rgb if pr[2] else None, dashes=dash, closePath=True)
            elif pr[0] == "t":
                pt = P(pr[1], pr[2])
                vinkel = pr[5] if len(pr) > 5 else 0
                sida.insert_text(pt, pr[4], fontsize=pr[3] * kk * 1.1, fontname="helv", color=rgb,
                                 morph=(pt, fitz.Matrix(vinkel)) if vinkel else None)

    if not (pl.get("meta") or {}).get("ledningar_i_export"):      # annars ritar den schematiska utskriften längre ned allt
        for dl in egen["delar"]:
            sh.draw_polyline([P(x, y) for x, y in dl["pts"]])
            sh.finish(color=pdf_rgb("E-LEDNING"), width=tjockis_bredd_mm(dl["antal"]) * 72 / 25.4 if dl["antal"] > 1 else LEDNING_PT,
                      closePath=False, lineCap=0, lineJoin=1)
        horn = {}      # tjockisens hörn: en rund fyllning där två tjocka bitar möts; vid ett glapp möts inga och änden blir rak
        for dl in egen["delar"]:
            if dl["antal"] > 1:
                for q in (dl["pts"][0], dl["pts"][-1]):
                    horn.setdefault((round(q[0]), round(q[1])), []).append(tjockis_bredd_mm(dl["antal"]))
        for (x, y), bredder in horn.items():
            if len(bredder) > 1:
                sh.draw_circle(P(x, y), min(bredder) * 72 / 25.4 / 2.0)
                sh.finish(color=None, fill=pdf_rgb("E-LEDNING"))
    for o in pl["objekt"]:
        bef = bool(o.get("bef"))
        if (bef and (pl.get("meta") or {}).get("export_utan_befintligt")) or o.get("dold"):      # dold: räknas men ritas inte (se blad_urval)
            continue
        D = BEF_STRECK_PT if bef else None                 # befintligt: grått och streckat
        if o["typ"] == "kabelstege":
            rgb = BEF_RGB if bef else pdf_rgb("E-KANAL")
            if o.get("bredd"):
                kanter, linjer = stege_geom(o["pts"], o["bredd"], PINN_PAPPER_MM * s)
                for a, b in kanter:
                    sh.draw_polyline([P(*a), P(*b)])
                    sh.finish(color=rgb, width=0.9, dashes=D, closePath=False)
                for a, b in linjer:
                    sh.draw_line(P(*a), P(*b))
                    sh.finish(color=rgb, width=0.45, dashes=D)
                e = stege_etikett_i_plan(pl, o, s)      # standardstegen och stegen med boll har ingen text vid sig
                if e:
                    sida.insert_text(P(e[0], e[1]), e[2], fontsize=2.0 * s * kk * 1.1, fontname="helv", color=rgb)
            else:
                pts = [P(x, y) for x, y in o["pts"]]
                sh.draw_polyline(pts)
                sh.finish(color=rgb, width=1.6, dashes=D, closePath=False)
                if _grupptext(o):
                    sida.insert_text(fitz.Point(pts[0].x + 4, pts[0].y - 6), "KABELSTEGE " + _grupptext(o),
                                     fontsize=7, fontname="helv", color=rgb)
            continue
        if o["typ"] == "armranna":
            rgb = BEF_RGB if bef else pdf_rgb("E-ARMRANNA")
            sh.draw_polyline([P(x, y) for x, y in o["pts"]])
            sh.finish(color=rgb, width=max(1.4, armranna_bredd(o) * kk), dashes=D, closePath=False)      # verklig bredd, minst 1,4 pt, ingen text
            continue
        if o["typ"] == "markror":
            rgb = BEF_RGB if bef else pdf_rgb("E-MARK")
            streck = MARKROR_STRECK_PAPPER_MM[0] * s * kk
            lucka = MARKROR_STRECK_PAPPER_MM[1] * s * kk
            if id(o) not in samm_delade:          # ett rör som delar sträcka med ett annat ritas efter slingan, som sammantagningslinje
                sh.draw_polyline([P(x, y) for x, y in o["pts"]])
                sh.finish(color=rgb, width=1.2, dashes=f"[{streck:.2f} {lucka:.2f}] 0", closePath=False)
            for e in markror_etiketter(o, s):
                pt = P(e[0], e[1])
                sida.insert_text(pt, e[2], fontsize=2.0 * s * kk * 1.1, fontname="helv", color=rgb,
                                 morph=(pt, fitz.Matrix(e[3])) if e[3] else None)      # texten följer linjen
            sh_ = hanv.get(id(o))
            if sh_:
                if not o.get("utan_streck"):
                    sh.draw_line(P(*sh_["streck"][0]), P(*sh_["streck"][1]))
                    sh.finish(color=rgb, width=1.2)
                _pdf_ledtext(sida, sh, P, sh_, rgb, 2.0 * s * kk * 1.1)
            continue
        if o["typ"] in KABELLINJER:
            rgb = BEF_RGB if bef else pdf_rgb(kabellinje_lager(o))
            if D is None and linje_streckad(o):
                D = f"[{MARKROR_STRECK_PAPPER_MM[0] * s * kk:.2f} {MARKROR_STRECK_PAPPER_MM[1] * s * kk:.2f}] 0"
            if id(o) not in samm_delade:          # en kabel som delar sträcka med en annan ritas efter slingan, som sammantagningslinje
                for bit in klipp_lucka(o["pts"], km_av.get(id(o), [])):
                    sh.draw_polyline([P(x, y) for x, y in bit])
                    sh.finish(color=rgb, width=1.2, dashes=D, closePath=False)
            sh_ = hanv.get(id(o))
            if sh_:
                if not o.get("utan_streck"):
                    sh.draw_line(P(*sh_["streck"][0]), P(*sh_["streck"][1]))
                    sh.finish(color=rgb, width=1.2)
                _pdf_ledtext(sida, sh, P, sh_, rgb, 2.0 * s * kk * 1.1)
            continue
        if o["typ"] == "text":
            sida.insert_text(P(o["x"], o["y"]), o.get("text", ""), fontsize=9, fontname="helv",
                             color=BEF_RGB if bef else (0, 0, 0))
            continue
        sym = syms.get(o["typ"])
        if not sym:
            continue
        rgb = BEF_RGB if bef else pdf_rgb(sym["lager"])
        fa_o = objekt_fotavtryck(o, sym, fa_stv)
        fot = fotavtryck_prim(o, s, fa_o)
        if not fot and not bef and CFG.get("ritningsblock") and o["typ"] in ENLINJE_TYPER:
            bet = central_text_prim(sym, o, s, central_beteckning(o))
            fot = symbol_prim(sym, o["x"], o["y"], o.get("rot", 0), s) + ([bet] if bet else [])
        sym = prick_pa_tjockis(objektsymbol(sym, o, s), o, egen["delar"])
        rita_sym(sym, o["x"], o["y"], o.get("rot", 0), rgb, D, prims=fot)
        sym_txt = symboltext(o, littera_pdf.get(littera_nyckel(o))) if sym.get("grupptext") else ""
        if o["typ"] in (pl.get("_namn_vid_symbol") or []) and not bef:      # delplaner med text_pa_ritning: symbolens namn står vid den
            sym_txt = " ".join(x for x in (littera_pdf.get(o["typ"]) or "", symbolnamn_text(sym, o)) if x)
        e_ = etik.get(id(o)) if not bef else None      # blocket av över-text, littera och id på sin plats (placera_etiketter); utan: förra platsen
        for n_ in ("over", "litt", "id"):
            if e_ and n_ in e_:
                sida.insert_text(P(e_[n_][0], e_[n_][1]), e_[n_][2], fontsize=e_[n_][3] * s * kk * 1.1, fontname="helv", color=rgb)
        if e_ and "bokstav" in e_:
            v_ = e_["bokstav"]
            sida.insert_text(P(v_[0], v_[1]), v_[2], fontsize=v_[3] * s * kk * 1.1, fontname="hebo", color=rgb)
        if sym_txt and not bef and e_ is None:
            tl_ = sym.get("textlage") or (2.4, -2.8)      # stora symboler (panel 600×600) anger eget läge för littran, annars står den på symbolen
            tx_, ty_ = o["x"] + tl_[0] * planskala(sym, s), o["y"] + tl_[1] * planskala(sym, s)
            if o["typ"] in (pl.get("_namn_vid_symbol") or []):
                # symbolnamnet står inte över ett annat symbolnamn (nästa flyttas en rad ned) och får en vit botten där en linje i underlaget går genom det
                fs_ = 1.4 * s * kk * 1.1
                bred_ = tbredd(sym_txt, "helv", fs_) / kk
                rad_ = 1.4 * 1.1 * 1.3 * s
                for _ in range(6):
                    r_ = (tx_, ty_ - 0.25 * rad_, tx_ + bred_, ty_ + 0.85 * rad_)
                    if not any(q[0] < r_[2] and r_[0] < q[2] and q[1] < r_[3] and r_[1] < q[3] for q in namn_rutor):
                        break
                    ty_ -= rad_
                namn_rutor.append(r_)
                if any(_rektangel_traff(a_, b_, *r_) for a_, b_ in bak_seg):
                    sida.draw_rect(fitz.Rect(P(r_[0], r_[3]), P(r_[2], r_[1])), color=None, fill=(1, 1, 1))
            h_ = LITTERA_PAPPER_MM if littera_pdf.get(o["typ"]) and o["typ"] not in (pl.get("_namn_vid_symbol") or []) else SYMBOLTEXT_PAPPER_MM
            sida.insert_text(P(tx_, ty_), sym_txt, fontsize=h_ * s * kk * 1.1, fontname="helv", color=rgb)
        if id_pa and o.get("id") and not bef and e_ is None and not id_i_symbolen(sym, o, s):
            sida.insert_text(P(*(fotavtryck_etikettpunkt(o, s, fa_o) if fa_o else (o["x"] + 2.4 * s, o["y"] - 4.6 * s))), o["id"], fontsize=1.1 * s * kk * 1.1,
                             fontname="helv", color=rgb)
    if id_pa:      # id på linjeobjekten (kabelstege, kabellinje, markrör, armaturränna), som på symbolerna
        for o in pl["objekt"]:
            e = ((etik.get(id(o)) or {}).get("linje") or linje_id_etikett(o, s)) if o.get("typ") in LINJE_ID_TYPER and not o.get("bef") else None
            for x_, y_, t_, h_, v_ in (linje_text_delar(e, s) if e else []):
                pt = P(x_, y_)
                sida.insert_text(pt, t_, fontsize=h_ * s * kk * 1.1, fontname="helv", color=pdf_rgb(objekt_lager(o)),
                                 morph=(pt, fitz.Matrix(v_)) if v_ else None)
    streck_pt = f"[{MARKROR_STRECK_PAPPER_MM[0] * s * kk:.2f} {MARKROR_STRECK_PAPPER_MM[1] * s * kk:.2f}] 0"
    streck_mitt = [((h_["streck"][0][0] + h_["streck"][1][0]) / 2, (h_["streck"][0][1] + h_["streck"][1][1]) / 2) for h_ in hanv.values() if h_ and h_.get("streck")]
    for dl in samm_delar:      # sammantagningslinjen: en sträcka per del, tjockisens bredd där flera går; markrör och `streckad` kabel streckade
        rgb = pdf_rgb("E-MARK" if dl["typ"] == "markror" else KABELLINJER.get(dl["typ"], "E-KRAFT"))
        pts_p = [P(*q) for q in dl["pts"]]
        km_dl = km_av.get(id(dl["obj"]) if dl["antal"] == 1 and dl["obj"] is not None else None, []) if dl["typ"] != "markror" else []
        if dl["antal"] > 1:
            korr = tjockis_bredd_mm(dl["antal"]) / 25.4 * 72 / 2 - 1.2 / 2
            for k_, n_ in ((0, 1), (-1, -2)):
                e_ = dl["pts"][k_]
                if korr > 0 and any(math.hypot(e_[0] - m_[0], e_[1] - m_[1]) < 1.0 for m_ in streck_mitt):
                    p0_, p1_ = pts_p[k_], pts_p[n_]
                    L_ = math.hypot(p1_.x - p0_.x, p1_.y - p0_.y)
                    if L_ > 3 * korr:
                        pts_p[k_] = fitz.Point(p0_.x + (p1_.x - p0_.x) / L_ * korr, p0_.y + (p1_.y - p0_.y) / L_ * korr)
        streckad = dl["typ"] == "markror" or (dl["antal"] == 1 and linje_streckad(dl["obj"]))
        if km_dl and klipp_lucka(dl["pts"], km_dl) != [[tuple(q) for q in dl["pts"]]]:
            bitar_p = [[P(*q) for q in bit] for bit in klipp_lucka(dl["pts"], km_dl)]
        else:
            bitar_p = [pts_p]
        for bit in bitar_p:
            sh.draw_polyline(bit)      # ägarens sammanhängande sträckor är en linje, så att streckningen löper obruten
            sh.finish(color=rgb, width=1.2 if dl["antal"] == 1 else tjockis_bredd_mm(dl["antal"]) / 25.4 * 72,
                      dashes=streck_pt if streckad else None, lineCap=2 if dl["antal"] > 1 else 0, closePath=False)      # fyrkantiga ändar fyller tjockisens hörn
    if pl.get("meta", {}).get("ledningar_i_export"):
        etiketter = []
        for dl in ledningsdelar(pl):
            sh.draw_polyline([P(x, y) for x, y in dl["pts"]])
            if dl["antal"] > 1:
                sh.finish(color=pdf_rgb("E-LEDNING"), width=tjockis_bredd_mm(dl["antal"]) / 25.4 * 72, closePath=False)
                e = tjockis_etikett(dl, s)
                if e:
                    etiketter.append(e)
            else:
                sh.finish(color=pdf_rgb("E-LEDNING"), width=0.6, dashes="[4 3] 0", closePath=False)
    else:
        etiketter = []
    for m in egen["marken"]:      # snedstreck med ledarantal vid egen dragning
        h = LEDARSTRECK_PAPPER_MM / 2.0 * s
        sh.draw_line(P(m["x"] - h, m["y"] - h), P(m["x"] + h, m["y"] + h))
        sh.finish(color=pdf_rgb("E-LEDNING"), width=LEDNING_PT)
    for m in bt["kmarken"]:      # kabelmärket: siffran i ledningens glapp
        x_, y_, v_ = kabelmarke_text(m, s)
        pt_ = P(x_, y_)
        if m["nr"]:
            sida.insert_text(pt_, m["nr"], fontsize=KABELMARKE_PAPPER_MM * s * kk * 1.1, fontname="helv", color=pdf_rgb("E-TELE"),
                             morph=(pt_, fitz.Matrix(v_)) if v_ else None)
    boll_siffror, boll_rutor = [], []
    for b in bollar(pl, s):      # bollarna sist, ovanpå objekten: linje till objektet (ingen punkt), vit ring med siffra
        rgbb = pdf_rgb(b["lager"])
        for lin in [*boll_linjer(b, s), boll_snedstreck(b, s)]:
            if lin and dfz:
                lin = _skar(lin[0], lin[1], dfz)      # linjen klipps vid bladets kant
            if lin:
                sh.draw_line(P(*lin[0]), P(*lin[1]))
                sh.finish(color=rgbb, width=BOLL_LINJE_PT)
        if b.get("textlage"):      # bolltexten som vit ruta vid objektet; en ruta som inte ryms helt i fönstret står på grannbladet
            r_ = b.get("ruta")
            if r_ and (not dfz or (dfz[0] <= r_[0] and dfz[1] <= r_[1] and r_[2] <= dfz[2] and r_[3] <= dfz[3])):
                boll_rutor.append((b, rgbb))
            continue
        if dfz:                            # en ring som inte ryms helt i fönstret står på grannbladet
            r_ = BOLL_DIAMETER_PAPPER_MM / 2.0 * s
            if not _i_fonster(b["ring"], (dfz[0] + r_, dfz[1] + r_, dfz[2] - r_, dfz[3] - r_)):
                continue
        _boll_ring(sh, P(*b["ring"]), rgbb)
        boll_siffror.append((P(*b["ring"]), b["nr"], rgbb))
    sh.commit()
    for mitt, nr, rgbb in boll_siffror:
        _boll_siffra(sida, mitt, nr, rgbb)
    for b, rgbb in boll_rutor:      # bolltexten: vit ruta ovanpå linjerna under, sedan raderna (vänster-, höger- eller mittställda mot linjen)
        x0, y0, x1, y1 = b["ruta"]
        ov, ned = P(x0, y1), P(x1, y0)
        sida.draw_rect(fitz.Rect(ov, ned), color=None, fill=(1, 1, 1))
        marg = BOLLTEXT_MARG_PAPPER_MM * 72 / 25.4
        for k, rad in enumerate(b["rader"]):
            w_ = tbredd(rad, "helv", BOLLTEXT_PT)
            xt = {"v": ov.x + marg, "h": ned.x - marg - w_}.get(b["just"], (ov.x + ned.x) / 2.0 - w_ / 2.0)
            sida.insert_text(fitz.Point(xt, ov.y + marg + BOLLTEXT_PT * (0.9 + 1.2 * k)), rad, fontsize=BOLLTEXT_PT, fontname="helv", color=rgbb)
    for ex, ey, etxt in etiketter:
        sida.insert_text(P(ex, ey), etxt, fontsize=1.6 * s * kk * 1.1, fontname="helv", color=pdf_rgb("E-LEDNING"))
    for m in egen["marken"]:
        fs = LEDARTAL_PAPPER_MM * 72 / 25.4 * 1.3
        c = P(m["tx"], m["ty"])
        sida.insert_text(fitz.Point(c.x - tbredd(str(m["n"]), "hebo", fs) / 2.0, c.y + 0.36 * fs), str(m["n"]), fontsize=fs, fontname="hebo", color=pdf_rgb("E-LEDNING"))


    if har_ruta:
        _ruta_ram(sida, pl, blad, PW, PH, pap_namn, s, ox, oy, plan_b, plan_h, filnamn)
        if dpl:
            _del_markeringar(sida, dpl, ox, oy, plan_b, plan_h)
    else:
        _hogerkolumn_klassisk(sida, pl, PW, PH, marg, plan_b, pap_namn, s)
    bak_sh.commit(overlay=False)
    _rita_detaljer(doc, sida, pl, blad, P, s)
    return pap_namn, PW, PH, marg, s


@med_berakningsminne
def exportera_pdf(pl, bak, mal=None, blad=None):
    """Skriver PDF.   Övriga projekt får en sida som förut."""
    import pymupdf as fitz
    mal = mal or PDF_FIL
    doc = fitz.open()
    papper = papper_for(pl, bak)           # ett papper för alla blad
    if blad == FORKLARINGAR:               # bara förklaringsritningen (en egen PDF i leveransen)
        _rita_forklaringar(doc, pl, papper, mal.name)
        mal.parent.mkdir(parents=True, exist_ok=True)
        doc.save(str(mal))
        return mal
    if CFG.get("ram") == "ruta":
        val = [blad] if blad else [b for b in BLAD if blad_har_innehall(pl, b)]
        sidor = [(b, blad_urval(pl, b)) for b in val] or [(None, pl)]
    else:
        sidor = [(None, pl)]
    for b, pb in sidor:
        pap_namn, PW, PH, marg, s = _rita_sida(doc, {**pb, "_hela": pl}, bak, b, mal.name, papper)
    if forklaringar_separat() and not blad:
        _rita_forklaringar(doc, pl, papper, mal.name)         # sist i den samlade PDF:en, efter bladen
    if (pl.get("meta") or {}).get("material_i_pdf") and material(pl):
        _materialsidor(doc, pl, PW, PH, marg, pap_namn, s)
    mal.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(mal))
    return mal



def _nat(g):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", g)]


def gruppkort(g):
    """Gruppens namn i den egna centralens schema. Med flera lika lägenhetscentraler heter grupperna <lgh>-G1 i planen (namnet måste vara
    entydigt), och centralens eget blad skriver G1. Kabellistan och övriga listor har hela namnet."""
    return re.sub(r"^\d+-(?=\D)", "", str(g))


def _med_enhet(v):
    """Rent tal i säkringsfältet är ampere; skrivs då med enhet. Annat (t.ex. 'C16' eller '16 A') lämnas som det är."""
    v = str(v).strip()
    return f"{v} A" if re.fullmatch(r"\d+([.,]\d+)?", v) else v


def _grupp_fas(info):
    """Läser fas (provet) eller kfas, fältet som
    kabelberäkningen i gränssnittet sparar; schemats pol och kontrollerna läser härifrån, så att de inte kan läsa olika fält."""
    kab = (info or {}).get("kabelindata") or {}
    return str(kab.get("fas") or kab.get("kfas") or "").strip().replace(".0", "")


_SAK_AMPERE = re.compile(r"(?:[13]\s*[x×]\s*)?(?:[A-Za-z]{1,3}\s*)?(\d+(?:[.,]\d+)?)\s*A?", re.I)


def _sak_ampere(v):
    """Annat (flera tal, text, tomt)
    ger None, och då görs ingen kontroll mot värdet: ett tal som inte går att läsa gissas inte."""
    m = _SAK_AMPERE.fullmatch(str(v or "").strip())
    return float(m.group(1).replace(",", ".")) if m else None


def _gruppnamn(pl):
    """Gruppnamnen i planen, naturligt sorterade: de angivna i grupptabellen och de som finns på symboler. Kabellistan,
    enlinjeschemat och varningarna läser alla härifrån, så att schemat och planen inte kan visa olika grupper."""
    namn = set(pl.get("grupper", {})) | {o.get("grupp") for o in pl.get("objekt", []) if o.get("grupp")}
    return sorted(namn, key=_nat)


def enlinje_pa(pl):
    """Enlinjeschemat skrivs när det finns grupper, om det inte är avkryssat. Nyckeln heter centralschema_i_pdf av historiska skäl:
    projekt som redan har den satt till True eller False behåller sitt val; saknas den är schemat på."""
    return bool(_gruppnamn(pl)) and pl.get("meta", {}).get("centralschema_i_pdf") is not False


CENTRAL_RESERV_PROCENT = 20


def enlinje_forutsattningar(e):
    """"""
    p = CFG.get("central_reserv_procent", CENTRAL_RESERV_PROCENT)
    return "\n".join(x for x in (f"Centralen ska ha minst {p} % reserv." if p else "", str(e.get("forutsattningar", "")).strip()) if x)


ENLINJE_FALT = (("central", "Centralbeteckning", "t.ex. A1"), ("bilaga", "Bilaga nr", ""),
                ("matning", "Matande kabel", "t.ex. 4x50/25"), ("ik", "Max kortslutningsström", "t.ex. 25 kA"),
                ("ledningssystem", "Ledningssystem", "t.ex. TN-S"), ("kapsling", "Skyddsform / kapslingsklass", "t.ex. IP21"))


STYR_VIA_STANDARD = ["CTR-01"]


def _namnlista(v):
    """Värdet som lista av namn: en lista som den är, en text delad på komma, semikolon och blanksteg. Tomt ger []."""
    if isinstance(v, str):
        v = re.split(r"[,;\s]+", v)
    return [str(x).strip() for x in (v or []) if str(x).strip()]


def _plejd_enhet(id_):
    """{id, namn, enr} för en Plejd-produkt ur plejd_katalog.json (namn och E-nummer som katalogen anger dem). Okänd produkt: bara id."""
    try:
        for pr in json.loads((HERE / "plejd_katalog.json").read_text(encoding="utf-8"))["produkter"]:
            if pr.get("id") == id_:
                return {"id": id_, "namn": pr.get("namn", ""), "enr": pr.get("enummer", "")}
    except (OSError, ValueError, KeyError):
        pass
    return {"id": id_, "namn": "", "enr": ""}


def _enlinje_kedja(kedja, grupprader):
    """En apparat som ligger i skenans matning (JFB, kWh) startar en ny skenasektion under sin rad.
    Utan kedja är raderna bara grupperna. Inget läggs till av sig självt: apparaterna är de som angetts. Undantaget är huvudjordningsskenan
    (_med_pus), och överspänningsskyddet (_med_oss); kedjan får med sig dem före anropet när placeringen har meta.enlinje.pus_standard respektive oss_standard."""
    fore, efter, hit = [], [], False
    for it in kedja or []:
        if it == "grupper":
            hit = True
            continue
        p = {"kod": it} if isinstance(it, str) else dict(it)
        rad = {"typ": "kedja", "kod": str(p.get("kod", "")).strip(), "grupp": str(p.get("krets", "")).strip(), "pol": str(p.get("pol", "")).strip(),
               "sakring": str(p.get("typ", "")).strip(), "kabel": str(p.get("kabel", "")).strip(),
               "betjanar": str(p.get("beskrivning", "")).strip(), "innehall": "", "symboler": []}
        if p.get("text"):
            rad["text"] = str(p["text"])
        (efter if hit else fore).append(rad)
    return fore + grupprader + efter


PUS_BETJANAR = "Huvudjordningsskena (potentialutjämning)"


def _med_pus(kedja, e, c, centraler, pl=None):
    """Gäller när meta.enlinje.pus_standard är satt, vilket en ny placering får (ny_placering, som las_placering ger när projektet saknar placeringsfil);
    en befintlig placering utan flaggan är oförändrad.
    Överst i matningen är en central som inte matas av en annan central med eget schema (en befintlig central utan eget schema räknas inte).
    meta.enlinje.pus_utan (lista med central-id) tar bort raden på en central. Står PUS redan i centralens kedja läggs ingen till. Ingen area
    eller kabel skrivs: den är inte bestämd."""
    if not e.get("pus_standard"):
        return kedja
    id_ = str((c or {}).get("id") or "").strip()
    if id_ in {str(x).strip() for x in (e.get("pus_utan") or [])}:
        return kedja
    if c and c.get("x") is not None and any(x0 <= c["x"] <= x1 and y0 <= c["y"] <= y1 for x0, y0, x1, y1, *_ in _ks_undantag_rutor(pl or _rum_ur_filen())):
        return kedja
    med_schema = {str(x.get("id") or "").strip() for x in centraler if x is not None and x.get("id")}
    if str((c or {}).get("matas_fran") or "").strip() in med_schema:
        return kedja
    lista = list(kedja) if isinstance(kedja, (list, tuple)) else []
    if any(it == "PUS" or (isinstance(it, dict) and str(it.get("kod", "")).strip() == "PUS") for it in lista):
        return kedja
    return [{"kod": "PUS", "beskrivning": PUS_BETJANAR}] + lista


OSS_BETJANAR = "Överspänningsskydd klass II (T2)"


def _med_oss(kedja, e, c):
    """Gäller när meta.enlinje.oss_standard är satt, vilket en ny placering får (ny_placering); en befintlig placering utan flaggan är oförändrad.
    meta.enlinje.oss_utan (lista med central-id) tar bort raden på en central, och flaggan satt till false eller borttagen tar bort den på hela placeringen.
    Står OSP redan i centralens kedja läggs ingen till. Raden läggs först i kedjan, och _med_pus lägger skenan framför den: skyddet ligger så nära
    anslutningspunkten som möjligt (SEK Handbok 444, 534.4.1), före energimätaren. Inga data för skyddet skrivs: produkten är inte vald för projektet."""
    if not e.get("oss_standard"):
        return kedja
    if str((c or {}).get("id") or "").strip() in {str(x).strip() for x in (e.get("oss_utan") or [])}:
        return kedja
    lista = list(kedja) if isinstance(kedja, (list, tuple)) else []
    if any(it == "OSP" or (isinstance(it, dict) and str(it.get("kod", "")).strip() == "OSP") for it in lista):
        return kedja
    return [{"kod": "OSP", "beskrivning": OSS_BETJANAR}] + lista


def _lank_styrrelaer(grupprader):
    """En kabel utifrån
    till reläet (gruppens ingang, t.ex. en tryckknappsslinga) får en inkommande pil på reläraden.   En styrgrupp som inte kan länkas ritas som förut, utan säkringsrad."""
    ut = list(grupprader)
    for r in grupprader:
        if r.get("typ") != "styr" or not r.get("kopplad"):
            continue
        styrda = [b["grupp"] for b in r.get("styr_grupper") or []]
        mal = [x for x in ut if x.get("typ") == "grupp" and len(styrda) == 1 and x.get("grupp") == styrda[0]
               and (x.get("jfb") or "") == (r.get("jfb") or "") and not x.get("kontakt")]
        if not mal or [u["id"] for u in r.get("via") or []] != ["Styrrelä"]:
            r["kopplad"] = False
            continue
        manover = r.pop("manover", "")
        ut.remove(r)
        ms = {"typ": "grupp", "kod": "DB", "grupp": str(r["grupp"]) + "F", "pol": "1", "sakring": _med_enhet(manover) if manover else "", "kabel": "",
              "betjanar": "Manöversäkring för styrrelä " + str(r["grupp"]), "innehall": "", "symboler": [], "i_centralen": True, "matar_rel": True}
        if r.get("jfb"):
            ms["jfb"] = r["jfb"]
        i = ut.index(mal[0])
        ut[i:i] = [ms, r]
        mal[0]["kontakt"] = "K"
    return ut


def _jfb_sektioner(grupprader, definitioner):
    """Grupper med fältet jfb samlas efter grupperna utan, en sektion per jordfelsbrytare med egen delskena: en huvudrad (säkring och
    jordfelsbrytare på huvudskenan) följd av sektionens grupper.  Säkring, poltal och text per jordfelsbrytare är de som angetts i meta.enlinje.jfb
    ({namn: {sakring, pol, beskrivning}}). Utan fältet på någon grupp är raderna oförändrade."""
    namn = sorted({r["jfb"] for r in grupprader if r.get("jfb")}, key=_nat)
    if not namn:
        return grupprader
    ut = [r for r in grupprader if not r.get("jfb")]
    for n in namn:
        d = (definitioner or {}).get(n) or {}
        ut.append({"typ": "jfb", "jfb": n, "grupp": n, "pol": str(d.get("pol", "")).strip(), "sakring": str(d.get("sakring", "")).strip(),
                   "kabel": "", "betjanar": str(d.get("beskrivning", "")).strip(), "innehall": "", "symboler": []})
        ut += [r for r in grupprader if r.get("jfb") == n]
    return ut


def _stallverk_matar(pl, s):
    """Fördelningsobjekten och växelriktarna som har ställverket som matas_fran, i planens ordning."""
    id_ = str(s.get("id") or "").strip()
    return [o for o in pl.get("objekt", []) if id_ and str(o.get("matas_fran") or "").strip() == id_ and o.get("typ") in KOPPLINGSTYPER]


def enlinje_centraler(pl):
    """Objekten som får ett enlinjeschema, i matningens ordning (den som matar före den som matas, annars planens ordning): en per
    centralsymbol (central, undercentral) och en per ställverk. Ett schema hör till symbolen, så en central som läggs till eller tas bort
    ger ett schema mer eller mindre. En befintlig central ingår bara när grupper hör till den, ett befintligt ställverk bara när det matar
    något. Planen utan central eller undercentral: None först, ett schema för alla grupper."""
    alla = _enlinje_centralobjekt(pl)
    anv = {id(grupp_central(pl, g)) for g in _gruppnamn(pl)}
    val = [o for o in alla if not o.get("bef") or id(o) in anv] if alla else [None]
    val += [o for o in pl.get("objekt", []) if o.get("typ") == "stallverk" and (not o.get("bef") or _stallverk_matar(pl, o))]
    ids = {o["id"]: o for o in pl.get("objekt", []) if o.get("id")}
    med_sida = {id(o) for o in val if o is not None}

    def djup(o):                                       # antal led uppåt i matarkedjan (matas_fran), slingor stoppas
        if o is None:
            return -1
        n, sett = 0, set()
        while True:
            m = str(o.get("matas_fran") or "").strip()
            if not m or m not in ids or (ids[m].get("bef") and id(ids[m]) not in med_sida) or m in sett:      # en befintlig central som matar men inte får en egen sida är inget led
                return n
            sett.add(m)
            o, n = ids[m], n + 1
    return sorted(val, key=djup) or [None]


def _central_egenskap(c, k):
    return str(((c or {}).get("egenskaper") or {}).get(k, "")).strip()


def _per_central(v, c, flera):
    """Ett värde under meta.enlinje som kan gälla en central: en post per central-id ({id: värde}) ger centralens egen; ett värde utan id gäller
    en ensam central och ingen av flera (det vore att skriva samma sak på alla)."""
    if isinstance(v, dict):
        return v.get((c or {}).get("id"))
    return None if flera else v


def _enlinje_huvud(pl, c, flera):
    """Huvudsäkringen för centralen: den på centralen, annars (en ensam central) meta.huvudsakring."""
    return _central_egenskap(c, "huvudsakring") or ("" if flera else str(pl.get("meta", {}).get("huvudsakring", "")).strip())


def _matarkod(sakring):
    """Symbolen på en matningsrad: säkring, eller dvärgbrytare när säkringsfältet anger en sådan (B16, C 63)."""
    return "DB" if re.match(r"\s*[BCD]\s*[1-9]", str(sakring or ""), re.I) else "SAK"


def _stallverk_rader(pl, s):
    """Ställverkets rader i skenans följd: först inmatningarna (växelriktarna, vars AC-kabel går hit), sedan avgångarna (fördelningsobjekten
    som matas härifrån).  Kabeln och säkringen är de som angetts på det som matas (matande kabel och dess säkring) eller på växelriktaren (AC-kabel och AC-säkring). Raden anger
    objektets id och namn under Betjänar; Krets visar bara beteckningen när den angetts, eftersom ett id inte ryms där."""
    namn = {x["id"]: x["namn"] for x in symboler()}
    inm, avg = [], []
    for o in _stallverk_matar(pl, s):
        eg = o.get("egenskaper") or {}
        if o["typ"] == "vaxelriktare":
            inm.append({"typ": "inmat", "kod": _matarkod(eg.get("ac_sakring")), "grupp": "", "pol": "", "sakring": str(eg.get("ac_sakring", "")).strip(),
                        "kabel": kabel_utan_material(eg.get("ac_kabel", "")), "betjanar": f"{o.get('id') or ''}, {namn.get(o['typ'], o['typ'])}".strip(", "),
                        "innehall": "", "symboler": []})
        else:
            avg.append({"typ": "avgang", "kod": _matarkod(eg.get("matning_sakring")), "grupp": _central_egenskap(o, "beteckning"), "pol": "", "sakring": _central_egenskap(o, "matning_sakring"),
                        "kabel": kabel_utan_material(_central_egenskap(o, "matning")), "betjanar": f"{o.get('id') or ''}, {namn.get(o['typ'], o['typ'])}".strip(", "),
                        "innehall": "", "symboler": []})
    return inm + avg


def _central_namn(pl, id_):
    """Hur en central syns på ett annat blad: beteckningen (A1) när den angetts, annars id."""
    for o in pl.get("objekt", []):
        if o.get("id") == id_:
            return _central_egenskap(o, "beteckning") or id_
    return id_


def enlinje_data(pl, central=None):
    """Underlag till enlinjeschemat för en central (enlinje.rita): central är ett objekt ur enlinje_centraler, utan angiven central den första.
    Alla värden är de som angetts i placeringen: säkring, kabel och matar per grupp, huvudsäkring och rubrikfälten på centralen (egenskaper)
    eller, för en ensam central, under meta.enlinje. Inget räknas fram eller fylls i. Innehållet (antal symboler per grupp) är räknat
    ur planen och visas i grått när Matar saknas."""
    m = pl.get("meta", {})
    e = m.get("enlinje") or {}
    pl = med_kompletterande(pl)
    centraler = enlinje_centraler(pl)
    flera = len(centraler) > 1
    c = central if central is not None else centraler[0]
    syms = {x["id"]: x for x in symboler()}
    per_grupp, _ = raknare(pl)
    typer = {}                                        # symboltyper per grupp, i den ordning de först förekommer i planen
    for o in pl.get("objekt", []):
        g = o.get("grupp")
        if g and not o.get("bef") and o["typ"] in syms and o["typ"] not in typer.setdefault(g, []):
            typer[g].append(o["typ"])
    def _sym(g):
        return [{"prim": symbol_prim(syms[ty], 0, 0, 0, 1.0), "rgb": LAGER[syms[ty]["lager"]][1]} for ty in typer.get(g, [])]

    def _innehall(g):
        return ", ".join(f"{a} {n}" for n, a in per_grupp.get(g, {}).items())

    stv = c is not None and c.get("typ") == "stallverk"
    grupprader = _stallverk_rader(pl, c) if stv else []   # centralens grupper i planens ordning: matade grupper och styrgrupper
    for g in ([] if stv else _gruppnamn(pl)):
        if c is not None and grupp_central(pl, g) is not c:
            continue
        info = pl.get("grupper", {}).get(g, {})
        if _styrgrupp(info):
            styrd = _namnlista(info.get("styr_grupper"))
            grupprader.append({
                "typ": "styr", "grupp": gruppkort(g), "pol": "", "sakring": STYR_SAKRING, "kabel": grupp_kabeltext(info), "jfb": str(info.get("jfb") or "").strip(), "i_centralen": bool(info.get("i_centralen")),
                "betjanar": str(info.get("matar", "")).strip(), "innehall": "", "symboler": [],
                "antal_knappar": sum(per_grupp.get(g, {}).values()), "knapp": (_sym(str(info.get("knapp_symbol") or "").strip() or g) or [None])[0],
                "knapp_text": str(info.get("knapp_text") or "").strip(),
                "via": [_plejd_enhet(u) for u in (_namnlista(info.get("styr_via")) or STYR_VIA_STANDARD)],
                "styr_grupper": [{"grupp": gruppkort(b), "finns": b in _gruppnamn(pl), "symboler": _sym(b)} for b in styrd]})
            if info.get("kopplad"):                    # länkad styrgrupp: manöversäkring och relä med länk till kontakten i den styrda gruppens rad
                grupprader[-1]["kopplad"] = True
                grupprader[-1]["manover"] = str(info.get("manoversakring") or "").strip()
                if str(info.get("ingang") or "").strip():       # en kabel utifrån till reläet (t.ex. en tryckknappsslinga): en inkommande pil på reläraden
                    grupprader[-1]["ingang"] = str(info["ingang"]).strip()
            continue
        kab = info.get("kabelindata") or {}
        fas = _grupp_fas(info)
        sak = str(info.get("sakring", "")).strip()
        grupprader.append({"typ": "grupp", "kod": "PSB" if info.get("psa") else ("DZ" if str(kab.get("kskydd", "")).strip() == "sakring" else "DB"),
                           "grupp": gruppkort(g), "pol": fas if fas in ("1", "3") else "",
                           "sakring": _med_enhet(sak) if sak else "", "kabel": grupp_kabeltext(info),
                           "betjanar": str(info.get("matar", "")).strip(), "i_centralen": bool(info.get("i_centralen")),
                           "innehall": _innehall(g), "symboler": _sym(g)})
        if str(info.get("jfb", "")).strip():
            grupprader[-1]["jfb"] = str(info["jfb"]).strip()
        if str(info.get("trafo", "")).strip():          # transformator i centralen efter säkringen, och plintar för kablarna ut
            grupprader[-1]["trafo"] = str(info["trafo"]).strip()
            grupprader[-1]["plintar"] = [{"till": str(p.get("till", "")).strip(), "antal": int(p.get("antal") or 0)}
                                         for p in info.get("plintar") or []]
    jfb_def = e.get("jfb") or {}
    if flera:                                          # per central som övriga uppgifter under meta.enlinje
        jfb_def = jfb_def.get((c or {}).get("id")) or {}
    grupprader = _jfb_sektioner(_lank_styrrelaer(grupprader), jfb_def)
    rader = _enlinje_kedja(_med_pus(_med_oss(_per_central(e.get("kedja"), c, flera), e, c), e, c, centraler, pl), grupprader)
    for r in rader:
        if r.get("kabel"):
            r["kabel"] = kabel_utan_typ(r["kabel"])
    huv = _enlinje_huvud(pl, c, flera)
    ritblock = CFG.get("ritningsblock")
    fran = str((c or {}).get("matas_fran") or "").strip()
    hos_mataren = bool(fran) and any(x is not None and x.get("typ") == "stallverk" and str(x.get("id") or "").strip() == fran for x in centraler)
    d = {"projekt": CFG.get("projekt_rad") or CFG["namn"], "huvud": _med_enhet(huv) if huv else "", "matning_hos_mataren": hos_mataren,
         "datum": ritningsdatum(pl) if ritblock else m.get("datum", ""), "status": m.get("status", "Preliminär"),
         "ritad_av": m.get("ritad_av", ""),
         # en central som står på ett annat plan än det vars projekt skriver schemat anger sin egen planritning
         "plan_ritning": str((_central_egenskap(c, "planritning") if c else "") or "").strip() or ritningsnr_for(pl, "kraft"),
         "revision": str(m.get("revision", "")).strip(), "rader": rader,
         "inkommande": str(_per_central(e.get("inkommande"), c, flera) or "").strip(),
         "fran": _central_namn(pl, fran) if fran else "",
         "forutsattningar": enlinje_forutsattningar(e),
         **firma_dokument()}
    for nyckel, _, _ in ENLINJE_FALT:
        if nyckel == "ledningssystem":                 # gäller hela anläggningen, alla centraler
            d[nyckel] = str(e.get(nyckel, "")).strip()
            continue
        eg = _central_egenskap(c, "beteckning" if nyckel == "central" else nyckel)
        d[nyckel] = eg or ("" if flera else str(e.get(nyckel, "")).strip())
    if not d["central"] and c is not None:             # beteckningen faller tillbaka på centralens id i planen
        d["central"] = str(c.get("id") or "").strip()
    d["matning"] = kabel_utan_typ(d.get("matning", ""))
    d["bilaga"] = d["bilaga"] or bilaga_nr(pl, "enlinje")      # inget angivet: det nummer handlingsförteckningen ger bilagan
    return d


def enlinje_varningar(pl):
    """Det som saknas eller inte följer med i enlinjeschemat när planen har flera centraler (en per centralsymbol)."""
    cs = enlinje_centraler(pl)
    flera = len(cs) > 1
    v = []
    for c in cs:
        if not _enlinje_huvud(pl, c, flera):
            v.append("Enlinjeschema: huvudsäkring ej angiven" + (f" för {_central_namn(pl, c.get('id'))}" if flera and c and c.get("id") else ""))
    if flera:
        e = (pl.get("meta") or {}).get("enlinje") or {}
        satta = [t for k, t in (("central", "beteckning"), ("bilaga", "bilaga"), ("matning", "matande kabel"), ("ik", "kortslutningsström"),
                                ("kapsling", "skyddsform")) if str(e.get(k, "")).strip()]
        satta += ["huvudsäkring"] if str((pl.get("meta") or {}).get("huvudsakring", "")).strip() else []
        satta += [k for k in ("inkommande", "kedja") if e.get(k) and not isinstance(e.get(k), dict)]
        if satta:
            v.append("Enlinjeschema: planen har flera centraler, så rubrikfälten under Exportera (" + ", ".join(satta)
                     + ") skrivs inte. Ange dem på respektive central, och inkommande och kedja per central-id i meta.enlinje.")
    ids = {o.get("id") for o in _enlinje_centralobjekt(pl)}
    for g in _gruppnamn(pl):
        val = str((pl.get("grupper", {}).get(g) or {}).get("central", "")).strip()
        if val and val not in ids:
            c = _standardcentral(pl)
            v.append(f"Enlinjeschema: grupp {g} hör till central {val}, som inte finns i planen. Gruppen ritas under "
                     + (_central_namn(pl, c.get("id")) or "första centralen" if c else "första centralen") + ".")
    return v


TREFAS_TYPER = ("uttag3", "uttag_perilex")      # symboler som kräver en 3-fasgrupp (Uttag 3-fas, CEE 16 A och perilex)


def _enlinje_kontroll_central(pl, c, flera):
    """Huvudsäkringen som tal för centralen, och namnet den visas under i varningarna."""
    namn = _central_namn(pl, c.get("id")) if c and c.get("id") else ""
    return _sak_ampere(_enlinje_huvud(pl, c, flera)), namn


def _enlinje_kontroll_poster(pl):
    """Kontrollens fynd som [(text, [objekt])]: texten och de objekt i planen som fyndet gäller (gruppens objekt, eller centralerna).
    Objektlistan används för att visa var på ritningen fyndet finns; den kan vara tom."""
    v = []
    cs = enlinje_centraler(pl)
    flera = len(cs) > 1
    per_grupp_obj = {}
    for o in pl.get("objekt", []):
        if o.get("grupp") and not o.get("bef"):
            per_grupp_obj.setdefault(o["grupp"], []).append(o)
    for g in _gruppnamn(pl):
        info = (pl.get("grupper", {}).get(g)) or {}
        if _styrgrupp(info):
            continue
        sak = str(info.get("sakring", "")).strip()
        a = _sak_ampere(sak)
        if a is not None:
            c = grupp_central(pl, g)
            huv_a, namn = _enlinje_kontroll_central(pl, c, flera)
            if huv_a is not None and a > huv_a:
                huv = _med_enhet(_enlinje_huvud(pl, c, flera))
                v.append((f"Enlinjeschema: grupp {g} har säkring {_med_enhet(sak)}, större än huvudsäkringen {huv}" + (f" för {namn}" if flera and namn else ""),
                          per_grupp_obj.get(g, [])))
        if {o.get("typ") for o in per_grupp_obj.get(g, [])} & set(TREFAS_TYPER):
            fas = _grupp_fas(info)
            tre = [o for o in per_grupp_obj.get(g, []) if o.get("typ") in TREFAS_TYPER]
            if fas == "1":
                v.append((f"Enlinjeschema: grupp {g} har 3-fasuttag men är angiven som 1-fas", tre))
            elif not fas:
                v.append((f"Enlinjeschema: grupp {g} har 3-fasuttag men fas är inte angiven", tre))
    ids = {o["id"]: o for o in pl.get("objekt", []) if o.get("id")}
    for c in _enlinje_centralobjekt(pl):
        m = ids.get(str(c.get("matas_fran") or "").strip())
        if m is None or m.get("typ") not in ENLINJE_TYPER:
            continue
        a, namn_c = _enlinje_kontroll_central(pl, c, flera)
        b, namn_m = _enlinje_kontroll_central(pl, m, flera)
        if a is not None and b is not None and a > b:
            v.append((f"Enlinjeschema: {namn_c or c.get('id')} har huvudsäkring {_med_enhet(_enlinje_huvud(pl, c, flera))}, "
                      f"större än huvudsäkringen {_med_enhet(_enlinje_huvud(pl, m, flera))} för {namn_m or m.get('id')}, som matar den", [c, m]))
    return v


def enlinje_kontroll(pl):
    """Kontroll av enlinjeschemat mot det som redan är inskrivet. Inget räknas fram, inget fylls i och ingen gissning görs: ett fält som
    saknas eller inte går att läsa som ampere ger ingen kontroll (det som saknas säger enlinje_varningar och varningar). Tre kontroller:
    1. gruppens säkring är större än huvudsäkringen för centralen gruppen hör till,
    2. gruppen har 3-fasuttag men är angiven som 1-fas, eller har ingen fas angiven,
    3. en central matas från en annan central (matas_fran) och har större huvudsäkring än den matande.
    Varje rad redovisar talen med enhet och drar ingen slutsats."""
    return [t for t, _ in _enlinje_kontroll_poster(pl)]


def enlinje_sida(pl, id_):
    """Sidan i enlinje-PDF:en där objektet id_ (central, undercentral eller ställverk) har sitt schema; 1 när objektet inte har något."""
    import enlinje
    cs = enlinje_centraler(pl)
    sidor = enlinje.forsta_sidor([enlinje_data(pl, c) for c in cs])
    return next((s for c, s in zip(cs, sidor) if c and c.get("id") == id_), 1)


@med_berakningsminne
def exportera_enlinje_pdf(pl, mal=None):
    """Skriver enlinjeschemat som egen PDF bredvid planens: ett schema per centralsymbol, alla i samma PDF. Returnerar sökvägen, eller None när
    schemat inte skrivs (inga grupper, eller avkryssat)."""
    if not enlinje_pa(pl):
        return None
    import enlinje
    return enlinje.rita([enlinje_data(pl, c) for c in enlinje_centraler(pl)],
                        mal or PDF_FIL.with_name(PDF_FIL.stem + "_enlinjeschema.pdf"))


def stallverk_pa(pl):
    """Centralritningen (stallverk.py) skrivs när meta.stallverk har minst en sektion."""
    return bool(((pl.get("meta") or {}).get("stallverk") or {}).get("sektioner"))


def _stallverk_beteckning(pl):
    """Beteckningen på det enda placerade ställverket (egenskap på symbolen), så att centralritningen och ställverkets enlinjeschema bär samma.
    Tomt när inget eller flera ställverk är placerade eller beteckning saknas."""
    stv = [o for o in pl.get("objekt", []) if o.get("typ") == "stallverk" and not o.get("bef")]
    return _central_egenskap(stv[0], "beteckning") if len(stv) == 1 else ""


def stallverk_data(pl):
    """Underlag till centralritningen (stallverk.rita). Skåpets mått, sektioner och fack är de som angetts under meta.stallverk;
    rubrikfälten läses som för enlinjeschemat. Centralbeteckningen faller tillbaka på enlinjeschemats. Ritningsnumret fylls inte i
    ur planens: bladet är en egen ritning, och saknas numret lämnas fältet tomt."""
    m = pl.get("meta", {})
    s = m.get("stallverk") or {}
    e = m.get("enlinje") or {}
    ritblock = CFG.get("ritningsblock")
    d = {k: s[k] for k in ("system", "hojd", "djup", "sockel", "marstrom", "sektioner", "fotnot") if k in s}
    d.update({"projekt": CFG.get("projekt_rad") or CFG["namn"],
              "central": str(s.get("central") or _stallverk_beteckning(pl) or e.get("central") or "").strip(), "bilaga": str(s.get("bilaga", "")).strip() or bilaga_nr(pl, "stallverk"),
              "datum": ritningsdatum(pl) if ritblock else m.get("datum", ""), "status": m.get("status", "Preliminär"),
              "ritad_av": m.get("ritad_av", ""), "plan_ritning": str(s.get("ritningsnr", "")).strip(),
              "revision": str(m.get("revision", "")).strip(),
              **firma_dokument()})
    return d


def stallverk_varningar(pl):
    """Varningar ur ställverkets underlag (mått som inte finns i systemet, fack utan höjd, komponent som inte passar bredden)."""
    if not stallverk_pa(pl):
        return []
    import stallverk
    try:
        return ["Ställverk: " + v for v in stallverk.varningar(stallverk_data(pl))]
    except ValueError as fel:
        return [f"Ställverk: {fel}"]


def exportera_stallverk(pl, mal=None):
    """Skriver centralritningen som PDF och DXF bredvid planens. Returnerar (pdf, dxf), eller None när meta.stallverk saknar
    sektioner. UTAN mal= hamnar filerna i projektets standardmapp; prov anger ALLTID mal= (PDF-sökvägen, DXF får samma namn)."""
    if not stallverk_pa(pl):
        return None
    import stallverk
    pdf = Path(mal) if mal else PDF_FIL.with_name(PDF_FIL.stem + "_stallverk.pdf")
    d = stallverk_data(pl)
    return stallverk.rita(d, pdf), stallverk.rita_dxf(d, pdf.with_suffix(".dxf"))


def stallverk_bild(pl):
    """Förhandsvisning av centralritningen för gränssnittet: {bild: PNG i base64, varningar}. Ett underlag som inte går att ritas
    (okänt system, saknad skåphöjd) ger {fel: ...} och inte ett fel i servern."""
    import base64
    import stallverk
    try:
        png, varn = stallverk.forhandsvisning(stallverk_data(pl))
    except ValueError as fel:
        return {"fel": str(fel)}
    return {"bild": base64.b64encode(png).decode("ascii"), "varningar": varn}


def normcentral_data(pl, central=None):
    """Underlag till apparatplanen (normmotor.rita) för en central: enlinjeschemats rader (enlinje_data) och rubrikfälten som för enlinjeschemat.
    Raderna är de som schemat ritar, så centralen och schemat går inte isär. Reserven är CENTRAL_RESERV_PROCENT, och projektfilens
    central_reserv_procent går före. Huvudsäkringen är den som angetts för centralen (tom: normmotorn reserverar platsen och märker den)."""
    c = central if central is not None else enlinje_centraler(pl)[0]
    d = enlinje_data(pl, c)
    reserv = CFG.get("central_reserv_procent", CENTRAL_RESERV_PROCENT)
    ut = {k: d.get(k, "") for k in ("projekt", "central", "datum", "status", "ritad_av", "revision", "rader", "huvud")}
    ut.update({"bilaga": "", "plan_ritning": "", "reserv_procent": reserv, **firma_dokument()})
    eg = (c or {}).get("egenskaper") or {}
    for nyckel in ("kapsling_id", "huvud_poler"):
        if str(eg.get(nyckel) or "").strip():
            ut["kapsling" if nyckel == "kapsling_id" else nyckel] = str(eg[nyckel]).strip()
    return ut


def exportera_normcentral(pl, central, mal):
    """Skriver apparatplanen för en central som PDF till mal (prov anger ALLTID mal=). Returnerar (sökväg, varningar)."""
    import normmotor
    d = normcentral_data(pl, central)
    ut = normmotor.rita(d, mal)
    return ut, list(normmotor.rita.senaste_varningar)


# ----------------------------------------------------------------- huvudledningsschema (stigarschema)
HUVUDLEDNING = "huvudledning"


def _huvudledning_objekt(pl):
    """Objekten som ritas i huvudledningsschemat: fördelningsobjekten (central, undercentral, matarskåp, ställverk) som är nya eller ingår i
    en matning, och växelriktarna som har en AC-kabel till något (matas_fran). Ett befintligt objekt utan koppling ritas inte. Bara objekt med id."""
    objekt = [o for o in _koppling_objekt(pl) if str(o.get("id") or "").strip()]
    matar = {str(o.get("matas_fran") or "").strip() for o in objekt}
    ut = []
    for o in objekt:
        fran = str(o.get("matas_fran") or "").strip()
        if o["typ"] == "vaxelriktare":
            if fran:
                ut.append(o)
        elif not o.get("bef") or fran or o["id"] in matar:
            ut.append(o)
    return ut


def huvudledning_pa(pl):
    """Huvudledningsschemat skrivs när minst ett fördelningsobjekt matas från ett annat (matas_fran), eller en växelriktare har en AC-kabel
    till ett: ett träd av en enda ruta är inget schema."""
    if str(CFG.get("huvudledning_extern") or "").strip():
        return False
    return any(str(o.get("matas_fran") or "").strip() for o in _huvudledning_objekt(pl))


def huvudledning_data(pl):
    """Underlag till huvudledningsschemat (huvudledning.rita). Rutorna och ledningarna är de som angetts i placeringen: vem som matas från
    vem (matas_fran), matande kabel (centralens egenskap Matande kabel, växelriktarens AC-kabel), huvudsäkring, kortslutningsström och kapsling."""
    m = pl.get("meta", {})
    e = m.get("enlinje") or {}
    flera = len(enlinje_centraler(pl)) > 1
    namn = {x["id"]: x["namn"] for x in symboler()}
    noder = []
    for o in _huvudledning_objekt(pl):
        eg = o.get("egenskaper") or {}
        inmat = o["typ"] == "vaxelriktare"
        kabel = kabel_utan_material(eg.get("ac_kabel" if inmat else "matning", ""))
        n = {"id": o["id"], "namn": _central_egenskap(o, "beteckning") or o["id"], "slag": namn.get(o["typ"], o["typ"]), "bef": bool(o.get("bef")),
             "fran": str(o.get("matas_fran") or "").strip(), "inmat": inmat, "kabel": kabel, "in": "" if inmat else kabel,
             "vaning": _central_egenskap(o, "vaning"), "kraftslag": _central_egenskap(o, "kraftslag")}
        if not inmat:
            huv = _enlinje_huvud(pl, o, flera)
            n["huvud"] = _med_enhet(huv) if huv else ""
            for k in ("ik", "kapsling"):
                n[k] = _central_egenskap(o, k) or ("" if flera else str(e.get(k, "")).strip())
        noder.append(n)
    per = {n["id"]: n for n in noder}
    for n in noder:           # en växelriktare hänger på brädan dess AC-kabel går till: samma våning, och inget eget fält att fylla i
        if n["inmat"] and not n["vaning"] and n["fran"] in per:
            n["vaning"] = per[n["fran"]]["vaning"]
    ritblock = CFG.get("ritningsblock")
    angivna = [str(v).strip() for v in ((m.get("huvudledning") or {}).get("vaningar") or []) if str(v).strip()]
    vaningar = list(dict.fromkeys(angivna + [n["vaning"] for n in noder if n["vaning"]])) if any(n["vaning"] for n in noder) else []
    return {"projekt": CFG.get("projekt_rad") or CFG["namn"], "noder": noder, "vaningar": vaningar, "vaningar_angivna": bool(angivna),
            "datum": ritningsdatum(pl) if ritblock else m.get("datum", ""), "status": m.get("status", "Preliminär"),
            "ritad_av": m.get("ritad_av", ""), "revision": str(m.get("revision", "")).strip(),
            "ritningsnr": ritningsnr_for(pl, HUVUDLEDNING), "plan_ritning": ritningsnr_for(pl, "kraft"),
            "ledningssystem": str(e.get("ledningssystem", "")).strip(),
            **firma_dokument()}


def huvudledning_varningar(pl):
    """Det som saknas i huvudledningsschemat: ledningar utan angiven kabel. Huvudsäkringen står bland enlinjeschemats varningar."""
    if not huvudledning_pa(pl):
        return []
    d = huvudledning_data(pl)
    saknar = [n["id"] + (f" (matas från {n['fran']})" if n["fran"] else "") for n in d["noder"] if n["fran"] and not n["kabel"]]
    v = ["Huvudledningsschema: kabel ej angiven för " + ", ".join(saknar)] if saknar else []
    if d["vaningar"]:                      # våningsband: ritas bara när någon ruta har en våning (annars matningsträdet, som förut)
        utan = [n["id"] for n in d["noder"] if not n["vaning"]]
        if utan:
            v.append("Huvudledningsschema: våning ej angiven för " + ", ".join(utan) + " (ritas under «våning ej angiven»)")
        per = {n["id"]: n for n in d["noder"]}
        ej_slag = [n["id"] + f" (matas från {n['fran']} på annan våning)" for n in d["noder"]
                   if n["fran"] in per and n["vaning"] != per[n["fran"]]["vaning"] and not n["kraftslag"]]
        if ej_slag:
            v.append("Huvudledningsschema: kraftslag ej angivet för " + ", ".join(ej_slag) + "; stigaren ritas utan kraftslag")
        if len(d["vaningar"]) > 1 and not d["vaningar_angivna"]:
            v.append("Huvudledningsschema: våningarnas ordning uppifrån och ned är inte angiven; de ritas i den ordning de förekommer i placeringen "
                     "(meta.huvudledning.vaningar, t.ex. [\"PLAN 2\", \"PLAN 1\"])")
    return v


def exportera_huvudledning_pdf(pl, mal=None):
    """Skriver huvudledningsschemat som PDF bredvid planens. Returnerar sökvägen, eller None när schemat inte skrivs (ingen matning angiven).
    UTAN mal= hamnar filen i projektets standardmapp; prov anger ALLTID mal=."""
    if not huvudledning_pa(pl):
        return None
    import huvudledning
    return huvudledning.rita(huvudledning_data(pl), mal or PDF_FIL.with_name(PDF_FIL.stem + "_huvudledningsschema.pdf"))


# ----------------------------------------------------------------- översikt: kopplingar mellan fördelningsobjekt och blad
FORDELNINGSTYPER = ("central", "ucentral", "matarskap", "stallverk")      # fördelningsobjekt som kan matas från ett annat (matas_fran = id)
KOPPLINGSTYPER = FORDELNINGSTYPER + ("vaxelriktare",)       # växelriktaren har också matas_fran: dess AC-kabel går till ett fördelningsobjekt


def _koppling_objekt(pl):
    return [o for o in pl.get("objekt", []) if o.get("typ") in KOPPLINGSTYPER]


def _koppling_namn(o):
    namn = {s["id"]: s["namn"] for s in symboler()}.get(o["typ"], o["typ"])
    return f"{namn} {o['id']}" if o.get("id") else namn


def koppling_varningar(pl):
    """Ställverket i planen och kopplingarna (matas_fran) mellan fördelningsobjekten: saknat mått, flera ställverk mot ett underlag,
    matare som inte finns, matning från sig själv och slingor."""
    v = []
    objekt = _koppling_objekt(pl)
    stv = [o for o in objekt if o["typ"] == "stallverk" and not o.get("bef")]
    if len(stv) > 1:
        v.append(f"Ställverk: {len(stv)} ställverk är placerade men underlaget (meta.stallverk) är ett och ritas på alla")
    if stv and stallverk_fotavtryck(pl) is None:
        v.append("Ställverk: placerat i planen men sektioner eller djup saknas under Ställverk, mått och fack; planen visar bara symbolen")
    ids = {o["id"]: o for o in objekt if o.get("id")}
    for o in objekt:
        m = str(o.get("matas_fran") or "").strip()
        if not m:
            continue
        if m == o.get("id"):
            v.append(f"{_koppling_namn(o)}: matas från sig själv")
        elif m not in ids:
            v.append(f"{_koppling_namn(o)}: matas från {m}, som inte finns i planen")
        elif o["typ"] != "vaxelriktare" and ids[m]["typ"] == "vaxelriktare":
            v.append(f"{_koppling_namn(o)}: matas från {m}, som är en växelriktare")
        elif o["typ"] == "vaxelriktare" and ids[m]["typ"] not in FORDELNINGSTYPER:
            v.append(f"{_koppling_namn(o)}: AC-kabeln går till {m}, som inte är en central eller ett ställverk")
    vx = [o for o in objekt if o["typ"] == "vaxelriktare" and not o.get("bef")]
    saknar = [o.get("id") or "utan id" for o in vx if not str(o.get("matas_fran") or "").strip()]
    if saknar:
        v.append("Växelriktare utan AC-kabel till ställverk eller central (AC-kabel till saknas): " + ", ".join(saknar))
    for o in objekt:                                          # slinga: följ matarkedjan uppåt
        sett, nu = set(), o
        while nu is not None and str(nu.get("matas_fran") or "").strip() in ids and nu.get("id") != nu.get("matas_fran"):
            if nu.get("id") in sett:
                v.append(f"{_koppling_namn(o)}: matarkedjan går i en slinga")
                break
            sett.add(nu.get("id"))
            nu = ids[str(nu["matas_fran"]).strip()]
    return v


LOSA_ENSKILDA = 6          # fler objekt än så av samma sort med samma brist blir ett enda fynd som visar alla, inte en rad per objekt
LOSA_UTAN_GRUPP_UNDANTAG = ("text", "moln", "armranna", "markror", "kabelstege", "vaxelriktare", "batterilager", "datauttag", "modbus_imd", "tempgivare_imd", "matare_vv_imd", "matare_el_imd", "tomdosa", "telestativ", "gateway", "insamlingsenhet_imd", "vaning_upp", "vaning_ned") + tuple(KABELLINJER) + FORDELNINGSTYPER      # hör aldrig till en grupp
_LOSA_OBESLUTAT = re.compile(r"ej avgjord|oavgjord|okänd|okända|ej bekräftad|ej bekräftat|ej angiven|ej valt|obeslutad", re.I)


def _losa_typnamn(o):
    return {s["id"]: s["namn"] for s in symboler()}.get(o.get("typ"), {"kabelstege": "Kabelstege", "armranna": "Armaturskena"}.get(o.get("typ"), str(o.get("typ"))))


def _losa_namn(o):
    return f"{_losa_typnamn(o)} {o['id']}" if o.get("id") else _losa_typnamn(o)


def _losa_plats(o):
    p = o.get("pts") or []
    x, y = o.get("x"), o.get("y")
    if x is None and p:
        x, y = p[0][0], p[0][1]
    ut = {"id": o.get("id"), "typ": o.get("typ"), "x": x, "y": y}
    if p:
        ut["pts"] = [[q[0], q[1]] for q in p]
    return ut


def _losa_post(kategori, text, objekt):
    return {"kategori": kategori, "text": text, "platser": [_losa_plats(o) for o in objekt if _losa_plats(o)["x"] is not None]}


def _losa_poster(kategori, objekt, enkel, flera):
    """Ett fynd per objekt, eller ett enda fynd för alla när de är fler än LOSA_ENSKILDA."""
    if len(objekt) <= LOSA_ENSKILDA:
        return [_losa_post(kategori, enkel(o), [o]) for o in objekt]
    return [_losa_post(kategori, flera(objekt), objekt)]


def _losa_kort(o):
    """"""
    k = re.split(r"[,;(]", str(o.get("anm") or ""))[0].strip()
    return k if 0 < len(k) <= 40 else ""


UTTAG_FRITT_MM = 600      # ett väggmonterat objekt längre än så från närmaste väggyta, åt vilket håll som helst, står fritt i rummet


def langt_fran_vagg(o, linjer):
    """Sant när ett väggmonterat objekt (symbol med mot_vagg) inte har någon väggyta inom UTTAG_FRITT_MM. `linjer` är
    {lager: (vågräta [(y, x0, x1)], lodräta [(x, y0, y1)])}; saknas väggar i underlaget sägs ingenting."""
    if o.get("bef") or o.get("dold") or o.get("pts") or not (_symbolkarta().get(o.get("typ")) or {}).get("mot_vagg"):
        return False
    avstand = [math.hypot(max(lo - o[tvars], 0, o[tvars] - hi), o[axel] - lage)
               for hv in linjer.values() for i, (axel, tvars) in enumerate((("y", "x"), ("x", "y"))) for lage, lo, hi in hv[i]]
    return bool(avstand) and min(avstand) > UTTAG_FRITT_MM


UTTAG_VAGGLUCKA_PAPPER = 2.0   # mm på papperet mellan uttagets ryggstreck och väggen; samma värde som i index.html
UTTAG_VAGGLANGD = 800
UTTAG_RUMSKANT_MM = 100          # så nära ett rums kontur ska en linje ligga för att räknas som rummets vägg          # mm: kortare linjer i underlaget räknas inte som vägg


def rikta_mot_vagg(pl, ids, figurer):
    """Samma regel som uttagMotVagg i index.html, för den som placerar utan musen (skript, AI): varje nämnt väggmonterat objekt
    flyttas vinkelrätt till fast avstånd från närmaste vägg och vrids med ryggen mot den. Returnerar (riktade id, övriga id)."""
    H, V = [], []
    for f in figurer:
        p = f.get("p") or []
        for i in range(len(p) if f.get("c") and len(p) > 2 else len(p) - 1):
            a, b = p[i], p[(i + 1) % len(p)]
            dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
            if dy < .5 and dx >= UTTAG_VAGGLANGD:
                H.append((a[1], min(a[0], b[0]), max(a[0], b[0])))
            elif dx < .5 and dy >= UTTAG_VAGGLANGD:
                V.append((a[0], min(a[1], b[1]), max(a[1], b[1])))
    # Ritade rums väggar går före andra långa linjer i underlaget (trappsteg, inredning)
    rum = [(min(k[0], k[2]), min(k[1], k[3]), max(k[0], k[2]), max(k[1], k[3]))
           for r in (pl.get("meta") or {}).get("rum") or [] for k in [r.get("kontur") or []] if len(k) == 4]

    def rumsvagg(kand, x, y):
        _, c, wx, wy = kand
        if wy:
            return any(x0 <= x <= x1 and min(abs(c - y0), abs(c - y1)) <= UTTAG_RUMSKANT_MM for x0, y0, x1, y1 in rum)
        return any(y0 <= y <= y1 and min(abs(c - x0), abs(c - x1)) <= UTTAG_RUMSKANT_MM for x0, y0, x1, y1 in rum)
    s = float(pl.get("ritningsskala", CFG["ritningsskala"]))
    karta, klara = _symbolkarta(), []
    for o in pl.get("objekt", []):
        if o.get("id") not in ids or not (karta.get(o.get("typ")) or {}).get("mot_vagg") or o.get("pts") or o.get("last"):
            continue
        lucka = o["luft_mm"] if isinstance(o.get("luft_mm"), (int, float)) else UTTAG_VAGGLUCKA_PAPPER * s
        D = UTTAG_RYGG_PAPPER * s + lucka
        x, y = o["x"], o["y"]
        kand = [(abs(y - c), c, 0, 1 if c > y else -1) for c, lo, hi in H if lo <= x <= hi]
        kand += [(abs(x - c), c, 1 if c > x else -1, 0) for c, lo, hi in V if lo <= y <= hi]
        kand = [k for k in kand if k[0] <= D + 3 * s]
        if not kand:
            continue
        pa_plats = [k for k in kand if abs(k[0] - D) < 1.5]      # sitter redan på rätt avstånd från en vägg: behåll den
        _, c, wx, wy = min(pa_plats, key=lambda k: abs(k[0] - D)) if pa_plats else min([k for k in kand if rumsvagg(k, x, y)] or kand)
        if wy:
            o["y"] = c - wy * D
        else:
            o["x"] = c - wx * D
        o["rot"] = round(math.degrees(math.atan2(wx, -wy))) % 360
        klara.append(o["id"])
    return klara, [i for i in ids if i not in klara]


def granskningspunkter(pl):
    """Panelen
    Lösa trådar tänder upp platsen och flyttar vyn dit. En ruta ger en ram runt zonen, en plats en ring, och objekt ringar in de objekten.
     Fältet rubrik (valfritt, kort) står vid id:t på ritningen. Fråga-punkterna
    ligger före åtgärdat-punkterna i Lösa trådar. Punkterna ritas aldrig på ritningarna och följer inte med i PDF, DXF eller IFC."""
    ids = {o["id"]: o for o in pl.get("objekt", []) if o.get("id")}
    ut, atgardat = [], []
    for g in (pl.get("meta") or {}).get("granskning") or []:
        status = str(g.get("status") or "").strip().lower()
        if status in ("löst", "klar", "lost"):
            continue
        platser = []
        r = g.get("ruta")
        if isinstance(r, (list, tuple)) and len(r) == 4:
            x0, y0, x1, y1 = (float(v) for v in r)
            platser.append({"id": g.get("id"), "typ": "granskning", "x": (x0 + x1) / 2.0, "y": (y0 + y1) / 2.0,
                            "pts": [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]})
        if _ar_punkt(g.get("plats")):
            platser.append({"id": g.get("id"), "typ": "granskning", "x": float(g["plats"][0]), "y": float(g["plats"][1])})
        platser += [_losa_plats(ids[i]) for i in g.get("objekt") or [] if i in ids and _losa_plats(ids[i])["x"] is not None]
        klart = status in ("åtgärdat", "atgardat")
        (atgardat if klart else ut).append({"kategori": "Granskning: åtgärdat" if klart else "Granskning",
                                            "text": f"{g.get('id') or 'GR'}: {str(g.get('text') or '').strip()}", "platser": platser})
    return ut + atgardat


def losa_trad(pl):
    """Det som hänger löst i planen, som [{kategori, text, platser: [{id, typ, x, y}]}] i ordningen kategorierna står nedan. Allt är
    sådant som planen redan visar att det saknas eller inte är avgjort; inget fylls i. 
    Kategorier: Granskning (meta.granskning, granskningspunkter) · Utan grupp · Grupper · Fördelning · Kontroll av enlinjeschemat · Höjd över golv · Kabelstege saknas (bär ett stegförslag) · Anmärkning på objektet."""
    ut = granskningspunkter(pl)
    nya = [o for o in pl.get("objekt", []) if not o.get("bef")]
    for typ in dict.fromkeys(o.get("typ") for o in nya):
        os_ = [o for o in nya if o.get("typ") == typ and not o.get("grupp") and not o.get("dold") and typ not in LOSA_UTAN_GRUPP_UNDANTAG]      # dolda ställföreträdare ritas inte
        ut += _losa_poster("Utan grupp", os_,
                           lambda o: f"{_losa_namn(o)}" + (f" ({_losa_kort(o)})" if _losa_kort(o) else "") + ": ingen grupp",
                           lambda lst: f"{_losa_typnamn(lst[0])}: {len(lst)} st har ingen grupp")
    # 1b. Placering: uttag, brytare och väggarmaturer som står fritt mitt i ett rum
    linjer = _vagglinjer_per_lager()
    ut += _losa_poster("Placering", [o for o in nya if langt_fran_vagg(o, linjer)],
                       lambda o: f"{_losa_namn(o)}: ingen vägg inom {UTTAG_FRITT_MM} mm",
                       lambda lst: f"{len(lst)} väggmonterade objekt har ingen vägg inom {UTTAG_FRITT_MM} mm")
    # 1c. Förslag per rum: grundreglerna för alla rum (SS 437 01 02 7.1) mot det ritade, bara när projektet har meta.rum
    import rumskrav
    for r in rumskrav.rumskrav(pl, rum_post, _symbolkarta()):
        ut.append({"kategori": "Förslag per rum", "text": f"{r['namn']}: {'; '.join(r['brister'])}",
                   "platser": [{"id": r["namn"], "typ": "granskning", "x": (x0 + x1) / 2.0, "y": (y0 + y1) / 2.0,
                                "pts": [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]} for x0, y0, x1, y1 in r["rekt"]]})
    # 1d. Rumsnamn på underlaget utan ritat rum: utan rummet kontrolleras inget där. Uteplats och balkong en rad var, resten i en rad.
    try:
        texter = las_bakgrund().get("texter", []) if BAKGRUND_FIL.exists() else []      # bygg inget underlag härifrån: då ändras dragningens väggar
    except (OSError, ValueError, KeyError):
        texter = []
    saknade = rumskrav.rumsnamn_utan_rum(pl, texter)
    ute = [s for s in saknade if rumskrav.UTE_NAMN.search(s[0])]
    ovriga = [s for s in saknade if s not in ute]
    rader = [([s], f"{s[0]} står på planen men rummet är inte ritat: tryck U så kontrolleras uttag och strömställare") for s in ute]
    if ovriga:
        namn = ", ".join(dict.fromkeys(s[0] for s in ovriga))
        rader.append((ovriga, f"{len(ovriga)} rumsnamn på planen utan ritat rum ({namn[:80]}{'…' if len(namn) > 80 else ''}): tryck U för att rita dem"))
    for lista, text in rader:
        ut.append({"kategori": "Rum inte ritat", "text": text,
                   "platser": [{"id": n, "typ": "granskning", "x": x, "y": y,
                                "pts": [[x - 500, y - 300], [x + 500, y - 300], [x + 500, y + 300], [x - 500, y + 300], [x - 500, y - 300]]}
                               for n, x, y in lista]})
    # 2. Grupper: säkring och kabel ej angivna (samma urval av grupper som varningarna)
    cs = enlinje_pa(pl)
    per_grupp, _ = raknare(pl)
    kolla = {g for g in per_grupp if g} | (set(_gruppnamn(pl)) if cs else set())
    enlinje_grupper = set(_gruppnamn(pl)) if cs else set()
    for g in sorted(kolla, key=_nat):
        info = pl.get("grupper", {}).get(g) or {}
        saknas = []
        if not _styrgrupp(info) and not str(info.get("sakring", "")).strip():
            saknas.append("säkring")
        if g in enlinje_grupper and not info.get("i_centralen") and not str(info.get("kabel", "")).strip():      # som enlinjevarningen: styrgrupper ingår
            saknas.append("kabel")
        if saknas:
            ut.append(_losa_post("Grupper", f"Grupp {g}: {' och '.join(saknas)} ej " + ("angiven" if len(saknas) == 1 else "angivna"),
                                 [o for o in nya if o.get("grupp") == g]))
    # 3. Fördelning: huvudsäkring, AC-kabel och matare som saknas
    if cs:
        flera = len(enlinje_centraler(pl)) > 1
        for c in enlinje_centraler(pl):
            if not _enlinje_huvud(pl, c, flera):
                ut.append(_losa_post("Fördelning", f"{_koppling_namn(c) if c else 'Centralen'}: huvudsäkring ej angiven",
                                     [c] if c else []))
    ids = {o["id"]: o for o in pl.get("objekt", []) if o.get("id")}
    for o in _koppling_objekt(pl):
        if o.get("bef"):
            continue
        m = str(o.get("matas_fran") or "").strip()
        if o["typ"] == "vaxelriktare" and not m:
            ut.append(_losa_post("Fördelning", f"{_koppling_namn(o)}: AC-kabel till ställverk eller central saknas", [o]))
        elif m and m not in ids:
            ut.append(_losa_post("Fördelning", f"{_koppling_namn(o)}: matas från {m}, som inte finns i planen", [o]))
    # 4. Kontrollen av enlinjeschemat
    ut += [_losa_post("Kontroll av enlinjeschemat", t, objekt) for t, objekt in _enlinje_kontroll_poster(pl)] if cs else []
    # 5. Höjd över golv (samma urval som varningen, som bara ges när projektet har ritningsblock)
    if CFG.get("ritningsblock"):
        for typ in dict.fromkeys(o.get("typ") for o in nya):
            if typ in ("text", "moln", "markror", "stallverk") + tuple(KABELLINJER):
                continue
            os_ = [o for o in nya if o.get("typ") == typ and hojd_av(pl, o) is None]
            ut += _losa_poster("Höjd över golv", os_, lambda o: f"{_losa_namn(o)}: höjd över golv saknas",
                               lambda lst: f"{_losa_typnamn(lst[0])}: höjd över golv saknas för {len(lst)} st")
    # 5b. Matarkablar över varandra där ingen kabelstege finns: fyndet bär ett stegförslag som sidan kan lägga in (kabelstege_kompis)
    try:
        for r in kabelstege_kompis(pl):
            p = _losa_post("Kabelstege saknas", kabelstege_kompis_text(r, pl), [])
            p["platser"] = [{"id": None, "typ": "kabelstege", "x": r["pts"][0][0], "y": r["pts"][0][1], "pts": r["pts"]}]
            p["forslag"] = r["forslag"]
            ut.append(p)
    except Exception as e:
        ut.append(_losa_post("Kabelstege saknas", f"Kontrollen av kabelstegar gick inte att räkna ({type(e).__name__}: {e})", []))
    # 6. Anmärkningar på objekten som själva säger att något inte är avgjort; texten återges som den står
    for o in nya:
        if _LOSA_OBESLUTAT.search(str(o.get("anm") or "")):
            ut.append(_losa_post("Anmärkning på objektet", f"{_losa_namn(o)}: {str(o['anm']).strip()}", [o]))
    sedda = {}
    for p in ut:          # nyckeln skiljer fynd åt när listan ritas om; två objekt utan id kan ha samma text
        n = f"{p['kategori']}|{p['text']}"
        sedda[n] = sedda.get(n, 0) + 1
        p["nyckel"] = n if sedda[n] == 1 else f"{n}|{sedda[n]}"
    return ut


def oversikt_data(pl):
    """Underlag till översikten (oversikt.sida): fördelningsobjekten i planen, vem som matar vem, och vilka blad som finns.
    Enlinjeschemat är ett schema per central, undercentral och ställverk, alla i samma PDF; antalet står i rutan."""
    import stallverk
    fa = stallverk_fotavtryck(pl)
    reg = {x["id"]: x for x in handlingsregister(pl)}
    noder = []
    for o in _koppling_objekt(pl):
        symnamn = {s["id"]: s["namn"] for s in symboler()}.get(o["typ"], o["typ"])
        rad2 = o.get("id") or "utan id"
        if o["typ"] == "stallverk":
            rad2 += (f" · {stallverk.mm(fa['bredd'])} × {stallverk.mm(fa['djup'])} mm, {len(fa['sektioner'])} sektioner"
                     if fa else " · mått ej angivna")
        b = "stallverk" if o["typ"] == "stallverk" else None if o["typ"] == "vaxelriktare" else "enlinje"
        noder.append({"id": o.get("id"), "namn": symnamn, "rad2": rad2, "bef": bool(o.get("bef")),
                      "blad": b if b in reg and not reg[b]["av"] else None})
    kanter = [(str(o["matas_fran"]).strip(), o["id"]) for o in _koppling_objekt(pl) if o.get("id") and str(o.get("matas_fran") or "").strip()]
    blad = {k: _blad_vy(reg[k]) for k in NODBLAD if k in reg and not reg[k]['av']}
    handlingar = handlingar_data(pl, list(reg.values()))
    blad.update(handlingar)
    return {"projekt": CFG.get("projekt_rad") or CFG["namn"], "noder": noder, "kanter": kanter, "blad": blad,
            "handlingar": list(handlingar), "anmarkningar": [x for x in koppling_varningar(pl)]}


def armaturforteckning_fil():
    """Sökvägen till armaturförteckningens Word-fil (CFG['armaturforteckning']), eller None när projektet inte anger någon."""
    p = str(CFG.get("armaturforteckning") or "").strip()
    return Path(p) if p else None


def handlingsforteckning_fil():
    """Sökvägen till handlingsförteckningens Word-fil (CFG['handlingsforteckning']), eller None när projektet inte anger någon."""
    p = str(CFG.get("handlingsforteckning") or "").strip()
    return Path(p) if p else None


def _wordfil_status(f):
    """(anm, finns) för en Word-fil som är en handling: ändringsdatum när den finns, annars att den inte gör det."""
    try:
        return f"Word-fil, ändrad {datetime.datetime.fromtimestamp(f.stat().st_mtime).strftime('%Y-%m-%d')}", True
    except OSError:
        return f"Word-filen finns inte: {f.name}", False


DOKUMENTNAMN = {
    "handlingsforteckning": "Handlingsförteckning",
    "armaturforteckning": "Armaturförteckning",
    "enlinje": "Enlinjeschema",
    "kabellista": "Kabellista",
    "stallverk": "Centralritning",
    "ljusberakning": "Ljusberäkning",
    HUVUDLEDNING: "Huvudledningsschema",
    "plan": "Planritning",
    FORKLARINGAR: "Förklaringar",
}
HANDLING_SEKTIONER = ("Beskrivning", "Bilagor", "Ritningar")
STATUS_I_TABELL = {"Preliminär": "Prel.", "För granskning": "GH"}                          # meta.status → kolumnen Status; annat värde skrivs som det står
NODBLAD = ("enlinje", "stallverk")                                 # bilagor som i översikten hänger på ett fördelningsobjekt


def _bilagor(pl):
    """Bilagorna projektet kan ha, i förteckningens ordning. Varje del vet själv om den skrivs just nu och vad som saknas:
    {id, namn, url, finns, anm}; fil=True är en Word-fil som öppnas i Word via /api/oppna, inte en PDF som servern ritar."""
    ut = []
    f = armaturforteckning_fil()
    if f is not None:
        anm, finns = _wordfil_status(f)
        ut.append({"id": "armaturforteckning", "namn": DOKUMENTNAMN["armaturforteckning"], "url": "", "finns": finns, "anm": anm, "fil": True})
    en = enlinje_pa(pl)
    n = len(enlinje_centraler(pl)) if en else 0
    ut.append({"id": "enlinje", "namn": DOKUMENTNAMN["enlinje"], "url": "/blad/enlinje.pdf", "finns": en,
               "anm": ((f"ett schema per central och ställverk, {n} i samma PDF" if n > 1 else "ett schema") if en
                       else "skrivs inte: inga grupper")})
    rader = kabellista(pl)
    ut.append({"id": "kabellista", "namn": DOKUMENTNAMN["kabellista"], "url": "/blad/kabellista.pdf", "finns": bool(rader),
               "anm": f"{len(rader)} rader" if rader else "skrivs inte: inga grupper"})
    stv = stallverk_pa(pl)
    ut.append({"id": "stallverk", "namn": DOKUMENTNAMN["stallverk"], "url": "/blad/stallverk.pdf", "finns": stv,
               "anm": "" if stv else "skrivs inte: inga sektioner"})
    if CFG.get("origo") == "listen_vaggar" or CFG.get("rumsmodell"):
        s = rad_status(pl)
        if s["resultat"]:
            anm = ("reflexberäkningen gäller planen som den är nu" if s["aktuell"]
                   else "reflexberäkningen gäller inte planen som den är nu: placeringen eller underlaget har ändrats sedan körningen")
        else:
            anm = "skrivs inte: reflexberäkningen är inte körd sedan OpenElplan startades (Ljus i OpenElplan)"
        ut.append({"id": "ljusberakning", "namn": DOKUMENTNAMN["ljusberakning"], "url": "/blad/ljusberakning.pdf", "finns": bool(s["resultat"]), "anm": anm})
    return [{**b, "sektion": "Bilagor"} for b in ut]


def _ritningar(pl):
    """Ritningarna: en per blad som har eget innehåll (OpenElplan skriver dem i samma PDF), förklaringsritningen när förklaringarna är
    samlade, och för ett projekt utan bladindelning en planritning. Numret är det namnrutan skriver (ritningsnr_for); skalan är
    ritningens, benämningen bladets namn och planens (ram_rader, sista raden)."""
    skala = f"1:{float(CFG.get('ritningsskala') or CFG['skala_ark']):g}"
    plan = str((CFG.get("ram_rader") or [""])[-1]).lower()

    def post(id, namn, nr):
        return {"id": id, "sektion": "Ritningar", "namn": namn.strip(), "nr": nr, "skala": skala, "url": "", "finns": True,
                "anm": nr or "saknar ritningsnummer"}

    hl_nr, hl_pa = ritningsnr_for(pl, HUVUDLEDNING), huvudledning_pa(pl)
    hl = {"id": HUVUDLEDNING, "sektion": "Ritningar", "namn": DOKUMENTNAMN[HUVUDLEDNING], "nr": hl_nr, "skala": "", "url": "/blad/huvudledning.pdf",
          "finns": hl_pa, "anm": (hl_nr or "saknar ritningsnummer") if hl_pa else (f"ritas utanför OpenElplan: {CFG['huvudledning_extern']}" if str(CFG.get("huvudledning_extern") or "").strip()
                                                            else "skrivs inte: ingen matning angiven (Matas från på en central eller ett ställverk)")}
    if CFG.get("ram") != "ruta":
        return [post("plan", DOKUMENTNAMN["plan"], ritningsnr_for(pl, None)), hl]
    ut = []
    for b in BLAD:
        if not blad_har_innehall(pl, b):
            continue
        namn = f"{BLAD[b]['namn'].capitalize()} {plan}"
        dp = delplaner_cfg()
        bak = _delplan_bakgrund() if dp else None
        delar = delplaner_i_leverans(pl, bak, b) if bak else []
        if not delar or dp.get("helblad"):
            ut.append(post(b, namn, ritningsnr_for(pl, b)))
        if not delar:
            continue
        for d, nr in delar:
            ut.append({**post(f"{b}_del{d['i']}", f"{namn}, del {d['i']}" if dp.get("helblad") else namn, nr), "skala": f"1:{float(dp['skala']):g}"})
    ut.append(hl)
    if forklaringar_separat() or (delplaner_cfg() or {}).get("forklaringar_separat"):
        ut.append({**post(FORKLARINGAR, f"{DOKUMENTNAMN[FORKLARINGAR]} {plan}", ritningsnr_for(pl, FORKLARINGAR)), "skala": ""})      # en teckenförklaring har ingen skala (namnrutan skriver pappersstorleken)
    return ut


def handlingsregister(pl):
    """Alla projektets handlingar som en lista, bilagor före ritningar och egna rader sist i sin sektion. Fält: id, sektion, nr,
    namn, skala, status, datum (det namnrutan skriver), url, finns, anm; extra=True för en egen rad; av=True när handlingen
    tagits bort (meta.handlingar.av); med=True när den ingår i förteckningen (finns och inte borttagen); lopnr och nr 'Bilaga N'
    för de bilagor som ingår (numret räknas bland dem som ingår, i ordning, så förteckningen aldrig har hål)."""
    m = pl.get("meta") or {}
    h = m.get("handlingar") or {}
    ut = _bilagor(pl) + _ritningar(pl)
    for i, x in enumerate(h.get("extra") or []):
        if str(x.get("namn", "")).strip():
            ut.append({"id": f"extra{i}", "extra": True, "sektion": x["sektion"] if x.get("sektion") in HANDLING_SEKTIONER else "Bilagor",
                       "nr": str(x.get("nr", "")).strip(), "namn": str(x["namn"]).strip(), "skala": str(x.get("skala", "")).strip(),
                       "url": "", "finns": True, "anm": "", "fore": bool(x.get("fore"))})
    # stabil: ordningen inom sektionen består; en egen rad med "fore": true står först i sin sektion (plan 1 före plan 2, 2026-12-11)
    ut.sort(key=lambda x: (HANDLING_SEKTIONER.index(x["sektion"]), 0 if x.get("fore") else 1))
    status = m.get("status") or "Preliminär"
    status, datum, lopnr = STATUS_I_TABELL.get(status, status), ritningsdatum(pl), 0
    for x in ut:
        x["av"] = x["id"] in (h.get("av") or [])
        x["med"] = x["finns"] and not x["av"]
        x.setdefault("nr", "")
        x.setdefault("skala", "")
        x["status"], x["datum"] = status, datum
        if x["sektion"] == "Bilagor" and x["med"] and not x["nr"]:
            lopnr += 1
            x["lopnr"], x["nr"] = lopnr, f"Bilaga {lopnr}"
        x["leveransnamn"] = f"{x['nr']} {x['namn']}".strip()      # filnamnet i 6 Leverans, utan ändelse (regeln överst i avsnittet)
    return ut


def bilaga_nr(pl, id):
    """Bilagenumret (bara siffran) som handlingsförteckningen ger bilagan, för skrivning på bilagan själv; tomt när den inte ingår."""
    return next((str(x["lopnr"]) for x in handlingsregister(pl) if x["id"] == id and x.get("lopnr")), "")


@med_berakningsminne
def skriv_handlingsforteckning(pl, reg=None):
    """Fyller handlingsförteckningens tabell (Word, CFG['handlingsforteckning']) ur registret: det som ingår, med datum och status
    som namnrutan. Returnerar filens sökväg, eller None när projektet inte anger någon fil. Vägrar med ValueError, utan att
    röra filen, när den är öppen i Word eller har rader OpenElplan inte skapar (handlingsforteckning.Vagrad). En ritning utan nummer
    får tomt Handlingsnr; den varnar varningar() redan för."""
    fil = CFG.get("handlingsforteckning")
    if not fil:
        return None
    import handlingsforteckning
    reg = reg if reg is not None else handlingsregister(pl)
    rader = [x for x in reg if x["med"]]
    handlingsforteckning.skriv(fil, rader, [v for x in reg for v in (x["nr"], x["namn"])], ritningsdatum(pl))
    return Path(fil)


def _blad_vy(x):
    """Registerposten som översikten läser den: {namn, url, finns, anm} och fil=True för en Word-fil."""
    return {k: x[k] for k in ("namn", "url", "finns", "anm", "fil") if k in x}


def handlingar_data(pl, reg=None):
    """Handlingarna för hela projektet som översikten ritar: registrets poster som inte tagits bort och inte hänger på ett
    fördelningsobjekt (NODBLAD), med handlingsförteckningen först när projektet anger en Word-fil för den (den är tabellen handlingarna
    skrivs in i, alltså inte en rad i registret, men en handling i projektet). Samma form som blad i oversikt_data."""
    ut = {}
    f = handlingsforteckning_fil()
    if f is not None:
        anm, finns = _wordfil_status(f)
        ut["handlingsforteckning"] = {"namn": DOKUMENTNAMN["handlingsforteckning"], "url": "", "finns": finns, "anm": anm, "fil": True}
    ut.update({x["id"]: _blad_vy(x) for x in (reg if reg is not None else handlingsregister(pl)) if not x["av"] and x["id"] not in NODBLAD})
    return ut


def oversikt_sida(pl):
    import oversikt
    return oversikt.sida(oversikt_data(pl))


EGENKONTROLL_MASTER = HERE / "egenkontroll_master.md"
_EK_LAS = threading.Lock()      # servern kör flera förfrågningar samtidigt: två snabba klick får inte läsa samma fil och tappa varandras rad


def egenkontroll_fil():
    """UPPDRAG.md som listan bor i (CFG['uppdrag_md']), eller None när projektet inte anger någon."""
    p = str(CFG.get("uppdrag_md") or "").strip()
    return Path(p) if p else None


def _ek_las():
    f = egenkontroll_fil()
    if f is None:
        raise ValueError("Projektet anger ingen UPPDRAG.md att läsa egenkontrollen ur (uppdrag_md i projektfilen)")
    if not f.exists():
        raise ValueError(f"UPPDRAG.md finns inte: {f}")
    with open(f, encoding="utf-8", newline="") as fh:       # newline="": radslutstecknen bevaras som de står
        return f, fh.read()


def _ek_skriv(f, text):
    tmp = f.with_name(f.name + ".elplan_tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    os.replace(tmp, f)


def _ek_datum(sokvag):
    try:
        return datetime.datetime.fromtimestamp(Path(sokvag).stat().st_mtime).strftime("%Y-%m-%d")
    except OSError:
        return ""


def _ek_reg(pl, kx):
    if "reg" not in kx:
        kx["reg"] = handlingsregister(pl)
    return kx["reg"]


def _ek_av(par, vad, max_namn=6):
    """"""
    if not par:
        return None
    saknas = [n for n, v in par if not str(v).strip()]
    ut = f"{vad} angiven för {len(par) - len(saknas)} av {len(par)}"
    if saknas:
        ut += "; saknas för " + ", ".join(saknas[:max_namn]) + (f" och {len(saknas) - max_namn} till" if len(saknas) > max_namn else "")
    return ut


def _ek_centraler(pl, k):
    """[(namn, värde)] för egenskapen k på varje central och ställverk med enlinjeschema (samma regel som enlinjeschemat för en ensam central)."""
    cs = enlinje_centraler(pl)
    flera = len(cs) > 1
    e = (pl.get("meta") or {}).get("enlinje") or {}
    return [(_koppling_namn(c) if c else "Centralen", _central_egenskap(c, k) or ("" if flera else str(e.get(k, "")).strip())) for c in cs]


def _ek_hf(pl, kx):
    reg = [x for x in _ek_reg(pl, kx) if x["med"]]
    f = str(CFG.get("handlingsforteckning") or "").strip()
    fil = "projektet anger ingen Word-fil" if not f else (f"{Path(f).name} ändrad {_ek_datum(f)}" if Path(f).exists() else f"{Path(f).name} finns inte")
    return (f"{len(reg)} handlingar ingår i registret ({sum(1 for x in reg if x['sektion'] == 'Bilagor')} bilagor, "
            f"{sum(1 for x in reg if x['sektion'] == 'Ritningar')} ritningar). Word-filen: {fil}")


def _ek_rf(pl, kx):
    rit = [x for x in _ek_reg(pl, kx) if x["sektion"] == "Ritningar" and x["med"]]
    saknar = [x["namn"] for x in rit if not x["nr"]]
    return f"{len(rit)} ritningar i registret" + (f"; ritningsnummer saknas för {', '.join(saknar)}" if saknar else "; alla har ritningsnummer")


def _ek_arm_fil(pl, kx):
    f = armaturforteckning_fil()
    if f is None:
        return "Projektet anger ingen armaturförteckning"
    return f"{f.name} ändrad {_ek_datum(f)}" if f.exists() else f"{f.name} finns inte"


def _ek_enlinje(pl, kx):
    if not enlinje_pa(pl):
        return "Enlinjeschemat skrivs inte: inga grupper"
    cs = enlinje_centraler(pl)
    return f"Enlinjeschema skrivs för {len(cs)} " + ("central" if len(cs) == 1 else "centraler och ställverk") + ": " + ", ".join(_koppling_namn(c) if c else "Centralen" for c in cs)


def _ek_ritningsnr(pl, kx):
    rit = [x for x in _ek_reg(pl, kx) if x["sektion"] == "Ritningar" and x["med"]]
    return "; ".join(f"{x['namn']}: {x['nr'] or 'saknar ritningsnummer'}" for x in rit) if rit else None


def _ek_stampel(pl, kx):
    m = pl.get("meta") or {}
    logo = bestallare_logo()
    return (f"Namnrutan skriver datum {ritningsdatum(pl)} ({'stämpeldatum' if stampeldatum(pl) else 'dagens vid export'}), status {m.get('status') or 'Preliminär'}, "
            f"revision {str(m.get('revision', '')).strip() or 'ej angiven'}, ritad av {m.get('ritad_av') or 'ej angiven'}, "
            f"beställare {CFG.get('bestallare') or 'ej angiven'}, logotyp {Path(str(logo)).name if logo else 'ingen'}")


def _ek_skala(pl, kx):
    rit = [x for x in _ek_reg(pl, kx) if x["sektion"] == "Ritningar" and x["med"]]
    return ("Skala per ritning i registret: " + "; ".join(f"{x['namn']} {x['skala'] or 'ingen skala angiven'}" for x in rit)) if rit else None


def _ek_norrpil(pl, kx):
    n = CFG.get("norr_grader")
    return ("Inställt för planritningarna: norrpil " + (f"{float(n):g}".replace(".", ",") + "°" if n is not None else "ej inställd")
            + ", skalstock " + ("på" if CFG.get("skalstock") else "av"))


def _ek_ledningssystem(pl, kx):
    ls = str(((pl.get("meta") or {}).get("enlinje") or {}).get("ledningssystem", "")).strip()
    return f"Ledningssystem: {ls or 'ej angivet'}"


def _ek_armaturer(pl):
    lit = CFG.get("littera") or {}
    namn = {x["id"]: x["namn"] for x in symboler()}
    per = {}
    for o in pl.get("objekt", []):
        if o.get("typ") in lit and not o.get("bef"):
            per[o["typ"]] = per.get(o["typ"], 0) + 1
    return per, namn


def _ek_arm_forteckning(pl, kx):
    per, namn = _ek_armaturer(pl)
    f = armaturforteckning_fil()
    forteckning = (f"förteckningens Word-fil ändrad {_ek_datum(f)}" if f is not None and f.exists() else "förteckningens Word-fil saknas")
    try:
        plan = f"placeringen ändrad {datetime.datetime.fromtimestamp(PLACERING_FIL.stat().st_mtime).strftime('%Y-%m-%d')}"
    except OSError:
        plan = "placeringsfilen saknas"
    return f"{sum(per.values())} armaturer i planen ({', '.join(f'{namn.get(t, t)} {n} st' for t, n in per.items()) or 'inga'}); {forteckning}; {plan}"


def _ek_varden(par, vad):
    """"""
    return f"{vad}: " + ", ".join(f"{n} {str(v).strip() or 'ej angiven'}" for n, v in par) if par else None


def _ek_littera(pl, kx):
    per, namn = _ek_armaturer(pl)
    ny = {}
    for o in pl.get("objekt", []):
        if o.get("typ") in per and not o.get("bef"):
            k = littera_nyckel(o)
            ny[k] = ny.get(k, 0) + 1
    return ("Littera per typ i planen: " + ", ".join(f"{namn.get(k.split('@')[0], k)} {littera_for(pl, k)} ({n} st)" for k, n in ny.items())) if per else None


def _ek_huvud_schema(pl, kx):
    if not huvudledning_pa(pl):
        return "Huvudledningsschemat skrivs inte: ingen matning angiven (Matas från)"
    d = huvudledning_data(pl)
    n = d["noder"]
    return (f"Huvudledningsschema skrivs: {len(n)} rutor, {sum(1 for x in n if x['fran'])} ledningar; ritningsnummer {d['ritningsnr'] or 'saknas'}")


def _ek_huvud_beteckning(pl, kx):
    if not huvudledning_pa(pl):
        return None
    return _ek_av([(o["id"], _central_egenskap(o, "beteckning")) for o in _huvudledning_objekt(pl) if o["typ"] in FORDELNINGSTYPER], "Beteckning")


def _ek_huvud_kabel(pl, kx):
    if not huvudledning_pa(pl):
        return None
    return _ek_av([(n["id"], n["kabel"]) for n in huvudledning_data(pl)["noder"] if n["fran"]], "Kabel")


# (avsnitt, början av punktens text i mastern, funktion(pl, kx) → faktaraden eller None). Bara det OpenElplan själv håller uppgiften om.
EGENKONTROLL_FAKTA = [
    ("C.2", "Handlingsförteckning framtagen", _ek_hf),
    ("C.2", "Ritningsförteckning framtagen", _ek_rf),
    ("C.2", "Bilaga Armaturförteckning", _ek_arm_fil),
    ("C.2", "Bilaga Enlinjeschema", _ek_enlinje),
    ("C.3", "Modellfiler/ritningsnummer", _ek_ritningsnr),
    ("G.1", "Modellfiler/ritningsnummer", _ek_ritningsnr),
    ("C.3", "Stämplar ifyll", _ek_stampel),
    ("G.1", "Stämplar ifyll", _ek_stampel),
    ("C.3", "Rätt skala angiven", _ek_skala),
    ("C.3", "Orienteringsfigur, norrpil", _ek_norrpil),
    ("D.2", "Typ av kraftsystem", _ek_ledningssystem),
    ("D.3", "Littrering på samtliga armaturer", _ek_littera),
    ("D.3", "Samtliga armaturer redovisade i armaturförteckning", _ek_arm_forteckning),
    ("G.2", "Schema upprättad", _ek_huvud_schema),
    ("G.2", "Centralbeteckningar", _ek_huvud_beteckning),
    ("G.2", "Ledningstyper/area redovisade", _ek_huvud_kabel),
    ("G.3", "Centralscheman upprättade", _ek_enlinje),
    ("G.3", "Brytarkapacitet", lambda pl, kx: _ek_av(_ek_centraler(pl, "ik"), "Max kortslutningsström")),
    ("G.3", "Kapslingsklass på centraler", lambda pl, kx: _ek_av(_ek_centraler(pl, "kapsling"), "Kapsling")),
    ("G.3", "IP-klass central", lambda pl, kx: _ek_varden(_ek_centraler(pl, "kapsling"), "Kapsling")),
]


def egenkontroll_fakta(pl, punkter):
    """En faktarad som inte går att räkna ut ger
    en rad som säger det, aldrig ett tyst bortfall."""
    kx = {}
    for p in punkter:
        p["fakta"] = ""
        for avsnitt, borjan, fn in EGENKONTROLL_FAKTA:
            if p["avsnitt"] == avsnitt and p["text"].startswith(borjan):
                try:
                    p["fakta"] = fn(pl, kx) or ""
                except Exception as e:      # noqa: BLE001
                    p["fakta"] = f"Faktaraden kunde inte beräknas ({type(e).__name__}: {e})"
                break
    return punkter


def egenkontroll_data(pl):
    """Underlag till egenkontrollsidan: punkterna ur UPPDRAG.md §3 med faktarader ur planen, räkningen och filens namn.
    fel är en förklaring när listan inte går att läsa; tom: True när §3 saknar punkter (listan kan skapas ur mastern)."""
    import egenkontroll
    ut = {"projekt": CFG.get("projekt_rad") or CFG.get("namn", ""), "fil": str(egenkontroll_fil() or ""), "fel": "", "tom": False, "punkter": [],
          "pdf": "", "pdf_datum": ""}
    if CFG.get("egenkontroll_pdf") and Path(str(CFG["egenkontroll_pdf"])).exists():
        ut["pdf"], ut["pdf_datum"] = Path(str(CFG["egenkontroll_pdf"])).name, _ek_datum(CFG["egenkontroll_pdf"])
    try:
        _, md = _ek_las()
    except ValueError as e:
        ut["fel"] = str(e)
        return ut
    lista = egenkontroll.las_lista(md)
    ut["tom"] = not lista
    for p in lista:
        p.pop("rad", None)
        p.pop("_tags", None)
    ut["punkter"] = egenkontroll_fakta(pl, lista)
    ut["sammanfattning"] = egenkontroll.sammanfatt(lista)
    ut["antal_fakta"] = sum(1 for p in lista if p["fakta"])
    return ut


def egenkontroll_satt(nyckel=None, lage="oppen", avsnitt=None, datum=None):
    """Skriver en punkts läge (oppen, klar, et) i UPPDRAG.md, eller ett helt avsnitts (avsnitt=, lage et eller oppen). Bara den eller de raderna
    ändras. Returnerar antalet rader som ändrades."""
    import egenkontroll
    with _EK_LAS:
        f, md = _ek_las()
        if avsnitt:
            ny, n = egenkontroll.satt_avsnitt(md, avsnitt, lage)
        else:
            try:
                ny, n = egenkontroll.satt_lage(md, nyckel, lage, datum or datetime.date.today().isoformat()), 1
            except KeyError:
                raise ValueError("Punkten finns inte i UPPDRAG.md §3 (listan ändrades sedan sidan lästes: uppdatera)") from None
        if ny != md:
            _ek_skriv(f, ny)
        return n


def egenkontroll_skapa():
    """Fyller §3 i UPPDRAG.md ur mastern när listan är tom. Returnerar antalet punkter som lades till (0 när listan redan finns)."""
    import egenkontroll
    with _EK_LAS:
        f, md = _ek_las()
        ny, n = egenkontroll.skapa_lista(md, EGENKONTROLL_MASTER.read_text(encoding="utf-8"), datetime.date.today().isoformat())
        if n:
            _ek_skriv(f, ny)
        return n


def egenkontroll_pdf(pl, mal=None):
    """Egenkontrollen som PDF att signera, en fil med fast namn (CFG['egenkontroll_pdf']) som skrivs över. Prov anger ALLTID mal=."""
    import egenkontroll
    mal = mal or (Path(str(CFG["egenkontroll_pdf"])) if CFG.get("egenkontroll_pdf") else None)
    if mal is None:
        raise ValueError("Projektet anger ingen fil för egenkontroll-PDF:en (egenkontroll_pdf i projektfilen)")
    d = egenkontroll_data(pl)
    if d["fel"]:
        raise ValueError(d["fel"])
    if d["tom"]:
        raise ValueError("Listan i UPPDRAG.md §3 är tom: skapa den först")
    return egenkontroll.rita_pdf({"projekt": d["projekt"], "projektnr": CFG.get("projektnr", ""), "datum": datetime.date.today().isoformat(),
                                  "signerar": (pl.get("meta") or {}).get("ritad_av", ""), "punkter": d["punkter"]}, mal)


RESERVERAT = (
    ("underlag_3d", "3D-underlag", "Modell eller punktmoln från beställaren som planen ska läggas mot."),
    ("ifc_fil", "IFC-fil", "Elplanens objekt som IFC för samgranskning. "),
)


def krav_fil():
    """krav.json som projektet läser sina krav ur (CFG['krav_fil']), eller None när projektet inte anger någon."""
    p = str(CFG.get("krav_fil") or "").strip()
    return Path(p) if p else None


def _krav_las_och_lagg():
    """(kravfilen, regelfilen med kravfilen lagd ovanpå, rapporten). ValueError när kravfilen inte går att läsa eller ett avslag saknar regel."""
    import krav
    d = krav.las(krav_fil(), CFG.get("handlingsmapp"))
    regler = json.loads((HERE / "rumsregler.json").read_text(encoding="utf-8"))
    return d, regler, krav.lagg_pa(regler, d)


def krav_per_regel():
    """{regel-id: {avslagen: beslutstext eller '', krav: [{id, kalla, lage, citat}]}} till Vald-panelen. Tomt när projektet saknar kravfil
    eller filen inte går att läsa (felet visas på kravsidan, aldrig i panelen)."""
    if krav_fil() is None:
        return {}
    try:
        d, _regler, rap = _krav_las_och_lagg()
    except (ValueError, OSError):
        return {}
    ut = {}
    for a in rap["avslag"]:
        ut.setdefault(a["regel"], {"avslagen": "", "krav": []})["avslagen"] = a["beslut"]
    for k in rap["kundkrav"]:
        ut.setdefault(k["regel"], {"avslagen": "", "krav": []})["krav"].append(
            {"id": k["id"], "kalla": k["kalla"], "lage": k["lage"], "citat": k["citat"]})
    return ut


def krav_data():
    """Underlag till kravsidan: beställarens handlingar (filerna i 33 Underlag), kraven med citatkontroll, avslagen och de reserverade platserna."""
    import krav
    f = krav_fil()
    ut = {"projekt": CFG.get("projekt_rad") or CFG.get("namn", ""), "fil": str(f or ""), "finns": bool(f and f.exists()), "fel": "",
          "handlingsmapp": str(CFG.get("handlingsmapp") or ""), "handlingar": [], "krav": [], "avslag": [], "sammanfattning": {},
          "reserverat": [{"nyckel": n, "namn": namn, "text": text, "satt": str(CFG.get(n) or "")} for n, namn, text in RESERVERAT]}
    if f is None:
        ut["fel"] = "Projektet anger ingen kravfil (krav_fil i projektfilen)"
        return ut
    try:
        d, _regler, rap = _krav_las_och_lagg()
    except (ValueError, OSError) as e:
        ut["fel"] = str(e)
        return ut
    mapp = CFG.get("handlingsmapp")
    lage = {k["id"]: k for k in rap["kundkrav"]}
    regelfel = {x["id"]: x["fel"] for x in rap["fel"]}
    for k in d["krav"]:
        kid = str(k.get("id", ""))
        post = lage.get(kid) or {}
        g = k.get("galler") or {}
        fel = list(k["fel"]) or list(regelfel.get(kid, []))
        ut["krav"].append({
            "id": kid, "handling": k.get("handling", ""), "sida": k.get("sida", ""), "avsnitt": k.get("avsnitt", ""), "citat": k.get("citat", ""),
            "amne": k.get("amne", ""), "regel": g.get("regel", ""), "falt": g.get("falt", ""), "varde": g.get("varde"), "lage": post.get("lage", ""),
            "bibliotek_varde": post.get("bibliotek_varde"), "bibliotek_kalla": post.get("bibliotek_kalla", ""), "fel": fel,
            "citatkontroll": "" if fel else krav.kontrollera_citat(k, mapp)})
    for a in d["avslag"]:
        ut["avslag"].append({"regel": a.get("regel", ""), "av": a.get("av", ""), "datum": a.get("datum", ""), "beslut": a.get("beslut", "")})
    ut["handlingar"] = krav.handlingslista(mapp, CFG.get("kallor_md"), d)
    ut["sammanfattning"] = {
        "handlingar": len(ut["handlingar"]), "lasta": sum(1 for h in ut["handlingar"] if h["last"]), "krav": len(ut["krav"]),
        "med_fel": sum(1 for k in ut["krav"] if k["fel"]), "krockar": sum(1 for k in ut["krav"] if k["lage"] == "krock"),
        "avslag": len(ut["avslag"]), "citat_ej_funna": sum(1 for k in ut["krav"] if k["citatkontroll"] == "ej_funnet")}
    return ut


TB_STATE_NAMN = "tb_bygge.json"          # i projektets arbetsmapp: Word-filens ändringstid när OpenElplan byggde den
_TB_LAS = threading.Lock()


def tb_md():
    p = str(CFG.get("tb_md") or "").strip()
    return Path(p) if p else None


def tb_docx():
    p = str(CFG.get("tb_docx") or "").strip()
    return Path(p) if p else None


def _tb_skelett():
    if str(HERE.parent) not in sys.path:      # python -I lägger inte till skriptets mapp
        sys.path.insert(0, str(HERE.parent))
    try:
        import bygg_tb
    except ImportError:
        raise ValueError("TB-bygget (bygg_tb.py) finns inte i den här installationen.")
    return bygg_tb.SKELETT["husbyggnad"]


def _tb_state_fil():
    return Path(str(CFG.get("arbetsmapp") or MODELL)) / TB_STATE_NAMN


def _tb_state():
    try:
        return json.loads(_tb_state_fil().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def tb_status():
    """Läget för TB-knappen: laget = ingen_projektfil | ingen_md | inget_skelett | ingen_mapp | ny | annan_tb | byggd_av_elplan | word_andrad.
    kan = knappen går att trycka (vid word_andrad och annan_tb bara med uttryckligt val). orsak = en mening till panelen."""
    md, dx = tb_md(), tb_docx()
    ut = {"md": str(md or ""), "docx": str(dx or ""), "docx_namn": dx.name if dx else "", "finns_md": bool(md and md.exists()),
          "finns_docx": bool(dx and dx.exists()), "laget": "", "kan": False, "orsak": "", "andra": []}
    if md is None or dx is None:
        ut["laget"], ut["orsak"] = "ingen_projektfil", "Projektet anger ingen TB.md eller Word-fil för TB:n (tb_md, tb_docx i projektfilen)."
    elif not md.exists():
        ut["laget"], ut["orsak"] = "ingen_md", f"Projektet har ingen {md.name}. OpenElplan skapar den inte."
    elif not _tb_skelett().exists():
        ut["laget"], ut["orsak"] = "inget_skelett", f"Word-skelettet finns inte: {_tb_skelett()}"
    elif not dx.parent.is_dir():
        ut["laget"], ut["orsak"] = "ingen_mapp", f"Mappen finns inte: {dx.parent}"
    elif not dx.exists():
        ut["andra"] = sorted(p.name for p in dx.parent.glob("TB_*.docx"))      # en TB som redan ligger där under annat namn
        if ut["andra"]:
            ut["laget"], ut["kan"] = "annan_tb", True
            ut["orsak"] = (f"{dx.parent.name} har redan {', '.join(ut['andra'])}. Knappen skulle skapa {dx.name} bredvid den, och det ska bara finnas en fil "
                           f"per dokument: byt namn på den befintliga till {dx.name} först, eller välj uttryckligt att skapa en ny.")
        else:
            ut["laget"], ut["kan"], ut["orsak"] = "ny", True, f"Skapar {dx.name} i {dx.parent.name} ur {md.name}."
    elif _tb_state().get("docx_mtime_ns") == dx.stat().st_mtime_ns:
        ut["laget"], ut["kan"], ut["orsak"] = "byggd_av_elplan", True, f"{dx.name} är byggd av OpenElplan och orörd sedan dess. Bygger om den ur {md.name}."
    else:
        ut["laget"], ut["kan"] = "word_andrad", True
        ut["orsak"] = (f"{dx.name} har ändrats sedan OpenElplan byggde den, eller har aldrig byggts av OpenElplan. Word är sanningen under arbete: "
                       f"filen skrivs inte över utan ett uttryckligt val.")
    return ut


def tb_bygg(skriv_over=False):
    """Bygger TB:n ur TB.md till Word-filen (bygg_tb.py, husbyggnadsskelettet). Bygger först i en temporär mapp och byter filen först när bygget är
    klart och är en Word-fil; en fil som är öppen i Word lämnas orörd. ValueError med en text till panelen när något hindrar."""
    import subprocess
    import tempfile
    import zipfile
    s = tb_status()
    if s["laget"] in ("ingen_projektfil", "ingen_md", "inget_skelett", "ingen_mapp"):
        raise ValueError(s["orsak"])
    if s["laget"] in ("word_andrad", "annan_tb") and not skriv_over:
        raise ValueError(s["orsak"])
    if not _TB_LAS.acquire(blocking=False):
        raise ValueError("En TB byggs redan.")
    try:
        md, dx = tb_md(), tb_docx()
        with tempfile.TemporaryDirectory() as t:
            ut = Path(t) / "tb.docx"
            try:
                r = subprocess.run([sys.executable, "-X", "utf8", str(HERE.parent / "bygg_tb.py"), str(md), str(ut)],
                                   capture_output=True, text=True, encoding="utf-8", timeout=300)
            except subprocess.TimeoutExpired as e:
                raise ValueError("TB-bygget tog mer än fem minuter och avbröts. Word-filen är orörd.") from e
            if r.returncode != 0 or not ut.exists():
                raise ValueError("TB-bygget misslyckades, Word-filen är orörd: " + ((r.stderr or "").strip() or (r.stdout or "").strip())[-500:])
            try:
                with zipfile.ZipFile(ut) as z:
                    z.getinfo("word/document.xml")
            except (zipfile.BadZipFile, KeyError) as e:
                raise ValueError("TB-bygget gav ingen giltig Word-fil, Word-filen är orörd.") from e
            tmp = dx.with_name(dx.name + ".tmp")
            try:
                shutil.copyfile(ut, tmp)
                os.replace(tmp, dx)
            except PermissionError as e:
                raise ValueError(f"{dx.name} är öppen i Word eller låst. Stäng den och försök igen; filen är orörd.") from e
            except OSError as e:
                raise ValueError(f"{dx.name} gick inte att skriva ({e}); filen är orörd.") from e
            finally:
                try:
                    tmp.unlink()
                except OSError:
                    pass
        try:
            _tb_state_fil().write_text(json.dumps({"docx": dx.name, "docx_mtime_ns": dx.stat().st_mtime_ns,
                                                   "byggd": datetime.datetime.now().isoformat(timespec="seconds")}, indent=1), encoding="utf-8")
        except OSError:
            pass      # utan spåret räknas filen som ändrad i Word vid nästa tryck: det felar åt det säkra hållet
        m1 = re.search(r"Matchade och infogade: (\d+)", r.stdout or "")
        m2 = re.search(r"Ej matchade: (\d+)", r.stdout or "")
        return {"fil": str(dx), "namn": dx.name, "kb": round(dx.stat().st_size / 1024), "matchade": int(m1.group(1)) if m1 else None,
                "ej_matchade": int(m2.group(1)) if m2 else None}
    finally:
        _TB_LAS.release()


def blad_pdf(pl, vilket):
    """Ritar ett blad (enlinje, stallverk, kabellista eller ljusberakning) i en tillfällig mapp och ger tillbaka (pdf_bytes, None),
    eller (None, förklaring) när bladet inte skrivs. Skriver aldrig i projektets mappar: exportera_* anropas alltid med mal=."""
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        mal = Path(t) / "blad.pdf"
        if vilket == "enlinje":
            ut = exportera_enlinje_pdf(pl, mal)
            if ut is None:
                return None, "Enlinjeschemat skrivs inte: planen har inga grupper (eller är avkryssat under Exportera)."
        elif vilket == "stallverk":
            ut = exportera_stallverk(pl, mal)
            if ut is None:
                return None, "Centralritningen skrivs inte: meta.stallverk har inga sektioner. Lägg till sektioner under Ställverk, mått och fack."
            ut = ut[0]
        elif vilket == HUVUDLEDNING:
            ut = exportera_huvudledning_pdf(pl, mal)
            if ut is None:
                return None, "Huvudledningsschemat skrivs inte: ingen central eller växelriktare har angetts matas från något. Ange Matas från (och Matande kabel) på centralerna."
        elif vilket == "kabellista":
            ut = exportera_kabellista_pdf(pl, mal)
            if ut is None:
                return None, "Kabellistan skrivs inte: planen har inga grupper."
        elif vilket == "ljusberakning":
            try:
                ut = rad_pdf(pl, mal)
            except ValueError as e:
                return None, f"Ljusberäkningen skrivs inte: {e}"
        else:
            return None, "Okänt blad."
        return Path(ut).read_bytes(), None


def _materialsidor(doc, pl, PW, PH, marg, pap_namn, s):
    """Materialförteckning som egen sida (fler om raderna inte ryms)."""
    import pymupdf as fitz
    rader = material(pl)
    m = pl.get("meta", {})
    kol_x = [marg, marg + 170, marg + 470, marg + 520, marg + 580]      # kategori, post, antal (högerställt), enhet, anmärkning
    sida = [None]
    y = [0.0]

    def tx(p, t, **kw):
        sida[0].insert_text(p, str(t).replace("–", "-").replace("—", "-"), **kw)

    def ny_sida(forts):
        sida[0] = doc.new_page(width=PW, height=PH)
        tx(fitz.Point(marg, marg + 16), "MATERIALFÖRTECKNING" + (" (forts.)" if forts else ""), fontsize=18, fontname="hebo")
        tx(fitz.Point(marg, marg + 38), CFG.get("projekt_rad") or CFG["namn"], fontsize=10, fontname="helv")
        bl = bestallare_logo()
        if bl:
            sida[0].insert_text(fitz.Point(PW - marg - 200, marg + 6), "BESTÄLLARE", fontsize=5.5, fontname="helv", color=(0.35, 0.35, 0.35))
            _logo_i_ruta(sida[0], bl, fitz.Rect(PW - marg - 200, marg + 10, PW - marg, marg + 10 + 24))
        y[0] = marg + 72
        for i, t in enumerate(("Kategori", "Post", "Antal", "Enhet", "Anmärkning")):
            x = kol_x[i] if i != 2 else kol_x[2] - tbredd(t, "hebo", 9)
            tx(fitz.Point(x, y[0]), t, fontsize=9, fontname="hebo")
        y[0] += 6
        sida[0].draw_line(fitz.Point(marg, y[0]), fitz.Point(PW - marg, y[0]), width=0.6)
        y[0] += 4

    ny_sida(False)
    for r in rader:
        if y[0] > PH - marg - 90:
            ny_sida(True)
        y[0] += 14
        tx(fitz.Point(kol_x[0], y[0]), r["kategori"], fontsize=10, fontname="helv", color=(0.35, 0.35, 0.35))
        tx(fitz.Point(kol_x[1], y[0]), r["post"], fontsize=10, fontname="helv")
        a = _sv(r["antal"])
        tx(fitz.Point(kol_x[2] - tbredd(a, "helv", 10), y[0]), a, fontsize=10, fontname="helv")
        tx(fitz.Point(kol_x[3], y[0]), r["enhet"], fontsize=10, fontname="helv")
        tx(fitz.Point(kol_x[4], y[0]), r["anm"], fontsize=8, fontname="helv", color=(0.35, 0.35, 0.35))
        under = " · ".join(x for x in (" ".join(v for v in (r.get("tillverkare"), r.get("artikelnr")) if v),
                                       f"E {r['e_nr']}" if r.get("e_nr") else "", kodkopplingar.kort(r)) if x)
        if under:
            y[0] += 9
            tx(fitz.Point(kol_x[1], y[0]), under, fontsize=7, fontname="helv", color=(0.35, 0.35, 0.35))
        y[0] += 6
        sida[0].draw_line(fitz.Point(marg, y[0]), fitz.Point(PW - marg, y[0]), width=0.3, color=(0.7, 0.7, 0.7))
    y[0] += 22
    for rad in ("Antal är räknade ur placeringen i ritningen. Längder är mått i plan, utan höjd.",
                "Förteckningen anger inga priser, inga artikelnummer och ingen dimensionering."):
        tx(fitz.Point(marg, y[0]), rad, fontsize=9, fontname="helv", color=(0.35, 0.35, 0.35))
        y[0] += 13
    tx(fitz.Point(marg, PH - marg + 20),
       f"{firma.KORT} - {firma.BYRA}  ·  {m.get('status', 'Preliminär')}  ·  {ritningsdatum(pl) if CFG.get('ritningsblock') else m.get('datum', '')}  ·  {CFG.get('ritning_rad', '')}",
       fontsize=8, fontname="helv", color=(0.4, 0.4, 0.4))


# ----------------------------------------------------------------- nytt underlag (PDF -> projekt)
UPPL_MAPP = "_uppladdat"
_VERT = {}          # uppladdnings-id -> hörnpunkter i PDF-punkter, för snappning vid kalibrering


def _slug(t):
    t = re.sub(r"[^\w\- ]+", "", t, flags=re.UNICODE).strip()
    return re.sub(r"\s+", " ", t)[:60] or "projekt"


def _uppl_sok(uid):
    if not re.fullmatch(r"[0-9a-f]{8}", uid or ""):
        raise ValueError("Okänt underlag")
    p = PROJEKT_ROT / UPPL_MAPP / f"{uid}.pdf"
    if not p.exists():
        raise ValueError("Underlaget finns inte kvar, ladda det igen")
    return p


def _cad():
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    import cad_import
    return cad_import


_CAD = {}           # uppladdnings-id -> [tolkad ritning, val {ej: [lager], enhet}]


def _id_ok(uid):
    return bool(re.fullmatch(r"[0-9a-f]{8}", uid or ""))


def _ar_cad(uid):
    return _id_ok(uid) and (PROJEKT_ROT / UPPL_MAPP / f"{uid}.cad.json").exists()


def _cad_las(uid):
    if uid not in _CAD:
        if not _ar_cad(uid):
            raise ValueError("Underlaget finns inte kvar, ladda det igen")
        rot = PROJEKT_ROT / UPPL_MAPP
        m = json.loads((rot / f"{uid}.cad.json").read_text(encoding="utf-8"))
        vp = rot / f"{uid}.cadval.json"
        val = json.loads(vp.read_text(encoding="utf-8")) if vp.exists() else {"ej": None, "enhet": "auto"}
        if val["ej"] is None:
            val["ej"] = sorted(_cad_ej0(m))
        _CAD[uid] = [m, val]
    return _CAD[uid]


def _cad_ej0(m):
    """Lager som är av som förval (frusna, avstängda, Defpoints). Fönstret räknas ur de övriga."""
    ej0 = {l for l, i in m["lager"].items() if i["av"]}
    return set() if len(ej0) >= len(m["lager"]) else ej0


def _cad_geom(m, val):
    cad = _cad()
    ej0 = _cad_ej0(m)
    faktor, etext = cad.enhetsfaktor(m, val["enhet"], ej0)
    fw = cad.fonster(m, ej0, faktor)
    ps, K, w, h = cad.pseudosida(fw)
    return faktor, etext, fw, ps, K, w, h


def underlag_cad_info(uid):
    m, val = _cad_las(uid)
    faktor, etext, fw, ps, K, w, h = _cad_geom(m, val)
    rot = PROJEKT_ROT / UPPL_MAPP
    nf = rot / f"{uid}.namn"
    return {"id": uid, "typ": "cad", "namn": nf.read_text(encoding="utf-8") if nf.exists() else uid, "sidor": 1,
            "w_pt": w, "h_pt": h, "ps_skala": ps, "K": K, "fonster_mm": [round(v, 1) for v in fw],
            "vektorobjekt": len(m["pl"]), "enhet": val["enhet"], "enhet_text": etext,
            "ej": val["ej"], "hoppade": m.get("hoppade") or {}, "version": m.get("ver"),
            "lager": sorted(({"namn": n, "antal": i["antal"], "av": i["av"]} for n, i in m["lager"].items()),
                            key=lambda a: -a["antal"]),
            "varning": None if m["pl"] else "Ritningen har inga linjer att visa."}


def underlag_cad_satt(uid, ej, enhet):
    """Sparar vilka lager som är avstängda och vilken enhet filen är i; förhandsbilden ritas om."""
    m, val = _cad_las(uid)
    if enhet not in ("auto", "mm", "cm", "m"):
        raise ValueError("Okänd enhet")
    val["ej"] = sorted({str(x) for x in ej if str(x) in m["lager"]})
    val["enhet"] = enhet
    rot = PROJEKT_ROT / UPPL_MAPP
    (rot / f"{uid}.cadval.json").write_text(json.dumps(val, ensure_ascii=False), encoding="utf-8")
    (rot / f"{uid}.cadbild.png").unlink(missing_ok=True)
    return underlag_cad_info(uid)


def underlag_ladda_cad(filnamn, data, typ):
    """Sparar en uppladdad DWG/DXF, gör DWG till DXF (LibreDWG) och läser ritningen. Originalet rörs aldrig."""
    cad = _cad()
    rot = PROJEKT_ROT / UPPL_MAPP
    rot.mkdir(parents=True, exist_ok=True)
    uid = uuid.uuid4().hex[:8]
    orig = rot / f"{uid}.{typ}"
    orig.write_bytes(data)
    (rot / f"{uid}.namn").write_text(filnamn, encoding="utf-8")
    try:
        dxf = orig
        if typ == "dwg":
            dxf = rot / f"{uid}.las.dxf"
            cad.dwg_till_dxf(orig, dxf)
        m = cad.tolka(dxf)
        (rot / f"{uid}.cad.json").write_text(json.dumps(m, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    except Exception:
        for f in rot.glob(f"{uid}.*"):
            f.unlink(missing_ok=True)
        raise
    try:
        return underlag_cad_info(uid)
    except ValueError as e:
        refs = cad.refererade(dxf)
        if not refs:
            raise
        raise ValueError(f"Ritningen visar andra filer som inte följde med: {', '.join(refs)}. Be om dem, eller om en ritning "
                         "där de är inbundna") from e


def _cad_bild(uid, bredd_px):
    m, val = _cad_las(uid)
    png = PROJEKT_ROT / UPPL_MAPP / f"{uid}.cadbild.png"
    if not png.exists():
        faktor, etext, fw, ps, K, w, h = _cad_geom(m, val)
        png.write_bytes(_cad().forhandsbild(m, set(val["ej"]), faktor, fw, bredd_px))
    return png.read_bytes()


def skalor_i_text(text):
    """Tom lista när ordet skala inte står på sidan:
    ett ensamt 1:50 kan vara ett golvfall. Fler än en (två pappersformat, detaljer) får användaren välja mellan."""
    if "skala" not in text.lower():
        return []
    ut = {int(m[2]) for m in re.finditer(r"(\b(?:fall|lutning)\s*)?\b1\s*:\s*(\d{1,4})\b", text, re.I) if not m[1]}
    return sorted(ut & {5, 10, 20, 25, 50, 100, 200, 400, 500, 1000})


def underlag_ladda(filnamn, data):
    """Sparar en uppladdad PDF (eller DWG/DXF) och returnerar sidans mått. Sidan renderas separat (underlag_bild)."""
    import pymupdf as fitz
    if not data.startswith(b"%PDF"):
        typ = _cad().filtyp(data)
        if typ:
            return underlag_ladda_cad(filnamn, data, typ)
        raise ValueError("Filen är varken PDF, DWG eller DXF")
    rot = PROJEKT_ROT / UPPL_MAPP
    rot.mkdir(parents=True, exist_ok=True)
    uid = uuid.uuid4().hex[:8]
    sok = rot / f"{uid}.pdf"
    sok.write_bytes(data)
    (rot / f"{uid}.namn").write_text(filnamn, encoding="utf-8")
    try:
        doc = fitz.open(str(sok))
        sida = doc[0]
    except Exception as e:      # noqa: BLE001 - pymupdf har egna feltyper
        for f in rot.glob(f"{uid}.*"):
            f.unlink(missing_ok=True)
        raise ValueError("PDF-filen går inte att läsa: den är trasig eller tom") from e
    if sida.rotation:
        raise ValueError(f"Sidan är roterad {sida.rotation}°. Rotera PDF:en rakt i ett PDF-program och ladda igen")
    n = len(sida.get_drawings())
    return {"id": uid, "namn": filnamn, "sidor": len(doc), "w_pt": sida.rect.width, "h_pt": sida.rect.height,
            "vektorobjekt": n, "skalor": skalor_i_text(sida.get_text()),
            "varning": None if n > 50 else "Sidan har nästan inga vektorlinjer: PDF:en är troligen en skannad bild, "
                                           "då går bakgrunden inte att bygga"}


def underlag_bild(uid, bredd_px=2400):
    """PNG av första sidan (cache bredvid PDF:en)."""
    import pymupdf as fitz
    if _ar_cad(uid):
        return _cad_bild(uid, bredd_px)
    sok = _uppl_sok(uid)
    png = sok.with_suffix(".png")
    if not png.exists():
        sida = fitz.open(str(sok))[0]
        z = bredd_px / sida.rect.width
        sida.get_pixmap(matrix=fitz.Matrix(z, z)).save(str(png))
    return png.read_bytes()


def underlag_snap(uid, x, y, tol=8.0):
    """Närmaste hörnpunkt i PDF:ens vektorritning inom tol punkter, eller None."""
    import pymupdf as fitz
    if _ar_cad(uid):
        return None                 # DWG/DXF behöver ingen kalibrering: måtten är verkliga
    if uid not in _VERT:
        pts = []
        for d in fitz.open(str(_uppl_sok(uid)))[0].get_drawings():
            for it in d["items"]:
                if it[0] == "l":
                    pts += [(it[1].x, it[1].y), (it[2].x, it[2].y)]
                elif it[0] == "re":
                    r = it[1]
                    pts += [(r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1), (r.x0, r.y1)]
                elif it[0] == "c":
                    pts += [(it[1].x, it[1].y), (it[4].x, it[4].y)]
        _VERT[uid] = pts
    best, bd = None, tol * tol
    for p in _VERT[uid]:
        d2 = (p[0] - x) ** 2 + (p[1] - y) ** 2
        if d2 < bd:
            best, bd = p, d2
    return {"x": best[0], "y": best[1]} if best else None


def kalibrera(a, b, verklig_mm, nominell_skala):
    """Skala ur två punkter (PDF-pt) med känt verkligt avstånd (mm). Returnerar underlagets faktiska
    skalnämnare och hur mycket den avviker från den angivna."""
    d_pt = math.dist(a, b)
    if d_pt < 5 or verklig_mm <= 0:
        raise ValueError("Kalibreringspunkterna ligger för nära varandra eller måttet saknas")
    skala = 72 / 25.4 * verklig_mm / d_pt          # pt per mm = d_pt/verklig -> nämnare = (72/25.4)/(d_pt/verklig)
    uppmatt = d_pt * 25.4 / 72 * nominell_skala    # vad sträckan blir i verklig mm med den angivna skalan
    avv = (uppmatt / verklig_mm - 1) * 100
    # Under 0,3 % är avvikelsen mätbrus (klickprecision, avrundade mått): den angivna skalan behålls.
    justerad = abs(avv) >= 0.3
    return {"punkt_a_pt": [round(a[0], 2), round(a[1], 2)], "punkt_b_pt": [round(b[0], 2), round(b[1], 2)],
            "verklig_mm": round(verklig_mm, 1), "uppmatt_mm_vid_angiven_skala": round(uppmatt, 1),
            "avvikelse_procent": round(avv, 2), "justerad": justerad,
            "skala_namnare": round(skala, 3) if justerad else float(nominell_skala)}


def _cad_box(k, fw, K):
    """Planytan i filens verkliga mm: visa_mm, eller visa_pt (ruta i förhandsbildens sida, pt, y nedåt), annars hela ritningen."""
    if k.get("visa_mm"):
        box = [float(v) for v in k["visa_mm"]]
        if len(box) != 4:
            raise ValueError("Planytan i mm anges som fyra tal: x0,y0,x1,y1")
    elif k.get("visa_pt"):
        vp = [float(v) for v in k["visa_pt"]]
        box = [fw[0] + vp[0] / K, fw[3] - vp[3] / K, fw[0] + vp[2] / K, fw[3] - vp[1] / K]
    else:
        box = list(fw)
    if not (box[2] - box[0] > 500 and box[3] - box[1] > 500):
        raise ValueError("Markera planytan: ett rektangelområde i underlaget")
    return box


def _uppdrag_modul():
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    import uppdrag
    return uppdrag


def uppdrag_info():
    """"""
    upp = _uppdrag_modul()
    return {"nasta": upp.nasta_nummer(OD_PROJEKT, UPPDRAG_ROT),
            "okopplade": upp.okopplade_uppdrag(OD_PROJEKT, UPPDRAG_ROT, CFG_NAMN)}


def _lokal_ledig(slug):
    if (PROJEKT_ROT / slug / CFG_NAMN).exists():
        raise ValueError(f"Projektet '{slug}' finns redan i {PROJEKT_ROT}. Välj ett annat namn")


RITNING_TEXTNYCKLAR = ("titel", "underrubrik", "projekt_rad", "ritning_rad", "underlag_text", "ram_rader", "forvantat")


def _ritning_mappar(k, namn):
    """Ritningen får en egen projektfil (elplan_projekt_<ritning>.json) i samma trädmapp och en egen arbetsmapp
    under Modell (bakgrund, placering, DXF, underlag.json, jämförelselager, säkerhetskopior och armatur.ldt), så att den första
    ritningens filer inte kan skrivas över. Förteckningar, egenkontroll och teknisk beskrivning pekas inte ut: de hör till uppdraget
    och skrivs av den första ritningen. Underlaget läggs i uppdragets gemensamma underlagsmapp. Samma returform som _projekt_mappar."""
    ritn = str(k.get("ritning") or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9]{2,20}", ritn):
        raise ValueError("Ritningens namn ska vara 2–20 små bokstäver eller siffror, till exempel mark")
    tradmapp = UPPDRAG_ROT / str(k.get("koppla") or "-")
    huvud = tradmapp / CFG_NAMN
    if not huvud.is_file():
        raise ValueError("Uppdraget har ingen projektfil för den första ritningen att lägga en andra ritning bredvid")
    c = json.loads(huvud.read_text(encoding="utf-8"))
    if not c.get("datamapp"):
        raise ValueError("En andra ritning går bara att lägga till i ett uppdrag med datamapp")
    odmapp = OD_PROJEKT / c["datamapp"]
    fil = tradmapp / f"{Path(CFG_NAMN).stem}_{ritn}.json"
    if fil.exists():
        raise ValueError(f"Ritningen «{ritn}» finns redan i uppdraget ({fil.name})")
    cad = odmapp / "4 Genomförande" / "43 CAD"
    modell, underlag = cad / "Modell" / ritn.capitalize(), odmapp / "3 Projektgemensamt" / "33 Underlag"
    for n in ("bakgrund.json", "placering.json", UNDERLAG_NAMN):
        if (modell / n).exists():
            raise ValueError(f"{n} finns redan i {modell}. Ritningen har arbetsdata: byt underlag i den i stället för att lägga upp den på nytt")
    nya = [m for m in (modell, underlag, cad / "Tilläggsfiler") if not m.exists()]
    filer = []

    def rensa():
        for f in filer:
            Path(f).unlink(missing_ok=True)
        for m in nya:
            try:
                m.rmdir()
            except OSError:
                pass
    for m in (modell, underlag, cad / "Tilläggsfiler"):
        m.mkdir(parents=True, exist_ok=True)
    kort = c.get("kortnamn") or _slug(c.get("namn", "Uppdrag")).replace("-", "")
    return {"tradmapp": tradmapp, "projektfil": fil, "modell": modell, "underlag": underlag,
            "rel": lambda p: Path(p).relative_to(odmapp).as_posix(),
            "cfg": {"datamapp": c["datamapp"], "arbetsmapp": modell.relative_to(odmapp).as_posix()},
            "cfg_sist": {n: k[n] for n in RITNING_TEXTNYCKLAR if k.get(n)},
            "nr": c.get("projektnr") or "", "namn": namn or f"{c.get('namn', '')} – {ritn}", "filbas": f"{kort}_El_{ritn}_prelim",
            "rensa": rensa, "ny_fil": filer.append}


def _underlag_filnamn(d, orig, uppl):
    """Filnamnet underlaget får i underlagsmappen: originalnamnet när samma fil redan ligger där under det namnet (till exempel
    kopierad dit för hand, då görs ingen dubblett), annars namnet med tecken utanför ord, bindestreck, punkt och blank ersatta av _."""
    namn = Path(orig).name
    mal = d["underlag"] / namn
    if namn and mal.is_file() and mal.read_bytes() == Path(uppl).read_bytes():
        return namn
    return re.sub(r"[^\w\-. ]+", "_", orig)


def _projekt_mappar(k, nr, namn, slug):
    """Mapparna ett nytt projekt får, och hur projektfilen pekar på dem.
    Utan k['uppdrag']: en lokal mapp under PROJEKT_ROT (äldre sättet, allt i samma mapp).
     Med k['ritning'] läggs i stället
    en andra ritning till i ett uppdrag som redan har projektfil (se _ritning_mappar).
    Returnerar {tradmapp, projektfil, modell, underlag, rel (sökväg i projektfilen), cfg (nycklar som alltid följer med), nr, namn, filbas, rensa, ny_fil}.
    Allt som skrivs i ett uppdrag som redan finns anmäls med ny_fil(sökväg) före skrivningen. rensa() tar bort det som skapades i det här
    anropet (mapparna, och de anmälda filerna), om resten av bygget misslyckas. Ett uppdrag som kopplas får aldrig sina filer överskrivna."""
    if k.get("ritning"):
        return _ritning_mappar(k, namn)
    if not k.get("uppdrag"):
        _lokal_ledig(slug)
        import projektmapp
        mapp = PROJEKT_ROT / slug
        r = projektmapp.skapa(mapp, namn)      # mapparna ur projektmall.json
        rel = lambda p: Path(p).relative_to(mapp).as_posix()
        return {"tradmapp": mapp, "projektfil": mapp / CFG_NAMN, "modell": r["arbetsfiler"], "underlag": r["underlag"], "rel": rel,
                "cfg": {"arbetsmapp": rel(r["arbetsfiler"]), "utmapp": rel(r["utskrifter"]), "handlingsmapp": rel(r["underlag"])}, "nr": nr,
                "namn": namn, "filbas": slug.replace(" ", "_") + "_El_plan_prelim", "rensa": lambda: None, "ny_fil": lambda p: None}
    upp = _uppdrag_modul()
    skapade = []
    if k.get("koppla"):
        u = next((x for x in upp.okopplade_uppdrag(OD_PROJEKT, UPPDRAG_ROT, CFG_NAMN) if x["id"] == k["koppla"]), None)
        if not u:
            raise ValueError("Uppdraget finns inte i både projektmappen och datamappen, eller har redan en projektfil")
        tradmapp, odnamn, nr = UPPDRAG_ROT / u["id"], u["datamapp"], u["nr"]
        namn = namn or u["namn"]
        kort = (k.get("kort") or "").strip() or upp.standard_kort(namn)
        upp.kontrollera_kort(kort)
    else:
        r = upp.skapa_uppdrag(nr, namn, k.get("kund"), k.get("kort"), od_projekt=OD_PROJEKT, trad_projekt=UPPDRAG_ROT,
                              mall_trad=MALL_UPPDRAG_TRAD, mall_od=MALL_UPPDRAG_OD)
        tradmapp, odnamn, kort, skapade = r["tradmapp"], r["odnamn"], r["kort"], [r["tradmapp"], r["odmapp"]]

    filer = []

    def rensa():
        for m in skapade:
            upp.ta_bort(m)
        for f in filer:
            Path(f).unlink(missing_ok=True)
    odmapp = OD_PROJEKT / odnamn
    try:
        modell = odmapp / "4 Genomförande" / "43 CAD" / "Modell"
        underlag = odmapp / "3 Projektgemensamt" / "33 Underlag"
        if k.get("koppla"):
            for n in ("bakgrund.json", "placering.json", UNDERLAG_NAMN):
                if (modell / n).exists():
                    raise ValueError(f"{n} finns redan i uppdragets Modell-mapp. Uppdraget har arbetsdata: byt underlag i det i stället för att lägga upp det på nytt")
        for m in (modell, underlag, odmapp / "4 Genomförande" / "43 CAD" / "Tilläggsfiler"):
            m.mkdir(parents=True, exist_ok=True)
    except BaseException:
        rensa()
        raise
    cfg = {"datamapp": odnamn, "kortnamn": kort}
    for nyckel, rel in upp.standard_nycklar(kort).items():
        if nyckel == "egenkontroll_pdf" or (odmapp / rel).exists():      # Word-filerna finns om de kom ur mallen; PDF:en skrivs vid leverans
            cfg[nyckel] = rel
    return {"tradmapp": tradmapp, "projektfil": tradmapp / CFG_NAMN, "modell": modell, "underlag": underlag,
            "rel": lambda p: Path(p).relative_to(odmapp).as_posix(), "cfg": cfg, "nr": nr, "namn": namn, "filbas": f"{kort}_El_plan_prelim", "rensa": rensa, "ny_fil": filer.append}


def _lagg_underlag(d, uppl, namn):
    """Kopierar underlaget till projektets underlagsmapp. En fil som redan finns skrivs aldrig över: har den samma innehåll hoppas
    kopieringen över, annars stoppas bygget (kundens handlingar kan ligga i samma mapp)."""
    mal = d["underlag"] / namn
    if mal.exists():
        if mal.read_bytes() != Path(uppl).read_bytes():
            raise ValueError(f"'{namn}' finns redan i {d['underlag']} med annat innehåll. Döp om underlaget, eller flytta undan den gamla filen")
        return mal
    d["ny_fil"](mal)
    shutil.copy2(uppl, mal)
    return mal


def underlag_bygg_cad(k):
    """Skapar projektet ur ett uppladdat DWG/DXF-underlag. Bakgrunden skrivs direkt, i filens egna
    koordinater (mm): origo flyttas inte, så exporterad DXF hamnar exakt över originalet."""
    cad = _cad()
    uid = k["id"]
    namn = (k.get("namn") or "").strip()
    if not namn and not k.get("koppla"):      # ett uppdrag som kopplas har sitt namn i mapparna
        raise ValueError("Ange ett projektnamn")
    nr = (k.get("projektnr") or "").strip()
    ut_skala = float(k.get("ritningsskala") or 100)
    if ut_skala < 1:
        raise ValueError("Ritningsskalan måste vara minst 1")
    if "ej" in k or "enhet" in k:
        _cad_las(uid)
        underlag_cad_satt(uid, k.get("ej", _CAD[uid][1]["ej"]), k.get("enhet", _CAD[uid][1]["enhet"]))
    m, val = _cad_las(uid)
    faktor, etext, fw, ps, K, w, h = _cad_geom(m, val)
    box = _cad_box(k, fw, K)
    slug = _slug((nr + " " + namn).strip())
    if not k.get("uppdrag"):
        _lokal_ledig(slug)
    uppl = next(PROJEKT_ROT.joinpath(UPPL_MAPP).glob(f"{uid}.dwg"), None) or \
        next(PROJEKT_ROT.joinpath(UPPL_MAPP).glob(f"{uid}.dxf"), None)
    nf = PROJEKT_ROT / UPPL_MAPP / f"{uid}.namn"
    orig = nf.read_text(encoding="utf-8") if nf.exists() else uppl.name
    bak = cad.bygg_bakgrund(m, set(val["ej"]), faktor, box, ut_skala, orig, etext, _klipp_segment)
    d = _projekt_mappar(k, nr, namn, slug)
    try:
        nr, namn = d["nr"], d["namn"]
        fil_namn = _underlag_filnamn(d, orig, uppl)
        _lagg_underlag(d, uppl, fil_namn)
        d["ny_fil"](d["modell"] / "bakgrund.json")
        (d["modell"] / "bakgrund.json").write_text(json.dumps(bak, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        cfg = {**NYTT_PROJEKT, **d["cfg"], "namn": namn, "projektnr": nr, "titel": "EL – PLAN, PRELIMINÄRT UNDERLAG", "underrubrik": namn,
               "projekt_rad": f"{namn} ({nr})" if nr else namn, "ritning_rad": "El – plan, preliminärt underlag",
               "underlag_text": "",
               "kalla_fil": d["rel"](d["underlag"] / fil_namn), "kalla_typ": uppl.suffix[1:], "ritningsskala": ut_skala, "origo": "dwg",
               "filbas": d["filbas"], "papper": "auto", **d.get("cfg_sist", {})}
        d["ny_fil"](d["projektfil"])
        d["projektfil"].write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    except BaseException:
        d["rensa"]()
        raise
    return str(d["projektfil"])


def sakra_bakgrund():
    """Bakgrunden för aktivt projekt: byggs ur PDF:en, eller läses om den ligger färdig (DWG/DXF)."""
    return las_bakgrund() if (CFG.get("origo") == "dwg" or CFG.get("_underlag")) else dolj_lager(bygg_bakgrund(), CFG.get("dolda_lager"))


def underlag_bygg(k):
    """Skapar projektet ur uppladdat underlag: mapp, projektfil, kopia av PDF:en, bakgrund."""
    if _ar_cad(k.get("id", "")):
        return underlag_bygg_cad(k)
    uppl = _uppl_sok(k["id"])
    namn = (k.get("namn") or "").strip()
    if not namn and not k.get("koppla"):      # ett uppdrag som kopplas har sitt namn i mapparna
        raise ValueError("Ange ett projektnamn")
    nr = (k.get("projektnr") or "").strip()
    if not k.get("skala") and not _ar_cad(k.get("id", "")):      # en gissad 100 gör alla längder fel utan att något syns
        raise ValueError("Ange underlagets skala (den står oftast i namnrutan; på kommandoraden --skala)")
    nom = float(k.get("skala") or 100)
    ut_skala = float(k.get("ritningsskala") or nom)
    if nom < 1:
        raise ValueError("Underlagets skala måste vara minst 1")
    if ut_skala < 1:      # samma kontroll som i underlag_bygg_cad: dialogen släpper igenom ett minustecken
        raise ValueError("Ritningsskalan måste vara minst 1")
    vp = [float(v) for v in k["visa_pt"]]
    if not (len(vp) == 4 and vp[2] - vp[0] > 20 and vp[3] - vp[1] > 20):
        raise ValueError("Markera planytan: ett rektangelområde i underlaget")
    kal = None
    skala = nom
    if k.get("kalibrering"):
        kal = kalibrera(k["kalibrering"]["a"], k["kalibrering"]["b"], float(k["kalibrering"]["verklig_mm"]), nom)
        skala = kal["skala_namnare"]
    slug = _slug((nr + " " + namn).strip())
    d = _projekt_mappar(k, nr, namn, slug)
    try:
        nr, namn = d["nr"], d["namn"]
        orig = (uppl.with_suffix(".namn").read_text(encoding="utf-8") if uppl.with_suffix(".namn").exists()
                else "underlag.pdf")
        pdf_namn = _underlag_filnamn(d, orig, uppl)
        _lagg_underlag(d, uppl, pdf_namn)
        cfg = {**NYTT_PROJEKT, **d["cfg"], "namn": namn, "projektnr": nr, "titel": "EL – PLAN, PRELIMINÄRT UNDERLAG", "underrubrik": namn,
               "projekt_rad": f"{namn} ({nr})" if nr else namn, "ritning_rad": "El – plan, preliminärt underlag",
               "underlag_text": "",
               "pdf": d["rel"](d["underlag"] / pdf_namn), "sida": 0, "skala_ark": skala, "skala_nominell": nom, "ritningsskala": ut_skala,
               "origo": "visa_pt", "visa_pt": [round(v, 2) for v in vp], "kalibrering": kal,
               "filbas": d["filbas"], "papper": "auto", **d.get("cfg_sist", {})}
        d["ny_fil"](d["projektfil"])
        d["projektfil"].write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    except BaseException:
        d["rensa"]()
        raise
    return str(d["projektfil"])


# ----------------------------------------------------------------- byt underlag
# Ett nytt underlag (en reviderad arkitektplan, PDF eller DWG/DXF) ersätter bakgrunden i ett pågående projekt utan att
# placeringen rörs. Det nya underlaget byggs i sitt eget koordinatsystem U, passas mot projektets P (förflyttning och
# vridning, se t_pa) och skrivs sedan som bakgrund i P. Passningen T sparas i underlag.json och används vid export när
# DXF:en ska hamna över underlagets egen ritning. Förra bakgrunden sparas som jämförelselager och som säkerhetskopia.
FORE_NAMN = "bakgrund_fore.json"
BAKUP_MAPP = "_backup"
AUTO_MIN_ANDEL = 0.25      # minst så stor andel av gamla hörnen ska hitta en motsvarighet för att passningen ska föreslås
AUTO_MIN_TRAFFAR = 8       # och minst så många hörn: några få sammanträffanden är ingen passning


def _hornlista(bak, max_n):
    """Unika hörnpunkter (en per mm) ur bakgrundens figurer, jämnt utglesade till högst max_n."""
    sett = {}
    for f in bak.get("figurer", []):
        for p in f["p"]:
            sett.setdefault((round(p[0]), round(p[1])), (p[0], p[1]))
    pts = list(sett.values())
    if len(pts) > max_n:
        steg = len(pts) / max_n
        pts = [pts[int(i * steg)] for i in range(max_n)]
    return pts


def passa_auto(gammal, ny, max_n=900, ruta=10.0, tol=3.0):
    """Förflyttning (ingen vridning) som får flest hörn i gammal bakgrund (P) att sammanfalla med hörn i ny (U).
    Varje par av hörn röstar på sin skillnad; vinnarrutan förfinas mot medelavvikelsen. Returnerar
    {'a','b','tx','ty','andel','traffar','kontrollerade'} eller None om för få hörn sammanfaller. andel = träffar bland
    de gamla hörn som efter förflyttningen hamnar inom nya bakgrundens utsträckning."""
    A = _hornlista(gammal, max_n)
    Ball = _hornlista(ny, 10 ** 9)
    if len(A) < 3 or len(Ball) < 3:
        return None
    B = _hornlista(ny, max_n)
    rost = {}               # ruta -> [antal par, summa dx, summa dy]
    for ax, ay in A:
        for bx, by in B:
            dx, dy = bx - ax, by - ay
            k = (round(dx / ruta), round(dy / ruta))
            r = rost.get(k)
            if r is None:
                rost[k] = [1, dx, dy]
            else:
                r[0] += 1
                r[1] += dx
                r[2] += dy

    def grannar(k):        # grannrutorna hör till samma topp: summera 3x3 runt varje ruta
        n = sx = sy = 0.0
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                r = rost.get((k[0] + i, k[1] + j))
                if r:
                    n, sx, sy = n + r[0], sx + r[1], sy + r[2]
        return n, sx, sy

    topp = max(rost, key=lambda k: (grannar(k)[0], k))
    n, sx, sy = grannar(topp)
    tx, ty = sx / n, sy / n          # medelvärdet av de par som röstade, inte rutans mittpunkt
    cell = 20.0
    grid = {}
    for bx, by in Ball:
        grid.setdefault((int(bx // cell), int(by // cell)), []).append((bx, by))
    bx0, bx1 = min(p[0] for p in Ball), max(p[0] for p in Ball)
    by0, by1 = min(p[1] for p in Ball), max(p[1] for p in Ball)
    Aall = _hornlista(gammal, 4000)

    def narmast(x, y, tolv):
        bast, bd = None, tolv * tolv
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                for q in grid.get((int(x // cell) + i, int(y // cell) + j), ()):
                    d2 = (q[0] - x) ** 2 + (q[1] - y) ** 2
                    if d2 <= bd:
                        bast, bd = q, d2
        return bast

    traffar = kontr = 0
    for tolv in (ruta, tol, tol):          # förfina: medelavvikelsen hos träffarna; första varvet med vid tolerans
        dx = dy = 0.0
        traffar = kontr = 0
        for ax, ay in Aall:
            x, y = ax + tx, ay + ty
            if not (bx0 - tol <= x <= bx1 + tol and by0 - tol <= y <= by1 + tol):
                continue
            kontr += 1
            q = narmast(x, y, tolv)
            if q:
                traffar += 1
                dx += q[0] - x
                dy += q[1] - y
        if not traffar:
            return None
        tx, ty = tx + dx / traffar, ty + dy / traffar
    andel = traffar / kontr if kontr else 0.0
    if andel < AUTO_MIN_ANDEL or traffar < AUTO_MIN_TRAFFAR:
        return None
    if abs(tx) < 0.5 and abs(ty) < 0.5:
        tx = ty = 0.0
    return {"a": 1.0, "b": 0.0, "tx": round(tx, 2), "ty": round(ty, 2), "andel": round(andel, 3),
            "traffar": traffar, "kontrollerade": kontr}


def t_fran_par(par):
    """Passning ur punktpar [[p, u], ...] där p är en punkt i projektets koordinater och u samma punkt i det nya underlaget.
    Ett par ger förflyttning; två par ger förflyttning och vridning. Skalan kontrolleras: måttet mellan punkterna får skilja
    högst 0,5 % mellan gammalt och nytt. Returnerar (T, rest_mm per par, vridning i grader)."""
    if not par or len(par) > 2:
        raise ValueError("Ange ett eller två punktpar")
    par = [((float(p[0]), float(p[1])), (float(u[0]), float(u[1]))) for p, u in par]
    th = 0.0
    if len(par) == 2:
        (p1, u1), (p2, u2) = par
        vp, vu = (p2[0] - p1[0], p2[1] - p1[1]), (u2[0] - u1[0], u2[1] - u1[1])
        lp, lu = math.hypot(*vp), math.hypot(*vu)
        if lp < 500 or lu < 500:
            raise ValueError("Punkterna ligger för nära varandra (minst 0,5 m). Välj två hörn längre isär")
        if abs(lu / lp - 1) > 0.005:
            raise ValueError(f"Avståndet mellan punkterna är {lp:.0f} mm i det gamla och {lu:.0f} mm i det nya underlaget "
                             f"({(lu / lp - 1) * 100:+.1f} %). Det är fel punkter eller fel skala: kalibrera PDF:en "
                             "eller kontrollera enheten, och passa igen")
        th = math.atan2(vu[1], vu[0]) - math.atan2(vp[1], vp[0])
        if abs(th) < 2e-4:
            th = 0.0
    a, b = math.cos(th), math.sin(th)
    tx = sum(u[0] - (a * p[0] - b * p[1]) for p, u in par) / len(par)
    ty = sum(u[1] - (b * p[0] + a * p[1]) for p, u in par) / len(par)
    T = {"a": round(a, 12), "b": round(b, 12), "tx": round(tx, 3), "ty": round(ty, 3)}      # 6e-17 i stället för 0 är brus
    rest = [round(math.dist(t_pa(T, *p), u), 2) for p, u in par]
    return T, rest, math.degrees(th)


def _bak_transformera(bak, fn, T, grader):
    """Bakgrunden med fn (t_pa eller t_inv) tillämpad på alla punkter. grader läggs till texternas vinkel."""
    ut = dict(bak)
    ut["figurer"] = [{**f, "p": [[round(x, 1), round(y, 1)] for x, y in (fn(T, p[0], p[1]) for p in f["p"])]}
                     for f in bak["figurer"]]
    tex = []
    for t in bak.get("texter", []):
        x, y = fn(T, t["x"], t["y"])
        tex.append({**t, "x": round(x, 1), "y": round(y, 1), "r": round(t.get("r", 0) + grader, 1)})
    ut["texter"] = tex
    x0, y0, x1, y1 = bak["visa"]
    hj = [fn(T, x, y) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    ut["visa"] = [round(min(p[0] for p in hj), 1), round(min(p[1] for p in hj), 1),
                  round(max(p[0] for p in hj), 1), round(max(p[1] for p in hj), 1)]
    return ut


def _byt_fil(uid):
    return PROJEKT_ROT / UPPL_MAPP / f"{uid}.ny.json"


def _ny_cad_bakgrund(uid, k):
    cad = _cad()
    if "ej" in k or "enhet" in k:
        _cad_las(uid)
        underlag_cad_satt(uid, k.get("ej", _CAD[uid][1]["ej"]), k.get("enhet", _CAD[uid][1]["enhet"]))
    m, val = _cad_las(uid)
    faktor, etext, fw, ps, K, w, h = _cad_geom(m, val)
    box = _cad_box(k, fw, K)
    rot = PROJEKT_ROT / UPPL_MAPP
    nf = rot / f"{uid}.namn"
    orig = nf.read_text(encoding="utf-8") if nf.exists() else uid
    bak = cad.bygg_bakgrund(m, set(val["ej"]), faktor, box, float(CFG["ritningsskala"]), orig, etext, _klipp_segment)
    typ = "dwg" if (rot / f"{uid}.dwg").exists() else "dxf"
    return bak, typ, orig


def _ny_pdf_bakgrund(uid, k):
    uppl = _uppl_sok(uid)
    vp = [float(v) for v in k["visa_pt"]]
    if not (len(vp) == 4 and vp[2] - vp[0] > 20 and vp[3] - vp[1] > 20):
        raise ValueError("Markera planytan: ett rektangelområde i underlaget")
    nom = float(k.get("skala") or CFG["skala_ark"])
    kal, skala = None, nom
    if k.get("kalibrering"):
        kal = kalibrera(k["kalibrering"]["a"], k["kalibrering"]["b"], float(k["kalibrering"]["verklig_mm"]), nom)
        skala = kal["skala_namnare"]
    nf = uppl.with_suffix(".namn")
    orig = nf.read_text(encoding="utf-8") if nf.exists() else "underlag.pdf"
    cfg = {"origo": "visa_pt", "pdf": str(uppl), "sida": 0, "skala_ark": skala, "visa_pt": vp, "kalibrering": kal,
           "forvantat": {}}
    mellan = _byt_fil(uid).with_suffix(".bak.json")
    bak = bygg_bakgrund(str(uppl), mal=mellan, cfg=cfg)
    mellan.unlink(missing_ok=True)
    bak["kalla"] = orig
    return bak, "pdf", orig


def byt_forbered(k):
    """Bygger det nya underlaget i sitt eget koordinatsystem och föreslår passning mot nuvarande bakgrund. Rör inget i
    projektet. Svaret bär förslaget (förflyttning) och hur stor andel av de gamla hörnen som sammanfaller."""
    uid = k.get("id", "")
    if not _id_ok(uid):
        raise ValueError("Okänt underlag")
    bak, typ, orig = _ny_cad_bakgrund(uid, k) if _ar_cad(uid) else _ny_pdf_bakgrund(uid, k)
    gammal = las_bakgrund()
    auto = passa_auto(gammal, bak)
    _byt_fil(uid).write_text(json.dumps({"bak": bak, "auto": auto, "typ": typ, "kalla": orig},
                                        ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return {"id": uid, "typ": typ, "kalla": orig, "auto": auto, "figurer": len(bak["figurer"]), "visa": bak["visa"]}


def byt_ny(uid):
    """Det förberedda nya underlaget (i underlagets koordinater) och förslaget, för passningsvyn."""
    if not _id_ok(uid) or not _byt_fil(uid).exists():
        raise ValueError("Underlaget är inte förberett, välj planytan igen")
    return json.loads(_byt_fil(uid).read_text(encoding="utf-8"))


def byt_tillampa(k):
    """Byter bakgrund i aktivt projekt. k: id + antingen par (punktpar), auto (true) eller inget (samma koordinater).
    Placeringen rörs inte. Förra bakgrunden blir jämförelselager och säkerhetskopia."""
    uid = k.get("id", "")
    d = byt_ny(uid)
    if k.get("par"):
        T, rest, grader = t_fran_par(k["par"])
        pass_info = {"metod": "punkter", "rest_mm": rest, "vridning_grader": round(grader, 4)}
    elif k.get("auto"):
        if not d.get("auto"):
            raise ValueError("Ingen automatisk passning hittades. Passa med punkter")
        T = {kk: d["auto"][kk] for kk in ("a", "b", "tx", "ty")}
        pass_info = {"metod": "auto", "andel": d["auto"]["andel"], "traffar": d["auto"]["traffar"],
                     "kontrollerade": d["auto"]["kontrollerade"], "vridning_grader": 0.0}
    else:
        T = dict(TIDENT)
        pass_info = {"metod": "ingen", "vridning_grader": 0.0}
    grader = t_grader(T)
    ny_p = _bak_transformera(d["bak"], t_inv, T, -grader)     # nya bakgrunden i projektets koordinater
    kontroll = dict(d["bak"].get("kontroll") or {})
    kontroll["byte"] = {"datum": datetime.date.today().isoformat(), "kalla": d["kalla"],
                        "forflyttning_mm": [round(T["tx"], 1), round(T["ty"], 1)], **pass_info}
    ny_p["kontroll"] = kontroll
    ny_p["forvantat"] = {}
    gammal = las_bakgrund()
    ts = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    bu = MODELL / BAKUP_MAPP
    bu.mkdir(parents=True, exist_ok=True)
    shutil.copy2(BAKGRUND_FIL, bu / f"{ts}_{BAKGRUND_FIL.name}")
    if UNDERLAG_FIL.exists():
        shutil.copy2(UNDERLAG_FIL, bu / f"{ts}_{UNDERLAG_NAMN}")
    rot = PROJEKT_ROT / UPPL_MAPP         # kopia av underlaget i arbetsmappen
    orig_fil = next((f for e in ("pdf", "dwg", "dxf") for f in [rot / f"{uid}.{e}"] if f.exists()), None)
    kalla_fil = ""
    if orig_fil:
        kalla_fil = f"underlag_{datetime.date.today().isoformat()}_" + re.sub(r"[^\w\-. ]+", "_", d["kalla"])
        if not kalla_fil.lower().endswith(orig_fil.suffix.lower()):
            kalla_fil += orig_fil.suffix
        shutil.copy2(orig_fil, MODELL / kalla_fil)
    (MODELL / FORE_NAMN).write_text(json.dumps(gammal, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    if not underlag_fil().exists():     # den gamla ritningen är utgångsläget för --underlag; ett sparat, ännu inte tillämpat läge står kvar
        import underlagsbevakning
        underlag_fil().write_text(json.dumps(underlagsbevakning.lage(gammal, CFG), ensure_ascii=False), encoding="utf-8")
    tmp = BAKGRUND_FIL.with_suffix(".tmp")
    tmp.write_text(json.dumps(ny_p, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, BAKGRUND_FIL)
    info = {"version": 1, "kalla": d["kalla"], "kalla_fil": kalla_fil, "typ": d["typ"],
            "datum": datetime.date.today().isoformat(), "T": T, "passning": pass_info, "foregaende": FORE_NAMN}
    tmp = UNDERLAG_FIL.with_suffix(".tmp")
    tmp.write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, UNDERLAG_FIL)
    CFG["_underlag"] = info
    return info


def las_fore():
    """Föregående bakgrund (före senaste Byt underlag), eller None."""
    f = MODELL / FORE_NAMN
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None


def projekt_info():
    bak = las_bakgrund()
    x0, y0, x1, y1 = bak["visa"]
    kk = 72 / 25.4 / float(CFG["ritningsskala"])
    try:
        papper = valj_papper((x1 - x0) * kk, (y1 - y0) * kk, CFG.get("papper", "auto"))[0]
        pap_fel = None
    except ValueError as e:
        papper, pap_fel = None, str(e)
    return {"namn": CFG["namn"], "projektnr": CFG["projektnr"], "skala_ark": CFG["skala_ark"],
            "ritningsskala": CFG["ritningsskala"], "bara_el_forval": bara_el({}), "papper": papper, "papper_fel": pap_fel,
            "papper_auto": CFG.get("papper", "auto") == "auto",
            "arbetsmapp": str(MODELL), "kontroll": bak.get("kontroll", {}),
            "forvantat": {} if CFG.get("_underlag") else (bak.get("forvantat") or CFG.get("forvantat", {})),
            "planyta_mm": [round(x1 - x0), round(y1 - y0)], "lista": [p for p in projektlista() if not NAV or p["id"] == CFG.get("_id")],
            "aktivt": CFG.get("_id", STANDARD_UPPDRAG),
            "montage_ranna": list(CFG.get("montage_ranna") or []), "ranna_tol_mm": ARM_PA_RANNA_TOLERANS_MM,
            "underlag": CFG.get("_underlag"), "har_fore": (MODELL / FORE_NAMN).exists(),
            "ritningsblock": bool(CFG.get("ritningsblock")), "egenkontroll": egenkontroll_fil() is not None,
            "har_karta": (HERE / "systemkarta.html").exists(), "har_3d": (HERE / "elrum_3d.py").exists(),
            "krav": krav_fil() is not None, "krav_per_regel": krav_per_regel(), "guide": bool(CFG.get("guide"))}


def oppna_projekt(sokvag, spara_senaste=True):
    with _SPARA_LAS:      # ingen sparning får ligga mitt i bytet
        return _oppna_projekt(sokvag, spara_senaste)


def _oppna_projekt(sokvag, spara_senaste):
    """"""
    if not sokvag:
        satt_standardprojekt()
        tecken = ""
    else:
        cfg = las_projektfil(sokvag)
        cfg["_id"] = _projektid(sokvag) if Path(sokvag).is_file() else Path(sokvag).name
        satt_projekt(cfg)
        tecken = str(sokvag)
        OPPNADE[cfg["_id"]] = {"id": cfg["_id"], "namn": str(cfg.get("namn") or cfg["_id"]), "sokvag": str(sokvag)}
    if spara_senaste:
        try:
            PROJEKT_ROT.mkdir(parents=True, exist_ok=True)
            senaste_fil().write_text(tecken, encoding="utf-8")
        except OSError:
            pass


# ----------------------------------------------------------------- 3D-vy av elrummet
# elrum_3d.py bygger scenen; här byggs den färsk ur planen och bakgrunden som de ligger nu, och serveras på /3d. Sidan frågar
# /api/3d/status medan den är öppen och visar om signaturen den byggdes med fortfarande stämmer. Scenen byggs om först när en av
# filerna (eller projektet) har ändrats, så kontrollen kostar ingenting mellan ändringarna.
_3D = {"nyckel": None, "scen": None, "kalla": None}
_3D_LAS = threading.Lock()


def elrum3d_scen():
    """Scenen för 3D-vyn ur placeringen och bakgrunden i det aktuella projektet, med stämpel (live). ValueError om planen saknar elrum."""
    try:
        import elrum_3d
    except ImportError:
        raise ValueError("3D-vyn (elrum_3d.py) finns inte i den här installationen.")
    with _3D_LAS:
        nyckel = (str(PLACERING_FIL), _fil_spar(PLACERING_FIL), str(BAKGRUND_FIL), _fil_spar(BAKGRUND_FIL), CFG.get("_id"))
        if _3D["nyckel"] != nyckel:
            bak = las_bakgrund()
            _3D["kalla"] = bak.get("kalla")
            _3D["scen"] = elrum_3d.bygg_hel_scen(las_placering(), bak, {"placeringen": PLACERING_FIL, "bakgrunden": BAKGRUND_FIL}, live=True)
            _3D["nyckel"] = nyckel
        # underlagsmappen läses om varje gång (några filer): nyare underlag än det bakgrunden byggdes ur ska synas utan att planen ändrats
        mapp = str(Path(CFG["pdf"]).parent) if CFG.get("pdf") else ""
        scen = dict(_3D["scen"])
        scen["stampel"] = dict(scen["stampel"], underlag=elrum_3d.underlag_uppgifter(_3D["kalla"], BAKGRUND_FIL, mapp))
        return scen


def elrum3d_status(med_scen=False):
    """Signaturerna för det 3D-vyn skulle bli om den byggdes nu; med_scen även själva scenen (sidan jämför och säger vad som ändrats)."""
    scen = elrum3d_scen()
    ut = {"sig": scen["stampel"]["sig"], "mall_sig": scen["stampel"]["mall_sig"], "underlag": scen["stampel"]["underlag"]}
    if med_scen:
        ut["scen"] = scen
    return ut


def modell_mappar():
    """Mapparna där IFC-visaren letar efter IFC-filer: uppdragets Modell (arbetsmappen) och beställarens handlingar (33 Underlag)."""
    ut = []
    for m in (MODELL, CFG.get("handlingsmapp")):
        if m and Path(m).is_dir() and Path(m) not in ut:
            ut.append(Path(m))
    return ut


VALFRIA_PAKET = {"numpy": "numpy", "openpyxl": "openpyxl", "docx": "python-docx", "lxml": "lxml", "shapely": "shapely", "ezdxf": "ezdxf",
                 "ifcopenshell": "ifcopenshell", "PIL": "pillow", "pyradiance": "pyradiance", "pywinauto": "pywinauto"}


def saknat_paket(e):
    """En rad om vad som ska installeras när ett valfritt paket saknas, annars None (en saknad egen modul ska synas som fel)."""
    p = VALFRIA_PAKET.get(str(getattr(e, "name", "") or "").split(".")[0])
    return f"Funktionen behöver tilläggspaketet {p}: python -m pip install {p}" if p else None


def oppna_i_systemet(sokvag):
    """Öppnar en fil eller mapp med datorns eget program."""
    import subprocess
    try:
        if os.name == "nt":
            os.startfile(str(sokvag))
        else:
            subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", str(sokvag)], check=True, timeout=20,
                           capture_output=True)
    except (OSError, subprocess.SubprocessError) as e:
        raise ValueError(f"Kunde inte öppna den härifrån. Den ligger här: {sokvag}") from e


_TUNGT = threading.RLock()
LATTA = {"/", "/index.html", "/api/mtime", "/api/placering", "/api/fokus", "/api/slaihop", "/api/ljus_rad/status", "/api/ljus_rad/avbryt"}
_SENAST = {"post": (None, None)}      # (mtime, sidans id) för den senaste sparningen från en sida


class Server(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"      # Windows låter annars två servrar binda samma port utan fel
    request_queue_size = 128


# Vad varje sida senast lämnade in: {klient: (nr, inskickat med serverns namnbyten, namnbytena)}. Tappas svaret på vägen tror sidan
# att sparningen inte skedde och skickar samma ändringar igen; utan kvittot skulle ett sedan dess flyttat objekt bli två.
_KVITTO = {}
KVITTON_MAX = 500


def _byt_namn(data, byt):
    """Serverns namnbyten (id och grupper) på sidans data, som bytNamn i index.html."""
    ids, gr = byt.get("id") or {}, byt.get("grupp") or {}
    for o in data.get("objekt") or []:
        for nyckel, karta in (("id", ids), ("matas_fran", ids), ("grupp", gr)):
            if o.get(nyckel) in karta:
                o[nyckel] = karta[o[nyckel]]
    grupper, dragning = data.get("grupper") or {}, (data.get("meta") or {}).get("dragning") or {}
    for a, b in gr.items():
        for d in (grupper, dragning):
            if a in d:
                d[b] = d.pop(a)


class Hanterare(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _skicka(self, kod, innehall, typ="application/json; charset=utf-8"):
        b = innehall if isinstance(innehall, bytes) else json.dumps(innehall, ensure_ascii=False).encode("utf-8")
        self.send_response(kod)
        self.send_header("Content-Type", typ)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def _tillaten(self):
        """Servern lyssnar bara på 127.0.0.1, men en webbsida i samma webbläsare kan ändå skicka förfrågningar hit: en annan sajt som
        POSTar text till /api/placering (utan förhandsfråga), eller ett namn som pekar om till 127.0.0.1 (DNS rebinding). Därför måste
        Host vara Elplans egen adress (eller den som givits med --adress) och en Origin, om webbläsaren skickar någon, vara samma."""
        egna = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
        ursprung_ok = {f"http://{h}" for h in egna}
        if ADRESS:
            egna.add(ADRESS)
            ursprung_ok |= {f"https://{ADRESS}", f"http://{ADRESS}"}
        if (self.headers.get("Host") or "").lower() not in egna:
            return False
        if NAV and self.headers.get("X-OpenElplan-Nav") != NAV:
            return False
        ursprung = self.headers.get("Origin")
        return ursprung is None or ursprung.lower() in ursprung_ok

    def _utifran(self):
        return bool(NAV) or bool(ADRESS) and (self.headers.get("Host") or "").lower() == ADRESS

    def _spara_fran_sidan(self, kropp):
        """Export och paket med sidans placering sparar den bara om filen är oförändrad sedan sidan läste den."""
        with skrivlas():
            sparad = not (kropp.get("mtime") is None and PLACERING_FIL.exists()) and spara_om_oforandrad(kropp["data"], kropp.get("mtime"))
            if sparad:
                _SENAST["post"] = (mtime(), kropp.get("klient"))
        if not sparad:
            self._skicka(409, {"fel": "Placeringen ändrades av något annat sedan sidan läste den. Ladda om sidan och försök igen: "
                                      "ingenting skrevs", "mtime": mtime()})
            return False
        return True

    def do_GET(self):
        with self._i_tur():
            self._get()

    def do_POST(self):
        with self._i_tur():
            self._post()

    def _i_tur(self):
        """Allt som ritar, exporterar eller byter projekt går ett i taget. Sparning, ändringskoll och sidan själv väntar inte."""
        return contextlib.nullcontext() if urllib.parse.urlsplit(self.path).path in LATTA else _TUNGT

    def _get(self):
        if not self._tillaten():
            self._skicka(403, {"fel": "Förfrågan avvisad: Host eller Origin är inte Elplans egen adress"})
            return
        try:
            url = urllib.parse.urlsplit(self.path)
            fraga = dict(urllib.parse.parse_qsl(url.query))
            if url.path in ("/", "/index.html"):
                self._skicka(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/api/regelhojd":
                from urllib.parse import parse_qs
                pl = las_placering()
                i_ = (parse_qs(url.query).get("id") or [""])[0]
                o = next((o for o in pl.get("objekt", []) if o.get("id") == i_), None)
                h, kalla = hojd_med_kalla(pl, o) if o else (None, "")
                self._skicka(200, {"h": h, "kalla": kalla})
            elif url.path == "/api/bakgrund":
                self._skicka(200, (las_fore() or {"figurer": [], "texter": []}) if fraga.get("fore") else las_bakgrund())
            elif url.path == "/api/mobler":
                self._skicka(200, las_mobler())
            elif url.path == "/api/underlag/rapport":      # det --underlag skriver, så att sidan kan visa det
                self._skicka(200, {"text": underlag_rapport() if underlag_fil().exists() else ""})
            elif url.path == "/api/underlag/byt/ny":
                self._skicka(200, byt_ny(fraga.get("id", "")))
            elif url.path == "/api/stallverk/katalog":
                import stallverk
                self._skicka(200, stallverk.katalog_for_ui())
            elif url.path == "/oversikt":
                self._skicka(200, oversikt_sida(las_placering()).encode("utf-8"), "text/html; charset=utf-8")
            elif url.path == "/egenkontroll":
                self._skicka(200, (HERE / "egenkontroll.html").read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/api/egenkontroll":
                self._skicka(200, egenkontroll_data(las_placering()))
            elif url.path == "/api/tb":
                self._skicka(200, tb_status())
            elif url.path == "/bibliotek":
                self._skicka(200, (HERE / "bibliotek.html").read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/api/bibliotek":
                import bibliotek
                self._skicka(200, bibliotek.lage())
            elif url.path == "/krav":
                self._skicka(200, (HERE / "krav.html").read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/karta" and (HERE / "systemkarta.html").exists():          # hur Elplans delar hänger ihop: statisk, handskriven sida (test_elplan.py larmar när den halkar efter)
                self._skicka(200, (HERE / "systemkarta.html").read_bytes(), "text/html; charset=utf-8")
            elif url.path in ("/koppling", "/kopplingsbild.html") and (HERE / "kopplingsbild.html").exists():
                self._skicka(200, (HERE / "kopplingsbild.html").read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/api/krav":
                self._skicka(200, krav_data())
            elif url.path == "/blad/enlinje.pdf" and fraga.get("id"):       # objektets eget schema: samma PDF, öppnad på dess sida
                self.send_response(302)
                self.send_header("Location", f"/blad/enlinje.pdf#page={enlinje_sida(las_placering(), fraga['id'])}")
                self.send_header("Content-Length", "0")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
            elif url.path in ("/blad/enlinje.pdf", "/blad/stallverk.pdf", "/blad/kabellista.pdf", "/blad/ljusberakning.pdf", "/blad/huvudledning.pdf"):
                pdf, forklaring = blad_pdf(las_placering(), url.path.rsplit("/", 1)[1][:-4])
                if pdf:
                    self._skicka(200, pdf, "application/pdf")
                else:
                    self._skicka(404, ("<!doctype html><meta charset=utf-8><body style=\"font:14px system-ui;padding:24px\"><p>"
                                       + forklaring.replace("&", "&amp;").replace("<", "&lt;") + "</p>").encode("utf-8"),
                                 "text/html; charset=utf-8")
            elif url.path == "/3d" and (HERE / "elrum_3d.py").exists():          # 3D-vy av elrummet, byggd färsk ur planen vid varje öppning
                import elrum_3d
                try:
                    self._skicka(200, elrum_3d.html_for(elrum3d_scen()).encode("utf-8"), "text/html; charset=utf-8")
                except ValueError as e:
                    self._skicka(400, ("<!doctype html><meta charset=utf-8><body style=\"font:14px system-ui;padding:24px\"><p>3D-vyn kan inte byggas: "
                                       + str(e).replace("&", "&amp;").replace("<", "&lt;") + ".</p>").encode("utf-8"), "text/html; charset=utf-8")
            elif url.path == "/api/3d/status" and (HERE / "elrum_3d.py").exists():
                self._skicka(200, elrum3d_status(bool(fraga.get("scen"))))
            elif url.path == "/modell":          # IFC-visare: öppnar valfri IFC-fil med snittlåda, våningar, klasser och sök
                self._skicka(200, (HERE / "ifc_vy.html").read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/api/modell/lista":
                import ifc_vy
                try:          # arbetsmodellen byggs färsk ur planen; ett fel här får inte ta ned fillistan
                    import ifc_arbetsmodell
                    ifc_arbetsmodell.uppdatera(sys.modules[__name__])
                except Exception as e:          # noqa: BLE001
                    print("arbetsmodellen kunde inte byggas:", e)
                self._skicka(200, {"filer": ifc_vy.lista(modell_mappar())})
            elif url.path == "/api/modell/data":          # den konverterade modellen i binärformatet som ifc_vy.html läser
                import ifc_vy
                self._skicka(200, ifc_vy.forbered(ifc_vy.los(fraga.get("fil", ""), modell_mappar())).read_bytes(), "application/octet-stream")
            elif url.path == "/api/modell/egenskaper":
                import ifc_vy
                self._skicka(200, {"egenskaper": ifc_vy.egenskaper(ifc_vy.los(fraga.get("fil", ""), modell_mappar()), int(fraga.get("id", "")))})
            elif url.path == "/api/symboler":
                self._skicka(200, symbolbibliotek())
            elif url.path == "/api/serier":
                self._skicka(200, kodkopplingar.serier())
            elif url.path == "/api/regelvy":
                import regelvy
                self._skicka(200, regelvy.vy(sys.modules[__name__], las_placering()))
            elif url.path == "/api/placering":
                self._skicka(200, las_med_tid())
            elif url.path == "/api/historik":
                self._skicka(200, {"har": DATABAS is not None, "rader": historik(200)})
            elif url.path == "/api/mangder":
                self._skicka(200, mangder())
            elif url.path == "/api/mtime":
                with _SPARA_LAS:      # en pågående sparning ska hinna bokföra vem som sparade, annars ser sidan den som ett skripts ändring
                    (m, k), nu = _SENAST["post"], mtime()
                self._skicka(200, {"mtime": nu, "projekt": CFG.get("_id", STANDARD_UPPDRAG), "klient": k if m == nu else None})
            elif url.path == "/api/projekt":
                self._skicka(200, projekt_info())
            elif url.path == "/api/maxa":
                self._skicka(200, maxa_blad(las_placering(), las_bakgrund()))
            elif url.path == "/api/uppdrag/info":
                self._skicka(200, uppdrag_info())
            elif url.path == "/api/underlag/bild":
                self._skicka(200, underlag_bild(fraga.get("id", "")), "image/png")
            else:
                self._skicka(404, {"fel": "finns inte"})
        except ValueError as e:
            self._skicka(400, {"fel": str(e)})
        except Exception as e:      # noqa: BLE001
            self._skicka(500, {"fel": str(e)})

    def _post(self):
        _VEM.namn = (NAV and urllib.parse.unquote(self.headers.get("X-OpenElplan-Vem") or "")) or VEM or "sidan"
        if not self._tillaten():
            self._skicka(403, {"fel": "Förfrågan avvisad: Host eller Origin är inte Elplans egen adress"})
            return
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n > (1 << 30):
                self._skicka(413, {"fel": "Filen är större än 1 GB"})
                return
            rå = self.rfile.read(n) if n else b""
            if self.path == "/api/modell/ladda":          # IFC-fil vald eller släppt i visaren: läggs i cachen, inte i projektmappen
                import ifc_vy
                self._skicka(200, ifc_vy.spara_uppladdning(urllib.parse.unquote(self.headers.get("X-Filnamn", "uppladdad.ifc")), rå))
                return
            if self.path == "/api/bibliotek/fil":         # en fil användaren själv har hämtat hos en leverantör
                import bibliotek
                rubrik = lambda n: urllib.parse.unquote(self.headers.get(n, ""))
                try:
                    self._skicka(200, bibliotek.importera(rubrik("X-Filnamn"), rå, rubrik("X-Leverantor"), rubrik("X-Kalla")))
                except ValueError as e:
                    self._skicka(200, {"fel": str(e)})
                return
            if self.path == "/api/underlag/ladda":
                fn = urllib.parse.unquote(self.headers.get("X-Filnamn", "underlag.pdf"))
                self._skicka(200, underlag_ladda(fn, rå))
                return
            kropp = json.loads(rå.decode("utf-8")) if rå else {}
            if self.path.startswith("/api/bibliotek/"):
                import bibliotek
                try:
                    vad = self.path.rsplit("/", 1)[1]
                    if vad == "val":
                        self._skicka(200, bibliotek.satt_val(kropp.get("land"), kropp.get("yrke")))
                    elif vad == "leverantor":
                        self._skicka(200, bibliotek.lagg_till_leverantor(kropp.get("namn", ""), kropp.get("sida", "")))
                    elif vad == "kolumner":
                        self._skicka(200, bibliotek.csv_kolumner(kropp.get("fil", "")))
                    elif vad == "koppla":
                        self._skicka(200, {"produkter": bibliotek.koppla_csv(kropp.get("fil", ""), kropp.get("kolumner"))})
                    else:
                        self._skicka(404, {"fel": "okänd adress"})
                except ValueError as e:
                    self._skicka(200, {"fel": str(e)})
                return
            if self.path == "/api/underlag/snap":
                self._skicka(200, {"punkt": underlag_snap(kropp["id"], float(kropp["x"]), float(kropp["y"]),
                                                          float(kropp.get("tol", 8)))})
            elif self.path == "/api/underlag/cad":
                self._skicka(200, underlag_cad_satt(kropp["id"], kropp.get("ej") or [], kropp.get("enhet") or "auto"))
            elif self.path == "/api/underlag/bygg":
                sokvag = underlag_bygg(kropp)
                oppna_projekt(sokvag, spara_senaste=not SJALVSTANDIG)
                sakra_bakgrund()
                self._skicka(200, projekt_info())
            elif self.path == "/api/underlag/byt/forbered":
                self._skicka(200, byt_forbered(kropp))
            elif self.path == "/api/underlag/byt/tillampa":
                byt_tillampa(kropp)
                self._skicka(200, projekt_info())
            elif NAV and self.path in ("/api/projekt/byt", "/api/underlag/bygg"):
                raise ValueError("Byt eller skapa projekt på startsidan")
            elif self.path == "/api/projekt/byt":
                lista = {p["id"]: p["sokvag"] for p in projektlista()}
                if kropp.get("id") not in lista:
                    raise ValueError("Okänt projekt")
                oppna_projekt(lista[kropp["id"]], spara_senaste=not SJALVSTANDIG)
                self._skicka(200, projekt_info())
            elif self.path == "/api/historik/aterstall":
                with skrivlas():
                    kontrollera_projekt(kropp.get("projekt"))
                    nu, data = aterstall(kropp["nr"])
                    logga_andringar(nu, data)
                    _SENAST["post"] = (mtime(), kropp.get("klient"))
                self._skicka(200, las_med_tid())
            elif self.path == "/api/slaihop":      # sidans ångra: ta bort den egna ändringen utan att röra andras
                ut, _, notiser = sammanslagning.slaihop(kropp["bas"], kropp["data"], kropp["deras"], nya_byter_namn=False)
                self._skicka(200, {"data": ut, "konflikter": notiser})
            elif self.path == "/api/placering" and "bas" in kropp:
                with skrivlas():
                    kontrollera_projekt(kropp.get("projekt"))
                    gammal = las_placering()
                    skickat = copy.deepcopy(kropp["data"])
                    klient, bas, tidigare = kropp.get("klient"), kropp["bas"], {}
                    kvitto = _KVITTO.get(klient)
                    if kvitto and kvitto[0] in (kropp.get("tappade") or []):      # den sparningen kom fram, bara svaret tappades
                        bas, tidigare = copy.deepcopy(kvitto[1]), kvitto[2]
                        _byt_namn(kropp["data"], tidigare)
                    ut, byt, notiser = spara_sammanslaget(kropp["data"], bas)
                    logga_andringar(gammal, ut or kropp["data"])
                    if ut is None and kropp["data"] != skickat:      # programmet gav objekt nya id vid sparningen: avsändaren måste få dem
                        ut, byt, notiser = kropp["data"], {}, []
                    if tidigare:      # namnbytena i det tappade svaret ska sidan också få
                        byt = {k: {**(tidigare.get(k) or {}), **((byt or {}).get(k) or {})} for k in ("id", "grupp")}
                        if ut is None:
                            ut, notiser = kropp["data"], []
                    if klient and kropp.get("nr") is not None:
                        sett = copy.deepcopy(skickat)
                        _byt_namn(sett, byt or {})
                        _KVITTO.pop(klient, None)
                        _KVITTO[klient] = (kropp["nr"], sett, byt or {})
                        while len(_KVITTO) > KVITTON_MAX:
                            _KVITTO.pop(next(iter(_KVITTO)))
                    _SENAST["post"] = (mtime(), kropp.get("klient"))
                    svar = {"mtime": mtime()}
                if ut is not None:
                    svar.update(data=ut, byt=byt, konflikter=notiser)
                fel = okanda_typer(ut or kropp["data"])
                self._skicka(200, {**svar, **({"varningar": fel} if fel else {})})
            elif self.path == "/api/placering" and kropp.get("mtime") is None and PLACERING_FIL.exists():
                self._skicka(409, {"fel": "mtime saknas: hämta GET /api/placering och skicka med mtime. Ingenting sparades", "mtime": mtime()})
            elif self.path == "/api/placering":
                with skrivlas():
                    gammal = las_placering()
                    sparad = spara_om_oforandrad(kropp["data"], kropp.get("mtime"))
                    if sparad:
                        logga_andringar(gammal, kropp["data"])
                        _SENAST["post"] = (mtime(), kropp.get("klient"))
                if sparad:
                    fel = okanda_typer(kropp["data"])
                    self._skicka(200, {"mtime": mtime(), **({"varningar": fel} if fel else {})})
                else:
                    self._skicka(409, {"fel": "Placeringsfilen ändrades sedan sidan läste den; ingenting sparades", "mtime": mtime()})
            elif self.path == "/api/fokus":
                skriv_fokus(kropp.get("objekt"), kropp.get("ny"))
                self._skicka(200, {})
            elif self.path == "/api/paket":
                import projektmapp
                kontrollera_projekt(kropp.get("projekt"))
                if kropp.get("data") and not self._spara_fran_sidan(kropp):
                    return
                r = projektmapp.paket(sys.modules[__name__], las_placering(), kropp.get("sort"), godkann_namn=bool(kropp.get("godkann_namn")),
                                      sparad=lambda: _SENAST.update(post=(mtime(), kropp.get("klient"))))
                import foljder
                self._skicka(200, {**r, "mtime": mtime(), "foljder": foljder.vid_export(CFG.get("_fil"))})
            elif self.path == "/api/foljder":
                import foljder
                fil = CFG.get("_fil")
                d = foljder.status(Path(fil).parent) if fil else {"status": "ej_kord"}
                self._skicka(200, {**d, "text": foljder.utskrift(d)})
            elif self.path == "/api/export":
                kontrollera_projekt(kropp.get("projekt"))
                if "data" in kropp and not isinstance(kropp["data"], dict):
                    raise ValueError("Exporten nekades: data är ingen ritning")
                if kropp.get("data") and not self._spara_fran_sidan(kropp):
                    return
                import namnkontroll
                import utlamning
                with skrivlas():
                    pl = las_placering()
                    fore = copy.deepcopy(pl)
                    forberedd = utlamning.hinder(sys.modules[__name__], pl, bool(kropp.get("godkann_namn")))
                    if pl != fore:      # skriv bara när något ändrats, annars ser sidorna en ändring utifrån
                        spara_placering(pl)
                        _SENAST["post"] = (mtime(), kropp.get("klient"))
                bak = las_bakgrund()
                dxf = exportera_dxf(pl, bak)
                pdf = exportera_pdf(pl, bak)
                csv_fil = exportera_material_csv(pl)
                kodkopplingar.skriv_json(sys.modules[__name__], pl, PDF_FIL.with_name(PDF_FIL.stem + "_metadata.json"))
                kabel_csv = exportera_kabellista_csv(pl)
                exportera_kabellista_pdf(pl)
                objekt_csv = exportera_objektlista_csv(pl)
                enlinje_pdf = exportera_enlinje_pdf(pl)
                stallverk_ut = exportera_stallverk(pl)
                reg = handlingsregister(pl)
                huvudledning_pdf = exportera_huvudledning_pdf(pl) if any(x["id"] == HUVUDLEDNING and x["med"] for x in reg) else None
                hf_fil, hf_varn = "", []
                try:
                    if any(x["id"] == "ljusberakning" and x["med"] for x in reg):
                        rad_pdf(pl)                    # ljusberäkningens rad i förteckningen ska ha en fil bakom sig
                    hf_fil = str(skriv_handlingsforteckning(pl, reg) or "")
                except (ValueError, OSError, ImportError) as e:    # Vagrad: Word-filen är öppen eller har rader OpenElplan inte skapar
                    hf_varn = [f"Handlingsförteckningen skrevs inte: {e}"]
                ram, T = export_ram(pl)
                import foljder
                namnkontroll.bokfor(sys.modules[__name__], forberedd, "export")
                self._skicka(200, {"namn": forberedd["rad"], "foljder": foljder.vid_export(CFG.get("_fil")), "dxf": str(dxf), "pdf": str(pdf), "csv": str(csv_fil),
                                   "kabellista": str(kabel_csv) if kabel_csv else "",
                                   "objektlista": str(objekt_csv) if objekt_csv else "",
                                   "enlinje": str(enlinje_pdf) if enlinje_pdf else "",
                                   "stallverk": [str(p) for p in stallverk_ut] if stallverk_ut else [],
                                   "huvudledning": str(huvudledning_pdf) if huvudledning_pdf else "",
                                   "handlingsforteckning": hf_fil,
                                   "ram": ram, "bara_e": bara_el(pl),
                                   "passmarken": [[n, round(t_pa(T, p[0], p[1])[0]), round(t_pa(T, p[0], p[1])[1])]
                                                  for n, p in passpunkter(bak)]
                                   if (pl.get("meta") or {}).get("export_passmarken") else [],
                                   "papper": papper_for(pl, bak)[0],
                                   "varningar": varningar(pl) + hf_varn, "mtime": mtime()})
            elif self.path == "/api/handlingar":
                self._skicka(200, {"rader": handlingsregister(kropp["data"]), "forteckning": Path(CFG.get("handlingsforteckning") or "").name})
            elif self.path == "/api/rutter":
                self._skicka(200, gruppledningar(kropp["data"]))
            elif self.path == "/api/tjockisar":
                self._skicka(200, ledningsdelar(kropp["data"]))
            elif self.path == "/api/metadata":
                self._skicka(200, kodkopplingar.objektpost(sys.modules[__name__], kropp["data"], int(kropp["i"])))
            elif self.path == "/api/material":
                self._skicka(200, material(kropp["data"]))
            elif self.path == "/api/kabellista":
                rader = kabellista(kropp["data"])
                self._skicka(200, {"rader": rader, "fotnot": kabellista_fotnot(kropp["data"]), "langsta": langsta_vagar(kabellista(utan_paslag(kropp["data"])) if kabelpaslag(kropp["data"]) else rader)})
            elif self.path == "/api/losa_trad":
                pl = kropp["data"]
                tilldela_id(pl)
                self._skicka(200, {"fynd": losa_trad(pl)})
            elif self.path == "/api/stallverk/bild":
                self._skicka(200, stallverk_bild(kropp["data"]))
            elif self.path == "/api/stallverk/fotavtryck":
                self._skicka(200, {"fotavtryck": stallverk_fotavtryck(kropp["data"])})
            elif self.path == "/api/littera":
                self._skicka(200, littera_alla(kropp["data"]))
            elif self.path == "/api/etiketter":
                d_, b_ = kropp["data"], kropp.get("blad") or None
                lista_, marken_ = [], []
                with berakningsminne():      # etiketter, bollar och hänvisningar räknar om samma ledningar; här räknas de en gång
                    self._skicka(200, {"etiketter": etikettlagen(d_, blad=b_, marken=marken_), "kabelmarken": marken_,
                                       "bollar": skarmbollar(d_, b_, lista_), "bollista": lista_,
                                       "hanvisningar": skarmhanvisningar(d_, b_), "vy": skarmens_vy(d_, b_),
                                       "utanpa": [i for i, o_ in enumerate(d_.get("objekt", [])) if objekt_utanpa(o_, d_) and not _montage_val(o_)]})
            elif self.path == "/api/ljus":
                self._skicka(200, ljus(kropp["data"]))
            elif self.path == "/api/ljus_rad/start":
                self._skicka(200, rad_start(kropp["data"]))
            elif self.path == "/api/ljus_rad/status":
                self._skicka(200, rad_status(kropp["data"]))
            elif self.path == "/api/ljus_rad/avbryt":
                self._skicka(200, rad_avbryt())
            elif self.path == "/api/ljus_rad/pdf":
                self._skicka(200, {"pdf": str(rad_pdf(kropp["data"]))})
            elif self.path == "/api/gruppera":
                pl = kropp["data"]
                info = gruppera_uttag(pl)
                self._skicka(200, {"objekt": pl["objekt"], "grupper": pl["grupper"], "info": info,
                                   "per_kabel": UTTAG_PER_KABEL})
            elif self.path == "/api/gruppera_belysning":
                pl = kropp["data"]
                info = gruppera_belysning(pl)
                self._skicka(200, {"objekt": pl["objekt"], "grupper": pl["grupper"], "info": info})
            elif self.path == "/api/gruppera_styrning":
                pl = kropp["data"]
                info = gruppera_styrning(pl)
                self._skicka(200, {"objekt": pl["objekt"], "grupper": pl["grupper"], "info": info})
            elif self.path == "/api/kabelberakning":
                self._skicka(200, kabelberakning(kropp))
            elif self.path == "/api/egenkontroll/satt":
                lage = kropp.get("lage")
                if lage not in ("oppen", "klar", "et"):
                    raise ValueError("lage måste vara oppen, klar eller et")
                self._skicka(200, {"andrade": egenkontroll_satt(kropp.get("nyckel"), lage, kropp.get("avsnitt"))})
            elif self.path == "/api/egenkontroll/skapa":
                self._skicka(200, {"lades_till": egenkontroll_skapa()})
            elif self.path == "/api/ifc_export":
                self._skicka(200, ifc_export_nu())
            elif self.path == "/api/tb/bygg":
                self._skicka(200, tb_bygg(bool(kropp.get("skriv_over"))))
            elif self.path == "/api/egenkontroll/pdf":
                fil = egenkontroll_pdf(las_placering())
                self._skicka(200, {"fil": str(fil), "namn": Path(fil).name})
            elif self.path == "/api/oppna":
                if self._utifran():
                    raise ValueError("Mappen kan bara öppnas på datorn där programmet körs")
                if kropp.get("vad") == "egenkontroll_pdf":
                    f = Path(str(CFG.get("egenkontroll_pdf") or ""))
                    if not CFG.get("egenkontroll_pdf") or not f.exists():
                        raise ValueError("Egenkontroll-PDF:en är inte skriven än")
                    oppna_i_systemet(f)
                elif kropp.get("vad") == "armaturforteckning":
                    f = armaturforteckning_fil()
                    if f is None or not f.exists():
                        raise ValueError("Armaturförteckningens Word-fil finns inte" + (f": {f}" if f else " (projektet anger ingen)"))
                    oppna_i_systemet(f)
                elif kropp.get("vad") == "handlingsforteckning":
                    f = handlingsforteckning_fil()
                    if f is None or not f.exists():
                        raise ValueError("Handlingsförteckningens Word-fil finns inte" + (f": {f}" if f else " (projektet anger ingen)"))
                    oppna_i_systemet(f)
                else:
                    oppna_i_systemet(UTSKRIFTER if kropp.get("vad") == "pdf" else MODELL)
                self._skicka(200, {"ok": True})
            else:
                self._skicka(404, {"fel": "finns inte"})
        except FelProjekt as e:
            self._skicka(409, {"fel": str(e), "projektbyte": True})
        except ValueError as e:
            self._skicka(400, {"fel": str(e)})
        except Exception as e:      # noqa: BLE001
            paket = saknat_paket(e)
            self._skicka(400 if paket else 500, {"fel": paket or f"{type(e).__name__}: {e}"})


SJALVSTANDIG = False     # sant vid --projekt/--rot: byten och nya projekt skrivs inte till senaste.txt


def main():
    global PORT, ADRESS, VEM, PROJEKT_ROT, SJALVSTANDIG
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bygg", action="store_true", help="bygg om bakgrunden ur underlagets PDF och avsluta")
    ap.add_argument("--granskning", action="store_true", help="en PDF per handling till projektets granskningsmapp (förra omgången flyttas till old)")
    ap.add_argument("--leverans", action="store_true", help="en daterad leveransmapp och zip; sätter stämpeldatum om det saknas")
    ap.add_argument("--skede", default="", help="rutan HANDLING i namnrutan, till exempel BH (med --leverans eller --granskning)")
    ap.add_argument("--status", default="", help="statusrutan, till exempel För granskning eller Godkänd (med --leverans eller --granskning)")
    ap.add_argument("--export", action="store_true", help="exportera DXF och PDF ur nuvarande placering och avsluta")
    ap.add_argument("--ingen-webblasare", action="store_true")
    ap.add_argument("--gruppkabel", action="store_true", help="visa kabelarean per grupp (säkring, längd, felbortkoppling) och avsluta; med --skriv sätts kabeln för grupper utan angiven kabel")
    ap.add_argument("--skriv", action="store_true", help="med --gruppkabel: skriv kablarna i placeringen")
    ap.add_argument("--ljusrum", action="store_true", help="skriv ljusberäkningen för bostadsrummen (ljusrum i projektfilen) och avsluta")
    ap.add_argument("--reflexer", action="store_true", help="med --ljusrum: räkna även med reflexer (Radiance, minuter)")
    ap.add_argument("--lumen", type=float, help="med --ljusrum: vad händer om armaturerna har detta ljusflöde (lm per armatur)")
    ap.add_argument("--takhojd", type=float, help="med --ljusrum: vad händer om takhöjden är denna (mm)")
    ap.add_argument("--flytta", action="append", help="med --ljusrum: vad händer om armaturen ID flyttas: ID=x,y (mm); kan upprepas")
    ap.add_argument("--mal", action="append", help="med --ljusrum: luxmål per yta eller rum: NAMN=lux; kan upprepas")
    ap.add_argument("--ljusbild", metavar="FIL.pdf", help="med --ljusrum: skriv planbilden (lux per punkt, armaturer, förklaring, måttstock) som A4-PDF")
    ap.add_argument("--nodljus", action="store_true", help="skriv nödljusberäkningen (nodljus i projektfilen: utrymningsväg, platser som ska belysas, skyltar, behov) och avsluta; --lumen, --flytta och --lagg gäller som vad-händer-om")
    ap.add_argument("--nodljusbild", metavar="FIL.pdf", help="med --nodljus: skriv planbilden och förutsättningarna som A4-PDF")
    ap.add_argument("--lagg", action="append", help="med --nodljus: vad händer om en nödljusarmatur läggs till: x,y,optik (optik x eller y); kan upprepas")
    ap.add_argument("--normcentral", metavar="CENTRAL-ID", help="lägg normprodukterna i centralen (id, t.ex. AC201-02) och skriv apparatplanen som A3-PDF till --ut och avsluta")
    ap.add_argument("--ut", metavar="FIL.pdf", help="med --normcentral: PDF-fil att skriva")
    ap.add_argument("--effekt", action="store_true", help="skriv effektsammanställningen (belastningsuppskattningen) ur placeringen och avsluta; inställningarna står i projektfilen under effektsammanstallning")
    ap.add_argument("--trots-littera", action="store_true", help="med --export: exportera fast numreringen av armaturerna inte stämmer (en arbetsexport som inte går ut)")
    ap.add_argument("--namnkontroll", action="store_true", help="jämför dagens namn med det som lämnats ut; skriver ingenting")
    ap.add_argument("--godkann-namn", action="store_true", help="med --export, --granskning, --leverans: ändrade namn är avsiktliga; det loggas i namnfacit")
    ap.add_argument("--dra-om", metavar="GRUPP", help="släpp gruppens bundna kedjeordning så att den dras om; ändrade kabelnummer får godkännas vid nästa export")
    ap.add_argument("--kontroll", action="store_true", help="skriv Lösa trådar och varningarna som JSON och avsluta (ingen server behövs)")
    ap.add_argument("--skap", action="store_true", help="lägg eller märk uttagen vid skåpen på arkitektens plan (DM, K/F, VS/M, KM)")
    ap.add_argument("--skap-torr", action="store_true", help="som --skap men sparar inget")
    ap.add_argument("--recept-lar", nargs=2, metavar=("RUM", "NAMN"), help="spara rummets innehåll som recept (hållpunkt: KM på planen)")
    ap.add_argument("--recept-fyll", metavar="NAMN", help="lägg receptet i alla rum med samma klasskod")
    ap.add_argument("--underlag", action="store_true", help="jämför underlaget med det sparade läget och visa vad som skulle ändras; sparar läget första gången")
    ap.add_argument("--underlag-tillampa", action="store_true", help="som --underlag, men flyttar det som har en tydlig koppling och sparar det nya läget")
    ap.add_argument("--underlag-spara", action="store_true", help="spara dagens underlag som nytt jämförelseläge utan att ändra något")
    ap.add_argument("--innehall", action="store_true", help="jämför varje rum med posten för rumstypen (rumsinnehall.json); ritar inget")
    ap.add_argument("--fragor", action="store_true", help="saknade mått, antagandena i stället och frågorna till arkitekt eller beställare")
    ap.add_argument("--torr", action="store_true", help="med --recept-fyll och --dorrar: visa men spara inte")
    ap.add_argument("--dorrar", action="store_true", help="koppla dörrbeteckningarna på planen till rummen, med mått ur projektfilens dorrtyper")
    ap.add_argument("--klasskoder-torr", action="store_true", help="som --klasskoder men sparar inget")
    ap.add_argument("--klasskoder", action="store_true", help="sätt rummens klasskod ur namnet där den saknas")
    ap.add_argument("--varfor", metavar="ID", help="visa varför: ett objekts höjd och källor, eller vilka objekt en regel styr")
    ap.add_argument("--kopplingar", action="store_true", help="följ hänvisningarna mellan datafilerna och visa de brutna")
    ap.add_argument("--regler", action="store_true", help="visa vilka uttag som följer höjdreglerna (regler.json och meta.regler)")
    ap.add_argument("--regler-slapp", action="store_true", help="slå på reglerna och ta bort egna höjder som är lika med regelns")
    ap.add_argument("--placera", action="store_true", help="flytta rader, ensamma uttag och takarmaturer till regelmåtten, spara och avsluta")
    ap.add_argument("--placera-torr", action="store_true", help="visa vad --placera skulle flytta, utan att spara")
    ap.add_argument("--rikta", metavar="ID,ID|alla", help="rikta uttag och väggarmaturer (inte strömställare) mot närmaste vägg, spara och avsluta")
    ap.add_argument("--fokus", action="store_true", help="skriv ut vilket objekt som är markerat på skärmen, de senaste "
                                                         "klicken i ordning och de senaste ändringarna sidan sparat, och avsluta (CC läser det här)")
    ap.add_argument("--projekt", help="projektfil (elplan_projekt.json) eller projektmapp; utan: senast använda i "
                                      "servern, standarduppdraget (STANDARD_UPPDRAG) för --bygg/--export")
    ap.add_argument("--rot", help=f"lokal mapp för uppladdningar och äldre lokala projekt (standard {PROJEKT_ROT})")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--databas", default=os.environ.get("ELPLAN_DATABAS", ""), metavar="FIL", help="SQLite-fil (på en lokal "
                    "disk, inte i en synkad mapp): varje ändring sparas med vem och när, går att återställa och att fråga mot")
    ap.add_argument("--vem", default="", help="namnet som står i historiken för det som sparas")
    ap.add_argument("--hamta", metavar="FIL", help="skriv en egen arbetskopia av ritningen (för en AI eller ett skript) och avsluta")
    ap.add_argument("--lamna", metavar="FIL", help="slå ihop arbetskopians ändringar med ritningen och avsluta; ange --vem")
    ap.add_argument("--historik", action="store_true", help="med --databas: visa projektets ändringar och avsluta")
    ap.add_argument("--aterstall", type=int, metavar="NR", help="med --databas: lägg tillbaka version NR och avsluta")
    ap.add_argument("--mangder", action="store_true", help="med --databas: antal per symbol i alla projekt och avsluta")
    ap.add_argument("--databas-kopia", metavar="FIL", help="med --databas: säkerhetskopiera databasen och avsluta")
    ap.add_argument("--adress", default="", metavar="NAMN", help="webbnamn som en andra användare når programmet på, genom en "
                    "tunnel framför (till exempel Cloudflare Tunnel med Access, eller Tailscale). Programmet lyssnar fortfarande bara "
                    "på den här datorn och har ingen egen inloggning: tunneln måste kräva den")
    ap.add_argument("--material-sok", "--material-sök", dest="material_sok", metavar="ORD", help="sök i materialregistret: artikel, serie, E-nummer, BIP eller ATL")
    ap.add_argument("--materialkoll", action="store_true", help="kontrollera materialregistret och projektets val, och avsluta")
    ap.add_argument("--serier", action="store_true", help="visa brytarserier och sortiment att välja mellan och avsluta")
    ap.add_argument("--serie", "--brytarserie", dest="brytarserie", metavar="ID", help="välj projektets brytarserie eller central (id ur --serier; ingen tar bort valen), visa luckorna och avsluta")
    ap.add_argument("--maxa", action="store_true", help="visa vilken skala och vilket papper som får planen att fylla bladet (aktivt projekt) och avsluta")
    ap.add_argument("--nytt", metavar="FIL", help="lägg upp nytt projekt ur en underlags-PDF, -DWG eller -DXF och avsluta")
    ap.add_argument("--visa-mm", help="planytan i verklig mm i filens koordinater: x0,y0,x1,y1 (DWG/DXF; standard hela ritningen)")
    ap.add_argument("--bort", help="lager som inte ska med, kommaseparerade (DWG/DXF; standard: frusna och avstängda lager)")
    ap.add_argument("--enhet", choices=["auto", "mm", "cm", "m"], help="ritningsenhet (DWG/DXF; standard: enligt filen)")
    ap.add_argument("--namn", help="projektnamn (med --nytt)")
    ap.add_argument("--nr", default="", help="projektnummer (med --nytt)")
    ap.add_argument("--uppdrag", action="store_true", help="med --nytt: skapa ett uppdrag (projektmapp + datamapp, kräver --nr som 26-12), inte ett lokalt projekt")
    ap.add_argument("--kund", default="", help="beställare (med --nytt --uppdrag)")
    ap.add_argument("--kort", default="", help="kortnamn till filnamnen, t.ex. Skolan1 (med --nytt --uppdrag; standard ur namnet)")
    ap.add_argument("--koppla", default="", help="med --nytt --uppdrag: trädmappens namn för ett uppdrag som redan finns i projektmappen och datamappen")
    ap.add_argument("--skala", type=float, help="underlagets ritningsskala, nämnaren (med --nytt; krävs för PDF utan --kal)")
    ap.add_argument("--ritningsskala", type=float, help="skala för utritningen, standard samma som underlaget")
    ap.add_argument("--visa-pt", help="planytan i PDF-punkter: x0,y0,x1,y1 (y nedåt, som i PDF) (med --nytt)")
    ap.add_argument("--kal", help="kalibrering ax,ay,bx,by,verkligt_mm: två PDF-punkter med känt avstånd (med --nytt)")
    ap.add_argument("--sb11", action="store_true", help="med --export: lagernamn enligt SB 11 i DXF:en (tabellen i sb11_lager.json)")
    ap.add_argument("--symboler", action="store_true", help="lista symbolernas id (fältet «typ») och avsluta")
    ap.add_argument("--material", action="store_true", help="skriv materiallistan för projektet och avsluta")
    ap.add_argument("--lagg-in", metavar="FIL.json", help="lägg in rum, objekt och grupper ur en JSON-fil och avsluta")
    a = ap.parse_args()
    PORT = a.port
    VEM = a.vem.strip()
    if VEM:
        _VEM.namn = VEM
    if a.databas:
        oppna_databas(a.databas)
    elif a.historik or a.aterstall or a.mangder or a.databas_kopia:
        sys.exit("Fel: ange databasen med --databas FIL")
    ADRESS = a.adress.strip().lower().removeprefix("https://").removeprefix("http://").rstrip("/")
    if a.rot:
        PROJEKT_ROT = Path(a.rot)
    SJALVSTANDIG = bool(a.projekt or a.rot)
    if a.fokus:
        sys.exit(visa_fokus())
    if a.nytt:
        if not a.namn:
            sys.exit("--nytt kräver --namn")
        fil = Path(a.nytt)
        if a.skala is None and fil.suffix.lower() == ".pdf" and not a.kal:
            sys.exit("--nytt med en PDF kräver --skala (till exempel 50) eller --kal. Skalan gissas aldrig.")
        a.skala = a.skala or 100
        try:
            up = underlag_ladda(fil.name, fil.read_bytes())
        except (ValueError, OSError) as e:
            sys.exit(f"Fel: {e}")
        k = {"id": up["id"], "namn": a.namn, "projektnr": a.nr, "skala": a.skala, "ritningsskala": a.ritningsskala}
        if a.uppdrag:
            k.update({"uppdrag": True, "kund": a.kund, "kort": a.kort, "koppla": a.koppla})
        if up.get("typ") == "cad":
            if a.visa_mm:
                k["visa_mm"] = [float(v) for v in a.visa_mm.split(",")]
            if a.bort is not None:
                k["ej"] = [t for t in a.bort.split(",") if t]
            if a.enhet:
                k["enhet"] = a.enhet
            print(f"Läste {up['namn']}: {up['vektorobjekt']} linjer, enhet {up['enhet_text']}, "
                  f"fönster {up['fonster_mm']} mm, hoppade över {up['hoppade'] or 'inget'}")
        else:
            if not a.visa_pt:
                sys.exit("--nytt med en PDF kräver --visa-pt")
            k["visa_pt"] = [float(v) for v in a.visa_pt.split(",")]
            if a.kal:
                v = [float(t) for t in a.kal.split(",")]
                k["kalibrering"] = {"a": v[0:2], "b": v[2:4], "verklig_mm": v[4]}
        try:
            sokvag = underlag_bygg(k)
        except ValueError as e:
            sys.exit(f"Fel: {e}")
        oppna_projekt(sokvag, spara_senaste=not SJALVSTANDIG)
        d = sakra_bakgrund()
        print(f"Projekt upplagt: {sokvag}\nBakgrund: {len(d['figurer'])} figurer, {len(d['texter'])} texter, planyta "
              f"{d['visa'][2] - d['visa'][0]:.0f} x {d['visa'][3] - d['visa'][1]:.0f} mm, kontroll {d['kontroll']}")
        return
    if a.projekt:
        oppna_projekt(a.projekt, spara_senaste=False)
    elif not (a.bygg or a.export or a.granskning or a.leverans or a.kontroll or a.namnkontroll or a.dra_om or a.symboler or a.material or a.lagg_in or a.rikta or a.placera or a.placera_torr or a.regler or a.regler_slapp or a.skap or a.skap_torr or a.klasskoder or a.klasskoder_torr or a.recept_lar or a.recept_fyll or a.dorrar or a.fragor or a.innehall or a.underlag or a.underlag_tillampa or a.underlag_spara or a.varfor or a.kopplingar or a.serier or a.brytarserie or a.material_sok or a.materialkoll):
        try:
            s = senaste_fil().read_text(encoding="utf-8").strip() if senaste_fil().exists() else ""
            oppna_projekt(s if s and Path(s).exists() else "", spara_senaste=False)
        except OSError:
            oppna_projekt("", spara_senaste=False)
    else:
        oppna_projekt("", spara_senaste=False)
    if NAV and DATABAS is not None and os.environ.get("ELPLAN_NAVIDFIL"):
        till_databas()
        Path(os.environ["ELPLAN_NAVIDFIL"]).write_text(db_nyckel(), encoding="utf-8")
    if a.hamta:
        data = hamta_arbetskopia(a.hamta)
        print(f"Arbetskopia med {len(data.get('objekt') or [])} objekt: {a.hamta}\nÄndra i den och kör sedan --lamna {a.hamta} --vem <namn>")
        return
    if a.lamna:
        n, byt, notiser = lamna_arbetskopia(a.lamna)
        for text in notiser:
            print(f"OBS: {text}")
        for gammalt, nytt in (byt.get("id") or {}).items():
            print(f"OBS: id {gammalt} var redan taget och heter nu {nytt}")
        for gammalt, nytt in (byt.get("grupp") or {}).items():
            print(f"OBS: grupp {gammalt} var redan tagen och heter nu {nytt}")
        print(f"Inlämnat: {n} ändringar i ritningen. {a.lamna} visar nu det gemensamma läget.")
        return
    if a.historik:
        for h in historik(200):
            print(f"{h['nr']:>5}  {h['tid']}  {h['vem']:<16} {h['vad']}")
        return
    if a.aterstall:
        nu, data = aterstall(a.aterstall)
        logga_andringar(nu, data, kalla="återställning")
        print(f"Version {a.aterstall} är tillbaka: {len(data.get('objekt') or [])} objekt. Läget före ligger kvar i historiken.")
        return
    if a.mangder:
        for m in mangder():
            print(f"{m['antal']:>6}  {m['namn']:<48} {m['projekt']}")
        return
    if a.databas_kopia:
        DATABAS.kopiera_till(a.databas_kopia)
        print(f"Databasen kopierad till {a.databas_kopia}")
        return
    if any((a.rikta, a.recept_fyll, a.dorrar, a.klasskoder, a.skap, a.skriv, a.lagg_in, a.export, a.granskning, a.leverans)):
        lasning = skrivlas()
        lasning.__enter__()      # släpps när kommandot avslutas
    if a.rikta:
        bak, pl = sakra_bakgrund(), las_placering()
        utan_id = sum(not o.get("id") for o in pl.get("objekt", []))
        tilldela_id(pl)      # ett skript eller en AI kan ha skrivit objekt utan id direkt i filen
        ids = [i.strip() for i in a.rikta.split(",") if i.strip()]
        if ids == ["alla"]:
            ids = [o["id"] for o in pl.get("objekt", []) if o.get("id") and not o.get("bef") and (_symbolkarta().get(o.get("typ")) or {}).get("mot_vagg")]
        klara, kvar = rikta_mot_vagg(pl, ids, bak.get("figurer", []))
        if klara or utan_id:
            spara_placering(pl)
        print(json.dumps({"riktade": klara, "inte_riktade": kvar}, ensure_ascii=False))
        return
    if a.underlag or a.underlag_tillampa or a.underlag_spara:
        print(underlag_rapport(tillampa=a.underlag_tillampa, spara=a.underlag_spara))
        return
    if a.innehall:
        import rumsinnehall
        pl = las_placering()
        klasskoder_ur_namn(pl)          # bara i minnet, placeringen sparas inte
        ut, utan = rumsinnehall.jamfor(pl, CFG.get("verksamhet"))
        for p in ut:
            print(f"{p['rum']} ({p['post']}, {p['underlag']} rum i underlaget): " + (", ".join(f"{t} saknas {n}" for t, n in p["saknas"].items()) or "inget saknas"))
        if utan:
            print("Utan post:", ", ".join(utan))
        return
    if a.fragor:
        print(forutsattningar_rapport(las_placering())[1])
        return
    if a.recept_lar or a.recept_fyll or a.dorrar:
        pl = las_placering()
        if a.recept_lar:
            r = recept_lar(pl, a.recept_lar[0], a.recept_lar[1])
            rapport = {"recept": r["namn"], "objekt": len(r["objekt"])}
        elif a.recept_fyll:
            rapport = recept_fyll(pl, a.recept_fyll)
            if rapport["fyllda"] and not a.torr:
                spara_placering(pl)
        else:
            rapport = dorrar_in(pl)
            if rapport and not a.torr:
                spara_placering(pl)
        print(json.dumps(rapport, ensure_ascii=False, indent=1))
        return
    if a.material_sok or a.materialkoll:
        import materialregister
        if a.material_sok:
            for p in materialregister.sok(a.material_sok):
                koder_ = " ".join(x for x in (p["bip"] and "BIP " + "/".join(p["bip"]), p["atl"] and "ATL " + "/".join(p["atl"])) if x)
                print(" | ".join(x for x in (p["tillverkare"], p["artikelnr"], p["e_nr"] and "E " + p["e_nr"], p["namn"][:90], p["serie"] or p["kalla"], p["sida"] and f"s. {p['sida']}", koder_) if x))
            return
        r = materialregister.kontroll(sys.modules[__name__], las_placering())
        for namn in ("fel", "luckor"):
            print(f"{namn.upper()}: {len(r[namn])}")
            for x in r[namn]:
                print("  " + x)
        return
    if a.serier or a.brytarserie:
        alla, roller = kodkopplingar.serier(), kodkopplingar.serier()["roller"]
        if a.brytarserie:
            if a.brytarserie != "ingen" and a.brytarserie not in [s["id"] for s in alla["serier"]]:
                raise SystemExit(f"Okänd serie: {a.brytarserie}. Se --serier.")
            pl = las_placering()
            meta = pl.setdefault("meta", {})
            val = meta.setdefault("serier", {})
            if a.brytarserie == "ingen":
                val.clear()
            else:
                val[next(s["slag"] for s in alla["serier"] if s["id"] == a.brytarserie)] = a.brytarserie
            spara_placering(pl)
            print(f"Vald serie: {a.brytarserie}")
            for r in material(pl):
                if "serien" in r["anm"]:
                    print(f"  {r['post']}: {r['anm']}")
            return
        for s in alla["serier"]:
            saknas = [d["namn"] for r, d in roller.items() if r not in s["roller"]]
            print(f"{s['id']}: {s['tillverkare']} {s['namn']}, {len(s['roller'])} av {len(roller)} roller ifyllda. {s['lank']}")
            if saknas and s["roller"]:
                print("    saknas: " + ", ".join(saknas))
        for s in alla["sortiment"]:
            print(f"{s['slag']}: {s['tillverkare']} {s['lank']}")
        return
    if a.klasskoder or a.klasskoder_torr:
        pl = las_placering()
        rapport = klasskoder_ur_namn(pl)
        if rapport["satta"] and a.klasskoder:
            spara_placering(pl)
        print(json.dumps(rapport, ensure_ascii=False, indent=1))
        return
    if a.skap or a.skap_torr:
        pl = las_placering()
        rapport = skap_uttag(pl)
        if a.skap:
            tilldela_id(pl)
            spara_placering(pl)
        print(json.dumps({"antal": {k: len(v) for k, v in rapport.items()}, "sparat": bool(a.skap), "rader": rapport}, ensure_ascii=False, indent=1))
        return
    if a.varfor or a.kopplingar:
        import regler
        if a.kopplingar:
            print(regler.kopplingar_text())
        if a.varfor:
            print(varfor(las_placering(), a.varfor))
        return
    if a.regler or a.regler_slapp:
        pl = las_placering()
        tilldela_id(pl)
        rapport = regler_rapport(pl, slapp=a.regler_slapp)
        if a.regler_slapp:
            spara_placering(pl)
        print(json.dumps(rapport, ensure_ascii=False, indent=1))
        return
    if a.placera or a.placera_torr:
        bak, pl = sakra_bakgrund(), las_placering()
        tilldela_id(pl)
        hoppade = []
        andringar = utplacering_forslag(pl, bak.get("figurer", []), bak.get("lagernamn"), hoppade)
        if a.placera and andringar:
            try:
                import bostad
                bostad.flytta({"rum": [], "oppningar": []}, pl.get("objekt", []), andringar)     # skälet följer med flytten
            except ImportError:
                lage = {f["id"]: f for f in andringar}
                for o in pl.get("objekt", []):
                    if o.get("id") in lage:
                        o["x"], o["y"] = lage[o["id"]]["x"], lage[o["id"]]["y"]
            spara_placering(pl)
        print(json.dumps({"flyttade" if a.placera else "skulle_flyttas": andringar, "inte_bedomda": hoppade}, ensure_ascii=False, indent=1))
        return
    if a.symboler:
        for s_ in sorted(symboler(), key=lambda s_: (s_.get("kategori") or "", s_["id"])):
            print(f"{s_['id']:<28} {s_.get('kategori') or '':<12} {s_.get('namn') or ''}")
        return
    if a.material:
        print(json.dumps(material(las_placering()), ensure_ascii=False, indent=1))
        return
    if a.lagg_in:
        pl = las_placering()
        try:
            rum_n, obj_n = lagg_in(pl, json.loads(Path(a.lagg_in).read_text(encoding="utf-8-sig")))
        except (OSError, ValueError) as e:
            sys.exit(f"Fel: {e}")
        spara_placering(pl)
        print(f"Inlagt: {rum_n} rum, {obj_n} objekt. Kör --rikta alla och --kontroll.")
        return
    if a.kontroll:
        sakra_bakgrund()
        pl = las_placering()
        import bibliotek, rumskrav
        land = bibliotek.varning_land()
        print(json.dumps({**({"obs": land} if land else {}),
                          "losa_tradar": [{"kategori": f["kategori"], "text": f["text"]} for f in losa_trad(pl)],
                          "varningar": okanda_typer(pl) + varningar(pl),
                          "inte_kontrollerat": rumskrav.inte_provat(pl)}, ensure_ascii=False, indent=1))
        return
    if a.ljusrum:
        if not CFG.get("ljusrum"):      # inget inställt: ritade rum med påhittade armaturer
            import ljus_auto
            print(ljus_auto.text(las_placering()))
            return
        over = {"lumen": a.lumen, "takhojd_mm": a.takhojd, "flytta": {}, "mal": {}}
        for f in a.flytta or []:
            try:
                i_, xy = f.split("=")
                over["flytta"][i_.strip()] = tuple(float(v) for v in xy.replace(";", ",").split(","))
                assert len(over["flytta"][i_.strip()]) == 2
            except (ValueError, AssertionError):
                sys.exit(f"--flytta ska vara ID=x,y (mm), fick «{f}»")
        for m_ in a.mal or []:
            try:
                n_, lx = m_.rsplit("=", 1)
                over["mal"][n_.strip()] = float(lx.replace(",", "."))
            except ValueError:
                sys.exit(f"--mal ska vara NAMN=lux, fick «{m_}»")
        poster = ljus_rum(las_placering(), {k: v for k, v in over.items() if v}, reflexer=a.reflexer, framsteg=(lambda t: print("  ...", t, file=sys.stderr)) if a.reflexer else None)
        print(ljus_rum_text(poster))
        if a.ljusbild:
            import ljus_rum_bild
            print("Planbild:", ljus_rum_bild.skriv_pdf(poster, a.ljusbild, {"projekt": f"{CFG.get('nr', '')} {CFG['namn']}".strip(), "status": (las_placering().get("meta") or {}).get("status", ""),
                                                                       "ritad_av": (las_placering().get("meta") or {}).get("ritad_av", "")}))
        return
    if a.nodljus:
        over = {"lumen": a.lumen, "flytta": {}, "lagg_till": []}
        for f_ in a.flytta or []:
            try:
                i_, xy = f_.split("=")
                over["flytta"][i_.strip()] = tuple(float(v) for v in xy.replace(";", ",").split(","))
                assert len(over["flytta"][i_.strip()]) == 2
            except (ValueError, AssertionError):
                sys.exit(f"--flytta ska vara ID=x,y (mm), fick «{f_}»")
        for l_ in a.lagg or []:
            try:
                x_, y_, o_ = l_.replace(";", ",").split(",")
                over["lagg_till"].append({"x": float(x_), "y": float(y_), "optik": o_.strip()})
            except ValueError:
                sys.exit(f"--lagg ska vara x,y,optik (mm, optik x eller y), fick «{l_}»")
        pl_ = las_placering()
        res = nodljus_beraknad(pl_, {k: v for k, v in over.items() if v})
        if res is None:
            sys.exit("Projektfilen har ingen post nodljus: nödljusberäkningen är inte påslagen för uppdraget.")
        mapp_ = str(Path(__file__).resolve().parent)
        if mapp_ not in sys.path:
            sys.path.insert(0, mapp_)
        import nodljus
        print(nodljus.text(res, f"Nödbelysning, {CFG['namn']}"))
        if a.nodljusbild:
            import nodljus_bild
            print("Planbild:", nodljus_bild.skriv_pdf(res, a.nodljusbild, {"projekt": f"{CFG.get('nr', '')} {CFG['namn']}".strip(), "status": (pl_.get("meta") or {}).get("status", ""),
                                                                           "ritad_av": (pl_.get("meta") or {}).get("ritad_av", ""), "rubrik": (pl_.get("meta") or {}).get("rubrik", "") or CFG["namn"]}))
        return
    if a.normcentral:
        pl = las_placering()
        c = next((x for x in enlinje_centraler(pl) if x.get("id") == a.normcentral), None)
        if c is None:
            sys.exit(f"Ingen central med id {a.normcentral} (finns: {', '.join(str(x.get('id')) for x in enlinje_centraler(pl))})")
        if not a.ut:
            sys.exit("--normcentral kräver --ut FIL.pdf")
        fil, varn = exportera_normcentral(pl, c, a.ut)
        print("Apparatplan:", fil)
        for v in varn:
            print("  -", v)
        return
    if a.effekt:
        cfg = CFG.get("effektsammanstallning")
        if not cfg:
            sys.exit("Projektfilen har ingen effektsammanstallning (antal_lagenheter, typlagenhet): effektsammanställningen är inte påslagen för uppdraget.")
        print(effekt_modul.text(effekt_modul.berakna(las_placering(), cfg), CFG["namn"]))
        return
    if a.gruppkabel:
        pl = las_placering()
        _kabelmotor()
        import kabeltabeller
        har = any(v[0] for v in kabeltabeller.R_CU.values())
        print(f"Projekt {CFG['namn']}: kabelarea per grupp (C-kurva, felbortkoppling på sträckan i plan, ZefM ej inräknad)")
        if not har:
            print("  STRÖMTÅLIGHETEN ÄR INTE KONTROLLERAD: fyll i kabeltabeller_egna.py ur din egen standard. Resistansen är räknad ur resistiviteten.")
        krav = grupp_kabelkrav(pl, utan_tabell=True)
        if not krav:
            print("  Inga grupper med säkring och känd längd (sätt säkring och rita centralen).")
        for g, k in krav.items():
            kab = str(pl.get("grupper", {}).get(g, {}).get("kabel") or "").strip()
            du = f"{spanningsfall_pct(k['area'], k['i_n'], k['langd_m'], k['fas']):.1f} %".replace(".", ",") if k["area"] else "-"
            vad = "kräver" if har else "utlösningen kräver minst"
            print(f"  {g:<4} {k['i_n']:g} A  {str(k['fas']) + '-fas' if k['fas'] else 'fas ej angiven'}  {k['langd_m']:>6.1f} m  {vad} {k['area'] or 'ingen klarar'} mm² (gräns {k['grans_m']} m, marginal {k['marginal_pct']} %)  spänningsfall vid full säkringsström {du}  angiven: {kabel_k3(kab) or '-'}")
        if a.skriv:
            andrade = grupp_kabel_skriv(pl)
            spara_placering(pl)
            print("Skrev:", ", ".join(f"{g} {kabel_k3(t)}" + (" (enfas antagen)" if ant else "") for g, t, ant in andrade) or "inget att skriva")
        return
    if a.maxa:
        print(f"Projekt {CFG['namn']}:\n" + maxa_text(las_placering(), las_bakgrund()))
        return
    if a.bygg:
        d = bygg_bakgrund()
        fv = CFG.get("forvantat") or {}
        txt = f" (förväntat {fv.get('bredd_mm')} x {fv.get('djup_mm')} mm)" if fv else ""
        print(f"Projekt {CFG['namn']}. Bakgrund byggd: {len(d['figurer'])} figurer. Kontrollmått{txt}: {d['kontroll']}")
        return
    if a.namnkontroll:
        import namnkontroll
        print(namnkontroll.rapport(sys.modules[__name__], las_placering()))
        return
    if a.dra_om:
        with skrivlas():
            pl = las_placering()
            d = (pl.get("meta") or {}).get("kabel_ordning") or {}
            if a.dra_om not in d:
                sys.exit(f"Gruppen {a.dra_om} har ingen bunden ordning. Bundna: {', '.join(sorted(d)) or 'inga'}")
            del d[a.dra_om]
            # direkt till filen: spara_placering skulle föra tillbaka bindningen från disken
            ersatt = PLACERING_FIL.with_suffix(".tmp")
            ersatt.write_text(json.dumps(pl, ensure_ascii=False, indent=1), encoding="utf-8")
            ersatt_fil(ersatt, PLACERING_FIL)
        print(f"{a.dra_om} dras om från centralen. Ändrade kabelnummer visas vid nästa export och får godkännas.")
        return
    if a.granskning or a.leverans:
        import projektmapp
        try:
            r = projektmapp.paket(sys.modules[__name__], las_placering(), "leverans" if a.leverans else "granskning", a.skede, a.status,
                                  godkann_namn=a.godkann_namn)
        except ValueError as e:
            sys.exit(str(e))
        print(f"{len(r['filer'])} filer i {r['mapp']}", *r["filer"], sep="\n  ")
        for t in (r["zip"], r["stampel"], *r["obs"]):
            if t:
                print(t)
        for t in r["inte_med"]:
            print("INTE MED:", t)
        import foljder
        if d := foljder.vid_export(CFG.get("_fil"), vanta=True):
            print(foljder.utskrift(d))
        return
    if a.export:
        import namnkontroll
        import utlamning
        with skrivlas():
            pl, bak = las_placering(), las_bakgrund()
            fore = copy.deepcopy(pl)
            try:      # exportvakten: utlämnade namn och armaturlittera (--trots-littera för en export som inte går ut)
                forberedd = utlamning.hinder(sys.modules[__name__], pl, a.godkann_namn, a.trots_littera)
            except namnkontroll.NamnAndrade as e:
                sys.exit(f"{e}\nStämmer ändringarna: --godkann-namn.")
            except ValueError as e:
                sys.exit(f"Exporten avbröts. {e}")
            if pl != fore:
                spara_placering(pl)
        if a.sb11:
            pl.setdefault("meta", {})["export_sb11"] = True
        print(f"Projekt {CFG['namn']}:", exportera_dxf(pl, bak), exportera_pdf(pl, bak))
        print("Metadata:", kodkopplingar.skriv_json(sys.modules[__name__], pl, PDF_FIL.with_name(PDF_FIL.stem + "_metadata.json")))
        # listorna skrivs med ritningen: en gammal kabellista får inte ligga bredvid en ny plan
        print("Listor:", exportera_material_csv(pl), exportera_kabellista_csv(pl), exportera_kabellista_pdf(pl),
              exportera_objektlista_csv(pl), exportera_enlinje_pdf(pl))
        namnkontroll.bokfor(sys.modules[__name__], forberedd, "export")
        for t in forberedd["besked"]:
            print("NAMN:", t)
        for v in varningar(pl):
            print("VARNING:", v)
        if nyare_underlagsfiler():
            print("VARNING: underlagsmappen har nyare filer än det sparade läget:", ", ".join(nyare_underlagsfiler()[:6]))
        r = underlag_andring()
        if r:
            import underlagsbevakning
            if underlagsbevakning.andrat(r[0]):
                print("VARNING: underlaget har ändrats sedan läget sparades; kör --underlag och se vad som påverkas.")
        import foljder
        if d := foljder.vid_export(CFG.get("_fil"), vanta=True):
            print(foljder.utskrift(d))
        return
    try:
        srv = Server(("127.0.0.1", PORT), Hanterare)
    except OSError as e:
        sys.exit(f"Port {PORT} är upptagen ({e}). Är elplan redan igång? Öppna http://127.0.0.1:{PORT}")
    url = f"http://127.0.0.1:{PORT}"
    if ADRESS:
        print(f"Tar även emot besök på {ADRESS}. Programmet har ingen egen inloggning: tunneln framför måste kräva den.", flush=True)
    print(f"elplan körs på {url}   (Ctrl+C avslutar)\nProjekt: {CFG['namn']}\nPlacering sparas i: {PLACERING_FIL}")
    if not a.ingen_webblasare:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as e:      # väntade fel (fil saknas eller är trasig, fel indata): en rad, ingen spårutskrift
        sys.exit(f"Fel: {e}")
    except ModuleNotFoundError as e:
        if not saknat_paket(e):
            raise
        sys.exit(f"Fel: {saknat_paket(e)}")
