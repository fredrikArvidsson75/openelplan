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


UTTAG_TYPER = ("uttag1", "uttag_dubbel", "uttag3", "uttag_horn")
ANTAGEN = "antagen, inte bekräftad"


def antagen_hojd(typ, antaganden, standard, tak_typer):
    """Höjden att anta för en symbol som varken har egen höjd eller får en ur en regel, eller None (då finns inget att anta på).
    Bara dubbla vägguttag, apparaterna med standardhöjd och takarmaturer: enkeluttag och hörnuttag sitter på för många olika höjder,
    och väggarmaturer likaså. Antagandet används i frågorna och i IFC-exporten, aldrig på en ritning."""
    if typ == "uttag_dubbel":
        return antaganden.get("antagande.hojd_uttag")
    if typ in standard and typ != "armatur_vagg":
        return standard[typ]
    if typ in tak_typer:
        return antaganden.get("antagande.takhojd")
    return None


def underlagsposter(har_rum, har_dorrar, antaganden):
    """Frågorna till arkitekt eller beställare när underlaget bara har linjer: inga rum och inga dörrbeteckningar."""
    ut = []
    if not har_rum:
        h = antaganden.get("antagande.takhojd")
        ut.append({"vad": "Jag hittar inga rum eller takhöjder. Lämna rumsnamn och takhöjd per rum.",
                   "antagande": f"Tills dess antar jag takhöjden {h:g} mm." if h else "", "galler": "", "antal": 1})
    if not har_dorrar:
        ut.append({"vad": "Jag hittar inga dörrbeteckningar på planen. Lämna dörruppställning med bredd och höjd.",
                   "antagande": "", "galler": "", "antal": 1})
    return ut


def hojdposter(utan, har_rum, takfraga):
    """Det elprojekteringen ska bestämma: apparater utan höjd. utan = [(namn, antagen höjd eller None, sitter i taket)].
    takfraga = takhöjden frågas redan, och då räknas takarmaturerna inte upp en gång till."""
    ut = []
    if not har_rum:
        ut.append({"vad": "Inga rum är ritade, så höjder som följer rumstypen kan inte räknas.",
                   "antagande": "Rita rummen (tangent U).", "galler": "", "antal": 1, "till": "projekt"})
    rader = collections.Counter((namn, h) for namn, h, tak in utan if not (tak and takfraga))
    for (namn, h), n in sorted(rader.items(), key=lambda x: (-x[1], x[0][0])):
        golv = " Det antagandet gäller vägguttag vid golv, inte över bänk eller i badrum." if namn.lower() == "uttag dubbelt" and h else ""
        ut.append({"vad": f"Höjden saknas för {namn.lower()}.",
                   "antagande": (f"Antaget {h:g} mm över golv." + golv) if h is not None else "Inget är antaget.",
                   "galler": f"{n} st", "antal": n, "till": "projekt"})
    return ut


def text(poster):
    """Frågorna som löptext, delade efter vem som ska svara: underlaget (arkitekt eller beställare) och elprojekteringen."""
    if not poster:
        return "Inga mått saknas."
    ut, nr = [], 0
    for till, rubrik in ((None, "Frågor till arkitekt eller beställare. Lämna besked eller bekräfta antagandet."),
                         ("projekt", "Att bestämma i elprojekteringen.")):
        del_ = [p for p in poster if p.get("till") == till]
        if not del_:
            continue
        ut += ([""] if ut else []) + [rubrik, ""]
        for p in del_:
            nr += 1
            ut.append(f"{nr}. " + " ".join(x for x in (p["vad"], p["antagande"], f"Det gäller {p['galler']}." if p["galler"] else "") if x))
    return "\n".join(ut)
