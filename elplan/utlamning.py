# -*- coding: utf-8 -*-
"""IFC-arbetsmodellen\n(/api/ifc_export) och normcentralens blad går inte genom den. Bara två saker stoppar:
ett utlämnat namn som bytt betydelse, och armaturlittera som inte stämmer. Allt annat är besked.

    python -X utf8 utlamning.py <elplan_projekt.json> [--allt]      lägesrapporten; skriver ingenting"""
import argparse
import collections
import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import namnkontroll  # noqa: E402

VISA = 12


def hinder(E, pl, godkann_namn=False, trots_littera=False):
    """Stoppar (ValueError) eller lämnar namnkontrollens underlag, som den anropande bokför när handlingarna finns."""
    lv = [] if trots_littera else E.littera_varningar()
    if lv:
        raise ValueError("Numreringen av armaturerna stämmer inte:\n" + "\n".join(lv)
                         + "\nRätta med: python littera.py <uppdragsmapp> --skriv")
    return namnkontroll.forbered(E, pl, godkann_namn)


def skarp_mapp(E, ut):
    """Skrivs filerna in i uppdragets mapp kan de lämnas ut; allt utanför är en provexport."""
    import projektmapp
    try:
        return Path(ut).resolve().is_relative_to(projektmapp._rot(E).resolve())
    except ValueError:
        return True


def _del(rubrik, rader, allt):
    if not rader:
        return []
    visa = rader if allt else rader[:VISA]
    mer = [f"  … och {len(rader) - len(visa)} till (--allt)"] if len(rader) > len(visa) else []
    return ["", f"{rubrik} ({len(rader)})"] + [f"  {r}" for r in visa] + mer


def _prova(namn, f, okant):
    """"""
    try:
        return f()
    except Exception as e:      # noqa: BLE001
        okant.append(f"{namn} gick inte att köra: {type(e).__name__}: {e}")
        return []


def rapport(E, pl, allt=False):
    okant = []
    facit = namnkontroll.las_facit(E)
    prov = copy.deepcopy(pl)
    E.las_kabelnumren(prov)
    stopp, besked = namnkontroll.jamfor(facit, namnkontroll.namnen(E, prov), namnkontroll.syskonhistorik(E))
    stopp = namnkontroll.tidigare_utskick(E, facit) + stopp + E.littera_varningar()

    if not facit["utlamningar"]:
        okant.append("Namn och kablar: ingenting är utlämnat enligt facit, så det finns inget att jämföra med.")
    else:
        utan = {k for u in facit["utlamningar"] for k, v in u["kablar"].items() if "kabel" not in v}
        utan -= {k for u in facit["utlamningar"] for k, v in u["kablar"].items() if "kabel" in v}
        if utan:
            okant.append(f"Säkring och kabeltyp för {len(utan)} kablar: facit har bara namn och ändar för dem.")
    okant.append("Kabellängder jämförs inte mot det utlämnade.")
    okant.append("Filer som ändrats för hand (Word, PDF) eller ligger kvar sedan en äldre export jämförs inte med ritningen.")

    lost = _prova("Lösa trådar", lambda: E.losa_trad(pl), okant)
    antal = collections.Counter(f["kategori"] for f in lost)
    varn = _prova("Varningarna", lambda: E.okanda_typer(pl) + E.varningar(pl), okant)

    def material():
        import materialregister
        r = materialregister.kontroll(E, pl)
        return [f"fel: {x}" for x in r["fel"]] + [f"lucka: {x}" for x in r["luckor"]]

    def underlag():
        r = E.underlag_andring()
        if r is None:
            okant.append("Underlaget: inget sparat läge att jämföra med (--underlag-spara).")
            return []
        import underlagsbevakning
        return ["Arkitektens underlag har ändrats sedan läget sparades (--underlag)."] if underlagsbevakning.andrat(r[0]) else []

    def foljd():
        import foljder
        fil = E.CFG.get("_fil")
        d = foljder.status(Path(fil).parent) if fil else {"status": "ej_kord"}
        if d["status"] in ("ej_kord", "pagar", "misslyckades"):
            okant.append(foljder.utskrift(d))
            return []
        okant.append(foljder.EJ_KORT)
        return foljder.utskrift(d).split("\n")

    nytt_underlag = _prova("Underlaget", underlag, okant)
    foljdrader = _prova("Följdkedjan", foljd, okant)
    materialrader = _prova("Materialkontrollen", material, okant)

    def antag():      # sist: den öppnar uppdragets alla projektfiler
        import antaganden
        fil = E.CFG.get("_fil")
        if not fil:
            return []
        return [f"{r[0]}: {r[1]} ({r[2]})" for r in antaganden.oppna(str(Path(fil).parent))]

    namn = E.CFG.get("namn")
    antagna = _prova("Antagandena", antag, okant)

    ut = [f"Utlämningsläget för {namn}",
          "", "STOPPAR EXPORT: " + ("ingenting" if not stopp else str(len(stopp)))] + [f"  {t}" for t in (stopp if allt else stopp[:VISA])]
    if len(stopp) > VISA and not allt:
        ut.append(f"  … och {len(stopp) - VISA} till (--allt)")
    ut += _del("ÄNDRAT SEDAN SENASTE UTLÄMNINGEN", besked, allt)
    ut += _del("UNDERLAGET", nytt_underlag, allt)
    ut += _del("FÖLJDKEDJAN", foljdrader, allt)
    ut += _del("VARNINGAR", varn, allt)
    ut += _del("LÖSA TRÅDAR per sort", [f"{k}: {n}" for k, n in antal.most_common()], allt)
    ut += _del("MATERIAL", materialrader, allt)
    ut += _del("OBEKRÄFTADE ANTAGANDEN", antagna, allt)
    ut += ["", "KONTROLLERAS INTE / VET INTE"] + [f"  {t}" for t in okant]
    return "\n".join(ut)


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("projekt")
    ap.add_argument("--allt", action="store_true")
    a = ap.parse_args(argv)
    import elplan as E
    E.DATABAS = None
    E.oppna_projekt(str(Path(a.projekt).resolve()), spara_senaste=False)
    print(rapport(E, E.las_placering(), a.allt))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
