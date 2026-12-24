# -*- coding: utf-8 -*-
"""DIALux-avstämningen som ett skript: STF ur OpenElplan → import i DIALux evo → platshållarna byts → beräkning → sparning → PDF.

 



Vad som skrivs i --mapp, aldrig över en befintlig fil (steget stf stannar om någon av dem finns):
  <namn>.stf, <namn>.evo (DIALux binder det importerade projektet dit) och <namn>_Rapport.pdf.
  Skärmbilder efter varje steg och kedja.json (tider per steg, resultat, vad som togs med) i
  %TEMP%\\dialux_kedja\\<namn>\\, så att inga extra filer hamnar i uppdragets mapp.
    Finns filen redan där avbryts
  PDF-steget utan att något sparas.

  Allt annat: skärmbild och stopp utan att något trycks.
  - Inga tangenter skickas; fält sätts via UI Automation och knappar trycks via UI Automation eller musklick på kända lägen.
  - En platshållare väljs genom klick på en av de rosa prickarna i 3D-vyn, som letas upp på en skärmbild (kamerans vinkel
    avgör var de hamnar)."""
import argparse
import faulthandler
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HER = os.path.dirname(os.path.abspath(__file__))
if HER not in sys.path:
    sys.path.insert(0, HER)
import dialux_styr as ds  # noqa: E402  (sätter DPI-medvetenhet före pywinauto)
from pywinauto import mouse  # noqa: E402

STEG = [("stf", 60), ("import", 180), ("byt", 150), ("val", 90), ("yta", 90), ("rutnat", 90), ("berakna", 300),
        ("spara", 90), ("pdf", 360)]
SVAR = [("Spara ändringar", "Nej"), ("montageposition", "Nej"), ("inte sparats", "Nej")]
IGNORERA = ("Potential", "Projektet sparades i", "element byttes")
RUTNAT_ADAPTIV = "Adaptive"
ETIKETTER = {"Medel": "em_lx", "Min": "emin_lx", "Max": "emax_lx", "Min./mellan": "uo", "Min./Max.": "emin_emax"}


class Stopp(Exception):
    pass


def klocka():
    return time.strftime("%H:%M:%S")


def bildmapp(namn):
    p = os.path.join(tempfile.gettempdir(), "dialux_kedja", namn)
    os.makedirs(p, exist_ok=True)
    return p


def stig(a, ext):
    return os.path.join(a.mapp, a.namn + ext)


def tillstandsfil(a):
    """"""
    return os.path.join(bildmapp(a.namn), "kedja.json")


def las_tillstand(a):
    p = tillstandsfil(a)
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {}


def skriv_tillstand(a, s):
    with open(tillstandsfil(a), "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=1)


def dialoger(w):
    ut = []
    for c in w.children():
        if c.element_info.control_type != "Window":
            continue
        if not c.descendants(control_type="Button"):
            continue  # verktygstips (Popup med ToolTip) och notiser har inga knappar
        txt = " ".join((e.window_text() or "") for e in c.descendants() if e.element_info.control_type in ("Text", "Edit"))
        ut.append((c, c.window_text() or "", txt))
    return ut


def hantera(w, tillat=(), ignorera=()):
    """Besvarar kända dialoger, låter tillåtna fönster stå (titel i tillat, text som innehåller något i ignorera),
    stannar vid allt annat. Antal besvarade."""
    n = 0
    for c, titel, txt in dialoger(w):
        if titel in tillat or any(i in txt for i in IGNORERA) or any(i in txt for i in ignorera):
            continue
        svar = next((k for d, k in SVAR if d in txt), None)
        if svar is None:
            raise Stopp(f"okänd dialog «{titel}»: {txt[:200]}")
        b = [x for x in c.descendants(control_type="Button") if x.window_text() == svar]
        if not b:
            raise Stopp(f"dialogen «{txt[:120]}» saknar knappen {svar}")
        b[0].invoke()
        print(f"  {klocka()} svarade {svar}: {txt[:90]}")
        n += 1
        time.sleep(2)
    return n


def huvud():
    w = ds.huvud()
    if w is None:
        raise Stopp("DIALux evo 14 är inte öppet")
    return w


def fram():
    """Lägger DIALux överst. Ett annat fönster över DIALux tar musklicken (2026-12-03: terminalen låg över Arkiv-menyn)."""
    import ctypes
    u = ctypes.windll.user32
    w = huvud()

    def overst():
        fg = u.GetForegroundWindow()
        return fg == w.handle or u.GetAncestor(fg, 3) == w.handle  # GA_ROOTOWNER: en dialog i DIALux räknas

    if not overst():
        try:
            w.set_focus()
        except Exception as e:
            print("  set_focus:", e)
        time.sleep(1.5)
    if not overst():
        raise Stopp("DIALux går inte att lägga överst")


def projekt_i_titel(w):
    return (w.window_text() or "").split(" - DIALux evo")[0].strip().rstrip("*")  # * = osparade ändringar


def text_med(w, del_, typ="Text"):
    return [e for e in w.descendants(control_type=typ) if del_ in (e.window_text() or "")]


# ---------------------------------------------------------------------------------------------------------------- steg

def steg_stf(a, s):
    import stf_export as se
    for ext in (".stf", ".evo", "_Rapport.pdf"):
        if os.path.exists(stig(a, ext)):
            raise Stopp(f"{stig(a, ext)} finns redan; välj ett annat --namn")
    s.clear()  # ett gammalt tillstånd med samma namn hör till en körning vars filer inte finns kvar
    pl = json.load(open(a.placering, encoding="utf-8"))
    modell = json.load(open(a.modell, encoding="utf-8"))
    text, info = se.stf_text(pl, modell, a.ldt, rumshojd_mm=a.rumshojd, namn=a.namn, rumsnamn=a.rumsnamn)
    se.skriv(text, stig(a, ".stf"))
    s.update(stf=stig(a, ".stf"), armaturer=info["armaturer"], artikel=info["armatur"]["artikel"],
             armatur=info["armatur"]["namn"], utanfor_rummet=info["utanfor_rummet"],
             ej_provad_rotation=info["ej_provad_rotation"], rumsnamn=a.rumsnamn)
    print(f"  {stig(a, '.stf')}: {info['armaturer']} armaturer, artikel {info['armatur']['artikel']}")
    if info["utanfor_rummet"]:
        print("  utanför rummet, inte med:", ", ".join(info["utanfor_rummet"]))
    if info["ej_provad_rotation"]:
        print("  OBS rotation ej prövad mot DIALux:", info["ej_provad_rotation"])


def steg_import(a, s):
    w = huvud()
    p = projekt_i_titel(w)
    if p.lower().endswith(".evo"):
        if not os.path.exists(p[:-4] + ".stf"):
            raise Stopp(f"DIALux har projektet {p} öppet, som inte är ett STF-projekt från CC. Stäng det först.")
    elif p and "DIALux" not in p:
        raise Stopp(f"okänt läge i DIALux: titeln «{w.window_text()}»")
    hantera(w)
    for m in ("Arkiv", "Importera", "STF-fil..."):
        if not ds.klicka(m, "MenuItem", w):
            raise Stopp(f"menyval {m} saknas")
        time.sleep(1.5 if m != "STF-fil..." else 3)
    d = [c for c in w.children() if c.element_info.control_type == "Window" and c.window_text() == "Ladda STF-fil"]
    if not d:
        raise Stopp("dialogen «Ladda STF-fil» kom inte")
    f = [e for e in d[0].descendants(control_type="Edit") if e.element_info.name == "Filnamn:"]
    if len(f) != 1:
        raise Stopp("fältet «Filnamn:» finns inte entydigt i «Ladda STF-fil»")
    f[0].set_edit_text(s["stf"])
    time.sleep(0.5)
    if f[0].get_value() != s["stf"]:
        raise Stopp(f"«Filnamn:» visar {f[0].get_value()!r}")
    b = [x for x in d[0].descendants(control_type="Button") if x.window_text() == "Öppna" and x.rectangle().width() > 40]
    b[0].invoke()
    print(f"  {klocka()} Öppna")
    for _ in range(60):
        time.sleep(2)
        w = huvud()
        hantera(w, tillat=("Ladda STF-fil",))
        st = text_med(w, "Platshållare för armatur")
        if st:
            n = int(re.search(r"(\d+)", st[0].window_text()).group(1))
            if n != s["armaturer"]:
                raise Stopp(f"DIALux visar {n} platshållare, STF-filen har {s['armaturer']}")
            print(f"  {klocka()} {st[0].window_text()}; titel {projekt_i_titel(w)}")
            return
    raise Stopp("importen gav ingen statusrad «Platshållare för armatur» inom 120 s")


def platshallare_pa_skarm(max_antal=8):
    """Skärmlägen för platshållarnas rosa prickar i 3D-vyn, flest pixlar först. Färgen mätt 2026-12-03:
    RGB ungefär (194–206, 61–65, 106–112). Läget beror på kameran, så det letas upp i stället för att anges."""
    x0, y0 = 360, 125
    im = ds.ImageGrab.grab(bbox=(x0, y0, 1665, 975)).convert("RGB")
    bredd = im.size[0]
    celler = {}
    for i, (r, g, b) in enumerate(im.get_flattened_data() if hasattr(im, "get_flattened_data") else im.getdata()):
        if r > 170 and g < 90 and 90 < b < 140 and r - g > 110:
            x, y = i % bredd, i // bredd
            celler.setdefault((x // 10, y // 10), []).append((x, y))
    kand = sorted(celler.values(), key=len, reverse=True)
    return [(x0 + sum(p[0] for p in c) // len(c), y0 + sum(p[1] for p in c) // len(c)) for c in kand if len(c) >= 4][:max_antal]


def steg_byt(a, s):
    w = huvud()
    st = text_med(w, "Platshållare för armatur")
    if not st:
        raise Stopp("statusraden «Platshållare för armatur» saknas")
    r = st[0].rectangle()
    mouse.click(coords=((r.left + r.right) // 2, (r.top + r.bottom) // 2))
    time.sleep(2)
    knapp = ds.hitta(w, "Byt ut alla armaturer av denna typ")
    lagen = [tuple(int(v) for v in a.klick.split(","))] if a.klick else platshallare_pa_skarm()
    s["platshallare_klick"] = []
    for x, y in lagen:
        if knapp and knapp.is_enabled():
            break
        mouse.click(coords=(x, y))
        time.sleep(2)
        knapp = ds.hitta(w, "Byt ut alla armaturer av denna typ")
        s["platshallare_klick"].append([x, y, bool(knapp and knapp.is_enabled())])
        print(f"  klickade ({x}, {y}): «Byt ut alla» aktiv = {bool(knapp and knapp.is_enabled())}")
    if not (knapp and knapp.is_enabled()):
        raise Stopp(f"«Byt ut alla armaturer av denna typ» blev inte aktiv efter klick på {lagen}")
    knapp.click_input()
    time.sleep(2.5)
    rad = [t for t in text_med(w, s["artikel"]) if t.rectangle().left > 400]
    if not rad:
        raise Stopp(f"artikeln {s['artikel']} finns inte i listan; hämta armaturen till DIALux katalog först")
    rad[0].click_input()
    time.sleep(1.5)
    o = ds.hitta(w, "Överta")
    if not (o and o.is_enabled()):
        raise Stopp("«Överta» är inte aktiv")
    o.click_input()
    time.sleep(4)
    for _ in range(10):
        w = huvud()
        hantera(w)
        if not text_med(w, "Platshållare för armatur"):
            break
        time.sleep(2)
    else:
        raise Stopp("statusraden visar fortfarande platshållare")
    byttes = [t.window_text() for t in text_med(w, "byttes")]
    s["byttes"] = byttes
    print(f"  {klocka()} {byttes or 'ingen text «byttes» (platshållarna borta ur statusraden)'}")
    if byttes:
        n = int(re.search(r"(\d+)", byttes[0]).group(1))
        if n != s["armaturer"]:
            raise Stopp(f"{n} armaturer byttes, STF-filen har {s['armaturer']}")


def steg_val(a, s):
    w = huvud()
    dd = [e for e in w.descendants() if e.element_info.automation_id == "CalculationButtonShowCalcOptionsDropDown"][0]

    def ruta():
        return [e for e in w.descendants(control_type="CheckBox")
                if e.window_text() == "Endast direkt ljus" and e.rectangle().left == 1484]

    if not ruta():
        dd.click_input()
        time.sleep(1.5)
    c = ruta()
    if len(c) != 1:
        raise Stopp("rutan «Endast direkt ljus» (kolumnen «Alla tillsammans») hittas inte entydigt")
    if c[0].get_toggle_state() == 0:
        c[0].click_input()
        time.sleep(2)
    hantera(w, ignorera=("Alla tillsammans",))  # rullgardinen med beräkningsvalen är själv ett fönster med knappar
    s["endast_direkt_ljus"] = ruta()[0].get_toggle_state()
    ds.mus_klick(1200, 11, 1.5)  # titelraden: rullgardinen stängs av ett klick utanför, inte av knappen (2026-12-03)
    if ruta():
        raise Stopp("rullgardinen med beräkningsvalen stängdes inte")
    print(f"  Endast direkt ljus = {s['endast_direkt_ljus']}")
    if s["endast_direkt_ljus"] != 1:
        raise Stopp("«Endast direkt ljus» gick inte att bocka i")


def steg_yta(a, s):
    w = huvud()
    mouse.click(coords=(540, 70))
    time.sleep(2)
    tab = [e for e in w.descendants(control_type="TabItem") if e.window_text().endswith("WorkplaneTool")]
    if not tab:
        raise Stopp("verktyget för beräkningsplan (WorkplaneTool) hittas inte")
    tab[0].click_input()
    time.sleep(2)
    plan = f"Beräkningsplan ({s['rumsnamn']})"
    n = ds.falt2("Namn", w)
    if not (n and n.window_text() == plan):
        t = [e for e in w.descendants(control_type="Text") if e.window_text() == plan and e.rectangle().left > 1560]
        if t:
            t[0].click_input()
            time.sleep(2)
        n = ds.falt2("Namn", w)
    namn = n.window_text() if n else None
    if namn != plan:
        raise Stopp(f"aktivt beräkningsobjekt är {namn!r}, väntat «Beräkningsplan ({s['rumsnamn']})»")
    f = ds.falt2("Gränsyta", w)
    s["gransyta_fore"] = f.window_text()
    f.set_edit_text(f"{a.gransyta:.3f}")
    n.set_focus()
    time.sleep(1.5)
    print(f"  Gränsyta {s['gransyta_fore']} → {a.gransyta:.3f} (läses av i nästa steg)")


def steg_rutnat(a, s):
    w = huvud()
    hantera(w)
    g = ds.falt2("Gränsyta", w).window_text()
    s["gransyta"] = g
    if abs(float(g) - a.gransyta) > 1e-6:
        raise Stopp(f"Gränsyta visar {g}")
    combo = [e for e in w.descendants() if e.element_info.automation_id == "WorkplaneResultTypeComboBox"]
    if len(combo) != 1:
        raise Stopp("listan «Typ av rutnät» (WorkplaneResultTypeComboBox) hittas inte")
    v = combo[0].selected_text()
    if v != RUTNAT_ADAPTIV:
        print(f"  rutnät {v}; väljer {RUTNAT_ADAPTIV}")
        mouse.click(coords=(300, 395))
        time.sleep(1.5)
        mouse.click(coords=(232, 427))
        time.sleep(3)
        hantera(w)
        v = combo[0].selected_text()
    s["rutnat"] = v
    print(f"  Gränsyta {g} m, rutnät {v}")
    if v != RUTNAT_ADAPTIV:
        raise Stopp(f"rutnätet visar {v}")


def tolka(rader):
    ut = {}
    for top, left, t in rader:
        if t in ETIKETTER and left < 1800:
            kand = [(abs(tt - top), tx) for tt, ll, tx in rader if 1830 <= ll <= 1875 and abs(tt - top) <= 8]
            if kand:
                ut[ETIKETTER[t]] = min(kand)[1]
    return ut


def steg_berakna(a, s):
    w = huvud()
    b = [e for e in w.descendants() if e.element_info.automation_id == "CalculationButtonStart"][0]
    t0 = time.time()
    b.click_input()
    print(f"  {klocka()} beräkning startad")
    for i in range(90):
        time.sleep(3)
        hantera(w)
        pagar = [e for e in w.descendants(control_type="Text") if "%" in (e.window_text() or "")]
        res = ds.resultat_text(w)
        if i >= 2 and not pagar and any(t.endswith(" lx") for _, _, t in res):
            break
    else:
        raise Stopp("beräkningen blev inte klar inom 270 s")
    s["berakning_s"] = round(time.time() - t0)
    r = tolka(ds.resultat_text(w))
    if "emin_lx" not in r:
        mouse.click(coords=(1725, 317))
        time.sleep(2)
        r = tolka(ds.resultat_text(w))
    s["resultat"] = r
    print(f"  {klocka()} klar på {s['berakning_s']} s: {r}")
    if not {"em_lx", "emin_lx", "emax_lx", "uo"} <= set(r):
        raise Stopp(f"resultatpanelen gav inte medel, min, max och Uo: {r}")


def steg_spara(a, s):
    w = huvud()
    evo = stig(a, ".evo")
    if os.path.normcase(os.path.realpath(projekt_i_titel(w))) != os.path.normcase(evo):
        raise Stopp(f"DIALux-projektet är {projekt_i_titel(w)}, inte {evo}")
    t = time.time()
    mouse.click(coords=(101, 67))
    for _ in range(20):
        time.sleep(1.5)
        hantera(huvud())
        if os.path.exists(evo) and os.path.getmtime(evo) >= t - 1:
            s["evo"] = evo
            print(f"  {klocka()} sparad {evo}, {os.path.getsize(evo)} byte")
            return
    raise Stopp(f"{evo} sparades inte")


def steg_pdf(a, s):
    pdf = stig(a, "_Rapport.pdf")
    if os.path.exists(pdf):
        raise Stopp(f"{pdf} finns redan")
    tillat = ("Adobe PDF-fil - Exportera inställningar", "Adobe PDF-fil")
    w = huvud()
    mouse.click(coords=(765, 70))
    time.sleep(4)
    if not ds.klicka("Visa total dokumentation", "Text", w):
        raise Stopp("«Visa total dokumentation» saknas")
    time.sleep(12)  # dokumentationen byggs; 2026-12-03 räckte 12 s
    for _ in range(4):
        w = huvud()
        mouse.click(coords=(965, 94))
        time.sleep(3)
        k = [e for e in w.descendants() if e.window_text() == "PDF"
             and 140 < e.rectangle().top < 170 and 940 < e.rectangle().left < 1000]
        if k:
            break
        time.sleep(5)
    else:
        raise Stopp("valet PDF under «Spara som» kom inte")
    k[0].click_input()
    time.sleep(5)
    w = huvud()
    hantera(w, tillat)
    d = [c for c in w.children() if c.window_text() == tillat[0]]
    if not d:
        raise Stopp(f"dialogen «{tillat[0]}» kom inte")
    oppna = [e for e in d[0].descendants(control_type="CheckBox") if "Öppna efter export" in (e.window_text() or "")]
    if oppna and oppna[0].get_toggle_state() == 1:
        oppna[0].click_input()
        time.sleep(1)
    [b for b in d[0].descendants(control_type="Button") if b.window_text() == "Ok"][0].invoke()
    time.sleep(4)
    w = huvud()
    hantera(w, tillat)
    d = [c for c in w.children() if c.window_text() == tillat[1]]
    if not d:
        raise Stopp(f"dialogen «{tillat[1]}» kom inte")

    def falt_och_knapp():
        dl = [c for c in huvud().children() if c.window_text() == tillat[1]]
        if not dl:
            raise Stopp(f"dialogen «{tillat[1]}» är borta")
        fn = [e for e in dl[0].descendants(control_type="Edit") if e.element_info.name == "Filnamn:"]
        sp = [b for b in dl[0].descendants(control_type="Button") if b.window_text() == "Spara" and b.rectangle().width() == 88]
        if len(fn) != 1 or len(sp) != 1:
            raise Stopp("fältet «Filnamn:» eller knappen «Spara» finns inte entydigt i «Adobe PDF-fil»")
        adr = [e.window_text() for e in dl[0].descendants(control_type="ToolBar") if (e.window_text() or "").startswith("Adress")]
        return fn[0], sp[0], (adr[0].split(":", 1)[1].strip() if adr else "")

    # Sparadialogen bortser från en sökväg satt via UIA eller win32 och sparar under sitt förvalda namn i sin förvalda
    # mapp (RUTINER.md → fönsterstyrning). Därför: läs mapp och namn, kontrollera att filen inte finns, Spara, kopiera.
    fn, sp, forvald = falt_och_knapp()
    namn_forval = fn.get_value()
    if namn_forval != f"{a.namn}_Rapport":
        raise Stopp(f"dialogens förvalda namn är {namn_forval!r}, väntat «{a.namn}_Rapport»")
    if not os.path.isdir(forvald):
        raise Stopp(f"dialogens förvalda mapp {forvald!r} finns inte")
    kalla = os.path.join(forvald, namn_forval + ".pdf")
    s["pdf_dialux_mapp"] = kalla
    if os.path.exists(kalla):
        [b for b in d[0].descendants(control_type="Button") if b.window_text() == "Avbryt"][0].invoke()
        raise Stopp(f"{kalla} finns redan; avbröt utan att spara")
    sp.invoke()
    print(f"  {klocka()} Spara i {forvald}")
    t0, storlek = time.time(), -1
    while time.time() - t0 < 300:
        time.sleep(3)
        w = huvud()
        for c, titel, txt in dialoger(w):
            if "ersätt" in txt.lower() or "finns redan" in txt.lower():
                nej = [b for b in c.descendants(control_type="Button") if b.window_text() == "Nej"]
                if nej:
                    nej[0].invoke()
                raise Stopp(f"fildialogen frågade om att ersätta: {txt[:150]}")
        hantera(w, tillat)
        if os.path.exists(kalla):
            st = os.path.getsize(kalla)
            if st == storlek and st > 0 and not [c for c, t, _ in dialoger(w) if t in tillat]:
                if os.path.exists(pdf):
                    raise Stopp(f"{pdf} finns redan; {kalla} är inte kopierad")
                shutil.copy2(kalla, pdf)
                s["pdf"] = pdf
                print(f"  {klocka()} {kalla}, {st} byte, kopierad till {pdf}")
                return
            storlek = st
    raise Stopp(f"{kalla} blev inte klar inom 300 s")


FUNKTIONER = {"stf": steg_stf, "import": steg_import, "byt": steg_byt, "val": steg_val, "yta": steg_yta,
              "rutnat": steg_rutnat, "berakna": steg_berakna, "spara": steg_spara, "pdf": steg_pdf}


# ------------------------------------------------------------------------------------------------------------- körning

def kor_steg(a):
    gräns = dict(STEG)[a.steg]
    faulthandler.dump_traceback_later(gräns - 5, exit=False)
    s = las_tillstand(a)
    start = time.time()
    print(f"{klocka()} steg {a.steg}")
    try:
        if a.steg != "stf":
            fram()
        FUNKTIONER[a.steg](a, s)
        s.get("stopp", {}).pop(a.steg, None)
        kod = 0
    except Stopp as e:
        print(f"STOPP i steg {a.steg}: {e}")
        s.setdefault("stopp", {})[a.steg] = str(e)
        kod = 2
    s.setdefault("tider", {})[a.steg] = {"start": time.strftime("%H:%M:%S", time.localtime(start)),
                                         "slut": klocka(), "s": round(time.time() - start)}
    skriv_tillstand(a, s)
    if a.steg != "stf":
        ds.skarm_hel(os.path.join(bildmapp(a.namn), f"{a.steg}.png"))
    return kod


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--placering", required=True)
    ap.add_argument("--ldt", required=True)
    ap.add_argument("--mapp", required=True)
    ap.add_argument("--namn", required=True)
    ap.add_argument("--modell")
    ap.add_argument("--rumshojd", type=float)
    ap.add_argument("--rumsnamn", default="Hall")
    ap.add_argument("--gransyta", type=float, default=0.5, help="m, beräkningsplanets rand mot väggarna")
    ap.add_argument("--klick", help="x,y på en platshållare i 3D-vyn; annars letas de rosa prickarna upp på skärmen")
    ap.add_argument("--steg", choices=list(FUNKTIONER))
    ap.add_argument("--fran", choices=list(FUNKTIONER))
    a = ap.parse_args(argv)
    os.makedirs(a.mapp, exist_ok=True)
    a.mapp = os.path.realpath(a.mapp)  # långa namn, som i DIALux fönstertitel (inte FREDRI~1)
    if a.modell is None:
        import ljusberakning as lj
        a.modell = lj.STANDARD_MODELL
    if a.steg:
        return kor_steg(a)
    namn = [n for n, _ in STEG]
    t0 = time.time()
    for steg, gräns in STEG[namn.index(a.fran) if a.fran else 0:]:
        argv2 = [x for x in (argv if argv is not None else sys.argv[1:])]
        if "--fran" in argv2:
            i = argv2.index("--fran")
            del argv2[i:i + 2]
        cmd = [sys.executable, "-u", "-I", "-X", "utf8", os.path.abspath(__file__), *argv2, "--steg", steg]
        try:
            kod = subprocess.run(cmd, timeout=gräns).returncode
        except subprocess.TimeoutExpired:
            bild = os.path.join(bildmapp(a.namn), f"{steg}_tidsgrans.png")
            ds.skarm_hel(bild)
            print(f"STOPP: steg {steg} nådde tidsgränsen {gräns} s; skärmbild {bild}")
            return 3
        if kod:
            print(f"kedjan stannade i steg {steg}; skärmbilder i {bildmapp(a.namn)}")
            return kod
    s = las_tillstand(a)
    print(f"\nklar på {round(time.time() - t0)} s: {s.get('resultat')}")
    for k in ("stf", "evo", "pdf"):
        print(f"  {s.get(k)}")
    print(f"  tider och resultat: {tillstandsfil(a)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
