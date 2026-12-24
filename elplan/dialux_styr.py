# -*- coding: utf-8 -*-
"""Hela kedjan nedan körs av dialux_kedja.py i samma mapp, ett steg per process med tidsgräns. Hela kedjan kördes i ett svep
2026-12-03 18:57:19–18:59:25 (126 s).  Platshållaren hittas på färgen i en
skärmbild, inte på en fast punkt. Listan nedan är den första handstyrda körningen.

 Import 18:11:23, alla platshållare utbytta 18:11:54, första
beräkningen 18:12:47, PDF klar 18:20 (inklusive prov av gränsyta och rutnät). Samma 36 armaturer placerades för hand en och
en 17:07–17:32 samma dag.
 1. stf_export.py skriver STF-filen i en egen mapp.      Nej.
 3.  N» (växlar till Ljus-läget). 
      Nej.
 5. Beräkningsalternativen (automation_id CalculationButtonShowCalcOptionsDropDown):  Stäng listan med samma knapp.
 6.  Gränsyta kommer in som
    0,000 m: sätt 0.500 med satt_falt('Gränsyta', 0, '0.500').    
    Ett byte av rutnät räknade om utan fråga.
 7. Starta (automation_id CalculationButtonStart). Hallen tog 13–17 s. Läs resultat_text().
 8. Spara: verktygsknappen (101, 67). Belägg med filens ändringstid i STF-mappen.
 9. PDF:  

 Fortsätta?» är modal. Medan den står låser varje UIA-anrop mot huvudfönstret (COMError, sedan
   timeout utan utdata).  Spara nu?» kommer under arbetet: Nej. vakt() gör det i huvud(). Den
   dialogen låser inte UIA.
 - Rullgardinen med beräkningsvalen (steg 5) stängs inte med samma knapp. Ett klick på titelraden (1200, 11) stänger den.
 - Sparadialogen för PDF:en skriver alltid i sin förvalda mapp, DIALux\\Projects."""
import ctypes
import time

ctypes.windll.shcore.SetProcessDpiAwareness(2)
from PIL import ImageGrab  # noqa: E402
from pywinauto import Desktop, mouse  # noqa: E402

D = Desktop(backend="uia")


def vakt(w):
    """"""
    for c in w.children():
        if c.element_info.control_type != "Window":
            continue
        txt = " ".join(t.window_text() for t in c.descendants() if t.element_info.control_type in ("Text", "Edit"))
        if "inte sparats" in txt:
            nej = [b for b in c.descendants(control_type="Button") if b.window_text() == "Nej"]
            if nej:
                nej[0].click_input()
                time.sleep(1.5)
                print("vakt: svarade Nej på «Spara nu?»")


def huvud(vakta=True):
    """"""
    for w in D.windows():
        if "DIALux evo 14" in (w.window_text() or ""):
            if vakta:
                vakt(w)
            return w
    return None


def hitta(w, namn, typ=None, nr=0):
    i = 0
    for e in (w.descendants(control_type=typ) if typ else w.descendants()):
        try:
            if e.window_text() == namn:
                if i == nr:
                    return e
                i += 1
        except Exception:
            pass
    return None


def klicka(namn, typ=None, w=None, nr=0):
    w = w or huvud()
    e = hitta(w, namn, typ, nr)
    if e is None:
        print("HITTAR INTE", namn, typ)
        return False
    r = e.rectangle()
    e.click_input()
    print("klickade", namn, r)
    return True


def mus_klick(x, y, vanta=2.5):
    """Musklick utan UIA. För modala DIALux-dialoger, där UIA låser."""
    mouse.click(coords=(x, y))
    time.sleep(vanta)


def skarm(fil, w=None):
    """Skärmbild av DIALux-fönstret (via UIA)."""
    w = w or huvud()
    r = w.rectangle()
    ImageGrab.grab(bbox=(max(r.left, 0), max(r.top, 0), r.right, r.bottom), all_screens=True).save(fil)
    print("skärm", fil)


def skarm_hel(fil):
    """Skärmbild av hela skärmen utan UIA. Fungerar medan en modal dialog står."""
    ImageGrab.grab(bbox=(0, 0, 1920, 1040)).save(fil)
    print("skärm", fil)


def lista(w=None, filt=None, alla=False):
    w = w or huvud()
    for e in w.descendants():
        try:
            ct, t = e.element_info.control_type, e.window_text()
            if (t or alla or ct in ("Edit", "ComboBox")) and (not filt or filt.lower() in (t or "").lower()):
                r = e.rectangle()
                print(f"{ct} '{(t or '')[:80]}' {r.left},{r.top},{r.right},{r.bottom}")
        except Exception:
            pass


def falt2(etikett, w=None, kol=0):
    """Aktiverat Edit-fält på samma rad som etiketten, kol = 0, 1, 2 från vänster."""
    w = w or huvud()
    t = [e for e in w.descendants(control_type="Text") if e.window_text() == etikett and e.is_enabled()]
    if not t:
        return None
    rt = t[0].rectangle()
    kand = sorted([(e.rectangle().left, e) for e in w.descendants(control_type="Edit")
                   if e.is_enabled() and abs(e.rectangle().top + 3 - rt.top) <= 4 and e.rectangle().left > rt.left], key=lambda x: x[0])
    return kand[kol][1] if len(kand) > kol else None


def svara(textdel, knapp, w=None):
    """Klickar knappen i en DIALux-dialog vars text (Text eller Edit) innehåller textdel. Dialogtexten, eller None."""
    w = w or huvud(vakta=False)
    for c in w.children():
        if c.element_info.control_type != "Window":
            continue
        txt = " ".join(t.window_text() for t in c.descendants() if t.element_info.control_type in ("Text", "Edit"))
        if textdel in txt:
            b = [b for b in c.descendants(control_type="Button") if b.window_text() == knapp]
            if b:
                b[0].click_input()
                time.sleep(1.5)
                return txt
    return None


def satt_falt(etik, kol, varde, w=None):
    """Sätter ett Edit-fält på etikettens rad och flyttar fokus till Namn-fältet så att DIALux tar värdet."""
    f = falt2(etik, w, kol=kol)
    if f is None:
        raise RuntimeError(f"hittar inte fältet {etik} {kol}")
    f.set_edit_text(varde)
    n = falt2("Namn", w)
    (n or f).set_focus()
    time.sleep(1.3)
    svara("Resultaten blir ogiltiga", "Ja")
    return falt2(etik, w, kol=kol).window_text()


def resultat_text(w=None):
    """(top, left, text) för alla Text-element i resultatöversikten (högerpanelen), i skärmordning."""
    w = w or huvud()
    ut = []
    for e in w.descendants(control_type="Text"):
        try:
            r = e.rectangle()
            if r.left >= 1560 and 120 < r.top < 1000 and e.window_text():
                ut.append((r.top, r.left, e.window_text()))
        except Exception:
            pass
    return sorted(ut)
