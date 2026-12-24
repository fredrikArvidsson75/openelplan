# -*- coding: utf-8 -*-
"""Armaturlittera: en serie 1–N utan luckor över alla ritningar i ett uppdrag (ELPLAN_REGLER.md → Armaturlittera).

Numret skrivs inte in för hand.  Numret är postens plats bland de typer som har placerade objekt, så en typ som inte används tar
inget nummer och serien får inga luckor.  De räknas då som planens egen typ, får samma nummer, och
numret skrivs i bägge filerna; serien får ingen extra rad. Typen ska stå i planens `littera_ordning` som vanligt.

Projektfilernas `littera` ({typ: "L3"}) är det OpenElplan läser vid export (elplan.littera_for). Den här modulen räknar fram den och
kontrollerar att den stämmer; den ändrar inga handlingar. Montagebokstaven (S, T, V, M) räknas som förut av littera_for.

Körning:   python littera.py <uppdragsmapp>           kontrollerar; utgångskod 1 vid avvikelse, 2 när uppdraget saknar littera_ordning
           python littera.py <uppdragsmapp> --skriv   skriver de beräknade numren i projektfilerna och omnumrerar Bet-kolumnen i Armaturförteckningen
                                                      (raderna sorteras i nummerordning; stannar om förteckningen är öppen eller har gula markeringar)
           python littera.py <uppdragsmapp> --las     låser numren (littera_last)
Kontrollen går över: ordningslistan mot placerade typer, projektfilernas `littera` mot serien, dubbletter och luckor, och Bet-kolumnen i
Armaturförteckningens Word-fil mot serien (prefix och nummer; montagebokstaven jämförs inte)."""
import io
import json
import re
import sys
import zipfile
from pathlib import Path

import elplan as E

ARMATURTYPER = tuple(E.BELYSNING_NORMAL) + ("skylt", "nodbel", "nodbel_vagg")
INGEN_ORDNING = ("Projektfilen har ingen littera_ordning: numren i littera är inskrivna för hand och kontrolleras inte mot placeringen "
                 "(äldre uppdrag med egen numrering per prefix hör hit)")
BET_RE = re.compile(r"^([A-Z])(\d+)([A-Z]?)$")


def _post(s):
    """"""
    m = re.fullmatch(r"([A-Z]):(?:([a-z0-9_-]+)/)?([a-z0-9_]+(?:@[0-9]+)?)", str(s).strip())
    if not m:
        raise ValueError(f"littera_ordning: posten «{s}» ska se ut som L:armlin eller L:mark/armatur")
    return m.group(1), m.group(2) or "", m.group(3)


def _text(f):
    """Filens text med radbrytningarna orörda (read_text gör om CRLF till LF, och då skrivs hela filen om med fel radbrytning)."""
    with open(f, encoding="utf-8", newline="") as h:
        return h.read()


def _namn(ritning, typ):
    return f"{ritning}/{typ}" if ritning else typ


def projektfiler(mapp):
    """Uppdragsmappens projektfiler: planens egen först, sedan de andra ritningarna."""
    mapp = Path(mapp)
    return [mapp / E.CFG_NAMN] + sorted(mapp.glob(E.EXTRA_PROJEKTFIL))


def _las(mapp):
    """Läser uppdragets projektfiler och antalet placerade armaturer per typ i var och ens placeringsfil. En typ räknas som armatur om
    den är en belysningstyp i OpenElplan eller står i littera_ordning eller i någon fils littera."""
    filer = []
    for f in projektfiler(mapp):
        if not f.exists():
            continue
        ra = _text(f)
        raw = json.loads(ra)
        cfg = E.komplettera(E.las_projektfil(f))
        ritning = "" if f.name == E.CFG_NAMN else f.stem[len(Path(E.CFG_NAMN).stem) + 1:]
        filer.append({"fil": f, "text": ra, "raw": raw, "cfg": cfg, "ritning": ritning, "antal": {},
                      "delad": set(raw.get("littera_delad") or []) if ritning else set(),
                      "placering": Path(cfg["arbetsmapp"]) / cfg["placering_fil"]})
    kand = kandidater(filer)
    for f in filer:
        f["finns"] = f["placering"].exists()
        if f["finns"]:
            for o in (json.loads(f["placering"].read_text(encoding="utf-8")).get("objekt") or []):
                h = E._hojd_tal(o.get("h"))
                t = f'{o.get("typ")}@{h}' if h is not None and f'{o.get("typ")}@{h}' in kand else o.get("typ")      # egen höjd med eget littera
                if t in kand and not o.get("bef") and ("x" in o or o.get("pts")):      # en LED-list är en linje
                    f["antal"][t] = f["antal"].get(t, 0) + 1
    return filer


def kandidater(filer):
    """Typer som räknas som armaturer i uppdraget: Elplans belysningstyper plus allt som står i littera_ordning eller littera."""
    k = set(ARMATURTYPER)
    for f in filer:
        k |= set((f["raw"].get("littera") or {}))
        if f["ritning"] == "":
            k |= {t for _, _, t in (_post(s) for s in (f["raw"].get("littera_ordning") or []))}
    return k


def berakna(mapp):
    """(serie, problem, filer). serie = [{ritning, typ, prefix, nr, bas, antal}] i nummerordning; problem = text per avvikelse."""
    filer = _las(mapp)
    huvud = next((f for f in filer if f["ritning"] == ""), None)
    if huvud is None:
        return [], [f"{E.CFG_NAMN} saknas i {mapp}"], filer
    problem = []
    try:
        ordning = [_post(s) for s in (huvud["raw"].get("littera_ordning") or [])]
    except ValueError as e:
        return [], [str(e)], filer
    if not ordning:
        return [], [INGEN_ORDNING], filer
    last = bool(huvud["raw"].get("littera_last"))
    antal, lagrat, lagrat_delad = {}, {}, {}
    for f in filer:
        for t, n in f["antal"].items():
            k = ("", t) if t in f["delad"] else (f["ritning"], t)      # en delad typ räknas som planens egen
            antal[k] = antal.get(k, 0) + n
        for t, v in (f["raw"].get("littera") or {}).items():
            (lagrat_delad if t in f["delad"] else lagrat)[(f["ritning"], t)] = v
    for f in filer:
        if not f["finns"]:
            problem.append(f"Placeringsfilen för {f['ritning'] or 'planen'} saknas ({f['placering']}): inga armaturer räknas där")
    kanda = {(r, t) for _, r, t in ordning}
    if len(kanda) != len(ordning):
        problem.append("littera_ordning har samma typ två gånger")
    for (r, t), n in sorted(antal.items()):
        if (r, t) not in kanda:
            problem.append(f"{_namn(r, t)} har {n} placerade objekt men står inte i littera_ordning: lägg in typen på sin plats i serien")
    serie, n = [], 0
    if last:
        lagrade = {}
        for p, r, t in ordning:
            v = lagrat.get((r, t), "")
            m = BET_RE.match(v) if v else None
            if m:
                lagrade[(r, t)] = int(m.group(2))
        nasta = max(lagrade.values(), default=0)
        for p, r, t in ordning:
            if (r, t) in lagrade:
                nr = lagrade[(r, t)]
            elif antal.get((r, t), 0) > 0:
                nasta += 1
                nr = nasta
            else:
                continue
            serie.append({"ritning": r, "typ": t, "prefix": p, "nr": nr, "bas": f"{p}{nr}", "antal": antal.get((r, t), 0)})
        nrs = [s["nr"] for s in serie]
        for nr in sorted({x for x in nrs if nrs.count(x) > 1}):
            problem.append(f"Numret {nr} används av flera typer: " + ", ".join(_namn(s["ritning"], s["typ"]) for s in serie if s["nr"] == nr))
    else:
        for p, r, t in ordning:
            if antal.get((r, t), 0) > 0:
                n += 1
                serie.append({"ritning": r, "typ": t, "prefix": p, "nr": n, "bas": f"{p}{n}", "antal": antal[(r, t)]})
    forvantat = {(s["ritning"], s["typ"]): s["bas"] for s in serie}
    for (r, t), v in sorted(lagrat.items()):
        if (r, t) not in forvantat:
            problem.append(f"{_namn(r, t)} har littera {v} i projektfilen men inga placerade objekt: numret ska bort (kör --skriv)")
        elif forvantat[(r, t)] != v:
            problem.append(f"{_namn(r, t)} har littera {v} i projektfilen men serien ger {forvantat[(r, t)]} (kör --skriv)")
    for s in serie:
        if (s["ritning"], s["typ"]) not in lagrat:
            problem.append(f"{_namn(s['ritning'], s['typ'])} saknar littera i projektfilen, serien ger {s['bas']} (kör --skriv)")
    for f in filer:
        for t in sorted(f["delad"]):
            ska = forvantat.get(("", t))
            have = lagrat_delad.get((f["ritning"], t))
            if ska is None:
                problem.append(f"{_namn(f['ritning'], t)} är delad med planen men typen har inget nummer i planens serie: lägg in den i littera_ordning och placera den i planen")
            elif have != ska:
                problem.append(f"{_namn(f['ritning'], t)} är delad med planen och ska ha littera {ska}, projektfilen har {have or 'ingen'} (kör --skriv)")
    problem += _kontrollera_forteckning(huvud["cfg"], serie)
    return serie, problem, filer


def _bet_i_forteckning(f):
    """Bet-kolumnens värden (L1S, N6 …) i Word-filens tabell, i radordning."""
    x = zipfile.ZipFile(f).read("word/document.xml").decode("utf-8")
    ut = []
    for rad in re.findall(r"<w:tr[ >].*?</w:tr>", x, flags=re.S):
        celler = re.findall(r"<w:tc>.*?</w:tc>", rad, flags=re.S)
        if celler:
            t = re.sub(r"<[^>]+>", "", celler[0]).strip()
            if BET_RE.match(t):
                ut.append(t)
    return ut


def _kontrollera_forteckning(cfg, serie):
    p = str(cfg.get("armaturforteckning") or "").strip()
    if not p:
        return []
    f = Path(p)
    if not f.exists():
        return [f"Armaturförteckningens Word-fil saknas: {f}"]
    bet = _bet_i_forteckning(f)
    bas = [re.match(r"[A-Z]\d+", b).group(0) for b in bet]
    vantat = [s["bas"] for s in serie]
    if bas != vantat:
        return [f"Armaturförteckningen (Bet-kolumnen) har {', '.join(bet) or 'inga rader'} men serien ger {', '.join(vantat) or 'inga rader'}: skriv om förteckningen"]
    return []


def _ersatt_nyckel(text, nyckel, varde, fore=None):
    """Skriver nyckelns värde i projektfilens text utan att röra resten (indrag 1, radbrytning som filen har). Finns nyckeln inte
    läggs den före nyckeln `fore`, annars sist i objektet."""
    nl = "\r\n" if "\r\n" in text else "\n"
    block = json.dumps({nyckel: varde}, indent=1, ensure_ascii=False).split("\n")[1:-1]      # raderna mellan { och }
    ny = nl.join(block)
    m = re.search(r'^ "%s": (?:[\[{].*?^ [\]}]|[^\r\n]*?)(,?)(\r?)$' % re.escape(nyckel), text, flags=re.S | re.M)
    if m:
        return text[:m.start()] + ny.rstrip(",") + m.group(1) + m.group(2) + text[m.end():]
    if fore and re.search(r'^ "%s":' % re.escape(fore), text, flags=re.M):
        i = re.search(r'^ "%s":' % re.escape(fore), text, flags=re.M).start()
        return text[:i] + ny.rstrip(",") + "," + nl + text[i:]
    j = text.rstrip().rfind("}")
    return text[:j].rstrip() + "," + nl + ny.rstrip(",") + nl + text[j:]


def forteckning_ny(f, gammal, serie):
    """En rad hör till den typ vars gamla nummer den har; montagebokstaven på raden behålls
    (den sätter OpenElplan). Ger (bytes eller None när inget ändras, [meddelanden]). Skriver ingenting."""
    f = Path(f)
    if not f.exists():
        return None, [f"Armaturförteckningens Word-fil saknas: {f}"]
    if list(f.parent.glob("~$*")):
        return None, [f"Word-låsfil finns i {f.parent.name}: förteckningen är öppen och skrivs inte"]
    orig = f.read_bytes()
    zin = zipfile.ZipFile(io.BytesIO(orig))
    x = zin.read("word/document.xml").decode("utf-8")
    if "w:highlight" in x or 'w:fill="FFFF00"' in x:
        return None, ["Förteckningen har gula markeringar: numren skrivs inte över dem, rätta för hand"]
    rader = re.findall(r"<w:tr[ >].*?</w:tr>", x, flags=re.S)

    def bet(rad):
        c = re.findall(r"<w:tc>.*?</w:tc>", rad, flags=re.S)
        return re.sub(r"<[^>]+>", "", c[0]).strip() if c else ""
    data = [r for r in rader if BET_RE.match(bet(r))]
    if not data:
        return None, ["Förteckningen har inga rader med Bet-värde (L1T, N2 …)"]
    if "".join(data) not in x:
        return None, ["Förteckningens rader ligger inte sammanhängande: omnumreringen skrivs inte"]
    typ_av_gammal = {re.match(r"[A-Z]\d+", v).group(0): k for k, v in gammal.items()}
    ny_bas = {(s["ritning"], s["typ"]): s["bas"] for s in serie}
    meddelanden, nya = [], []
    for r in data:
        b = bet(r)
        m = BET_RE.match(b)
        k = typ_av_gammal.get(m.group(1) + m.group(2))
        if k is None:
            meddelanden.append(f"Raden {b} i förteckningen hör inte till någon typ i projektfilernas littera")
            continue
        if k not in ny_bas:
            meddelanden.append(f"Raden {b} ({_namn(*k)}) har inga placerade objekt men står i förteckningen: radera raden för hand")
            continue
        if r.count(f">{b}<") != 1:
            meddelanden.append(f"Raden {b}: Bet-cellen går inte att hitta entydigt")
            continue
        nya.append((int(ny_bas[k][1:]), r.replace(f">{b}<", f">{ny_bas[k]}{m.group(3)}<")))
    rader_med = {k for k in (typ_av_gammal.get(re.match(r"[A-Z]\d+", bet(r)).group(0)) for r in data)}
    for k, b in ny_bas.items():
        if k not in rader_med:
            meddelanden.append(f"Förteckningen saknar rad för {_namn(*k)} ({b}): lägg till raden för hand (fabrikat och produkt kan inte skrivas här)")
    if meddelanden:
        return None, meddelanden
    nya.sort(key=lambda t: t[0])
    fyll = [re.search(r'w:fill="([0-9A-F]{6})"', r) for r in data]
    randa = {m.group(1) for m in fyll if m}
    nyatext = [r for _, r in nya]
    if randa == {"F8F4EA", "FFFFFF"} and all(fyll):      # bara en redan randig (äldre) förteckning randas om; en vit förblir vit
        nyatext = [re.sub(r'w:fill="(?:F8F4EA|FFFFFF)"', f'w:fill="{"F8F4EA" if i % 2 == 0 else "FFFFFF"}"', r) for i, r in enumerate(nyatext)]
    x2 = x.replace("".join(data), "".join(nyatext))
    if x2 == x:
        return None, []
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zout:
        for zi in zin.infolist():
            d = zin.read(zi.filename)
            zout.writestr(zi, x2.encode("utf-8") if zi.filename == "word/document.xml" else d, compress_type=zi.compress_type)
    return buf.getvalue(), []


def skriv(mapp, forteckning=True):
    """Skriver beräknade nummer i projektfilernas littera och omnumrerar Armaturförteckningens Bet-kolumn efter dem (forteckning=False
    lämnar Word-filen). Typer som inte är i serien tas bort ur littera. Allt prövas innan något skrivs. Ger [filnamn] som ändrats."""
    serie, problem, filer = berakna(mapp)
    kand = kandidater(filer)
    if (not serie and problem) or any(not f["finns"] for f in filer):
        raise SystemExit("Kan inte numrera: " + "; ".join(problem or [f"placeringsfilen saknas: {f['placering']}" for f in filer if not f["finns"]]))
    huvud = next(f for f in filer if f["ritning"] == "")
    word = str(huvud["cfg"].get("armaturforteckning") or "").strip() if forteckning else ""
    ny_docx = None
    if word:
        # en delad typs nummer i den andra filen är en kopia av planens: bara planens räknas, annars tar kopian över nyckeln när förteckningens rader kopplas till typer
        gammal = {(f["ritning"], t): v for f in filer for t, v in (f["raw"].get("littera") or {}).items()
                  if t in kand and not (f["ritning"] and t in f["delad"])}
        ny_docx, med = forteckning_ny(word, gammal, serie)
        if med:
            raise SystemExit("Förteckningen går inte att omnumrera, ingenting skrevs:\n  " + "\n  ".join(med))
    ut = []
    for f in filer:
        gammal = dict(f["raw"].get("littera") or {})
        ny = {t: v for t, v in gammal.items() if t not in kand}      # annat än armaturer rörs inte
        for s in serie:
            if s["ritning"] == f["ritning"]:
                ny[s["typ"]] = s["bas"]
            elif s["ritning"] == "" and f["ritning"] and s["typ"] in f["delad"]:
                ny[s["typ"]] = s["bas"]                 # delad typ: samma nummer som planen
        ny = {t: ny[t] for t in sorted(ny, key=lambda t: _sortnyckel(t, serie, "" if t in f["delad"] else f["ritning"]))}
        if ny != gammal or list(ny) != list(gammal):
            text = _ersatt_nyckel(f["text"], "littera", ny, fore="montage")
            f["fil"].write_text(text, encoding="utf-8", newline="")
            ut.append(f["fil"].name)
    if ny_docx is not None:
        Path(word).write_bytes(ny_docx)
        ut.append(Path(word).name)
    return ut


def _sortnyckel(typ, serie, ritning):
    for i, s in enumerate(serie):
        if s["ritning"] == ritning and s["typ"] == typ:
            return (0, i)
    return (1, typ)


def las(mapp):
    f = Path(mapp) / E.CFG_NAMN
    text = _text(f)
    ny = _ersatt_nyckel(text, "littera_last", True, fore="littera")
    if ny != text:
        f.write_text(ny, encoding="utf-8", newline="")
    return ny != text


def main(argv):
    if not argv or argv[0].startswith("-"):
        raise SystemExit(__doc__)
    mapp = Path(argv[0])
    if "--las" in argv:
        print("Numren låsta" if las(mapp) else "Numren var redan låsta")
    if "--skriv" in argv:
        ut = skriv(mapp)
        print("Skrev littera i:", ", ".join(ut) if ut else "ingen fil behövde ändras")
    serie, problem, _ = berakna(mapp)
    for s in serie:
        print(f"  {s['bas']:<4} {_namn(s['ritning'], s['typ']):<24} {s['antal']} st")
    for p in problem:
        print("  AVVIKER:", p)
    print("Serien stämmer" if not problem else f"{len(problem)} avvikelse(r)")
    return 2 if problem == [INGEN_ORDNING] else (1 if problem else 0)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
