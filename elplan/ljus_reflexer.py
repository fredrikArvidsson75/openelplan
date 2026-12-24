#!/usr/bin/env python3
"""Belysningsberäkning med reflexer för hallen, i Radiance, plus PDF-rapport.

Varför en andra beräkning: ljusberakning.py räknar bara direktljus (snabbt, räknas om efter varje ändring). Här räknas ljus som
studsar mot tak, väggar, golv och lackbox. Det tar minuter, så den körs på knapptryck (elplan, panelen Ljus).

Vad som räknas (samma indata som ljusberakning.py: lampor ur placeringen, rumsmodellens kontur och lackbox, montagehöjd,
arbetsplan, randzon, rutnät, underhållsfaktor, armaturens fotometri ur armatur.ldt):
  - Hallen byggs som en sluten låda: golv, plant tak, fyra väggar och lackboxen som en kropp från golv till tak.
    Portar, dörrar och fönster ingår inte. Fordon, pelare och hyllor ingår inte.
  - Armaturerna är punktkällor i montagehöjd med fotometrin ur filen (LDT skrivs som IES, IES går genom Radiances ies2rad).
  - Reflexfaktorer tak, vägg (lackboxen lika) och golv, antal studsar. INGEN källa anger reflexfaktorerna: de är antaganden
    (standard 0,7 / 0,5 / 0,2) och skrivs ut i varje rapport.
  - Radiance ger belysningsstyrka i W/m2; lux = 179 x (0,265 R + 0,670 G + 0,065 B). Underhållsfaktorn läggs på efteråt.
  - Takhöjden är det lägsta måttet ur sektionen (vid långsidorna), plant. Nockens höjd ingår inte.

Kalibrering mot armaturens egen fördelning (en armatur 5,15 m över punkterna, bara direktljus): 194,2 lx rakt under, 109,1 lx
vid gamma 30 och 8,0 lx vid gamma 60, lika med Eulumdat-filens värden. Hallen med direktljus: Radiance 287,3 lx i medel mot
290,1 lx i ljusberakning.py.

Bara rotationssymmetriska armaturer (Isym 1, och platshållararmaturen). Asymmetrisk fotometri kräver att armaturens riktning
(rot, langdaxel_c) kontrolleras mot en riktig fil först, och ger felmeddelande.

Rör ingen fil i trädet. Arbetsfiler läggs i systemets temp-mapp och tas bort.
Radiance kommer ur Python-paketet pyradiance (pip install pyradiance).
"""
import firma
import datetime
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

HER = os.path.dirname(os.path.abspath(__file__))
if HER not in sys.path:
    sys.path.insert(0, HER)
import ljusberakning as lj  # noqa: E402

REFL_STD = {"refl_tak": 0.7, "refl_vagg": 0.5, "refl_golv": 0.2, "studsar": 4}
# Radiance-inställningar för reflexberäkningen (de som gav stabilt resultat i provet: 4 och 6 studsar skilde 2 lx av 356)
AMB = ["-ad", "4096", "-as", "1024", "-aa", "0.1", "-ar", "256", "-lr", "8", "-lw", "1e-4"]
EFFEKTIV_LUMEN = 179.0


class Avbruten(Exception):
    pass


def radiance_mapp():
    """Mappen för pyradiance (med bin/ och lib/) eller None. Hittas även när användarens site-packages inte ligger i sökvägen
    (python -I)."""
    kand = []
    try:
        import pyradiance
        kand.append(Path(pyradiance.__file__).resolve().parent)
    except ImportError:
        pass
    try:
        import site
        kand.append(Path(site.getusersitepackages()) / "pyradiance")
    except Exception:  # noqa: BLE001
        pass
    if os.environ.get("RADIANCE_DIR"):
        kand.append(Path(os.environ["RADIANCE_DIR"]))
    for k in kand:
        if (k / "bin" / "rtrace.exe").exists() or (k / "bin" / "rtrace").exists():
            return k
    return None


def _miljo(rm):
    return {**os.environ, "RAYPATH": "." + os.pathsep + str(rm / "lib"), "PATH": str(rm / "bin") + os.pathsep + os.environ.get("PATH", "")}


def _exe(rm, namn):
    p = rm / "bin" / (namn + ".exe")
    return str(p if p.exists() else rm / "bin" / namn)


def _flaggor():
    return subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def _kor(args, cwd, env, indata=None):
    r = subprocess.run(args, cwd=cwd, env=env, input=indata, capture_output=True, creationflags=_flaggor())
    if r.returncode != 0:
        raise RuntimeError(f"{Path(args[0]).stem} gav felkod {r.returncode}: {r.stderr.decode('latin-1')[:400]}")
    return r


def skriv_ies(foto, sokvag):
    """Skriver en Fotometri (absolut cd) som IES LM-63 typ C. Returnerar True om fördelningen är rotationssymmetrisk."""
    tab = foto.tabell
    sym = bool(np.allclose(tab, tab[0]))
    if sym:
        c, tab = np.array([0.0]), tab[:1]
    else:
        c = foto.c
    rader = ["IESNA:LM-63-2002", "[TEST] " + foto.namn[:60], "TILT=NONE",
             f"1 -1 1 {len(foto.g)} {len(c)} 1 2 0 0 0", "1.0 1.0 0.0",
             " ".join(f"{v:g}" for v in foto.g), " ".join(f"{v:g}" for v in c)]
    rader += [" ".join(f"{v:.3f}" for v in rad) for rad in tab]
    with open(sokvag, "w", newline="\n") as f:
        f.write("\n".join(rader) + "\n")
    return sym


def lux_ur_rgb(rgb):
    rgb = np.asarray(rgb, dtype=float).reshape(-1, 3)
    return EFFEKTIV_LUMEN * (0.265 * rgb[:, 0] + 0.670 * rgb[:, 1] + 0.065 * rgb[:, 2])


def _rad_poly(f, mat, namn, pts):
    f.append(f"{mat} polygon {namn} 0 0 {3 * len(pts)} " + " ".join(f"{a:.4f} {b:.4f} {c:.4f}" for a, b, c in pts))


def _kropp(f, mat, namn, x0, y0, x1, y1, h):
    """Slutna lådan [x0,x1] x [y0,y1] x [0,h] (m) som sex ytor."""
    _rad_poly(f, mat, namn + "_n", [(x0, y0, 0), (x1, y0, 0), (x1, y1, 0), (x0, y1, 0)])
    _rad_poly(f, mat, namn + "_u", [(x0, y0, h), (x0, y1, h), (x1, y1, h), (x1, y0, h)])
    _rad_poly(f, mat, namn + "_s", [(x0, y0, 0), (x0, y0, h), (x1, y0, h), (x1, y0, 0)])
    _rad_poly(f, mat, namn + "_o", [(x1, y0, 0), (x1, y0, h), (x1, y1, h), (x1, y1, 0)])
    _rad_poly(f, mat, namn + "_nn", [(x1, y1, 0), (x1, y1, h), (x0, y1, h), (x0, y1, 0)])
    _rad_poly(f, mat, namn + "_v", [(x0, y1, 0), (x0, y1, h), (x0, y0, h), (x0, y0, 0)])


def krav_rader(totalt, foto, regler_fil):
    ut = []
    for k in lj.nivakrav(regler_fil):
        em = totalt["em"]
        ut.append({"ref": k["ref"], "benamning": k["benamning"], "uo_krav": k["uo"], "uo_ok": totalt["uo"] >= k["uo"],
                   "em_erforderlig": k["em_lx_erforderlig"], "em_anpassad": k["em_lx_anpassad"],
                   "lm_erforderlig": foto.lumen_lampor * k["em_lx_erforderlig"] / em if em > 0 else None,
                   "lm_anpassad": foto.lumen_lampor * k["em_lx_anpassad"] / em if em > 0 else None})
    return ut


def _trace(lampor, kontur, zoner, htak, zlampa, zplan, px, py, par, foto, rm, say, avbryt, antal_processer):
    """Radiance-körningen: slutet rum (golv, plant tak, fyra väggar, slutna utrymmen som kroppar från golv till tak), armaturerna som punktkällor på
    höjden zlampa, belysningsstyrka i punkterna (px, py) på höjden zplan.  Returnerar (lux med
    underhållsfaktorn, Radiance-version)."""
    studsar = int(par["studsar"])
    tmp = Path(tempfile.mkdtemp(prefix="elplan_rad_"))
    try:
        say("Förbereder armaturens fotometri")
        if not skriv_ies(foto, tmp / "arm.ies"):
            raise ValueError("Reflexberäkningen stöder bara rotationssymmetriska armaturer (Eulumdat Isym 1) tills riktningen "
                             "(rot, langdaxel_c) är kontrollerad mot en riktig fil.")
        env = _miljo(rm)
        _kor([_exe(rm, "ies2rad"), "-dm", "-o", "arm", "arm.ies"], str(tmp), env)
        arm = (tmp / "arm.rad").read_text(encoding="latin-1").replace("'", "")
        modif = arm[:arm.index("arm_light sphere")]          # armaturens två modifierare; sfären skrivs per lampa nedan
        x0, y0, x1, y1 = (v / 1000.0 for v in kontur)
        s = [f"void plastic golv 0 0 5 {par['refl_golv']} {par['refl_golv']} {par['refl_golv']} 0 0",
             f"void plastic tak 0 0 5 {par['refl_tak']} {par['refl_tak']} {par['refl_tak']} 0 0",
             f"void plastic vagg 0 0 5 {par['refl_vagg']} {par['refl_vagg']} {par['refl_vagg']} 0 0", modif]
        _rad_poly(s, "golv", "golv", [(x0, y0, 0), (x1, y0, 0), (x1, y1, 0), (x0, y1, 0)])
        _rad_poly(s, "tak", "tak", [(x0, y0, htak), (x0, y1, htak), (x1, y1, htak), (x1, y0, htak)])
        _rad_poly(s, "vagg", "v1", [(x0, y0, 0), (x0, y0, htak), (x1, y0, htak), (x1, y0, 0)])
        _rad_poly(s, "vagg", "v2", [(x1, y0, 0), (x1, y0, htak), (x1, y1, htak), (x1, y1, 0)])
        _rad_poly(s, "vagg", "v3", [(x1, y1, 0), (x1, y1, htak), (x0, y1, htak), (x0, y1, 0)])
        _rad_poly(s, "vagg", "v4", [(x0, y1, 0), (x0, y1, htak), (x0, y0, htak), (x0, y0, 0)])
        for i, z in enumerate(zoner):
            bx0, by0, bx1, by1 = (v / 1000.0 for v in z)
            _kropp(s, "vagg", f"lackbox{i}", bx0, by0, bx1, by1, htak)
        for i, (lx, ly, _) in enumerate(lampor):
            s.append(f"arm_light sphere lampa{i} 0 0 4 {lx / 1000.0:.4f} {ly / 1000.0:.4f} {zlampa:.4f} 0.0005")
        (tmp / "hall.rad").write_text("\n".join(s) + "\n")
        okt = _kor([_exe(rm, "oconv"), "hall.rad"], str(tmp), env).stdout
        (tmp / "hall.oct").write_bytes(okt)

        n = max(1, min(antal_processer or os.cpu_count() or 1, 8, math.ceil(px.size / 40)))
        say(f"Radiance räknar {px.size} punkter på {n} processer")
        rtrace = _exe(rm, "rtrace")
        delar = np.array_split(np.arange(px.size), n)           # sammanhängande remsor: varje process delar ambient-cache med sina grannar
        procs = []
        for i, idx in enumerate(delar):
            inp = tmp / f"p{i}.txt"
            inp.write_text("\n".join(f"{px[j] / 1000.0:.4f} {py[j] / 1000.0:.4f} {zplan:.4f} 0 0 1" for j in idx) + "\n")
            ut = open(tmp / f"u{i}.txt", "wb")
            fel = open(tmp / f"e{i}.txt", "wb")
            inn = open(inp, "rb")
            p = subprocess.Popen([rtrace, "-h", "-I", "-w", "-ab", str(studsar)] + AMB + ["hall.oct"], cwd=str(tmp), env=env,
                                 stdin=inn, stdout=ut, stderr=fel, creationflags=_flaggor())
            procs.append((p, ut, fel, inn))
        klara = 0
        while True:
            if avbryt is not None and avbryt.is_set():
                for p, ut, fel, inn in procs:
                    p.kill()
                    p.wait()
                    ut.close()
                    fel.close()
                    inn.close()
                raise Avbruten("Avbruten")
            nu = sum(1 for p, *_ in procs if p.poll() is not None)
            if nu != klara:
                klara = nu
                say(f"Radiance: {klara} av {n} delar klara")
            if klara == n:
                break
            time.sleep(0.5)
        e = np.zeros(px.size)
        for i, (p, ut, fel, inn) in enumerate(procs):
            ut.close()
            fel.close()
            inn.close()
            if p.returncode != 0:
                raise RuntimeError(f"rtrace gav felkod {p.returncode}: {(tmp / f'e{i}.txt').read_bytes().decode('latin-1')[:300]}")
            rgb = np.array([[float(v) for v in rad.split()] for rad in (tmp / f"u{i}.txt").read_text().strip().splitlines()])
            e[delar[i]] = lux_ur_rgb(rgb)
        e *= par["underhallsfaktor"]
        try:
            ver = _kor([rtrace, "-version"], str(tmp), env).stdout.decode("latin-1").strip().splitlines()[0]
        except Exception:  # noqa: BLE001
            ver = "Radiance"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return e, ver


def berakna(lampor, modell_fil, regler_fil, foto, par=None, rum=0, framsteg=None, avbryt=None, antal_processer=None):
    """Reflexberäkningen för en uppsättning lampor [(x, y, rot)] i mm. Returnerar samma form som ljusberakning.berakna plus
    'direkt' (elplans direktljus på samma punkter), 'reflexer' (indata), 'punkter' [[x, y, lux]], 'lampor_xy' och 'tid_s'.
    framsteg(text) anropas med korta statusrader; avbryt är en threading.Event."""
    t0 = time.time()
    say = framsteg or (lambda s: None)
    rm = radiance_mapp()
    if rm is None:
        raise RuntimeError("Radiance saknas. Installera med: python -m pip install pyradiance")
    par = {**lj.PARAMETRAR, **REFL_STD, **(par or {})}
    for k in ("refl_tak", "refl_vagg", "refl_golv"):
        if not 0 < float(par[k]) < 1:
            raise ValueError(f"{k} måste vara mellan 0 och 1 (fick {par[k]})")
    studsar = int(par["studsar"])
    if not lampor:
        raise ValueError("Inga allmänarmaturer (linjära) placerade.")
    with open(modell_fil, encoding="utf-8") as f:
        m = json.load(f)
    rum_m = m["rum"][rum]
    zoner = [z["rekt"] for z in rum_m.get("zoner", [])]
    marg = m["parametrar"].get("lackbox_marginal_mm", {}).get("varde", 0)
    ytor = lj._fria_ytor(rum_m["kontur"], zoner, marg)
    px, py, yta = lj.utvarderingspunkter(rum_m["kontur"], zoner, ytor, par["randzon_mm"], par["rutnat_mm"])
    htak = float(par.get("takhojd_mm") or rum_m["hojd_mm"]["vid_langsidor"]) / 1000.0
    zlampa, zplan = par["montagehojd_mm"] / 1000.0, par["arbetsplan_mm"] / 1000.0
    if not zplan < zlampa < htak:
        raise ValueError(f"Montagehöjden {zlampa:g} m måste ligga mellan arbetsplanet {zplan:g} m och taket {htak:g} m")
    direkt = lj.berakna(lampor, modell_fil, regler_fil, foto, par, rum)

    e, ver = _trace(lampor, rum_m["kontur"], zoner, htak, zlampa, zplan, px, py, par, foto, rm, say, avbryt, antal_processer)

    totalt = lj._stat(e)
    per_yta = [{"yta": [round(v) for v in r], **lj._stat(e[yta == i])} for i, r in enumerate(ytor)]
    return {"parametrar": par, "fotometri": {"namn": foto.namn, "platshallare": foto.platshallare, "kalla": foto.kalla,
                                             "lumen_lampor": foto.lumen_lampor, "flode_enligt_fordelning": foto.flode_lm()},
            "antal_lampor": len(lampor), "totalt": totalt, "per_yta": per_yta, "krav": krav_rader(totalt, foto, regler_fil),
            "yta_golv_m2": sum((r[2] - r[0]) * (r[3] - r[1]) for r in ytor) / 1e6,
            "direkt": {"totalt": direkt["totalt"], "per_yta": direkt["per_yta"]},
            "reflexer": {"tak": par["refl_tak"], "vagg": par["refl_vagg"], "golv": par["refl_golv"], "studsar": studsar,
                         "takhojd_mm": round(htak * 1000), "program": ver},
            "punkter": [[round(float(a)), round(float(b)), round(float(c), 1)] for a, b, c in zip(px, py, e)],
            "lampor_xy": [[round(x), round(y)] for x, y, _ in lampor],
            "lackboxar": [[round(v) for v in z] for z in zoner], "kontur": [round(v) for v in rum_m["kontur"]],
            "datum": datetime.date.today().isoformat(), "tid_s": round(time.time() - t0, 1)}


def berakna_rum(lampor, kontur, zoner, foto, par=None, mal_lx=None, ytor=(), framsteg=None, avbryt=None, antal_processer=None):
    """Takhöjden är parametern `takhojd_mm` (krävs: den antas aldrig).
    Armaturen sitter på montagehojd_mm, men högst 20 mm under taket så att källan inte ligger i takets plan. Reflexfaktorerna (REFL_STD) är antaganden utan källa
    och skrivs ut i resultatet. Returnerar samma form som ljusberakning.berakna_rum plus 'direkt' (direktljus på samma punkter), 'reflexer' och 'tid_s'.
    Portar, dörrar, fönster, möbler och inredning ingår inte: rummet är en tom låda."""
    t0 = time.time()
    say = framsteg or (lambda s: None)
    rm = radiance_mapp()
    if rm is None:
        raise RuntimeError("Radiance saknas. Installera med: python -m pip install pyradiance")
    par = {**lj.PARAMETRAR, **REFL_STD, **(par or {})}
    for k in ("refl_tak", "refl_vagg", "refl_golv"):
        if not 0 < float(par[k]) < 1:
            raise ValueError(f"{k} måste vara mellan 0 och 1 (fick {par[k]})")
    if not par.get("takhojd_mm"):
        raise ValueError("takhojd_mm saknas: takhöjden antas inte")
    if not lampor:
        raise ValueError("Inga armaturer i rummet.")
    zoner = [list(z) for z in zoner]
    ytor = [dict(y) for y in ytor]
    px, py, pxy = lj.rum_punkter(kontur, zoner, ytor, par)
    htak = float(par["takhojd_mm"]) / 1000.0
    zlampa, zplan = min(float(par["montagehojd_mm"]), float(par["takhojd_mm"]) - 20.0) / 1000.0, par["arbetsplan_mm"] / 1000.0
    if not zplan < zlampa < htak:
        raise ValueError(f"Montagehöjden {zlampa:g} m måste ligga mellan arbetsplanet {zplan:g} m och taket {htak:g} m")
    direkt = lj.berakna_rum(lampor, kontur, foto, {**par, "montagehojd_mm": zlampa * 1000.0}, mal_lx, zoner, ytor)
    qx = np.concatenate([px] + [q[0] for q in pxy])
    qy = np.concatenate([py] + [q[1] for q in pxy])
    e_alla, ver = _trace(lampor, kontur, zoner, htak, zlampa, zplan, qx, qy, {**par, "montagehojd_mm": zlampa * 1000.0}, foto, rm, say, avbryt, antal_processer)
    e = e_alla[:px.size]
    e_y, n0 = [], px.size
    for q in pxy:
        e_y.append(e_alla[n0:n0 + q[0].size])
        n0 += q[0].size
    r = lj.stat_rum(par, foto, mal_lx, e, ytor, e_y, px, py, pxy)
    return {"parametrar": par, "fotometri": {"namn": foto.namn, "platshallare": foto.platshallare, "lumen_lampor": foto.lumen_lampor},
            "antal_lampor": len(lampor), "yta_m2": (kontur[2] - kontur[0]) * (kontur[3] - kontur[1]) / 1e6, "kontur": [round(v) for v in kontur],
            "zoner": [[round(v) for v in z] for z in zoner], "lampor_xy": [[round(x), round(y)] for x, y, _ in lampor], **r,
            "direkt": {k: direkt[k] for k in ("totalt", "lm_per_lx", "lm_for_mal", "ytor")},
            "reflexer": {"tak": par["refl_tak"], "vagg": par["refl_vagg"], "golv": par["refl_golv"], "studsar": int(par["studsar"]),
                         "takhojd_mm": round(htak * 1000), "armaturhojd_mm": round(zlampa * 1000), "program": ver},
            "datum": datetime.date.today().isoformat(), "tid_s": round(time.time() - t0, 1)}


# --------------------------------------------------------------------------------------------------------------------
# PDF-rapport
# --------------------------------------------------------------------------------------------------------------------
A4L = (841.9, 595.3)
MARG = 28.0
GRA = (0.35, 0.35, 0.35)
STEG_LX = 50


def _f(v, d=0):
    return lj._f(v, d)


def _farg(t):
    stopp = [(0.0, (0.16, 0.18, 0.58)), (0.25, (0.10, 0.55, 0.85)), (0.5, (0.25, 0.75, 0.38)), (0.75, (0.97, 0.86, 0.22)),
             (1.0, (0.86, 0.20, 0.15))]
    t = min(1.0, max(0.0, t))
    for (a, ca), (b, cb) in zip(stopp, stopp[1:]):
        if t <= b:
            u = (t - a) / (b - a)
            return tuple(ca[i] + (cb[i] - ca[i]) * u for i in range(3))
    return stopp[-1][1]


def rapport_pdf(res, info, mal):
    """Rapporten som A4-PDF (liggande), två sidor: förutsättningar, resultat och kravrader; plan med belysningsstyrka i
    färgband. res = berakna(...); info = {projekt, status, ritad_av}. Inget värde hittas på: tomma fält lämnas tomma."""
    import pymupdf as fitz
    PW, PH = A4L
    doc = fitz.open()
    p = res["parametrar"]
    f = res["fotometri"]
    rf = res["reflexer"]

    def ny_sida(n):
        s = doc.new_page(width=PW, height=PH)

        def tx(x, y, txt, pt=9, font="helv", color=(0, 0, 0)):
            s.insert_text(fitz.Point(x, y), str(txt).replace("–", "-").replace("—", "-").replace("×", "x"), fontsize=pt, fontname=font, color=color)

        s.draw_rect(fitz.Rect(MARG, MARG, PW - MARG, PH - MARG), width=1.0)
        tx(MARG + 8, MARG + 26, firma.KORT, 18, "hebo")
        tx(MARG + 8, MARG + 40, firma.BYRA, 8)
        tx(MARG + 200, MARG + 14, "UPPDRAG", 5.5, "helv", GRA)
        tx(MARG + 200, MARG + 30, info.get("projekt", ""), 11, "hebo")
        tx(MARG + 200, MARG + 54, "BELYSNINGSBERÄKNING, HALLEN PLAN 1", 12, "hebo")
        for i, (e, v) in enumerate((("DATUM", res.get("datum", "")), ("STATUS", info.get("status", "")),
                                    ("RITAD AV", info.get("ritad_av", "")), ("BLAD", f"{n} / 2"))):
            x = PW - MARG - 4 * 90 + i * 90
            s.draw_rect(fitz.Rect(x, MARG, x + 90, MARG + 40), width=0.5)
            tx(x + 3, MARG + 8, e, 5.5, "helv", GRA)
            tx(x + 3, MARG + 24, v, 9)
        return s, tx

    # ---------------- sida 1
    s, tx = ny_sida(1)
    y = MARG + 72
    tx(MARG + 8, y, "FÖRUTSÄTTNINGAR", 9, "hebo")
    rader = [f"Armatur: {f['namn']}, {_f(f['lumen_lampor'])} lm per armatur, {res['antal_lampor']} st"
             + (" (PLATSHÅLLARARMATUR, talen gäller ingen verklig armatur)" if f["platshallare"] else ""),
             f"Fotometri: {f['kalla']}",
             f"Montagehöjd (underkant) {_f(p['montagehojd_mm'])} mm, arbetsplan {_f(p['arbetsplan_mm'])} mm över golv, "
             f"takhöjd {_f(rf['takhojd_mm'])} mm (plant tak)",
             f"Underhållsfaktor {_f(p['underhallsfaktor'], 2)}",
             f"Reflexfaktorer (antagna): tak {_f(rf['tak'], 2)}, väggar och lackbox {_f(rf['vagg'], 2)}, golv {_f(rf['golv'], 2)}",
             f"Beräkningsyta: fri golvyta {_f(res['yta_golv_m2'], 1)} m2, punktavstånd {_f(p['rutnat_mm'])} mm, "
             f"randzon {_f(p['randzon_mm'])} mm mot väggar och lackbox, {_f(res['totalt']['punkter'])} punkter",
             f"Beräkningsprogram: {rf['program']}, {rf['studsar']} reflexstudsar",
             "Portar, dörrar, fönster och fordon ingår inte. Lackboxen går från golv till tak."]
    for r in rader:
        y += 13
        tx(MARG + 8, y, r, 8.5)
    y += 26
    tx(MARG + 8, y, "RESULTAT, UNDERHÅLLEN BELYSNINGSSTYRKA PÅ ARBETSPLANET", 9, "hebo")
    kol = [("", MARG + 8), ("Em lx", MARG + 250), ("Emin lx", MARG + 310), ("Emax lx", MARG + 380), ("Uo", MARG + 450)]
    y += 14
    for t, x in kol:
        tx(x, y, t, 8, "hebo")
    s.draw_line(fitz.Point(MARG + 8, y + 4), fitz.Point(MARG + 490, y + 4), width=0.5)

    def rad_tal(namn, st, fet=False):
        nonlocal y
        y += 13
        for (_, x), v in zip(kol, (namn, _f(st["em"]), _f(st["emin"]), _f(st["emax"]), _f(st["uo"], 2))):
            tx(x, y, v, 8.5, "hebo" if fet else "helv")

    rad_tal("Hela fria ytan, med reflexer", res["totalt"], True)
    rad_tal("Hela fria ytan, bara direktljus", res["direkt"]["totalt"])
    for i, ya in enumerate(res["per_yta"]):
        b, h = (ya["yta"][2] - ya["yta"][0]) / 1000, (ya["yta"][3] - ya["yta"][1]) / 1000
        rad_tal(f"Yta {_f(b, 1)} x {_f(h, 1)} m, med reflexer", ya)
    y += 26
    tx(MARG + 8, y, "KRAVRADER (SS-EN 12464-1:2021, kandidater, ingen rad är vald)", 9, "hebo")
    kol2 = [("Rad", MARG + 8), ("Em krav lx", MARG + 300), ("Uo krav", MARG + 380), ("Em här lx", MARG + 440), ("Uo här", MARG + 510)]
    y += 14
    for t, x in kol2:
        tx(x, y, t, 8, "hebo")
    s.draw_line(fitz.Point(MARG + 8, y + 4), fitz.Point(MARG + 560, y + 4), width=0.5)
    for k in res["krav"]:
        y += 13
        vals = (f"{k['ref']} {k['benamning']}"[:62], f"{_f(k['em_erforderlig'])} / {_f(k['em_anpassad'])}", _f(k["uo_krav"], 2),
                _f(res["totalt"]["em"]), _f(res["totalt"]["uo"], 2))
        for (_, x), v in zip(kol2, vals):
            tx(x, y, v, 8.5)
    tx(MARG + 8, PH - MARG - 10, "Em krav: erforderlig / anpassad. Reflexfaktorerna är antaganden som ingen källa anger.", 7, "helv", GRA)

    # ---------------- sida 2: plan med färgband
    s, tx = ny_sida(2)
    pts = np.array(res["punkter"], dtype=float)
    kx0, ky0, kx1, ky1 = res["kontur"]
    dispW, dispH = PW - 2 * MARG - 250.0, PH - MARG - (MARG + 70) - 24
    skala = min(dispW / (kx1 - kx0), dispH / (ky1 - ky0))                   # pt per mm
    ox, oy = MARG + 12, MARG + 70

    def pa(x, y_):
        return ox + (x - kx0) * skala, oy + (ky1 - y_) * skala

    lo = math.floor(pts[:, 2].min() / STEG_LX) * STEG_LX
    hi = max(lo + STEG_LX, math.ceil(pts[:, 2].max() / STEG_LX) * STEG_LX)
    band = [(a, a + STEG_LX) for a in range(int(lo), int(hi), STEG_LX)]
    xs = np.unique(pts[:, 0])
    ys = np.unique(pts[:, 1])
    cw = float(np.median(np.diff(xs))) if xs.size > 1 else 500.0
    ch = float(np.median(np.diff(ys))) if ys.size > 1 else 500.0
    ax, ay = pa(kx0, ky1)
    s.draw_rect(fitz.Rect(ax, ay, ax + (kx1 - kx0) * skala, ay + (ky1 - ky0) * skala), width=0.8, fill=(0.93, 0.93, 0.93))
    for x, y_, e in pts:
        b = min(len(band) - 1, int((e - lo) // STEG_LX))
        a1, b1 = pa(x - cw / 2, y_ + ch / 2)
        a2, b2 = pa(x + cw / 2, y_ - ch / 2)
        c = _farg((b + 0.5) / len(band))
        s.draw_rect(fitz.Rect(a1, b1, a2, b2), width=0, fill=c)
    for z in res["lackboxar"]:
        a1, b1 = pa(z[0], z[3])
        a2, b2 = pa(z[2], z[1])
        s.draw_rect(fitz.Rect(a1, b1, a2, b2), width=0.8, fill=(0.62, 0.62, 0.62))
        tx((a1 + a2) / 2 - 28, (b1 + b2) / 2, "Lackbox", 9, "hebo", (1, 1, 1))
    for lx, ly in res["lampor_xy"]:
        cx, cy = pa(lx, ly)
        s.draw_circle(fitz.Point(cx, cy), 2.6, color=(0, 0, 0), fill=(1, 1, 1), width=0.6)
    s.draw_rect(fitz.Rect(ax, ay, ax + (kx1 - kx0) * skala, ay + (ky1 - ky0) * skala), width=1.0)
    # måttstock 5 m
    mx, my = ax, ay + (ky1 - ky0) * skala + 11
    s.draw_line(fitz.Point(mx, my), fitz.Point(mx + 5000 * skala, my), width=1.0)
    tx(mx + 5000 * skala + 4, my + 3, "5 m", 7.5)
    # teckenförklaring
    lx0 = PW - MARG - 230
    tx(lx0, MARG + 82, "Lux på arbetsplanet, med reflexer", 9, "hebo")
    for i, (a, b) in enumerate(reversed(band)):
        yy = MARG + 94 + i * 15
        s.draw_rect(fitz.Rect(lx0, yy, lx0 + 22, yy + 12), width=0.3, fill=_farg((len(band) - 1 - i + 0.5) / len(band)))
        tx(lx0 + 30, yy + 9.5, f"{a} - {b} lx", 8.5)
    yy = MARG + 94 + len(band) * 15 + 14
    for t in (f"Em {_f(res['totalt']['em'])} lx, Emin {_f(res['totalt']['emin'])} lx", f"Uo {_f(res['totalt']['uo'], 2)}",
              f"{res['antal_lampor']} armaturer (cirklar)", "Ljust grått: randzon utan beräkningspunkter"):
        tx(lx0, yy, t, 8.5)
        yy += 12
    mal = Path(mal)
    mal.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(mal))
    return mal
