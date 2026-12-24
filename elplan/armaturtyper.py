"""Läser och kontrollerar armaturtyper.json, registret över armaturtyper (bredvid rumsregler.json).

  python armaturtyper.py                 kontrollerar registret (struktur, klasskoder, länkar, ljusfiler)
  python armaturtyper.py --luckor        listar typer med bara en tillverkare, utan länk eller utan ljusfil
  python armaturtyper.py --rum KOD       typer vars användningsområde har klasskoden (Göteborgs klasskod, t.ex. KORR)
  python armaturtyper.py --typ ID        en typ i sin helhet, utan kortens ordagranna fält
  python armaturtyper.py --lista         alla typer på en rad

Registret redigeras för hand, en typ i taget. 
Bilder kopieras inte; bara länk till tillverkarens sida lagras. Status per rad: se statusforklaring i filen."""
import json, os, sys

HIT = os.path.dirname(os.path.abspath(__file__))
FIL = os.path.join(HIT, "armaturtyper.json")
LJUSDATA = os.path.join(HIT, "ljusdata")
KRAV_FABRIKAT = ("tillverkare", "modell", "artikelnummer", "lank", "kalla", "status")
KRAV_TYP = ("id", "namn", "montage", "utseende", "passar", "fabrikat", "ljusfil")


def las():
    with open(FIL, encoding="utf-8") as f:
        return json.load(f)


def kontrollera(reg):
    fel = []
    koder = reg["klasskoder"]
    kallor = reg["kallor"]
    stat = reg["statusforklaring"]
    ider = set()
    for t in reg["typer"]:
        i = t.get("id", "?")
        for k in KRAV_TYP:
            if k not in t:
                fel.append(f"{i}: fältet {k} saknas")
        if i in ider:
            fel.append(f"{i}: id förekommer två gånger")
        ider.add(i)
        if len(t.get("utseende", "")) < 20:
            fel.append(f"{i}: utseende saknas eller är för kort")
        if t.get("utseende_lank") and not t["utseende_lank"].startswith("https://"):
            fel.append(f"{i}: utseende_lank måste börja med https://")
        for p in t.get("passar", []):
            for k in p.get("klasskoder", []):
                if k not in koder:
                    fel.append(f"{i}: klasskod {k} finns inte i Göteborgs lista")
            if not p.get("kalla"):
                fel.append(f"{i}: passar-rad '{p.get('text', '')[:30]}' saknar källa")
        for lj in t.get("ljusfil", []):
            if not os.path.isfile(os.path.join(LJUSDATA, lj)):
                fel.append(f"{i}: ljusfilen {lj} finns inte i ljusdata/")
        if not t.get("fabrikat"):
            fel.append(f"{i}: inga fabrikat")
        for f in t.get("fabrikat", []):
            namn = f"{i}/{f.get('modell') or f.get('tillverkare')}"
            for k in KRAV_FABRIKAT:
                if k not in f:
                    fel.append(f"{namn}: fältet {k} saknas")
            if f.get("kalla") not in kallor:
                fel.append(f"{namn}: källan {f.get('kalla')} finns inte under kallor")
            if f.get("status") not in stat:
                fel.append(f"{namn}: status {f.get('status')} finns inte i statusforklaring")
            if f.get("lank") and not f["lank"].startswith("https://"):
                fel.append(f"{namn}: länken måste börja med https://")
            for pr in f.get("projektrader", []):
                if pr.get("kalla") not in kallor:
                    fel.append(f"{namn}: projektradens källa {pr.get('kalla')} finns inte under kallor")
                if not pr.get("littera") or not isinstance(pr.get("falt"), dict) or not pr["falt"]:
                    fel.append(f"{namn}: projektrad utan littera eller fält")
            for ms in f.get("i_firma_mall", []):
                if ms.get("kalla") != "firma_mall" or not ms.get("littera"):
                    fel.append(f"{namn}: i_firma_mall-rad utan littera eller med fel källa")
            if f.get("status") == "projektforteckning" and not f.get("projektrader"):
                fel.append(f"{namn}: status projektforteckning men inga projektrader")
            if f.get("status") == "firma_mall" and not f.get("i_firma_mall") and not any(x.get("kalla") in ("firma_mall", "firma_ex_test") for x in f.get("projektrader", [])):
                fel.append(f"{namn}: status firma_mall men ingen mallrad")
            for nyckel in ("bild", "bildfil", "bild_base64", "png", "jpg"):
                if nyckel in f or nyckel in t:
                    fel.append(f"{namn}: bilder kopieras inte in i registret ({nyckel})")
    return fel


def luckor(reg):
    ut = []
    for t in reg["typer"]:
        tillv = sorted({f["tillverkare"] for f in t["fabrikat"]})
        sak = []
        if len(tillv) < 2:
            sak.append("bara " + tillv[0])
        saknar_lank = [f"{f['tillverkare']} {f['modell'] or '(modell saknas)'}" for f in t["fabrikat"] if not f["lank"]]
        if saknar_lank:
            sak.append(f"{len(saknar_lank)} rader utan länk")
        if not t["ljusfil"]:
            sak.append("ingen ljusfil")
        if not any(p["klasskoder"] for p in t["passar"]):
            sak.append("ingen klasskod")
        ut.append((t["id"], sak))
    return ut


def typer_for_klasskod(reg, kod):
    """Typerna vars användningsområde har klasskoden (Göteborgs klasskod, t.ex. KORR), för generatorns rapport. [{id, namn, montage,
    fabrikat (antal), status (de statusar fabrikatraderna har), rad (källans ord)}]. Tom lista när ingen typ har koden: då har
    registret inget förslag, och ingen typ gissas."""
    ut = []
    for t in reg["typer"]:
        rader = [p for p in t["passar"] if kod in p["klasskoder"]]
        if rader:
            ut.append({"id": t["id"], "namn": t["namn"], "montage": t["montage"], "fabrikat": len(t["fabrikat"]),
                       "status": sorted({f["status"] for f in t["fabrikat"]}), "rad": rader[0]["text"]})
    return ut


def visa_typ(t, kort=True):
    print(f"{t['id']}: {t['namn']} ({t['montage']})")
    print(f"  Utseende: {t['utseende']}")
    if t.get("utseende_lank"):
        print(f"  Länk: {t['utseende_lank']}")
    print("  Passar:")
    for p in t["passar"]:
        kod = ", ".join(p["klasskoder"]) or "-"
        print(f"    [{kod}] {p['text']}  ({p['kalla']})")
    print(f"  Skydd/IK: {t['ip_ik_krav'] or 'inget krav angivet per typ, se fabrikatens kort'}  Montagehöjd: {t['monteringshojd'] or 'ej angiven i källorna'}")
    print(f"  Ljusfil: {', '.join(t['ljusfil']) or 'ingen'}")
    print("  Fabrikat:")
    for f in t["fabrikat"]:
        print(f"    {f['tillverkare']} {f['modell'] or '(modell saknas i källan)'}  art.nr {f['artikelnummer'] or '-'}  {f['lank'] or 'ingen länk'}")
        if f.get("anm"):
            print(f"       Anm: {f['anm']}")
        for pr in f.get("projektrader", []):
            nyckel = ", ".join(f"{n}: {v}" for n, v in list(pr["falt"].items())[:6])
            print(f"       Projekt {pr['kalla']} {pr['littera']}: {nyckel}")
            if pr.get("anm"):
                print(f"          Anm: {pr['anm']}")
        for ms in f.get("i_firma_mall", []):
            print(f"       mall {ms['littera']}" + (f" ({ms['anm']})" if ms.get("anm") else ""))


def main(a):
    reg = las()
    if "--rum" in a:
        kod = a[a.index("--rum") + 1].upper()
        if kod not in reg["klasskoder"]:
            sys.exit(f"Klasskoden {kod} finns inte i Göteborgs lista (89 koder).")
        print(f"{kod} {reg['klasskoder'][kod]}")
        n = 0
        for t in reg["typer"]:
            rader = [p for p in t["passar"] if kod in p["klasskoder"]]
            if rader:
                n += 1
                print(f"  {t['id']}: {t['namn']}  — {rader[0]['text']}")
        if not n:
            print("  Ingen typ i registret har den klasskoden kopplad.")
    elif "--typ" in a:
        id_ = a[a.index("--typ") + 1]
        for t in reg["typer"]:
            if t["id"] == id_:
                visa_typ(t)
                return
        sys.exit(f"Typen {id_} finns inte. Kör --lista.")
    elif "--lista" in a:
        for t in reg["typer"]:
            print(f"{t['id']:34s} {len(t['fabrikat'])} fabrikat  {t['namn']}")
    elif "--luckor" in a:
        for i, sak in luckor(reg):
            if sak:
                print(f"{i:34s} {'; '.join(sak)}")
    else:
        fel = kontrollera(reg)
        n_fab = sum(len(t["fabrikat"]) for t in reg["typer"])
        if fel:
            print(f"{len(fel)} fel:")
            for f in fel:
                print("  -", f)
            sys.exit(1)
        print(f"OK: {len(reg['typer'])} typer, {n_fab} fabrikatrader, {len(reg['klasskoder'])} klasskoder, inga fel.")


if __name__ == "__main__":
    main(sys.argv[1:])
