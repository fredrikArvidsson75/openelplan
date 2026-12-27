#!/usr/bin/env python3
"""Inget värde bor här: höjderna räknas
med samma funktion som ritningen använder (elplan.hojd_med_kalla, på ett tänkt objekt i rummet), kraven läses ur
checklistorna och måtten ur regler.py."""

# Det här styr också ritningen men ligger i programkoden och visas inte i vyn.
TACKS_INTE = ["Gruppindelning och säkringar", "Kabelval och kabelvägar", "Märkning och namnruta", "Hur ett förslag väljer vägg och ordning"]
MATTNAMN = {"avstand.oppning": "Från karmöppning", "avstand.ytterhorn": "Från ytterhörn", "avstand.innerhorn": "Från innerhörn",
            "avstand.uttag_innerhorn": "Uttag från innerhörn", "larm.lampa_over_dorr": "Larmlampa över dörr"}


def _punkt_i(E, pl, rum):
    """En punkt som ligger i just det rummet (en mindre rektangel inuti kan ta mitten)."""
    x0, y0, x1, y1 = rum["kontur"]
    for fx in (.5, .15, .85, .35, .65):
        for fy in (.5, .15, .85, .35, .65):
            x, y = x0 + (x1 - x0) * fx, y0 + (y1 - y0) * fy
            if E.rum_post(pl, x, y) is rum:
                return x, y
    return (x0 + x1) / 2, (y0 + y1) / 2


def _kalla_hojd(E, pl, rum, kalla):
    """(källtext, nivå, [värden som regeln går före]) för en källsträng från hojd_med_kalla."""
    import regler
    if not kalla.startswith("regel "):
        return kalla, "", []
    i = kalla[6:].split(" (")[0]
    post = regler.poster(pl.get("meta"), rum).get(i)
    if post:
        meta = pl.get("meta") or {}
        alla = regler._grund() + list(meta.get("regler") or []) + list(rum.get("regler") or [])
        fore = []
        for p in alla:
            if p.get("id") == i and isinstance(p.get("varde"), (int, float)) and p["varde"] != post["varde"]:
                fore.append(f"{p['varde']:g} mm ({p.get('niva') or 'projekt'})")
        return post.get("kalla") or "ingen källa angiven", post.get("niva") or "", fore
    punkt = E.regler_punkter().get(i) or {}
    return " ".join(x for x in (punkt.get("kalla"), punkt.get("text")) if x) or i, punkt.get("status") or "", []


def _punkter(E, typer):
    """Checklistpunkterna för rumstyperna: grundreglerna, rumstypens och de grupper som gäller alla rum."""
    import egna_regler
    cl = egna_regler.checklistor()
    alla = cl.get("alla_rum") or {}
    block = [("Alla rum", alla.get("punkter") or [], False)]
    for namn, b in (cl.get("rumstyper") or {}).items():
        if namn in typer or b.get("galler_alla_rum"):
            block.append((b.get("namn") or namn, b.get("punkter") or [], namn in typer))
    return block


def _klasskoder(typer):
    """Klasskoderna för rumstyperna, när rummet inte har någon egen (typen kom ur namnet)."""
    import egna_regler
    t = egna_regler.checklistor().get("rumstyper") or {}
    return [k for namn in sorted(typer) for k in (t.get(namn) or {}).get("klasskod") or []]


def _regelbok():
    import json
    from pathlib import Path
    try:
        d = json.loads((Path(__file__).resolve().parent / "rumsregler.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}, {}
    return {r["id"]: r for r in d.get("regler") or []}, d.get("rumstyper") or {}


# Val som programmet gör när det själv placerar ut i en bostad (bostad.ANTAGANDEN): (nyckel, rumstyper; tomt = alla bostadsrum)
VAL = (("bankhojd", ("KOK",), "Bänkuttag"), ("bankarmatur", ("KOK",), "Bänkarmatur"), ("spis", ("KOK",), "Spisens anslutning"),
       ("fonsterhojd", (), "Uttag vid fönster"), ("fonsterlampa_hojd", (), "Lamputtag över fönster"), ("sangavstand", ("BOSTADSRUM",), ""),
       ("datauttag", ("BOSTADSRUM",), ""), ("dataavstand", ("BOSTADSRUM",), ""), ("fonsterbrytare", (), ""), ("radmatt", (), ""),
       ("delad_grupp", (), ""), ("grupper", (), ""), ("lampplats", (), ""), ("central", ("ENTRE",), ""))
HOJDVAL = {"bankhojd", "bankarmatur", "spis", "fonsterhojd", "fonsterlampa_hojd"}
BOSTADSTYPER = {"BOSTADSRUM", "KOK", "BAD", "ENTRE"}


def _programval(typer):
    """Valen för rummet, bara i ett bostadsrum: [{id, namn, hojd_mm, text}]. Frågan i slutet av texten tas bort."""
    if not typer & BOSTADSTYPER:
        return []
    try:
        from bostad import ANTAGANDEN
    except ImportError:
        return []
    ut = []
    for nyckel, rum, namn in VAL:
        if nyckel not in ANTAGANDEN or (rum and not typer & set(rum)):
            continue
        varde, text = ANTAGANDEN[nyckel]
        satser = [s for s in text.split(". ") if not s.rstrip().endswith("?")]
        ut.append({"id": nyckel, "namn": namn, "hojd_mm": varde if nyckel in HOJDVAL else None,
                   "text": (". ".join(satser).rstrip(".") + ".") if satser else text})
    return ut


def vy(E, pl):
    """{rum: [...], matt: [...], regelverk, hojdregler, tacks_inte} för placeringen pl."""
    import forslag_el
    import regler
    import rumskrav
    meta = pl.get("meta") or {}
    symboler = [s for s in E.symboler() if s.get("ifc") != ""]
    avslag = E.krav_per_regel()
    rr, rr_typer = _regelbok()

    def punktrad(p, v, block):
        i = p.get("ur_regel")
        if i:
            p = {**rr.get(i, {}), **p}
        antal, fel = forslag_el.rakna_antal(p.get("antal"), v)
        a = p.get("antal") or {}
        if antal is not None:
            antaltext = f"{'minst ' if a.get('minst') else ''}{antal:g} {a.get('enhet') or 'st'}"
        else:
            antaltext = fel or a.get("text") or ""
        krav = avslag.get(p.get("id")) or avslag.get(i) or {}
        return {"id": p.get("id") or i, "block": block, "text": p.get("text") or "", "antal": antaltext, "kalla": p.get("kalla") or "",
                "status": p.get("status") or "", "hantering": p.get("hantering") or "", "hojd_mm": p.get("hojd_mm"),
                "avslagen": krav.get("avslagen") or "", "kundkrav": [f"{k['kalla']}: {k['citat']}" for k in krav.get("krav") or []]}

    rummen = []
    for rum in meta.get("rum") or []:
        if len(rum.get("kontur") or []) != 4:
            continue
        x, y = _punkt_i(E, pl, rum)
        typer = E.rum_typer(rum)
        hojder = {}
        for s in symboler:
            h, kalla = E.hojd_med_kalla(pl, {"typ": s["id"], "x": x, "y": y})
            if h is None or kalla == "takhöjd i rummet":
                continue
            post = hojder.setdefault((h, kalla), {"h": h, "namn": [], "typer": []})
            post["namn"].append(s.get("namn") or s["id"])
            post["typer"].append(s["id"])
        ut_h = []
        for (h, kalla), post in sorted(hojder.items(), key=lambda t: -t[0][0]):
            text, niva, fore = _kalla_hojd(E, pl, rum, kalla)
            if kalla == "standard":
                text, niva = "projektets standardhöjd för symbolen", "projekt"
            ut_h.append({**post, "kalla": text, "niva": niva, "gar_fore": fore})
        yta, omkrets = rumskrav.yta_och_omkrets([rumskrav._rekt(rum)])
        v = {"vagglangd_m": omkrets, "yta_m2": yta, **(rum.get("indata") or {})}
        krav = [{**punktrad(p, v, block), "egen_typ": egen} for block, punkter, egen in _punkter(E, typer) for p in punkter]
        namn = str(rum.get("namn") or "")
        if str(rum.get("klasskod") or "") in rumskrav.UTAN_UTTAGSKRAV_KODER or rumskrav.UTAN_UTTAGSKRAV_NAMN.search(namn):
            for q in krav:
                if q["id"] == "ALLA-UTT-1":
                    q["antal"] = "gäller inte här"
        egen = rr_typer.get(str(rum.get("klasskod") or "")) or next((rr_typer[k] for k in _klasskoder(typer) if k in rr_typer), {})
        finns = {q["id"] for q in krav} | {p.get("ur_regel") for _, punkter, _e in _punkter(E, typer) for p in punkter}
        for nyckel, lista in egen.items():
            for post in lista if isinstance(lista, list) else []:
                if isinstance(post, dict):                       # textkrav med egen källa
                    krav.append(punktrad({**post, "id": nyckel}, v, "Lokalens regler"))
                elif post in rr and post not in finns:           # hänvisning till en regel i rumsregler.json
                    finns.add(post)
                    krav.append(punktrad({"ur_regel": post}, v, "Lokalens regler"))
        rummen.append({"namn": rum.get("namn") or "(utan namn)", "kontur": rum["kontur"], "typer": sorted(typer),
                       "klasskod": rum.get("klasskod") or "", "yta_m2": round(yta, 1), "vagglangd_m": round(omkrets, 1),
                       "takhojd": rum.get("takhojd") or (E.CFG.get("arbetsmodell") or {}).get("takhojd") or regler.matt(meta).get("antagande.takhojd"),
                       "takhojd_antagen": not (rum.get("takhojd") or (E.CFG.get("arbetsmodell") or {}).get("takhojd")),
                       "hojder": ut_h, "krav": krav, "val": _programval(typer)})
    matt = [{"id": i, "namn": MATTNAMN.get(i, i), "mm": p["varde"], "niva": p.get("niva") or "", "kalla": p.get("kalla") or ""}
            for i, p in regler.poster(meta).items() if p.get("vad") == "matt" and not i.startswith("antagande.")]
    return {"rum": rummen, "matt": matt, "regelverk": bool(meta.get("regelverk")), "hojdregler": bool(meta.get("hojdregler")),
            "tacks_inte": TACKS_INTE}
