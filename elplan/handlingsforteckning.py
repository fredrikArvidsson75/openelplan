# -*- coding: utf-8 -*-
"""Modulen känner inte till OpenElplan (samma mönster som oversikt.py och enlinje.py): elplan.py bygger raderna ur handlingsregistret
och anropar skriv(). Tabellen har sex kolumner (Handlingsnr, Status, Benämning, Skala, Datum, Ändringsdatum) och är grupperad i
Beskrivning, Bilagor och Ritningar med en tomrad mellan grupperna (mallen: mallar/MALL_HANDLINGSFORTECKNING_El.md). Raderna
ärver utseendet från filens egna rader (rubrikrad, handlingsrad, tomrad), så filen ser likadan ut efter skrivningen. Modulen
bygger på en generell radlista och kan användas av andra projekt.

Skrivningen vägrar, utan att röra filen, i två fall: filen är öppen i Word, eller tabellen har en rad som radlistan inte
känner till (en handling som lagts in för hand i Word och som annars skulle försvinna)."""
import copy
import importlib.util
import os
from pathlib import Path

from lxml import etree

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
SEKTIONER = ("Beskrivning", "Bilagor", "Ritningar")      # ordningen i mallen
KOLUMNER = ("Handlingsnr", "Status", "Benämning", "Skala", "Datum", "Ändringsdatum")


class Vagrad(ValueError):
    """Skrivningen avbröts och filen är orörd. Texten säger varför och vad som kan göras."""


def _texter(rad):
    return [c.text.strip() for c in rad.cells]


def _slag(t):
    """'tom', 'sektion' (en av SEKTIONER ensam i benämningskolumnen) eller 'rad' för en tabellrad, utifrån cellernas text."""
    if not any(t):
        return "tom"
    if t[2] in SEKTIONER and not any(t[:2] + t[3:]):
        return "sektion"
    return "rad"


def _las(fil):
    """Word lägger en låsfil (~$...) bredvid en öppen fil och håller själv filen; båda kontrolleras."""
    for f in fil.parent.glob("~$*"):
        if f.name[2:] == fil.name[2:]:
            raise Vagrad(f"{fil.name} är öppen i Word. Stäng den och exportera igen.")
    try:
        with open(fil, "r+b"):
            pass
    except PermissionError:
        raise Vagrad(f"{fil.name} är öppen i Word. Stäng den och exportera igen.") from None


def _satt(tc, text):
    """Cellens text: första stycket behåller sin stil, övriga stycken och löpningar tas bort."""
    ps = tc.findall(W + "p")
    for extra in ps[1:]:
        tc.remove(extra)
    for ch in list(ps[0]):
        if ch.tag != W + "pPr":
            ps[0].remove(ch)
    if text:
        etree.SubElement(etree.SubElement(ps[0], W + "r"), W + "t").text = text


def _fyll(mall_tr, texter):
    tr = copy.deepcopy(mall_tr)
    for p in tr.iter(W + "p"):                    # Words styckeid får inte dubbleras mellan rader
        for a in [a for a in p.attrib if a.endswith("}paraId") or a.endswith("}textId")]:
            del p.attrib[a]
    for tc, text in zip(tr.findall(W + "tc"), texter):
        _satt(tc, text)
    return tr


def _stampla_datum(fil, datum):
    """"""
    kalla = Path(__file__).resolve().parent.parent / "stampla_huvud.py"
    if not (datum and kalla.exists()):
        return
    spec = importlib.util.spec_from_file_location("stampla_huvud", kalla)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.stampla(str(fil), {"datum": datum})


def skriv(fil, rader, kanda=(), datum=None):
    """Skriver rader i filens handlingstabell. rader: [{sektion, nr, namn, skala, status, datum}] i den ordning de ska stå inom
    sin sektion. kanda: alla nr och benämningar som radlistan känner till, även för handlingar som tagits bort eller inte
    skrivs just nu: en rad i filen med något av dem byts ut eller tas bort, en rad med något annat är handskriven och får inte
    försvinna (Vagrad). Ändringsdatum följer med från en befintlig rad med samma nr eller benämning. datum: sätts i sidhuvudet.
    Returnerar antalet handlingsrader som skrevs."""
    import docx
    fil = Path(fil)
    if not fil.exists():
        raise Vagrad(f"Handlingsförteckningen finns inte: {fil}")
    _las(fil)
    d = docx.Document(str(fil))
    t = next((t for t in d.tables if tuple(c.text.strip() for c in t.rows[0].cells) == KOLUMNER), None)
    if t is None:
        raise Vagrad(f"{fil.name} har ingen tabell med kolumnerna {', '.join(KOLUMNER)}.")
    gamla = [(_slag(tx), tx, r) for r in list(t.rows)[1:] for tx in [_texter(r)]]
    mall = {}
    for s, _, r in gamla:
        mall.setdefault(s, r._tr)
    if "rad" not in mall:
        raise Vagrad(f"Tabellen i {fil.name} har ingen handlingsrad att utgå från. Lägg en rad i filen i Word.")
    mall.setdefault("sektion", mall["rad"])
    mall.setdefault("tom", mall["rad"])
    mall = {k: copy.deepcopy(v) for k, v in mall.items()}
    kand = {str(v).strip().lower() for v in kanda if str(v).strip()}
    kand |= {str(r[k]).strip().lower() for r in rader for k in ("nr", "namn") if str(r.get(k, "")).strip()}
    okanda = [tx for s, tx, _ in gamla if s == "rad" and not ({tx[0].lower(), tx[2].lower()} - {""}) & kand]
    if okanda:
        lista = "; ".join(f"«{(tx[0] + ' ' + tx[2]).strip()}»" for tx in okanda)
        raise Vagrad(f"Handlingsförteckningen har rader som OpenElplan inte skapar och som skulle försvinna: {lista}. "
                     "Lägg dem som egna handlingar i Elplans panel Handlingar, eller ta bort dem i Word.")
    andring = {}
    for s, tx, _ in gamla:
        if s == "rad" and tx[5]:
            andring.setdefault(tx[0].lower() or tx[2].lower(), tx[5])
            andring.setdefault(tx[2].lower(), tx[5])
    ut = []
    for sek in SEKTIONER:
        rs = [r for r in rader if r["sektion"] == sek]
        if not rs:
            continue
        if ut:
            ut.append(_fyll(mall["tom"], [""] * 6))
        ut.append(_fyll(mall["sektion"], ["", "", sek, "", "", ""]))
        for r in rs:
            unik = sum(1 for x in rader if x["namn"].lower() == r["namn"].lower()) == 1
            ut.append(_fyll(mall["rad"], [r["nr"], r["status"], r["namn"], r["skala"], r["datum"],
                                          andring.get(r["nr"].lower()) or (andring.get(r["namn"].lower()) if unik else "") or ""]))
    for _, _, r in gamla:
        t._tbl.remove(r._tr)
    for tr in ut:
        t._tbl.append(tr)
    tmp = fil.with_name(fil.stem + ".skriver.tmp")
    try:
        d.save(str(tmp))
        os.replace(tmp, fil)
    except PermissionError:
        raise Vagrad(f"{fil.name} är öppen i Word. Stäng den och exportera igen.") from None
    finally:
        if tmp.exists():
            tmp.unlink()
    _stampla_datum(fil, datum)
    return len(rader)
