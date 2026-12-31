"""Vad vilar uppdraget på som inte är bekräftat? 
Status: källa ej angiven (inget är sagt), antaget, ur A-ritning, bekräftat. Ändras värdet efter att statusen sattes syns det.
Listan är intern: inget av den skrivs på en handling. Statusen sparas i uppdragets underlagsstatus.json."""
import argparse
import datetime
import json
from pathlib import Path

import elplan
import schaktflytt

STATUS = ("antaget", "ur A-ritning", "bekräftat")
OKAND = "källa ej angiven"
FIL = "underlagsstatus.json"


def saker_alla(pl):
    """De nya vågräta kabelstegarna."""
    return [o for o in pl.get("objekt", []) if o.get("typ") == "kabelstege" and not o.get("bef") and not o.get("lodrat")]


def poster(projekt, placeringar):
    """[(namn, värde, vad som hänger på det)] ur projektinställningarna och placeringarna."""
    ut = []
    for plan, cfg in projekt.items():
        am, pl = cfg.get("arbetsmodell") or {}, placeringar[plan]
        saker = [o for o in pl.get("objekt", []) if "x" in o and not o.get("bef")]
        ut.append((f"{plan} takhöjd", am.get("takhojd"), "apparater i tak, ljusberäkning, kabelns höjd"))
        ut.append((f"{plan} golvhöjd", am.get("golv_mm"), "längden på kablar mellan våningarna"))
        ut.append((f"{plan} undertak (projektfilen)", am.get("undertak_mm"), "var kabelstegen och armaturerna får plats"))
        ut += [(f"{plan} stege {o.get('id')} höjd", o.get("h"), "kabellängder på stegen (stegar.py)") for o in saker_alla(pl)]
        schakt = {}
        for o in saker:
            if o.get("typ") in elplan.VANING_TYPER:
                schakt.setdefault(str(o.get("koppling") or "utan namn"), []).append([round(o["x"]), round(o["y"])])
        ut += [(f"{plan} schakt {n}", sorted(p), "kabellängder och centralens matning (schaktflytt.py)") for n, p in sorted(schakt.items())]
        antagna = [o for o in saker if any(v[1] == "antagande" for v in (o.get("skal") or {}).values()) or "SCHABLON" in str(o.get("regel") or "")]
        if antagna:
            ut.append((f"{plan} antagna placeringar", len(antagna), "apparater satta efter antagande eller schablon"))
    return ut


def lista(poster_, status):
    """[(namn, värde, status, anmärkning, hänger på)]. status = innehållet i underlagsstatus.json."""
    ut = []
    for namn, varde, pa in poster_:
        s = status.get(namn) or {}
        anm = f"{s.get('kalla') or ''} {s.get('datum') or ''}".strip()
        st = s.get("status") or OKAND
        if s and s.get("varde") != varde:
            st, anm = "ändrat sedan det sattes", f"var {s.get('varde')} ({s.get('status')}, {anm})"
        if varde is None:
            st = "saknas"
        ut.append((namn, varde, st, anm, pa))
    return ut


def las_status(mapp):
    f = Path(mapp) / FIL
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def oppna(mapp):
    """De rader som inte är bekräftade, för underlagsjämförelsen."""
    return [r for r in lista(poster(*schaktflytt.las(mapp)), las_status(mapp)) if r[2] != "bekräftat"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mapp")
    ap.add_argument("namn", nargs="?")
    ap.add_argument("status", nargs="?", choices=STATUS)
    ap.add_argument("--kalla", default="")
    a = ap.parse_args()
    alla = poster(*schaktflytt.las(a.mapp))
    if a.namn:
        varden = {n: v for n, v, _ in alla}
        if a.namn not in varden or not a.status:
            ap.error(f"ange ett av namnen och en status: {', '.join(varden)}")
        status = las_status(a.mapp)
        status[a.namn] = {"status": a.status, "kalla": a.kalla, "datum": datetime.date.today().isoformat(), "varde": varden[a.namn]}
        (Path(a.mapp) / FIL).write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
    for namn, varde, st, anm, pa in lista(alla, las_status(a.mapp)):
        print(f"{namn:28} {str(varde):24} {st:24} {anm}  → {pa}")


if __name__ == "__main__":
    main()
