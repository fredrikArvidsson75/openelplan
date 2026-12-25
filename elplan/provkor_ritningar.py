#!/usr/bin/env python3
"""Provkör DWG/DXF-läsaren på alla ritningar i en mapp och redovisar vad som händer med var och en.

    python provkor_ritningar.py <mapp> [--ut <mapp>]

Skriver resultat.csv och en förhandsbild per ritning i ut-mappen (standard: <mapp>/provkorning). Varje fil läses i
en egen process, så att en fil som hänger eller kraschar bara gäller den filen. Originalen ändras inte.
DWG kräver LibreDWG (se cad_import.py).
"""
import argparse
import csv
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import cad_import as cad
from elplan import _klipp_segment

KOLUMNER = ["fil", "status", "fel", "enhet", "bredd_m", "hojd_m", "linjer", "texter", "lager", "refererar",
            "overhoppat", "bild"]


def refererade(dxf):
    """Filer ritningen hänvisar till (xref): block med flagga 4."""
    ut = []
    for typ, par in cad._las_poster(dxf)[1]:
        d = cad._d(par)
        if typ == "BLOCK" and int(cad._f(d, 70)) & 4:
            ut.append(d.get(1) or d.get(2, ""))
    return ut


def en(fil, bild):
    """Läser en ritning. Returnerar en rad till tabellen; fel redovisas i raden."""
    fil = Path(fil)
    r = {"fil": fil.name, "status": "fel"}
    try:
        with tempfile.TemporaryDirectory() as t:
            typ = cad.filtyp(fil.read_bytes()[:600])
            if typ == "dwg":
                kopia, dxf = Path(t) / "in.dwg", Path(t) / "in.dxf"
                kopia.write_bytes(fil.read_bytes())
                cad.dwg_till_dxf(kopia, dxf)
            elif typ == "dxf":
                dxf = fil
            else:
                raise ValueError("Filen är varken DWG eller DXF")
            m = cad.tolka(dxf)
            r.update(linjer=len(m["pl"]), texter=len(m["tx"]), lager=len(m["lager"]),
                     refererar=", ".join(refererade(dxf)),
                     overhoppat=", ".join(f"{k} {v}" for k, v in sorted(m["hoppade"].items())))
            ej = {n for n, i in m["lager"].items() if i["av"]}
            faktor, r["enhet"] = cad.enhetsfaktor(m, "auto", ej)
            box = cad.fonster(m, ej, faktor)
            r["bredd_m"], r["hojd_m"] = round((box[2] - box[0]) / 1000, 1), round((box[3] - box[1]) / 1000, 1)
            Path(bild).write_bytes(cad.forhandsbild(m, ej, faktor, box, bredd_px=1200))
            r["bild"] = Path(bild).name
            cad.bygg_bakgrund(m, ej, faktor, box, 100.0, fil.name, r["enhet"], _klipp_segment)
            r["status"] = "ok"
    except Exception as e:                  # en trasig ritning får inte stoppa de andra
        r["fel"] = f"{type(e).__name__}: {e}"
    return r


def kor(mapp, ut, tidsgrans=240):
    mapp, ut = Path(mapp).resolve(), Path(ut).resolve()
    ut.mkdir(parents=True, exist_ok=True)
    filer = sorted(f for f in mapp.rglob("*") if f.suffix.lower() in (".dwg", ".dxf") and ut not in f.parents)
    rader = []
    for nr, f in enumerate(filer, 1):
        try:
            p = subprocess.run([sys.executable, "-X", "utf8", __file__, "--en", str(f), str(ut / f"{nr:04d}.png")],
                               capture_output=True, timeout=tidsgrans)
            r = json.loads(p.stdout.decode("utf-8").splitlines()[-1])
        except subprocess.TimeoutExpired:
            r = {"fil": f.name, "status": "hänger", "fel": f"över {tidsgrans} s"}
        except (IndexError, ValueError):
            r = {"fil": f.name, "status": "kraschar", "fel": p.stderr.decode("utf-8", "replace")[-200:]}
        r["fil"] = str(f.relative_to(mapp))
        rader.append(r)
        print(f"{nr}/{len(filer)} {r['status']:8} {r['fil']}", flush=True)
    with open(ut / "resultat.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, KOLUMNER, delimiter=";")
        w.writeheader()
        w.writerows(rader)
    return rader


def main():
    if sys.argv[1:2] == ["--en"]:
        print(json.dumps(en(sys.argv[2], sys.argv[3])))
        return
    ap = argparse.ArgumentParser(description="Provkör DWG/DXF-läsaren på en mapp med ritningar")
    ap.add_argument("mapp")
    ap.add_argument("--ut")
    a = ap.parse_args()
    rader = kor(a.mapp, a.ut or Path(a.mapp) / "provkorning")
    print(f"{sum(r['status'] == 'ok' for r in rader)} av {len(rader)} lästes. Titta på bilderna: "
          "«ok» betyder att inget fel uppstod, inte att planen syns.")


if __name__ == "__main__":
    main()
