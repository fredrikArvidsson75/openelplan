#!/usr/bin/env python3
"""hojdkontroll.py - redovisar vilka höjder en placering har och vilken regel i rumschecklistor.json som bär var och en.

    python -I -X utf8 hojdkontroll.py <placering.json>            (en rad per symboltyp och höjd)
    python -I -X utf8 hojdkontroll.py <placering.json> --utan-regel   (bara raderna som ingen regel bär)
    python -I -X utf8 hojdkontroll.py --regler                    (alla höjdregler i rumschecklistor.json)

Höjden är den OpenElplan räknar (elplan.hojd_med_kalla): objektets egen h, kompisens, rumstypens, takhöjden eller typens
standard. En regel bär en rad när punktens symbol är objektets typ och punktens hojd_mm är samma tal.  Skriptet läser bara; det ändrar inget i placeringen och inget i Elplans beräkning.
En träff betyder att regeln har samma symbol och samma tal, inte att regeln gäller objektets ändamål (uttag i en kombinationsram på 1 000 räknas som matplatsens uttag, MP-1).
Befintliga objekt (bef) räknas inte."""
import argparse
import collections
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ELPLAN_KALLOR = {"takhöjd": "takhöjd i rummet (ELPLAN_REGLER)", "kompis": "kompisens höjd (ELPLAN_REGLER, Datauttagets höjd)", "rumstyp": "rumstypens höjd (rumschecklistor.json)"}
sys.path.insert(0, str(HERE))
import elplan  # noqa: E402


def las_regler(sokvag=None):
    """Alla punkter med höjd i rumschecklistor.json: lista av dict med grupp, id, symbol, symboler (symbol plus fältet symboler), hojd_mm (eller None), referens, avstand_mm, status."""
    cl = json.loads(Path(sokvag or HERE / "rumschecklistor.json").read_text(encoding="utf-8"))
    ut = []
    grupper = [("alla_rum", cl.get("alla_rum") or {})] + list((cl.get("rumstyper") or {}).items())
    for g, blk in grupper:
        for p in blk.get("punkter", []):
            if p.get("hojd_mm") is None and not p.get("referens"):
                continue
            ut.append({"grupp": g, "id": p["id"], "symbol": p.get("symbol", ""), "hojd_mm": p.get("hojd_mm"), "symboler": sorted({p.get("symbol", ""), *(p.get("symboler") or [])} - {""}),
                       "referens": p.get("referens", ""), "avstand_mm": p.get("avstand_mm"), "status": p.get("status", ""),
                       "text": p.get("text", "")})
    return ut


def hojdrader(pl, regler):
    """Rader (typ, höjd mm eller None, källa, antal, bärande regel-id, relativa regel-id) för en placering, sorterade på typ och höjd."""
    c = collections.Counter()
    for o in pl.get("objekt", []):
        if o.get("bef"):
            continue
        h, kalla = elplan.hojd_med_kalla(pl, o)
        c[(o.get("typ", ""), h, (kalla.split(" ")[0] if kalla else ""))] += 1
    rader = []
    for (typ, h, kalla), n in c.items():
        bar = sorted({r["id"] for r in regler if typ in r["symboler"] and r["hojd_mm"] is not None and h is not None and r["hojd_mm"] == h})
        rel = sorted({r["id"] for r in regler if typ in r["symboler"] and r["hojd_mm"] is None and r["referens"]})
        rader.append((typ, h, kalla, n, bar, rel))
    return sorted(rader, key=lambda r: (r[0], -1 if r[1] is None else r[1]))


def skriv_regler(regler):
    print(f"{'id':<11}{'symbol':<18}{'höjd':>16}  {'status':<10}text")
    for r in regler:
        if r["hojd_mm"] is not None:
            h = f"{r['hojd_mm']:,}".replace(",", " ")
        else:
            h = f"{r['referens']} {r['avstand_mm']:+d}"
        print(f"{r['id']:<11}{r['symbol']:<18}{h:>16}  {r['status']:<10}{r['text'][:90]}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("placering", nargs="?", help="placering.json")
    ap.add_argument("--regler", action="store_true", help="skriv alla höjdregler i rumschecklistor.json och avsluta")
    ap.add_argument("--utan-regel", action="store_true", help="visa bara rader som ingen regel bär")
    ap.add_argument("--rumschecklista", default=None, help="annan rumschecklistor.json")
    a = ap.parse_args(argv)
    regler = las_regler(a.rumschecklista)
    if a.regler:
        skriv_regler(regler)
        return 0
    if not a.placering:
        ap.error("ange en placering.json, eller --regler")
    pl = json.loads(Path(a.placering).read_text(encoding="utf-8"))
    rader = hojdrader(pl, regler)
    tot = sum(r[3] for r in rader)
    med = sum(r[3] for r in rader if r[1] is not None)
    bar = sum(r[3] for r in rader if r[4] or r[2] in ELPLAN_KALLOR)
    print(f"{'typ':<20}{'höjd mm':>8}  {'antal':>5}  {'källa':<9}regel")
    for typ, h, kalla, n, b, rel in rader:
        if a.utan_regel and (b or h is None or kalla in ELPLAN_KALLOR):
            continue
        if b:
            reg = ", ".join(b)
        elif kalla in ELPLAN_KALLOR:
            reg = f"OpenElplan: {ELPLAN_KALLOR[kalla]}"
        else:
            reg = "ingen regel" + (f" (relativ: {', '.join(rel)})" if rel else "")
        print(f"{typ:<20}{'saknas' if h is None else h:>8}  {n:>5}  {kalla or '-':<9}{reg}")
    print("\nEn träff är samma symbol och samma tal, inte att regeln gäller objektets ändamål.")
    print(f"{tot} objekt (utan befintliga): {med} har höjd, {tot - med} saknar; {bar} bärs av en regel med samma tal eller av Elplans egen uppslagning.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
