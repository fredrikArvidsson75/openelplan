#!/usr/bin/env python3
"""Ren modul, som egenkontroll.py: den importerar aldrig elplan och tar alla rötter som argument, så att den går att prova mot
tillfälliga mappar. OpenElplan lägger sedan projektfilen (elplan_projekt.json) i trädmappen.

 Ett nummer används av ett uppdrag och aldrig av två."""
import datetime
import os
import re
import shutil
import stat
import sys
from pathlib import Path

NR_MONSTER = re.compile(r"^\d{2}-\d{2}$")
OGILTIGA_I_MAPPNAMN = '<>:"/\\|?*'
MALL_ARMATURFORT = "Armaturförteckning.docx"
MALL_HANDLINGSFORT = "Handlingsförteckning El- Telesystem.docx"
DOKUMENT = Path("4 Genomförande") / "41 Dokument"
KORTNAMN_TECKEN = re.compile(r"[^0-9A-Za-zÅÄÖåäö_]")


def slug(namn):
    """Trädmappens namnsdel: gemener, å ä ö som a a o, allt annat som bindestreck."""
    s = namn.lower().replace("å", "a").replace("ä", "a").replace("ö", "o").replace("é", "e")
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def standard_kort(namn):
    """Kortnamn till filnamnen (Armaturfört_El_<kort>.docx): namnet före första komma eller parentes, utan mellanrum."""
    forst = re.split(r"[,(]| - ", namn)[0].strip()
    return KORTNAMN_TECKEN.sub("", forst)


def standard_nycklar(kort):
    """"""
    return {
        "armaturforteckning": f"4 Genomförande/41 Dokument/Armaturfört_El_{kort}.docx",
        "handlingsforteckning": f"4 Genomförande/41 Dokument/Handlingsfört_El_{kort}.docx",
        "egenkontroll_pdf": f"2 Kvalitet och miljö/23 Egenkontroll/Egenkontroll_El_{kort}.pdf",
    }


def ta_bort(mapp):
    """Tar bort en mapp med innehåll, även när mappar är skrivskyddade (mallens mappar bär Windows skrivskyddsattribut)."""
    def las_upp(funk, sokvag, *_):
        try:
            os.chmod(sokvag, stat.S_IWRITE)
            funk(sokvag)
        except OSError:
            pass
    shutil.rmtree(mapp, **({"onexc": las_upp} if sys.version_info >= (3, 12) else {"onerror": las_upp}))


def _skrivbara(mapp):
    """copytree tar med mallens skrivskyddsattribut på mapparna. Ett nytt uppdrags mappar ska vara vanliga mappar."""
    for p in [Path(mapp), *Path(mapp).rglob("*")]:
        if p.is_dir():
            os.chmod(p, stat.S_IWRITE | stat.S_IREAD)


def _nummer_i(mapp, tecken):
    """Uppdragsnummer (ÅÅ-NN) för mapparna direkt under mapp vars namn börjar med det följt av tecken."""
    ut = {}
    if Path(mapp).exists():
        for p in Path(mapp).iterdir():
            m = re.match(r"^(\d{2}-\d{2})" + re.escape(tecken), p.name)
            if m and p.is_dir():
                ut[m.group(1)] = p.name
    return ut


def upptagna_nummer(od_projekt, trad_projekt):
    """Båda räknas: ett nummer kan finnas i bara den ena."""
    ut = _nummer_i(trad_projekt, "-")
    ut.update({k: v for k, v in _nummer_i(od_projekt, " ").items() if k not in ut})
    return ut


def nasta_nummer(od_projekt, trad_projekt, ar=None):
    """Nästa lediga nummer i år, t.ex. 26-12 när 26-11 är högsta."""
    ar = ar if ar is not None else datetime.date.today().year % 100
    nu = [int(n[3:]) for n in upptagna_nummer(od_projekt, trad_projekt) if n.startswith(f"{ar:02d}-")]
    return f"{ar:02d}-{(max(nu) + 1) if nu else 1:02d}"


def okopplade_uppdrag(od_projekt, trad_projekt, projektfil="elplan_projekt.json"):
    """"""
    tr = _nummer_i(trad_projekt, "-")
    od = _nummer_i(od_projekt, " ")
    ut = []
    for nr in sorted(set(tr) & set(od)):
        if not (Path(trad_projekt) / tr[nr] / projektfil).exists():
            ut.append({"id": tr[nr], "nr": nr, "namn": od[nr][len(nr) + 1:], "datamapp": od[nr]})
    return ut


def kontrollera_kort(kort):
    if kort and KORTNAMN_TECKEN.search(kort):
        raise ValueError("Kortnamnet får bara innehålla bokstäver, siffror och understreck")


def _kontrollera(nr, namn, kort, od_projekt, trad_projekt):
    if not NR_MONSTER.match(nr or ""):
        raise ValueError("Uppdragsnumret ska se ut som 26-12 (två siffror, bindestreck, två siffror)")
    if not (namn or "").strip():
        raise ValueError("Ange ett uppdragsnamn")
    if any(c in namn for c in OGILTIGA_I_MAPPNAMN):
        raise ValueError(f"Namnet får inte innehålla något av tecknen {OGILTIGA_I_MAPPNAMN} (det blir ett mappnamn)")
    if not slug(namn):
        raise ValueError("Namnet måste innehålla minst en bokstav eller siffra")
    kontrollera_kort(kort)
    upptaget = upptagna_nummer(od_projekt, trad_projekt).get(nr)
    if upptaget:
        raise ValueError(f"Nummer {nr} används redan av '{upptaget}'. Nästa lediga är {nasta_nummer(od_projekt, trad_projekt, int(nr[:2]))}")


def _fyll_platshallare(text, nr, namn, kund, datum, fil):
    ut = (text.replace("[PROJEKTNUMMER]", nr).replace("[PROJEKTNAMN]", namn).replace("[KUND]", kund or "?")
          .replace("[nr] [namn]", f"{nr} {namn}").replace("[nr]-[namn]", f"{nr}-{slug(namn)}")
          .replace("[YY-NN-namn]", f"{nr}-{slug(namn)}"))
    if fil == "LOGG.md":      # bara första händelsen får datum; ÅÅÅÅ-MM-DD i andra filer är mallar för kommande poster
        ut = ut.replace("**ÅÅÅÅ-MM-DD**", f"**{datum}**", 1)
    return ut


def skapa_uppdrag(nr, namn, kund, kort, *, od_projekt, trad_projekt, mall_trad, mall_od, datum=None):
    """Skriver aldrig över något: finns numret eller mapparna redan stoppas det innan
    någonting skapats, och går något fel under kopieringen tas bara det som skapades i det här anropet bort.
    Returnerar {tradmapp, odmapp, odnamn, kort}."""
    nr, namn, kund = (nr or "").strip(), (namn or "").strip(), (kund or "").strip()
    kort = (kort or "").strip() or standard_kort(namn)
    _kontrollera(nr, namn, kort, od_projekt, trad_projekt)
    if not Path(mall_trad).is_dir():
        raise ValueError(f"Projektmallen finns inte: {mall_trad}")
    if not Path(mall_od).is_dir():
        raise ValueError(f"Mall uppdragsmapp finns inte: {mall_od}")
    datum = datum or datetime.date.today().isoformat()
    tradmapp = Path(trad_projekt) / f"{nr}-{slug(namn)}"
    odnamn = f"{nr} {namn}"
    odmapp = Path(od_projekt) / odnamn
    if tradmapp.exists() or odmapp.exists():
        raise ValueError(f"Mappen finns redan: {tradmapp if tradmapp.exists() else odmapp}")
    skapade = []
    try:
        tradmapp.mkdir(parents=True)
        skapade.append(tradmapp)
        for f in sorted(Path(mall_trad).glob("*.md")):
            text = f.read_bytes().decode("utf-8")      # mallarna är LF; byte för byte så att inget radslut ändras
            (tradmapp / f.name).write_bytes(_fyll_platshallare(text, nr, namn, kund, datum, f.name).encode("utf-8"))
        odmapp.mkdir(parents=True)
        skapade.append(odmapp)
        shutil.copytree(mall_od, odmapp, dirs_exist_ok=True, ignore=shutil.ignore_patterns("desktop.ini"))
        _skrivbara(odmapp)
        dok = odmapp / DOKUMENT
        for gammal, ny in ((MALL_ARMATURFORT, f"Armaturfört_El_{kort}.docx"), (MALL_HANDLINGSFORT, f"Handlingsfört_El_{kort}.docx")):
            if (dok / gammal).exists():
                (dok / gammal).rename(dok / ny)
    except BaseException:
        for m in skapade:      # bara det som skapades här
            ta_bort(m)
        raise
    return {"tradmapp": tradmapp, "odmapp": odmapp, "odnamn": odnamn, "kort": kort}
