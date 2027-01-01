# -*- coding: utf-8 -*-
"""
exportera_serie.py - skriver ritningarna och bilagorna som OpenElplan själv bygger, en PDF per handling med namn enligt handlingsregistret.

Varför ett skript: Elplans exportknapp (/api/export) skriver de hela bladen, men inte delarna (delplaner) och inte förklaringsritningen
för delarna, och den skriver till projektets arbetsmapp. Skriptet går på handlingsregistret (`handlingsregister`), så det som står i
handlingsförteckningen är det som skrivs: hela blad, delar (en fil per del, delens eget nummer i plot-stämpeln), förklaringsritningen,
enlinjeschema och kabellista. Handlingar som inte byggs av OpenElplan hoppas över med en rad (Word-filer, huvudledningsschemat, ritningar
i ett annat projekt). Ur den sparade placeringen. Samma vakt som de andra vägarna ut (utlamning.py): skrivs serien i uppdragets mapp
stannar den på ett bytt namn, binder kabelnumren och bokför i namnfacit. Utanför mappen är den en provexport, som inget sparar och bara
säger vad namnkontrollen hittar. Flaggor: --godkann-namn, --trots-littera, och --utlamning när filerna ska vidare in i uppdragets mapp (granskning.py intern --byt).

    python -X utf8 mallar/elplan/exportera_serie.py <elplan_projekt.json> <utmapp> [--delar] [--bara id,id]

--delar: bara delarna och förklaringsritningen (de hela bladen hoppas över).  Med `samlad_pdf` i delplaner blir delarna en PDF per blad (en sida per del).  --bara: bara de registerrader som anges (id: kraft, kraft_del2 ...).
"""
import copy
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import elplan as E  # noqa: E402


def _delar_i_filer(pl, bak, blad, rader_blad, ut):
    """Skriver bladets delar med exportera_delplaner till en PDF och delar den i en fil per del. Returnerar [filer]."""
    import pymupdf as fitz
    cfg = E.delplaner_cfg()
    i_lev = [d for d, _ in E.delplaner_i_leverans(pl, bak, blad)]        # delarna som skrivs, i ordning: en sida var
    namn_nr = {x["nr"]: x["leveransnamn"] + ".pdf" for x in rader_blad}
    tmp = ut / f"_{blad}_delar.pdf"
    if cfg.get("samlad_pdf"):
        import re
        forsta = sorted(rader_blad, key=lambda x: x["nr"])[0]["leveransnamn"]
        samlad = (re.sub(r"del \d+$", f"del 1-{len(rader_blad)}", forsta) if re.search(r"del \d+$", forsta) else f"{forsta}, del 1-{len(rader_blad)}") + ".pdf"
        E.exportera_delplaner(pl, bak, tmp, blad=blad, filnamn=lambda nr: samlad)
        mal = ut / samlad
        mal.unlink(missing_ok=True)
        tmp.rename(mal)
        return [mal]
    E.exportera_delplaner(pl, bak, tmp, blad=blad, filnamn=lambda nr: namn_nr.get(nr, nr + ".pdf"))
    src = fitz.open(str(tmp))
    if len(src) != len(i_lev):
        raise ValueError(f"{blad}: {len(src)} sidor men {len(i_lev)} delar i leveransen")
    filer = []
    for sida, d in zip(range(len(src)), i_lev):
        rad = next(x for x in rader_blad if x["id"] == f"{blad}_del{d['i']}")
        ny = fitz.open()
        ny.insert_pdf(src, from_page=sida, to_page=sida)
        f = ut / (rad["leveransnamn"] + ".pdf")
        ny.save(str(f))
        filer.append(f)
    src.close()
    tmp.unlink()
    return filer


def main(argv):
    with E.berakningsminne():      # kabellistan och bollarna räknas en gång per innehåll i hela körningen, inte en gång per handling
        return _main(argv)


def _main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    proj, ut = argv[0], Path(argv[1])
    bara_delar = "--delar" in argv
    bara = set(argv[argv.index("--bara") + 1].split(",")) if "--bara" in argv else None
    E.oppna_projekt(proj, spara_senaste=False)
    import namnkontroll
    import utlamning
    forberedd = None
    if "--utlamning" in argv or utlamning.skarp_mapp(E, ut):
        with E.skrivlas():
            pl = E.las_placering()
            fore = copy.deepcopy(pl)
            try:
                forberedd = utlamning.hinder(E, pl, "--godkann-namn" in argv, "--trots-littera" in argv)
            except ValueError as e:
                print(e)
                return 1
            if pl != fore:
                E.spara_placering(pl)
    else:
        pl = E.las_placering()
        print("Provexport utanför uppdragets mapp, inget bokförs. " + namnkontroll.rapport(E, pl))
        E.las_kabelnumren(pl)
    ut.mkdir(parents=True, exist_ok=True)
    bak = E.las_bakgrund()
    reg = E.handlingsregister(pl)
    print("stämpeldatum:", (pl.get("meta") or {}).get("stampeldatum"), flush=True)
    t0 = time.time()
    delblad_klara = set()
    for x in reg:
        if not x["med"]:
            print("hoppar (ingår inte):", x["id"], "-", x.get("anm", ""))
            continue
        id_ = x["id"]
        if bara is not None and id_ not in bara:
            continue
        mal = ut / (x["leveransnamn"] + ".pdf")
        if x["sektion"] == "Ritningar" and id_ in E.BLAD:
            if bara_delar and bara is None:
                continue
            E.exportera_pdf(pl, bak, mal=mal, blad=id_)
            print("ok", mal.name, round(time.time() - t0), "s", flush=True)
        elif "_del" in id_ and id_.split("_del")[0] in E.BLAD:
            blad = id_.split("_del")[0]
            if blad in delblad_klara:
                continue
            delblad_klara.add(blad)
            rader = [r for r in reg if r["id"].startswith(blad + "_del") and r["med"]]
            for f in _delar_i_filer(pl, bak, blad, rader, ut):
                print("ok", f.name, round(time.time() - t0), "s", flush=True)
        elif id_ == E.FORKLARINGAR:
            import pymupdf as fitz
            fore = E.CFG.get("forklaringar", "")
            E.CFG["forklaringar"] = "separat"
            try:
                papper = E.delplaner_cfg()["papper"] if E.delplaner_cfg() else None
                doc = fitz.open()
                try:
                    E._rita_forklaringar(doc, pl, (papper, *E.PAPPER[papper]), mal.name) if papper else E._rita_forklaringar(doc, pl, E.papper_for(pl, bak)[:3], mal.name)
                except ValueError as e:
                    print("förklaringarna ryms inte på", papper, "-", e, "- skriver på projektets papper")
                    doc = fitz.open()
                    E._rita_forklaringar(doc, pl, E.papper_for(pl, bak)[:3], mal.name)
                doc.save(str(mal))
            finally:
                E.CFG["forklaringar"] = fore
            print("ok", mal.name, round(time.time() - t0), "s", flush=True)
        elif id_ == "enlinje" and not bara_delar:
            E.exportera_enlinje_pdf(pl, mal=mal)
            print("ok", mal.name, flush=True)
        elif id_ == "kabellista" and not bara_delar:
            E.exportera_kabellista_pdf(pl, mal=mal)
            print("ok", mal.name, flush=True)
        elif not bara_delar:
            print("hoppar (byggs inte av OpenElplan):", id_, x["leveransnamn"])
    if forberedd:
        namnkontroll.bokfor(E, forberedd, "serie")
        print(forberedd["rad"])
    print("klart", round(time.time() - t0), "s")
    import foljder
    if d := foljder.vid_export(E.CFG.get("_fil"), vanta=True):
        print(foljder.utskrift(d), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
