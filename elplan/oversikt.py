"""Översikt: hur centraler, ställverk och blad hänger ihop, som ett klickbart Mermaid-schema.

Modulen importerar inte elplan (samma mönster som enlinje.py och stallverk.py): elplan.py bygger underlaget (oversikt_data) ur
placeringen och anropar mermaid_text() och sida(). Inget här läser eller skriver filer.

Underlag (data):
  projekt   projektets namn
  noder     [{id, namn, rad2, bef, blad}]   fördelningsobjekten i planen; blad = "enlinje" | "stallverk" | None
  kanter    [(matar_id, matas_id)]           matas_fran: pilen går från det som matar till det som matas
  blad      {"enlinje": {namn, url, finns, anm}, "stallverk": {...}, ...}   fil=True: en Word-fil som öppnas via oppnaFil(nyckel)
  handlingar [nyckel]                        handlingarna för hela projektet (bilagor, ritningar, egna rader: handlingsregistret i
                                             elplan.py), i den ordning de ritas; varje nyckel finns i blad. Poster utan url och
                                             fil ritas men klickas inte. Saknas fältet ritas inga.
  anmarkningar  [text]                       varningar om kopplingarna (saknad matare, cykel, flera ställverk)
"""
import html

# Fast version: samma schema ritas om hur som helst när sidan öppnas, men en ny huvudversion kan ändra klicksyntaxen.
MERMAID_URL = "https://cdn.jsdelivr.net/npm/mermaid@10.9.1/dist/mermaid.min.js"


def _nod(i):
    """Mermaid-id: bara bokstäver, siffror och understreck. Det läsbara id:t (t.ex. AC201-01) står i etiketten, aldrig här."""
    return f"n{i}"


def _etikett(*rader):
    """Mermaid-etikett i citattecken. Tecken som Mermaid läser som syntax skrivs som entiteter; <br/> är radbrytningen."""
    ut = []
    for r in rader:
        if r:
            ut.append(html.escape(str(r), quote=False).replace('"', "#quot;"))
    return "<br/>".join(ut)


def mermaid_text(data):
    """Mermaid-texten (flowchart TD) för underlaget. Noderna är de placerade fördelningsobjekten; en pil A --> B betyder att B
    matas från A (matas_fran). Streckad pil går till bladet där objektet redovisas. Varje ruta med ett blad är klickbar."""
    rader = ["flowchart TD", "  classDef blad stroke-dasharray: 4 3", "  classDef saknas stroke:#d33,color:#d33"]
    nr = {n["id"]: i for i, n in enumerate(data["noder"]) if n.get("id")}
    for i, n in enumerate(data["noder"]):
        rader.append(f'  {_nod(i)}["{_etikett(n["namn"], n.get("rad2"), "befintlig" if n.get("bef") else "")}"]')
    anvanda = {n["blad"] for n in data["noder"] if n.get("blad")}
    for k in ("enlinje", "stallverk"):
        if k in anvanda:
            b = data["blad"][k]
            rader.append(f'  b_{k}["{_etikett(b["namn"], b.get("anm"))}"]:::{"blad" if b["finns"] else "saknas"}')
    hand = [k for k in data.get("handlingar") or [] if k in data["blad"]]
    if hand:                                               # handlingar för hela projektet: egen grupp, utan pilar
        rader.append('  subgraph handlingar["Handlingar för hela projektet"]')
        for k in hand:
            b = data["blad"][k]
            rader.append(f'    b_{k}["{_etikett(b["namn"], b.get("anm"))}"]:::{"blad" if b["finns"] else "saknas"}')
        rader.append("  end")
    for a, b in data["kanter"]:
        if a in nr and b in nr and a != b:
            rader.append(f"  {_nod(nr[a])} --> {_nod(nr[b])}")
    for i, n in enumerate(data["noder"]):
        if n.get("blad"):
            rader.append(f"  {_nod(i)} -.-> b_{n['blad']}")
    for i, n in enumerate(data["noder"]):                 # klick: objektet och bladet öppnar samma PDF i ny flik
        b = data["blad"].get(n.get("blad") or "")
        if b and b["finns"]:
            rader.append(f'  click {_nod(i)} href "{b["url"]}" "Öppna {b["namn"].lower()}" _blank')
    for k in ("enlinje", "stallverk"):
        if k in anvanda and data["blad"][k]["finns"]:
            b = data["blad"][k]
            rader.append(f'  click b_{k} href "{b["url"]}" "Öppna {b["namn"].lower()}" _blank')
    for k in hand:
        b = data["blad"][k]
        if not b["finns"] or not (b.get("fil") or b.get("url")):        # en ritning eller egen rad har ingen egen fil att öppna
            continue
        if b.get("fil"):                                   # Word-fil: öppnas i Word, inte i en flik
            rader.append(f'  click b_{k} call oppnaFil("{k}") "Öppna {b["namn"].lower()} i Word"')
        else:
            rader.append(f'  click b_{k} href "{b["url"]}" "Öppna {b["namn"].lower()}" _blank')
    return "\n".join(rader)


_CSS = """
:root{--bg:#f3f4f6;--panel:#fff;--line:#d3d7dd;--txt:#1b1f24;--dim:#6b7280;--acc:#0b57d0;--warn:#b45309}
@media (prefers-color-scheme: dark){:root{--bg:#16181c;--panel:#1f2227;--line:#363b43;--txt:#e6e8eb;--dim:#9aa3af;--acc:#7aa7ff;--warn:#f0b36b}}
*{box-sizing:border-box}
body{margin:0;padding:16px;font:14px/1.45 system-ui,"Segoe UI",sans-serif;background:var(--bg);color:var(--txt)}
h1{font-size:18px;margin:0 0 2px}
.sub{color:var(--dim);font-size:12.5px;margin:2px 0 12px}
#kort{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:16px;overflow:auto}
#kort svg{max-width:100%;height:auto}
.node{cursor:default}
.clickable{cursor:pointer}
h2{font-size:14px;margin:18px 0 6px}
ul{margin:0;padding-left:20px}
.warn{color:var(--warn)}
a{color:var(--acc)}
pre{white-space:pre-wrap;font-size:12px}
"""

# Öppnar en Word-fil i Word via Elplans server (POST, så att en annan webbsida inte kan utlösa det med en länk).
_JS_OPPNA = """
async function oppnaFil(vad) {
  try {
    const r = await fetch('/api/oppna', { method: 'POST', body: JSON.stringify({ vad }) });
    if (!r.ok) alert((await r.json()).fel || 'Filen gick inte att öppna');
  } catch (e) { alert('OpenElplan svarar inte: ' + e); }
}
"""

_JS = """
const KALLA = document.getElementById('mmd').textContent;
const kort = document.getElementById('diagram');
const mork = matchMedia('(prefers-color-scheme: dark)').matches;
async function rita() {
  if (!window.mermaid) { kort.innerHTML = '<p class="warn">Mermaid gick inte att ladda (ingen uppkoppling?). Schemat som text:</p><pre></pre>'; kort.querySelector('pre').textContent = KALLA; return; }
  mermaid.initialize({ startOnLoad: false, securityLevel: 'loose', theme: mork ? 'dark' : 'default', flowchart: { htmlLabels: true } });
  try {
    const { svg, bindFunctions } = await mermaid.render('schema', KALLA);
    kort.innerHTML = svg;
    if (bindFunctions) bindFunctions(kort);
  } catch (e) {
    kort.innerHTML = '<p class="warn">Schemat gick inte att rita: ' + String(e.message || e).replace(/</g, '&lt;') + '</p><pre></pre>';
    kort.querySelector('pre').textContent = KALLA;
  }
}
rita();
"""


def sida(data):
    """Hela översiktssidan som HTML (str). Schematexten ligger i ett text/plain-skript (rå text, aldrig tolkad som HTML) och
    ritas av Mermaid i webbläsaren. Länkarna under schemat fungerar även om Mermaid inte laddas."""
    e = html.escape
    namn = e(data.get("projekt") or "")
    hand = [k for k in data.get("handlingar") or [] if k in data["blad"]]
    ritas = bool(data["noder"] or hand)
    kropp = ""
    if not data["noder"]:
        kropp = '<p>Inga centraler eller ställverk är placerade i planen än. Placera dem med symbolerna under Fördelning i OpenElplan.</p>'
    if ritas:
        kropp += '<div id="kort"><div id="diagram">Ritar schemat …</div></div>'
    mt = mermaid_text(data) if ritas else "flowchart TD"
    lank = []
    for k in ("enlinje", "stallverk", *hand):
        b = data["blad"].get(k)
        if not b or (k not in hand and not any(n.get("blad") == k for n in data["noder"])):
            continue
        if not b["finns"] or not (b.get("fil") or b.get("url")):
            txt = e(b["namn"])
        elif b.get("fil"):
            txt = f'<a href="#" onclick="oppnaFil(\'{e(k)}\');return false">{e(b["namn"])}</a>'
        else:
            txt = f'<a href="{e(b["url"])}" target="_blank" rel="noopener">{e(b["namn"])}</a>'
        lank.append(f"<li>{txt}" + (f' <span class="sub">{e(b["anm"])}</span>' if b.get("anm") else "") + "</li>")
    anm = "".join(f"<li>{e(a)}</li>" for a in data.get("anmarkningar") or [])
    return f"""<!doctype html>
<html lang="sv"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Översikt, OpenElplan</title><style>{_CSS}</style></head><body>
<h1>Översikt, {namn}</h1>
<div class="sub">Pil från A till B: B matas från A. Streckad pil: objektet redovisas på bladet. Klicka på en ruta för att öppna bladet i en ny flik.
<a href="/">Tillbaka till OpenElplan</a> <a href="/karta">Hur Elplans delar hänger ihop</a></div>
{kropp}
{"<h2>Blad och handlingar</h2><ul>" + "".join(lank) + "</ul>" if lank else ""}
{'<h2>Att åtgärda</h2><ul class="warn">' + anm + "</ul>" if anm else ""}
<script type="text/plain" id="mmd">{mt}</script>
{f'<script>{_JS_OPPNA}</script>' if any(data["blad"][k].get("fil") and data["blad"][k]["finns"] for k in hand) else ""}
{f'<script src="{MERMAID_URL}"></script><script>{_JS}</script>' if ritas else ""}
</body></html>
"""
