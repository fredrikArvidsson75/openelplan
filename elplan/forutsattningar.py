#!/usr/bin/env python3
"""Förutsättningar: vilka mått projektet har, vilka programmet antar i stället, och frågorna till arkitekt eller beställare.

 Frågor om
samma sak slås ihop med antalet det gäller.  Inget skickas: texten är ett underlag för den som frågar."""
import collections


def lista(dorr_ord, typer, rum, antaganden, egna=()):
    """[{vad, antagande, galler, antal}]. dorr_ord = [{bet}] för dörrbeteckningarna på planen, typer = projektets dorrtyper,
    rum = meta.rum, antaganden = {id: mm}."""
    B, H = antaganden.get("antagande.dorr_bredd"), antaganden.get("antagande.dorr_hojd")
    ut = []
    antal = collections.Counter(s["bet"] for s in dorr_ord)
    for bet, n in sorted(antal.items()):
        t = typer.get(bet) or {}
        saknas = [namn for namn, k in (("bredden", "bredd"), ("höjden", "hojd")) if not t.get(k)]
        if not saknas:
            continue
        anta = [f"{namn} {v:g} mm" for namn, bestamd, v in (("bredd", "bredden", B), ("höjd", "höjden", H)) if v and bestamd in saknas]
        matt = [f"{namn} {t['matt_' + k]:g} mm" for namn, bestamd, k in (("bredd", "bredden", "bredd"), ("höjd", "höjden", "hojd"))
                if bestamd in saknas and t.get("matt_" + k)]          # uppmätt ur ritningen går före standardantagandet
        anta = [a for a in anta if not any(a.split()[0] == m.split()[0] for m in matt)]
        satser = (["Jag har mätt " + " och ".join(matt) + " ur ritningen."] if matt else []) + (["Jag antar " + " och ".join(anta) + "."] if anta else [])
        ut.append({"vad": f"Underlaget anger inte {' och '.join(saknas)} för dörrtyp {bet}.",
                   "antagande": " ".join(satser) or "Inget antagande är gjort.",
                   "galler": f"{n} {'dörr' if n == 1 else 'dörrar'}", "antal": n})
    utan_tak = [r.get("namn") or "?" for r in rum if not r.get("takhojd")]
    if utan_tak:
        h = antaganden.get("antagande.takhojd")
        ut.append({"vad": "Jag hittar inte takhöjden.", "antagande": f"Jag antar {h:g} mm." if h else "Inget antagande är gjort.",
                   "galler": f"{len(utan_tak)} rum", "antal": len(utan_tak)})
    ut += [{"vad": str(t), "antagande": "", "galler": "", "antal": 1} for t in egna]
    return ut


def text(poster):
    """Frågorna som löptext."""
    if not poster:
        return "Inga mått saknas."
    ut = ["Frågor om underlaget. Lämna besked eller bekräfta antagandet.", ""]
    for i, p in enumerate(poster, 1):
        ut.append(f"{i}. " + " ".join(x for x in (p["vad"], p["antagande"], f"Det gäller {p['galler']}." if p["galler"] else "") if x))
    return "\n".join(ut)
