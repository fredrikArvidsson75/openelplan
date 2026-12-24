#!/usr/bin/env python3
"""Ljusberäkning för hallen utanför lackboxen: lux på arbetsplanet, punkt för punkt, ur armaturens fotometri.

Vad den räknar
  Direktljus från varje armatur till varje punkt: E = I(C, gamma) * cos(gamma) / d^2, summerat över armaturerna och
  multiplicerat med underhållsfaktorn (SS-EN 12464-1 anger underhållen belysningsstyrka). Reflexer från tak, väggar
  och golv ingår inte, så talen ligger under vad ett program med reflexer ger.
  Lackboxen skuggar: ett bidrag räknas inte om siktlinjen i plan korsar lackboxens rektangel. Boxens höjd är okänd,
  så det är det försiktiga antagandet. Fordon, pelare och hyllor ingår inte.
  Utvärderingspunkterna ligger i ett rutnät över den fria golvytan med randzon runt väggar och lackbox (500 mm, samma
  indrag som i 63.F-textblocket om medelluxtal). Statistik per fri yta (samma ytor som generatorn delar i) och totalt.

Armaturens fotometri
  - Eulumdat-fil (.ldt): läses med symmetri Isym 0-4, intensitet i cd/klm * lampflöde / 1000. Negativt lampantal (absolut
    fotometri) betyder att flödet är armaturens eget; intensiteterna är ändå cd/klm (kontrollerat 2026-12-01 mot Fagerhult
    550500-22940: tabellen integrerar till 37 859 lm av 37 800 lm först när den skalas med flödet / 1000).
  - Utan fil: PLATSHÅLLARARMATUR, en lambertfördelning med angivet ljusflöde. Talen betyder då inget om en verklig
    armatur. Den nyttiga uppgiften är "vilket ljusflöde per armatur krävs", som skalar linjärt med flödet.
  Konvention som antagits och inte kontrollerats mot en riktig fil: armaturens längdaxel ligger i C90-C270-planet
  (parametern langdaxel_c = 90). Stämmer inte det för tillverkarens fil, sätt langdaxel_c = 0. Första riktiga LDT-filen
  är det riktiga provet.

Rör ingen fil. Skriver inget till modellen eller till placeringen.

Användning
  python ljusberakning.py                      # generatorns förslag, platshållararmatur
  python ljusberakning.py --ldt armatur.ldt    # samma med riktig fotometri
  python ljusberakning.py --placering p.json   # lamporna (armlin, armlin_elrum, armlin_nod) i en placering
  python ljusberakning.py --sok                # sökning över armaturavstånd
"""
import argparse
import json
import math
import os
import sys

import numpy as np

HER = os.path.dirname(os.path.abspath(__file__))
if HER not in sys.path:
    sys.path.insert(0, HER)
STANDARD_MODELL = os.path.join(HER, "rumsmodell.json")
STANDARD_REGLER = os.path.join(HER, "rumsregler.json")

# Indata som ingen källa anger. Allt här är platshållare och skrivs ut i varje rapport.
PARAMETRAR = {
    "montagehojd_mm": 6000,    # armaturens underkant över golv. Takhöjd i sektion A: 6 678 mm vid långsida, 8 242 mm i nock (referensnivå ej kontrollerad)
    "arbetsplan_mm": 850,      # beräkningsplanets höjd över golv
    "underhallsfaktor": 0.80,  # MF
    "randzon_mm": 500,         # indrag från väggar och lackbox
    "rutnat_mm": 500,          # punktavstånd
    "plats_lumen": 10000,      # platshållararmaturens ljusflöde
    "langdaxel_c": 90,         # C-planet som armaturens längdaxel ligger i (Eulumdat-konvention, ej kontrollerad)
}
LAMPTYPER = ("armlin", "armlin_elrum", "armlin_nod")


# --------------------------------------------------------------------------------------------------------------------
# Fotometri
# --------------------------------------------------------------------------------------------------------------------
class Fotometri:
    """Ljusstyrkefördelning I(C, gamma) i cd, på ett C-varv (0..360, periodiskt) och en gamma-lista (0 = rakt ned)."""

    def __init__(self, namn, c_grader, g_grader, tabell_cd, lumen_lampor, platshallare=False, kalla=""):
        c = np.asarray(c_grader, dtype=float)
        t = np.asarray(tabell_cd, dtype=float)
        self.c = np.append(c, 360.0)                      # varvet sluts: sista raden = första
        self.tabell = np.vstack([t, t[:1]])
        self.g = np.asarray(g_grader, dtype=float)
        self.namn = namn
        self.lumen_lampor = float(lumen_lampor)           # lampflöde i filen (eller platshållarens flöde)
        self.platshallare = platshallare
        self.kalla = kalla

    def intensitet(self, c_deg, g_deg):
        """Bilinjär interpolation. c periodiskt, gamma utanför listan ger 0."""
        c = np.mod(np.asarray(c_deg, dtype=float), 360.0)
        g = np.asarray(g_deg, dtype=float)
        ci = np.clip(np.searchsorted(self.c, c, side="right") - 1, 0, len(self.c) - 2)
        fc = (c - self.c[ci]) / (self.c[ci + 1] - self.c[ci])
        gi = np.clip(np.searchsorted(self.g, g, side="right") - 1, 0, len(self.g) - 2)
        fg = np.clip((g - self.g[gi]) / (self.g[gi + 1] - self.g[gi]), 0.0, 1.0)
        a = self.tabell[ci, gi] * (1 - fg) + self.tabell[ci, gi + 1] * fg
        b = self.tabell[ci + 1, gi] * (1 - fg) + self.tabell[ci + 1, gi + 1] * fg
        i = a * (1 - fc) + b * fc
        return np.where((g < self.g[0]) | (g > self.g[-1]), 0.0, i)

    def flode_lm(self):
        """Ljusflödet enligt fördelningen: 2*pi * medelvärdet över C av integralen av I*sin(gamma) dgamma."""
        rad = np.radians(self.g)
        per_plan = np.trapezoid(self.tabell[:-1] * np.sin(rad), rad, axis=1)
        return float(2 * math.pi * per_plan.mean())


def plats_fotometri(lumen):
    """Lambertfördelning med givet ljusflöde: I = Phi/pi * cos(gamma) över nedre halvsfären."""
    g = np.arange(0, 91, 5, dtype=float)
    i = lumen / math.pi * np.cos(np.radians(g))
    return Fotometri(f"PLATSHÅLLARARMATUR (lambertfördelning, {lumen:,.0f} lm)".replace(",", " "),
                     [0.0], g, [i], lumen, platshallare=True, kalla="platshållare, ingen verklig armatur")


def _tal(s):
    return float(s.strip().replace(",", "."))


def las_ldt(sokvag):
    """Läser en Eulumdat-fil (.ldt) till en Fotometri. Isym 0-4 expanderas till ett helt C-varv."""
    with open(sokvag, "rb") as f:
        rader = f.read().decode("latin-1").splitlines()
    if len(rader) < 30:
        raise ValueError(f"{sokvag}: för kort för en Eulumdat-fil")
    isym, mc, ng = int(_tal(rader[2])), int(_tal(rader[3])), int(_tal(rader[5]))
    try:
        dc = _tal(rader[4])
    except ValueError:
        dc = 0.0
    namn =rader[8].strip() or os.path.basename(sokvag)
    konv = _tal(rader[23])                                  # rad 24: omräkningsfaktor för ljusstyrkorna
    n_satser = int(_tal(rader[25]))                         # rad 26
    pos = 26
    lumen, absolut = 0.0, False
    for _ in range(n_satser):                               # rad 27a-f per lampsats (sex rader)
        antal, flode = _tal(rader[pos]), _tal(rader[pos + 2])
        if antal < 0:
            absolut = True
        lumen += abs(antal) * flode
        pos += 6
    pos += 10                                               # tio direktfaktorer (DR)
    ovrigt = [t for r in rader[pos:] for t in r.split()]
    ovrigt = [_tal(t) for t in ovrigt]
    lagrade = {0: mc, 1: 1, 2: mc // 2 + 1, 3: mc // 2 + 1, 4: mc // 4 + 1}.get(isym)
    if lagrade is None:
        raise ValueError(f"{sokvag}: Isym {isym} är ogiltig")
    for c_antal in (mc, lagrade):                           # vinkellistan har mc värden, några program skriver bara de lagrade
        if len(ovrigt) >= c_antal + ng + lagrade * ng:
            break
    else:
        raise ValueError(f"{sokvag}: för få intensitetsvärden ({len(ovrigt)}) för Isym {isym}, Mc {mc}, Ng {ng}")
    g_grader = ovrigt[c_antal:c_antal + ng]
    start = c_antal + ng
    lagrade_rader = [ovrigt[start + k * ng: start + (k + 1) * ng] for k in range(lagrade)]
    if isym == 1:
        vinklar_lagrade = [0.0]
        steg, antal_c = 360.0, 1
    else:
        if dc <= 0:
            raise ValueError(f"{sokvag}: Isym {isym} kräver ett giltigt C-planavstånd (Dc), filen anger {rader[4].strip()!r}")
        steg, antal_c = dc, int(round(360.0 / dc))
        forsta = 270.0 if isym == 3 else 0.0
        vinklar_lagrade = [(forsta + k * dc) % 360.0 for k in range(lagrade)]

    def lagrad_vinkel(c):
        """Vinkeln för det lagrade C-planet som c speglas till."""
        if isym in (0, 1):
            return c
        if isym == 2:
            return c if c <= 180 else 360 - c
        if isym == 4:
            c = c if c <= 180 else 360 - c
            return c if c <= 90 else 180 - c
        u = ((c + 90) % 360) - 90                            # isym 3: spegling i C90-C270-planet
        return u % 360 if u <= 90 else (180 - u) % 360

    full = []
    for k in range(antal_c):
        c = k * steg
        v = lagrad_vinkel(c)
        j = int(np.argmin([min(abs(v - a), 360 - abs(v - a)) for a in vinklar_lagrade]))
        full.append(lagrade_rader[j])
    skala = konv * lumen / 1000.0                           # cd/klm även vid negativt lampantal (absolut fotometri = flödet är armaturens, inte lampornas); kontrollerat mot Fagerhult 550500-22940: tabellen integrerar till 1,002 x flödet först med den här skalan
    tabell = np.asarray(full, dtype=float) * skala
    return Fotometri(namn, [k * steg for k in range(antal_c)], g_grader, tabell, lumen,
                     kalla=f"Eulumdat {os.path.basename(sokvag)}" + (" (absolut fotometri)" if absolut else ""))


def las_ies(sokvag):
    """Läser en IES-fil (LM-63, fotometri typ C, TILT=NONE) till en Fotometri i absolut cd (tillverkarens kandela x multiplikator x
    ballastfaktorerna). Symmetrierna i C-vinklarna (en vinkel, 0-90, 0-180, 0-360) expanderas till ett helt C-varv. C0 är samma plan
    som i Eulumdat och Radiance; en linjär armatur har längdaxeln i det av C0/C90 där fördelningen stänger vid 90° (se Mirro i testerna)."""
    with open(sokvag, "rb") as f:
        rader = f.read().decode("latin-1").splitlines()
    i = next((k for k, r in enumerate(rader) if r.strip().upper().startswith("TILT")), None)
    if i is None:
        raise ValueError(f"{sokvag}: ingen TILT-rad, inte en IES-fil")
    if rader[i].split("=", 1)[-1].strip().upper() != "NONE":
        raise ValueError(f"{sokvag}: TILT={rader[i].split('=', 1)[-1].strip()} stöds inte, bara TILT=NONE")
    namn = next((r.split("]", 1)[1].strip() for r in rader[:i] if r.upper().startswith("[LUMINAIRE]") and "]" in r), "") or os.path.basename(sokvag)
    tok = [_tal(x) for r in rader[i + 1:] for x in r.replace(",", " ").split()]
    if len(tok) < 13:
        raise ValueError(f"{sokvag}: för kort")
    antal, lm_lampa, mult, nv, nh, typ = tok[0], tok[1], tok[2], int(tok[3]), int(tok[4]), int(tok[5])
    if typ != 1:
        raise ValueError(f"{sokvag}: fotometri typ {typ} stöds inte, bara typ C (1)")
    faktor = mult * tok[10] * tok[11]                       # multiplikator x ballastfaktor x ballast-lampfaktor
    if len(tok) < 13 + nv + nh + nv * nh:
        raise ValueError(f"{sokvag}: för få värden ({len(tok)}) för {nv} gamma och {nh} C-plan")
    g = tok[13:13 + nv]
    c = tok[13 + nv:13 + nv + nh]
    cd = np.asarray(tok[13 + nv + nh:13 + nv + nh + nv * nh], dtype=float).reshape(nh, nv) * faktor
    if nh == 1:
        full_c, full = [0.0], cd
    else:
        sista = c[-1]
        if c[0] != 0.0 or sista not in (90.0, 180.0, 360.0):
            raise ValueError(f"{sokvag}: C-vinklarna {c[0]}-{sista} stöds inte (0-90, 0-180 eller 0-360)")
        steg = c[1] - c[0]
        if sista == 360.0:
            full_c, full = c[:-1], cd[:-1]
        else:
            antal_c = int(round(360.0 / steg))
            lagrad = {round(v, 6): cd[k] for k, v in enumerate(c)}
            full_c = [k * steg for k in range(antal_c)]
            full = []
            for v in full_c:
                u = v if v <= 180 else 360 - v               # spegling i C0-C180-planet
                if sista == 90.0 and u > 90:
                    u = 180 - u                              # spegling i C90-C270-planet
                full.append(lagrad[round(u, 6)])
            full = np.asarray(full)
    lumen = antal * lm_lampa if lm_lampa > 0 else 0.0
    ut = Fotometri(namn, full_c, g, full, lumen, kalla=f"IES {os.path.basename(sokvag)}" + (" (relativ fotometri)" if lm_lampa < 0 else ""))
    if lumen == 0.0:
        ut.lumen_lampor = ut.flode_lm()                       # absolut fotometri (lumen per lampa -1): flödet är fördelningens
    return ut


# --------------------------------------------------------------------------------------------------------------------
# Geometri och beräkning
# --------------------------------------------------------------------------------------------------------------------
def _fria_ytor(kontur, zoner, marg):
    import forslag_el
    return forslag_el.fria_ytor(kontur, zoner, marg)


def utvarderingspunkter(kontur, zoner, ytor, randzon, steg):
    """Rutnät över konturen minus randzon, utan punkter i lackboxen plus randzon. Returnerar x, y (mm) och ytindex."""
    x0, y0, x1, y1 = kontur[0] + randzon, kontur[1] + randzon, kontur[2] - randzon, kontur[3] - randzon
    nx, ny = max(1, round((x1 - x0) / steg)), max(1, round((y1 - y0) / steg))
    xs = x0 + (np.arange(nx) + 0.5) * (x1 - x0) / nx
    ys = y0 + (np.arange(ny) + 0.5) * (y1 - y0) / ny
    px, py = (a.ravel() for a in np.meshgrid(xs, ys))
    behall = np.ones(px.shape, dtype=bool)
    for z in zoner:
        behall &= ~((px > z[0] - randzon) & (px < z[2] + randzon) & (py > z[1] - randzon) & (py < z[3] + randzon))
    px, py = px[behall], py[behall]
    yta = np.full(px.shape, -1)
    for i, r in enumerate(ytor):
        yta[(yta < 0) & (px >= r[0]) & (px < r[2]) & (py >= r[1]) & (py < r[3])] = i
    ok = yta >= 0
    return px[ok], py[ok], yta[ok]


def _korsar(lx, ly, px, py, r):
    """Korsar sträckan (lx,ly)-(px,py) rektangelns inre r [x0,y0,x1,y1]? Slab-metoden, arrayer som broadcastar."""
    t_in, t_ut = np.zeros(np.broadcast(lx, px).shape), np.ones(np.broadcast(lx, px).shape)
    for o, d, lo, hi in ((lx, px - lx, r[0], r[2]), (ly, py - ly, r[1], r[3])):
        parallell = np.abs(d) < 1e-9
        with np.errstate(divide="ignore", invalid="ignore"):
            ta, tb = (lo - o) / d, (hi - o) / d
        nar, lang = np.minimum(ta, tb), np.maximum(ta, tb)
        inne = (o > lo) & (o < hi)
        nar = np.where(parallell, np.where(inne, -np.inf, np.inf), nar)
        lang = np.where(parallell, np.where(inne, np.inf, -np.inf), lang)
        t_in, t_ut = np.maximum(t_in, nar), np.minimum(t_ut, lang)
    return t_in < t_ut


def lux(foto, lampor, px, py, zoner, par):
    """Underhållen belysningsstyrka (lx) i punkterna. lampor = [(x, y, rot)] i mm och grader."""
    dz = (par["montagehojd_mm"] - par["arbetsplan_mm"]) / 1000.0
    if dz <= 0:
        raise ValueError("montagehojd_mm måste vara större än arbetsplan_mm")
    e = np.zeros(px.shape)
    skuggor = [[z[0] + 1, z[1] + 1, z[2] - 1, z[3] - 1] for z in zoner]
    for lx, ly, rot in lampor:
        dx, dy = (px - lx) / 1000.0, (py - ly) / 1000.0
        d2 = dx * dx + dy * dy + dz * dz
        cosg = dz / np.sqrt(d2)
        g = np.degrees(np.arccos(np.clip(cosg, -1, 1)))
        c = np.degrees(np.arctan2(dy, dx)) - (rot - par["langdaxel_c"])
        bidrag = foto.intensitet(c, g) * cosg / d2
        for r in skuggor:
            bidrag = np.where(_korsar(lx, ly, px, py, r), 0.0, bidrag)
        e += bidrag
    return e * par["underhallsfaktor"]


def _stat(e):
    if e.size == 0:
        return {"punkter": 0, "em": 0.0, "emin": 0.0, "emax": 0.0, "uo": 0.0}
    em = float(e.mean())
    return {"punkter": int(e.size), "em": em, "emin": float(e.min()), "emax": float(e.max()),
            "uo": float(e.min() / em) if em > 0 else 0.0}


def lampor_ur_placering(pl):
    return [(o["x"], o["y"], o.get("rot", 0)) for o in pl["objekt"] if o.get("typ") in LAMPTYPER]


def nivakrav(regler_fil):
    with open(regler_fil, encoding="utf-8") as f:
        return json.load(f)["belysningsnivaer"]["kandidater"]


def berakna(lampor, modell_fil, regler_fil, foto, par=None, rum=0):
    """Beräkningen för en uppsättning lampor. Rör ingen fil."""
    par = {**PARAMETRAR, **(par or {})}
    with open(modell_fil, encoding="utf-8") as f:
        m = json.load(f)
    rum_m = m["rum"][rum]
    zoner = [z["rekt"] for z in rum_m.get("zoner", [])]
    marg = m["parametrar"].get("lackbox_marginal_mm", {}).get("varde", 0)
    ytor = _fria_ytor(rum_m["kontur"], zoner, marg)
    px, py, yta = utvarderingspunkter(rum_m["kontur"], zoner, ytor, par["randzon_mm"], par["rutnat_mm"])
    e = lux(foto, lampor, px, py, zoner, par)
    totalt = _stat(e)
    per_yta = [{"yta": [round(v) for v in r], **_stat(e[yta == i])} for i, r in enumerate(ytor)]
    krav = []
    for k in nivakrav(regler_fil):
        krav.append({"ref": k["ref"], "benamning": k["benamning"], "uo_krav": k["uo"],
                     "uo_ok": totalt["uo"] >= k["uo"],
                     "em_erforderlig": k["em_lx_erforderlig"], "em_anpassad": k["em_lx_anpassad"],
                     "lm_erforderlig": foto.lumen_lampor * k["em_lx_erforderlig"] / totalt["em"] if totalt["em"] > 0 else None,
                     "lm_anpassad": foto.lumen_lampor * k["em_lx_anpassad"] / totalt["em"] if totalt["em"] > 0 else None})
    return {"parametrar": par, "fotometri": {"namn": foto.namn, "platshallare": foto.platshallare, "kalla": foto.kalla,
                                             "lumen_lampor": foto.lumen_lampor, "flode_enligt_fordelning": foto.flode_lm()},
            "antal_lampor": len(lampor), "totalt": totalt, "per_yta": per_yta, "krav": krav,
            "yta_golv_m2": sum((r[2] - r[0]) * (r[3] - r[1]) for r in ytor) / 1e6}


def yta_punkter(rekt, zoner, par):
    """Punkter över en utvärderingsyta (en funktion i rummet: köksbänk, hall) [x0, y0, x1, y1] mm. Ingen randzon (ytan är arbetsytan själv; `yta_randzon_mm`
    ändrar det), finare rutnät än rummets (`yta_rutnat_mm`, standard 250 mm eller rummets om det är finare) och inga punkter inne i slutna utrymmen."""
    inset = float(par.get("yta_randzon_mm", 0))
    steg = min(float(par["rutnat_mm"]), float(par.get("yta_rutnat_mm", 250)))
    x0, y0, x1, y1 = rekt[0] + inset, rekt[1] + inset, rekt[2] - inset, rekt[3] - inset
    nx, ny = max(1, round((x1 - x0) / steg)), max(1, round((y1 - y0) / steg))
    xs = x0 + (np.arange(nx) + 0.5) * (x1 - x0) / nx
    ys = y0 + (np.arange(ny) + 0.5) * (y1 - y0) / ny
    px, py = (a.ravel() for a in np.meshgrid(xs, ys))
    ok = np.ones(px.shape, dtype=bool)
    for z in zoner:
        ok &= ~((px > z[0]) & (px < z[2]) & (py > z[1]) & (py < z[3]))
    return px[ok], py[ok]


def rum_punkter(kontur, zoner, ytor, par):
    """Alla utvärderingspunkter för ett rum: rummets rutnät (randzon, utan slutna utrymmen) och en uppsättning per utvärderingsyta. Delas av direktljus och
    reflexer, så båda räknar på samma punkter. Returnerar (px, py, [(px_yta, py_yta) per yta])."""
    px, py, _ = utvarderingspunkter(kontur, [list(z) for z in zoner], [list(kontur)], par["randzon_mm"], par["rutnat_mm"])
    if px.size == 0:
        raise ValueError("Rummet är för litet för randzonen: inga utvärderingspunkter.")
    return px, py, [yta_punkter(y["rekt"], [list(z) for z in zoner], par) for y in ytor]


def stat_rum(par, foto, mal_lx, e, ytor, e_ytor, px, py, pxy):
    """Resultatet för ett rum ur belysningsstyrkorna e (rummets punkter) och e_ytor (en array per yta): statistik, lumen per lx och flödet för luxmålet,
    i rummet och per yta. Delas av direkt och reflexer."""
    st = _stat(e)
    lm = foto.lumen_lampor / st["em"] if st["em"] > 0 else None
    ut_y = []
    for y, ey, (qx, qy) in zip(ytor, e_ytor, pxy):
        sy = _stat(ey)
        lmy = foto.lumen_lampor / sy["em"] if sy["em"] > 0 else None
        mal = y.get("mal_lx")
        ut_y.append({"namn": y["namn"], "rekt": [round(v) for v in y["rekt"]], **sy, "lm_per_lx": lmy, "mal_lx": mal, "lm_for_mal": (lmy * mal if lmy and mal else None),
                     "punkter": [[round(float(a)), round(float(b)), round(float(c), 1)] for a, b, c in zip(qx, qy, ey)]})
    return {"totalt": st, "lm_per_lx": lm, "mal_lx": mal_lx, "lm_for_mal": (lm * mal_lx if lm and mal_lx else None), "ytor": ut_y,
            "punkter": [[round(float(a)), round(float(b)), round(float(c), 1)] for a, b, c in zip(px, py, e)]}


def berakna_rum(lampor, kontur, foto, par=None, mal_lx=None, zoner=(), ytor=()):
    """Inga reflexer, så Em ligger under vad ett program med reflexer ger, särskilt i ett litet rum. Em skalar
    linjärt med armaturens ljusflöde: `lm_per_lx` är ljusflödet per armatur som ger 1 lx i medelvärde, och `lm_for_mal` det flöde som ger `mal_lx`
    (None utan mål; alla armaturer i rummet får samma flöde). `zoner` är rektanglar för slutna utrymmen inom konturen (en WC/D-box): de får inga
    utvärderingspunkter och släpper inte igenom ljus. `ytor` är [{namn, rekt, mal_lx}]: en funktion i rummet (köksbänk, hall) som utvärderas för sig,
    med eget rutnät, eget medelvärde och eget flöde för luxmålet."""
    par = {**PARAMETRAR, **(par or {})}
    zoner = [list(z) for z in zoner]
    ytor = [dict(y) for y in ytor]
    px, py, pxy = rum_punkter(kontur, zoner, ytor, par)
    e = lux(foto, lampor, px, py, zoner, par)
    e_y = [lux(foto, lampor, qx, qy, zoner, par) for qx, qy in pxy]
    r = stat_rum(par, foto, mal_lx, e, ytor, e_y, px, py, pxy)
    return {"parametrar": par, "fotometri": {"namn": foto.namn, "platshallare": foto.platshallare, "lumen_lampor": foto.lumen_lampor},
            "antal_lampor": len(lampor), "yta_m2": (kontur[2] - kontur[0]) * (kontur[3] - kontur[1]) / 1e6, "kontur": [round(v) for v in kontur],
            "zoner": [[round(v) for v in z] for z in zoner], "lampor_xy": [[round(x), round(y)] for x, y, _ in lampor], **r}


def sok_avstand(modell_fil, regler_fil, foto, par=None, avstand=range(3000, 12001, 500)):
    """Räknar generatorns centrerade fördelning för olika armaturavstånd. Returnerar en rad per avstånd."""
    import forslag_el
    rader = []
    for s in avstand:
        pl = forslag_el.kora(modell_fil, regler_fil, {"armaturavstand_mm": s}, 100)[0]
        lampor = [(o["x"], o["y"], o.get("rot", 0)) for o in pl["objekt"] if o.get("regel") == "LJUS-INNE"]
        r = berakna(lampor, modell_fil, regler_fil, foto, par)
        rader.append({"avstand_mm": s, "antal": len(lampor), "em": r["totalt"]["em"], "emin": r["totalt"]["emin"],
                      "uo": r["totalt"]["uo"], "krav": r["krav"]})
    return rader


# --------------------------------------------------------------------------------------------------------------------
# Rapport
# --------------------------------------------------------------------------------------------------------------------
def _f(v, d=0):
    return f"{v:,.{d}f}".replace(",", " ").replace(".", ",")


def rapport(r):
    f = r["fotometri"]
    p = r["parametrar"]
    ut = []
    if f["platshallare"]:
        ut += ["=" * 78, "PLATSHÅLLARARMATUR. Talen nedan betyder inget om en verklig armatur.", "=" * 78]
    ut += [f"Armatur: {f['namn']}  ({f['kalla']})",
           f"  lampflöde i filen {_f(f['lumen_lampor'])} lm; flöde enligt fördelningen {_f(f['flode_enligt_fordelning'])} lm",
           "Platshållare i beräkningen (ingen källa anger dem): "
           f"montagehöjd {_f(p['montagehojd_mm'])} mm, arbetsplan {_f(p['arbetsplan_mm'])} mm, underhållsfaktor {_f(p['underhallsfaktor'], 2)}, "
           f"randzon {_f(p['randzon_mm'])} mm, punktavstånd {_f(p['rutnat_mm'])} mm, längdaxel i C{p['langdaxel_c']}",
           "Direktljus, utan reflexer och utan fordon; lackboxen skuggar (försiktigt antagande, höjd okänd).",
           f"{r['antal_lampor']} armaturer, fri golvyta {_f(r['yta_golv_m2'], 1)} m2, {r['totalt']['punkter']} beräkningspunkter",
           "", "Belysningsstyrka (underhållen), lx:",
           f"{'':26}{'Em':>8}{'Emin':>8}{'Emax':>8}{'Uo':>7}"]
    t = r["totalt"]
    ut.append(f"{'Hela fria ytan':26}{_f(t['em']):>8}{_f(t['emin']):>8}{_f(t['emax']):>8}{_f(t['uo'], 2):>7}")
    for y in r["per_yta"]:
        b, h = (y["yta"][2] - y["yta"][0]) / 1000, (y["yta"][3] - y["yta"][1]) / 1000
        ut.append(f"{f'Yta {_f(b, 1)} x {_f(h, 1)} m':26}{_f(y['em']):>8}{_f(y['emin']):>8}{_f(y['emax']):>8}{_f(y['uo'], 2):>7}")
    ut += ["", "Ljusflöde per armatur som krävs för kravet (EN 12464-1:2021, raderna är kandidater, ingen är vald):",
           f"{'rad':7}{'Em erf./anp. lx':>17}{'Uo krav':>9}{'Uo här':>8}{'lm erf.':>10}{'lm anp.':>10}   benämning"]
    for k in r["krav"]:
        ut.append(f"{k['ref']:7}{str(k['em_erforderlig']) + '/' + str(k['em_anpassad']):>17}{_f(k['uo_krav'], 2):>9}"
                  f"{_f(t['uo'], 2) + (' ok' if k['uo_ok'] else ' ej'):>8}{_f(k['lm_erforderlig']):>10}{_f(k['lm_anpassad']):>10}   {k['benamning'][:34]}")
    return "\n".join(ut)


def rapport_sok(rader, foto, par):
    ut = ["Sökning över armaturavstånd (generatorns centrerade fördelning). 'lm/arm.' = ljusflöde per armatur som krävs.",
          f"Armatur: {foto.namn}" + ("   <- PLATSHÅLLARE, talen betyder inget om en verklig armatur" if foto.platshallare else ""),
          f"{'avstånd':>8}{'antal':>7}{'Em':>7}{'Emin':>7}{'Uo':>6}   lm/arm. för 32.11 (500/750 lx), Uo-krav 0,60 | 13.4 (200/300 lx), Uo-krav 0,40"]
    for r in rader:
        k = {x["ref"]: x for x in r["krav"]}
        a, b = k["32.11"], k["13.4"]
        ut.append(f"{r['avstand_mm']:>8}{r['antal']:>7}{_f(r['em']):>7}{_f(r['emin']):>7}{_f(r['uo'], 2):>6}   "
                  f"{_f(a['lm_erforderlig'])}/{_f(a['lm_anpassad'])} {'ok' if a['uo_ok'] else 'ej'} | "
                  f"{_f(b['lm_erforderlig'])}/{_f(b['lm_anpassad'])} {'ok' if b['uo_ok'] else 'ej'}")
    return "\n".join(ut)


def main():
    ap = argparse.ArgumentParser(description="Ljusberäkning för hallen utanför lackboxen (rör ingen fil)")
    ap.add_argument("--modell", default=STANDARD_MODELL)
    ap.add_argument("--regler", default=STANDARD_REGLER)
    ap.add_argument("--ldt", help="Eulumdat-fil; utan den räknas platshållararmaturen")
    ap.add_argument("--lumen", type=float, help="platshållararmaturens ljusflöde")
    ap.add_argument("--placering", help="placeringsfil; lamporna (armlin, armlin_elrum, armlin_nod) räknas")
    ap.add_argument("--sok", action="store_true", help="sök över armaturavstånd")
    for k, v in PARAMETRAR.items():
        if k != "plats_lumen":
            ap.add_argument("--" + k.replace("_", "-"), type=type(v))
    a = ap.parse_args()
    par = {k: getattr(a, k) for k in PARAMETRAR if k != "plats_lumen" and getattr(a, k) is not None}
    foto = las_ldt(a.ldt) if a.ldt else plats_fotometri(a.lumen or PARAMETRAR["plats_lumen"])
    if a.sok:
        print(rapport_sok(sok_avstand(a.modell, a.regler, foto, par), foto, {**PARAMETRAR, **par}))
        return
    if a.placering:
        with open(a.placering, encoding="utf-8") as f:
            lampor = lampor_ur_placering(json.load(f))
    else:
        import forslag_el
        pl = forslag_el.kora(a.modell, a.regler, {}, 100)[0]
        lampor = [(o["x"], o["y"], o.get("rot", 0)) for o in pl["objekt"] if o.get("regel") == "LJUS-INNE"]
    print(rapport(berakna(lampor, a.modell, a.regler, foto, par)))


if __name__ == "__main__":
    main()
